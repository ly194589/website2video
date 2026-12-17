"""阶段 6：用 FFmpeg 合成视频（背景板 + 人物占位 + 字幕烧录 + 音轨）。

首发版本按 16:9 横屏排版；画幅由任务参数 aspect 决定，9:16 已预留版式，
后续补竖屏时只需调整 _build_poster 里的竖屏分支。
"""
from __future__ import annotations

import hashlib
import re
from functools import lru_cache
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from .. import config
from ..db import now_iso
from ..media import MediaError, ffprobe, run as run_command
from .context import JobContext, StageError

NAME = "render"

_PALETTES = [
    ((13, 27, 42), (27, 55, 74), (72, 149, 239)),
    ((24, 18, 43), (62, 35, 88), (236, 108, 116)),
    ((16, 26, 26), (24, 62, 58), (78, 205, 196)),
    ((28, 20, 12), (70, 46, 24), (255, 176, 59)),
]
_BADGE_COLOR = (255, 196, 92)


# ---------- 字体与图片小工具 ----------


@lru_cache(maxsize=8)
def _ttc_index(path: str) -> int:
    if not path.lower().endswith((".ttc", ".otc")):
        return 0
    for index in range(8):
        try:
            family = ImageFont.truetype(path, 20, index=index).getname()[0]
        except OSError:
            break
        if family.endswith(" SC"):
            return index
    return 0


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = config.FONT_BOLD if bold else config.FONT_REGULAR
    path = path or config.FONT_REGULAR or config.FONT_BOLD
    if not path:
        return ImageFont.load_default()
    return ImageFont.truetype(path, size, index=_ttc_index(path))


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_width: int, max_lines: int) -> list[str]:
    lines: list[str] = []
    current = ""
    is_cjk = bool(re.search(r"[\u4e00-\u9fff]", text))
    if is_cjk:
        # 英文/数字连写不拆开，避免出现「第42 / 2期」这种断行
        tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9_.:+/%#@'’\-]*|[^\s]", text)
        separator = ""
    else:
        tokens = text.split(" ")
        separator = " "
    for token in tokens:
        candidate = (current + separator + token).strip() if current else token
        if draw.textlength(candidate, font=font) <= max_width or not current:
            current = candidate
        else:
            lines.append(current)
            current = token
            if len(lines) == max_lines:
                break
    if current and len(lines) < max_lines:
        lines.append(current)
    joined = re.sub(r"\s", "", "".join(lines))
    if len(lines) == max_lines and len(joined) < len(re.sub(r"\s", "", text)):
        last = lines[-1]
        while last and draw.textlength(last + "…", font=font) > max_width:
            last = last[:-1]
        lines[-1] = last + "…"
    if is_cjk:
        # 避免行首出现收尾标点
        for index in range(1, len(lines)):
            if lines[index] and lines[index][0] in "）】」』，。！？、：；”’%" and len(lines[index - 1]) > 1:
                lines[index] = lines[index - 1][-1] + lines[index]
                lines[index - 1] = lines[index - 1][:-1]
    return lines


def _gradient(
    size: tuple[int, int], colors: tuple, accent: tuple, seed: int
) -> Image.Image:
    width, height = size
    top, bottom, _ = colors
    image = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(image)
    for y in range(height):
        ratio = y / max(1, height - 1)
        ease = ratio ** 0.85
        color = tuple(int(top[i] + (bottom[i] - top[i]) * ease) for i in range(3))
        draw.line([(0, y), (width, y)], fill=color)

    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow)
    cx = width * (0.3 + (seed % 40) / 100)
    cy = height * 0.3
    radius = int(max(width, height) * 0.3)
    glow_draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=(*accent, 58))
    glow = glow.filter(ImageFilter.GaussianBlur(int(max(width, height) * 0.09)))
    image = Image.alpha_composite(image.convert("RGBA"), glow)

    veil = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ImageDraw.Draw(veil).rectangle(
        [0, int(height * 0.62), width, height], fill=(0, 0, 0, 85)
    )
    return Image.alpha_composite(image, veil)


def _fetch_cover(url: str | None, target: Path, referer: str | None = None) -> Path | None:
    if not url:
        return None
    if target.exists():
        return target
    try:
        resp = requests.get(
            url,
            timeout=15,
            headers={"User-Agent": config.USER_AGENT, "Referer": referer or url},
        )
        if resp.status_code != 200 or len(resp.content) < 2048:
            return None
        from io import BytesIO

        image = Image.open(BytesIO(resp.content)).convert("RGB")
        if image.width < 320:
            return None
        image.save(target, "JPEG", quality=88)
        return target
    except Exception:
        return None


