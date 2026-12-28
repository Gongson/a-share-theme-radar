const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => [...document.querySelectorAll(sel)];
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const fmt1 = (v) => (Number.isFinite(Number(v)) ? Number(v).toFixed(1) : "—");
const fmt0 = (v) => (Number.isFinite(Number(v)) ? Number(v).toFixed(0) : "—");
const esc = (s) =>
  String(s ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
const fmtPctPts = (v, digits = 1) =>
  Number.isFinite(Number(v)) ? `${Number(v) >= 0 ? "+" : ""}${Number(v).toFixed(digits)}%` : "—";

const WEIGHT_KEYS = ["R", "B", "A", "L", "P"];
const SCORE_META = {
  Hot: { label: "综合热度", en: "HOT SCORE", color: "#ffb45c", desc: "按当前权重合成的综合热度；只用于本页排序。" },
  R: { label: "相对强度", en: "RELATIVE STRENGTH", color: "#ffd28a", desc: "5/10/20日相对基准超额的同类分位。" },
  B: { label: "扩散健康", en: "BREADTH HEALTH", color: "#5ee7d4", desc: "相对广度、均线、残余超额与新高的合成。" },
  A: { label: "成交关注", en: "ATTENTION", color: "#f6cb67", desc: "成交占比变化、水平与大单净流入的合成。" },
  L: { label: "龙头接力", en: "LEADERSHIP", color: "#ff8f5e", desc: "龙头强度与题材接力生态；行业只使用通用龙头项。" },
  P: { label: "持续性", en: "PERSISTENCE", color: "#8aa8ff", desc: "强势出现频率、连续天数与多窗口同向性。" },
};
const WEIGHT_META = {
  R: { short: "强度", name: "S^R", color: "#ffd28a", desc: "5/10/20日超额分位" },
  B: { short: "广度", name: "S^B", color: "#5ee7d4", desc: "扩散与残余超额" },
  A: { short: "成交", name: "S^A", color: "#f6cb67", desc: "成交占比与大单" },
  L: { short: "龙头", name: "S^L", color: "#ff8f5e", desc: "龙头 / 接力生态" },
  P: { short: "持续", name: "S^P", color: "#8aa8ff", desc: "过去10/20日持续性" },
};
const THRESHOLD_META = [
  { key: "R", short: "强度门槛", long: "5/10/20日强度", color: "#ffd28a", min: 40, max: 90 },
  { key: "B", short: "扩散门槛", long: "扩散健康", color: "#5ee7d4", min: 30, max: 85 },
  { key: "A", short: "成交门槛", long: "成交关注", color: "#f6cb67", min: 30, max: 85 },
  { key: "P", short: "持续门槛", long: "持续性", color: "#8aa8ff", min: 25, max: 85 },
  { key: "C", short: "拥挤警戒", long: "C ≥ 此值 = 高潮/拥挤", color: "#ff6b7c", min: 60, max: 95 },
];
const PRESETS = [
  { key: "v11", label: "V1.1 默认", weights: { R: 35, B: 25, A: 20, L: 10, P: 10 } },
  { key: "strength", label: "强度优先", weights: { R: 50, B: 20, A: 10, L: 10, P: 10 } },
  { key: "breadth", label: "广度优先", weights: { R: 20, B: 45, A: 15, L: 10, P: 10 } },
  { key: "capital", label: "成交优先", weights: { R: 20, B: 20, A: 40, L: 10, P: 10 } },
  { key: "theme", label: "题材短线", weights: { R: 30, B: 15, A: 15, L: 25, P: 15 } },
];
const TONE_COLORS = {
  hot: "#ffb45c",
  warm: "#ffd28a",
  good: "#6fe3a6",
  cool: "#55c7e4",
  risk: "#ff5f73",
  warn: "#f6cb67",
  neutral: "#7d90ad",
};
const SORT_LABELS = { hot: "Hot", sr: "S^R", sb: "S^B", sa: "S^A", sl: "S^L", sp: "S^P", e5: "5日超额", c: "拥挤风险" };

const state = {
  data: null,
  type: null,
  selectedId: null,
  weights: { R: 35, B: 25, A: 20, L: 10, P: 10 },
  thresholds: { R: 70, B: 55, A: 50, P: 50, C: 80 },
  presetKey: "v11",
  minMembers: 8,
  onlyConfirmed: false,
  onlyClusterMain: true,
  onlyReliable: true,
  search: "",
  sortBy: "hot",
  topN: "20",
  indFilter: "all",
  toastTimer: null,
  navObserved: false,
};

function debounce(fn, wait) {
  let t;
  return (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), wait);
  };
}

function showToast(msg) {
  const el = $("#toast");
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => el.classList.remove("show"), 3200);
}

function percentileRankHigh(values) {
  const pairs = values
    .map((value, index) => ({ value: Number(value), index }))
    .filter((p) => Number.isFinite(p.value))
    .sort((a, b) => a.value - b.value);
  const out = new Array(values.length).fill(50);
  const n = pairs.length;
  if (n === 0) return out;
  if (n === 1) {
    out[pairs[0].index] = 50;
    return out;
  }
  let i = 0;
  while (i < n) {
    let j = i;
    while (j + 1 < n && pairs[j + 1].value === pairs[i].value) j += 1;
    const score = ((i + j) / 2 / (n - 1)) * 100;
    for (let k = i; k <= j; k += 1) out[pairs[k].index] = score;
    i = j + 1;
  }
  return out;
}

function effectiveWeights() {
  const sum = WEIGHT_KEYS.reduce((s, k) => s + Number(state.weights[k] || 0), 0);
  if (sum <= 0) {
    return { R: 0.2, B: 0.2, A: 0.2, L: 0.2, P: 0.2 };
  }
  return Object.fromEntries(WEIGHT_KEYS.map((k) => [k, Number(state.weights[k] || 0) / sum]));
}

