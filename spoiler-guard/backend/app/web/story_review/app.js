"use strict";

const API = "/api/v1/story/review";
const SERIES_KEY = "unnatural_death_s1";
const PAGE_SIZE = 20;
const REVIEWER_KEY = "sg.storyReview.reviewer";

const STAGE_TYPES = ["主揭晓", "后续", "铺垫", "延续", "细化"];
const TRIGGER_SUGGESTIONS = ["独立触发点", "跟随本事件最早触发点"];
const CONFIDENCE_VALUES = ["高", "中高", "中", "低"];
const REVEAL_KINDS = ["full", "hint", "prior_hint", "needs_review"];
const EVENT_TYPES = [
  "killer_reveal",
  "case_truth_reveal",
  "identity_reveal",
  "death_status_reveal",
  "plot_twist",
  "relationship_change",
  "secret_reveal",
  "ending_reveal",
];

const state = {
  events: [],
  total: 0,
  offset: 0,
  selectedEventId: null,
  detail: null,
  revealPoints: [],
  revealTotal: 0,
  reviewer: localStorage.getItem(REVIEWER_KEY) || "",
  loadingDetail: false,
};

const els = {};

document.addEventListener("DOMContentLoaded", () => {
  cacheElements();
  bindStaticEvents();
  refreshAll();
});

function cacheElements() {
  const ids = [
    "stats-summary",
    "refresh-all",
    "event-total",
    "event-filters",
    "filter-ep",
    "filter-type",
    "filter-status",
    "filter-keyword",
    "filter-reset",
    "event-list",
    "events-prev",
    "events-next",
    "events-page",
    "empty-state",
    "event-workspace",
    "event-status-line",
    "event-summary",
    "event-raw",
    "event-form",
    "event-actions",
    "stage-total",
    "stage-list",
    "reveal-filter-status",
    "reveal-filter-ep",
    "reveal-refresh",
    "reveal-total",
    "reveal-list",
    "audit-panel",
    "audit-list",
    "decision-dialog",
    "decision-title",
    "decision-description",
    "decision-reviewer",
    "decision-reason",
    "decision-submit",
    "toast",
  ];
  for (const id of ids) {
    els[id] = document.getElementById(id);
  }
}

function bindStaticEvents() {
  els["refresh-all"].addEventListener("click", refreshAll);
  els["event-filters"].addEventListener("submit", (event) => {
    event.preventDefault();
    state.offset = 0;
    loadEvents();
  });
  els["filter-reset"].addEventListener("click", () => {
    els["filter-ep"].value = "";
    els["filter-type"].value = "";
    els["filter-status"].value = "";
    els["filter-keyword"].value = "";
    state.offset = 0;
    loadEvents();
  });
  els["events-prev"].addEventListener("click", () => {
    if (state.offset <= 0) return;
    state.offset = Math.max(0, state.offset - PAGE_SIZE);
    loadEvents();
  });
  els["events-next"].addEventListener("click", () => {
    if (state.offset + PAGE_SIZE >= state.total) return;
    state.offset += PAGE_SIZE;
    loadEvents();
  });
  els["reveal-refresh"].addEventListener("click", loadReveals);
  els["reveal-filter-status"].addEventListener("change", loadReveals);
  els["reveal-filter-ep"].addEventListener("change", loadReveals);
}

async function refreshAll() {
  await Promise.allSettled([loadStats(), loadEvents(), loadReveals()]);
}

async function api(path, options = {}) {
  const config = {
    credentials: "same-origin",
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  };
  if (config.body && typeof config.body !== "string") {
    config.body = JSON.stringify(config.body);
  }
  const response = await fetch(`${API}${path}`, config);
  if (!response.ok) {
    let message = `请求失败（HTTP ${response.status}）`;
    try {
      const body = await response.json();
      if (typeof body.detail === "string") {
        message = body.detail;
      } else if (Array.isArray(body.detail)) {
        message = body.detail
          .map((item) => `${(item.loc || []).join(".")}: ${item.msg}`)
          .join("；");
      }
    } catch (_error) {
      // Keep the HTTP status fallback.
    }
    if (response.status === 401) {
      message = "未授权：请通过 http://127.0.0.1:8000/story-review 打开页面（服务端会设置 HttpOnly Cookie）。";
    }
    throw new Error(message);
  }
  if (response.status === 204) return null;
  return response.json();
}

