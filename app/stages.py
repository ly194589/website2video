"""流水线阶段定义，顺序即执行顺序。"""

STAGE_DEFS: list[tuple[str, str]] = [
    ("fetch", "抓取网页"),
    ("extract", "解析正文"),
    ("script", "生成脚本"),
    ("tts", "语音合成"),
    ("subtitle", "生成字幕"),
    ("render", "合成视频"),
]

STAGE_NAMES = [name for name, _ in STAGE_DEFS]
STAGE_TITLES = dict(STAGE_DEFS)


def stage_index(name: str) -> int:
    return STAGE_NAMES.index(name)