function currentType() {
  return state.data?.types.find((t) => t.key === state.type) || state.data?.types[0];
}

function findBasket(id) {
  return state.data?.baskets.find((b) => b.id === id) || null;
}

function getSelected() {
  return findBasket(state.selectedId);
}

function getBaseItems() {
  if (!state.data) return [];
  return state.data.baskets.filter((b) => {
    if (b.type !== state.type) return false;
    if (state.onlyReliable && !b.reliable) return false;
    if (Number(b.nEff) < Number(state.minMembers)) return false;
    if (state.onlyClusterMain && b.type === "concept" && b.cluster && !b.cluster.primary) return false;
    return true;
  });
}

function getVisibleItems() {
  const q = state.search.trim().toLowerCase();
  const items = getBaseItems().filter((b) => {
    if (state.onlyConfirmed && !b.dynConfirm) return false;
    if (!q) return true;
    return `${b.name} ${b.fullName} ${b.typeLabel} ${b.groupLabel} ${b.code || ""}`.toLowerCase().includes(q);
  });
  const direction = state.sortBy === "name" ? 1 : -1;
  items.sort((a, b) => {
    let av;
    let bv;
    if (state.sortBy === "name") {
      av = a.name;
      bv = b.name;
    } else if (state.sortBy === "hot") {
      av = a.dynHot;
      bv = b.dynHot;
    } else if (state.sortBy === "sr" || state.sortBy === "sb" || state.sortBy === "sa" || state.sortBy === "sl" || state.sortBy === "sp") {
      const k = state.sortBy.slice(1).toUpperCase();
      av = a.S[k];
      bv = b.S[k];
    } else if (state.sortBy === "e5") {
      av = a.metrics.E5;
      bv = b.metrics.E5;
    } else if (state.sortBy === "c") {
      av = a.C;
      bv = b.C;
    } else {
      av = a.dynHot;
      bv = b.dynHot;
    }
    if (typeof av === "string") return av.localeCompare(bv, "zh-CN") * direction;
    if (!Number.isFinite(av) && !Number.isFinite(bv)) return (b.dynHot || 0) - (a.dynHot || 0);
    if (!Number.isFinite(av)) return 1;
    if (!Number.isFinite(bv)) return -1;
    if (av === bv) return (b.dynHot || 0) - (a.dynHot || 0);
    return (av - bv) * direction;
  });
  return items;
}

function recomputeAll() {
  const ew = effectiveWeights();
  for (const tm of state.data.types) {
    const group = state.data.baskets.filter((b) => b.type === tm.key);
    for (const b of group) {
      b.dynHot =
        ew.R * b.S.R +
        ew.B * b.S.B +
        ew.A * b.S.A +
        ew.L * b.S.L +
        ew.P * b.S.P;
    }
    const hotPct = percentileRankHigh(group.map((b) => b.dynHot));
    group.forEach((b, i) => {
      b.dynHotPct = hotPct[i];
      const m = b.metrics;
      b.dynConfirm =
        b.S.R >= state.thresholds.R &&
        b.S.B >= state.thresholds.B &&
        b.S.A >= state.thresholds.A &&
        b.S.P >= state.thresholds.P &&
        Number.isFinite(m.EexK) &&
        m.EexK > 0 &&
        m.Nplus >= 2 &&
        m.VP === 1;
      const [label, tone] = deriveState(b);
      b.dynState = label;
      b.dynTone = tone;
    });
  }
}

function deriveState(b) {
  const m = b.metrics;
  if (b.dynConfirm && b.C >= state.thresholds.C) return ["高潮 / 拥挤", "risk"];
  if (b.dynConfirm) return ["确认热点", "good"];
  if (m.DPV === 1 && Number.isFinite(m.E5) && m.E5 < 0 && b.S.R < 50 && b.S.B < 40) return ["退潮观察", "risk"];
  if (b.S.R >= state.thresholds.R && (b.S.B < state.thresholds.B || !Number.isFinite(m.EexK) || m.EexK <= 0)) {
    return ["龙头 / 单票拉动", "warn"];
  }
  if (Number.isFinite(m.E5) && m.E5 > 0 && Number.isFinite(m.Rb5) && m.Rb5 <= 0) return ["防御型相对强势", "cool"];
  if (b.dynHotPct >= 80 || b.S.R >= state.thresholds.R) return ["观察 / 升温", "warm"];
  return ["落后 / 非热点", "neutral"];
}

function ensureSelection(items) {
  if (!items.length) {
    state.selectedId = null;
    return;
  }
  if (!state.selectedId || !items.some((b) => b.id === state.selectedId)) {
    state.selectedId = items[0].id;
  }
}

function selectItem(id) {
  if (!findBasket(id)) return;
  state.selectedId = id;
  renderAll();
}

function syncFilterInputs() {
  $("#searchInput").value = state.search;
  $("#onlyConfirmed").checked = state.onlyConfirmed;
  $("#onlyClusterMain").checked = state.onlyClusterMain;
  $("#onlyReliable").checked = state.onlyReliable;
  $("#sortBy").value = state.sortBy;
  $("#topN").value = state.topN;
  $("#minMembers").value = state.minMembers;
  $("#minMembersLabel").textContent = state.minMembers;
}