async function loadStats() {
  try {
    const data = await api(`/stats?series_key=${encodeURIComponent(SERIES_KEY)}`);
    const stagePending = data.stage_review_status_counts.candidate || 0;
    const stageConfirmed = data.stage_review_status_counts.confirmed || 0;
    const revealPending = data.reveal_review_status_counts.needs_review || 0;
    const revealConfirmed = data.reveal_review_status_counts.confirmed || 0;
    els["stats-summary"].textContent =
      `事件 ${data.total_events} · 阶段 ${data.total_stages}（已确认 ${stageConfirmed} / 待审 ${stagePending}）` +
      ` · 揭晓点 ${data.total_reveal_points}（已确认 ${revealConfirmed} / 待审 ${revealPending}）`;
  } catch (error) {
    els["stats-summary"].textContent = `统计加载失败：${error.message}`;
  }
}

async function loadEvents() {
  const params = new URLSearchParams({
    series_key: SERIES_KEY,
    limit: String(PAGE_SIZE),
    offset: String(state.offset),
  });
  const ep = els["filter-ep"].value;
  const type = els["filter-type"].value;
  const status = els["filter-status"].value;
  const keyword = els["filter-keyword"].value.trim();
  if (ep) params.set("ep_no", ep);
  if (type) params.set("event_type", type);
  if (status) params.set("review_status", status);
  if (keyword) params.set("keyword", keyword);

  els["event-list"].innerHTML = `<div class="loading">正在加载事件…</div>`;
  try {
    const data = await api(`/events?${params.toString()}`);
    state.events = data.items;
    state.total = data.total;
    state.offset = data.offset;
    renderEventList();
    renderEventPager();

    const visibleIds = new Set(state.events.map((item) => item.event_id));
    const selected = state.selectedEventId;
    if (selected && visibleIds.has(selected)) {
      await loadEventDetail(selected);
    } else if (state.events.length > 0) {
      await selectEvent(state.events[0].event_id);
    } else {
      state.selectedEventId = null;
      state.detail = null;
      els["event-workspace"].hidden = true;
      els["empty-state"].hidden = false;
      els["empty-state"].innerHTML =
        "<h2>没有匹配的事件</h2><p>调整筛选条件后重试。</p>";
    }
  } catch (error) {
    els["event-list"].innerHTML = `<div class="loading">加载失败：${escapeHtml(error.message)}</div>`;
    showToast(error.message, true);
  }
}

function renderEventList() {
  const list = els["event-list"];
  if (state.events.length === 0) {
    list.innerHTML = `<div class="loading">当前筛选没有事件。</div>`;
    return;
  }
  list.innerHTML = state.events
    .map((event) => {
      const progress = Number(event.review_progress_percent) || 0;
      return `
        <button type="button" class="event-card ${event.event_id === state.selectedEventId ? "active" : ""}"
          data-event-id="${escapeHtml(event.event_id)}">
          <div class="event-card-top">
            <span class="event-code">${escapeHtml(event.event_id)}</span>
            <span class="badge ${statusClass(event.review_status)}">${escapeHtml(reviewStatusLabel(event.review_status))}</span>
          </div>
          <div class="event-desc">${escapeHtml(event.event_description)}</div>
          <div class="event-meta">
            <span>EP${event.ep_no}</span>
            <span>${escapeHtml(event.event_type)}</span>
            <span>${event.confirmed_stage_count}/${event.stage_count} 阶段</span>
            ${event.reveal_point_count ? `<span>${event.confirmed_reveal_point_count}/${event.reveal_point_count} 揭晓点</span>` : ""}
          </div>
          <div class="mini-progress"><span style="width:${Math.max(0, Math.min(100, progress))}%"></span></div>
        </button>`;
    })
    .join("");

  list.querySelectorAll("[data-event-id]").forEach((button) => {
    button.addEventListener("click", () => selectEvent(button.dataset.eventId));
  });
}

function renderEventPager() {
  const start = state.total === 0 ? 0 : state.offset + 1;
  const end = Math.min(state.offset + state.events.length, state.total);
  els["events-page"].textContent = `${start}–${end} / ${state.total}`;
  els["events-prev"].disabled = state.offset <= 0;
  els["events-next"].disabled = state.offset + PAGE_SIZE >= state.total;
  els["event-total"].textContent = `共 ${state.total} 个事件（每页 ${PAGE_SIZE}）`;
}

async function selectEvent(eventId) {
  state.selectedEventId = eventId;
  renderEventList();
  await loadEventDetail(eventId);
}

async function loadEventDetail(eventId) {
  if (state.loadingDetail) return;
  state.loadingDetail = true;
  try {
    const detail = await api(`/events/${encodeURIComponent(eventId)}`);
    if (state.selectedEventId !== eventId) return;
    state.detail = detail;
    renderEventDetail();
  } catch (error) {
    showToast(`事件详情加载失败：${error.message}`, true);
  } finally {
    state.loadingDetail = false;
  }
}

