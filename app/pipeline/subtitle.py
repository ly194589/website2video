"""阶段 5：根据语音时间轴生成字幕（SRT 供下载，ASS 供烧录）。"""
from __future__ import annotations

import re
from typing import Any

from .. import config
from ..textutil import split_subtitle_chunks, wrap_subtitle_lines
from .context import JobContext, StageError

NAME = "subtitle"

_ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},{font_size},&H00FFFFFF,&H000000FF,&H00141414,&H78000000,1,0,0,0,100,100,0.6,0,1,4,1,2,{margin_x},{margin_x},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _style(width: int, height: int, language: str) -> dict[str, int]:
    """按画幅给出字幕字号与安全边距（横屏 16:9 / 竖屏 9:16 各一套）。"""
    if width >= height:
        font_size, margin_v, margin_x = 58, 96, 420
    else:
        font_size, margin_v, margin_x = 56, 175, 70
    line_limit = max(10, int((width - 2 * margin_x) / font_size))
    if language != "zh":
        line_limit = max(18, int(line_limit * 1.8))
    return {
        "font_size": font_size,
        "margin_v": margin_v,
        "margin_x": margin_x,
        "line_limit": line_limit,
    }


def _srt_time(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _ass_time(seconds: float) -> str:
    cs = int(round(seconds * 100))
    h, cs = divmod(cs, 360_000)
    m, cs = divmod(cs, 6_000)
    s, cs = divmod(cs, 100)
    return f"{h:d}:{m:02d}:{s:02d}.{cs:02d}"


def _ass_text(text: str, language: str, line_limit: int) -> str:
    lines = wrap_subtitle_lines(text, language, line_limit)
    escaped = [
        line.replace("\\", "＼").replace("{", "（").replace("}", "）") for line in lines
    ]
    return "\\N".join(escaped)


def _word_index(words: list[dict], text: str) -> tuple[str, list[tuple[int, int, float]]]:
    """把词级时间戳映射到「去掉空白后的字符区间」，返回 (压缩文本, [(起, 止, 秒)])。"""
    compact = re.sub(r"\s+", "", text)
    entries: list[tuple[int, int, float]] = []
    cursor = 0
    for word in words:
        token = re.sub(r"\s+", "", str(word.get("text") or ""))
        if not token:
            continue
        found = compact.find(token, cursor)
        begin = found if found >= 0 else cursor
        cursor = begin + len(token)
        entries.append((begin, cursor, float(word.get("start") or 0.0)))
    return compact, entries


def _word_start(
    compact: str,
    entries: list[tuple[int, int, float]],
    chunk: str,
    search_from: int,
) -> tuple[float | None, int]:
    """找到某个字幕片段对应的第一个词级起点，并返回下一次搜索位置。"""
    token = re.sub(r"\s+", "", chunk)
    if not token:
        return None, search_from
    index = compact.find(token, search_from)
    if index < 0:
        index = search_from
    next_search = index + len(token)
    for begin, end, seconds in entries:
        if begin <= index < end:
            return seconds, next_search
    for begin, _, seconds in entries:
        if begin >= index:
            return seconds, next_search
    return None, next_search


def _scene_events(
    segment: dict[str, Any], language: str, line_limit: int
) -> tuple[list[dict[str, Any]], list[float]]:
    """生成一条台词的字幕事件；有词级时间戳时返回吸附前的对齐偏差（毫秒）。"""
    text = (segment.get("text") or "").strip()
    start = float(segment.get("start") or 0)
    end = float(segment.get("end") or start + 1)
    if not text or end <= start:
        return [], []
    chunks = split_subtitle_chunks(text, language, line_limit)
    if not chunks:
        return [], []
    compact, entries = _word_index(segment.get("words") or [], text)
    total_units = sum(max(1, len(chunk)) for chunk in chunks)
    events: list[dict[str, Any]] = []
    deviations: list[float] = []
    cursor = start
    search_from = 0
    for index, chunk in enumerate(chunks):
        if index == len(chunks) - 1:
            chunk_end = end
        else:
            span = (end - start) * max(1, len(chunk)) / total_units
            chunk_end = min(end - 0.15, cursor + max(0.85, span))
        if chunk_end <= cursor:
            chunk_end = min(end, cursor + 0.85)
        event = {"start": round(cursor, 2), "end": round(chunk_end, 2), "text": chunk}
        if entries:
            target, search_from = _word_start(compact, entries, chunk, search_from)
            if target is not None:
                snapped = min(max(target, start), end - 0.25)
                deviations.append(abs(snapped - cursor) * 1000)
                event["start"] = round(snapped, 2)
        events.append(event)
        cursor = chunk_end

    if deviations:
        # 吸附后保证起点递增、时长不小于 0.3s
        for index in range(len(events) - 1):
            if events[index]["start"] < events[index + 1]["start"]:
                events[index]["end"] = events[index + 1]["start"]
        events[-1]["end"] = round(end, 2)
        events = [event for event in events if event["end"] - event["start"] >= 0.3]
    return events, deviations


def run(ctx: JobContext) -> str:
    script = ctx.read_json("03_script.json")
    tts = ctx.read_json("04_tts.json")
    language = script.get("language") or "zh"
    width, height = config.resolution(ctx.options.get("aspect"))
    style = _style(width, height, language)
    # 一条字幕最多两行，因此按单行宽度的 1.8 倍切分
    chunk_limit = max(style["line_limit"] + 2, round(style["line_limit"] * 1.8))

    events: list[dict[str, Any]] = []
    deviations: list[float] = []
    for segment in tts.get("segments") or []:
        segment_events, segment_deviations = _scene_events(segment, language, chunk_limit)
        deviations.extend(segment_deviations)
        for event in segment_events:
            if event["end"] - event["start"] < 0.3:
                continue
            events.append(event)
    if not events:
        raise StageError("没有生成任何字幕，请检查脚本与语音时间轴")

    audio_duration = float(tts.get("total_duration") or 0) or events[-1]["end"]
    cue_seconds = sum(event["end"] - event["start"] for event in events)
    if deviations:
        alignment = {
            "method": "word-timestamps",
            "samples": len(deviations),
            "mean_abs_ms": round(sum(deviations) / len(deviations), 1),
            "max_abs_ms": round(max(deviations), 1),
            "within_150ms_ratio": round(
                sum(1 for value in deviations if value <= 150) / len(deviations), 3
            ),
        }
        note = "字幕起点已按词级时间戳吸附；偏差统计的是吸附前的插值误差。"
    else:
        alignment = {
            "method": "estimated",
            "samples": 0,
            "mean_abs_ms": None,
            "max_abs_ms": None,
            "within_150ms_ratio": None,
        }
        note = "音轨没有词级时间戳，字幕时间按音频实测时长与字符比例分配，偏差无法测量。"

    metrics = {
        "cue_count": len(events),
        "audio_duration": round(audio_duration, 2),
        "cue_seconds": round(cue_seconds, 2),
        "coverage": round(min(1.0, cue_seconds / audio_duration), 3) if audio_duration else None,
        "alignment": alignment,
        "aspect": config.aspect_label(width, height),
        "resolution": f"{width}x{height}",
        "font_size": style["font_size"],
        "line_limit": style["line_limit"],
        "note": note,
    }
    ctx.write_json("05_subtitles.json", metrics)

    srt_lines = []
    for index, event in enumerate(events, start=1):
        shown = "\n".join(wrap_subtitle_lines(event["text"], language, style["line_limit"]))
        srt_lines.append(
            f"{index}\n{_srt_time(event['start'])} --> {_srt_time(event['end'])}\n{shown}\n"
        )
    srt_path = ctx.path("05_subtitles.srt")
    srt_path.write_text("\n".join(srt_lines), encoding="utf-8")

    ass_lines = [
        _ASS_HEADER.format(
            width=width,
            height=height,
            font=config.ASS_FONT_NAME,
            font_size=style["font_size"],
            margin_v=style["margin_v"],
            margin_x=style["margin_x"],
        )
    ]
    for event in events:
        ass_lines.append(
            "Dialogue: 0,{start},{end},Default,,0,0,0,,{{\\fad(80,90)}}{text}\n".format(
                start=_ass_time(event["start"]),
                end=_ass_time(event["end"]),
                text=_ass_text(event["text"], language, style["line_limit"]),
            )
        )
    ass_path = ctx.path("05_subtitles.ass")
    ass_path.write_text("".join(ass_lines), encoding="utf-8")

    ctx.log(
        f"字幕生成：{len(events)} 条（{ass_path.name} / {srt_path.name}，{width}x{height}）"
        f" · 覆盖率 {metrics['coverage']} · 对齐 {alignment['method']}"
        + (
            f" 平均 {alignment['mean_abs_ms']}ms / 最大 {alignment['max_abs_ms']}ms"
            if alignment["samples"]
            else ""
        )
    )
    alignment_text = (
        f"对齐偏差 平均 {alignment['mean_abs_ms']}ms"
        if alignment["samples"]
        else "按比例估算"
    )
    return (
        f"{len(events)} 条字幕 · {width}x{height} · {events[-1]['end']:.1f}s · "
        f"{alignment_text}"
    )
