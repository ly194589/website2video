"""本地离线语音（ffmpeg 的 flite 滤镜）：不依赖外网，用来离线验证字幕与时间轴。

flite 只有英文音色（slt / kal / kal16 / awb / rms），中文内容会明确报错而不是输出噪声。
没有词级时间戳，字幕时间由音频实测时长按字符比例分配。
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from .. import config
from ..media import MediaError, duration, run, which
from .base import TTSProvider, TTSResult, TTSUnavailable, concat_audio

_VOICES = {"awb", "kal", "kal16", "rms", "slt"}


@lru_cache(maxsize=1)
def flite_status() -> tuple[bool, str]:
    if not which("ffmpeg"):
        return False, "未找到 ffmpeg"
    try:
        output = run(["ffmpeg", "-hide_banner", "-filters"], timeout=20).stdout
    except MediaError as exc:
        return False, f"无法读取 ffmpeg 滤镜列表：{exc}"
    if re.search(r"\bflite\b", output):
        return True, ""
    return False, "当前 ffmpeg 未编译 libflite（无 flite 滤镜），可改用 edge-tts 或安装带 libflite 的 ffmpeg"


class FliteTTSProvider(TTSProvider):
    name = "flite"
    label = "本地离线语音（flite，仅英文）"
    is_placeholder = False

    def available(self) -> tuple[bool, str]:
        return flite_status()

    def synthesize(
        self,
        scenes: list[dict[str, Any]],
        out_dir: Path,
        language: str,
        voice: str,
        timeout: float,
    ) -> TTSResult:
        ok, reason = flite_status()
        if not ok:
            raise TTSUnavailable(reason)
        if language == "zh":
            raise TTSUnavailable("flite 只能合成英文，中文内容请改用 edge-tts")

        used_voice = voice if voice in _VOICES else config.FLITE_VOICE
        if used_voice not in _VOICES:
            used_voice = "slt"

        out_dir.mkdir(parents=True, exist_ok=True)
        segments: list[dict[str, Any]] = []
        files: list[Path] = []
        cursor = 0.0

        for index, scene in enumerate(scenes):
            text = (scene.get("text") or "").strip()
            if not text:
                continue
            text_path = out_dir / f"seg_{index + 1:02d}.txt"
            text_path.write_text(text, encoding="utf-8")
            audio_path = out_dir / f"seg_{index + 1:02d}.mp3"
            graph = f"flite=textfile={text_path.name}:voice={used_voice},apad=pad_dur=0.18"
            try:
                run(
                    [
                        "ffmpeg", "-y", "-f", "lavfi", "-i", graph,
                        "-ar", "24000", "-ac", "1", "-c:a", "libmp3lame", "-q:a", "4",
                        audio_path.name,
                    ],
                    cwd=out_dir,
                    timeout=max(60, int(timeout)),
                )
                seconds = duration(audio_path)
            except MediaError as exc:
                raise TTSUnavailable(f"ffmpeg flite 合成失败：{exc}") from exc

            segments.append(
                {
                    "id": scene.get("id") or f"s{index + 1}",
                    "text": text,
                    "start": round(cursor, 2),
                    "end": round(cursor + seconds, 2),
                    "duration": round(seconds, 2),
                    "words": [],
                }
            )
            files.append(audio_path)
            cursor += seconds

        if not files:
            raise TTSUnavailable("没有可合成的台词")

        master = concat_audio(files, out_dir)
        note = "本地 flite 合成，无词级时间戳；字幕按音频实测时长分配。"
        if voice and voice != used_voice:
            note += f"（音色 {voice} 不适用于 flite，已改用 {used_voice}）"
        return TTSResult(
            engine="flite",
            is_placeholder=False,
            language=language,
            voice=used_voice,
            audio_path=master,
            total_duration=round(cursor, 2),
            segments=segments,
            note=note,
        )