function renderEventDetail() {
  const detail = state.detail;
  if (!detail) {
    els["event-workspace"].hidden = true;
    els["empty-state"].hidden = false;
    return;
  }
  els["empty-state"].hidden = true;
  els["event-workspace"].hidden = false;

  els["event-status-line"].innerHTML = `
    <span class="badge ${statusClass(detail.review_status)}">${escapeHtml(reviewStatusLabel(detail.review_status))}</span>
    <span class="chip ${detail.time_status === "unverified" ? "pending" : "success"}">${escapeHtml(detail.time_status)}</span>
    <span class="chip muted">v${detail.version}</span>`;

  const severityText = detail.severity
    ? `${detail.severity}${detail.severity_source ? `（${detail.severity_source}）` : ""}`
    : "—";
  const revealText =
    detail.reveal_time_ms === null
      ? "未设置（阶段确认不会自动写入）"
      : `${formatTimecode(detail.reveal_time_ms)}${detail.reveal_end_ms !== null ? `–${formatTimecode(detail.reveal_end_ms)}` : ""}`;

  els["event-summary"].innerHTML = `
    <p class="event-description-read">${escapeHtml(detail.event_description)}</p>
    <div class="summary-grid">
      ${summaryItem("事件 ID", detail.event_id)}
      ${summaryItem("集数 / 顺序", `EP${detail.ep_no} / ${detail.event_index ?? "—"}`)}
      ${summaryItem("事件类型", detail.event_type)}
      ${summaryItem("严重度", severityText)}
      ${summaryItem("阶段", `${detail.stage_count} 个（待审 ${detail.pending_stage_count}）`)}
      ${summaryItem("揭晓点", `${detail.reveal_point_count} 个（已确认 ${detail.confirmed_reveal_point_count}）`)}
      ${summaryItem("正式揭晓时间", revealText)}
      ${summaryItem("角色", (detail.characters || []).join("、") || "—")}
      ${summaryItem("关键词", (detail.keywords || []).join("、") || "—")}
      ${summaryItem("提取来源", `${detail.extraction_source}${detail.confidence !== null ? ` / 置信度 ${detail.confidence}` : ""}`)}
    </div>`;
  els["event-raw"].textContent = prettyJson(detail.raw_evidence_json, detail.raw_evidence);

  renderEventForm(detail);
  renderStageList(detail);
  renderAuditList(detail.audit_logs || []);
}

function summaryItem(label, value) {
  return `<div class="summary-item"><span>${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong></div>`;
}

function renderEventForm(detail) {
  els["event-form"].innerHTML = `
    <label class="span-2">
      事件描述
      <textarea name="event_description" rows="2" required>${escapeHtml(detail.event_description)}</textarea>
    </label>
    <label>
      角色（逗号或换行分隔）
      <textarea name="characters" rows="2">${escapeHtml((detail.characters || []).join("\n"))}</textarea>
    </label>
    <label>
      关键词（逗号或换行分隔）
      <textarea name="keywords" rows="2">${escapeHtml((detail.keywords || []).join("\n"))}</textarea>
    </label>
    <label>
      事件类型
      <select name="event_type">${optionList(EVENT_TYPES, detail.event_type)}</select>
    </label>
    <label>
      严重度
      <select name="severity">
        <option value="">（未人工设置）</option>
        ${optionList(["high", "medium", "low"], detail.severity || "")}
      </select>
    </label>
    <label class="span-2">
      剧透内容（spoiler_content）
      <textarea name="spoiler_content" rows="2">${escapeHtml(detail.spoiler_content || "")}</textarea>
    </label>
    <label class="span-2">
      审核备注（extraction_note）
      <textarea name="extraction_note" rows="2">${escapeHtml(detail.extraction_note || "")}</textarea>
    </label>`;

  els["event-form"].onsubmit = async (event) => {
    event.preventDefault();
    await saveEvent(detail);
  };

  els["event-actions"].innerHTML = `
    <button class="button" type="button" data-event-action="save">保存修改</button>
    <button class="button button-success" type="button" data-event-action="confirm">确认事件</button>
    <button class="button button-danger" type="button" data-event-action="reject">驳回事件</button>
    <button class="button button-ghost" type="button" data-event-action="reset">重置为待审核</button>`;

  els["event-actions"].querySelectorAll("[data-event-action]").forEach((button) => {
    button.addEventListener("click", async () => {
      const action = button.dataset.eventAction;
      if (action === "save") {
        await saveEvent(detail);
      } else {
        await reviewEvent(detail, action);
      }
    });
  });
}

