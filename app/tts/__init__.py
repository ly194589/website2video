"""TTS 提供方注册表。"""
from __future__ import annotations

from .base import TTSProvider, TTSResult, TTSUnavailable, default_voice
from .edge import EdgeTTSProvider
from .flite import FliteTTSProvider
from .silent import SilentTTSProvider

_PROVIDERS: dict[str, TTSProvider] = {
    provider.name: provider
    for provider in (EdgeTTSProvider(), FliteTTSProvider(), SilentTTSProvider())
}

# 默认只走真实合成：edge-tts 失败会直接报错并给出诊断，不再静默退化静音。
# silent 必须在任务参数或环境变量里显式指定。
_CHAINS = {
    "auto": ["edge-tts"],
    "edge": ["edge-tts"],
    "edge-tts": ["edge-tts"],
    "flite": ["flite"],
    "silent": ["silent"],
}

TTS_MODES = tuple(_CHAINS)


def provider_chain(mode: str | None = None) -> list[TTSProvider]:
    key = (mode or "auto").lower()
    if key not in _CHAINS:
        raise TTSUnavailable(
            f"未知 TTS 模式：{key}，可选 {', '.join(TTS_MODES)}"
        )
    return [_PROVIDERS[name] for name in _CHAINS[key]]


def list_providers() -> list[dict]:
    items = []
    for provider in _PROVIDERS.values():
        ok, reason = provider.available()
        items.append(
            {
                "name": provider.name,
                "label": provider.label,
                "placeholder": provider.is_placeholder,
                "available": ok,
                "reason": reason,
            }
        )
    return items


__all__ = [
    "TTS_MODES",
    "TTSProvider",
    "TTSResult",
    "TTSUnavailable",
    "default_voice",
    "provider_chain",
    "list_providers",
]