def _avatar_geometry(width: int, height: int) -> tuple[int, int, int]:
    """人物占位的位置与尺寸，与 ffmpeg overlay 保持一致。"""
    if width >= height:
        margin = round(width * 0.055)
        size = round(height * 0.235)
        return width - margin - size, round(height * 0.60), size
    size = 320
    return 690, 1180, size


def _draw_cover_card(
    canvas: Image.Image,
    draw: ImageDraw.ImageDraw,
    script: dict,
    cover: Path | None,
    box: tuple[int, int, int, int],
    accent: tuple,
    lang: str,
) -> None:
    x, y, w, h = box
    radius = max(18, round(w * 0.032))
    if cover:
        try:
            image = ImageOps.fit(
                Image.open(cover).convert("RGB"), (w, h), method=Image.LANCZOS, centering=(0.5, 0.42)
            )
            mask = Image.new("L", (w, h), 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=radius, fill=255)
            canvas.paste(image, (x, y), mask)
        except Exception:
            cover = None
    if not cover:
        draw.rounded_rectangle(
            [x, y, x + w, y + h],
            radius=radius,
            fill=(255, 255, 255, 18),
            outline=(255, 255, 255, 60),
            width=2,
        )
        initial = (script.get("title") or "W")[:2]
        big = _font(max(48, round(h * 0.23)), bold=True)
        tw = draw.textlength(initial, font=big)
        draw.text((x + w / 2 - tw / 2, y + h * 0.3), initial, font=big, fill=(*accent, 150))
        note = "来源页面未提供封面图" if lang == "zh" else "No cover image on this page"
        note_font = _font(max(18, round(h * 0.055)))
        tw = draw.textlength(note, font=note_font)
        draw.text(
            (x + w / 2 - tw / 2, y + h * 0.66), note, font=note_font, fill=(210, 216, 226)
        )
    draw.rounded_rectangle([x, y, x + w, y + h], radius=radius, outline=(*accent, 200), width=3)


