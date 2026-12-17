"""外部命令（ffmpeg / ffprobe）封装。"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path


class MediaError(Exception):
    pass


def which(binary: str) -> str | None:
    return shutil.which(binary)


def run(cmd: list[str], cwd: Path | None = None, timeout: int = 300) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-12:]
        raise MediaError(f"命令失败（{cmd[0]}）：\n" + "\n".join(tail))
    return proc


def ffprobe(path: Path) -> dict:
    if not path.exists():
        raise MediaError(f"文件不存在：{path.name}")
    proc = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ]
    )
    return json.loads(proc.stdout or "{}")


def duration(path: Path) -> float:
    info = ffprobe(path)
    value = info.get("format", {}).get("duration")
    if value is None:
        for stream in info.get("streams", []):
            if stream.get("duration"):
                value = stream["duration"]
                break
    try:
        return round(float(value), 3)
    except (TypeError, ValueError):
        raise MediaError(f"无法读取时长：{path.name}")
