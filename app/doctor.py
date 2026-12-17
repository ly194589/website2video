"""环境与连通性自检：部署或联调前先跑一遍，确认配置与外部依赖真实可用。

用法：
    python -m app.cli doctor                # 配置 + 依赖 + edge 连通性 + 大模型端点
    python -m app.cli doctor --synth        # 额外做一次真实 TTS 合成
    python -m app.cli doctor --llm-call     # 额外真实调用一次大模型
    python -m app.cli doctor --json         # 机器可读输出，便于存档
"""
from __future__ import annotations

import json
import re
import socket
import ssl
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

from . import config, media
from .scriptgen.llm import endpoint as llm_endpoint
from .tts import TTSUnavailable, default_voice, provider_chain
from .tts import edge as edge_service
from .tts.flite import FliteTTSProvider, flite_status

OK, WARN, FAIL, SKIP = "OK", "WARN", "FAIL", "SKIP"


def _row(name: str, status: str, detail: str, critical: bool = False) -> dict:
    return {"name": name, "status": status, "detail": detail, "critical": critical}


def _mask(secret: str) -> str:
    if not secret:
        return "（空）"
    return "****" + secret[-4:] if len(secret) > 8 else "****"


def _has_filter(output: str, name: str) -> bool:
    return any(re.match(rf"^\s*\S*\s*{name}\s", line) for line in output.splitlines())


def _check_config() -> list[dict]:
    rows: list[dict] = []
    generator = config.SCRIPT_GENERATOR
    llm_ready = bool(config.LLM_BASE_URL and config.LLM_API_KEY and config.LLM_MODEL)
    if generator == "llm":
        if llm_ready:
            rows.append(_row("脚本生成器", OK, "llm（OpenAI 兼容），已配置 base_url / model / api_key"))
        else:
            rows.append(
                _row(
                    "脚本生成器",
                    FAIL,
                    "W2V_SCRIPT_GENERATOR=llm 但缺少 W2V_LLM_BASE_URL / W2V_LLM_API_KEY / W2V_LLM_MODEL；"
                    "运行期会降级为模板并记录原因",
                    critical=True,
                )
            )
    else:
        rows.append(_row("脚本生成器", WARN, f"{generator}（模板占位，可切 llm）"))

    if config.LLM_BASE_URL:
        parsed = urlparse(config.LLM_BASE_URL)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            rows.append(_row("大模型配置", FAIL, f"W2V_LLM_BASE_URL 不是合法地址：{config.LLM_BASE_URL}", critical=True))
        else:
            rows.append(
                _row(
                    "大模型配置",
                    OK,
                    f"base_url={config.LLM_BASE_URL} · model={config.LLM_MODEL or '（空）'} · "
                    f"api_key={_mask(config.LLM_API_KEY)} · 超时 {config.LLM_TIMEOUT:.0f}s · "
                    f"重试 {config.LLM_RETRIES} 次",
                )
            )
    else:
        rows.append(_row("大模型配置", SKIP, "未设置 W2V_LLM_BASE_URL（当前走模板脚本）"))

    try:
        chain = provider_chain(config.TTS_PROVIDER)
        rows.append(
            _row(
                "TTS 模式",
                OK,
                f"{config.TTS_PROVIDER} → " + " → ".join(p.name for p in chain),
            )
        )
    except TTSUnavailable as exc:
        rows.append(_row("TTS 模式", FAIL, str(exc), critical=True))

    proxy = edge_service.proxy_url()
    rows.append(
        _row(
            "出口代理",
            OK if proxy else SKIP,
            f"HTTPS_PROXY={proxy}（LLM 与 edge-tts 共用）" if proxy else "未配置，直连外部服务",
        )
    )
    return rows


def _check_media() -> list[dict]:
    rows: list[dict] = []
    ffmpeg = media.which("ffmpeg")
    ffprobe = media.which("ffprobe")
    if not ffmpeg or not ffprobe:
        rows.append(_row("FFmpeg", FAIL, "缺少 ffmpeg 或 ffprobe，请先安装 FFmpeg", critical=True))
        return rows

    version = "ffmpeg"
    filters = ""
    encoders = ""
    try:
        version = media.run(["ffmpeg", "-version"], timeout=20).stdout.splitlines()[0]
        filters = media.run(["ffmpeg", "-hide_banner", "-filters"], timeout=20).stdout
        encoders = media.run(["ffmpeg", "-hide_banner", "-encoders"], timeout=20).stdout
    except media.MediaError as exc:
        rows.append(_row("FFmpeg", WARN, f"可执行但读取能力失败：{exc}"))
    rows.append(_row("FFmpeg", OK, version))

    capabilities = {
        "libass（烧字幕）": _has_filter(filters, "ass") if filters else False,
        "libx264（编码）": "libx264" in encoders if encoders else False,
        "flite（离线英文语音）": _has_filter(filters, "flite") if filters else False,
    }
    for name, supported in capabilities.items():
        rows.append(
            _row(
                f"FFmpeg {name}",
                OK if supported else WARN,
                "支持" if supported else "不支持（相关模式不可用）",
            )
        )

    for label, path in (("字幕字体（粗）", config.FONT_BOLD), ("字幕字体（常规）", config.FONT_REGULAR)):
        if path and Path(path).exists():
            rows.append(_row(label, OK, path))
        else:
            rows.append(
                _row(
                    label,
                    FAIL,
                    "未找到字体文件，请安装 Noto Sans CJK 或用 W2V_FONT_BOLD / W2V_FONT_REGULAR 指定",
                    critical=True,
                )
            )
    return rows