def _build_poster(
    script: dict,
    tts: dict,
    cover: Path | None,
    out_path: Path,
    width: int,
    height: int,
) -> None:
    landscape = width >= height
    seed = int(hashlib.md5((script.get("title") or "w2v").encode()).hexdigest()[:6], 16)
    palette = _PALETTES[seed % len(_PALETTES)]
    accent = palette[2]

    canvas = _gradient((width, height), palette, accent, seed)
    decor = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(decor)

    lang = script.get("language") or "zh"
    site = (script.get("site_name") or "").strip()
    if len(site) > 26:
        site = site[:26] + "…"
    title = (script.get("title") or "").strip() or "未命名内容"
    scenes_count = len(script.get("scenes") or [])
    duration = float(tts.get("total_duration") or script.get("estimated_seconds") or 0)

    if landscape:
        margin = round(width * 0.055)
        site_y = round(height * 0.055)
        site_size = max(22, round(height * 0.03))
        draw.rounded_rectangle(
            [margin, site_y + 2, margin + 12, site_y + 40], radius=6, fill=accent
        )
        draw.text((margin + 30, site_y), site or "WEBSITE TO VIDEO", font=_font(site_size), fill=(206, 216, 228))

        title_font = _font(max(44, round(height * 0.076)), bold=True)
        line_h = round(title_font.size * 1.24)
        title_width = round(width * 0.45)
        lines = _wrap(draw, title, title_font, title_width, 3)
        info_font = _font(max(20, round(height * 0.024)))
        block_h = len(lines) * line_h + 22 + info_font.size + 8
        top = round(height * 0.15)
        y = top + max(0, (round(height * 0.80) - top - block_h) // 2)
        for line in lines:
            draw.text((margin, y), line, font=title_font, fill=(255, 255, 255))
            y += line_h

        info = (
            f"≈ {duration:.0f} 秒 · 中文 · {scenes_count} 个镜头"
            if lang == "zh"
            else f"≈ {duration:.0f}s · English · {scenes_count} scenes"
        )
        draw.text((margin + 2, y + 22), info, font=info_font, fill=(178, 190, 206))

        card_w = round(width * 0.395)
        card_h = round(card_w * 0.62)
        card_x = width - margin - card_w
        card_y = round(height * 0.15)
        _draw_cover_card(
            canvas, draw, script, cover,
            (card_x, card_y, card_w, card_h), accent, lang,
        )
        footer_size = max(16, round(height * 0.021))
        footer_y = height - round(height * 0.055)
        badge_font = _font(max(18, round(height * 0.023)), bold=True)
        badge_top = round(height * 0.05)
    else:
        margin = 80
        draw.rounded_rectangle([margin, 100, margin + 12, 148], radius=6, fill=accent)
        draw.text((margin + 32, 100), site or "WEBSITE TO VIDEO", font=_font(30), fill=(206, 216, 228))

        title_font = _font(76, bold=True)
        lines = _wrap(draw, title, title_font, 920, 3)
        block_height = len(lines) * 96 + 56 + 520
        y = 220 + max(0, (880 - block_height) // 2)
        for line in lines:
            draw.text((margin, y), line, font=title_font, fill=(255, 255, 255))
            y += 96

        card_top = y + 56
        _draw_cover_card(canvas, draw, script, cover, (margin, card_top, 920, 520), accent, lang)

        info_font = _font(30)
        info = (
            f"≈ {duration:.0f} 秒 · 中文 · {scenes_count} 个镜头"
            if lang == "zh"
            else f"≈ {duration:.0f}s · English · {scenes_count} scenes"
        )
        draw.text((margin + 4, card_top + 552), info, font=info_font, fill=(178, 190, 206))
        footer_size = 24
        footer_y = height - round(height * 0.048)
        badge_font = _font(26, bold=True)
        badge_top = 96

    draw.text(
        (margin, footer_y),
        "website2video · 首版预览" if lang == "zh" else "website2video · preview",
        font=_font(footer_size),
        fill=(255, 255, 255, 110),
    )

    if tts.get("is_placeholder"):
        text = "静音占位音轨" if lang == "zh" else "SILENT TTS · PLACEHOLDER"
        tw = draw.textlength(text, font=badge_font)
        box = (width - margin - tw - 40, badge_top, width - margin, badge_top + round(height * 0.048))
        draw.rounded_rectangle(box, radius=round(height * 0.024), fill=(*_BADGE_COLOR, 220))
        draw.text((box[0] + 20, box[1] + round(height * 0.008)), text, font=badge_font, fill=(38, 26, 6))

    Image.alpha_composite(canvas, decor).convert("RGB").save(out_path, "PNG")


def _avatar_placeholder() -> Path:
    path = config.ASSETS_DIR / "avatar_placeholder.png"
    if path.exists():
        return path
    config.ensure_dirs()
    size = 320
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        [4, 4, size - 5, size - 5],
        radius=64,
        fill=(255, 255, 255, 22),
        outline=(255, 255, 255, 110),
        width=3,
    )
    draw.ellipse([120, 52, 200, 132], fill=(255, 255, 255, 165))
    draw.ellipse([86, 146, 234, 250], fill=(255, 255, 255, 165))
    label = "人物占位"
    font = _font(28, bold=True)
    tw = draw.textlength(label, font=font)
    draw.text(((size - tw) / 2, 254), label, font=font, fill=(255, 255, 255, 235))
    hint = "AVATAR"
    small = _font(15)
    tw = draw.textlength(hint, font=small)
    draw.text(((size - tw) / 2, 290), hint, font=small, fill=(255, 255, 255, 150))
    image.save(path)
    return path


def run(ctx: JobContext) -> str:
    script = ctx.read_json("03_script.json")
    tts = ctx.read_json("04_tts.json")
    audio_rel = tts.get("audio")
    if not audio_rel:
        raise StageError("缺少音轨，请先重跑 tts 阶段")
    audio_path = ctx.path(audio_rel)
    if not audio_path.exists():
        raise StageError("音轨文件不存在，请先重跑 tts 阶段")

    total = float(tts.get("total_duration") or 0)
    if total <= 0:
        raise StageError("音轨时长异常，请先重跑 tts 阶段")
    duration = round(total + 0.6, 2)
    width, height = config.resolution(ctx.options.get("aspect"))

    cover = _fetch_cover(script.get("cover_image"), ctx.path("06_cover.jpg"), script.get("source_url"))
    poster = ctx.path("06_poster.png")
    _build_poster(script, tts, cover, poster, width, height)
    avatar = _avatar_placeholder()
    avatar_x, avatar_y, avatar_size = _avatar_geometry(width, height)
    bob = max(3, round(height * 0.004))

    # 背景放大 5% 后做轻微漂移，避免画面完全静止
    bg_w = round(width * 1.05 / 2) * 2
    bg_h = round(height * 1.05 / 2) * 2
    filter_complex = (
        f"[0:v]scale={bg_w}:{bg_h},"
        f"crop={width}:{height}:"
        "x='(iw-ow)/2+5*sin(t/3.5)':y='(ih-oh)/2+4*sin(t/2.7)',"
        "setsar=1[bg];"
        f"[1:v]scale={avatar_size}:{avatar_size},format=rgba,"
        "fade=t=in:st=0.4:d=0.8:alpha=1[av];"
        f"[bg][av]overlay=x={avatar_x}:y='{avatar_y}+{bob}*sin(2*PI*t/3)':eval=frame,"
        "format=yuv420p[v1];"
        "[v1]ass=05_subtitles.ass[v];"
        "[2:a]apad=pad_dur=0.6[a]"
    )
    output = ctx.path("06_video.mp4")
    cmd = [
        "ffmpeg", "-y",
        "-loop", "1", "-framerate", str(config.FPS), "-t", f"{duration}", "-i", str(poster),
        "-loop", "1", "-framerate", str(config.FPS), "-t", f"{duration}", "-i", str(avatar),
        "-i", str(audio_path),
        "-filter_complex", filter_complex,
        "-map", "[v]", "-map", "[a]",
        "-t", f"{duration}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart",
        str(output),
    ]
    ctx.log(f"开始渲染 {width}x{height}：" + " ".join(cmd[:6]) + " ...")
    try:
        run_command(cmd, cwd=ctx.dir, timeout=600)
    except MediaError as exc:
        raise StageError(f"FFmpeg 渲染失败：{exc}") from exc

    thumb = ctx.path("06_thumb.jpg")
    try:
        run_command(
            ["ffmpeg", "-y", "-ss", "1", "-i", str(output), "-frames:v", "1", "-vf", "scale=640:-2", str(thumb)],
            cwd=ctx.dir,
            timeout=60,
        )
    except MediaError:
        thumb = None

    try:
        info = ffprobe(output)
    except MediaError as exc:
        raise StageError(f"产物校验失败：{exc}") from exc
    video_stream = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
    audio_stream = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), {})
    if not video_stream or not audio_stream:
        raise StageError("产物缺少视频或音频轨道")

    try:
        subtitle = ctx.read_json("05_subtitles.json")
    except StageError:
        subtitle = {}
    alignment = subtitle.get("alignment") or {}

    payload = {
        "video": "06_video.mp4",
        "aspect": config.aspect_label(width, height),
        "resolution": f"{width}x{height}",
        "poster": "06_poster.png",
        "thumb": "06_thumb.jpg" if thumb else None,
        "cover": "06_cover.jpg" if cover else None,
        "duration": round(float(info.get("format", {}).get("duration") or duration), 2),
        "width": video_stream.get("width"),
        "height": video_stream.get("height"),
        "fps": video_stream.get("r_frame_rate"),
        "video_codec": video_stream.get("codec_name"),
        "audio_codec": audio_stream.get("codec_name"),
        "size_bytes": output.stat().st_size,
        "audio_duration": tts.get("total_duration"),
        "tts_engine": tts.get("engine"),
        "tts_voice": tts.get("voice"),
        "tts_placeholder": bool(tts.get("is_placeholder")),
        "script_generator": script.get("generator"),
        "script_placeholder": bool(script.get("is_placeholder")),
        "script_fallback": script.get("fallback"),
        "subtitle": {
            "cue_count": subtitle.get("cue_count"),
            "coverage": subtitle.get("coverage"),
            "alignment_method": alignment.get("method"),
            "alignment_mean_ms": alignment.get("mean_abs_ms"),
            "alignment_max_ms": alignment.get("max_abs_ms"),
            "within_150ms_ratio": alignment.get("within_150ms_ratio"),
        },
        "avatar_placeholder": True,
        "rendered_at": now_iso(),
    }
    ctx.write_json("06_render.json", payload)
    ctx.log(
        f"渲染完成：{payload['width']}x{payload['height']} · {payload['duration']}s · "
        f"{payload['size_bytes'] / 1024 / 1024:.2f}MB"
    )
    return (
        f"{width}x{height} · {payload['duration']:.1f}s · "
        f"{payload['size_bytes'] / 1024 / 1024:.1f}MB · {payload['video_codec']}/{payload['audio_codec']}"
    )