function syncControls() {
  const ew = effectiveWeights();
  for (const btn of $$("#universeTabs [data-type]")) {
    btn.classList.toggle("active", btn.dataset.type === state.type);
  }
  for (const btn of $$("#presetButtons [data-preset]")) {
    btn.classList.toggle("active", btn.dataset.preset === state.presetKey);
  }
  for (const k of WEIGHT_KEYS) {
    const el = $(`input[data-weight="${k}"]`);
    if (el) el.value = state.weights[k];
    const val = $(`#wval-${k}`);
    const eff = $(`#weff-${k}`);
    if (val) val.textContent = `${Math.round(Number(state.weights[k]))}`;
    if (eff) eff.textContent = `${(ew[k] * 100).toFixed(0)}%`;
  }
  for (const el of $$("#thresholdGrid input[data-threshold]")) {
    const k = el.dataset.threshold;
    el.value = state.thresholds[k];
    const label = $(`#thval-${k}`);
    if (label) label.textContent = `${state.thresholds[k]}`;
  }
  const sum = WEIGHT_KEYS.reduce((s, k) => s + Number(state.weights[k] || 0), 0);
  const preset = PRESETS.find((p) => p.key === state.presetKey);
  $("#effectiveWeightsText").textContent =
    sum <= 0 ? "权重全 0 → 等权" : preset ? `${preset.label} · 已归一化` : "自定义权重 · 已归一化";
  $("#onlyConfirmed").checked = state.onlyConfirmed;
  $("#onlyClusterMain").checked = state.onlyClusterMain;
  $("#onlyReliable").checked = state.onlyReliable;
  $("#sortBy").value = state.sortBy;
  $("#topN").value = state.topN;
  $("#minMembers").value = state.minMembers;
  $("#minMembersLabel").textContent = state.minMembers;
}

function initControls() {
  const types = state.data.types;
  $("#universeTabs").innerHTML = types
    .map(
      (t) =>
        `<button class="chip-btn" type="button" role="tab" data-type="${esc(t.key)}">${esc(t.label)} <small>${t.count}</small></button>`
    )
    .join("");
  $("#presetButtons").innerHTML = PRESETS.map(
    (p) => `<button class="chip-btn preset" type="button" data-preset="${esc(p.key)}">${esc(p.label)}</button>`
  ).join("");
  $("#weightGrid").innerHTML = WEIGHT_KEYS.map((k) => {
    const m = WEIGHT_META[k];
    return `
      <div class="weight-card" style="--c:${m.color}">
        <div class="weight-head"><span>${esc(m.short)} · ${esc(m.name)}</span><b id="wval-${k}">${Math.round(state.weights[k])}</b></div>
        <input type="range" min="0" max="100" step="1" value="${state.weights[k]}" data-weight="${k}" aria-label="${esc(m.short)}权重" />
        <div class="weight-effective"><span>${esc(m.desc)}</span><b id="weff-${k}">—</b></div>
      </div>`;
  }).join("");
  $("#thresholdGrid").innerHTML = THRESHOLD_META.map((t) => `
    <div class="threshold-card" style="--c:${t.color}">
      <div class="th-top"><span>${esc(t.short)} · ${esc(t.long)}</span><b id="thval-${t.key}">${state.thresholds[t.key]}</b></div>
      <input type="range" min="${t.min}" max="${t.max}" step="1" value="${state.thresholds[t.key]}" data-threshold="${t.key}" aria-label="${esc(t.short)}" />
    </div>`).join("");

  $("#universeTabs").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-type]");
    if (!btn) return;
    state.type = btn.dataset.type;
    state.selectedId = null;
    state.indFilter = "all";
    renderAll();
  });
  $("#presetButtons").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-preset]");
    if (!btn) return;
    const p = PRESETS.find((x) => x.key === btn.dataset.preset);
    if (!p) return;
    state.weights = { ...p.weights };
    state.presetKey = p.key;
    renderAll();
  });
  $("#weightGrid").addEventListener("input", (e) => {
    const k = e.target.dataset?.weight;
    if (!k) return;
    state.weights[k] = Number(e.target.value);
    state.presetKey = "custom";
    renderAll();
  });
  $("#thresholdGrid").addEventListener("input", (e) => {
    const k = e.target.dataset?.threshold;
    if (!k) return;
    state.thresholds[k] = Number(e.target.value);
    renderAll();
  });
  $("#resetControls").addEventListener("click", resetAll);
  syncFilterInputs();
}

function resetAll() {
  state.weights = { R: 35, B: 25, A: 20, L: 10, P: 10 };
  state.thresholds = { R: 70, B: 55, A: 50, P: 50, C: 80 };
  state.presetKey = "v11";
  state.minMembers = state.data.minMembers || 8;
  state.onlyConfirmed = false;
  state.onlyClusterMain = true;
  state.onlyReliable = true;
  state.search = "";
  state.sortBy = "hot";
  state.topN = "20";
  state.indFilter = "all";
  syncFilterInputs();
  renderAll();
}

function renderAll() {
  if (!state.data) return;
  recomputeAll();
  const visible = getVisibleItems();
  ensureSelection(visible);
  syncControls();
  const selected = getSelected();
  renderMeta();
  renderHero(selected);
  renderScores(selected);
  renderRanking(visible);
  renderTopBars(visible);
  renderMatrix(visible);
  renderFocus(selected);
  renderIndicators(selected);
  renderDataStrip();
}

function renderMeta() {
  const d = state.data;
  $("#modeText").textContent = d.dataStatus.modeLabel || "Tushare 实盘";
  $("#modeBadge").classList.add("live");
  $("#asOfTop").textContent = d.asOf;
  $("#asOfMain").textContent = d.asOf;
  $("#sourceLabel").textContent = d.dataStatus.source;
  $("#heroNoteText").textContent = d.heroNote;
  $("#universeText").textContent = currentType()?.label || "—";
  document.title = `行业热点雷达 · ${d.asOf}`;
}

