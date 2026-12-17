"""TTS 提供方接口：语音合成结果统一成「时间轴 + 单词时间戳」。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..media import MediaError, run
from ..textutil import estimate_speech_seconds


class TTSUnavailable(Exception):
    """当前提供方不可用或合成失败，流水线会尝试下一个提供方。"""


@dataclass
class TTSResult:
    engine: str
    is_placeholder: bool
    language: str
    voice: str
    audio_path: Path
    total_duration: float
    segments: list[dict[str, Any]] = field(default_factory=list)
    note: str = ""


class TTSProvider(ABC):
    name: str = "base"
    label: str = "TTS 提供方"
    is_placeholder: bool = False

    @abstractmethod
    def available(self) -> tuple[bool, str]:
        """返回 (是否可用, 原因)。"""

    @abstractmethod
    def synthesize(
        self,
        scenes: list[dict[str, Any]],
        out_dir: Path,
        language: str,
        voice: str,
        timeout: float,
    ) -> TTSResult:
        """把每个镜头的台词合成语音，并返回统一时间轴。"""


def default_voice(language: str) -> str:
    return "zh-CN-XiaoxiaoNeural" if language == "zh" else "en-US-AriaNeural"


def concat_audio(
    files: list[Path], out_dir: Path, name: str = "audio.m4a", timeout: int = 180
) -> Path:
    """把分段音频按顺序拼成一条 m4a 主音轨（各提供方共用）。"""
    master = out_dir / name
    concat_list = out_dir / "concat.txt"
    concat_list.write_text("".join(f"file '{f.name}'\n" for f in files), encoding="utf-8")
    try:
        run(
            [
                "ffmpeg", "-y", "-f", "concat", "-safe", "0",
                "-i", concat_list.name,
                "-c:a", "aac", "-b:a", "128k", "-ar", "24000", "-ac", "1",
                master.name,
            ],
            cwd=out_dir,
            timeout=timeout,
        )
    except MediaError as exc:
        raise TTSUnavailable(f"拼接音频失败：{exc}") from exc
    return master


def estimate_timeline(scenes: list[dict[str, Any]], language: str) -> list[dict[str, Any]]:
    """没有真实音频时，按语速经验值铺一条时间轴。"""
    timeline: list[dict[str, Any]] = []
    cursor = 0.0
    for index, scene in enumerate(scenes):
        seconds = float(scene.get("est_seconds") or estimate_speech_seconds(scene.get("text", ""), language))
        seconds = round(max(0.9, seconds), 2)
        timeline.append(
            {
                "id": scene.get("id") or f"s{index + 1}",
                "text": scene.get("text", ""),
                "start": round(cursor, 2),
                "end": round(cursor + seconds, 2),
                "duration": seconds,
                "words": [],
            }
        )
        cursor += seconds
    return timeline
