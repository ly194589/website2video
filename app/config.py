"""website2video 全局配置。

所有外部依赖（模型、TTS）都通过环境变量切换，方便后续替换实现。
"""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("W2V_DATA_DIR", str(BASE_DIR / "data"))).resolve()
JOBS_DIR = DATA_DIR / "jobs"
ASSETS_DIR = DATA_DIR / "assets"
DB_PATH = DATA_DIR / "website2video.db"

STATIC_DIR = BASE_DIR / "app" / "static"
TEMPLATES_DIR = BASE_DIR / "app" / "templates"

# 画幅：首发版本只启用 16:9 横屏，9:16 / 1:1 参数已预留，后续补竖屏排版即可
ASPECT_PRESETS: dict[str, tuple[int, int]] = {
    "16:9": (1920, 1080),
    "9:16": (1080, 1920),
    "1:1": (1080, 1080),
}
DEFAULT_ASPECT = os.environ.get("W2V_ASPECT", "16:9")


def resolution(aspect: str | None = None) -> tuple[int, int]:
    return ASPECT_PRESETS.get((aspect or DEFAULT_ASPECT), ASPECT_PRESETS["16:9"])


def aspect_label(width: int, height: int) -> str:
    for name, size in ASPECT_PRESETS.items():
        if size == (width, height):
            return name
    return f"{width}:{height}"


WIDTH, HEIGHT = resolution()
FPS = 25

DEFAULT_TARGET_SECONDS = 60
MAX_TARGET_SECONDS = 300
MAX_PARAGRAPHS = 40
MAX_PAGE_BYTES = 5 * 1024 * 1024
HTTP_TIMEOUT = 25
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 website2video/0.1"
)

# 生成器：template-v1（默认占位）| llm（OpenAI 兼容接口，需配置下面三项）
SCRIPT_GENERATOR = os.environ.get("W2V_SCRIPT_GENERATOR", "template-v1")
LLM_BASE_URL = os.environ.get("W2V_LLM_BASE_URL", "")
LLM_API_KEY = os.environ.get("W2V_LLM_API_KEY", "")
LLM_MODEL = os.environ.get("W2V_LLM_MODEL", "")
# 大模型调用的读超时与重试次数（指数退避），只从环境变量读取
LLM_TIMEOUT = float(os.environ.get("W2V_LLM_TIMEOUT", "60"))
LLM_RETRIES = int(os.environ.get("W2V_LLM_RETRIES", "2"))

# TTS：auto / edge 只走 edge-tts（失败直接报错，不静默退化）；flite 为本地离线英文音色；silent 需显式指定
TTS_PROVIDER = os.environ.get("W2V_TTS_PROVIDER", "auto")
TTS_VOICE = os.environ.get("W2V_TTS_VOICE", "")
TTS_TIMEOUT = float(os.environ.get("W2V_TTS_TIMEOUT", "25"))
# ffmpeg flite 滤镜的内置音色（slt/kal/kal16/awb/rms）
FLITE_VOICE = os.environ.get("W2V_FLITE_VOICE", "slt")

WORKERS = int(os.environ.get("W2V_WORKERS", "2"))


def _pick_font(env_key: str, candidates: list[str]) -> str | None:
    override = os.environ.get(env_key)
    if override and Path(override).exists():
        return override
    for path in candidates:
        if Path(path).exists():
            return path
    return None


FONT_BOLD = _pick_font(
    "W2V_FONT_BOLD",
    [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "C:/Windows/Fonts/msyhbd.ttc",
        "C:/Windows/Fonts/msyh.ttc",
    ],
)
FONT_REGULAR = _pick_font(
    "W2V_FONT_REGULAR",
    [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/msyhbd.ttc",
    ],
)

# 烧字幕用 libass 的字体名，需与系统安装的字体族一致
ASS_FONT_NAME = os.environ.get("W2V_ASS_FONT", "Noto Sans CJK SC")


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