function renderHero(selected) {
  const badge = $("#stateTone");
  if (!selected) {
    badge.className = "state-badge tone-neutral";
    badge.textContent = "无结果";
    $("#stateTitle").textContent = "当前筛选没有标的";
    $("#stateTagline").textContent = "调整条件或清空搜索";
    $("#stateSummary").textContent = "请放宽门槛、成员数或只显示确认条件。";
    return;
  }
  const s = selected;
  badge.className = `state-badge tone-${s.dynTone}`;
  badge.textContent = s.dynState;
  $("#stateTitle").textContent = s.name;
  $("#stateTagline").textContent = `Hot ${fmt1(s.dynHot)} · ${s.dynState} · 拥挤风险 C ${fmt1(s.C)}`;
  $("#stateSummary").textContent = `${s.typeLabel}${s.type === "industry_l2" ? " · " + s.groupLabel : ""} · ${s.nEff} 只有效成分。5日超额 ${fmtPctPts(s.metrics.E5)}，扩散健康 ${fmt1(s.S.B)}，成交关注 ${fmt1(s.S.A)}，持续性 ${fmt1(s.S.P)}。${s.dynConfirm ? "当前满足确认条件；" : "当前未通过确认条件；"}新闻层暂未接入。`;
}

function hotGrade(v, thresholds) {
  if (v >= 80) return ["很热", "hot"];
  if (v >= 65) return ["偏热", "warm"];
  if (v >= 50) return ["温和", "neutral"];
  return ["偏冷", "cool"];
}

function scoreGrade(b, key) {
  const t = state.thresholds;
  const s = b.S;
  if (key === "Hot") return hotGrade(b.dynHot, t);
  if (key === "R") {
    if (s.R >= t.R) return ["强", "hot"];
    if (s.R >= 60) return ["偏强", "warm"];
    if (s.R >= 40) return ["中性", "neutral"];
    return ["偏弱", "cool"];
  }
  if (key === "B") {
    if (s.B >= 65) return ["扩散健康", "good"];
    if (s.B >= t.B) return ["偏强", "warm"];
    if (s.B >= 40) return ["中性", "neutral"];
    return ["收缩", "cool"];
  }
  if (key === "A") {
    if (s.A >= 70) return ["关注高", "warm"];
    if (s.A >= t.A) return ["正常", "neutral"];
    return ["关注低", "cool"];
  }
  if (key === "L") {
    if (s.L >= 70) return ["龙头活跃", "hot"];
    if (s.L >= 50) return ["中等", "warm"];
    if (s.L >= 35) return ["中性", "neutral"];
    return ["偏弱", "cool"];
  }
  if (s.P >= 65) return ["持续性强", "good"];
  if (s.P >= t.P) return ["偏强", "warm"];
  if (s.P >= 40) return ["中性", "neutral"];
  return ["待确认", "cool"];
}

function renderScores(selected) {
  const strip = $("#scoreStrip");
  if (!selected) {
    strip.innerHTML = "";
    return;
  }
  const C = 2 * Math.PI * 40;
  strip.innerHTML = ["Hot", "R", "B", "A", "L", "P"]
    .map((key) => {
      const meta = SCORE_META[key];
      const value = key === "Hot" ? selected.dynHot : selected.S[key];
      const [stateLabel, tone] = scoreGrade(selected, key);
      const color = TONE_COLORS[tone] || meta.color;
      const offset = C * (1 - clamp(Number(value), 0, 100) / 100);
      return `
        <article class="score-card" style="--tone:${color}">
          <div class="gauge" aria-label="${esc(meta.label)} ${fmt1(value)} 分">
            <svg viewBox="0 0 100 100" aria-hidden="true">
              <circle class="gauge-track" cx="50" cy="50" r="40"></circle>
              <circle class="gauge-value" cx="50" cy="50" r="40" stroke-dasharray="${C.toFixed(2)}" stroke-dashoffset="${offset.toFixed(2)}"></circle>
            </svg>
            <div class="gauge-num"><b>${fmt1(value)}</b><small>/ 100</small></div>
          </div>
          <div class="score-info">
            <div class="score-head"><span class="score-label">${esc(meta.label)}</span><span class="score-tone tone-${tone}">${esc(stateLabel)}</span></div>
            <span class="score-en">${esc(meta.en)}</span>
            <p class="score-desc">${esc(meta.desc)}</p>
          </div>
        </article>`;
    })
    .join("");
}

function renderRanking(visible) {
  const limit = state.topN === "all" ? visible.length : Number(state.topN);
  const items = visible.slice(0, limit);
  const typeLabel = currentType()?.label || "全部";
  $("#rankSub").textContent = `${typeLabel} · 按 ${SORT_LABELS[state.sortBy] || "Hot"} 排序 · 显示 ${items.length}/${visible.length}`;
  $("#rankCount").textContent = `${visible.length} 个符合`;
  $("#rankCount").className = "panel-chip tone-neutral";
  const body = $("#rankBody");
  if (!items.length) {
    body.innerHTML = `<tr><td colspan="12"><div class="table-empty">当前筛选下没有标的。试着放宽门槛、成员数，或关闭“只看确认热点”。</div></td></tr>`;
    return;
  }
  body.innerHTML = items
    .map((b, index) => {
      const m = b.metrics;
      const clusterTag =
        b.type === "concept" && b.cluster && b.cluster.size > 1
          ? `<span class="mini-tag">${b.cluster.primary ? "簇主" : "同簇"}</span>`
          : "";
      const sub = `${b.typeLabel}${b.type === "industry_l2" ? " · " + b.groupLabel : ""} · ${b.nEff} 成分${b.narrow ? " · 窄基" : ""}`;
      const riskClass = b.C >= state.thresholds.C ? "risk-high" : b.C >= 60 ? "risk-warm" : "";
      const e5Class = m.E5 > 0 ? "" : "num-muted";
      return `
        <tr data-id="${esc(b.id)}" class="${b.id === state.selectedId ? "selected" : ""}">
          <td class="rank-num">${String(index + 1).padStart(2, "0")}</td>
          <td><span class="rank-name"><b>${esc(b.name)}${clusterTag}</b><small>${esc(sub)}</small></span></td>
          <td><span class="pill tone-${b.dynTone}">${esc(b.dynState)}</span></td>
          <td class="hot-cell">${fmt1(b.dynHot)}</td>
          <td>${fmt1(b.S.R)}</td>
          <td>${fmt1(b.S.B)}</td>
          <td>${fmt1(b.S.A)}</td>
          <td>${fmt1(b.S.L)}</td>
          <td>${fmt1(b.S.P)}</td>
          <td class="${riskClass}">${fmt1(b.C)}</td>
          <td class="${e5Class}">${fmtPctPts(m.E5)}</td>
          <td>${b.nEff}</td>
        </tr>`;
    })
    .join("");
}

