const state = { meta: null, jobs: [], timer: null, submitting: false };

const ARTIFACT_LABELS = {
  content: "解析结果 JSON",
  script: "口播脚本 JSON",
  tts: "语音时间轴 JSON",
  audio: "音轨",
  subtitle_srt: "字幕 SRT",
  subtitle_ass: "字幕 ASS",
  poster: "封面帧",
  thumb: "缩略图",
  video: "成品 MP4",
  source_html: "原始 HTML",
};

const STATUS_TEXT = {
  queued: "排队中",
  running: "生成中",
  done: "已完成",
  failed: "失败",
};

const $ = (selector) => document.querySelector(selector);

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[ch]);
}

function formatBytes(bytes) {
  if (!bytes) return "—";
  const mb = bytes / 1024 / 1024;
  return mb >= 1 ? `${mb.toFixed(2)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

function formatTime(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString("zh-CN", {
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
  });
}

function hostOf(url) {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const data = await response.json();
      detail = data.detail || detail;
    } catch { /* 非 JSON 响应 */ }
    throw new Error(detail || "请求失败");
  }
  return response.json();
}

function renderEnv() {
  const meta = state.meta;
  const env = $("#env");
  if (!meta) {
    env.innerHTML = '<span class="env-item">环境检测失败</span>';
    return;
  }
  const edge = (meta.tts_providers || []).find((p) => p.name === "edge-tts") || {};
  const generator = (meta.script_generators || []).find((g) => !g.placeholder) || {};
  const ffmpegOk = meta.ffmpeg?.available;
  env.innerHTML = [
    `<span class="env-item ${ffmpegOk ? "ok" : "warn"}"><i class="dot"></i>FFmpeg <b>${ffmpegOk ? "可用" : "缺失"}</b></span>`,
    `<span class="env-item ${edge.available ? "ok" : "warn"}"><i class="dot"></i>edge-tts <b>${edge.available ? "可用" : "不可用（不退化静音）"}</b></span>`,
    `<span class="env-item ${meta.defaults?.script_generator === "llm" && generator.configured ? "ok" : "warn"}"><i class="dot"></i>脚本 <b>${esc(meta.defaults?.script_generator || "template-v1")}</b></span>`,
    `<span class="env-item ${generator.configured ? "ok" : ""}"><i class="dot"></i>大模型 <b>${generator.configured ? "已配置" : "未接入"}</b></span>`,
  ].join("");
}

function stageRail(job) {
  return (job.stages || []).map((stage) => (
    `<div class="stage ${stage.status}" title="${esc(stage.message || stage.status)}">`
    + `<span class="dot"></span>${esc(stage.title || stage.name)}</div>`
  )).join("");
}

function stageMessages(job) {
  const items = (job.stages || []).map((stage) => {
    if (stage.status === "failed") {
      return `<span class="err">${esc(stage.title)}：${esc(stage.message || "失败")}</span>`;
    }
    if (stage.status === "running") {
      return `<span class="current">${esc(stage.title)}进行中…</span>`;
    }
    if (stage.message) {
      return `<span>${esc(stage.title)}：${esc(stage.message)}</span>`;
    }
    return "";
  }).filter(Boolean);
  return items.length ? `<div class="stage-msg">${items.slice(-3).join("")}</div>` : "";
}

function chips(job) {
  const result = job.result || {};
  const items = [];
  if (result.aspect) items.push(`画幅 ${result.aspect}`);
  if (result.resolution) items.push(result.resolution);
  if (result.duration) items.push(`${Number(result.duration).toFixed(1)} 秒`);
  if (result.scene_count) items.push(`${result.scene_count} 个镜头`);
  if (result.size_bytes) items.push(formatBytes(result.size_bytes));
  if (result.tts_engine) {
    items.push(`TTS：${result.tts_engine}`);
  }
  if (result.subtitle_alignment_ms != null) {
    items.push(`字幕对齐 ${Number(result.subtitle_alignment_ms).toFixed(0)}ms`);
  }
  const chipsHtml = items.map((text) => `<span class="chip">${esc(text)}</span>`);
  if (result.script_fallback) chipsHtml.push('<span class="chip placeholder">脚本 · 大模型降级模板</span>');
  if (result.script_placeholder) chipsHtml.push('<span class="chip placeholder">脚本 · 模板占位</span>');
  if (result.tts_placeholder) chipsHtml.push('<span class="chip placeholder">音轨 · 静音占位</span>');
  if (Object.keys(job.artifacts || {}).length) {
    chipsHtml.push('<span class="chip placeholder">人物 · 占位图</span>');
  }
  return chipsHtml.length ? `<div class="chips">${chipsHtml.join("")}</div>` : "";
}

function artifactsBlock(job) {
  const artifacts = job.artifacts || {};
  const keys = Object.keys(artifacts).filter((key) => key !== "video" && key !== "thumb");
  if (!keys.length) return "";
  const links = keys.map((key) => (
    `<a href="${artifacts[key].url}" target="_blank" rel="noopener">`
    + `${esc(ARTIFACT_LABELS[key] || key)} · ${formatBytes(artifacts[key].size)}</a>`
  )).join("");
  return `<details class="artifacts"><summary>阶段产物（${keys.length}）</summary>`
    + `<div class="artifact-list">${links}</div></details>`;
}

function jobActions(job) {
  const options = (job.stages || []).map((stage) => (
    `<option value="${esc(stage.name)}">${esc(stage.title)}</option>`
  )).join("");
  const busy = job.status === "running" || job.status === "queued";
  return `
    <div class="actions">
      <div class="rerun">
        <select class="rerun-stage" data-id="${job.id}" ${busy ? "disabled" : ""}>${options}</select>
        <button class="ghost small rerun-btn" data-id="${job.id}" ${busy ? "disabled" : ""}>从此阶段重跑</button>
      </div>
      <button class="ghost small danger delete-btn" data-id="${job.id}" ${busy ? "disabled" : ""}>删除</button>
    </div>`;
}

function jobSide(job) {
  const thumb = job.thumb_url || "";
  const video = job.video_url;
  const frame = video
    ? `<video controls preload="metadata" poster="${esc(thumb)}" src="${esc(video)}"></video>`
    : `<div class="placeholder-frame">${job.status === "failed" ? "生成失败" : "视频生成中…"}</div>`;
  const download = video
    ? `<a class="download" href="${esc(job.download_url || video)}">下载 MP4</a>`
    : "";
  return `
    <div class="job-side">
      <div class="video-frame">${frame}</div>
      <div class="side-actions">
        ${download}
        <a class="ghost" style="display:inline-flex;align-items:center;justify-content:center;border:1px solid var(--border);border-radius:9px;color:var(--muted);text-decoration:none;height:34px;font-size:13px;" href="${esc(job.url)}" target="_blank" rel="noopener">原文</a>
      </div>
    </div>`;
}

function jobCard(job) {
  const result = job.result || {};
  const title = result.title || hostOf(job.url);
  const status = job.status || "queued";
  return `
    <article class="job is-${esc(status)}" data-id="${job.id}">
      <div class="job-main">
        <div class="job-top">
          <div style="min-width:0">
            <h3 class="job-title">${esc(title)}</h3>
            <a class="job-url" href="${esc(job.url)}" target="_blank" rel="noopener">${esc(job.url)}</a>
          </div>
          <span class="pill ${esc(status)}">${esc(STATUS_TEXT[status] || status)}</span>
        </div>
        <div class="progress"><i style="width:${Number(job.progress) || 0}%"></i></div>
        <div class="stages">${stageRail(job)}</div>
        ${stageMessages(job)}
        ${job.error ? `<div class="error-box">${esc(job.error)}</div>` : ""}
        ${chips(job)}
        ${artifactsBlock(job)}
        ${jobActions(job)}
        <div class="job-url" style="margin-top:10px">${esc(formatTime(job.created_at))} · ${esc(job.id)}</div>
      </div>
      ${jobSide(job)}
    </article>`;
}

function renderJobs() {
  const container = $("#jobs");
  if (!state.jobs.length) {
    container.innerHTML = '<div class="empty">还没有任务，先在上方粘贴一个链接吧。</div>';
    return;
  }
  container.innerHTML = state.jobs.map(jobCard).join("");
}

function schedulePoll() {
  const active = state.jobs.some((job) => job.status === "queued" || job.status === "running");
  if (state.timer) {
    clearTimeout(state.timer);
    state.timer = null;
  }
  if (active) {
    state.timer = setTimeout(loadJobs, 1600);
  }
}

async function loadJobs() {
  try {
    state.jobs = await api("/api/jobs?limit=30");
    renderJobs();
  } catch (error) {
    $("#jobs").innerHTML = `<div class="error-box">加载任务失败：${esc(error.message)}</div>`;
  } finally {
    schedulePoll();
  }
}

async function loadMeta() {
  try {
    state.meta = await api("/api/meta");
  } catch (error) {
    state.meta = null;
  }
  renderEnv();
}

async function createJob(event) {
  event.preventDefault();
  if (state.submitting) return;
  const url = $("#url").value.trim();
  if (!url) return;
  const button = $("#submit-btn");
  const hint = $("#form-hint");
  state.submitting = true;
  button.disabled = true;
  button.textContent = "提交中…";
  hint.className = "form-hint";
  hint.textContent = "已提交，正在排队…";
  try {
    await api("/api/jobs", {
      method: "POST",
      body: JSON.stringify({
        url,
        target_seconds: Number($("#target").value),
        voice: $("#voice").value || null,
      }),
    });
    hint.textContent = "任务已创建，下方可查看进度与阶段产物。";
    $("#url").value = "";
    await loadJobs();
  } catch (error) {
    hint.className = "form-hint error";
    hint.textContent = error.message;
  } finally {
    state.submitting = false;
    button.disabled = false;
    button.textContent = "生成视频";
  }
}

async function rerunJob(jobId, stage) {
  try {
    await api(`/api/jobs/${jobId}/rerun`, {
      method: "POST",
      body: JSON.stringify({ stage }),
    });
    await loadJobs();
  } catch (error) {
    alert(`重跑失败：${error.message}`);
  }
}

async function deleteJob(jobId) {
  if (!confirm("删除该任务及全部产物？")) return;
  try {
    await api(`/api/jobs/${jobId}`, { method: "DELETE" });
    await loadJobs();
  } catch (error) {
    alert(`删除失败：${error.message}`);
  }
}

document.addEventListener("DOMContentLoaded", () => {
  $("#create-form").addEventListener("submit", createJob);
  $("#refresh").addEventListener("click", loadJobs);
  $("#jobs").addEventListener("click", (event) => {
    const rerunBtn = event.target.closest(".rerun-btn");
    if (rerunBtn) {
      const id = rerunBtn.dataset.id;
      const select = document.querySelector(`.rerun-stage[data-id="${id}"]`);
      rerunJob(id, select ? select.value : "fetch");
      return;
    }
    const deleteBtn = event.target.closest(".delete-btn");
    if (deleteBtn) deleteJob(deleteBtn.dataset.id);
  });
  loadMeta();
  loadJobs();
});
