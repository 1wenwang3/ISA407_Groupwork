"use strict";

const API_BASE = "/api/v1/danmaku/workbench";
const SERIES_KEY = "unnatural_death_s1";
const EPISODE_NO = 2;
const PAGE_SIZE = 100;

// Progress is isolated per episode so EP01's saved position can never leak
// into EP02 (and vice versa). The reviewer name is intentionally shared.
const EPISODE_STORAGE_PREFIX = `sg.workbench.ep${String(EPISODE_NO).padStart(2, "0")}`;
const STORAGE_KEYS = {
  reviewer: "sg.workbench.reviewer",
  filters: `${EPISODE_STORAGE_PREFIX}.filters`,
  lastSample: `${EPISODE_STORAGE_PREFIX}.lastSampleId`,
};

const TYPE_LABELS = {
  killer_reveal: "凶手身份揭露",
  case_truth_reveal: "案件真相揭露",
  identity_reveal: "身份揭露",
  death_status_reveal: "死亡状态揭露",
  plot_twist: "剧情反转",
  relationship_change: "人物关系变化",
  secret_reveal: "秘密揭露",
  ending_reveal: "结局揭露",
};

const state = {
  meta: null,
  stats: null,
  items: [],
  total: 0,
  offset: 0,
  limit: PAGE_SIZE,
  filters: {
    status: "unannotated",
    label: "",
    sort: "video_time_asc",
  },
  currentSampleId: null,
  selected: new Set(),
  busy: false,
};

const $ = (id) => document.getElementById(id);

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function formatTime(ms) {
  const totalMs = Math.max(0, Number(ms) || 0);
  const hours = Math.floor(totalMs / 3600000);
  const minutes = Math.floor((totalMs % 3600000) / 60000);
  const seconds = Math.floor((totalMs % 60000) / 1000);
  const millis = totalMs % 1000;
  const mm = String(minutes).padStart(2, "0");
  const ss = String(seconds).padStart(2, "0");
  const mmm = String(millis).padStart(3, "0");
  return hours > 0 ? `${hours}:${mm}:${ss}.${mmm}` : `${mm}:${ss}.${mmm}`;
}

function modeText(mode) {
  const value = Number(mode);
  if (value === 1 || value === 2 || value === 3) return "滚动弹幕";
  if (value === 4) return "底部弹幕";
  if (value === 5) return "顶部弹幕";
  if (value === 6) return "逆向弹幕";
  if (value === 7) return "高级弹幕";
  if (value === 8) return "代码弹幕";
  return `模式 ${value}`;
}

function labelText(label) {
  return (
    {
      spoiler: "剧透",
      non_spoiler: "非剧透",
      uncertain: "不确定",
    }[label] || "未标注"
  );
}

function statusText(status) {
  return (
    {
      unannotated: "未标注",
      confirmed: "已确认",
      needs_review: "待复核",
    }[status] || status
  );
}

function typeText(value) {
  if (!value) return "未指定类型";
  return TYPE_LABELS[value] || value;
}

function getReviewer() {
  return $("reviewerInput").value.trim();
}

function setBusy(busy) {
  state.busy = busy;
  document.body.style.cursor = busy ? "progress" : "";
  updateBulkUi();
}

function showToast(message, kind = "") {
  const toast = $("toast");
  toast.textContent = message;
  toast.className = `toast show ${kind}`.trim();
  window.clearTimeout(showToast.timer);
  showToast.timer = window.setTimeout(() => {
    toast.className = "toast";
  }, 3200);
}

function errorMessage(payload, fallback) {
  if (!payload) return fallback;
  const detail = payload.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        const location = Array.isArray(item.loc) ? item.loc.join(".") : "";
        return location ? `${location}: ${item.msg}` : item.msg;
      })
      .join("；");
  }
  return fallback;
}

async function fetchJson(url, options = {}) {
  const headers = {
    Accept: "application/json",
    ...(options.body ? { "Content-Type": "application/json" } : {}),
    ...(options.headers || {}),
  };
  const response = await fetch(url, {
    credentials: "same-origin",
    ...options,
    headers,
  });
  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok) {
    throw new Error(
      errorMessage(payload, `请求失败（HTTP ${response.status}）`),
    );
  }
  return payload;
}

