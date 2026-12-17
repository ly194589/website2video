"""edge-tts 提供方：零成本在线合成，附带 WordBoundary 时间戳。

edge-tts 依赖微软的在线语音服务（WebSocket over TLS）。网络不通时这里会给出
逐地址的 DNS / TCP / TLS 诊断结论，而不是静默降级成静音音轨。
"""
from __future__ import annotations

import asyncio
import os
import socket
import ssl
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

from ..media import MediaError, duration
from .base import TTSProvider, TTSResult, TTSUnavailable, concat_audio

HOST = "speech.platform.bing.com"
PORT = 443
_PROBE_TTL = 120.0
_PROBE_CACHE: tuple[float, dict] | None = None

LOCAL_CHECK_HINT = (
    "可本地验证：`python -m app.cli doctor --synth`（打印代理/每个地址的 DNS/TCP/TLS 明细）"
    "或 `edge-tts --text 你好 --write-media /tmp/edge.mp3`"
)


def proxy_url() -> str | None:
    """edge-tts 的出口代理；默认复用 HTTPS_PROXY，可用 W2V_TTS_PROXY 覆盖。"""
    return (
        os.environ.get("W2V_TTS_PROXY")
        or os.environ.get("HTTPS_PROXY")
        or os.environ.get("https_proxy")
        or None
    )



def resolve_addresses() -> list[str]:
    infos = socket.getaddrinfo(HOST, PORT, proto=socket.IPPROTO_TCP)
    addresses: list[str] = []
    for info in infos:
        address = info[4][0]
        if address not in addresses:
            addresses.append(address)
    # IPv4 排前面，输出更易读
    return sorted(addresses, key=lambda item: (":" in item, item))


def _probe_address(address: str, timeout: float) -> dict:
    started = time.time()
    item: dict[str, Any] = {
        "address": address,
        "tcp": False,
        "tls": False,
        "ms": 0,
        "error": None,
    }
    sock: socket.socket | None = None
    try:
        sock = socket.create_connection((address, PORT), timeout=timeout)
        item["tcp"] = True
        context = ssl.create_default_context()
        with context.wrap_socket(sock, server_hostname=HOST) as tls_sock:
            sock = None
            tls_sock.do_handshake()
        item["tls"] = True
    except ssl.SSLError as exc:
        item["error"] = f"TLS 握手失败：{exc}"
    except OSError as exc:
        item["error"] = f"{exc.__class__.__name__}: {exc}"
    finally:
        item["ms"] = int((time.time() - started) * 1000)
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
    return item


def _describe(items: list[dict], ok: bool) -> str:
    if ok:
        good = sum(1 for item in items if item["tcp"] and item["tls"])
        return f"{HOST}:{PORT} 可连通（{len(items)} 个地址中 {good} 个完成 TLS 握手）"
    parts = []
    for item in items:
        if item["tcp"] and not item["tls"]:
            parts.append(f"{item['address']} TCP 通但 TLS 失败")
        elif item["tcp"]:
            parts.append(f"{item['address']} 可连通")
        else:
            reason = item["error"] or "连接失败"
            if "timed out" in reason.lower():
                reason = "TCP 连接超时"
            elif "unreachable" in reason.lower():
                reason = "网络不可达"
            parts.append(f"{item['address']} {reason}")
    return f"{HOST}:{PORT} 不可达：" + "；".join(parts) if parts else f"{HOST}:{PORT} 不可达"


def _probe_via_proxy(proxy: str, timeout: float) -> dict:
    """经过 HTTP 代理做一次 HTTPS 请求，验证 CONNECT + TLS 是否可用。"""
    started = time.time()
    item: dict[str, Any] = {"proxy": proxy, "ok": False, "status": None, "ms": 0, "error": None}
    try:
        resp = requests.get(
            f"https://{HOST}/",
            proxies={"http": proxy, "https": proxy},
            timeout=timeout,
        )
        item["ok"] = True
        item["status"] = resp.status_code
    except requests.RequestException as exc:
        item["error"] = f"{exc.__class__.__name__}: {str(exc)[:160]}"
    item["ms"] = int((time.time() - started) * 1000)
    return item