function renderTopBars(visible) {
  const items = [...visible].sort((a, b) => b.dynHot - a.dynHot).slice(0, 12);
  $("#topBarsCount").textContent = `${items.length} / ${visible.length}`;
  $("#topBarsSub").textContent = `${currentType()?.label || "当前观察池"} · 按 Hot 排序`;
  const wrap = $("#topBars");
  if (!items.length) {
    wrap.innerHTML = `<div class="leader-empty">当前筛选下没有热点。</div>`;
    return;
  }
  wrap.innerHTML = items
    .map((b, i) => {
      const color = TONE_COLORS[b.dynTone] || "#ffb45c";
      return `
        <div class="hbar-row ${b.id === state.selectedId ? "selected" : ""}" data-id="${esc(b.id)}">
          <div class="hbar-rank">${String(i + 1).padStart(2, "0")}</div>
          <div class="hbar-main">
            <div class="hbar-top"><span class="hbar-name">${esc(b.name)}</span></div>
            <div class="hbar-sub">${esc(b.dynState)} · C ${fmt1(b.C)} · 5日超额 ${fmtPctPts(b.metrics.E5)}</div>
            <div class="hbar-track"><i style="width:${clamp(b.dynHot, 0, 100).toFixed(1)}%;--hbar:${color}"></i></div>
          </div>
          <div class="hbar-score"><b>${fmt1(b.dynHot)}</b><small>Hot</small></div>
        </div>`;
    })
    .join("");
}

