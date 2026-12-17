"""模板 + 规则改写生成器（当前默认占位实现）。

思路：分句 → 打散 → 按“段首、关键词命中、可读长度”打分 → 去重 → 按原文顺序拼成
「开场 / 要点 / 结尾」三段式口播稿。没有大模型也能产出结构完整、时长可控的稿子。
"""
from __future__ import annotations

import re
from typing import Any

from .. import config
from ..textutil import (
    bigrams,
    cjk_ratio,
    clean_for_speech,
    detect_language,
    estimate_speech_seconds,
    has_url,
    similarity,
    split_sentences,
    word_count,
)
from .base import ScriptGenerationError, ScriptGenerator

_BAD_WORDS = (
    "版权", "转载", "扫码", "关注我们", "点击", "订阅", "广告", "登录", "注册",
    "cookie", "all rights reserved", "subscribe", "sign up", "advertisement",
)
_CONNECTORS = ("但是", "不过", "所以", "因此", "那么", "另外", "其实", "实际上", "而且", "然后")
_BODY_PREFIX = ("", "其中，", "另外，", "更重要的是，")


class TemplateScriptGenerator(ScriptGenerator):
    name = "template-v1"
    label = "模板规则改写（占位）"
    is_placeholder = True

    def generate(self, content: dict[str, Any], options: dict[str, Any]) -> dict[str, Any]:
        title = (content.get("title") or "未命名页面").strip()
        paragraphs = [p.get("text", "") for p in content.get("paragraphs") or []]
        language = content.get("language") or detect_language(title)
        target = self._target_seconds(options)

        candidates = self._collect(paragraphs, title, language)
        picked = self._select(candidates, target, language, paragraphs)
        if not picked:
            raise ScriptGenerationError("正文信息量不足，无法生成口播脚本")

        scenes = self._compose(title, content.get("description") or "", picked, language)
        for index, scene in enumerate(scenes):
            scene["id"] = f"s{index + 1}"
            scene["est_seconds"] = estimate_speech_seconds(scene["text"], language)
            scene["visual_hint"] = {
                "intro": "cover",
                "body": "points",
                "outro": "source",
            }[scene["kind"]]

        estimated = round(sum(s["est_seconds"] for s in scenes) + 0.5, 1)
        return {
            "generator": self.name,
            "generator_label": self.label,
            "is_placeholder": True,
            "language": language,
            "title": title,
            "site_name": content.get("site_name"),
            "source_url": content.get("url"),
            "cover_image": content.get("cover_image"),
            "target_seconds": target,
            "estimated_seconds": estimated,
            "scenes": scenes,
            "narration": "\n".join(s["text"] for s in scenes),
            "note": "脚本由模板规则生成，仅用于跑通链路；接入大模型后替换 W2V_SCRIPT_GENERATOR=llm。",
        }

    # ---------- 内部实现 ----------

    @staticmethod
    def _target_seconds(options: dict[str, Any]) -> int:
        try:
            target = int(options.get("target_seconds") or config.DEFAULT_TARGET_SECONDS)
        except (TypeError, ValueError):
            target = config.DEFAULT_TARGET_SECONDS
        return max(20, min(config.MAX_TARGET_SECONDS, target))

    def _collect(self, paragraphs: list[str], title: str, language: str) -> list[dict]:
        keywords = bigrams(title)
        out: list[dict] = []
        for para_idx, para in enumerate(paragraphs):
            for sent_idx, sentence in enumerate(split_sentences(para)):
                text = clean_for_speech(sentence)
                if not self._usable(text, language):
                    continue
                score = self._score(text, keywords, para_idx, sent_idx, language)
                out.append(
                    {
                        "text": text,
                        "para": para_idx,
                        "sent": sent_idx,
                        "score": score,
                    }
                )
        out.sort(key=lambda item: item["score"], reverse=True)
        return out

    @staticmethod
    def _usable(text: str, language: str) -> bool:
        if not text:
            return False
        low = text.lower()
        if any(word in low for word in _BAD_WORDS) or has_url(text):
            return False
        digits = len(re.findall(r"\d", text))
        if len(text) and digits / len(text) > 0.35:
            return False
        if language == "zh":
            return 14 <= len(text) <= 150 and cjk_ratio(text) >= 0.5
        return 40 <= len(text) <= 420 and word_count(text) >= 8

    @staticmethod
    def _score(text: str, keywords: set[str], para_idx: int, sent_idx: int, language: str) -> float:
        score = 1.0
        if sent_idx == 0:
            score += 2.0
        score += max(0.0, 1.5 - para_idx * 0.12)
        overlap = len(bigrams(text) & keywords)
        score += min(2.0, overlap * 0.35)
        length = len(text) if language == "zh" else word_count(text)
        ideal = 30 if language == "zh" else 16
        score += 1.2 if length >= ideal * 0.6 else 0.3
        if any(word in text for word in ("我们", "小编", "笔者", "我觉得")):
            score -= 0.8
        if text.endswith(("？", "?")):
            score += 0.4
        return round(score, 3)

    def _select(self, candidates: list[dict], target: int, language: str, paragraphs: list[str]) -> list[dict]:
        budget = int(target * (4.4 if language == "zh" else 2.6) * 0.8)
        chosen: list[dict] = []
        used = 0
        for item in candidates:
            if len(chosen) >= 6:
                break
            if any(similarity(item["text"], c["text"]) > 0.5 for c in chosen):
                continue
            chosen.append(item)
            used += len(item["text"]) if language == "zh" else word_count(item["text"])
            if used >= budget:
                break
        if not chosen:
            # 兜底：无论质量如何，取前两段的第一句，保证链路不中断
            fallback: list[dict] = []
            for para_idx, para in enumerate(paragraphs[:3]):
                sentences = split_sentences(clean_for_speech(para))
                if sentences:
                    fallback.append(
                        {"text": sentences[0], "para": para_idx, "sent": 0, "score": 0.0}
                    )
            if not fallback:
                raise ScriptGenerationError("正文为空，无法生成口播脚本")
            return fallback[:2]
        chosen.sort(key=lambda item: (item["para"], item["sent"]))
        return chosen

    def _compose(self, title: str, description: str, picked: list[dict], language: str) -> list[dict]:
        scenes: list[dict] = []
        if language == "zh":
            intro = f"今天我们聊聊“{self._shorten_title(title, 38)}”。"
            desc = clean_for_speech(description)
            if 10 <= len(desc) <= 70 and similarity(desc, title) < 0.7:
                intro += desc if desc.endswith(("。", "！", "？")) else desc + "。"
            scenes.append({"kind": "intro", "text": intro})
            for idx, item in enumerate(picked):
                text = self._rewrite(item["text"], language)
                prefix = _BODY_PREFIX[idx] if idx < len(_BODY_PREFIX) else ""
                if prefix and not text.startswith(_CONNECTORS):
                    text = prefix + text
                scenes.append({"kind": "body", "text": text})
            scenes.append(
                {"kind": "outro", "text": "以上就是这段内容的核心要点。想看完整原文，可以访问来源页面。"}
            )
        else:
            intro = f"Here is a quick look at {self._shorten_title(title, 72)}."
            desc = clean_for_speech(description)
            if 20 <= len(desc) <= 160 and similarity(desc, title) < 0.7:
                intro += " " + (desc if desc.endswith((".", "!", "?")) else desc + ".")
            scenes.append({"kind": "intro", "text": intro})
            for item in picked:
                scenes.append({"kind": "body", "text": self._rewrite(item["text"], language)})
            scenes.append(
                {"kind": "outro", "text": "That is the short version. Check the source link for the full story."}
            )
        return scenes

    @staticmethod
    def _shorten_title(title: str, limit: int) -> str:
        """标题过长时在标点/空格处截断，避免把英文单词或数字切一半。"""
        title = re.sub(r"\s+", " ", title).strip()
        if len(title) <= limit:
            return title
        window = title[:limit]
        for sep in (" ", "：", "，", "、", "（", "·", "|", "-"):
            index = window.rfind(sep)
            if index >= int(limit * 0.55):
                return window[:index].rstrip("：，、·|- （") + "…"
        return window.rstrip("：，、·|- （") + "…"

    @staticmethod
    def _rewrite(text: str, language: str) -> str:
        text = clean_for_speech(text)
        # 去掉句首的口语连接词，避免拼接后逻辑跳跃
        changed = True
        while changed:
            changed = False
            for connector in _CONNECTORS:
                if text.startswith(connector) and len(text) > len(connector) + 8:
                    cut = len(connector)
                    if cut < len(text) and text[cut] in "，, ":
                        cut += 1
                    text = text[cut:].lstrip("，, ")
                    changed = True
        text = text.strip()
        if language == "zh":
            if not text.endswith(("。", "！", "？", "；")):
                text = text.rstrip("，,、：:") + "。"
        else:
            if not text.endswith((".", "!", "?", ";")):
                text = text.rstrip(",;:") + "."
        return text