def probe(force: bool = False, timeout: float = 3.0) -> dict:
    """对语音服务做连通性探测（有代理走代理，否则 DNS + TCP + TLS），缓存 2 分钟。"""
    global _PROBE_CACHE
    now = time.time()
    if not force and _PROBE_CACHE and now - _PROBE_CACHE[0] < _PROBE_TTL:
        return _PROBE_CACHE[1]

    checked_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    proxy = proxy_url()
    try:
        addresses = resolve_addresses()
    except OSError as exc:
        result = {
            "host": HOST,
            "port": PORT,
            "ok": False,
            "addresses": [],
            "proxy": proxy,
            "error": f"DNS 解析失败：{exc.__class__.__name__}: {exc}",
            "summary": f"DNS 解析失败，无法解析 {HOST}",
            "checked_at": checked_at,
        }
        _PROBE_CACHE = (now, result)
        return result

    if proxy:
        check = _probe_via_proxy(proxy, max(timeout, 4.0))
        result = {
            "host": HOST,
            "port": PORT,
            "ok": check["ok"],
            "addresses": [],
            "proxy": proxy,
            "proxy_check": check,
            "error": check["error"],
            "summary": (
                f"经代理 {proxy} 访问 {HOST}:{PORT} 成功"
                f"（HTTP {check['status']}，{check['ms']}ms）"
                if check["ok"]
                else f"经代理 {proxy} 访问 {HOST}:{PORT} 失败：{check['error']}（{check['ms']}ms）"
            ),
            "checked_at": checked_at,
        }
    else:
        items = [_probe_address(address, timeout) for address in addresses]
        ok = any(item["tcp"] and item["tls"] for item in items)
        result = {
            "host": HOST,
            "port": PORT,
            "ok": ok,
            "addresses": items,
            "proxy": None,
            "error": None,
            "summary": _describe(items, ok),
            "checked_at": checked_at,
        }
    _PROBE_CACHE = (now, result)
    return result


class EdgeTTSProvider(TTSProvider):
    name = "edge-tts"
    label = "edge-tts 在线语音"
    is_placeholder = False

    def available(self) -> tuple[bool, str]:
        try:
            import edge_tts  # noqa: F401
        except ImportError:
            return False, "未安装 edge-tts（pip install edge-tts）"
        result = probe()
        if result["ok"]:
            return True, ""
        return False, f"{result['summary']}。{LOCAL_CHECK_HINT}"

    def synthesize(
        self,
        scenes: list[dict[str, Any]],
        out_dir: Path,
        language: str,
        voice: str,
        timeout: float,
    ) -> TTSResult:
        try:
            import edge_tts
        except ImportError as exc:
            raise TTSUnavailable("未安装 edge-tts（pip install edge-tts）") from exc

        out_dir.mkdir(parents=True, exist_ok=True)
        segments: list[dict[str, Any]] = []
        files: list[Path] = []
        cursor = 0.0

        for index, scene in enumerate(scenes):
            text = (scene.get("text") or "").strip()
            if not text:
                continue
            audio_path = out_dir / f"seg_{index + 1:02d}.mp3"
            words = self._synth_one(edge_tts, text, voice, audio_path, timeout)
            try:
                seconds = duration(audio_path)
            except MediaError as exc:
                raise TTSUnavailable(f"读取音频时长失败：{exc}") from exc
            segments.append(
                {
                    "id": scene.get("id") or f"s{index + 1}",
                    "text": text,
                    "start": round(cursor, 2),
                    "end": round(cursor + seconds, 2),
                    "duration": round(seconds, 2),
                    "words": [
                        {
                            "text": w["text"],
                            "start": round(cursor + w["start"], 2),
                            "end": round(cursor + w["end"], 2),
                        }
                        for w in words
                    ],
                }
            )
            files.append(audio_path)
            cursor += seconds

        if not files:
            raise TTSUnavailable("没有可合成的台词")

        master = concat_audio(files, out_dir)
        return TTSResult(
            engine="edge-tts",
            is_placeholder=False,
            language=language,
            voice=voice,
            audio_path=master,
            total_duration=round(cursor, 2),
            segments=segments,
            note="edge-tts 实时合成，时间戳来自 WordBoundary。",
        )

    @staticmethod
    def _synth_one(edge_tts, text: str, voice: str, path: Path, timeout: float) -> list[dict]:
        boundaries: list[dict] = []

        async def _task() -> None:
            communicate = edge_tts.Communicate(
                text, voice, proxy=proxy_url(), boundary="WordBoundary"
            )
            with open(path, "wb") as fh:
                async for chunk in communicate.stream():
                    kind = chunk.get("type")
                    if kind == "audio":
                        fh.write(chunk.get("data", b""))
                    elif kind in ("WordBoundary", "SentenceBoundary"):
                        offset = chunk.get("offset", 0) / 10_000_000
                        span = chunk.get("duration", 0) / 10_000_000
                        boundaries.append(
                            {
                                "text": chunk.get("text", ""),
                                "start": offset,
                                "end": offset + span,
                            }
                        )

        try:
            asyncio.run(asyncio.wait_for(_task(), timeout=timeout))
        except TimeoutError as exc:
            raise TTSUnavailable(
                f"edge-tts 合成超时（{timeout:.0f}s）；{LOCAL_CHECK_HINT}"
            ) from exc
        except Exception as exc:
            failure = probe(force=True, timeout=2.0)
            raise TTSUnavailable(
                f"edge-tts 合成失败（{exc.__class__.__name__}: {str(exc)[:120]}）；"
                f"连通性：{failure['summary']}。{LOCAL_CHECK_HINT}"
            ) from exc
        if not path.exists() or path.stat().st_size == 0:
            raise TTSUnavailable("edge-tts 未返回音频数据（网络或音色名称可能有问题）")
        return boundaries