async function saveEvent(detail) {
  const form = els["event-form"];
  const decision = await askDecision(
    "保存事件字段",
    `事件 ${detail.event_id} 的修改将写入审计日志，raw_evidence 不会被修改。`,
    "保存修改",
  );
  if (!decision) return;

  const payload = {
    expected_version: detail.version,
    reviewer: decision.reviewer,
    reason: decision.reason,
    event_description: form.elements.event_description.value.trim(),
    characters: splitList(form.elements.characters.value),
    keywords: splitList(form.elements.keywords.value),
    severity: nullable(form.elements.severity.value),
    spoiler_content: nullable(form.elements.spoiler_content.value),
    extraction_note: nullable(form.elements.extraction_note.value),
  };
  const eventType = nullable(form.elements.event_type.value);
  if (eventType) payload.event_type = eventType;

  await runMutation("保存事件", async () => {
    await api(`/events/${encodeURIComponent(detail.event_id)}`, {
      method: "PATCH",
      body: payload,
    });
  }, true);
}

async function reviewEvent(detail, action) {
  const labels = { confirm: "确认事件", reject: "驳回事件", reset: "重置事件" };
  const decision = await askDecision(
    labels[action],
    `事件 ${detail.event_id} 的审核状态将变为 ${action === "confirm" ? "confirmed" : action === "reject" ? "rejected" : "draft"}。不会修改正式 reveal_time_ms。`,
    labels[action],
  );
  if (!decision) return;

  await runMutation(labels[action], async () => {
    await api(`/events/${encodeURIComponent(detail.event_id)}/review`, {
      method: "POST",
      body: {
        action,
        expected_version: detail.version,
        reviewer: decision.reviewer,
        reason: decision.reason,
      },
    });
  }, true);
}

function renderStageList(detail) {
  els["stage-total"].textContent = String(detail.stages.length);
  const container = els["stage-list"];
  if (detail.stages.length === 0) {
    container.innerHTML = `<div class="loading">该事件没有阶段候选。</div>`;
    return;
  }
  container.innerHTML = detail.stages.map(renderStageCard).join("");

  container.querySelectorAll("form[data-stage-form]").forEach((form) => {
    const stage = detail.stages.find((item) => item.candidate_id === form.dataset.stageForm);
    if (!stage) return;
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      await saveStage(stage, form);
    });
    form.querySelectorAll("[data-stage-action]").forEach((button) => {
      button.addEventListener("click", async () => {
        if (button.dataset.stageAction === "save") return;
        await reviewStage(stage, button.dataset.stageAction);
      });
    });
  });
}