function workbenchQuery(extra = {}) {
  const params = new URLSearchParams({
    series_key: SERIES_KEY,
    episode_no: String(EPISODE_NO),
    status: state.filters.status,
    sort: state.filters.sort,
  });
  if (state.filters.label) params.set("label", state.filters.label);
  Object.entries(extra).forEach(([key, value]) => {
    if (value === null || value === undefined || value === "") return;
    params.set(key, String(value));
  });
  return params;
}

const api = {
  meta() {
    return fetchJson(`${API_BASE}/meta?${workbenchQuery()}`);
  },
  stats() {
    return fetchJson(`${API_BASE}/stats?${workbenchQuery()}`);
  },
  list(extra) {
    return fetchJson(`${API_BASE}/items?${workbenchQuery(extra)}`);
  },
  item(sampleId) {
    return fetchJson(`${API_BASE}/items/${sampleId}?${workbenchQuery()}`);
  },
  save(sampleId, payload) {
    return fetchJson(
      `${API_BASE}/items/${sampleId}?${workbenchQuery()}`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },
  bulk(payload) {
    return fetchJson(`${API_BASE}/items/bulk?${workbenchQuery()}`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  locate(sampleId) {
    return fetchJson(
      `${API_BASE}/locate?${workbenchQuery({
        sample_id: sampleId,
        limit: state.limit,
      })}`,
    );
  },
};

function restoreLocalState() {
  const reviewer = localStorage.getItem(STORAGE_KEYS.reviewer);
  $("reviewerInput").value = reviewer || "local_reviewer";

  try {
    const stored = JSON.parse(
      localStorage.getItem(STORAGE_KEYS.filters) || "null",
    );
    if (stored && typeof stored === "object") {
      if (
        ["all", "unannotated", "annotated", "confirmed", "needs_review"].includes(
          stored.status,
        )
      ) {
        state.filters.status = stored.status;
      }
      if (["", "spoiler", "non_spoiler", "uncertain"].includes(stored.label)) {
        state.filters.label = stored.label;
      }
      if (["video_time_asc", "video_time_desc"].includes(stored.sort)) {
        state.filters.sort = stored.sort;
      }
    }
  } catch {
    // Ignore malformed local storage.
  }

  $("statusFilter").value = state.filters.status;
  $("labelFilter").value = state.filters.label;
  $("sortFilter").value = state.filters.sort;
}

function saveFilters() {
  localStorage.setItem(STORAGE_KEYS.filters, JSON.stringify(state.filters));
}

function saveLastSample(sampleId) {
  if (sampleId) {
    localStorage.setItem(STORAGE_KEYS.lastSample, String(sampleId));
  }
}

function renderStats() {
  const stats = state.stats;
  if (!stats) return;
  const percent = Number(stats.completion_percent) || 0;
  $("progressTitle").textContent =
    `已标注 ${stats.annotated_samples} / ${stats.total_samples}`;
  $("progressPercent").textContent = `(${percent.toFixed(2)}%)`;
  $("progressRemaining").textContent =
    `剩余 ${stats.unannotated_samples} 条`;
  $("progressBar").style.width = `${Math.min(100, Math.max(0, percent))}%`;

  const cards = [
    ["总弹幕", stats.total_samples, ""],
    ["已标注", stats.annotated_samples, ""],
    ["未标注", stats.unannotated_samples, ""],
    ["剧透", stats.spoiler, "spoiler"],
    ["非剧透", stats.non_spoiler, "non-spoiler"],
    ["不确定", stats.uncertain, "uncertain"],
    ["完成度", `${percent.toFixed(2)}%`, ""],
  ];
  $("statsGrid").innerHTML = cards
    .map(
      ([label, value, className]) => `
        <div class="stat-card ${className}">
          <span class="stat-value">${escapeHtml(value)}</span>
          <span class="stat-label">${escapeHtml(label)}</span>
        </div>`,
    )
    .join("");
}

function reviewSummary(item) {
  const review = item.human_review;
  if (!review) return "";
  const pieces = [`人工：${labelText(review.label)}`];
  if (review.label === "spoiler") {
    pieces.push(typeText(review.spoiler_type));
    if (review.matched_event_id) pieces.push(`事件 ${review.matched_event_id}`);
  }
  if (review.review_note) pieces.push(`理由：${review.review_note}`);
  return pieces.join(" · ");
}

function itemCardHtml(item) {
  const review = item.human_review;
  const active = item.sample_id === state.currentSampleId ? " active" : "";
  const statusClass = item.workbench_status;
  const checked = state.selected.has(item.sample_id) ? " checked" : "";
  const labelBadge = review
    ? `<span class="badge label-${escapeHtml(review.label)}">${escapeHtml(labelText(review.label))}</span>`
    : "";
  const summary = reviewSummary(item);

  return `
    <article class="item-card ${statusClass}${active}" data-sample-id="${item.sample_id}">
      <input class="item-check" type="checkbox" data-sample-id="${item.sample_id}"
        aria-label="选择弹幕 ${item.sample_id}"${checked} />
      <div class="item-main" data-sample-id="${item.sample_id}">
        <div class="item-meta">
          <span>#${item.sample_id}</span>
          <span>${formatTime(item.video_time_ms)}</span>
          <span>${escapeHtml(modeText(item.mode))}</span>
          <span class="badge ${statusClass}">${escapeHtml(statusText(statusClass))}</span>
          ${labelBadge}
        </div>
        <div class="item-text">${escapeHtml(item.text)}</div>
        ${
          summary
            ? `<div class="item-review-line">${escapeHtml(summary)}</div>`
            : ""
        }
      </div>
      <div class="quick-actions">
        <button class="quick" type="button" data-quick="spoiler" title="快速标记为剧透">剧透</button>
        <button class="quick" type="button" data-quick="non_spoiler" title="快速标记为非剧透">非剧透</button>
        <button class="quick" type="button" data-quick="uncertain" title="快速标记为不确定">不确定</button>
      </div>
    </article>`;
}

function renderList() {
  if (!state.items.length) {
    $("itemList").innerHTML =
      '<p class="empty-state">当前筛选条件下没有弹幕。</p>';
    $("listSummary").textContent = "";
    return;
  }
  $("itemList").innerHTML = state.items.map(itemCardHtml).join("");
  const start = state.offset + 1;
  const end = state.offset + state.items.length;
  $("listSummary").textContent =
    `第 ${start}–${end} 条 / 共 ${state.total} 条`;
}

function renderPager() {
  const totalPages = Math.max(1, Math.ceil(state.total / state.limit));
  const page = Math.floor(state.offset / state.limit) + 1;
  $("pageInfo").textContent = `第 ${page} / ${totalPages} 页`;
  $("firstPageBtn").disabled = page <= 1;
  $("prevPageBtn").disabled = page <= 1;
  $("nextPageBtn").disabled = page >= totalPages;
  $("lastPageBtn").disabled = page >= totalPages;
}

function spoilerTypeOptions(selected) {
  const types = state.meta?.spoiler_types || [];
  const options = ['<option value="">不指定类型</option>'];
  for (const value of types) {
    options.push(
      `<option value="${escapeHtml(value)}"${value === selected ? " selected" : ""}>` +
        `${escapeHtml(typeText(value))}（${escapeHtml(value)}）</option>`,
    );
  }
  return options.join("");
}

function eventOptions(selected) {
  const events = state.meta?.events || [];
  const options = ['<option value="">不关联剧情事件</option>'];
  for (const event of events) {
    const description = event.description ? ` · ${event.description}` : "";
    options.push(
      `<option value="${escapeHtml(event.event_id)}"${event.event_id === selected ? " selected" : ""}>` +
        `${escapeHtml(event.event_id)} · ${escapeHtml(typeText(event.event_type))}` +
        `${escapeHtml(description)}</option>`,
    );
  }
  return options.join("");
}

function renderDetail() {
  const item = state.items.find(
    (candidate) => candidate.sample_id === state.currentSampleId,
  );
  if (!item) {
    $("detailPanel").innerHTML =
      '<p class="empty-state">选择一条弹幕开始标注。</p>';
    return;
  }

  const review = item.human_review;
  const label = review?.label || "";
  const selectedType = review?.spoiler_type || "";
  const selectedEvent = review?.matched_event_id || "";
  const reasoning = review?.review_note || "";
  const isSpoiler = label === "spoiler";

  const radio = (value, text) => `
    <label>
      <input type="radio" name="manualLabel" value="${value}"${label === value ? " checked" : ""} />
      <span>${text}</span>
    </label>`;

  $("detailPanel").innerHTML = `
    <div class="detail-sample">
      <div class="detail-meta">
        <span>弹幕 ID：#${item.sample_id}</span>
        <span>视频时间：${formatTime(item.video_time_ms)}</span>
        <span>类型：${escapeHtml(modeText(item.mode))}</span>
      </div>
      <div class="sample-text">${escapeHtml(item.text)}</div>
      <div class="detail-meta">
        ${
          item.danmaku_id
            ? `<span>B站 ID：${escapeHtml(item.danmaku_id)}</span>`
            : ""
        }
        <span>数据库状态：${escapeHtml(item.sample_annotation_status)}</span>
        <span>人工状态：${escapeHtml(statusText(item.workbench_status))}</span>
        ${review ? `<span>标注员：${escapeHtml(review.reviewer)}</span>` : ""}
        ${review ? `<span>时间：${escapeHtml(review.reviewed_at)}</span>` : ""}
      </div>
    </div>

    <form id="annotationForm">
      <div class="form-row">
        <label>人工标签</label>
        <div class="label-choice">
          ${radio("spoiler", "剧透")}
          ${radio("non_spoiler", "非剧透")}
          ${radio("uncertain", "不确定")}
        </div>
      </div>

      <div id="spoilerFields" class="spoiler-fields"${isSpoiler ? "" : " hidden"}>
        <div class="form-row">
          <label for="spoilerTypeSelect">剧透类型（可选）</label>
          <select id="spoilerTypeSelect">${spoilerTypeOptions(selectedType)}</select>
        </div>
        <div class="form-row">
          <label for="matchedEventSelect">关联剧情事件（可选）</label>
          <select id="matchedEventSelect">${eventOptions(selectedEvent)}</select>
        </div>
      </div>

      <div class="form-row">
        <label for="reasoningInput">判断理由（可选）</label>
        <textarea id="reasoningInput" maxlength="2000"
          placeholder="可填写简短理由，例如：直接说出了凶手身份。">${escapeHtml(reasoning)}</textarea>
      </div>

      <div class="detail-actions">
        <button class="btn btn-success" type="submit">保存当前标注</button>
        <button id="saveNextBtn" class="btn" type="button">保存并进入下一条</button>
        <button id="prevItemBtn" class="btn btn-ghost" type="button">上一条</button>
        <button id="nextItemBtn" class="btn btn-ghost" type="button">下一条</button>
        <button id="skipBtn" class="btn btn-ghost span-2" type="button">跳过（不保存）</button>
      </div>
    </form>`;

  const form = $("annotationForm");
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    saveCurrent(false);
  });
  form.querySelectorAll('input[name="manualLabel"]').forEach((input) => {
    input.addEventListener("change", () => {
      $("spoilerFields").hidden =
        form.querySelector('input[name="manualLabel"]:checked')?.value !==
        "spoiler";
    });
  });
  $("saveNextBtn").addEventListener("click", () => saveCurrent(true));
  $("prevItemBtn").addEventListener("click", () => moveSelection(-1));
  $("nextItemBtn").addEventListener("click", () => moveSelection(1));
  $("skipBtn").addEventListener("click", () => moveSelection(1));
}

function selectItem(sampleId, { scroll = false } = {}) {
  state.currentSampleId = sampleId;
  saveLastSample(sampleId);
  renderList();
  renderDetail();
  if (scroll) {
    const card = document.querySelector(
      `.item-card[data-sample-id="${sampleId}"]`,
    );
    card?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
}

function updateBulkUi() {
  const selectedCount = state.selected.size;
  $("selectedCount").textContent = `已选 ${selectedCount} 条`;
  const pageIds = state.items.map((item) => item.sample_id);
  const selectedOnPage = pageIds.filter((id) => state.selected.has(id));
  $("selectAllCheckbox").checked =
    pageIds.length > 0 && selectedOnPage.length === pageIds.length;
  $("selectAllCheckbox").indeterminate =
    selectedOnPage.length > 0 && selectedOnPage.length < pageIds.length;
  $("bulkApplyBtn").disabled = selectedCount === 0 || state.busy;
}

async function loadMeta() {
  state.meta = await api.meta();
}

async function loadStats() {
  state.stats = await api.stats();
  renderStats();
}

async function loadItems({ preferredSampleId = null, selectLast = false } = {}) {
  setBusy(true);
  try {
    let data = await api.list({
      limit: state.limit,
      offset: state.offset,
    });
    if (data.total > 0 && state.offset >= data.total) {
      state.offset = Math.floor((data.total - 1) / state.limit) * state.limit;
      data = await api.list({ limit: state.limit, offset: state.offset });
    }
    if (data.total === 0) state.offset = 0;
    state.items = data.items;
    state.total = data.total;
    state.selected.clear();
    renderList();
    renderPager();
    updateBulkUi();

    let target = null;
    if (preferredSampleId) {
      target = state.items.find(
        (item) => item.sample_id === preferredSampleId,
      );
    }
    if (!target && state.currentSampleId) {
      target = state.items.find(
        (item) => item.sample_id === state.currentSampleId,
      );
    }
    if (!target && state.items.length) {
      target = selectLast
        ? state.items[state.items.length - 1]
        : state.items[0];
    }
    if (target) {
      selectItem(target.sample_id);
    } else {
      state.currentSampleId = null;
      renderDetail();
    }
  } finally {
    setBusy(false);
  }
}

async function refreshAll({ preferredSampleId = null } = {}) {
  if (state.busy) return;
  try {
    await Promise.all([loadStats(), loadItems({ preferredSampleId })]);
  } catch (error) {
    showToast(error.message, "error");
  }
}

function nextSampleId() {
  const index = state.items.findIndex(
    (item) => item.sample_id === state.currentSampleId,
  );
  if (index >= 0 && index + 1 < state.items.length) {
    return state.items[index + 1].sample_id;
  }
  return null;
}

async function saveCurrent(advance) {
  if (state.busy) return;
  const item = state.items.find(
    (candidate) => candidate.sample_id === state.currentSampleId,
  );
  if (!item) {
    showToast("请先选择一条弹幕。", "error");
    return;
  }
  const selected = document.querySelector(
    'input[name="manualLabel"]:checked',
  );
  if (!selected) {
    showToast("请选择剧透、非剧透或不确定。", "error");
    return;
  }
  const reviewer = getReviewer();
  if (!reviewer) {
    showToast("请先填写标注员名称。", "error");
    $("reviewerInput").focus();
    return;
  }

  const label = selected.value;
  const spoilerType =
    label === "spoiler" ? $("spoilerTypeSelect").value || null : null;
  const matchedEventId =
    label === "spoiler" ? $("matchedEventSelect").value || null : null;
  const reasoning = $("reasoningInput").value.trim() || null;

  let preferredSampleId = advance ? nextSampleId() : item.sample_id;
  if (advance && !preferredSampleId) {
    if (state.offset + state.limit < state.total) {
      state.offset += state.limit;
    }
  }

  setBusy(true);
  try {
    const response = await api.save(item.sample_id, {
      label,
      spoiler_type: spoilerType,
      matched_event_id: matchedEventId,
      reasoning,
      reviewer,
    });
    state.stats = response.stats;
    renderStats();
    state.currentSampleId = preferredSampleId;
    saveLastSample(preferredSampleId || item.sample_id);
    await loadItems({ preferredSampleId });
    showToast(`已保存 #${item.sample_id}：${labelText(label)}`, "success");
  } catch (error) {
    showToast(error.message, "error");
  } finally {
    setBusy(false);
  }
}

async function quickLabel(sampleId, label) {
  if (state.busy) return;
  const item = state.items.find((candidate) => candidate.sample_id === sampleId);
  if (!item) return;
  const reviewer = getReviewer();
  if (!reviewer) {
    showToast("请先填写标注员名称。", "error");
    $("reviewerInput").focus();
    return;
  }

  let spoilerType = null;
  let matchedEventId = null;
  let reasoning = null;
  if (label === "spoiler" && item.human_review?.label === "spoiler") {
    spoilerType = item.human_review.spoiler_type || null;
    matchedEventId = item.human_review.matched_event_id || null;
    reasoning = item.human_review.review_note || null;
  }

  setBusy(true);
  try {
    const response = await api.save(sampleId, {
      label,
      spoiler_type: spoilerType,
      matched_event_id: matchedEventId,
      reasoning,
      reviewer,
    });
    state.stats = response.stats;
    renderStats();
    await loadItems({ preferredSampleId: sampleId });
    showToast(`已保存 #${sampleId}：${labelText(label)}`, "success");
  } catch (error) {
    showToast(error.message, "error");
  } finally {
    setBusy(false);
  }
}

async function moveSelection(delta) {
  if (state.busy) return;
  const index = state.items.findIndex(
    (item) => item.sample_id === state.currentSampleId,
  );
  if (index >= 0) {
    const targetIndex = index + delta;
    if (targetIndex >= 0 && targetIndex < state.items.length) {
      selectItem(state.items[targetIndex].sample_id, { scroll: true });
      return;
    }
  }
  const nextOffset = state.offset + delta * state.limit;
  if (nextOffset < 0) {
    showToast("已经是第一页。", "error");
    return;
  }
  if (nextOffset >= state.total) {
    showToast("已经是最后一条。", "error");
    return;
  }
  state.offset = nextOffset;
  try {
    await loadItems({ selectLast: delta < 0 });
  } catch (error) {
    showToast(error.message, "error");
  }
}

async function applyBulkLabel() {
  if (state.busy) return;
  const ids = [...state.selected];
  if (!ids.length) {
    showToast("请先勾选要批量标注的弹幕。", "error");
    return;
  }
  const reviewer = getReviewer();
  if (!reviewer) {
    showToast("请先填写标注员名称。", "error");
    $("reviewerInput").focus();
    return;
  }
  const label = $("bulkLabelSelect").value;
  if (
    !window.confirm(
      `确定将选中的 ${ids.length} 条弹幕标记为「${labelText(label)}」吗？`,
    )
  ) {
    return;
  }

  setBusy(true);
  try {
    const response = await api.bulk({
      sample_ids: ids,
      label,
      spoiler_type: null,
      reasoning: null,
      reviewer,
    });
    state.stats = response.stats;
    renderStats();
    state.selected.clear();
    await loadItems({ preferredSampleId: state.currentSampleId });
    showToast(
      `已批量保存 ${response.updated_samples} 条为「${labelText(label)}」。`,
      "success",
    );
  } catch (error) {
    showToast(error.message, "error");
  } finally {
    setBusy(false);
  }
}

async function goToOffset(offset, { selectLast = false } = {}) {
  if (state.busy) return;
  const maxOffset =
    state.total > 0 ? Math.floor((state.total - 1) / state.limit) * state.limit : 0;
  state.offset = Math.max(0, Math.min(offset, maxOffset));
  try {
    await loadItems({ selectLast });
  } catch (error) {
    showToast(error.message, "error");
  }
}

async function resumeLastProgress() {
  const stored = Number(localStorage.getItem(STORAGE_KEYS.lastSample) || 0);
  if (!stored) {
    showToast("没有找到上次进度记录。", "error");
    return;
  }
  try {
    const located = await api.locate(stored);
    if (!located.found) {
      showToast(
        "上次进度不在当前筛选条件中，已从第一页继续。",
        "error",
      );
      state.offset = 0;
      await loadItems();
      return;
    }
    state.offset = located.offset;
    await loadItems({ preferredSampleId: stored });
    showToast(`已回到上次进度：#${stored}`, "success");
  } catch (error) {
    showToast(error.message, "error");
  }
}

function bindEvents() {
  $("reviewerInput").addEventListener("change", () => {
    localStorage.setItem(STORAGE_KEYS.reviewer, getReviewer());
  });

  const onFilterChange = async () => {
    state.filters = {
      status: $("statusFilter").value,
      label: $("labelFilter").value,
      sort: $("sortFilter").value,
    };
    saveFilters();
    state.offset = 0;
    state.currentSampleId = null;
    await refreshAll();
  };

  $("statusFilter").addEventListener("change", onFilterChange);
  $("labelFilter").addEventListener("change", onFilterChange);
  $("sortFilter").addEventListener("change", onFilterChange);
  $("refreshBtn").addEventListener("click", () => refreshAll());
  $("resumeBtn").addEventListener("click", resumeLastProgress);
  $("bulkApplyBtn").addEventListener("click", applyBulkLabel);

  $("selectAllCheckbox").addEventListener("change", (event) => {
    const checked = event.target.checked;
    for (const item of state.items) {
      if (checked) state.selected.add(item.sample_id);
      else state.selected.delete(item.sample_id);
    }
    renderList();
    updateBulkUi();
  });

  $("itemList").addEventListener("change", (event) => {
    const checkbox = event.target.closest(".item-check");
    if (!checkbox) return;
    const sampleId = Number(checkbox.dataset.sampleId);
    if (checkbox.checked) state.selected.add(sampleId);
    else state.selected.delete(sampleId);
    updateBulkUi();
  });

  $("itemList").addEventListener("click", (event) => {
    const quick = event.target.closest("button[data-quick]");
    if (quick) {
      const card = quick.closest(".item-card");
      if (card) {
        quickLabel(Number(card.dataset.sampleId), quick.dataset.quick);
      }
      return;
    }
    const main = event.target.closest(".item-main");
    if (main) {
      selectItem(Number(main.dataset.sampleId));
    }
  });

  $("firstPageBtn").addEventListener("click", () => goToOffset(0));
  $("prevPageBtn").addEventListener("click", () =>
    goToOffset(state.offset - state.limit),
  );
  $("nextPageBtn").addEventListener("click", () =>
    goToOffset(state.offset + state.limit),
  );
  $("lastPageBtn").addEventListener("click", () =>
    goToOffset(
      state.total > 0
        ? Math.floor((state.total - 1) / state.limit) * state.limit
        : 0,
      { selectLast: true },
    ),
  );

  document.addEventListener("keydown", (event) => {
    if (
      event.target instanceof HTMLInputElement ||
      event.target instanceof HTMLSelectElement ||
      event.target instanceof HTMLTextAreaElement
    ) {
      return;
    }
    if (event.key === "ArrowLeft") {
      event.preventDefault();
      moveSelection(-1);
    } else if (event.key === "ArrowRight") {
      event.preventDefault();
      moveSelection(1);
    }
  });
}

async function init() {
  restoreLocalState();
  bindEvents();
  try {
    await loadMeta();
    await loadStats();
    await loadItems();
    const stored = Number(localStorage.getItem(STORAGE_KEYS.lastSample) || 0);
    if (stored && state.items.length) {
      const onPage = state.items.some((item) => item.sample_id === stored);
      if (!onPage) {
        // The saved item may be on another page; keep the current page usable
        // and let the explicit "继续上次进度" button jump back to it.
        showToast("可使用「继续上次进度」回到上次标注的弹幕。");
      }
    }
  } catch (error) {
    showToast(error.message, "error");
    $("detailPanel").innerHTML =
      `<p class="empty-state">加载失败：${escapeHtml(error.message)}</p>`;
  }
}

init();
