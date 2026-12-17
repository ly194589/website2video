"""阶段 1：抓取网页 HTML 并落盘。"""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

import requests

from .. import config
from ..db import now_iso
from .context import JobContext, StageError

NAME = "fetch"


def _validate_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        raise StageError("请填写网页链接")
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise StageError("链接格式不正确，需要 http/https 地址")
    try:
        infos = socket.getaddrinfo(parsed.hostname, None)
    except socket.gaierror:
        raise StageError(f"域名解析失败：{parsed.hostname}") from None
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise StageError("出于安全考虑，不允许抓取内网或本机地址")
    return url


def run(ctx: JobContext) -> str:
    url = _validate_url(ctx.url)
    ctx.url = url
    ctx.log(f"抓取 {url}")
    try:
        resp = requests.get(
            url,
            timeout=config.HTTP_TIMEOUT,
            headers={"User-Agent": config.USER_AGENT, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"},
            allow_redirects=True,
        )
    except requests.RequestException as exc:
        raise StageError(f"抓取失败：{exc.__class__.__name__} {exc}") from exc

    content_type = resp.headers.get("Content-Type", "")
    if resp.status_code >= 400:
        raise StageError(f"目标站点返回 HTTP {resp.status_code}")
    if "html" not in content_type.lower() and "xml" not in content_type.lower():
        raise StageError(f"目标不是网页（Content-Type: {content_type or '未知'}）")
    if len(resp.content) > config.MAX_PAGE_BYTES:
        raise StageError(f"页面过大（{len(resp.content) // 1024} KB），已超过 5MB 限制")

    if not resp.encoding or resp.encoding.lower() == "iso-8859-1":
        resp.encoding = resp.apparent_encoding or "utf-8"
    html = resp.text
    ctx.path("01_source.html").write_text(html, encoding="utf-8")
    meta = {
        "url": url,
        "final_url": resp.url,
        "status_code": resp.status_code,
        "content_type": content_type,
        "encoding": resp.encoding,
        "bytes": len(resp.content),
        "fetched_at": now_iso(),
    }
    ctx.write_json("01_source.json", meta)
    return f"HTTP {resp.status_code} · {len(html)} 字符 · {len(resp.content) // 1024} KB"