def _check_edge(synth: bool) -> tuple[list[dict], dict]:
    rows: list[dict] = []
    metrics: dict = {}
    try:
        import edge_tts

        version = getattr(edge_tts, "__version__", "unknown")
        rows.append(_row("edge-tts 依赖", OK, f"已安装（{version}）"))
    except ImportError:
        rows.append(_row("edge-tts 依赖", FAIL, "未安装，pip install edge-tts", critical=True))
        return rows + _check_flite(synth), metrics

    try:
        probe = edge_service.probe(force=True)
    except Exception as exc:  # 探测本身异常也视为不可用
        rows.append(_row("edge-tts 连通性", FAIL, f"探测异常：{exc.__class__.__name__}: {exc}", critical=True))
        return rows + _check_flite(synth), metrics
    metrics["edge"] = probe
    detail = probe["summary"]
    if not probe["ok"]:
        detail += f"。{edge_service.LOCAL_CHECK_HINT}"
    rows.append(
        _row(
            "edge-tts 连通性",
            OK if probe["ok"] else FAIL,
            detail,
            critical=True,
        )
    )

    if synth:
        if not probe["ok"]:
            rows.append(_row("edge-tts 试合成", SKIP, "网络不可达，跳过真实合成"))
        else:
            try:
                with tempfile.TemporaryDirectory(prefix="w2v-doctor-") as tmp:
                    result = edge_service.EdgeTTSProvider().synthesize(
                        [{"id": "s1", "text": "这是一次连通性自检。"}],
                        Path(tmp),
                        "zh",
                        default_voice("zh"),
                        config.TTS_TIMEOUT,
                    )
                    seconds = media.duration(result.audio_path)
                metrics["edge_synth_seconds"] = round(seconds, 2)
                rows.append(_row("edge-tts 试合成", OK, f"合成长度 {seconds:.2f}s（音色 {result.voice}）"))
            except (TTSUnavailable, media.MediaError) as exc:
                rows.append(_row("edge-tts 试合成", FAIL, str(exc), critical=True))

    return rows + _check_flite(synth), metrics


def _check_flite(synth: bool) -> list[dict]:
    rows: list[dict] = []
    ok, reason = flite_status()
    rows.append(
        _row(
            "flite 离线语音",
            OK if ok else WARN,
            "可用（仅英文音色 slt/kal/kal16/awb/rms）" if ok else reason,
        )
    )
    if synth and ok:
        try:
            with tempfile.TemporaryDirectory(prefix="w2v-doctor-") as tmp:
                result = FliteTTSProvider().synthesize(
                    [{"id": "s1", "text": "This is a local offline voice check."}],
                    Path(tmp),
                    "en",
                    config.FLITE_VOICE,
                    config.TTS_TIMEOUT,
                )
                seconds = media.duration(result.audio_path)
            rows.append(_row("flite 试合成", OK, f"合成长度 {seconds:.2f}s（音色 {result.voice}）"))
        except (TTSUnavailable, media.MediaError) as exc:
            rows.append(_row("flite 试合成", FAIL, str(exc)))
    return rows


def _tcp_tls(host: str, port: int, timeout: float = 4.0) -> tuple[bool, str]:
    started = time.time()
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except OSError as exc:
        return False, f"TCP 连接失败：{exc.__class__.__name__}: {exc}（{int((time.time() - started) * 1000)}ms）"
    try:
        context = ssl.create_default_context()
        with context.wrap_socket(sock, server_hostname=host):
            pass
    except (ssl.SSLError, OSError) as exc:
        return False, f"TCP 通但 TLS 失败：{exc}（{int((time.time() - started) * 1000)}ms）"
    return True, f"TCP+TLS 正常（{int((time.time() - started) * 1000)}ms）"


