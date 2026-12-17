"""轻量存储层：SQLite + 线程内加锁的简单封装（开发期够用）。"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from . import config
from .stages import STAGE_DEFS, STAGE_NAMES

_LOCK = threading.RLock()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    status TEXT NOT NULL,
    current_stage TEXT,
    progress INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    options TEXT NOT NULL DEFAULT '{}',
    result TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS stages (
    job_id TEXT NOT NULL,
    name TEXT NOT NULL,
    seq INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    started_at TEXT,
    finished_at TEXT,
    message TEXT,
    PRIMARY KEY (job_id, name)
);
CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs (created_at DESC);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%dT%H:%M:%S.%f%z")


@contextmanager
def connection() -> Iterator[sqlite3.Connection]:
    config.ensure_dirs()
    conn = sqlite3.connect(config.DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with _LOCK, connection() as conn:
        conn.executescript(_SCHEMA)


def create_job(url: str, options: dict[str, Any]) -> str:
    job_id = uuid.uuid4().hex[:12]
    ts = now_iso()
    with _LOCK, connection() as conn:
        conn.execute(
            "INSERT INTO jobs (id, url, status, current_stage, progress, options, created_at, updated_at)"
            " VALUES (?, ?, 'queued', NULL, 0, ?, ?, ?)",
            (job_id, url, json.dumps(options, ensure_ascii=False), ts, ts),
        )
        conn.executemany(
            "INSERT INTO stages (job_id, name, seq, status) VALUES (?, ?, ?, 'pending')",
            [(job_id, name, i) for i, (name, _) in enumerate(STAGE_DEFS)],
        )
    return job_id


def update_job(job_id: str, **fields: Any) -> None:
    if not fields:
        return
    allowed = {"status", "current_stage", "progress", "error", "result"}
    pairs = {k: v for k, v in fields.items() if k in allowed}
    if not pairs:
        return
    if "result" in pairs and not isinstance(pairs["result"], str):
        pairs["result"] = json.dumps(pairs["result"], ensure_ascii=False)
    cols = ", ".join(f"{k} = ?" for k in pairs)
    with _LOCK, connection() as conn:
        conn.execute(
            f"UPDATE jobs SET {cols}, updated_at = ? WHERE id = ?",
            (*pairs.values(), now_iso(), job_id),
        )


def set_stage(
    job_id: str,
    name: str,
    status: str,
    message: str | None = None,
    started_at: str | None = None,
    finished_at: str | None = None,
) -> None:
    with _LOCK, connection() as conn:
        conn.execute(
            "UPDATE stages SET status = ?, message = COALESCE(?, message),"
            " started_at = COALESCE(?, started_at), finished_at = COALESCE(?, finished_at)"
            " WHERE job_id = ? AND name = ?",
            (status, message, started_at, finished_at, job_id, name),
        )


def reset_stages(job_id: str, from_index: int = 0) -> None:
    names = STAGE_NAMES[from_index:]
    with _LOCK, connection() as conn:
        conn.executemany(
            "UPDATE stages SET status = 'pending', message = NULL, started_at = NULL,"
            " finished_at = NULL WHERE job_id = ? AND name = ?",
            [(job_id, n) for n in names],
        )


def _deserialize(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    item["options"] = json.loads(item.get("options") or "{}")
    result = item.get("result")
    item["result"] = json.loads(result) if result else {}
    return item


def get_job(job_id: str) -> dict[str, Any] | None:
    with connection() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            return None
        job = _deserialize(row)
        stages = conn.execute(
            "SELECT name, seq, status, started_at, finished_at, message FROM stages"
            " WHERE job_id = ? ORDER BY seq",
            (job_id,),
        ).fetchall()
    job["stages"] = [dict(s) for s in stages]
    return job


def list_jobs(limit: int = 30) -> list[dict[str, Any]]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
    return [_deserialize(r) for r in rows]


def delete_job(job_id: str) -> bool:
    with _LOCK, connection() as conn:
        cur = conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
        conn.execute("DELETE FROM stages WHERE job_id = ?", (job_id,))
        return cur.rowcount > 0


def mark_interrupted_jobs() -> int:
    """服务重启后把遗留的 running/queued 任务标成失败，避免永远转圈。"""
    ts = now_iso()
    with _LOCK, connection() as conn:
        cur = conn.execute(
            "UPDATE jobs SET status = 'failed', error = ?, updated_at = ?"
            " WHERE status IN ('running', 'queued')",
            ("服务重启，任务被中断，可在前端从任意阶段重跑", ts),
        )
        return cur.rowcount