function renderStageCard(stage) {
  const follow = Boolean(stage.is_continuation_follow);
  const current = {
    stage_label: stage.stage_label,
    stage_type: stage.stage_type,
    characters: stage.characters || [],
    trigger_time_ms: stage.trigger_time_ms,
    window_start_ms: stage.window_start_ms,
    window_end_ms: stage.window_end_ms,
    trigger_line: stage.trigger_line,
    trigger_suggestion: stage.trigger_suggestion,
    coverage: stage.coverage,
    evidence: stage.evidence,
    confidence: stage.confidence,
    boundary_note: stage.boundary_note,
  };
  const diff = renderDiff(stage.original, current, {
    trigger_time_ms: "触发时间",
    window_start_ms: "窗口开始",
    window_end_ms: "窗口结束",
    stage_label: "阶段标签",
    stage_type: "阶段类型",
    characters: "角色",
    trigger_line: "触发台词",
    trigger_suggestion: "触发建议",
    coverage: "覆盖内容",
    evidence: "证据",
    confidence: "置信度",
    boundary_note: "边界说明",
  });

  return `
    <article class="stage-card ${stage.has_changes ? "changed" : ""}">
      <div class="stage-head">
        <div class="stage-title">
          <strong>${escapeHtml(stage.stage_id || stage.candidate_id)}</strong>
          <span class="chip info">${escapeHtml(stage.stage_type || "未标注类型")}</span>
          <span class="badge ${statusClass(stage.review_status)}">${escapeHtml(reviewStatusLabel(stage.review_status))}</span>
        </div>
        <span class="chip muted">v${stage.version}</span>
      </div>
      <div class="stage-times">
        <span>窗口 <b>${formatTimecode(stage.window_start_ms)}–${formatTimecode(stage.window_end_ms)}</b></span>
        <span>触发 <b>${formatTimecode(stage.trigger_time_ms) || "—"}</b></span>
        ${follow ? `<span>有效触发（跟随最早） <b>${formatTimecode(stage.effective_trigger_time_ms) || "—"}</b></span>` : ""}
        <span>触发建议 <b>${escapeHtml(stage.trigger_suggestion || "—")}</b></span>
      </div>
      ${stage.trigger_line ? `<div class="stage-line">${escapeHtml(stage.trigger_line)}</div>` : ""}
      ${diff}
      <details class="stage-editor" ${stage.has_changes ? "open" : ""}>
        <summary>编辑阶段候选</summary>
        <form class="stage-form" data-stage-form="${escapeHtml(stage.candidate_id)}" autocomplete="off">
          <label>
            阶段标签
            <input name="stage_label" value="${escapeHtml(stage.stage_label || "")}" />
          </label>
          <label>
            阶段类型
            <select name="stage_type">${optionList(STAGE_TYPES, stage.stage_type || "")}</select>
          </label>
          <label>
            置信度
            <select name="confidence">
              <option value="">（未设置）</option>
              ${optionList(CONFIDENCE_VALUES, stage.confidence || "")}
            </select>
          </label>
          <label>
            窗口开始（mm:ss）
            <input name="window_start_ms" value="${formatTimecode(stage.window_start_ms)}" placeholder="mm:ss" />
          </label>
          <label>
            窗口结束（mm:ss）
            <input name="window_end_ms" value="${formatTimecode(stage.window_end_ms)}" placeholder="mm:ss" />
          </label>
          <label>
            触发时间（mm:ss）
            <input name="trigger_time_ms" value="${formatTimecode(stage.trigger_time_ms)}" placeholder="mm:ss" ${follow ? "disabled" : ""} />
            ${follow ? '<small class="panel-hint">延续阶段跟随最早触发点，不能单独修改。</small>' : ""}
          </label>
          <label>
            触发建议
            <select name="trigger_suggestion">
              <option value="">（未设置）</option>
              ${optionList(TRIGGER_SUGGESTIONS, stage.trigger_suggestion || "")}
            </select>
          </label>
          <label class="span-3">
            角色（逗号或换行分隔）
            <textarea name="characters" rows="2">${escapeHtml((stage.characters || []).join("\n"))}</textarea>
          </label>
          <label class="span-3">
            触发台词
            <textarea name="trigger_line" rows="2">${escapeHtml(stage.trigger_line || "")}</textarea>
          </label>
          <label class="span-3">
            覆盖内容
            <textarea name="coverage" rows="2">${escapeHtml(stage.coverage || "")}</textarea>
          </label>
          <label class="span-3">
            证据
            <textarea name="evidence" rows="2">${escapeHtml(stage.evidence || "")}</textarea>
          </label>
          <label class="span-3">
            边界说明
            <textarea name="boundary_note" rows="2">${escapeHtml(stage.boundary_note || "")}</textarea>
          </label>
          <div class="actions span-3">
            <button class="button" type="submit">保存修改</button>
            <button class="button button-success" type="button" data-stage-action="confirm">确认阶段</button>
            <button class="button button-danger" type="button" data-stage-action="reject">驳回阶段</button>
            <button class="button button-ghost" type="button" data-stage-action="reset">重置为候选</button>
          </div>
        </form>
      </details>
    </article>`;
}

async function saveStage(stage, form) {
  const decision = await askDecision(
    "保存阶段候选",
    `阶段 ${stage.stage_id || stage.candidate_id} 的修改将写入审计日志；确认状态不会自动写入事件正式揭晓时间。`,
    "保存修改",
  );
  if (!decision) return;

  const payload = {
    expected_version: stage.version,
    reviewer: decision.reviewer,
    reason: decision.reason,
    stage_label: nullable(form.elements.stage_label.value),
    stage_type: nullable(form.elements.stage_type.value),
    characters: splitList(form.elements.characters.value),
    window_start_ms: nullable(form.elements.window_start_ms.value),
    window_end_ms: nullable(form.elements.window_end_ms.value),
    trigger_line: nullable(form.elements.trigger_line.value),
    trigger_suggestion: nullable(form.elements.trigger_suggestion.value),
    coverage: nullable(form.elements.coverage.value),
    evidence: nullable(form.elements.evidence.value),
    confidence: nullable(form.elements.confidence.value),
    boundary_note: nullable(form.elements.boundary_note.value),
  };
  if (!stage.is_continuation_follow) {
    payload.trigger_time_ms = nullable(form.elements.trigger_time_ms.value);
  }

  await runMutation("保存阶段", async () => {
    await api(`/candidates/${encodeURIComponent(stage.candidate_id)}`, {
      method: "PATCH",
      body: payload,
    });
  }, true);
}

