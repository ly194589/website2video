"""阶段调度：按顺序执行，每个阶段产物落盘，失败即停止并记录。"""
from __future__ import annotations

from .. import db
from ..stages import STAGE_NAMES, STAGE_TITLES, stage_index
from . import extract, fetch, render, script, subtitle, tts
from .context import JobContext, StageError

RUNNERS = {
    "fetch": fetch.run,
    "extract": extract.run,
    "script": script.run,
    "tts": tts.run,
    "subtitle": subtitle.run,
    "render": render.run,
}


def _summary(ctx: JobContext, job_id: str) -> dict:
    summary: dict = {"job_id": job_id}
    try:
        script_data = ctx.read_json("03_script.json")
        summary["title"] = script_data.get("title")
        summary["language"] = script_data.get("language")
        summary["scene_count"] = len(script_data.get("scenes") or [])
        summary["script_generator"] = script_data.get("generator")
        summary["script_placeholder"] = bool(script_data.get("is_placeholder"))
        summary["script_fallback"] = script_data.get("fallback")
    except StageError:
        pass
    try:
        tts_data = ctx.read_json("04_tts.json")
        summary["tts_engine"] = tts_data.get("engine")
        summary["tts_placeholder"] = bool(tts_data.get("is_placeholder"))
        summary["tts_voice"] = tts_data.get("voice")
        summary["audio_duration"] = tts_data.get("total_duration")
        summary["timeline_source"] = tts_data.get("timeline_source")
        summary["tts_fallback"] = tts_data.get("fallback_chain") or []
    except StageError:
        pass
    try:
        subtitle_data = ctx.read_json("05_subtitles.json")
        alignment = subtitle_data.get("alignment") or {}
        summary["subtitle_cues"] = subtitle_data.get("cue_count")
        summary["subtitle_coverage"] = subtitle_data.get("coverage")
        summary["subtitle_alignment_method"] = alignment.get("method")
        summary["subtitle_alignment_ms"] = alignment.get("mean_abs_ms")
    except StageError:
        pass
    try:
        render_data = ctx.read_json("06_render.json")
        summary.update(
            {
                "video": render_data.get("video"),
                "aspect": render_data.get("aspect"),
                "duration": render_data.get("duration"),
                "width": render_data.get("width"),
                "height": render_data.get("height"),
                "size_bytes": render_data.get("size_bytes"),
            }
        )
    except StageError:
        pass
    return summary


def run_job(job_id: str, from_stage: str | None = None) -> bool:
    job = db.get_job(job_id)
    if not job:
        return False
    ctx = JobContext(job_id, job["url"], job.get("options") or {})
    start = stage_index(from_stage) if from_stage else 0
    total = len(STAGE_NAMES)

    db.reset_stages(job_id, start)
    db.update_job(
        job_id,
        status="running",
        current_stage=STAGE_NAMES[start],
        progress=round(start / total * 100),
        error=None,
        result={},
    )
    ctx.log(
        f"开始任务 {job_id}（{job['url']}）"
        + (f"，从 {STAGE_TITLES[from_stage]} 阶段重跑" if from_stage else "")
    )

    for index, name in enumerate(STAGE_NAMES[start:], start=start):
        db.set_stage(job_id, name, "running", started_at=db.now_iso())
        db.update_job(job_id, current_stage=name, progress=round(index / total * 100))
        try:
            message = RUNNERS[name](ctx)
        except StageError as exc:
            ctx.log(f"阶段 {name} 失败：{exc}")
            db.set_stage(job_id, name, "failed", message=str(exc), finished_at=db.now_iso())
            db.update_job(job_id, status="failed", error=f"{STAGE_TITLES[name]}失败：{exc}")
            return False
        except Exception as exc:  # 未预期异常也写入日志，方便排查
            ctx.log_traceback(exc)
            message = f"{exc.__class__.__name__}: {exc}"
            db.set_stage(job_id, name, "failed", message=message, finished_at=db.now_iso())
            db.update_job(job_id, status="failed", error=f"{STAGE_TITLES[name]}失败：{message}")
            return False

        db.set_stage(job_id, name, "done", message=message, finished_at=db.now_iso())
        db.update_job(job_id, progress=round((index + 1) / total * 100))
        ctx.log(f"阶段 {name} 完成：{message}")

    db.update_job(
        job_id,
        status="done",
        current_stage=None,
        progress=100,
        result=_summary(ctx, job_id),
    )
    ctx.log("任务完成")
    return True