def _check_llm(call: bool) -> tuple[list[dict], dict]:
    rows: list[dict] = []
    metrics: dict = {}
    if not config.LLM_BASE_URL:
        return rows, metrics

    parsed = urlparse(config.LLM_BASE_URL)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return [_row("大模型端点", FAIL, f"地址不合法：{config.LLM_BASE_URL}", critical=True)], metrics
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    proxy = edge_service.proxy_url()
    if proxy:
        rows.append(
            _row(
                "大模型端点",
                OK,
                f"{parsed.hostname}:{port} 经代理 {proxy}（连通性以 /models 实际请求为准）",
            )
        )
    else:
        reachable, detail = _tcp_tls(parsed.hostname, port)
        rows.append(
            _row("大模型端点", OK if reachable else FAIL, f"{parsed.hostname}:{port} {detail}", critical=True)
        )
        if not reachable:
            return rows, metrics

    headers = {"Authorization": f"Bearer {config.LLM_API_KEY}"} if config.LLM_API_KEY else {}
    models_url = config.LLM_BASE_URL.rstrip("/") + "/models"
    try:
        resp = requests.get(models_url, headers=headers, timeout=(10, 20))
        metrics["llm_models_status"] = resp.status_code
        if resp.status_code == 200:
            rows.append(_row("大模型鉴权", OK, f"GET /models 200（{len(resp.text)} 字节）"))
        elif resp.status_code in (401, 403):
            rows.append(_row("大模型鉴权", FAIL, f"GET /models {resp.status_code}，请检查 W2V_LLM_API_KEY", critical=True))
        else:
            rows.append(
                _row(
                    "大模型鉴权",
                    WARN,
                    f"GET /models 返回 {resp.status_code}（部分兼容服务不实现该接口，可忽略）：{resp.text[:120]}",
                )
            )
    except requests.RequestException as exc:
        rows.append(
            _row(
                "大模型鉴权",
                FAIL,
                f"GET /models 请求失败：{exc.__class__.__name__}: {str(exc)[:160]}",
                critical=True,
            )
        )
        return rows, metrics

    if not call:
        return rows, metrics

    started = time.time()
    try:
        resp = requests.post(
            llm_endpoint(),
            headers={**headers, "Content-Type": "application/json"},
            json={
                "model": config.LLM_MODEL,
                "messages": [{"role": "user", "content": "只回复两个字：OK"}],
                "temperature": 0,
            },
            timeout=(10, config.LLM_TIMEOUT),
        )
        elapsed = int((time.time() - started) * 1000)
        metrics["llm_call_ms"] = elapsed
        if resp.status_code == 200:
            try:
                content = resp.json()["choices"][0]["message"]["content"]
            except (ValueError, KeyError, IndexError, TypeError):
                content = resp.text[:80]
            rows.append(_row("大模型试调用", OK, f"HTTP 200 · {elapsed}ms · 返回 {str(content).strip()[:40]}"))
        else:
            rows.append(
                _row(
                    "大模型试调用",
                    FAIL,
                    f"HTTP {resp.status_code} · {elapsed}ms · {resp.text[:160]}",
                    critical=True,
                )
            )
    except requests.RequestException as exc:
        rows.append(_row("大模型试调用", FAIL, f"{exc.__class__.__name__}: {exc}", critical=True))
    return rows, metrics


def run(synth: bool = False, llm_call: bool = False, as_json: bool = False) -> int:
    rows = _check_config()
    rows += _check_media()
    edge_rows, metrics = _check_edge(synth)
    rows += edge_rows
    llm_rows, llm_metrics = _check_llm(llm_call)
    rows += llm_rows
    metrics.update(llm_metrics)

    ok = not any(row["status"] == FAIL and row["critical"] for row in rows)
    if as_json:
        print(json.dumps({"ok": ok, "rows": rows, "metrics": metrics}, ensure_ascii=False, indent=2))
        return 0 if ok else 1

    print("website2video 自检")
    print(f"时间：{time.strftime('%Y-%m-%d %H:%M:%S')} · 数据目录：{config.DATA_DIR}")
    print("-" * 72)
    for row in rows:
        print(f"[{row['status']:<4}] {row['name']}：{row['detail']}")
    print("-" * 72)
    failed = [row for row in rows if row["status"] == FAIL]
    warned = [row for row in rows if row["status"] == WARN]
    if ok:
        print(f"结论：关键项通过（{len(warned)} 项提醒）")
    else:
        print(f"结论：{len(failed)} 项失败（{sum(1 for r in rows if r['status'] == FAIL and r['critical'])} 项阻断）")
        for row in rows:
            if row["status"] == FAIL:
                first_line = row["detail"].split("\n")[0]
                print(f"  - {row['name']}：{first_line[:240]}")
    return 0 if ok else 1
