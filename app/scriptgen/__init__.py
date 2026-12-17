"""脚本生成器注册表。"""
from __future__ import annotations

from typing import Any

from .. import config
from .base import ScriptGenerationError, ScriptGenerator
from .llm import LLMScriptGenerator
from .template import TemplateScriptGenerator

_GENERATORS: dict[str, ScriptGenerator] = {
    generator.name: generator for generator in (TemplateScriptGenerator(), LLMScriptGenerator())
}


_ALIASES = {"template": "template-v1", "rule": "template-v1"}


def get_generator(name: str | None = None) -> ScriptGenerator:
    key = name or config.SCRIPT_GENERATOR
    key = _ALIASES.get(key, key)
    if key not in _GENERATORS:
        raise ScriptGenerationError(
            f"未知脚本生成器：{key}，可选 {', '.join(_GENERATORS)}"
        )
    return _GENERATORS[key]


def list_generators() -> list[dict[str, Any]]:
    return [
        {
            "name": generator.name,
            "label": generator.label,
            "placeholder": generator.is_placeholder,
            "configured": True if generator.is_placeholder else LLMScriptGenerator.configured(),
        }
        for generator in _GENERATORS.values()
    ]