function renderMatrix(visible) {
  const host = $("#matrixSvg");
  const tip = $("#matrixTip");
  tip.hidden = true;
  const byHot = [...visible].sort((a, b) => b.dynHot - a.dynHot);
  const shown = byHot.slice(0, 80);
  $("#matrixChip").textContent = `${shown.length} 个 · 确认 ${shown.filter((b) => b.dynConfirm).length}`;
  $("#matrixSub").textContent = `S^R · S^B · 气泡大小 = Hot · 取当前池 Hot 前 ${Math.min(80, visible.length)}`;
  $("#matrixNote").textContent = `虚线为当前确认门槛：S^R ${state.thresholds.R}、S^B ${state.thresholds.B}；C 风险单独显示，避免把“很热”误读成“很健康”。`;
  if (!shown.length) {
    host.innerHTML = `<div class="matrix-empty">当前筛选下没有可绘制的热点。</div>`;
    return;
  }
  const W = 640;
  const H = 412;
  const left = 58;
  const top = 30;
  const w = 552;
  const h = 326;
  const right = left + w;
  const bottom = top + h;
  const x = (v) => left + (clamp(v, 0, 100) / 100) * w;
  const y = (v) => top + (1 - clamp(v, 0, 100) / 100) * h;
  const tr = state.thresholds.R;
  const tb = state.thresholds.B;
  const quad = [
    { x: left, y: top, w: x(tr) - left, h: y(tb) - top, fill: "rgba(127,169,255,.055)" },
    { x: x(tr), y: top, w: right - x(tr), h: y(tb) - top, fill: "rgba(94,231,212,.06)" },
    { x: left, y: y(tb), w: x(tr) - left, h: bottom - y(tb), fill: "rgba(255,95,115,.045)" },
    { x: x(tr), y: y(tb), w: right - x(tr), h: bottom - y(tb), fill: "rgba(255,180,92,.055)" },
  ];
  const grid = [0, 20, 40, 60, 80, 100]
    .map((v) => {
      const px = x(v);
      const py = y(v);
      return `
        <line x1="${left}" y1="${py.toFixed(1)}" x2="${right}" y2="${py.toFixed(1)}" class="chart-grid-line"></line>
        <line x1="${px.toFixed(1)}" y1="${top}" x2="${px.toFixed(1)}" y2="${bottom}" class="chart-grid-line"></line>
        <text class="chart-axis-text" x="${px.toFixed(1)}" y="${bottom + 17}" text-anchor="middle">${v}</text>
        <text class="chart-axis-text" x="${left - 9}" y="${(py + 3).toFixed(1)}" text-anchor="end">${v}</text>`;
    })
    .join("");
  const dots = [...shown]
    .sort((a, b) => a.dynHot - b.dynHot)
    .map((b) => {
      const px = x(b.S.R);
      const py = y(b.S.B);
      const r = 4.2 + (clamp(b.dynHot, 0, 100) / 100) * 5.3;
      const color = TONE_COLORS[b.dynTone] || "#7d90ad";
      return `<circle class="mx-dot" data-id="${esc(b.id)}" cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="${r.toFixed(1)}" fill="${color}" fill-opacity="0.74" stroke="#07101d" stroke-width="1.2" tabindex="0" role="button" aria-label="${esc(b.name)}"></circle>`;
    })
    .join("");
  const labels = [...shown]
    .slice(0, 10)
    .map((b) => {
      const anchor = x(b.S.R) > W - 130 ? "end" : "start";
      const dx = anchor === "end" ? -8 : 8;
      const label = b.name.length > 11 ? b.name.slice(0, 10) + "…" : b.name;
      return `<text class="matrix-dot-label" x="${(x(b.S.R) + dx).toFixed(1)}" y="${(y(b.S.B) - 8).toFixed(1)}" text-anchor="${anchor}">${esc(label)}</text>`;
    })
    .join("");
  host.innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="相对强度与扩散健康热点矩阵">
      ${quad.map((q) => `<rect x="${q.x}" y="${q.y}" width="${q.w}" height="${q.h}" fill="${q.fill}"></rect>`).join("")}
      ${grid}
      <line x1="${x(tr).toFixed(1)}" y1="${top}" x2="${x(tr).toFixed(1)}" y2="${bottom}" stroke="rgba(255,180,92,.62)" stroke-width="1" stroke-dasharray="3 5"></line>
      <line x1="${left}" y1="${y(tb).toFixed(1)}" x2="${right}" y2="${y(tb).toFixed(1)}" stroke="rgba(94,231,212,.5)" stroke-width="1" stroke-dasharray="3 5"></line>
      <rect x="${left}" y="${top}" width="${w}" height="${h}" fill="none" stroke="rgba(151,176,220,.22)"></rect>
      <text class="matrix-axis-label" x="${left}" y="16">扩散健康 S^B ↑</text>
      <text class="matrix-axis-label" x="${right}" y="${H - 8}" text-anchor="end">相对强度 S^R →</text>
      <text class="matrix-quadrant-title" x="${left + 12}" y="${top + 20}">冷 · 广</text>
      <text class="matrix-quadrant-title" x="${right - 12}" y="${top + 20}" text-anchor="end">强 + 广</text>
      <text class="matrix-quadrant-title" x="${left + 12}" y="${bottom - 12}">弱 + 窄</text>
      <text class="matrix-quadrant-title" x="${right - 12}" y="${bottom - 12}" text-anchor="end">强但窄</text>
      ${dots}
      ${labels}
    </svg>`;
  host.querySelectorAll(".mx-dot").forEach((dot) => {
    const id = dot.dataset.id;
    const b = findBasket(id);
    if (!b) return;
    const show = (e) => {
      tip.innerHTML = `
        <div class="tt-title">${esc(b.name)}</div>
        <div class="tt-row"><span>状态</span><b>${esc(b.dynState)}</b></div>
        <div class="tt-row"><span>Hot</span><b>${fmt1(b.dynHot)}</b></div>
        <div class="tt-row"><span>强度 S^R</span><b>${fmt1(b.S.R)}</b></div>
        <div class="tt-row"><span>扩散 S^B</span><b>${fmt1(b.S.B)}</b></div>
        <div class="tt-row"><span>拥挤 C</span><b>${fmt1(b.C)}</b></div>`;
      tip.hidden = false;
      move(e);
    };
    const move = (e) => {
      if (tip.hidden) return;
      const wr = $("#matrixWrap").getBoundingClientRect();
      const tw = tip.offsetWidth;
      const th = tip.offsetHeight;
      let leftTip = e.clientX - wr.left + 14;
      if (leftTip + tw > wr.width - 4) leftTip = e.clientX - wr.left - tw - 14;
      leftTip = clamp(leftTip, 4, Math.max(4, wr.width - tw - 4));
      const topTip = clamp(e.clientY - wr.top - 18, 4, Math.max(4, wr.height - th - 4));
      tip.style.left = `${leftTip}px`;
      tip.style.top = `${topTip}px`;
    };
    dot.addEventListener("pointerenter", show);
    dot.addEventListener("pointermove", move);
    dot.addEventListener("pointerleave", () => {
      tip.hidden = true;
    });
    dot.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        selectItem(id);
      }
    });
    dot.addEventListener("click", () => selectItem(id));
  });
}

function renderFocus(selected) {
  const leaders = $("#leadersBody");
  const focusChip = $("#focusStateChip");
  if (!selected) {
    $("#focusSub").textContent = "点击排行榜切换";
    focusChip.textContent = "—";
    focusChip.className = "panel-chip tone-neutral";
    leaders.innerHTML = `<div class="leader-empty">当前筛选下没有焦点。</div>`;
    $("#sparkChart").innerHTML = "";
    $("#sparkChip").textContent = "—";
    return;
  }
  $("#focusSub").textContent = `${selected.name} · ${selected.typeLabel} · ${selected.nEff} 有效成分`;
  focusChip.textContent = selected.dynState;
  focusChip.className = `panel-chip tone-${selected.dynTone}`;
  if (!selected.leaders?.length) {
    leaders.innerHTML = `<div class="leader-empty">当前没有可用的龙头股数据。</div>`;
  } else {
    leaders.innerHTML = selected.leaders
      .map((s, i) => `
        <div class="leader-item">
          <div class="l-rank">${String(i + 1).padStart(2, "0")}</div>
          <div class="l-name">${esc(s.name)}<small>${esc(s.code)}${s.limitTimes > 0 ? ` · 连板 ${s.limitTimes}` : ""}</small></div>
          <div class="l-ret">${fmtPctPts(s.ret5)}</div>
          <div class="l-sub">超额 ${fmtPctPts(s.excess5)}<br>今日 ${fmtPctPts(s.pct1d)}</div>
        </div>`)
      .join("");
  }
  renderSparkline(selected);
}

function renderSparkline(selected) {
  const host = $("#sparkChart");
  const values = (selected.e5History || []).map((v) => (Number.isFinite(v) ? Number(v) : null));
  const valid = values.filter((v) => v !== null);
  if (!valid.length) {
    host.innerHTML = `<div class="leader-empty">历史样本不足。</div>`;
    $("#sparkChip").textContent = "—";
    return;
  }
  const W = 500;
  const H = 180;
  const L = 42;
  const R = 12;
  const T = 14;
  const B = 22;
  const pw = W - L - R;
  const ph = H - T - B;
  let lo = Math.min(...valid, 0);
  let hi = Math.max(...valid, 0);
  const pad = Math.max(0.5, (hi - lo) * 0.18);
  lo -= pad;
  hi += pad;
  const x = (i) => L + (i / Math.max(1, values.length - 1)) * pw;
  const y = (v) => T + (1 - (v - lo) / (hi - lo)) * ph;
  const pts = values.map((v, i) => ({ x: x(i), y: v === null ? null : y(v), v }));
  let d = "";
  let inSeg = false;
  for (const p of pts) {
    if (p.v === null) {
      inSeg = false;
      continue;
    }
    d += `${inSeg ? " L" : " M"} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`;
    inSeg = true;
  }
  const validPts = pts.filter((p) => p.v !== null);
  const first = validPts[0];
  const last = validPts[validPts.length - 1];
  const area = d && first && last
    ? `${d} L ${last.x.toFixed(1)} ${(T + ph).toFixed(1)} L ${first.x.toFixed(1)} ${(T + ph).toFixed(1)} Z`
    : "";
  const ticks = [lo, 0, hi];
  const grid = ticks.map((v) => `
    <line x1="${L}" y1="${y(v).toFixed(1)}" x2="${W - R}" y2="${y(v).toFixed(1)}" class="${Math.abs(v) < 0.001 ? "spark-zero" : "spark-grid"}"></line>
    <text class="spark-axis" x="${L - 7}" y="${(y(v) + 3).toFixed(1)}" text-anchor="end">${v.toFixed(1)}%</text>`).join("");
  host.innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(selected.name)} 20日相对强度轨迹">
      <defs><linearGradient id="sparkFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ffb45c" stop-opacity=".34"/><stop offset="1" stop-color="#ffb45c" stop-opacity="0"/></linearGradient></defs>
      ${grid}
      ${area ? `<path class="spark-area" d="${area}"></path>` : ""}
      ${d ? `<path class="spark-line" d="${d}"></path>` : ""}
      ${last ? `<circle class="spark-dot" cx="${last.x.toFixed(1)}" cy="${last.y.toFixed(1)}" r="3.6"></circle>` : ""}
      <text class="spark-axis" x="${L}" y="${H - 5}">20日前</text>
      <text class="spark-axis" x="${W - R}" y="${H - 5}" text-anchor="end">最新</text>
    </svg>`;
  $("#sparkChip").textContent = `最新 ${fmtPctPts(last?.v)}`;
  $("#sparkChip").className = "panel-chip tone-neutral";
}