async function reviewStage(stage, action) {
  const labels = { confirm: "确认阶段", reject: "驳回阶段", reset: "重置阶段" };
  const target = action === "confirm" ? "confirmed" : action === "reject" ? "rejected" : "candidate";
  const decision = await askDecision(
    labels[action],
    `阶段 ${stage.stage_id || stage.candidate_id} 将变为 ${target}。事件正式 reveal_time_ms 保持原值不变。`,
    labels[action],
  );
  if (!decision) return;

  await runMutation(labels[action], async () => {
    await api(`/candidates/${encodeURIComponent(stage.candidate_id)}/review`, {
      method: "POST",
      body: {
        action,
        expected_version: stage.version,
        reviewer: decision.reviewer,
        reason: decision.reason,
      },
    });
  }, true);
}

async function loadReveals() {
  const params = new URLSearchParams({
    series_key: SERIES_KEY,
    limit: "100",
    offset: "0",
  });
  const status = els["reveal-filter-status"].value;
  const ep = els["reveal-filter-ep"].value.trim();
  if (status) params.set("review_status", status);
  if (ep) params.set("ep_no", ep);

  els["reveal-list"].innerHTML = `<div class="loading">正在加载跨集揭晓点…</div>`;
  try {
    const data = await api(`/reveal-points?${params.toString()}`);
    state.revealPoints = data.items;
    state.revealTotal = data.total;
    renderRevealList();
  } catch (error) {
    els["reveal-list"].innerHTML = `<div class="loading">加载失败：${escapeHtml(error.message)}</div>`;
    showToast(error.message, true);
  }
}

function renderRevealList() {
  els["reveal-total"].textContent = `共 ${state.revealTotal} 个揭晓点`;
  const container = els["reveal-list"];
  if (state.revealPoints.length === 0) {
    container.innerHTML = `<div class="loading">当前筛选没有揭晓点。</div>`;
    return;
  }

  container.innerHTML = state.revealPoints.map(renderRevealCard).join("");
  container.querySelectorAll("form[data-reveal-form]").forEach((form) => {
    const point = state.revealPoints.find((item) => String(item.id) === form.dataset.revealForm);
    if (!point) return;
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      await saveRevealPoint(point, form);
    });
    form.querySelectorAll("[data-reveal-action]").forEach((button) => {
      button.addEventListener("click", async () => {
        if (button.dataset.revealAction === "save") return;
        await reviewRevealPoint(point, button.dataset.revealAction);
      });
    });
  });
}

function renderRevealCard(point) {
  const current = {
    ep_no: point.ep_no,
    trigger_time_ms: point.trigger_time_ms,
    window_start_ms: point.window_start_ms,
    window_end_ms: point.window_end_ms,
    kind: point.kind,
    basis: point.basis,
  };
  const diff = renderDiff(point.original, current, {
    ep_no: "集数",
    trigger_time_ms: "触发时间",
    window_start_ms: "窗口开始",
    window_end_ms: "窗口结束",
    kind: "类型",
    basis: "依据",
  });

  return `
    <article class="reveal-card ${point.has_changes ? "changed" : ""}">
      <div class="reveal-head">
        <div class="reveal-title">
          <strong>${escapeHtml(point.event_id)}</strong>
          <span class="chip info">Level ${point.level}</span>
          <span class="badge ${statusClass(point.review_status)}">${escapeHtml(reviewStatusLabel(point.review_status))}</span>
        </div>
        <span class="chip muted">v${point.version}</span>
      </div>
      <div class="reveal-meta">
        <span>揭晓 EP${point.ep_no}</span>
        <span>事件 EP${point.event_ep_no ?? "?"}</span>
        <span>类型 ${escapeHtml(point.kind || "—")}</span>
        <span>触发 ${formatTimecode(point.trigger_time_ms) || "未设置"}</span>
        <span>窗口 ${point.window_start_ms === null && point.window_end_ms === null ? "未设置" : `${formatTimecode(point.window_start_ms)}–${formatTimecode(point.window_end_ms)}`}</span>
        <span>导入证据 <b>${escapeHtml(point.evidence_status)}</b></span>
      </div>
      <div class="reveal-basis">${escapeHtml(point.basis || "（无依据文本）")}</div>
      ${point.has_changes ? diff : ""}
      <details class="reveal-editor">
        <summary>编辑揭晓点</summary>
        <form class="reveal-form" data-reveal-form="${point.id}" autocomplete="off">
          <label>
            揭晓集数
            <input name="ep_no" type="number" min="1" max="100" value="${point.ep_no}" />
          </label>
          <label>
            类型
            <select name="kind">${optionList(REVEAL_KINDS, point.kind || "")}</select>
          </label>
          <label>
            触发时间（mm:ss）
            <input name="trigger_time_ms" value="${formatTimecode(point.trigger_time_ms)}" placeholder="mm:ss" />
          </label>
          <label>
            窗口开始（mm:ss，可空）
            <input name="window_start_ms" value="${formatTimecode(point.window_start_ms)}" placeholder="mm:ss" />
          </label>
          <label>
            窗口结束（mm:ss，可空）
            <input name="window_end_ms" value="${formatTimecode(point.window_end_ms)}" placeholder="mm:ss" />
          </label>
          <label>
            来源阶段
            <input value="${escapeHtml(point.source_stage_id || "—")}" disabled />
          </label>
          <label class="span-2">
            依据（确认前必须填写）
            <textarea name="basis" rows="3">${escapeHtml(point.basis || "")}</textarea>
          </label>
          <div class="actions span-2">
            <button class="button" type="submit">保存修改</button>
            <button class="button button-success" type="button" data-reveal-action="confirm">确认揭晓点</button>
            <button class="button button-danger" type="button" data-reveal-action="reject">驳回揭晓点</button>
            <button class="button button-ghost" type="button" data-reveal-action="reset">重置为待审</button>
          </div>
        </form>
      </details>
    </article>`;
}

