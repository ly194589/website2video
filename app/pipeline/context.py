"""流水线公共上下文：每个任务的目录、产物读写与日志。"""
from __future__ import annotations

import json
import shutil
import traceback
from pathlib import Path
from typing import Any

from .. import config
from ..db import now_iso


class StageError(Exception):
    """可预期的阶段失败，message 直接展示给用户。"""


class JobContext:
    def __init__(self, job_id: str, url: str, options: dict[str, Any] | None = None) -> None:
        self.job_id = job_id
        self.url = url
        self.options = options or {}
        self.dir = config.JOBS_DIR / job_id
        self.dir.mkdir(parents=True, exist_ok=True)

    def path(self, name: str) -> Path:
        return self.dir / name

    def write_json(self, name: str, data: Any) -> Path:
        path = self.path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def read_json(self, name: str) -> Any:
        path = self.path(name)
        if not path.exists():
            raise StageError(f"缺少上游产物 {name}，请先重跑前面的阶段")
        return json.loads(path.read_text(encoding="utf-8"))

    def log(self, message: str) -> None:
        line = f"[{now_iso()}] {message}"
        print(f"[{self.job_id}] {message}", flush=True)
        with open(self.path("job.log"), "a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    def log_traceback(self, exc: BaseException) -> None:
        with open(self.path("job.log"), "a", encoding="utf-8") as fh:
            fh.write(traceback.format_exc() + "\n")

    def reset_dir(self) -> None:
        if self.dir.exists():
            shutil.rmtree(self.dir)
        self.dir.mkdir(parents=True, exist_ok=True)
