"""阶段 3：调用脚本生成器，产出 03_script.json。

配置了大模型但调用失败（未配置 / 超时 / 结构校验不通过）时，自动降级回模板生成，
降级原因写进 03_script.json 和任务日志，前端可见，不会静默使用模板。
"""
from __future__ import annotations

from .. import config
from ..db import now_iso
from ..scriptgen import get_generator
from ..scriptgen.base import ScriptGenerationError
from .context import JobContext, StageError

NAME = "script"


def run(ctx: JobContext) -> str:
    content = ctx.read_json("02_content.json")
    generator = get_generator(ctx.options.get("script_generator") or config.SCRIPT_GENERATOR)
    fallback: dict | None = None

    try:
        script = generator.generate(content, ctx.options)
    except ScriptGenerationError as exc:
        if generator.name == "template-v1":
            raise StageError(str(exc)) from exc
        ctx.log(f"脚本生成失败，降级模板：{exc}")
        fallback = {
            "from": generator.name,
            "to": "template-v1",
            "reason": str(exc),
            "at": now_iso(),
        }
        script = get_generator("template-v1").generate(content, ctx.options)
        script["fallback"] = fallback
        script["llm_error"] = str(exc)

    script["generated_at"] = now_iso()
    ctx.write_json("03_script.json", script)
    ctx.log(
        f"脚本生成：{len(script['scenes'])} 个镜头，预计 {script['estimated_seconds']}s"
        + (f"（{generator.name} 降级为 template-v1）" if fallback else "")
    )
    label = generator.label if not fallback else "模板生成（大模型降级）"
    return (
        f"{label} · {len(script['scenes'])} 个镜头 · "
        f"预计 {script['estimated_seconds']:.0f}s"
    )
