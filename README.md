# website2video（首版）

把网页正文变成一条带字幕和人物占位的口播视频。首发版本只做 **16:9 横屏（1920×1080）**，竖屏参数已预留。

流程：输入链接 → 抓取网页 → 解析正文 → 生成口播脚本 → 语音合成 → 生成字幕 → FFmpeg 合成 MP4。六个阶段各自落盘，可单独重跑。

当前能力状态：**已用真实账号完成联调**——脚本由 OpenAI 兼容大模型生成（本次为星辰 `Xing4.1-Preview`），语音由 edge-tts 实时合成（WordBoundary 词级时间戳），并在沙箱出口代理下验证通过。同时保留本地 `flite` 离线英文音色与显式 `silent` 占位。人物层仍是占位图。

## 环境要求

- Python 3.10+
- FFmpeg（需带 libx264、libass、freetype；`ffmpeg -version` 可查看）
- 中文字体：默认使用 Noto Sans CJK SC，可通过 `W2V_FONT_BOLD` / `W2V_FONT_REGULAR` / `W2V_ASS_FONT` 覆盖
- 网络：抓取网页需要；edge-tts 需要能访问 `speech.platform.bing.com:443`（TCP + TLS）。若机器只能通过出口代理上网，设置 `HTTPS_PROXY`（或 `W2V_TTS_PROXY`），LLM 请求与 edge-tts 都会复用该代理
- 可选：FFmpeg 编译了 libflite 时可用本地离线英文语音（`python -m app.cli doctor` 会检查）