async function saveRevealPoint(point, form) {
  const decision = await askDecision(
    "保存揭晓点",
    `揭晓点 ${point.event_id} / Level ${point.level} 的修改将写入审计日志，不影响其他揭晓点。`,
    "保存修改",
  );
  if (!decision) return;

  const payload = {
    expected_version: point.version,
    reviewer: decision.reviewer,
    reason: decision.reason,
    ep_no: Number(form.elements.ep_no.value),
    kind: nullable(form.elements.kind.value),
    trigger_time_ms: nullable(form.elements.trigger_time_ms.value),
    window_start_ms: nullable(form.elements.window_start_ms.value),
    window_end_ms: nullable(form.elements.window_end_ms.value),
    basis: nullable(form.elements.basis.value),
  };

  await runMutation("保存揭晓点", async () => {
    await api(`/reveal-points/${point.id}`, { method: "PATCH", body: payload });
  }, false);
}

async function reviewRevealPoint(point, action) {
  const labels = { confirm: "确认揭晓点", reject: "驳回揭晓点", reset: "重置揭晓点" };
  const decision = await askDecision(
    labels[action],
    `揭晓点 ${point.event_id} / Level ${point.level} 将变为 ${action === "confirm" ? "confirmed" : action === "reject" ? "rejected" : "needs_review"}。只影响这个揭晓点。`,
    labels[action],
  );
  if (!decision) return;

  await runMutation(labels[action], async () => {
    await api(`/reveal-points/${point.id}/review`, {
      method: "POST",
      body: {
        action,
        expected_version: point.version,
        reviewer: decision.reviewer,
        reason: decision.reason,
      },
    });
  }, false);
}

async function runMutation(label, mutation, reloadEvent) {
  try {
    await mutation();
    showToast(`${label}成功`);
    await Promise.allSettled([loadStats(), loadReveals()]);
    if (reloadEvent && state.selectedEventId) {
      await loadEvents();
    }
  } catch (error) {
    showToast(`${label}失败：${error.message}`, true);
  }
}

function renderAuditList(logs) {
  els["audit-panel"].hidden = logs.length === 0;
  if (logs.length === 0) return;
  els["audit-list"].innerHTML = logs
    .map((log) => {
      const fields = parseJson(log.changed_fields_json, []);
      return `
        <article class="audit-item">
          <div class="audit-top">
            <span><b>${escapeHtml(actionLabel(log.action))}</b> · ${escapeHtml(log.object_type)} ${escapeHtml(log.object_id)}</span>
            <span class="audit-meta">${escapeHtml(formatDateTime(log.created_at))} · ${escapeHtml(log.reviewer)}</span>
          </div>
          <div class="audit-reason">${escapeHtml(log.reason)}</div>
          <div class="audit-fields">changed: ${escapeHtml(Array.isArray(fields) ? fields.join(", ") || "—" : "—")}</div>
          <details class="raw-evidence">
            <summary>查看修改前后值</summary>
            <pre>${escapeHtml(prettyJson(parseJson(log.before_json, null), log.before_json))}\n---\n${escapeHtml(prettyJson(parseJson(log.after_json, null), log.after_json))}</pre>
          </details>
        </article>`;
    })
    .join("");
}

