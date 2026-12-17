"""命令行入口：不开服务也能跑完整流水线，便于自测和排障。

用法：
    python -m app.cli run https://example.com/article --target 60
    python -m app.cli rerun <job_id> --from-stage render
    python -m app.cli doctor --synth
"""
from __future__ import annotations

import argparse
import sys

from . import config, db, doctor
from .pipeline.orchestrator import run_job
from .stages import STAGE_NAMES


def _print_result(job_id: str, ok: bool) -> int:
    job = db.get_job(job_id) or {}
    print("\n=== 结果 ===")
    print(f"状态: {job.get('status')}")
    if job.get("error"):
        print(f"错误: {job['error']}")
    video = config.JOBS_DIR / job_id / "06_video.mp4"
    if video.exists():
        print(f"视频: {video}")
        print(f"大小: {video.stat().st_size / 1024 / 1024:.2f} MB")
    print(f"任务目录: {config.JOBS_DIR / job_id}")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="website2video")
    sub = parser.add_subparsers(dest="command", required=True)

    run_parser = sub.add_parser("run", help="同步跑完一次完整流程")
    run_parser.add_argument("url", help="网页链接")
    run_parser.add_argument("--target", type=int, default=config.DEFAULT_TARGET_SECONDS, help="目标时长（秒）")
    run_parser.add_argument("--voice", default=None, help="edge-tts 音色，如 zh-CN-YunxiNeural")
    run_parser.add_argument("--tts", default=None, choices=["auto", "edge", "flite", "silent"], help="TTS 模式")
    run_parser.add_argument("--generator", default=None, choices=["template-v1", "llm"], help="脚本生成器")
    run_parser.add_argument("--aspect", default=None, choices=list(config.ASPECT_PRESETS), help="画幅，首发默认 16:9")

    rerun_parser = sub.add_parser("rerun", help="对已有任务从指定阶段重跑")
    rerun_parser.add_argument("job_id")
    rerun_parser.add_argument(
        "--from-stage", default="fetch", choices=STAGE_NAMES, help="起始阶段（含该阶段及其后续）"
    )

    doctor_parser = sub.add_parser("doctor", help="环境与外部服务连通性自检")
    doctor_parser.add_argument("--synth", action="store_true", help="额外做一次真实 TTS 合成")
    doctor_parser.add_argument("--llm-call", action="store_true", help="额外真实调用一次大模型")
    doctor_parser.add_argument("--json", action="store_true", help="输出 JSON，便于存档")

    args = parser.parse_args(argv)
    config.ensure_dirs()
    if args.command == "doctor":
        return doctor.run(synth=args.synth, llm_call=args.llm_call, as_json=args.json)

    db.init_db()

    if args.command == "run":
        options = {"target_seconds": args.target}
        if args.voice:
            options["voice"] = args.voice
        if args.tts:
            options["tts_provider"] = args.tts
        if args.generator:
            options["script_generator"] = args.generator
        if args.aspect:
            options["aspect"] = args.aspect
        job_id = db.create_job(args.url, options)
        print(f"任务 ID: {job_id}")
        return _print_result(job_id, run_job(job_id))

    job = db.get_job(args.job_id)
    if not job:
        print(f"任务不存在：{args.job_id}")
        return 2
    return _print_result(args.job_id, run_job(args.job_id, from_stage=args.from_stage))


if __name__ == "__main__":
    sys.exit(main())