## 安装与启动

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
# 或者：./run.sh
```

打开 http://localhost:8000 ：粘贴链接、选时长和音色 → 生成视频 → 查看阶段进度 → 预览/下载 MP4。
数据库与产物都在 `data/`（SQLite + 每任务一个目录），删除 `data/` 即可重置。

## 部署（容器）

本服务依赖 FFmpeg（libx264 / libass）、中文字体、可写的本地磁盘和进程内后台队列，因此按容器部署，不使用 Vercel Serverless。`Dockerfile` 已装好运行时依赖，镜像内数据目录固定为 `/data`。

```bash
cp .env.example .env               # 填模型配置；不要提交 .env
docker compose up -d --build
curl -s localhost:8000/api/meta    # 应返回 ffmpeg.available=true
```

- **持久化**：`/data` 存放 SQLite 与每个任务的产物，生产环境必须挂载持久卷；不挂载时重启会丢失任务记录与成品。
- **端口**：读取 `$PORT`（默认 8000）。前端页面、API、`/files` 成品下载由同一个进程提供，**同源，无需配置接口地址**。放在 Nginx / 自定义域名后时，把 `/`、`/api/*`、`/files/*`、`/static/*` 反代到该端口即可。
- **平台**：Railway 可直接识别 `Dockerfile`，Volume 挂到 `/data`；Render 选 Docker，Persistent Disk 需 Starter 及以上；Fly.io 先用 `fly volumes create` 建卷再挂到 `/data`。1080p 渲染建议内存 ≥ 1GB。
- **环境变量**：见 `.env.example` 与下一节表格；`W2V_LLM_API_KEY` 只在平台后台注入。

## 配置（全部从环境变量读取）

`.env` 不会被应用自身加载，只用于 `docker compose`（`env_file`）；手工运行时用 shell `export`、`run.sh` 或进程管理器注入。密钥不要写进仓库。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `W2V_DATA_DIR` | `./data` | 数据目录 |
| `W2V_WORKERS` | `2` | 并发任务数 |
| `W2V_ASPECT` | `16:9` | 默认画幅，`9:16` / `1:1` 已预留 |
| `W2V_SCRIPT_GENERATOR` | `template-v1` | `template-v1` / `llm` |
| `W2V_LLM_BASE_URL` | 空 | OpenAI 兼容地址，如 `https://api.openai.com/v1`（也接受完整的 `/chat/completions`） |
| `W2V_LLM_API_KEY` | 空 | 接口密钥，只在服务端使用 |
| `W2V_LLM_MODEL` | 空 | 模型名 |
| `W2V_LLM_TIMEOUT` | `60` | 读超时（秒）；连接超时固定 10 秒 |
| `W2V_LLM_RETRIES` | `2` | 失败重试次数（只重试网络错误 / 429 / 5xx，指数退避） |
| `W2V_TTS_PROVIDER` | `auto` | `auto` / `edge` / `flite` / `silent`；`auto` 只走 edge-tts |
| `W2V_TTS_VOICE` | 按语种自动 | edge 音色，如 `zh-CN-XiaoxiaoNeural`；flite 音色见下 |
| `W2V_TTS_TIMEOUT` | `25` | 单段合成超时（秒） |
| `W2V_TTS_PROXY` | 复用 `HTTPS_PROXY` | edge-tts 的出口代理；不设置则用系统 `HTTPS_PROXY` / `https_proxy` |
| `W2V_FLITE_VOICE` | `slt` | flite 音色：`slt` / `kal` / `kal16` / `awb` / `rms` |
| `W2V_FONT_BOLD` / `W2V_FONT_REGULAR` | 自动探测 | 渲染用字体文件 |
| `W2V_ASS_FONT` | `Noto Sans CJK SC` | 烧字幕的 ASS 字体族名 |

本次联调使用的配置（密钥不要提交，只在运行时注入）：

```bash
export W2V_SCRIPT_GENERATOR=llm
export W2V_LLM_BASE_URL=https://api-maas.teleai.com.cn/v1
export W2V_LLM_API_KEY=...            # 运行期注入，仓库内不要出现
export W2V_LLM_MODEL=Xing4.1-Preview  # 也可用 Xing4.0-29B-A4B / TeleChat3-438B-A24B
export HTTPS_PROXY=http://127.0.0.1:18080   # 仅当前沙箱需要；本机直连可不设
python -m app.cli doctor --llm-call --synth
```

## 自检：`doctor`

```bash
python -m app.cli doctor            # 配置、ffmpeg/字体、edge DNS/TCP/TLS、大模型端点
python -m app.cli doctor --synth    # 额外真实合成一段 TTS（edge 与 flite 各一段）
python -m app.cli doctor --llm-call # 额外真实调用一次大模型（会消耗少量额度）
python -m app.cli doctor --json     # 结构化输出，便于存档/对比
```

- 每项输出 `[OK] / [WARN] / [FAIL] / [SKIP]`，关键项失败时退出码为 1。
- 未配置代理时，edge 检查会列出每个解析到的地址（IPv4/IPv6）的 TCP、TLS 结果与耗时；配置了 `HTTPS_PROXY` / `W2V_TTS_PROXY` 时改为经代理做一次 HTTPS 探测，并在输出里标明代理地址。
- 大模型端点在有代理时同样走代理请求 `/models`，用真实 HTTP 状态判断连通性与鉴权（401/403 会明确提示检查 key）。
- 密钥只打印后 4 位（`****abcd`）。
- 本仓库归档的完整输出：[docs/doctor-real.log](docs/doctor-real.log) / [docs/doctor.json](docs/doctor.json)。

## 示例流程（命令行，不依赖前端）

```bash
# 完整跑一次，产物在 data/jobs/<job_id>/06_video.mp4
.venv/bin/python -m app.cli run "https://example.com" --target 45

# 指定真实模型 + edge-tts
.venv/bin/python -m app.cli run "https://example.com" --target 45 --generator llm --tts auto

# 本地离线验证（英文页面 + flite 真实音轨，不依赖外网语音服务）
.venv/bin/python -m app.cli run "https://www.w3.org/WAI/" --target 30 --tts flite

# 对已有任务从某个阶段重跑（会重跑该阶段及其后续阶段）
.venv/bin/python -m app.cli rerun <job_id> --from-stage subtitle
```

接口方式提交（默认 16:9，`aspect` 可传 `9:16` 预留）：

```bash
curl -X POST localhost:8000/api/jobs -H 'Content-Type: application/json' \
  -d '{"url":"https://example.com/article","target_seconds":45,"script_generator":"llm"}'
```

主要接口：`GET /api/meta`、`POST /api/jobs`、`GET /api/jobs`、`GET /api/jobs/{id}`、
`POST /api/jobs/{id}/rerun`、`GET /api/jobs/{id}/download`、`GET /api/jobs/{id}/log`、`DELETE /api/jobs/{id}`。

## 阶段与产物

| 阶段 | 产物（`data/jobs/<id>/`） | 说明 |
| --- | --- | --- |
| fetch | `01_source.html` / `01_source.json` | 抓取 HTML，记录状态码、编码、大小 |
| extract | `02_content.json` | 标题、站点、描述、正文段落、封面图 |
| script | `03_script.json` | 按镜头拆分的口播稿；大模型降级时含 `fallback` / `llm_error` |
| tts | `04_audio/audio.m4a` / `04_tts.json` | 音轨 + 每段起止时间 + 实测时长 + 时间轴来源 |
| subtitle | `05_subtitles.srt` / `05_subtitles.ass` / `05_subtitles.json` | SRT 供下载、ASS 用于烧录、JSON 记录指标 |
| render | `06_poster.png` / `06_video.mp4` / `06_thumb.jpg` / `06_render.json` | 海报、成品、封面帧、校验信息与指标汇总 |

重跑入口：前端任务卡的「从此阶段重跑」、`POST /api/jobs/{id}/rerun {"stage":"tts"}`、CLI `rerun`。

## 关键指标（定义与读取位置）

| 指标 | 位置 | 定义 |
| --- | --- | --- |
| 音频实测时长 | `04_tts.json: total_duration` | 用 ffprobe 读取主音轨时长，渲染以它为准 |
| 提供方时间轴 | `04_tts.json: provider_duration` | 合成器自己累计的时长，用于发现两者偏差 |
| 脚本预估时长 | `04_tts.json: estimated_duration` | 模板/大模型按语速估算的目标时长 |
| 时间轴来源 | `04_tts.json: timeline_source` | `word-boundaries`（有词级时间戳）或 `estimated` |
| 字幕覆盖率 | `05_subtitles.json: coverage` | 所有字幕条目时长之和 ÷ 音频时长，上限 1 |
| 字幕对齐偏差 | `05_subtitles.json: alignment` | 有词级时间戳时：吸附前「插值起点」与「词级起点」的绝对差（mean / max / ≤150ms 占比）；无则 `method=estimated`、数值为 `null` 并注明原因 |
| 成片规格 | `06_render.json` | 分辨率、帧率、编码、时长、体积、字幕与 TTS 摘要 |

字幕在拿到词级时间戳时会把起点吸附到最近的词边界；`alignment` 统计的是吸附**之前**的误差，所以它衡量的是「按字数插值」的原始对齐质量，而不是吸附后的结果。

## 真实能力接入状态

- **脚本生成（大模型）**：已实现 OpenAI 兼容 `/chat/completions` 调用，包含读超时、指数退避重试（429/5xx/网络错误）、`response_format` 不兼容时自动降级为普通文本模式、响应 JSON 结构与字段校验（scenes 数组、镜头数量、单镜头长度、kind 归一化）。调用失败（未配置 / 超时 / 鉴权 / 结构不合法）会自动降级回 `template-v1`，降级原因写进 `03_script.json.fallback` 和任务日志，前端显示「脚本 · 大模型降级模板」，不会静默使用模板。已用星辰 `Xing4.1-Preview` 真实调用验证。
- **语音合成（edge-tts）**：`auto` / `edge` 只走 edge-tts，`WordBoundary` 词级时间戳用于字幕吸附与对齐指标；支持 `HTTPS_PROXY` / `W2V_TTS_PROXY` 出口代理。失败直接让任务失败，并在错误里给出代理或逐地址 DNS/TCP/TLS 结论与本地验证命令；需要静音占位必须显式指定 `silent`。
- **本地离线音色（flite）**：`--tts flite` 用 FFmpeg 的 libflite 合成真实音频，仅支持英文；用于无外网时验证音频时长、字幕时间轴与成片链路，也是新增 TTS 提供方的参考实现。
- **人物层**：`data/assets/avatar_placeholder.png` 占位图，不做数字人。
- **画面**：单帧海报 + 轻微漂移 + libass 烧字幕，无转场、无背景音乐。

## 本次真实联调（2026-12-17）

接入方式：星辰 MaaS 的 OpenAI 兼容接口 `https://api-maas.teleai.com.cn/v1`，`Authorization: Bearer <API Key>`，模型 `Xing4.1-Preview`（同一 key 的模型列表还包含 `xing4.0-29b-a4b`、`telechat3-438b-a24b`）。
沙箱直连 `api-maas.teleai.com.cn`（150.223.245.6:443）会 TCP 超时，配置 `HTTPS_PROXY=http://127.0.0.1:18080` 后 LLM 与 edge-tts 均可访问；`doctor --llm-call --synth` 全部关键项通过，输出见 [docs/doctor-real.log](docs/doctor-real.log) / [docs/doctor.json](docs/doctor.json)。

真实任务 `job 8ecfd77768ba`（[科技爱好者周刊第 423 期](https://www.ruanyifeng.com/blog/2026/12/weekly-issue-423.html)，`--generator llm --tts auto`）：

| 指标 | 结果 |
| --- | --- |
| 脚本 | 大模型生成 5 个镜头，调用耗时 20.4s，`attempts=1`，JSON 结构校验通过，无降级 |
| 音频 | edge-tts `zh-CN-XiaoxiaoNeural`，实测 **56.42s**（脚本预估 47.9s），130 个词级时间戳 |
| 字幕 | 11 条，覆盖率 **0.991**；插值起点与词级起点偏差 mean **106.6ms** / max **340.0ms**，≤150ms 占比 **81.8%** |
| 成片 | **1920×1080 / 25fps / H.264 + AAC / 57.04s / 2.28MB** |

产物：[真实成片](docs/demo-real-16x9.mp4)、[海报](docs/demo-real-poster.png)、[封面帧](docs/demo-real-frame.jpg)、[运行日志](docs/real-run.log)、[界面截图](docs/screenshot-ui-real.png)。
密钥只在运行期通过环境变量注入，doctor 输出为 `****4U80`；日志、脚本、渲染产物与 README 均已扫描确认不含完整 key。

无凭据阶段的自检仍然保留，作为降级与排障证据：

1. **大模型适配器自检（本地 mock 的 OpenAI 兼容服务）**：正常返回解析出 4 个镜头；连续两次 500 后第三次成功（`attempts=3`，退避 1.5s→3s）；返回非 JSON 时报「输出无法解析为 JSON」并降级模板；401 立即失败不重试并提示检查 key；读超时 1s 时按超时失败。
2. **降级 + 真实音频全链路**（`job b573c938651e`，`--generator llm --tts flite`）：大模型输出非 JSON → 自动降级模板，flite 真实合成音频 16.98s，4 条字幕，覆盖率 1.0，成片 1920×1080 / 17.6s / 0.52MB。日志 [docs/selfcheck-flite.log](docs/selfcheck-flite.log)，成品 [demo-flite-16x9.mp4](docs/demo-flite-16x9.mp4)。
3. **词级对齐逻辑**（合成时间戳夹具）：4 条字幕起点全部吸附到词边界，吸附前插值误差 mean 156.4ms / max 331.6ms。
4. **edge 不可用时的行为**：`--tts auto` 的任务在 tts 阶段失败，错误包含逐地址诊断和 `doctor --synth` 复现命令，未生成静音音轨。

> 提示：真实任务里的 `alignment` 是「吸附前」的插值误差；实际烧录的字幕起点已经吸附到词级时间戳。

## 接入其它模型 / TTS 需要改哪里

- **脚本（大模型）**：`app/scriptgen/llm.py` 已按 OpenAI 兼容接口实现；换服务只改环境变量。自研协议则实现 `app/scriptgen/base.py` 的 `ScriptGenerator` 并在 `app/scriptgen/__init__.py` 注册。
- **TTS**：在 `app/tts/` 新增 `TTSProvider` 实现（`available()` + `synthesize()`，返回统一时间轴与可选的词级时间戳），注册到 `app/tts/__init__.py` 的 `_PROVIDERS` 和 `_CHAINS`；`flite.py` 可作为不依赖外网的示例。
- **画幅**：`app/config.py` 的 `ASPECT_PRESETS` + `app/pipeline/subtitle.py` 的 `_style()` + `app/pipeline/render.py` 的竖屏分支；接口字段 `aspect` 已保留。

## 历史版本实测

- 首版（模板脚本 + 静音占位音轨）日志：[docs/demo-run.log](docs/demo-run.log)，前端截图：[docs/screenshot-ui.png](docs/screenshot-ui.png)，成片：[docs/demo-16x9.mp4](docs/demo-16x9.mp4)。

## 已知限制

- 纯前端渲染（正文由 JS 注入）的页面可能解析不到正文并明确报错。
- 只能通过出口代理上网的环境必须设置 `HTTPS_PROXY`（或 `W2V_TTS_PROXY`）；代理不可用时 doctor 会明确失败，而不是退回静音。
- edge-tts 的连接探测会缓存 2 分钟；刚恢复网络时可能需要等缓存过期或重跑 `doctor`。
- 本次模型 `Xing4.1-Preview` 单次脚本生成约 20s（含思考），可通过 `W2V_LLM_TIMEOUT` 调整读超时。
- `flite` 只有英文音色，中文任务会明确报错；音质为机械音，仅用于链路验证。
- 超长英文单词可能撑出字幕安全区；`target_seconds` 是选材预算，实际时长由句子粒度和语速决定。