function renderIndicators(selected) {
  const available = selected ? selected.indicators.filter((i) => i.applicable !== false) : [];
  const cats = (state.data.categoryMeta || []).filter((c) => available.some((i) => i.cat === c.key));
  if (state.indFilter !== "all" && !cats.some((c) => c.key === state.indFilter)) state.indFilter = "all";
  $("#indicatorSelected").textContent = selected
    ? `${selected.name} · ${available.length} 项适用`
    : "未选择标的";
  const bar = $("#indicatorFilter");
  bar.innerHTML = [
    `<button class="filter-btn ${state.indFilter === "all" ? "active" : ""}" type="button" data-ind-filter="all">全部 ${available.length}</button>`,
    ...cats.map((c) => {
      const n = available.filter((i) => i.cat === c.key).length;
      return `<button class="filter-btn ${state.indFilter === c.key ? "active" : ""}" type="button" data-ind-filter="${esc(c.key)}">${esc(c.label)} ${n}</button>`;
    }),
  ].join("");
  if (!selected) {
    $("#indicatorGroups").innerHTML = `<div class="table-empty">当前筛选下没有可展示的指标。</div>`;
    return;
  }
  const html = cats.map((cat, idx) => {
    const items = available.filter((i) => i.cat === cat.key);
    const hidden = state.indFilter !== "all" && state.indFilter !== cat.key;
    const avg = items.length ? items.reduce((s, i) => s + i.pct, 0) / items.length : 50;
    return `
      <section class="indicator-group" data-cat="${esc(cat.key)}" style="--cat-color:${cat.color}" ${hidden ? "hidden" : ""}>
        <div class="group-head">
          <div class="group-title"><span class="cat-no">${esc(cat.no)}</span><span>${esc(cat.label)}</span><span class="cat-en">${esc(cat.en)}</span></div>
          <div class="group-score">均分位 <b>${fmt0(avg)}</b> · ${items.length} 项</div>
        </div>
        <div class="ind-grid">
          ${items.map((it) => indicatorCard(it, cat)).join("")}
        </div>
      </section>`;
  }).join("");
  $("#indicatorGroups").innerHTML = html || `<div class="table-empty">当前没有适用的指标。</div>`;
}

function indicatorCard(it, cat) {
  const long = String(it.value).length > 13;
  return `
    <article class="ind-card" style="--cat-color:${cat.color}; --p:${clamp(it.pct, 0, 100)}%">
      <div class="ind-top">
        <span class="ind-id">${esc(it.id)}</span>
        <span class="ind-name">${esc(it.name)}</span>
        <span class="pill ind-pill tone-${esc(it.tone)}">${esc(it.signal)}</span>
      </div>
      <div class="ind-value ${long ? "small" : ""}">${esc(it.value)}</div>
      <div class="ind-bar"><i></i></div>
      <div class="ind-foot"><span>同类分位</span><span><b>${fmt0(it.pct)}</b> / 100</span></div>
      <p class="ind-note">${esc(it.note)}</p>
    </article>`;
}