async function askDecision(title, description, actionLabel) {
  const dialog = els["decision-dialog"];
  els["decision-title"].textContent = title;
  els["decision-description"].textContent = description;
  els["decision-submit"].textContent = actionLabel;
  els["decision-reviewer"].value = state.reviewer;
  els["decision-reason"].value = "";
  dialog.returnValue = "";
  return new Promise((resolve) => {
    const onClose = () => {
      dialog.removeEventListener("close", onClose);
      if (dialog.returnValue !== "ok") {
        resolve(null);
        return;
      }
      const reviewer = els["decision-reviewer"].value.trim();
      const reason = els["decision-reason"].value.trim();
      if (!reviewer || !reason) {
        showToast("审核人和理由不能为空。", true);
        resolve(null);
        return;
      }
      state.reviewer = reviewer;
      localStorage.setItem(REVIEWER_KEY, reviewer);
      resolve({ reviewer, reason });
    };
    dialog.addEventListener("close", onClose);
    dialog.showModal();
  });
}

function renderDiff(original, current, labels) {
  if (!original) return "";
  const rows = Object.keys(original)
    .filter((key) => key in current)
    .filter((key) => !sameValue(original[key], current[key]))
    .map((key) => {
      const isTime = key.endsWith("_ms");
      const render = (value) => {
        if (isTime) return formatTimecode(value) || "—";
        if (Array.isArray(value)) return value.join("、") || "—";
        return value === null || value === undefined || value === "" ? "—" : String(value);
      };
      return `<div class="diff-row"><code>${escapeHtml(labels[key] || key)}</code><span class="old">${escapeHtml(render(original[key]))}</span><span class="new">${escapeHtml(render(current[key]))}</span></div>`;
    });
  if (rows.length === 0) return "";
  return `<div class="diff-box"><h4>原始值 → 当前值</h4>${rows.join("")}</div>`;
}

function sameValue(left, right) {
  return JSON.stringify(left ?? null) === JSON.stringify(right ?? null);
}

function statusClass(status) {
  if (status === "confirmed") return "success";
  if (status === "rejected") return "danger";
  if (status === "draft" || status === "candidate" || status === "needs_review") return "pending";
  if (status === "unverified") return "pending";
  return "muted";
}

function reviewStatusLabel(status) {
  const labels = {
    draft: "draft（待审核）",
    candidate: "candidate（待审核）",
    needs_review: "needs_review",
    confirmed: "confirmed",
    rejected: "rejected",
    unverified: "unverified",
  };
  return labels[status] || status;
}

function actionLabel(action) {
  const labels = {
    update: "修改",
    confirm: "确认",
    reject: "驳回",
    reset: "重置",
  };
  return labels[action] || action;
}

function formatTimecode(ms) {
  if (ms === null || ms === undefined || ms === "") return "";
  const totalSeconds = Math.max(0, Math.round(Number(ms) / 1000));
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  if (hours > 0) {
    return `${hours}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
  }
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
}

function formatDateTime(value) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", { hour12: false });
}

function nullable(value) {
  const cleaned = String(value ?? "").trim();
  return cleaned === "" ? null : cleaned;
}

function splitList(value) {
  return String(value ?? "")
    .split(/[\n,，;；]+/)
    .map((item) => item.trim())
    .filter(Boolean);
}

function optionList(values, selected) {
  return values
    .map(
      (value) =>
        `<option value="${escapeHtml(value)}" ${value === selected ? "selected" : ""}>${escapeHtml(value)}</option>`,
    )
    .join("");
}

function parseJson(value, fallback) {
  if (value === null || value === undefined) return fallback;
  if (typeof value !== "string") return value;
  try {
    return JSON.parse(value);
  } catch (_error) {
    return fallback;
  }
}

function prettyJson(parsed, raw) {
  if (parsed !== null && parsed !== undefined) {
    try {
      return JSON.stringify(parsed, null, 2);
    } catch (_error) {
      // Fall through to the raw string.
    }
  }
  return raw || "";
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => {
    const map = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
    return map[char];
  });
}

let toastTimer = null;
function showToast(message, isError = false) {
  const toast = els["toast"];
  toast.textContent = message;
  toast.classList.toggle("error", Boolean(isError));
  toast.hidden = false;
  if (toastTimer) window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => {
    toast.hidden = true;
  }, isError ? 6500 : 3200);
}
