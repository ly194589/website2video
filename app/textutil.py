"""文本处理工具：语种判定、分句、清洗、时长估算、字幕切分。"""
from __future__ import annotations

import math
import re

_CJK = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
_LATIN = re.compile(r"[A-Za-z]")
_URL = re.compile(r"https?://|www\.", re.I)
_EMOJI = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F000-\U0001F2FF]+"
)
_SPACE = re.compile(r"[ \t\u00a0\u3000]+")
_LEAD_NOISE = re.compile(r"^[\s\-–—•·*>#|、，,。.！!？?：:；;\"'“”‘’()（）\[\]【】]+")


def detect_language(text: str) -> str:
    cjk = len(_CJK.findall(text))
    latin = len(_LATIN.findall(text))
    if cjk == 0 and latin == 0:
        return "zh"
    return "zh" if cjk >= max(8, latin * 0.35) else "en"


def split_sentences(text: str) -> list[str]:
    text = _SPACE.sub(" ", str(text)).strip()
    if not text:
        return []
    if re.search(r"[。！？；]", text):
        parts = re.split(r"(?<=[。！？；])", text)
    else:
        parts = re.split(r"(?<=[.!?])\s+", text)
    return [p.strip() for p in parts if p and p.strip()]


def clean_for_speech(text: str) -> str:
    s = str(text)
    s = re.sub(r"\[\d+\]|【\d+】|\[citation needed\]", "", s, flags=re.I)
    s = re.sub(r"网址\s*\d*", "", s)
    s = re.sub(r"\((?:https?://|www\.)[^)]*\)", "", s, flags=re.I)
    s = re.sub(r"(?:https?://|www\.)\S+", "", s, flags=re.I)
    s = _EMOJI.sub("", s)
    s = s.replace("\u200b", "").replace("\ufeff", "")
    s = re.sub(r"\s*\n\s*", " ", s)
    s = _SPACE.sub(" ", s).strip()
    s = re.sub(r"[（(]\s*[，,、;；:：\s]*[）)]", "", s)
    s = _LEAD_NOISE.sub("", s)
    s = re.sub(r"([，,。.！!？?；;：:])\1+", r"\1", s)
    return s.strip()


def cjk_ratio(text: str) -> float:
    cjk = len(_CJK.findall(text))
    total = len(re.sub(r"\s", "", text)) or 1
    return cjk / total


def word_count(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9']+", text))


def estimate_speech_seconds(text: str, language: str | None = None) -> float:
    """按经验语速估算朗读时长（中文 4.4 字/秒，英文 2.6 词/秒）。"""
    lang = language or detect_language(text)
    if lang == "zh":
        units = len(_CJK.findall(text)) or len(text.strip())
        seconds = units / 4.4 + 0.35
    else:
        seconds = word_count(text) / 2.6 + 0.35
    return round(max(0.9, seconds), 2)


def has_url(text: str) -> bool:
    return bool(_URL.search(text))


def bigrams(text: str) -> set[str]:
    chars = re.sub(r"[\s\W_]+", "", text)
    if len(chars) < 2:
        return {chars} if chars else set()
    return {chars[i : i + 2] for i in range(len(chars) - 1)}


def similarity(a: str, b: str) -> float:
    ba, bb = bigrams(a), bigrams(b)
    if not ba or not bb:
        return 0.0
    return len(ba & bb) / len(ba | bb)


def wrap_subtitle_lines(text: str, language: str, limit: int) -> list[str]:
    """字幕折行：英文单词不拆开，最多两行，优先在标点处断开并尽量两行均衡。"""
    text = str(text).strip()
    if not text:
        return []
    units = re.findall(r"[A-Za-z0-9][A-Za-z0-9_.:+/%#@'’\-]*|\s+|.", text)

    def unit_width(unit: str) -> float:
        if unit.isspace():
            return 0.4
        return 1.0 if _CJK.search(unit) else len(unit) * 0.55

    widths = [unit_width(unit) for unit in units]
    total = sum(widths)
    if total <= limit * 1.1:
        return [text]

    best: tuple[float, int] | None = None
    cumulative = 0.0
    for index in range(len(units) - 1):
        cumulative += widths[index]
        rest = total - cumulative
        if cumulative > limit * 1.08 or cumulative < limit * 0.35:
            continue
        if rest > limit * 1.2:
            continue
        score = abs(cumulative - total / 2) * 0.5
        if rest < limit * 0.3:
            score += 5.0
        if units[index].strip() and units[index].strip()[-1] in "，,。.！!？?；;：:、）】」』":
            score -= 3.0
        elif units[index].isspace() or units[index + 1].isspace():
            score -= 4.2
        if units[index + 1].isspace():
            score += 1.2
        if best is None or score < best[0]:
            best = (score, index)

    if best is None:
        split = len(units)
        cumulative = 0.0
        for index, width in enumerate(widths):
            if cumulative + width > limit:
                split = index
                break
            cumulative += width
        best = (0.0, max(0, split - 1))

    split = best[1] + 1
    first = "".join(units[:split]).strip()
    second = "".join(units[split:]).strip()
    lines = [line for line in (first, second) if line]
    if len(lines) == 2 and all(ch in "”。！？，、；：,.!?;:" for ch in lines[1]):
        lines = [lines[0] + lines[1]]
    return lines


def split_subtitle_chunks(text: str, language: str, limit: int | None = None) -> list[str]:
    """把一句台词切成适合单行显示的字幕片段。

    以「显示宽度」为单位（中文 1，英文按 0.55 折算），英文单词/数字不会被拦腰截断，
    并优先在标点处断句。
    """
    limit = limit or (16 if language == "zh" else 36)
    text = str(text).strip()
    if not text:
        return []

    units = re.findall(r"[A-Za-z0-9][A-Za-z0-9_.:+/%#@'’\-]*|\s+|.", text)

    def unit_width(unit: str) -> float:
        if unit.isspace():
            return 0.4
        return 1.0 if _CJK.search(unit) else len(unit) * 0.55

    chunks: list[str] = []
    current: list[str] = []
    width = 0.0

    def flush() -> None:
        nonlocal current, width
        piece = "".join(current).strip()
        if piece:
            chunks.append(piece)
        current, width = [], 0.0

    for unit in units:
        part = unit_width(unit)
        is_punct = bool(re.fullmatch(r"[，,。.！!？?；;：:、）】」』…]+", unit))
        if is_punct:
            if current:
                current.append(unit)
                width += part
                if width >= limit * 0.5:
                    flush()
            elif chunks:
                chunks[-1] += unit
            else:
                current.append(unit)
                width += part
            continue
        if current and width + part > limit:
            flush()
        if part > limit:  # 超长单词兜底：按字符硬切
            for ch in unit:
                if current and width + 1 > limit:
                    flush()
                current.append(ch)
                width += 1
            continue
        current.append(unit)
        width += part
        if width >= limit * 0.92 and unit.endswith((".", "!", "?", ";", ":")):
            flush()
        elif math.ceil(width) >= limit:
            flush()
    flush()

    merged: list[str] = []
    for chunk in chunks:
        chunk_width = sum(unit_width(u) for u in chunk)
        if merged and chunk_width < 4 and sum(unit_width(u) for u in merged[-1]) + chunk_width <= limit:
            merged[-1] += chunk
        else:
            merged.append(chunk)
    return merged
