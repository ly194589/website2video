"""大模型脚本生成器（OpenAI 兼容接口，默认未启用）。

配置 W2V_LLM_BASE_URL / W2V_LLM_API_KEY / W2V_LLM_MODEL 并把
W2V_SCRIPT_GENERATOR 设为 llm 即可切换；输出结构与模板生成器一致。

调用侧包含：读超时（W2V_LLM_TIMEOUT）、失败重试（W2V_LLM_RETRIES，指数退避，
只重试网络错误 / 429 / 5xx）、响应结构与字段校验。密钥只从环境变量读取。
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

import requests

from .. import config
from ..textutil import detect_language, estimate_speech_seconds
from .base import ScriptGenerationError, ScriptGenerator

logger = logging.getLogger(__name__)

_PROMPT = """你是一名短视频口播文案编辑。请把下面的网页内容改写成一段{seconds}秒左右的中文口播稿。
要求：
1. 分 3-6 个镜头，第一个是开场钩子，最后一个是收尾和引导；
2. 每个镜头 1-2 句、口语化、不要出现“本文”“点击链接”这类书面语；
3. 不要编造原文没有的事实、数字和结论；
4. 只输出 JSON，格式：{{"scenes":[{{"kind":"intro|body|outro","text":"..."}}]}}

标题：{title}
摘要：{description}
正文：
{body}
"""

_MAX_SCENES = 8
_MAX_SCENE_CHARS = 500
_RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


class LLMError(ScriptGenerationError):
    """大模型调用或输出校验失败；kind 用于区分原因。"""

    def __init__(self, message: str, kind: str = "unknown") -> None:
        super().__init__(message)
        self.kind = kind


def endpoint() -> str:
    base = config.LLM_BASE_URL.strip().rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


def _classify_status(code: int, body: str) -> tuple[str, str]:
    snippet = re.sub(r"\s+", " ", body or "").strip()[:200]
    if code in (401, 403):
        return (
            "auth",
            f"鉴权失败（HTTP {code}），请确认 W2V_LLM_API_KEY 有效且有权访问该模型：{snippet}",
        )
    if code == 404:
        return (
            "endpoint",
            f"接口不存在（HTTP 404），请确认 W2V_LLM_BASE_URL 指向 OpenAI 兼容服务且带 /v1：{snippet}",
        )
    if code == 429:
        return "rate_limit", f"触发限流（HTTP 429）：{snippet}"
    if code >= 500:
        return "server", f"服务端错误（HTTP {code}）：{snippet}"
    return "http", f"HTTP {code}：{snippet}"


def _extract_content(payload: dict) -> str:
    """从 OpenAI 兼容响应里取出文本，兼容 content 为分段数组的实现。"""
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise LLMError("大模型输出结构校验失败：响应缺少 choices 数组", "format")
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if content is None:
        content = choices[0].get("text") if isinstance(choices[0], dict) else None
    if isinstance(content, list):
        content = "".join(
            str(part.get("text", "")) for part in content if isinstance(part, dict)
        )
    if not isinstance(content, str) or not content.strip():
        raise LLMError("大模型输出结构校验失败：message.content 为空", "format")
    return content.strip()


def _parse_json(raw: str) -> dict:
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.I | re.M).strip()
    try:
        return json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except ValueError:
                pass
    raise LLMError(f"大模型输出无法解析为 JSON：{text[:160]}", "format")


def _validate_scenes(parsed: Any) -> list[tuple[str, str]]:
    """校验并规整 scenes；结构不合法时直接报错，由上层决定是否降级。"""
    if not isinstance(parsed, dict):
        raise LLMError("输出结构校验失败：顶层不是 JSON 对象", "format")
    scenes = parsed.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        raise LLMError("输出结构校验失败：缺少非空的 scenes 数组", "format")

    cleaned: list[tuple[str, str]] = []
    for index, item in enumerate(scenes[:_MAX_SCENES]):
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        if len(text) > _MAX_SCENE_CHARS:
            raise LLMError(
                f"输出结构校验失败：第 {index + 1} 个镜头 {len(text)} 字，超过 {_MAX_SCENE_CHARS} 字上限",
                "format",
            )
        kind = str(item.get("kind") or "").strip().lower()
        if kind not in ("intro", "body", "outro"):
            kind = "intro" if index == 0 else "body"
        cleaned.append((kind, text))

    if len(cleaned) < 2:
        raise LLMError(
            f"输出结构校验失败：只解析出 {len(cleaned)} 个有效镜头（至少需要 2 个）", "format"
        )
    return cleaned


def _call(prompt: str) -> tuple[str, dict]:
    """带超时与重试的调用；返回 (文本内容, 调用元信息)。"""
    url = endpoint()
    headers = {
        "Authorization": f"Bearer {config.LLM_API_KEY}",
        "Content-Type": "application/json",
    }
    payload: dict[str, Any] = {
        "model": config.LLM_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.6,
        "response_format": {"type": "json_object"},
    }
    attempts_allowed = max(1, config.LLM_RETRIES + 1)
    json_mode = True
    last_error = ""
    last_kind = "network"
    started = time.time()

    for attempt in range(1, attempts_allowed + 1):
        retry_after: float | None = None
        try:
            resp = requests.post(
                url,
                headers=headers,
                json=payload,
                timeout=(10, config.LLM_TIMEOUT),
            )
        except requests.Timeout:
            last_error, last_kind = f"请求超时（读超时 {config.LLM_TIMEOUT:.0f}s）", "timeout"
        except requests.RequestException as exc:
            last_error = f"网络错误：{exc.__class__.__name__}: {str(exc)[:160]}"
            last_kind = "network"
        else:
            if resp.status_code == 200:
                try:
                    body = resp.json()
                except ValueError as exc:
                    raise LLMError(f"大模型返回的不是 JSON：{resp.text[:160]}", "format") from exc
                meta = {
                    "model": config.LLM_MODEL,
                    "attempts": attempt,
                    "elapsed_ms": int((time.time() - started) * 1000),
                    "json_mode": json_mode,
                    "endpoint": url,
                }
                return _extract_content(body), meta
            if (
                resp.status_code == 400
                and json_mode
                and "response_format" in (resp.text or "").lower()
            ):
                # 部分 OpenAI 兼容服务不支持 response_format，去掉后重试一次
                logger.warning("模型服务不支持 response_format，改为普通文本模式重试")
                json_mode = False
                payload.pop("response_format", None)
                last_error, last_kind = "服务不支持 response_format", "format"
            else:
                last_kind, message = _classify_status(resp.status_code, resp.text)
                if resp.status_code not in _RETRYABLE_STATUS:
                    raise LLMError(message, last_kind)
                last_error = message
                raw_retry = resp.headers.get("Retry-After", "")
                if raw_retry.strip().isdigit():
                    retry_after = min(15.0, float(raw_retry.strip()))

        if attempt < attempts_allowed:
            delay = retry_after if retry_after is not None else min(8.0, 1.5 * 2 ** (attempt - 1))
            logger.warning("大模型调用失败（第 %s 次）：%s，%.1fs 后重试", attempt, last_error, delay)
            time.sleep(delay)

    raise LLMError(
        f"大模型调用失败（已尝试 {attempts_allowed} 次）：{last_error}", last_kind
    )


class LLMScriptGenerator(ScriptGenerator):
    name = "llm"
    label = "大模型生成（OpenAI 兼容接口）"
    is_placeholder = False

    @staticmethod
    def configured() -> bool:
        return bool(config.LLM_BASE_URL and config.LLM_API_KEY and config.LLM_MODEL)

    def generate(self, content: dict[str, Any], options: dict[str, Any]) -> dict[str, Any]:
        if not self.configured():
            raise LLMError(
                "尚未配置大模型：请设置 W2V_LLM_BASE_URL / W2V_LLM_API_KEY / W2V_LLM_MODEL，"
                "或把 W2V_SCRIPT_GENERATOR 改回 template",
                "config",
            )
        try:
            seconds = int(options.get("target_seconds") or config.DEFAULT_TARGET_SECONDS)
        except (TypeError, ValueError):
            seconds = config.DEFAULT_TARGET_SECONDS

        body = "\n".join(p.get("text", "") for p in content.get("paragraphs") or [])[:6000]
        prompt = _PROMPT.format(
            seconds=seconds,
            title=content.get("title", ""),
            description=content.get("description", ""),
            body=body,
        )
        raw, meta = _call(prompt)
        scenes = _validate_scenes(_parse_json(raw))

        language = content.get("language") or detect_language(content.get("title", ""))
        cleaned: list[dict] = []
        for kind, text in scenes:
            cleaned.append(
                {
                    "id": f"s{len(cleaned) + 1}",
                    "kind": kind,
                    "text": text,
                    "est_seconds": estimate_speech_seconds(text, language),
                    "visual_hint": {"intro": "cover", "body": "points", "outro": "source"}.get(
                        kind, "points"
                    ),
                }
            )

        return {
            "generator": self.name,
            "generator_label": self.label,
            "is_placeholder": False,
            "language": language,
            "title": content.get("title"),
            "site_name": content.get("site_name"),
            "source_url": content.get("url"),
            "cover_image": content.get("cover_image"),
            "target_seconds": seconds,
            "estimated_seconds": round(sum(s["est_seconds"] for s in cleaned) + 0.5, 1),
            "scenes": cleaned,
            "narration": "\n".join(s["text"] for s in cleaned),
            "note": f"由 {config.LLM_MODEL} 生成",
            "llm": meta,
        }
