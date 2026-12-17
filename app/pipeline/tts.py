"""阶段 4：语音合成。

默认只走真实合成（edge-tts），不可用时直接失败并带连通性诊断；静音音轨需要显式指定
tts_provider=silent，避免网络问题被误当成正常产物。
"""
from __future__ import annotations

from .. import config
from ..db import now_iso
from ..media import MediaError, duration
from ..tts import TTSUnavailable, default_voice, provider_chain
from .context import JobContext, StageError

NAME = "tts"


def run(ctx: JobContext) -> str:
    script = ctx.read_json("03_script.json")
    scenes = script.get("scenes") or []
    language = script.get("language") or "zh"
    if not scenes:
        raise StageError("脚本为空，无法合成语音")

    voice = ctx.options.get("voice") or config.TTS_VOICE or default_voice(language)
    mode = ctx.options.get("tts_provider") or config.TTS_PROVIDER
    errors: list[str] = []
    result = None

    try:
        chain = provider_chain(mode)
    except TTSUnavailable as exc:
        raise StageError(str(exc)) from exc

    for provider in chain:
        ok, reason = provider.available()
        if not ok:
            errors.append(f"{provider.name}: {reason}")
            continue
        try:
            result = provider.synthesize(
                scenes,
                ctx.path("04_audio"),
                language,
                voice,
                config.TTS_TIMEOUT,
            )
            break
        except TTSUnavailable as exc:
            errors.append(f"{provider.name}: {exc}")
            ctx.log(f"TTS 失败：{provider.name} -> {exc}")
        except Exception as exc:  # 防御性兜底，避免一个提供方拖垮整条链路
            errors.append(f"{provider.name}: {exc.__class__.__name__}: {exc}")
            ctx.log(f"TTS 异常：{provider.name} -> {exc.__class__.__name__}: {exc}")

    if result is None:
        raise StageError(
            "无可用的语音合成方案：" + "；".join(errors)
            + "。如确实需要静音占位，请在任务参数或 W2V_TTS_PROVIDER 里显式指定 silent。"
        )

    try:
        measured = duration(result.audio_path)
    except MediaError as exc:
        raise StageError(f"音轨校验失败：{exc}") from exc
    if abs(measured - result.total_duration) > 0.3:
        ctx.log(
            f"音轨实测 {measured:.2f}s 与提供方时间轴 {result.total_duration:.2f}s 不一致，以实测为准"
        )

    words = sum(len(segment.get("words") or []) for segment in result.segments)
    relative_audio = result.audio_path.relative_to(ctx.dir)
    payload = {
        "engine": result.engine,
        "is_placeholder": result.is_placeholder,
        "voice": result.voice,
        "language": result.language,
        "audio": str(relative_audio),
        "total_duration": round(measured, 2),
        "provider_duration": round(result.total_duration, 2),
        "estimated_duration": script.get("estimated_seconds"),
        "audio_bytes": result.audio_path.stat().st_size,
        "word_timestamps": words,
        "timeline_source": "word-boundaries" if words else "estimated",
        "segments": result.segments,
        "fallback_chain": errors,
        "note": result.note,
        "generated_at": now_iso(),
    }
    ctx.write_json("04_tts.json", payload)
    ctx.log(
        f"语音合成：{result.engine} · {len(result.segments)} 段 · 实测 {measured:.1f}s"
        f"（脚本预估 {script.get('estimated_seconds')}s，词级时间戳 {words} 个）"
        + (f" · 失败记录 {errors}" if errors else "")
    )
    suffix = "（占位）" if result.is_placeholder else ""
    return f"{result.engine}{suffix} · {len(result.segments)} 段 · 实测 {measured:.1f}s"
