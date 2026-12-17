"""后台任务队列：进程内线程池，开发期够用。"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

from . import config
from .pipeline.orchestrator import run_job

_executor: ThreadPoolExecutor | None = None
_lock = threading.Lock()


def init_workers() -> None:
    global _executor
    with _lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(
                max_workers=max(1, config.WORKERS), thread_name_prefix="w2v-worker"
            )


def submit(job_id: str, from_stage: str | None = None) -> None:
    init_workers()
    assert _executor is not None
    _executor.submit(run_job, job_id, from_stage)


def shutdown() -> None:
    global _executor
    with _lock:
        if _executor is not None:
            _executor.shutdown(wait=False, cancel_futures=True)
            _executor = None
