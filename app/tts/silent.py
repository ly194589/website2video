"""静音占位音轨：环境里没有可用 TTS 时保证视频链路能走完。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ..media import MediaError, run, which
from .base import TTSProvider, TTSResult, TTSUnavailable, estimate_timeline


class SilentTTSProvider(TTSProvider):
    name = "silent"
    label = "静音占位音轨"
    is_placeholder = True

    def available(self) -> tuple[bool, str]:
        if not which("ffmpeg"):
            return False, "未找到 ffmpeg"
        return True, ""

    def synthesize(
        self,
        scenes: list[dict[str, Any]],
        out_dir: Path,
        language: str,
        voice: str,
        timeout: float,
    ) -> TTSResult:
        timeline = estimate_timeline(scenes, language)
        if not timeline:
            raise TTSUnavailable("没有可合成的台词")
        total = timeline[-1]["end"]
        out_dir.mkdir(parents=True, exist_ok=True)
        audio_path = out_dir / "audio.m4a"
        try:
            run(
                [
                    "ffmpeg", "-y", "-f", "lavfi",
                    "-i", "anullsrc=r=24000:cl=mono",
                    "-t", f"{total:.2f}",
                    "-c:a", "aac", "-b:a", "64k",
                    str(audio_path),
                ],
                timeout=120,
            )
        except MediaError as exc:
            raise TTSUnavailable(f"生成静音音轨失败：{exc}") from exc
        return TTSResult(
            engine="silent-placeholder",
            is_placeholder=True,
            language=language,
            voice=voice,
            audio_path=audio_path,
            total_duration=total,
            segments=timeline,
            note="edge-tts 不可用，已生成等长静音音轨；字幕时长按语速估算。",
        )
