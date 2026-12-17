"""FastAPI 服务：提交链接、查看进度、下载成品。"""
from __future__ import annotations

import re
import shutil
from contextlib import asynccontextmanager
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.templating import Jinja2Templates

from . import config, db, jobs, media, scriptgen, tts
from .stages import STAGE_DEFS, STAGE_NAMES, STAGE_TITLES

APP_VERSION = "0.1.0"

# 前端可访问的产物，键名与文件路径
ARTIFACTS = {
    "source_html": "01_source.html",
    "content": "02_content.json",
    "script": "03_script.json",
    "audio": "04_audio/audio.m4a",
    "tts": "04_tts.json",
    "subtitle_srt": "05_subtitles.srt",
    "subtitle_ass": "05_subtitles.ass",
    "subtitle_metrics": "05_subtitles.json",
    "poster": "06_poster.png",
    "thumb": "06_thumb.jpg",
    "video": "06_video.mp4",
}


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.ensure_dirs()
    db.init_db()
    db.mark_interrupted_jobs()
    jobs.init_workers()
    yield
    jobs.shutdown()


app = FastAPI(title="website2video", version=APP_VERSION, lifespan=lifespan)
config.ensure_dirs()
app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")
app.mount("/files", StaticFiles(directory=config.JOBS_DIR), name="files")
templates = Jinja2Templates(directory=str(config.TEMPLATES_DIR))


class JobCreate(BaseModel):
    url: str = Field(min_length=4, max_length=2048)
    target_seconds: int = Field(default=config.DEFAULT_TARGET_SECONDS, ge=20, le=config.MAX_TARGET_SECONDS)
    voice: str | None = Field(default=None, max_length=80)
    script_generator: str | None = None
    tts_provider: str | None = None
    # 画幅参数已预留：首发默认 16:9，后续可传 9:16 / 1:1
    aspect: str | None = Field(default=None, description="16:9 | 9:16 | 1:1")


class RerunRequest(BaseModel):
    stage: str


def _artifact_map(job_id: str) -> dict:
    job_dir = config.JOBS_DIR / job_id
    items = {}
    for key, relative in ARTIFACTS.items():
        path = job_dir / relative
        if path.exists():
            items[key] = {
                "url": f"/files/{job_id}/{relative}",
                "name": path.name,
                "size": path.stat().st_size,
            }
    return items


def _serialize(job: dict) -> dict:
    stages = []
    for stage in job.get("stages") or []:
        stage = dict(stage)
        stage["title"] = STAGE_TITLES.get(stage["name"], stage["name"])
        stages.append(stage)
    job = dict(job)
    job["stages"] = stages
    job["artifacts"] = _artifact_map(job["id"])
    job["video_url"] = job["artifacts"].get("video", {}).get("url")
    job["thumb_url"] = job["artifacts"].get("thumb", {}).get("url") or job["artifacts"].get(
        "poster", {}
    ).get("url")
    job["download_url"] = f"/api/jobs/{job['id']}/download" if "video" in job["artifacts"] else None
    return job


@app.get("/")
def index(request: Request):
    return templates.TemplateResponse(
        request, "index.html", {"version": APP_VERSION}
    )


@app.get("/api/meta")
def meta():
    ffmpeg_ok = bool(media.which("ffmpeg"))
    version = ""
    if ffmpeg_ok:
        try:
            version = media.run(["ffmpeg", "-version"], timeout=15).stdout.splitlines()[0]
        except Exception:
            version = "ffmpeg"
    return {
        "version": APP_VERSION,
        "stages": [{"name": name, "title": title} for name, title in STAGE_DEFS],
        "script_generators": scriptgen.list_generators(),
        "tts_providers": tts.list_providers(),
        "defaults": {
            "target_seconds": config.DEFAULT_TARGET_SECONDS,
            "script_generator": config.SCRIPT_GENERATOR,
            "tts_provider": config.TTS_PROVIDER,
            "voice": config.TTS_VOICE or tts.default_voice("zh"),
            "aspect": config.DEFAULT_ASPECT,
        },
        "aspects": [
            {"name": name, "width": size[0], "height": size[1]}
            for name, size in config.ASPECT_PRESETS.items()
        ],
        "ffmpeg": {"available": ffmpeg_ok, "version": version},
        "fonts": {
            "bold": config.FONT_BOLD,
            "regular": config.FONT_REGULAR,
            "ass": config.ASS_FONT_NAME,
        },
        "data_dir": str(config.DATA_DIR),
    }


@app.post("/api/jobs", status_code=201)
def create_job(payload: JobCreate):
    url = payload.url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise HTTPException(status_code=400, detail="链接格式不正确，需要 http/https 地址")

    generator = payload.script_generator or config.SCRIPT_GENERATOR
    if generator not in {g["name"] for g in scriptgen.list_generators()}:
        raise HTTPException(status_code=400, detail=f"未知脚本生成器：{generator}")

    aspect = payload.aspect or config.DEFAULT_ASPECT
    if aspect not in config.ASPECT_PRESETS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的画幅：{aspect}，可选 {', '.join(config.ASPECT_PRESETS)}",
        )

    tts_provider = payload.tts_provider or config.TTS_PROVIDER
    if tts_provider not in tts.TTS_MODES:
        raise HTTPException(
            status_code=400,
            detail=f"未知 TTS 模式：{tts_provider}，可选 {', '.join(tts.TTS_MODES)}",
        )

    options = {
        "target_seconds": payload.target_seconds,
        "script_generator": generator,
        "tts_provider": tts_provider,
        "aspect": aspect,
    }
    if payload.voice:
        options["voice"] = payload.voice.strip()

    job_id = db.create_job(url, options)
    jobs.submit(job_id)
    job = db.get_job(job_id)
    assert job is not None
    return _serialize(job)


@app.get("/api/jobs")
def list_jobs(limit: int = 30):
    limit = max(1, min(100, limit))
    return [_serialize(job) for job in db.list_jobs(limit=limit)]


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    return _serialize(job)


@app.post("/api/jobs/{job_id}/rerun")
def rerun(job_id: str, payload: RerunRequest):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    if payload.stage not in STAGE_NAMES:
        raise HTTPException(status_code=400, detail=f"未知阶段：{payload.stage}")
    if job["status"] in ("queued", "running"):
        raise HTTPException(status_code=409, detail="任务正在执行，请稍后")
    jobs.submit(job_id, from_stage=payload.stage)
    job = db.get_job(job_id)
    assert job is not None
    return _serialize(job)


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    if job["status"] in ("queued", "running"):
        raise HTTPException(status_code=409, detail="任务正在执行，无法删除")
    db.delete_job(job_id)
    job_dir = config.JOBS_DIR / job_id
    if job_dir.exists():
        shutil.rmtree(job_dir, ignore_errors=True)
    return {"ok": True}


@app.get("/api/jobs/{job_id}/download")
def download(job_id: str):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    path = config.JOBS_DIR / job_id / "06_video.mp4"
    if not path.exists():
        raise HTTPException(status_code=404, detail="成品还没生成")
    title = (job.get("result") or {}).get("title") or job_id
    safe = re.sub(r"[\\/:*?\"<>|\s]+", "_", title)[:60] or job_id
    return FileResponse(path, media_type="video/mp4", filename=f"{safe}.mp4")


@app.get("/api/jobs/{job_id}/log", response_class=PlainTextResponse)
def job_log(job_id: str):
    path = config.JOBS_DIR / job_id / "job.log"
    if not path.exists():
        raise HTTPException(status_code=404, detail="日志不存在")
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(lines[-200:])
