"""脚本生成器接口。

后续接真实大模型时，只要新增一个实现并在 app/scriptgen/__init__.py 注册，
流水线其余部分无需改动。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class ScriptGenerationError(Exception):
    """生成失败，message 会展示到前端。"""


class ScriptGenerator(ABC):
    name: str = "base"
    label: str = "基础生成器"
    is_placeholder: bool = False

    @abstractmethod
    def generate(self, content: dict[str, Any], options: dict[str, Any]) -> dict[str, Any]:
        """输入 02_content.json 的内容，输出 03_script.json 结构。"""