function renderDataStrip() {
  const d = state.data;
  $("#dataSourceTitle").textContent = d.dataStatus.source || "Tushare Pro";
  const badge = $("#dataStatusBadge");
  badge.textContent = d.dataStatus.modeLabel || "Tushare 实盘";
  badge.className = "data-status-badge tone-good";
  const items = [...(d.dataStatus.notes || [])];
  items.push(`数据截至 ${d.asOf} · 历史 ${d.dataStatus.historyDays} 个交易日 · 版本 ${d.version}`);
  $("#dataStripBody").innerHTML = items.map((t) => `<div>${esc(t)}</div>`).join("");
  $("#footerMeta").textContent = `观察窗口：${d.horizon} · 核心指标：43 项 · 新闻层：预留 · 数据截至：${d.asOf} · 版本：${d.version}`;
}

function bindStaticEvents() {
  $("#refreshBtn").addEventListener("click", refreshData);
  $("#searchInput").addEventListener("input", (e) => {
    state.search = e.target.value.trim();
    state.selectedId = null;
    renderAll();
  });
  for (const id of ["onlyConfirmed", "onlyClusterMain", "onlyReliable"]) {
    $(`#${id}`).addEventListener("change", (e) => {
      state[id] = e.target.checked;
      state.selectedId = null;
      renderAll();
    });
  }
  $("#sortBy").addEventListener("change", (e) => {
    state.sortBy = e.target.value;
    renderAll();
  });
  $("#topN").addEventListener("change", (e) => {
    state.topN = e.target.value;
    renderAll();
  });
  $("#minMembers").addEventListener("input", (e) => {
    state.minMembers = Number(e.target.value);
    state.selectedId = null;
    renderAll();
  });
  $("#rankBody").addEventListener("click", (e) => {
    const tr = e.target.closest("tr[data-id]");
    if (tr) selectItem(tr.dataset.id);
  });
  $("#topBars").addEventListener("click", (e) => {
    const row = e.target.closest("[data-id]");
    if (row) selectItem(row.dataset.id);
  });
  $("#indicatorFilter").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-ind-filter]");
    if (!btn) return;
    state.indFilter = btn.dataset.indFilter;
    renderIndicators(getSelected());
  });
  window.addEventListener("resize", debounce(() => {
    if (!state.data) return;
    const visible = getVisibleItems();
    renderMatrix(visible);
    renderFocus(getSelected());
  }, 180));
}

async function refreshData() {
  const btn = $("#refreshBtn");
  btn.classList.add("spinning");
  if (window.__THEME_RADAR_STATIC__) {
    showToast("正在重新载入最新已发布快照…");
    setTimeout(() => window.location.reload(), 380);
    setTimeout(() => btn.classList.remove("spinning"), 480);
    return;
  }
  try {
    const res = await fetch("/api/refresh", { method: "POST" });
    const json = await res.json();
    showToast(json.message || (json.ok ? "已重新读取快照" : "刷新失败"));
    if (json.ok) setTimeout(() => window.location.reload(), 380);
  } catch (err) {
    showToast(`刷新失败：${err.message}`);
  } finally {
    setTimeout(() => btn.classList.remove("spinning"), 480);
  }
}

function setupData(data) {
  state.data = data;
  state.type = data.types.some((t) => t.key === data.defaultType) ? data.defaultType : data.types[0]?.key;
  state.weights = Object.fromEntries(WEIGHT_KEYS.map((k) => [k, Math.round((data.weights?.[k] ?? 0.2) * 100)]));
  state.thresholds = { ...data.thresholds };
  state.minMembers = data.minMembers || 8;
  state.presetKey = "v11";
  state.selectedId = null;
  state.onlyConfirmed = false;
  state.onlyClusterMain = true;
  state.onlyReliable = true;
  state.search = "";
  state.sortBy = "hot";
  state.topN = "20";
  state.indFilter = "all";
}

function setupNavObserver() {
  if (state.navObserved) return;
  state.navObserved = true;
  const links = [...document.querySelectorAll(".nav a")];
  const map = new Map(links.map((a) => [a.getAttribute("href").slice(1), a]));
  const sections = ["overview", "ranking", "matrix", "indicators", "method"]
    .map((id) => document.getElementById(id))
    .filter(Boolean);
  const obs = new IntersectionObserver(
    (entries) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return;
        links.forEach((l) => l.classList.remove("active"));
        const link = map.get(entry.target.id);
        if (link) link.classList.add("active");
      });
    },
    { rootMargin: "-35% 0px -55% 0px", threshold: 0 }
  );
  sections.forEach((el) => obs.observe(el));
}

async function boot() {
  let initial = null;
  try {
    const inline = document.getElementById("initial-data");
    if (inline && inline.textContent.trim().startsWith("{")) initial = JSON.parse(inline.textContent);
  } catch (err) {
    console.warn("inline initial data parse failed", err);
  }
  if (!initial) {
    try {
      const endpoint = window.__THEME_RADAR_STATIC__ ? "./dashboard.json" : "/api/dashboard";
      const res = await fetch(endpoint, { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      initial = await res.json();
    } catch (err) {
      $("#stateTitle").textContent = "数据加载失败";
      $("#stateSummary").textContent = `无法读取看板快照：${err.message}。请确认页面文件完整或本地服务已启动。`;
      return;
    }
  }
  setupData(initial);
  bindStaticEvents();
  initControls();
  renderAll();
  setupNavObserver();
}

boot();
