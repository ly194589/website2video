"""阶段 2：解析正文，产出结构化内容（标题、描述、段落、封面图）。"""
from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from .. import config
from ..db import now_iso
from ..textutil import cjk_ratio, detect_language, word_count
from .context import JobContext, StageError

NAME = "extract"

_DROP = [
    "script", "style", "noscript", "nav", "footer", "header", "aside",
    "form", "iframe", "svg", "button", "select", "input", "video", "audio",
]
_ROOT_SELECTORS = [
    "article", "main", "[role=main]", ".post-content", ".article-content",
    ".article-body", ".entry-content", ".markdown-body", ".rich_media_content",
    ".content", "#content", ".post", ".article",
]
_BOILERPLATE = (
    "版权所有", "转载", "扫码", "关注我们", "点击关注", "订阅", "广告",
    "登录", "注册", "cookie", "all rights reserved", "subscribe", "sign up",
    "advertisement", "privacy policy", "terms of service",
)


def _meta(soup: BeautifulSoup, **attrs: str) -> str:
    tag = soup.find("meta", attrs=attrs)
    if tag and tag.get("content"):
        return tag["content"].strip()
    return ""


def _clean_title(raw: str, site: str) -> str:
    title = re.sub(r"\s+", " ", raw or "").strip()
    if site:
        for sep in (" | ", " - ", " – ", " — ", "_", " · "):
            if sep in title and title.split(sep)[-1].strip().lower() == site.strip().lower():
                title = title.split(sep)[0].strip()
    return title


def _pick_root(soup: BeautifulSoup):
    best, best_score = None, 0
    for selector in _ROOT_SELECTORS:
        try:
            nodes = soup.select(selector)
        except Exception:  # 个别选择器在旧版 soupsieve 不支持
            continue
        for node in nodes:
            score = sum(len(p.get_text(" ", strip=True)) for p in node.find_all(["p", "li"]))
            if score > best_score:
                best, best_score = node, score
    if best is None or best_score < 200:
        return soup.body or soup, False
    return best, True


def _link_ratio(tag) -> float:
    total = len(tag.get_text(" ", strip=True))
    if not total:
        return 1.0
    link_len = sum(len(a.get_text(" ", strip=True)) for a in tag.find_all("a"))
    return link_len / total


def _accept_text(text: str, lang_hint: str) -> bool:
    if not text:
        return False
    low = text.lower()
    if any(word in low for word in _BOILERPLATE):
        return False
    if lang_hint == "zh":
        if len(text) < 18 or cjk_ratio(text) < 0.45:
            return False
    else:
        if word_count(text) < 10:
            return False
    return True


def run(ctx: JobContext) -> str:
    html_path = ctx.path("01_source.html")
    if not html_path.exists():
        raise StageError("缺少 01_source.html，请先重跑 fetch 阶段")
    soup = BeautifulSoup(html_path.read_text(encoding="utf-8"), "lxml")
    for tag in soup.find_all(_DROP):
        tag.decompose()

    site_name = _meta(soup, property="og:site_name") or _meta(soup, name="application-name")
    host = urlparse(ctx.url).hostname or ""
    if not site_name:
        site_name = host.replace("www.", "")
    raw_title = (
        _meta(soup, property="og:title")
        or _meta(soup, name="twitter:title")
        or (soup.h1.get_text(" ", strip=True) if soup.h1 else "")
        or (soup.title.get_text(" ", strip=True) if soup.title else "")
        or host
    )
    title = _clean_title(raw_title, site_name) or host or "未命名页面"
    description = _meta(soup, property="og:description") or _meta(soup, name="description")

    root, isolated = _pick_root(soup)
    lang_hint = detect_language(title + " " + " ".join(
        p.get_text(" ", strip=True)[:80] for p in root.find_all("p")[:5]
    ))

    blocks: list[dict] = []
    seen: set[str] = set()
    collected_ids: set[int] = set()
    for tag in root.find_all(["h2", "h3", "p", "li", "blockquote"]):
        if any(id(parent) in collected_ids for parent in tag.parents):
            continue
        text = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip()
        if _link_ratio(tag) > 0.6:
            continue
        if not _accept_text(text, lang_hint):
            continue
        key = re.sub(r"\W+", "", text)[:50]
        if key in seen:
            continue
        seen.add(key)
        collected_ids.add(id(tag))
        blocks.append({"type": tag.name, "text": text})
        if len(blocks) >= config.MAX_PARAGRAPHS * 2:
            break

    if not blocks:
        raise StageError("没有解析到正文，可能是纯前端渲染页面，请换一个链接")

    paragraphs = [b for b in blocks if b["type"] != "h2" and b["type"] != "h3"]
    if len(paragraphs) < 2:
        paragraphs = blocks

    cover = _meta(soup, property="og:image") or _meta(soup, name="twitter:image")
    if not cover:
        for img in root.find_all("img"):
            src = img.get("src") or img.get("data-src") or ""
            if not src or src.startswith("data:"):
                continue
            width = img.get("width")
            if width and str(width).isdigit() and int(width) < 240:
                continue
            cover = urljoin(ctx.url, src)
            break
    if cover:
        cover = urljoin(ctx.url, cover)

    content = {
        "url": ctx.url,
        "title": title,
        "site_name": site_name,
        "description": re.sub(r"\s+", " ", description).strip(),
        "language": lang_hint,
        "cover_image": cover or None,
        "paragraphs": paragraphs[: config.MAX_PARAGRAPHS],
        "block_count": len(blocks),
        "char_count": sum(len(p["text"]) for p in paragraphs),
        "main_container_found": isolated,
        "extracted_at": now_iso(),
    }
    ctx.write_json("02_content.json", content)
    ctx.log(f"解析完成：{title}（{len(content['paragraphs'])} 段 / {content['char_count']} 字）")
    short_title = title if len(title) <= 26 else title[:26] + "…"
    return f"《{short_title}》· {len(content['paragraphs'])} 段 · {content['char_count']} 字"
