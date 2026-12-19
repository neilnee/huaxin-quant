const MODULES = { market: "市场环境", capital: "资金观测", vcp: "VCP结构", signals: "信号发现", backtest: "回测表现", valuation: "投研分析" };
const HIDDEN_NAV_MODULES = new Set(["backtest", "valuation"]);
const LABELS = { industry_sw_l1: "申万一级", industry_sw_l2: "申万二级", gn: "概念题材", fg: "风格特征" };
const INDEX_LABELS = { shanghai_composite: "上证综指", csi300: "沪深300", csi500: "中证500", csi1000: "中证1000", chinext: "创业板指", star50: "科创50" };
let context, capitalContext, vcpContext, signalsContext, backtestContext, marketRenderedContext = null, vcpRenderedContext = null, vcpFilter = "PRE_BREAKOUT_FOCUS", vcpSearchQuery = "", vcpSearchComposing = false, signalsFilter="ALL", backtestFilter="ALL", backtestSampleWindow="90D", backtestConditionHorizon=10, backtestStructurePage=1, backtestStructureStage="ALL", backtestStructureWindow="90D", vcpSelectedCode, signalsSelectedCode, capitalSelectedCode, calendarMonth, currentKind = "industry_sw_l2", rankWindow = "rank_20", selectedName, matrixSelectedName, activeModule = "market";
const pendingContextLoads = new Map();
function loadScriptContext(globalKey, date, src, errorMessage) {
  const all = window[globalKey] || {};
  if (all[date]) return Promise.resolve(all[date]);
  const loadKey = `${globalKey}:${date}`;
  if (pendingContextLoads.has(loadKey)) return pendingContextLoads.get(loadKey);
  const promise = new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = src;
    script.onload = () => {
      const value = (window[globalKey] || {})[date];
      script.remove();
      pendingContextLoads.delete(loadKey);
      resolve(value);
    };
    script.onerror = () => {
      script.remove();
      pendingContextLoads.delete(loadKey);
      reject(new Error(errorMessage));
    };
    document.head.appendChild(script);
  });
  pendingContextLoads.set(loadKey, promise);
  return promise;
}
const BACKTEST_STRUCTURE_PAGE_SIZE=20;
const $ = (id) => document.getElementById(id), pct = (v, d = 2) => v == null ? "—" : `${Number(v).toFixed(d)}%`, cls = (v) => v > 0 ? "positive" : v < 0 ? "negative" : "";
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;" }[c]));
const monthPath = (date) => `20${date.slice(0,4)}`;
const SPLIT_DOCK_TOP = 58;
const SPLIT_GESTURE_GAP_MS = 150;
const splitScrollState = {
  dockBrake: false,
  dockAt: 0,
  dockMinDelta: Infinity,
  topBrake: false,
  topAt: 0,
  topMinDelta: Infinity,
  lastWheelTs: 0,
  wasAboveDock: true,
};
function resetSplitScrollState() {
  splitScrollState.dockBrake = false;
  splitScrollState.dockAt = 0;
  splitScrollState.dockMinDelta = Infinity;
  splitScrollState.topBrake = false;
  splitScrollState.topAt = 0;
  splitScrollState.topMinDelta = Infinity;
  splitScrollState.lastWheelTs = 0;
  splitScrollState.wasAboveDock = true;
}
function getActiveSplitBoard() {
  if (typeof window === "undefined" || window.innerWidth <= 1000) return null;
  if (activeModule === "vcp") {
    const layout = document.querySelector("#vcp-content .vcp-tracking-layout");
    return layout ? { layout, list: $("vcp-list-scroll"), detail: $("vcp-detail") } : null;
  }
  if (activeModule === "signals") {
    const layout = document.querySelector("#signals-content .sig-tracking-layout");
    return layout ? { layout, list: $("signals-list-scroll"), detail: $("signals-detail") } : null;
  }
  return null;
}
function getSplitDockY(layout) {
  const rectTop = layout.getBoundingClientRect().top + window.scrollY;
  const maxScroll = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
  return Math.min(maxScroll, Math.max(0, Math.round(rectTop - SPLIT_DOCK_TOP)));
}
function normalizeWheelDeltaY(ev) {
  if (ev.deltaMode === 1) return ev.deltaY * 32;
  if (ev.deltaMode === 2) return ev.deltaY * window.innerHeight * 0.85;
  return ev.deltaY;
}
function shouldKeepInertiaBrake(now, absDelta, engagedAt, minDelta, gap) {
  if (gap >= SPLIT_GESTURE_GAP_MS) return false;
  if (now - engagedAt >= 160 && minDelta <= 8 && absDelta >= minDelta * 2.5 + 8) return false;
  return true;
}
function initSplitPaneScrollDocking() {
  window.addEventListener("scroll", () => {
    const board = getActiveSplitBoard();
    if (!board) { resetSplitScrollState(); return; }
    const dockY = getSplitDockY(board.layout);
    const docked = dockY > 0 && window.scrollY >= dockY - 2;
    if (splitScrollState.wasAboveDock && docked) {
      const now = performance.now();
      splitScrollState.dockBrake = true;
      splitScrollState.dockAt = now;
      splitScrollState.dockMinDelta = Infinity;
      splitScrollState.lastWheelTs = now;
    }
    splitScrollState.wasAboveDock = !docked;
  }, { passive: true });

  document.addEventListener("wheel", (ev) => {
    if (ev.ctrlKey) return;
    const board = getActiveSplitBoard();
    if (!board) return;
    const dy = normalizeWheelDeltaY(ev);
    if (!dy || Math.abs(ev.deltaX) > Math.abs(ev.deltaY)) return;
    const now = performance.now();
    const gap = now - splitScrollState.lastWheelTs;
    splitScrollState.lastWheelTs = now;

    const pane = ev.target.closest?.("#vcp-detail, #vcp-list-scroll, #signals-detail, #signals-list-scroll");
    if (!pane || !board.layout.contains(pane)) return;

    const absDy = Math.abs(dy);
    const dockY = getSplitDockY(board.layout);
    const docked = dockY <= 0 || window.scrollY >= dockY - 2;

    if (dy > 0) {
      splitScrollState.topBrake = false;
      if (!docked) {
        ev.preventDefault();
        const nextY = Math.min(dockY, window.scrollY + dy);
        window.scrollTo(window.scrollX, nextY);
        if (nextY >= dockY - 1) {
          splitScrollState.dockBrake = true;
          splitScrollState.dockAt = now;
          splitScrollState.dockMinDelta = absDy;
          splitScrollState.wasAboveDock = false;
        }
        return;
      }
      if (splitScrollState.dockBrake) {
        if (shouldKeepInertiaBrake(now, absDy, splitScrollState.dockAt, splitScrollState.dockMinDelta, gap)) {
          splitScrollState.dockMinDelta = Math.min(splitScrollState.dockMinDelta, absDy);
          ev.preventDefault();
          return;
        }
        splitScrollState.dockBrake = false;
      }
      return;
    }

    splitScrollState.dockBrake = false;
    if (pane.scrollTop > 0) {
      splitScrollState.topBrake = true;
      splitScrollState.topAt = now;
      splitScrollState.topMinDelta = absDy;
      return;
    }
    if (window.scrollY > 0) {
      if (splitScrollState.topBrake) {
        if (shouldKeepInertiaBrake(now, absDy, splitScrollState.topAt, splitScrollState.topMinDelta, gap)) {
          splitScrollState.topMinDelta = Math.min(splitScrollState.topMinDelta, absDy);
          ev.preventDefault();
          return;
        }
        splitScrollState.topBrake = false;
      }
      ev.preventDefault();
      window.scrollTo(window.scrollX, Math.max(0, window.scrollY + dy));
      splitScrollState.wasAboveDock = window.scrollY < dockY - 2;
    }
  }, { passive: false });
}
const COPY_CODE_TIMERS = new WeakMap();
function copyTextFallback(text) {
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.cssText = "position:fixed;top:-9999px;left:-9999px;opacity:0;pointer-events:none;";
  document.body.appendChild(ta);
  ta.select();
  ta.setSelectionRange(0, text.length);
  let ok = false;
  try { ok = document.execCommand("copy"); } catch (_) { ok = false; }
  ta.remove();
  return ok;
}
async function copyStockCode(code) {
  const value = String(code ?? "").trim();
  if (!value) return false;
  if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    try {
      await navigator.clipboard.writeText(value);
      return true;
    } catch (_) {
      // Fallback for file:// or restricted clipboard contexts.
    }
  }
  return copyTextFallback(value);
}
function triggerCodeCopy(button) {
  const code = button?.dataset?.copyCode;
  if (!code) return;
  copyStockCode(code).then((ok) => {
    if (!ok || !button.isConnected) return;
    button.classList.add("is-copied");
    button.title = `已复制 ${code}`;
    const prevTimer = COPY_CODE_TIMERS.get(button);
    if (prevTimer) clearTimeout(prevTimer);
    COPY_CODE_TIMERS.set(button, setTimeout(() => {
      button.classList.remove("is-copied");
      button.title = "点击复制代码";
      COPY_CODE_TIMERS.delete(button);
    }, 1500));
  });
}
const DATE_ICON_SVG = '<svg class="date-cal-icon" viewBox="0 0 16 16" fill="none" aria-hidden="true"><rect x="2" y="3.2" width="12" height="10.8" rx="2" stroke="currentColor" stroke-width="1.35"/><path d="M5 1.8v2.6M11 1.8v2.6M2.4 6.6h11.2" stroke="currentColor" stroke-width="1.35" stroke-linecap="round"/></svg>';
const DATE_CHEVRON_SVG = '<svg class="date-chevron" viewBox="0 0 12 12" fill="none" aria-hidden="true"><path d="M3 4.5 6 7.5 9 4.5" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>';
function formatReportDate(date) { return date && date.length === 6 ? `20${date.slice(0,2)}-${date.slice(2,4)}-${date.slice(4,6)}` : String(date || "—"); }
function closeDatePicker({ restoreFocus = false } = {}) { const panel = $("date-picker-panel"); if (!panel) return; const wasOpen = !panel.classList.contains("hidden"); panel.classList.add("hidden"); const toggle = $("date-picker-toggle"); toggle?.setAttribute("aria-expanded", "false"); if (restoreFocus && wasOpen) toggle?.focus(); }
function syncDateNavButtons() {
  const s = $("date-select"), prev = $("date-prev"), next = $("date-next");
  if (!s || !prev || !next) return;
  const dates = [...s.options].map((o) => o.value); // sorted newest -> oldest
  const idx = dates.indexOf(s.value);
  prev.disabled = idx < 0 || idx >= dates.length - 1;
  next.disabled = idx <= 0;
}
function stepDate(delta) {
  const s = $("date-select");
  if (!s) return;
  const dates = [...s.options].map((o) => o.value); // newest (0) -> oldest (n-1)
  const idx = dates.indexOf(s.value);
  const nextIdx = idx - delta; // delta=-1 -> older (idx+1), delta=+1 -> newer (idx-1)
  if (idx >= 0 && nextIdx >= 0 && nextIdx < dates.length) applyDate(dates[nextIdx]);
}
function renderDateToggle(date) {
  const toggle = $("date-picker-toggle");
  if (toggle) toggle.innerHTML = `${DATE_ICON_SVG}<span class="date-toggle-text">${esc(formatReportDate(date))}</span>${DATE_CHEVRON_SVG}`;
  syncDateNavButtons();
}
function applyDate(date) {
  const s = $("date-select");
  s.value = date;
  calendarMonth = `20${date.slice(0,4)}`;
  renderDateToggle(date);
  if (activeModule === "market") load(date);
  if (activeModule === "capital") loadCapital(date);
  if (activeModule === "vcp") loadVcp(date);
  if (activeModule === "signals") loadSignals(date);
  if (activeModule === "backtest") loadBacktest(date);
  renderCalendar();
}
function renderCalendar(focusSelector = "") {
  const dates = [...$("date-select").options].map((option) => option.value), selected = $("date-select").value, latest = dates[0] || selected;
  if (!calendarMonth) calendarMonth = `20${selected.slice(0,4)}`;
  const [year, month] = calendarMonth.match(/\d{4}/g) ? [Number(calendarMonth.slice(0,4)), Number(calendarMonth.slice(4,6))] : [2026, 1];
  const first = new Date(year, month - 1, 1), days = new Date(year, month, 0).getDate(), offset = (first.getDay() + 6) % 7, available = new Set(dates);
  const cells = ["一","二","三","四","五","六","日"].map((v) => `<span class="calendar-week">${v}</span>`);
  for (let i = 0; i < offset; i++) cells.push('<span class="calendar-pad"></span>');
  for (let day = 1; day <= days; day++) {
    const date = `${String(year).slice(2)}${String(month).padStart(2,"0")}${String(day).padStart(2,"0")}`, enabled = available.has(date), isLatest = date === latest;
    cells.push(`<button class="calendar-day ${enabled ? "available" : ""} ${date === selected ? "selected" : ""} ${isLatest ? "is-latest" : ""}" data-date="${date}" ${enabled ? "" : "disabled"} title="${enabled ? formatReportDate(date) : "非交易日或暂无数据"}">${day}</button>`);
  }
  const panel = $("date-picker-panel");
  panel.innerHTML = `<div class="calendar-head"><button type="button" data-shift="-1" aria-label="上个月">‹</button><b>${year}年 ${String(month).padStart(2,"0")}月</b><button type="button" data-shift="1" aria-label="下个月">›</button></div><div class="calendar-grid">${cells.join("")}</div><div class="calendar-foot"><span>共 ${dates.length} 交易日</span><button type="button" class="calendar-latest-btn" data-jump-latest ${selected === latest ? "disabled" : ""}>回到最新</button></div>`;
  panel.querySelectorAll("[data-date]").forEach((button) => button.onclick = () => { applyDate(button.dataset.date); closeDatePicker({ restoreFocus: true }); });
  panel.querySelectorAll("[data-shift]").forEach((button) => button.onclick = (ev) => { ev.stopPropagation(); const shiftVal = button.dataset.shift; const d = new Date(year, month - 1 + Number(shiftVal), 1); calendarMonth = `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, "0")}`; renderCalendar(`[data-shift="${shiftVal}"]`); });
  const latestBtn = panel.querySelector("[data-jump-latest]");
  if (latestBtn) latestBtn.onclick = () => { applyDate(latest); closeDatePicker({ restoreFocus: true }); };
  if (focusSelector) panel.querySelector(focusSelector)?.focus();
}

function renderModuleNav() { $("module-nav").innerHTML = Object.entries(MODULES).filter(([key]) => !HIDDEN_NAV_MODULES.has(key)).map(([key, label]) => `<button class="${key === activeModule ? "active" : ""}" data-module="${key}">${label}</button>`).join(""); $("module-nav").querySelectorAll("button").forEach((b) => b.onclick = () => { activeModule = b.dataset.module; renderModuleNav(); renderModule(); }); }
function renderModule() { const market = $("market-content"), capital = $("capital-content"), vcp = $("vcp-content"), signals=$("signals-content"), backtest=$("backtest-content"), placeholder = $("module-placeholder"), date = $("date-control"), vcpSearch = $("vcp-nav-search"); document.querySelector(".shell")?.classList.toggle("is-split-workspace", activeModule === "vcp" || activeModule === "signals"); vcpSearch?.classList.toggle("hidden", activeModule !== "vcp"); resetSplitScrollState(); market.classList.add("hidden");capital.classList.add("hidden");vcp.classList.add("hidden");signals.classList.add("hidden");backtest.classList.add("hidden"); placeholder.classList.add("hidden"); date.classList.add("hidden"); if (activeModule === "market") { market.classList.remove("hidden"); date.classList.remove("hidden"); return; } if (activeModule === "capital") { capital.classList.remove("hidden"); date.classList.remove("hidden"); return; } if (activeModule === "vcp") { vcp.classList.remove("hidden"); date.classList.remove("hidden"); return; } if(activeModule==="signals"){signals.classList.remove("hidden");date.classList.remove("hidden");return;} if(activeModule==="backtest"){backtest.classList.remove("hidden");date.classList.remove("hidden");return;} placeholder.innerHTML = `<p class="section-label">${MODULES[activeModule]}</p><h2>模块尚未发布展示数据</h2><p>后续该模块将通过 <code>dashboard/data/</code> 发布独立数据包，由本面板只读展示。</p>`; placeholder.classList.remove("hidden"); }

function loadCapitalContext(date){return loadScriptContext("QUANT_DASHBOARD_CAPITAL_CONTEXTS",date,`data/${monthPath(date)}/capital_context_${date}.js`,`未找到 ${date} 的资金观测数据`);}
async function loadCapital(date) {
  try {
    const loaded = await loadCapitalContext(date);
    if (activeModule !== "capital" || $("date-select").value !== date) return;
    if (!loaded) throw new Error(`缺少 ${date} 的资金观测数据`);
    capitalContext = loaded;
    renderCapital();
    renderCapitalEtf(capitalContext.etf);
  } catch (error) {
    if (activeModule !== "capital" || $("date-select").value !== date) return;
    if ($("capital-scan-meta")) $("capital-scan-meta").textContent = "当前日期尚未发布资金观测数据";
    if ($("capital-sector-lists")) $("capital-sector-lists").innerHTML = "";
    $("capital-sector-detail").innerHTML = `<p class="muted">${esc(error.message)}</p>`;
    renderCapitalEtf();
  }
}
function capitalPct(value,digits=1){return value==null?"—":`${(Number(value)*100).toFixed(digits)}%`;}
function capitalSignedPct(value,digits=1){if(value==null)return"—";const n=Number(value)*100;return `${n>0?"+":""}${n.toFixed(digits)}%`;}
function capitalSignedNum(value,digits=2){if(value==null)return"—";const n=Number(value);return `${n>0?"+":""}${n.toFixed(digits)}`;}
function capitalShortDate(value){return value?String(value).slice(5):"—";}
function capitalAmount(value){const n=Number(value);if(value==null||value===""||!Number.isFinite(n))return"—";const a=Math.abs(n);return a>=1e8?`${(n/1e8).toFixed(1)}亿`:a>=1e4?`${(n/1e4).toFixed(0)}万`:n.toFixed(0);}
function capitalState(value,scope="",prefix=""){const labels={EARLY_INFLOW:"温和初显",STEADY_INFLOW:"持续承接",SURGE_INFLOW:"放量过热",DISTRIBUTION:"放量派发",RETREAT_OUTFLOW:"退潮失血",QUALITY_FILTERED:"门槛未过",ACCELERATING:"流入加速",MIGRATING_IN:"明显流入",CONCENTRATED:"单股集中",NEUTRAL:"资金常态",NONE:"观察",INFLOW_ACCELERATING:"流入增强",INFLOW_PERSISTENT:"持续流入",INFLOW_WEAKENING:"流入减弱",BALANCED:"资金平衡",OUTFLOW_WEAKENING:"流出减弱",OUTFLOW_PERSISTENT:"持续流出",OUTFLOW_ACCELERATING:"流出增强",MAPPING_UNRELIABLE:"映射不足",INSUFFICIENT:"数据待补",ENHANCED:"成交放大",STABLE:scope==="margin"?"融资稳定":"成交正常",WEAKENED:"成交收缩",INFLOW:"主力流入",OUTFLOW:"主力流出",LEVERAGING:"融资增加",DELEVERAGING:"融资下降"};const tiers={EARLY_INFLOW:"tier-strong",STEADY_INFLOW:"tier-positive",SURGE_INFLOW:"tier-surge",DISTRIBUTION:"tier-negative",RETREAT_OUTFLOW:"tier-negative",QUALITY_FILTERED:"tier-unreliable",ACCELERATING:"tier-strong",INFLOW_ACCELERATING:"tier-strong",MIGRATING_IN:"tier-positive",INFLOW_PERSISTENT:"tier-positive",INFLOW:"tier-positive",ENHANCED:"tier-positive",LEVERAGING:"tier-positive",INFLOW_WEAKENING:"tier-neutral",OUTFLOW_WEAKENING:"tier-neutral",BALANCED:"tier-neutral",NEUTRAL:"tier-neutral",NONE:"tier-neutral",STABLE:"tier-neutral",CONCENTRATED:"tier-neutral",OUTFLOW_PERSISTENT:"tier-negative",OUTFLOW_ACCELERATING:"tier-negative",OUTFLOW:"tier-negative",WEAKENED:"tier-negative",DELEVERAGING:"tier-negative",INSUFFICIENT:"tier-pending",MAPPING_UNRELIABLE:"tier-unreliable"};const text=labels[value]||value||"—";return `<span class="capital-state ${tiers[value]||"tier-pending"}">${esc(prefix?`${prefix}${text}`:text)}</span>`;}
function capitalMainOrderIncomplete(mo){
  const st=mo?.state;
  return Boolean(mo&&mo.recent_3d_complete===false&&st&&st!=="MAPPING_UNRELIABLE"&&st!=="INSUFFICIENT");
}
function capitalMainOrderBadge(mo,prefix=""){
  if(capitalMainOrderIncomplete(mo)){
    const rawMap={INFLOW_ACCELERATING:"流入增强",INFLOW_PERSISTENT:"持续流入",INFLOW_WEAKENING:"流入减弱",BALANCED:"资金平衡",OUTFLOW_WEAKENING:"流出减弱",OUTFLOW_PERSISTENT:"持续流出",OUTFLOW_ACCELERATING:"流出增强"};
    const rawTxt=rawMap[mo.state]||mo.state||"—";
    const ratioTxt=mo.mean_3d_ratio!=null?`，已有均值 ${capitalSignedPct(mo.mean_3d_ratio)}`:"";
    const tip=`截至观测日近3个交易日主力数据不完整（已有记录：${rawTxt}${ratioTxt}，最新日 ${mo.data_date||"待补"}），不参与排序调整`;
    return `<span class="capital-state tier-pending" title="${esc(tip)}">${esc(prefix?`${prefix}近3日待补`:"近3日待补")}</span>`;
  }
  return capitalState(mo?.state,"main",prefix);
}
function capitalStockCheckReason(value){return {main_capital_confirmed:"主力流入确认",main_outflow_confirmed:"主力共振流出",main_capital_divergence:"主力背离警示",mapping_fallback:"映射降级验证",turnover_candidate:"候选全量验证"}[value]||"数据待补";}
function capitalThresholdState(value){const tiers={温和初显:"tier-strong",早期潜伏:"tier-strong",持续承接:"tier-positive",放量过热:"tier-surge",放量加速:"tier-surge",放量派发:"tier-negative",退潮失血:"tier-negative",单股主导:"tier-surge",主力背离:"tier-negative",流入加速:"tier-strong",流入增强:"tier-strong",明显流入:"tier-positive",持续流入:"tier-positive",成交放大:"tier-positive",主力流入:"tier-positive",融资增加:"tier-positive",流入减弱:"tier-neutral",流出减弱:"tier-neutral",资金平衡:"tier-neutral",资金常态:"tier-neutral",成交正常:"tier-neutral",融资稳定:"tier-neutral",单股集中:"tier-neutral",持续流出:"tier-negative",流出增强:"tier-negative",成交收缩:"tier-negative",主力流出:"tier-negative",融资下降:"tier-negative",映射不足:"tier-unreliable",数据待补:"tier-pending"};return `<span class="capital-state ${tiers[value]||"tier-pending"}">${esc(value||"—")}</span>`;}
function capitalEffectiveCapPct(row){
  const cap=row.cmf_weight_cap_effective!=null?Number(row.cmf_weight_cap_effective):(row.effective_members>0?Math.max(0.25,1/Number(row.effective_members)):0.25);
  const pctVal=cap*100;
  return `${Math.abs(pctVal-Math.round(pctVal))<0.05?Math.round(pctVal):pctVal.toFixed(1)}%`;
}
function capitalConcentrationPenalized(row){
  return row.concentration_penalized!=null?Boolean(row.concentration_penalized):(row.flow_direction!=="OUTFLOW");
}
function capitalConcentrationPhrase(row){
  const capTxt=capitalEffectiveCapPct(row);
  return capitalConcentrationPenalized(row)?`承接计算按单股 ≤${capTxt} 封顶并扣分降权`:`承接计算按单股 ≤${capTxt} 封顶（该方向不扣分）`;
}
function capitalMarginIsConfirmedT1(stock,meta){
  if(stock.margin_is_t_minus_1===true||stock.margin_lag_trade_days===1)return true;
  if(stock.margin_is_t_minus_1===false||stock.margin_lag_trade_days!=null)return false;
  return Boolean(meta?.previous_trade_date&&stock.margin_data_date&&stock.margin_data_date===meta.previous_trade_date);
}
function buildSectorCapitalSynthesis(regime,flow){
  if(!flow)return null;
  const st=(flow.base_ok===false||flow.flow_state==="QUALITY_FILTERED")?"QUALITY_FILTERED":(flow.flow_state||flow.turnover_state||"NEUTRAL");
  if(st==="QUALITY_FILTERED"){
    return {
      tone:"neutral",
      lead:"未过基础门禁",
      detail:"该行业有效成分数、行情覆盖率或全A成交占比未达到基础观测门槛，不输出量价资金结论。",
    };
  }
  const flowName={EARLY_INFLOW:"温和初显",STEADY_INFLOW:"持续承接",SURGE_INFLOW:"放量过热",DISTRIBUTION:"放量派发",RETREAT_OUTFLOW:"退潮失血",NEUTRAL:"资金常态"}[st]||st;
  const hasRegime=Boolean(regime&&(regime.sector_phase||regime.rank_20!=null));
  const ready=!hasRegime?false:((regime.data_status||"READY")==="READY");
  const phase=ready?(regime.sector_phase||"NONE"):"UNKNOWN";
  const healthLevel=Number(regime?.sector_health_level);
  const rank20=regime?.rank_20!=null?`#${regime.rank_20}`:"—";
  const isStrong=phase==="主线"||phase==="转强";
  const isFading=phase==="退潮";
  const isWatch=phase==="NONE";
  let tone="neutral",lead="",detail="";
  if(!ready){
    if(st==="STEADY_INFLOW"||st==="EARLY_INFLOW"){
      tone="info";lead=`量价${flowName}`;
      detail="待同日市场板块阶段就绪后，可结合所处强弱阶段进一步对照观察。";
    }else if(st==="SURGE_INFLOW"){
      tone="warn";lead="短期放量偏热";
      detail="短期成交放大，观察高位成交后能否保住涨幅，以及板块内有多少个股跟上。";
    }else if(st==="DISTRIBUTION"||st==="RETREAT_OUTFLOW"){
      tone="danger";lead=`量价${flowName}`;
      detail="承接偏弱，若板块处于强势区需留意退潮风险。";
    }else{
      tone="neutral";lead="量价常态";
      detail="暂未出现明显放量或撤离迹象。";
    }
  }else if(isStrong){
    if(st==="STEADY_INFLOW"){
      tone="positive";lead="强势区温和接力";
      detail=`位于${phase}强势区且资金持续承接、暂未过热，留意领涨股回落时的承接和其他成分股的跟进情况。`;
      if(Number.isFinite(healthLevel)&&healthLevel<=-1)detail+=" 阶段内部趋势略有降温，留意强弱分化。";
    }else if(st==="EARLY_INFLOW"){
      tone="positive";lead="强势区初现放量";
      detail=`处于${phase}强势区且前期成交不算拥挤、近5日转向温和承接，可观察强弱与成交能否延续。`;
    }else if(st==="SURGE_INFLOW"){
      tone="warn";lead="强势区放量偏热";
      detail=`${phase}区短期成交放大较快。若成交增加却难以继续推高价格，留意上方供给。`;
    }else if(st==="DISTRIBUTION"||st==="RETREAT_OUTFLOW"){
      tone="danger";lead="强势区资金走弱";
      detail=`仍在${phase}强势区但量价触发${flowName}，核对回落时能否守住前期推进成果，以及弱势是否向更多成分股扩散。`;
    }else{
      tone="neutral";lead="强势区资金常态";
      detail=`位于${phase}强势区但量价未见明显过热或撤离，仍需看板块内的上涨覆盖与领涨股的承接。`;
    }
  }else if(isFading){
    if(st==="STEADY_INFLOW"||st==="EARLY_INFLOW"){
      tone="info";lead="退潮期见承接";
      detail=`退潮阶段出现${flowName}线索，可先作修复观察，待相对强度重新走强再确认。`;
    }else if(st==="SURGE_INFLOW"){
      tone="warn";lead="退潮期急促放量";
      detail="短期成交明显放大，观察反弹后能否守住较高的低点。";
    }else if(st==="DISTRIBUTION"||st==="RETREAT_OUTFLOW"){
      tone="danger";lead="退潮延续偏弱";
      detail=`退潮阶段量价仍处${flowName}，关注下一次下探时成交份额和相对承接能否企稳。`;
    }else{
      tone="neutral";lead="退潮期成交平淡";
      detail="成交份额与相对承接尚未给出明确的修复证据。";
    }
  }else if(isWatch){
    if(st==="EARLY_INFLOW"){
      tone="info";lead="观察区温和初显";
      detail=`尚处观察区（${rank20}），刚从平淡成交转向温和放量，可纳入观察雷达等待转强信号，快轮动时留意反复。`;
    }else if(st==="STEADY_INFLOW"){
      tone="info";lead="观察区持续承接";
      detail=`尚未进入强势区（${rank20}），但近期保持温和承接，可观察强度能否向「转强」演进。`;
    }else if(st==="SURGE_INFLOW"){
      tone="warn";lead="观察区突发偏热";
      detail=`尚未形成中期强势（${rank20}）但短期放量偏急，偏脉冲博弈特征，留意追高风险。`;
    }else if(st==="DISTRIBUTION"||st==="RETREAT_OUTFLOW"){
      tone="neutral";lead="观察区承接偏弱";
      detail=`当前不在强势区（${rank20}），观察回落后能否收回失地，单凭相对承接偏弱无法判断卖压来源。`;
    }else{
      tone="neutral";lead="阶段与资金均处常态";
      detail="暂未出现明显量价异动，维持常规观察。";
    }
  }
  if(flow.concentrated){
    detail+="（Top1 成交占比较高，受单股影响较大）";
  }
  return {tone,lead,detail};
}
function relCmfHelpIcon(align="right",openDown=false){
  return `<span class="metric-help-wrap align-${align}${openDown?" open-down":""}" tabindex="0" aria-label="相对承接口径说明"><span class="metric-help-icon" aria-hidden="true">?</span><span class="metric-help-pop" role="tooltip"><strong class="mh-title">近 5 日相对承接 · rCMF5</strong>
    <em class="mh-desc">比较行业与全 A 的收盘位置。行业按成交额加权，单股权重设上限。正值表示相对更靠近日内高位，负值则相反。</em>
    <em class="mh-scale">+0.08 只是流入候选的一项条件，还要看成交份额、同向日数和放量覆盖。负值也不能单独判定流出。</em>
    <em class="mh-focus">结合价格看，放量后能否保住涨幅？若行业整体回落，承接相对较强也可能只是跌得更少。</em></span></span>`;
}
function vcpSectorFlowHelpIcon(sector,cf){
  const syn=buildSectorCapitalSynthesis(sector,cf);
  if(!syn)return "";
  return `<span class="metric-help-wrap align-left open-down" tabindex="0" aria-label="板块资金状态含义"><span class="metric-help-icon" aria-hidden="true">?</span><span class="metric-help-pop" role="tooltip"><strong class="mh-title"><span class="syn-lead tone-${esc(syn.tone)}">${esc(syn.lead)}</span></strong><em class="mh-desc">${esc(syn.detail)}</em><em class="mh-scale">申万二级行业的成交份额和收盘位置仅提供背景，不能据此推断资金净流入。</em>${cf.base_ok === false || cf.flow_state === "QUALITY_FILTERED" ? "" : '<em class="mh-focus">再看个股回压时能否守住承接区，重新上试时能否消化前高附近的卖压。</em>'}</span></span>`;
}
function capitalRowFlagsInline(row){
  const flags=[];
  const reg=row.sector_regime;
  if(reg&&(reg.data_status||"READY")==="READY"&&["主线","转强","退潮"].includes(reg.sector_phase)){
    const clsMap={"主线":"mainline","转强":"emerging","退潮":"fading"};
    const tip=`市场环境：${reg.sector_phase}${reg.sector_health&&reg.sector_health!=="数据不足"?` · ${sectorHealthText(reg)}`:""}${reg.rank_20?` · 20日排名 #${reg.rank_20}`:""}`;
    flags.push(`<span class="cap-flag cap-phase-${clsMap[reg.sector_phase]}" title="${esc(tip)}">${esc(reg.sector_phase)}</span>`);
  }
  if(row.main_divergence)flags.push('<span class="cap-flag is-danger" title="量价偏强但近3日板块主力持续/加速流出，已降权置底">背离</span>');
  if(row.main_outflow_confirmed)flags.push('<span class="cap-flag is-danger" title="近3日板块主力同步持续/加速流出">共振</span>');
  if(row.crowded_warning)flags.push('<span class="cap-flag is-warn" title="放量过热叠加主力持续流入，留意短线拥挤">拥挤</span>');
  if(row.concentrated)flags.push(`<span class="cap-flag is-warn" title="Top1个股成交占比>45%，${esc(capitalConcentrationPhrase(row))}">单股</span>`);
  return flags.join("");
}
function buildCapitalNarrative(row){
  const isOutflow=row.flow_direction==="OUTFLOW";
  const st=row.flow_state||row.turnover_state;
  const mo=row.main_order||{}, moState=mo.state||"INSUFFICIENT";
  const lift20=capitalSignedPct(row.share_lift_5v20), lift60=capitalSignedPct(row.share_lift_5v60), chg5=capitalSignedPct(row.share_chg_5v5);
  const rcmf5=capitalSignedNum(row.rel_cmf_5d,2), br5=capitalPct(row.breadth_5d??row.breadth);
  const posDays=Number(row.rel_pos_days_5d??0), negDays=Number(row.rel_neg_days_5d??0);
  const points=[];
  const syn=buildSectorCapitalSynthesis(row.sector_regime,row);
  if(syn&&row.sector_regime){
    points.push(`<b>位置×资金：</b><strong class="syn-lead tone-${esc(syn.tone)}">${esc(syn.lead)}</strong> — ${esc(syn.detail)}`);
  }
  if(!isOutflow){
    const stageDesc={
      EARLY_INFLOW:`近5日成交占比相对前20日提升 ${lift20}（高于60日稳态 ${lift60}），此前20日未处拥挤区，属于温和放量承接的<b>温和初显</b>线索；5日相对承接 ${rcmf5}（${posDays}/5日跑赢大盘承接），扩散度 ${br5}。`,
      STEADY_INFLOW:`此前已处于活跃区间，近5日份额较前20日 ${lift20}、维持在60日稳态 ${lift60} 上方，5日相对承接 ${rcmf5}（${posDays}/5日占优）、扩散度 ${br5}，属于活跃方向的<b>持续承接</b>。`,
      SURGE_INFLOW:`近5日份额相对20日大增 ${lift20}（相对60日 ${lift60}），5日相对承接 ${rcmf5}、扩散度 ${br5}，成交已进入<b>放量过热</b>区，短线节奏偏快、注意防追高回落。`,
    }[st]||`近5日份额较前20日变化 ${lift20}，相对承接 ${rcmf5}。`;
    points.push(`<b>量价流向：</b>${stageDesc}`);
  }else{
    const outDesc={
      DISTRIBUTION:`近5日份额仍高于60日稳态 ${lift60}（环比 ${chg5}），但5日相对承接跌至 ${rcmf5}（${negDays}/5日弱于大盘），呈现高换手但收盘承接偏弱的<b>放量派发</b>特征。`,
      RETREAT_OUTFLOW:`此前处于高于60日基线的活跃区，近5日份额环比明显回落 ${chg5}，且相对承接降至 ${rcmf5}（${negDays}/5日为负），属于资金撤离叠加走弱的<b>退潮失血</b>（已排除缩量正承接洗盘）。`,
    }[st]||`近5日份额环比 ${chg5}，相对承接 ${rcmf5}。`;
    points.push(`<b>流出信号：</b>${outDesc}`);
  }
  const moRatio=capitalSignedPct(mo.mean_3d_ratio), moPos=Number(mo.positive_days_5d??0);
  const moIncomplete=capitalMainOrderIncomplete(mo);
  if(moIncomplete){
    const dateTxt=esc(mo.data_date||"待补");
    const sampleTxt=mo.mean_3d_ratio!=null?`已有样本均值 ${moRatio}（近5日正流入 ${moPos} 日），`:"";
    points.push(`<b>盘口主力：</b>截至观测日近3个交易日数据不完整（最新有效日 ${dateTxt}），${sampleTxt}暂不作近3日趋势确认，也不参与排序调整。`);
  }else{
    const moMap={
      INFLOW_ACCELERATING:st==="SURGE_INFLOW"
        ?`板块主力近3日净流入 ${moRatio} 且继续增强（${moPos}/5日为正）；叠加放量过热，资金一致性已高，<b>需留意短线情绪拥挤与分歧</b>。`
        :`板块主力近3日净流入 ${moRatio} 且继续增强（${moPos}/5日为正），盘口大单同步净流入，短线交易热度偏高。`,
      INFLOW_PERSISTENT:st==="SURGE_INFLOW"
        ?`板块主力近3日持续净流入 ${moRatio}（${moPos}/5日为正）；放量过热阶段需防范一致过热后的兑现。`
        :`板块主力近3日持续净流入 ${moRatio}（${moPos}/5日为正），盘口大单同步净流入。`,
      INFLOW_WEAKENING:`板块主力近3日均值仍为正（${moRatio}），但最新一日或短期动量已回落，说明大单追涨力度在减弱。`,
      BALANCED:`板块主力近3日净流入率接近零轴（${moRatio}，${moPos}/5日为正），说明盘口大单既未一致扫货也未明显砸盘，当前以<b>温和换手承接</b>为主、尚未进入一致过热。`,
      OUTFLOW_WEAKENING:`板块主力近3日仍为净流出（${moRatio}），但最新一日流出压力有所缓和，仍需观察是否真正止跌回流。`,
      OUTFLOW_PERSISTENT:isOutflow
        ?`板块主力近3日持续净流出 ${moRatio}（仅 ${moPos}/5日为正），与日线流出警示形成<b>主力共振流出</b>。`
        :`板块主力近3日持续净流出 ${moRatio}（仅 ${moPos}/5日为正），与日线收盘承接背离，存在高位借拉高派发风险，已自动降权置底。`,
      OUTFLOW_ACCELERATING:isOutflow
        ?`板块主力近3日加速净流出 ${moRatio}（仅 ${moPos}/5日为正），卖压扩大，与流出警示共振。`
        :`板块主力近3日加速净流出 ${moRatio}，与日线承接严重背离，已自动降权置底。`,
      MAPPING_UNRELIABLE:`申万二级与财富通板块映射纯度/覆盖不足，已跳过板块层主力估算，请直接以右侧前5只核心股的主力与融资作替代验证。`,
    };
    points.push(`<b>盘口主力：</b>${moMap[moState]||"板块主力缓存待补，暂以日线量价承接与右侧核心个股作为观测依据。"}`);
  }
  const stocks=row.top_stocks||[];
  const inCnt=stocks.filter(s=>s.main_order_state==="INFLOW").length;
  const outCnt=stocks.filter(s=>s.main_order_state==="OUTFLOW").length;
  const levCnt=stocks.filter(s=>s.margin_state==="LEVERAGING").length;
  const delevCnt=stocks.filter(s=>s.margin_state==="DELEVERAGING").length;
  const concTxt=row.concentrated?`Top1 个股占比 ${capitalPct(row.top1_concentration)}（单股主导，${capitalConcentrationPhrase(row)}）；`:`Top1 占比 ${capitalPct(row.top1_concentration)}（集中度正常）；`;
  const marginTxt=(levCnt||delevCnt)?`融资 ${levCnt}只增加 / ${delevCnt}只下降（实际日期见右表）。`:"融资整体稳定或待补（实际日期见右表）。";
  points.push(`<b>核心股结构：</b>${concTxt}前${stocks.length}大成交股中主力 ${inCnt}只流入 / ${outCnt}只流出；${marginTxt}`);
  return `<div class="cap-detail-narrative"><ul>${points.map(p=>`<li>${p}</li>`).join("")}</ul></div>`;
}
function renderCapitalThresholds(){
  const rules=capitalContext.thresholds||{};
  const simpleTable=(title,rows)=>`<section class="capital-threshold-group"><h3>${title}</h3><div class="table-scroll"><table class="capital-threshold-table"><thead><tr><th>指标</th><th>标准</th><th>实际含义</th></tr></thead><tbody>${rows.map(row=>`<tr><td>${esc(row.metric)}</td><td>${esc(row.standard)}</td><td>${esc(row.meaning)}</td></tr>`).join("")||"<tr><td colspan='3' class='muted'>当日数据包未发布阈值说明</td></tr>"}</tbody></table></div></section>`;
  const stateTable=(scope,rows)=>`<article class="capital-state-rule-card"><h5>${esc(scope)}</h5><div class="table-scroll"><table class="capital-threshold-table capital-state-rule-table"><thead><tr><th>状态</th><th>判定标准</th><th>实际含义</th></tr></thead><tbody>${rows.map(row=>`<tr><td>${capitalThresholdState(row.state)}</td><td>${esc(row.standard)}</td><td>${esc(row.meaning)}</td></tr>`).join("")||"<tr><td colspan='3' class='muted'>暂无规则</td></tr>"}</tbody></table></div></article>`;
  const stateRules=rules.state_rules||[];
  const isV2=stateRules.some(row=>row.scope==="板块流入状态"||row.scope==="板块流出警示");
  const levels=isV2?[
    {title:"板块层",note:"先按5/20/60日份额与相对承接（rCMF）拆分为流入与流出，再由板块主力资金交叉确认并联动排序。",scopes:["板块流入状态","板块流出警示","板块主力资金"],klass:"is-3col"},
    {title:"个股层",note:"对入选行业的成交额前5只股票，分别观察成交活跃度、主力资金和融资资金（两融通常为 T-1 日）。",scopes:["个股成交活跃度","个股主力资金","个股融资资金"],klass:"is-3col"},
    {title:"数据质量与警示层",note:"单股主导、主力背离与数据缺口独立标注；缺失数据不解释为资金平衡。",scopes:["数据质量"],klass:""},
  ]:[
    {title:"板块层",note:"先判断成交额是否流入，再由主力资金独立确认。",scopes:["板块成交额","板块主力资金"],klass:""},
    {title:"个股层",note:"对全部候选行业的成交额前5只股票，分别观察成交活跃度、主力资金和融资资金。",scopes:["个股成交活跃度","个股主力资金","个股融资资金"],klass:"is-3col"},
    {title:"数据质量层",note:"控制哪些结论可以生成；缺失数据不解释为资金平衡。",scopes:["数据质量"],klass:""},
  ];
  const stateHtml=`<section class="capital-threshold-group"><h3>状态判定阈值</h3><div class="capital-threshold-levels">${levels.map(level=>`<section class="capital-threshold-level ${level.klass}"><div class="capital-threshold-level-head"><h4>${level.title}</h4><p>${level.note}</p></div><div class="capital-state-rule-grid">${level.scopes.map(scope=>stateTable(scope,stateRules.filter(row=>row.scope===scope))).join("")}</div></section>`).join("")}</div></section>`;
  const entryHtml=isV2
    ?simpleTable("资金流入准入标准",rules.inflow_entry_rules||rules.entry_rules||[])+simpleTable("资金流出警示准入标准",rules.outflow_entry_rules||[])
    :simpleTable("候选准入标准",rules.entry_rules||[]);
  $("capital-thresholds").innerHTML=stateHtml+entryHtml+simpleTable(isV2?"双向流向评分组成":"成交额流入评分组成",rules.score_rules||[]);
}
function renderCapital() {
  const meta = capitalContext.meta || {}, summary = capitalContext.summary || {};
  const isV2 = Array.isArray(capitalContext.inflow_sectors) || Array.isArray(capitalContext.outflow_sectors);
  const inflowRows = isV2 ? (capitalContext.inflow_sectors || []) : (capitalContext.sectors || []);
  const outflowRows = isV2 ? (capitalContext.outflow_sectors || []) : [];
  const allRows = isV2 ? inflowRows.concat(outflowRows) : inflowRows;
  const scanEl = $("capital-scan-meta");
  if (scanEl) {
    if (isV2) {
      scanEl.innerHTML = `<span>扫描 <b>${summary.industry_count || 0}</b> 行业</span><i></i><span>流入达标 <b>${summary.inflow_eligible_count ?? summary.eligible_count ?? 0}</b></span><i></i><span>流出警示 <b>${summary.outflow_eligible_count ?? 0}</b></span>`;
    } else {
      scanEl.innerHTML = `<span>扫描 <b>${summary.industry_count || 0}</b> 行业</span><i></i><span>达标 <b>${summary.eligible_count || 0}</b></span><i></i><span>主力确认 <b>${summary.main_confirmed_count || 0}</b></span>`;
    }
    scanEl.title = `数据日 ${meta.trade_date || "—"} · ${meta.strategy_version || "capital_observer_v1"} · 妙想 ${meta.requests_used || 0}/${meta.request_budget || 0} 次 · ${meta.fetch_enabled ? "允许补数" : "仅缓存模式"}`;
  }
  if (!allRows.some((row) => row.sw_code === capitalSelectedCode)) capitalSelectedCode = allRows[0]?.sw_code;
  const listsEl = $("capital-sector-lists");
  listsEl?.closest(".capital-layout")?.classList.toggle("is-legacy", !isV2);
  if (isV2) {
    const inLim = summary.inflow_limit || summary.candidate_limit || 6;
    const outLim = summary.outflow_limit || 6;
    $("capital-note").textContent = `流入 ${inflowRows.length}/${inLim} · 流出 ${outflowRows.length}/${outLim} · 点击查看下方详情`;
    const renderDualTable = (rows, direction) => {
      const isIn = direction === "INFLOW";
      const metricHead = isIn ? "5日份额" : "5日环比";
      const emptyTxt = isIn ? "当日没有行业通过资金流入门槛" : "当日没有行业触发资金流出警示";
      const tbody = rows.map((row) => {
        const primaryMetric = isIn ? row.share_lift_5v20 : row.share_chg_5v5;
        const stateVal = row.flow_state || row.turnover_state;
        return `<tr class="${row.sw_code === capitalSelectedCode ? "selected" : ""}" data-code="${esc(row.sw_code)}"><td class="cap-col-rank">#${row.rank}</td><td class="cap-col-name"><span class="cap-flow-name-inline"><b>${esc(row.sw_name)}</b>${capitalRowFlagsInline(row)}</span></td><td class="cap-col-state">${capitalState(stateVal, "turnover")}</td><td class="cap-col-lift ${cls(primaryMetric)}">${capitalSignedPct(primaryMetric)}</td><td class="cap-col-state">${capitalMainOrderBadge(row.main_order)}</td></tr>`;
      }).join("") || `<tr><td colspan="5" class="muted">${emptyTxt}</td></tr>`;
      return `<section class="cap-list-block ${isIn ? "is-inflow" : "is-outflow"}" aria-label="${isIn ? "资金流入候选" : "资金流出警示"}"><div class="table-scroll"><table class="cap-flow-table"><thead><tr><th class="cap-col-rank">#</th><th class="cap-col-name">申万二级</th><th class="cap-col-state">${isIn ? "流入状态" : "警示状态"}</th><th class="cap-col-lift">${metricHead}</th><th class="cap-col-state">主力资金</th></tr></thead><tbody>${tbody}</tbody></table></div></section>`;
    };
    listsEl.innerHTML = renderDualTable(inflowRows, "INFLOW") + renderDualTable(outflowRows, "OUTFLOW");
  } else {
    const candidateLimit = summary.candidate_limit || 8;
    $("capital-note").textContent = `展示 ${inflowRows.length}/${candidateLimit} 候选（历史 v1 口径）`;
    listsEl.innerHTML = `<div class="table-scroll"><table id="capital-sector-table"><thead><tr><th class="cap-col-rank">排名</th><th class="cap-col-name">申万二级</th><th class="cap-col-state">成交额流入</th><th class="cap-col-lift">3日份额提升</th><th class="cap-col-state">主力资金</th></tr></thead><tbody>${inflowRows.map((row) => `<tr class="${row.sw_code === capitalSelectedCode ? "selected" : ""}" data-code="${esc(row.sw_code)}"><td class="cap-col-rank">#${row.rank}</td><td class="cap-col-name"><b>${esc(row.sw_name)}</b><small>${esc(row.sw_code)}</small></td><td class="cap-col-state">${capitalState(row.turnover_state, "turnover")}</td><td class="cap-col-lift ${cls(row.share_lift_3d)}">${row.share_lift_3d > 0 ? "+" : ""}${capitalPct(row.share_lift_3d)}</td><td class="cap-col-state">${capitalState(row.main_order?.state, "main")}</td></tr>`).join("") || "<tr><td colspan='5' class='muted'>当日没有行业通过成交额流入门槛</td></tr>"}</tbody></table></div>`;
  }
  listsEl.querySelectorAll("[data-code]").forEach((tr) => tr.onclick = () => { capitalSelectedCode = tr.dataset.code; renderCapital(); });
  renderCapitalDetail(allRows.find((row) => row.sw_code === capitalSelectedCode), isV2);
  renderCapitalThresholds();
}
function renderCapitalDetail(row, isV2 = false) {
  if (!row) { $("capital-sector-detail").innerHTML = "<p class='muted'>当日没有符合条件的资金流向行业</p>"; return; }
  const stocks = row.top_stocks || [], mapping = row.mapping || {}, meta = capitalContext.meta || {};
  const mainRatio = row.main_order?.mean_3d_ratio;
  const clampPct = (v) => Math.max(0, Math.min(100, Number(v || 0) * 100));
  const posDays = Number(row.main_order?.positive_days_5d || 0);
  const posDaysPct = Math.max(0, Math.min(100, (posDays / 5) * 100));
  const stockMainDates = [...new Set(stocks.map((s) => s.main_data_date).filter(Boolean))];
  const marginDates = [...new Set(stocks.map((s) => s.margin_data_date).filter(Boolean))];
  const stockDateSummary = `主力 ${stockMainDates.length ? stockMainDates.join("/") : "待补"} · 融资 ${marginDates.length ? marginDates.join("/") : "待补"}`;
  const stockTableHtml = `<div class="cap-stocks-block"><p class="sec-sub-title">成交额前 5 核心个股 <span>${esc(stockDateSummary)}</span></p><div class="table-scroll"><table class="capital-stock-table"><thead><tr><th>股票</th><th>成交额</th><th>板块占比</th><th>20日量比</th><th class="cap-stock-state-col">成交活跃</th><th class="cap-stock-state-col">主力资金</th><th class="cap-stock-state-col">融资资金</th></tr></thead><tbody>${stocks.map((stock) => {
    const mainDate = stock.main_data_date;
    const mainDateEl = mainDate ? `<small class="cap-stock-date">${esc(capitalShortDate(mainDate))}</small>` : "";
    const mDate = stock.margin_data_date;
    const mConfirmedT1 = capitalMarginIsConfirmedT1(stock, meta);
    const mDateEl = mDate ? `<small class="cap-stock-date">${esc(capitalShortDate(mDate))}${mConfirmedT1 ? " (T-1)" : ""}</small>` : "";
    return `<tr><td class="capital-stock-name"><b>${esc(stock.name)}</b><small>${esc(stock.code)}</small></td><td>${capitalAmount(stock.amount)}</td><td>${capitalPct(stock.sector_amount_share)}</td><td>${stock.amount_ratio_20d == null ? "—" : `${Number(stock.amount_ratio_20d).toFixed(2)}x`}</td><td class="cap-stock-state-col"><span class="cap-stock-state-wrap">${capitalState(stock.turnover_state, "turnover")}</span></td><td class="cap-stock-state-col"><span class="cap-stock-state-wrap">${capitalState(stock.main_order_state, "main")}${mainDateEl}</span></td><td class="cap-stock-state-col"><span class="cap-stock-state-wrap">${capitalState(stock.margin_state, "margin")}${mDateEl}</span></td></tr>`;
  }).join("") || "<tr><td colspan='7' class='muted'>暂无有效成分股</td></tr>"}</tbody></table></div></div>`;

  if (!isV2) {
    const lift = row.share_lift_3d;
    $("capital-sector-detail").innerHTML = `
      <div class="cap-detail-head">
        <div class="cap-detail-title"><div class="cap-detail-id"><h3>${esc(row.sw_name)}</h3><small>${esc(row.sw_code)}</small></div><span class="cap-head-sep"></span><div class="cap-detail-tags">${capitalState(row.main_order?.state, "main", "主力：")}</div></div>
        <div class="cap-detail-verify"><b>${esc(capitalStockCheckReason(row.stock_check_reason))}</b><i>·</i><span>映射 ${esc(mapping.quality || "—")}</span></div>
      </div>
      <div class="cap-kpi-strip">
        <div><span>流入评分</span><b>${Number(row.migration_score || 0).toFixed(1)}</b></div>
        <div><span>3日份额提升</span><b class="${cls(lift)}">${capitalSignedPct(lift)}</b></div>
        <div><span>主力净流入(3日)</span><b class="${cls(mainRatio)}">${capitalSignedPct(mainRatio)}</b></div>
        <div><span>流入持续</span><b>${row.persistence_days || 0}/3日</b></div>
      </div>
      <div class="cap-telemetry-row">
        <div class="cap-tel-cell"><div><span>全A成交占比</span><b>${capitalPct(row.market_share)}</b></div></div>
        <div class="cap-tel-cell"><div><span>放量股占比</span><b>${capitalPct(row.breadth)}</b></div><div class="sec-stat-bar warm"><i style="width:${clampPct(row.breadth)}%"></i></div></div>
        <div class="cap-tel-cell"><div><span>Top1集中度</span><b>${capitalPct(row.top1_concentration)}</b></div><div class="sec-stat-bar blue"><i style="width:${clampPct(row.top1_concentration)}%"></i></div></div>
        <div class="cap-tel-cell"><div><span>主力流入(5日)</span><b>${posDays}/5日</b></div><div class="sec-stat-bar warm"><i style="width:${posDaysPct}%"></i></div></div>
      </div>
      ${stockTableHtml}
      <p class="capital-detail-meta">板块主力 ${esc(row.main_order?.data_date || "待补")} · 个股主力 ${esc(stockMainDates.length ? stockMainDates.join("/") : "待补")} · 个股融资 ${esc(marginDates.length ? marginDates.join("/") : "待补")} · 历史 v1 口径</p>`;
    return;
  }

  const isOutflow = row.flow_direction === "OUTFLOW";
  const alerts = [];
  if (row.main_divergence) alerts.push("主力背离：量价虽偏强但近3日板块主力持续/加速流出，已自动降权置底，防范高位边拉边出。");
  if (row.crowded_warning) alerts.push("高位拥挤提示：成交份额已处放量过热/高换手区且近3日主力持续流入，留意短线一致过热回落。");
  if (row.concentrated) alerts.push(`单股主导：Top1 个股占板块成交 ${capitalPct(row.top1_concentration)}（>45%），${capitalConcentrationPhrase(row)}。`);
  const persistLabel = isOutflow ? "负承接天数" : "正承接天数";
  const persistVal = Number(isOutflow ? (row.rel_neg_days_5d ?? row.persistence_days ?? 0) : (row.rel_pos_days_5d ?? row.persistence_days ?? 0));
  const persistPct = Math.max(0, Math.min(100, (persistVal / 5) * 100));
  const flowPrefix = isOutflow ? "警示 · " : "流入 · ";
  const capTooltip = `行业单股封顶(≤${capitalEffectiveCapPct(row)})成交额加权收盘位置减去全A同窗承接`;
  const reg = row.sector_regime || null;
  const fmtSignedRs = (val) => val == null ? "—" : `${Number(val) > 0 ? "+" : ""}${Number(val).toFixed(1)}%`;
  const regimeStripHtml = reg
    ? `<div class="cap-regime-strip"><div class="cap-regime-left"><span class="cap-regime-lbl">板块位置</span>${sectorPhaseTag(reg)}${sectorHealthTag(reg)}</div><div class="cap-regime-ranks"><span>20日 <b>#${reg.rank_20 ?? "—"}</b> <em class="${cls(reg.relative_strength_20)}">${fmtSignedRs(reg.relative_strength_20)}</em></span><i></i><span>5日 <b>#${reg.rank_5 ?? "—"}</b> <em class="${cls(reg.relative_strength_5)}">${fmtSignedRs(reg.relative_strength_5)}</em></span></div></div>`
    : `<div class="cap-regime-strip is-empty"><span class="cap-regime-lbl">板块位置</span><span class="muted">同日市场板块阶段待同步</span></div>`;
  const moIncomplete = capitalMainOrderIncomplete(row.main_order);
  const mainKpiLabel = moIncomplete ? "主力净流入 (近3日待补)" : "主力净流入(3日)";
  const mainKpiSub = moIncomplete
    ? `样本截至 ${esc(capitalShortDate(row.main_order?.data_date))}`
    : `5日正 ${posDays}/5日`;
  $("capital-sector-detail").innerHTML = `
    <div class="cap-detail-head">
      <div class="cap-detail-title">
        <div class="cap-detail-id"><h3>${esc(row.sw_name)}</h3><small>${esc(row.sw_code)}</small></div>
        <span class="cap-head-sep"></span>
        <div class="cap-detail-tags">
          ${capitalState(row.flow_state || row.turnover_state, "turnover", flowPrefix)}
          ${capitalMainOrderBadge(row.main_order, "主力：")}
        </div>
      </div>
      <div class="cap-detail-verify"><b>${esc(capitalStockCheckReason(row.stock_check_reason))}</b><i>·</i><span>映射 ${esc(mapping.quality || "—")}</span></div>
    </div>
    ${alerts.length ? `<div class="cap-alert-strip">${alerts.map((t) => esc(t)).join("<br>")}</div>` : ""}
    <div class="cap-detail-metrics-band">
      <div class="cap-kpi-strip">
        <div><span>${isOutflow ? "警示评分" : "流向评分"}</span><div class="cap-kpi-val-row"><b>${Number(row.flow_score ?? row.migration_score ?? 0).toFixed(1)}</b>${row.base_flow_score != null && row.base_flow_score !== row.flow_score ? `<small>原分 ${Number(row.base_flow_score).toFixed(1)}</small>` : ""}</div></div>
        <div><span>${isOutflow ? "5日份额环比" : "5日份额 vs 20日"}</span><div class="cap-kpi-val-row"><b class="${cls(isOutflow ? row.share_chg_5v5 : row.share_lift_5v20)}">${capitalSignedPct(isOutflow ? row.share_chg_5v5 : row.share_lift_5v20)}</b><small>vs 60日 ${capitalSignedPct(row.share_lift_5v60)}</small></div></div>
        <div><span class="cap-kpi-lbl">5日相对承接 (rCMF5)${relCmfHelpIcon("center")}</span><div class="cap-kpi-val-row"><b class="${cls(row.rel_cmf_5d)}">${capitalSignedNum(row.rel_cmf_5d, 2)}</b><small>当日 ${capitalSignedNum(row.rel_cmf_1d, 2)}</small></div></div>
        <div><span>${mainKpiLabel}</span><div class="cap-kpi-val-row"><b class="${cls(mainRatio)}">${capitalSignedPct(mainRatio)}</b><small>${mainKpiSub}</small></div></div>
      </div>
    </div>
    <div class="cap-detail-split-v2">
      <div class="cap-detail-left-card ${isOutflow ? "is-outflow" : "is-inflow"}">
        <div class="cap-telemetry-row">
          <div class="cap-tel-cell"><div><span>全A成交占比</span><b>${capitalPct(row.market_share)}</b></div></div>
          <div class="cap-tel-cell"><div><span>5日放量扩散</span><b>${capitalPct(row.breadth_5d ?? row.breadth)}</b></div><div class="sec-stat-bar warm"><i style="width:${clampPct(row.breadth_5d ?? row.breadth)}%"></i></div></div>
          <div class="cap-tel-cell"><div><span>Top1集中度</span><b>${capitalPct(row.top1_concentration)}</b></div><div class="sec-stat-bar blue"><i style="width:${clampPct(row.top1_concentration)}%"></i></div></div>
          <div class="cap-tel-cell"><div><span>${persistLabel}</span><b>${persistVal}/5日</b></div><div class="sec-stat-bar ${isOutflow ? "blue" : "warm"}"><i style="width:${persistPct}%"></i></div></div>
        </div>
        ${regimeStripHtml}
        ${buildCapitalNarrative(row)}
      </div>
      ${stockTableHtml}
    </div>
    <div class="cap-detail-foot-bar">
      <span>板块主力 ${esc(row.main_order?.data_date || "待补")} · 个股主力 ${esc(stockMainDates.length ? stockMainDates.join("/") : "待补")} · 个股融资 ${esc(marginDates.length ? marginDates.join("/") : "待补")}</span>
      <span>第一层仅用日线量价相对承接，板块位置仅作只读并列参考，不参与筛选或排序</span>
    </div>`;
}
function loadSignalsContext(date){return loadScriptContext("QUANT_DASHBOARD_SIGNALS_CONTEXTS",date,`data/${monthPath(date)}/signals_context_${date}.js`,`未找到 ${date} 的模型二信号数据`);}
async function loadSignals(date){try{signalsContext=await loadSignalsContext(date);renderSignals();}catch(error){$("signals-meta").textContent="当前日期尚未发布模型二信号数据";$("signals-summary").innerHTML="";$("signals-table").innerHTML="";$("signals-detail").innerHTML=`<p class="muted">${esc(error.message)}</p>`;}}
function renderSignals(){const s=signalsContext.summary,rows=signalsContext.signals||[],filtered=signalsFilter==="ALL"?rows:rows.filter(r=>r.signal_kind===signalsFilter);$("signals-meta").textContent=`数据日期 ${signalsContext.meta.run_date} · ${signalsContext.meta.source}`;$("signals-summary").innerHTML=[["当日触发",s.triggered],["次日计划",s.planned],["信号总数",s.total]].map(([k,v])=>`<div><span>${k}</span><b>${v}</b></div>`).join("");$("signals-filters").innerHTML=[["ALL","全部"],["TRIGGERED","当日触发"],["PLAN","次日计划"]].map(([k,v])=>`<button class="${k===signalsFilter?"active":""}" data-kind="${k}">${v}</button>`).join("");$("signals-filters").querySelectorAll("button").forEach(b=>b.onclick=()=>{signalsFilter=b.dataset.kind;renderSignals();});$("signals-note").textContent=`显示 ${filtered.length}/${rows.length} 条`;if(!filtered.some(r=>r.code===signalsSelectedCode))signalsSelectedCode=filtered[0]?.code;$("signals-table").innerHTML=`<thead><tr><th>标的</th><th>类型</th><th>买点</th><th>质量</th><th>动作</th><th>买点分</th><th>风险</th></tr></thead><tbody>${filtered.map(r=>`<tr class="vcp-table-row ${r.code===signalsSelectedCode?"selected":""}" data-code="${esc(r.code)}"><td><b>${esc(r.name)}</b><br><span class="vcp-list-note">${esc(r.code)}</span></td><td>${r.signal_kind==="TRIGGERED"?"当日触发":"次日计划"}</td><td>${esc(r.setup_signal||"待触发")}</td><td>${esc(r.setup_quality||"—")}</td><td>${esc(r.action_hint||"—")}</td><td>${vcpNumber(r.setup_score,0)}</td><td>${esc((r.setup_risk_flags||[]).join(" · ")||"—")}</td></tr>`).join("")||"<tr><td colspan='7' class='muted'>当日没有触发或计划信号</td></tr>"}</tbody>`;$("signals-table").querySelectorAll("[data-code]").forEach(t=>t.onclick=()=>{signalsSelectedCode=t.dataset.code;renderSignals();});const r=filtered.find(x=>x.code===signalsSelectedCode);$("signals-detail").innerHTML=r?`<p class="section-label">信号详情</p><h3>${esc(r.name)} <span class="muted">${esc(r.code)}</span></h3><div class="vcp-metrics"><div class="vcp-metric"><span>结构阶段</span><b>${esc(r.structure_stage)}</b></div><div class="vcp-metric"><span>买点类型</span><b>${esc(r.setup_signal||"待触发")}</b></div><div class="vcp-metric"><span>Pivot</span><b>${vcpNumber(r.pivot_price,2)}</b></div><div class="vcp-metric"><span>失效价</span><b>${vcpNumber(r.invalid_price,2)}</b></div></div><h4>触发依据</h4><p>${esc((r.setup_reasons||[]).join("；")||r.reason||"等待计划条件满足")}</p><h4>尚缺条件 / 风险</h4><p>${esc((r.setup_misses||[]).join("；")||"—")}</p><div class="vcp-flags">${(r.setup_risk_flags||[]).concat(r.structure_risk_flags||[]).map(x=>`<span>${esc(x)}</span>`).join("")}</div>`:"<p class='muted'>请选择一条信号</p>";}
function vcpStatus(value) { const labels={TRIGGERED:"已触发",MATURE:"成熟",FORMING:"形成中",EARLY:"早期观察",RISK_BLOCKED:"风险阻断",TREND_REBUILD:"趋势重建中"}; return `<span class="status-pill status-${String(value||"").toLowerCase().replaceAll("_","-")}">${labels[value]||esc(value||"—")}</span>`; }
function vcpNumber(value, digits=1) { const n=Number(value); return Number.isFinite(n)?n.toFixed(digits):"—"; }
function loadVcpContext(date) { return loadScriptContext("QUANT_DASHBOARD_VCP_CONTEXTS", date, `data/${monthPath(date)}/vcp_context_${date}.js`, `未找到 ${date} 的 Bloom VCP 数据，请先生成 Bloom 输出和面板数据包。`); }
async function loadVcp(date) { try { const loaded=await loadVcpContext(date); if(activeModule!=="vcp"||$("date-select").value!==date)return; if(!loaded)throw new Error(`缺少 ${date} 的 VCP 数据`); $("load-error").classList.add("hidden"); if(vcpContext===loaded&&vcpRenderedContext===loaded)return; vcpContext=loaded; renderVcp(); vcpRenderedContext=loaded; } catch(error) { if(activeModule!=="vcp"||$("date-select").value!==date)return; vcpRenderedContext=null; $("vcp-meta").textContent="当前日期尚未发布 VCP 结构数据"; $("vcp-summary").innerHTML=""; $("vcp-table").innerHTML=""; $("vcp-detail").innerHTML=`<p class="muted">${esc(error.message)}</p>`; } }
function renderVcp() { const summary=vcpContext.summary||{}, rows=vcpContext.candidates||[], status=summary.status_dist||{}; $("vcp-meta").textContent=`数据日期 ${vcpContext.meta.run_date} · 来源 ${vcpContext.meta.source} · 活跃结构 ${rows.length} 只`; $("vcp-summary").innerHTML=[["已触发",status.TRIGGERED||0],["结构成熟",status.MATURE||0],["形成中",status.FORMING||0],["风险阻断",status.RISK_BLOCKED||0]].map(([k,v])=>`<div><span>${k}</span><b>${v}</b></div>`).join(""); const filters=[["ALL","全部"],["TRIGGERED","已触发"],["MATURE","成熟"],["FORMING","形成中"],["EARLY","早期"],["RISK_BLOCKED","风险阻断"]]; $("vcp-filters").innerHTML=filters.map(([key,label])=>`<button class="${key===vcpFilter?"active":""}" data-filter="${key}">${label}</button>`).join(""); $("vcp-filters").querySelectorAll("button").forEach((button)=>button.onclick=()=>{vcpFilter=button.dataset.filter;renderVcp();}); const filtered=vcpFilter==="ALL"?rows:rows.filter((row)=>row.bloom_status===vcpFilter); $("vcp-filter-note").textContent=`显示 ${filtered.length}/${rows.length} 只活跃结构`; if(!filtered.some((row)=>row.code===vcpSelectedCode))vcpSelectedCode=filtered[0]?.code; $("vcp-table").innerHTML=`<thead><tr><th>标的</th><th>结构</th><th>Bloom 状态</th><th>买点</th><th>结构分</th><th>风险</th><th>距 Pivot</th></tr></thead><tbody>${filtered.map((row)=>`<tr class="vcp-table-row ${row.code===vcpSelectedCode?"selected":""}" data-code="${esc(row.code)}"><td><b>${esc(row.name)}</b><br><span class="vcp-list-note">${esc(row.code)}</span></td><td>${esc(row.model2_stage||"—")}</td><td>${vcpStatus(row.bloom_status)}</td><td>${esc(row.model2_setup_signal||"—")}</td><td>${vcpNumber(row.structure_score,0)}</td><td class="risk-${String(row.risk_level||"").toLowerCase()}">${esc(row.risk_level||"—")}</td><td>${vcpNumber(row.pivot_distance)}%</td></tr>`).join("")||"<tr><td colspan='7' class='muted'>该筛选条件下没有活跃结构</td></tr>"}</tbody>`; $("vcp-table").querySelectorAll("tbody tr[data-code]").forEach((tr)=>tr.onclick=()=>{vcpSelectedCode=tr.dataset.code;renderVcp();}); renderVcpDetail(filtered.find((row)=>row.code===vcpSelectedCode)); }
function renderVcpDetail(row) { if(!row){$("vcp-detail").innerHTML="<p class='muted'>请选择一只结构标的</p>";return;} const metric=(label,value)=>`<div class="vcp-metric"><span>${label}</span><b>${value}</b></div>`; const flags=[...new Set(String(row.structure_risk_flags||"").split(";").filter(Boolean))].map(signalRiskLabel); $("vcp-detail").innerHTML=`<p class="section-label">结构详情</p><h3>${esc(row.name)} <span class="muted">${esc(row.code)}</span></h3>${vcpStatus(row.bloom_status)}<div class="vcp-metrics">${metric("结构阶段",esc(row.model2_stage||"—"))}${metric("结构评分",vcpNumber(row.structure_score,0))}${metric("当前价格",vcpNumber(row.close,2))}${metric("距 MA20",`${vcpNumber(row.distance_ma20)}%`)}${metric("距 Pivot",`${vcpNumber(row.pivot_distance)}%`)}${metric("缩量系数",`${vcpNumber(row.volume_dry_up,2)}x`)}${metric("收缩轮次",esc(row.contraction_count||"—"))}${metric("跟踪天数",esc(row.days_tracked||"—"))}</div><h4>关键位置</h4><p>Pivot ${vcpNumber(row.pivot_price,2)} · 支撑 ${vcpNumber(row.support_price,2)} · 失效 ${vcpNumber(row.invalid_price,2)}</p><h4>收缩与量能</h4><p>${esc(row.contraction_pcts||"暂无收缩数据")}<br><span class="muted">${esc(row.contraction_days||"")} · ${esc(row.volume_pattern||"—")}</span></p><h4>观察与风险</h4><p>${esc(row.watch_reason||"—")}</p><p class="muted">${esc(row.next_watch_point||"")}</p>${flags.length?`<div class="vcp-flags">${flags.map((flag)=>`<span>${esc(flag)}</span>`).join("")}</div>`:""}${row.llm_insight?`<h4>Bloom 解读</h4><p>${esc(row.llm_insight)}</p>`:""}`; }
function vcpVolume(value){const n=Number(value);return Number.isFinite(n)?n.toLocaleString("zh-CN",{maximumFractionDigits:0}):"—";}
function renderVcp() { const summary=vcpContext.summary||{},rows=vcpContext.candidates||[],status=summary.status_dist||{},filters=[["ALL","全部"],["TRIGGERED","已触发"],["MATURE","成熟"],["FORMING","形成中"],["EARLY","早期"],["RISK_BLOCKED","风险阻断"]],filtered=vcpFilter==="ALL"?rows:rows.filter(row=>row.bloom_status===vcpFilter); $("vcp-meta").textContent=`数据日期 ${vcpContext.meta.run_date} · 来源 ${vcpContext.meta.source} · 活跃结构 ${rows.length} 只`;$("vcp-summary").innerHTML=[["已触发",status.TRIGGERED||0],["结构成熟",status.MATURE||0],["形成中",status.FORMING||0],["风险阻断",status.RISK_BLOCKED||0]].map(([k,v])=>`<div><span>${k}</span><b>${v}</b></div>`).join("");$("vcp-filters").innerHTML=filters.map(([key,label])=>`<button class="${key===vcpFilter?"active":""}" data-filter="${key}">${label}</button>`).join("");$("vcp-filters").querySelectorAll("button").forEach(button=>button.onclick=()=>{vcpFilter=button.dataset.filter;renderVcp();});$("vcp-filter-note").textContent=`显示 ${filtered.length}/${rows.length} 只活跃结构`;if(!filtered.some(row=>row.code===vcpSelectedCode))vcpSelectedCode=filtered[0]?.code;$("vcp-table").innerHTML=`<thead><tr><th>标的</th><th>结构</th><th>Bloom 状态</th><th>买点</th><th>结构分</th><th>风险</th></tr></thead><tbody>${filtered.map(row=>`<tr class="vcp-table-row ${row.code===vcpSelectedCode?"selected":""}" data-code="${esc(row.code)}"><td><b>${esc(row.name)}</b><br><span class="vcp-list-note">${esc(row.code)}</span></td><td>${esc(row.model2_stage||"—")}</td><td>${vcpStatus(row.bloom_status)}</td><td>${esc(row.model2_setup_signal||"—")}</td><td>${vcpNumber(row.structure_score,0)}</td><td class="risk-${String(row.risk_level||"").toLowerCase()}">${esc(row.risk_level||"—")}</td></tr>`).join("")||"<tr><td colspan='6' class='muted'>该筛选条件下没有活跃结构</td></tr>"}</tbody>`;$("vcp-table").querySelectorAll("tbody tr[data-code]").forEach(tr=>tr.onclick=()=>{vcpSelectedCode=tr.dataset.code;renderVcp();});renderVcpDetail(filtered.find(row=>row.code===vcpSelectedCode));}
function renderVcpDetail(row) {if(!row){$("vcp-detail").innerHTML="<p class='muted'>请选择一只结构标的</p>";return;}const metric=(label,value)=>`<div class="vcp-metric"><span>${label}</span><b>${value}</b></div>`,flags=[...new Set(String(row.structure_risk_flags||"").split(";").filter(Boolean))].map(signalRiskLabel),contractions=Array.isArray(row.contractions)?row.contractions:[],score=row.score_components||{},conditions=Array.isArray(row.structure_conditions)?row.structure_conditions:[],misses=Array.isArray(row.structure_misses)?row.structure_misses:[],sector=row.sector||{},sourceTone=["core","expansion","both","unknown"].includes(row.source_tone)?row.source_tone:"unknown";const contractionRows=contractions.length?contractions.map((item,index)=>`<tr><td>第${index+1}段</td><td>${esc(item.start_date)}<br>${esc(item.end_date)}</td><td>${vcpNumber(item.close_pullback_pct,2)}%</td><td>${esc(item.duration_days)}日</td><td>${vcpVolume(item.avg_volume)}</td><td>${vcpNumber(item.recovery_pct,2)}%</td></tr>`).join(""):"<tr><td colspan='6' class='muted'>暂无逐段收缩数据</td></tr>";const scoreItems=vcpStructureScoreItems(row);const phaseHtml=sector.sector_phase?`${sectorPhaseTag(sector)} ${sectorHealthTag(sector)}`:sectorStateTag(sector.sector_state||"数据暂缺"),sectorHtml=row.sw_l2_name?`<h4>所属板块</h4><div class="vcp-sector"><div><span>申万二级</span><b>${esc(row.sw_l2_name)}</b></div><div><span>阶段 / 阶段趋势</span>${phaseHtml}</div><div><span>20日排名</span><b>${sector.rank_20?`#${sector.rank_20}`:"—"}</b></div><div><span>20日相对强度</span><b class="${cls(sector.relative_strength_20)}">${pct(sector.relative_strength_20)}</b></div></div>`:`<h4>所属板块</h4><p class="muted">申万二级分类暂缺</p>`;$("vcp-detail").innerHTML=`<div class="signal-detail-topline"><p class="section-label">结构详情</p><div class="signal-primary-tags">${vcpStatus(row.bloom_status)}<span class="signal-source-pill source-${sourceTone}">来源 · ${esc(row.source_label||"待确认")}</span></div></div><h3>${esc(row.name)} <span class="muted">${esc(row.code)}</span></h3><div class="vcp-metrics">${metric("结构阶段",esc(row.model2_stage||"—"))}${metric("结构评分",vcpNumber(row.structure_score,0))}${metric("当前价格",vcpNumber(row.close,2))}${metric("距 MA20",`${vcpNumber(row.distance_ma20)}%`)}${metric("距 Pivot",`${vcpNumber(row.pivot_distance)}%`)}${metric("缩量系数",`${vcpNumber(row.volume_dry_up,2)}x`)}${metric("收缩轮次",esc(row.contraction_count||"—"))}${metric("跟踪天数",esc(row.days_tracked||"—"))}</div>${sectorHtml}<h4>关键位置</h4><p>Pivot ${vcpNumber(row.pivot_price,2)} · 支撑 ${vcpNumber(row.support_price,2)} · 失效 ${vcpNumber(row.invalid_price,2)}</p><h4>收缩与量能</h4><p class="muted">段均量为该段日均成交量；收复幅度为低点后的反弹幅度。</p><div class="vcp-detail-table"><table><thead><tr><th>段</th><th>时间</th><th>收盘回撤</th><th>持续</th><th>段均量</th><th>收复</th></tr></thead><tbody>${contractionRows}</tbody></table></div><p class="detail-meta">当前量能：${esc(row.volume_pattern||"—")} · 近端缩量系数 ${vcpNumber(row.volume_dry_up,2)}x</p><h4>结构评分依据 <span>${vcpNumber(row.structure_score,0)} 分</span></h4><div class="vcp-score-grid">${scoreItems}</div>${vcpStructureScoreEvidence(row)}<p class="vcp-evidence"><b>成立证据：</b>${esc(conditions.join("；")||"—")}</p><p class="vcp-evidence muted"><b>待改善：</b>${esc(misses.join("；")||"无")}</p><h4>观察与风险</h4><p>${esc(row.watch_reason||"—")}</p><p class="muted">${esc(row.next_watch_point||"")}</p>${flags.length?`<div class="vcp-flags">${flags.map(flag=>`<span>${esc(flag)}</span>`).join("")}</div>`:""}${row.llm_insight?`<h4>Bloom 解读</h4><p>${esc(row.llm_insight)}</p>`:""}`;}
function vcpListScore(row){
  const raw=row.tracking_scope==="POST_BREAKOUT"?row.structure_breakout_score:row.structure_score;
  if(raw==null||String(raw).trim()==="")return -Infinity;
  const score=Number(raw);
  return Number.isFinite(score)?score:-Infinity;
}
function vcpImpulsePanel(row){
  const details=row.structure_score_details||{},impulse=details.impulse||{},selected=details.impulse_evidence?.selected||{};
  const empty=message=>`<section class="vcp-impulse-panel vcp-deck-card vcp-deck-empty"><div class="vcp-deck-head"><span class="vcp-deck-title">推进段</span><span class="vcp-deck-sub">${esc(message)}</span></div></section>`;
  if(details.strategy_version!=="model2_quant_score_v10")return empty("历史记录未保存现行推进识别明细。");
  if(details.status!=="COMPLETE")return empty("推进段数据不足，等待有效结构明细。");
  if(impulse.status==="NO_IMPULSE")return empty("当前结构未识别到合格推进段。");
  const anchor=selected.anchor||{},metrics=impulse.metrics||{},retention=selected.retention||{};
  if(impulse.status!=="COMPLETE"||!impulse.anchor_id||!anchor.anchor_id)return empty("推进段明细不完整，暂不展示。");
  if(impulse.anchor_id!==anchor.anchor_id)return empty("推进锚点与评分记录不一致，待核对。");
  const metric=(label,value,title=label)=>`<div title="${esc(title)}"><span>${label}</span><b>${value}</b></div>`;
  const percent=value=>value==null?"—":`${vcpNumber(value,2)}%`;
  const ratio=value=>value==null?"—":`${vcpNumber(value,2)}倍`;
  const rounds=Array.isArray(selected.group_round_numbers)?selected.group_round_numbers:[];
  const notes=[];
  if(rounds.length)notes.push(`关联当前第${rounds.join("、")}轮标准收缩`);
  if(impulse.retention_low_date)notes.push(`收缩最低收盘 ${vcpNumber(impulse.retention_low_close,2)}（${impulse.retention_low_date}）`);
  if(row.tracking_scope==="POST_BREAKOUT")notes.push("展示当前识别的推进，不用于解释突破时冻结结构分");
  const endpoint=(label,date,price)=>`<div class="vcp-impulse-anchor" title="${label}"><time>${esc(date||"—")}</time><b>${vcpNumber(price,2)}</b></div>`;
  const gain=metrics.gain_pct>0?`+${percent(metrics.gain_pct)}`:percent(metrics.gain_pct);
  const duration=selected.price?.advance_days==null?"—":`${esc(selected.price.advance_days)}个交易日`;
  return `<section class="vcp-impulse-panel"><div class="vcp-impulse-body"><div class="vcp-impulse-summary"><div class="vcp-impulse-left"><span class="vcp-deck-title">推进段</span><div class="vcp-impulse-route">${endpoint("推进起点",impulse.base_date,impulse.base_close)}<span class="vcp-impulse-arrow" aria-hidden="true">→</span>${endpoint("推进终点",impulse.peak_date,impulse.peak_close)}</div></div><div class="vcp-impulse-change" title="推进涨幅与交易日跨度"><b>${gain}</b><small>${duration}</small></div></div><div class="vcp-impulse-facts">${metric("上涨日放量",ratio(metrics.up_volume_ratio))}${metric("涨跌日均量比",impulse.no_down_days===true?"无下跌日":ratio(metrics.up_down_volume_ratio))}${metric("最低成果保留",percent(impulse.retention_raw==null?null:impulse.retention_raw*100),"收缩最低成果保留")}${metric("当前成果保留",percent(retention.current_close_retention_pct),"当前收盘成果保留")}</div>${notes.length?`<p class="detail-meta">${esc(notes.join("；"))}</p>`:""}</div></section>`;
}
function vcpStructureChart(row){
  const parseDay=(s)=>{if(!s||!/^\d{4}-\d{2}-\d{2}$/.test(String(s)))return null;const p=String(s).split("-").map(Number);return Date.UTC(p[0],p[1]-1,p[2])/86400000;};
  const shortDay=(s)=>s&&String(s).length>=10?String(s).slice(5):String(s||"");
  const num=(v)=>{const n=Number(v);return v==null||v===""||!Number.isFinite(n)?null:n;};
  const details=row?.structure_score_details||{},imp=details.impulse||{},selAnchor=details.impulse_evidence?.selected?.anchor||{};
  const hasImpulse=details.strategy_version==="model2_quant_score_v10"&&details.status==="COMPLETE"&&imp.status==="COMPLETE"&&imp.anchor_id&&imp.anchor_id===selAnchor.anchor_id&&num(imp.base_close)!=null&&num(imp.peak_close)!=null&&imp.base_date&&imp.peak_date;
  const stdCons=(Array.isArray(row?.contractions)?row.contractions:[]).filter(c=>c&&c.start_date&&c.end_date&&(num(c.start_close??c.high_price)!=null)&&(num(c.end_close??c.low_price)!=null)).slice().sort((a,b)=>String(a.start_date).localeCompare(String(b.start_date)));
  const exts=(Array.isArray(row?.contraction_extensions)?row.contraction_extensions:[]);
  const microExt=exts.find(e=>e?.type==="TERMINAL_MICRO_CONTRACTION"&&e.start_date&&e.end_date&&num(e.high)!=null&&num(e.low)!=null);
  const resetExt=exts.find(e=>e?.type==="CONFIRMED_RESET_CONTRACTION"&&e.start_date&&e.end_date);
  const closePrice=num(row?.close);
  const runDate=(typeof vcpContext!=="undefined"&&vcpContext?.meta?.run_date)?vcpContext.meta.run_date:(row?.structure_breakout_date||microExt?.end_date||stdCons[stdCons.length-1]?.end_date||imp.peak_date||"");
  const pivotPrice=num(row?.tracking_scope==="POST_BREAKOUT"?(row?.structure_breakout_level??row?.pivot_price):row?.pivot_price);
  const supportPrice=num(row?.support_price);
  const invalidPrice=num(row?.invalid_price);
  const nodes=[];
  const bands=[];
  if(hasImpulse){
    const gain=num(imp.metrics?.gain_pct);
    nodes.push({date:imp.base_date,price:num(imp.base_close),kind:"imp-base",label:"推进起点",detail:gain!=null?`推进涨幅 +${gain.toFixed(1)}%`:""});
    nodes.push({date:imp.peak_date,price:num(imp.peak_close),kind:"imp-peak",label:"推进终点",gain,detail:gain!=null?`推进涨幅 +${gain.toFixed(1)}%`:""});
  }
  stdCons.forEach((c,i)=>{
    const hi=num(c.start_close??c.high_price),lo=num(c.end_close??c.low_price),pb=num(c.close_pullback_pct);
    const idx=i+1;
    const prev=nodes[nodes.length-1];
    if(!prev||prev.date!==c.start_date||Math.abs(prev.price-hi)>1e-4){
      nodes.push({date:c.start_date,price:hi,kind:"con-high",round:idx,label:`第${idx}段高点`,detail:c.duration_days!=null?`持续 ${c.duration_days}日`:""});
    }
    nodes.push({date:c.end_date,price:lo,kind:"con-low",round:idx,pullback:pb,label:`第${idx}段低点`,detail:[pb!=null?`回撤 ${pb.toFixed(2)}%`:"",c.duration_days!=null?`${c.duration_days}日`:"",c.avg_volume!=null?`均量 ${Math.round(Number(c.avg_volume)).toLocaleString("zh-CN")}`:""].filter(Boolean).join(" · ")});
    bands.push({startDate:c.start_date,endDate:c.end_date,kind:"standard",round:idx,pullback:pb});
  });
  if(microExt){
    const lastDate=nodes[nodes.length-1]?.date||"";
    if(!lastDate||String(microExt.end_date)>=String(lastDate)){
      const mHi=num(microExt.high),mLo=num(microExt.low),rng=num(microExt.range_pct);
      nodes.push({date:microExt.start_date,price:mHi,kind:"micro-high",label:"末端微缩高点",detail:rng!=null?`振幅 ${rng.toFixed(2)}%`:""});
      nodes.push({date:microExt.end_date,price:mLo,kind:"micro-low",pullback:rng!=null?-Math.abs(rng):null,label:"末端微缩低点",detail:rng!=null?`振幅 ${rng.toFixed(2)}% · ${microExt.duration_days||2}日`:""});
      bands.push({startDate:microExt.start_date,endDate:microExt.end_date,kind:"micro",pullback:rng!=null?-Math.abs(rng):null});
    }
  }
  if(closePrice!=null&&runDate){
    const last=nodes[nodes.length-1];
    if(!last||String(runDate)>String(last.date)){
      nodes.push({date:runDate,price:closePrice,kind:"current",label:"当前收盘",detail:pivotPrice!=null?`距 Pivot ${((closePrice/pivotPrice-1)*100).toFixed(2)}%`:""});
    }else if(last){
      last.isCurrent=true;
      if(Math.abs(last.price-closePrice)>1e-4){
        nodes.push({date:runDate,price:closePrice,kind:"current",label:"当前收盘",detail:pivotPrice!=null?`距 Pivot ${((closePrice/pivotPrice-1)*100).toFixed(2)}%`:""});
      }
    }
  }
  if(nodes.length<2)return "";
  // Assign monotonic compressed X positions preserving chronological order
  const W=720,H=234,padL=18,padR=90,padT=28,padB=26;
  const plotW=W-padL-padR,plotH=H-padT-padB;
  const rawSteps=[0];
  for(let i=1;i<nodes.length;i++){
    const d0=parseDay(nodes[i-1].date),d1=parseDay(nodes[i].date);
    const diff=d0!=null&&d1!=null?Math.max(0,d1-d0):3;
    const isImpLeg=nodes[i-1].kind==="imp-base"&&nodes[i].kind==="imp-peak";
    const isBridge=nodes[i-1].kind==="imp-peak"&&nodes[i].kind==="con-high";
    const step=diff===0?0.55:(isImpLeg?Math.max(4.5,Math.min(9.5,Math.pow(Math.max(diff,4),0.62))):isBridge?Math.max(1.8,Math.min(4.2,Math.pow(Math.max(diff,2),0.48))):Math.max(1.6,Math.min(6.2,Math.pow(Math.max(diff,1),0.66))));
    rawSteps.push(rawSteps[i-1]+step);
  }
  const totalStep=Math.max(1,rawSteps[rawSteps.length-1]);
  const xPos=(s)=>padL+10+(s/totalStep)*(plotW-22);
  nodes.forEach((n,i)=>{n.x=xPos(rawSteps[i]);});
  // Price Y range including key levels
  const allPrices=nodes.map(n=>n.price);
  if(pivotPrice!=null&&pivotPrice>0)allPrices.push(pivotPrice);
  if(supportPrice!=null&&supportPrice>0)allPrices.push(supportPrice);
  if(invalidPrice!=null&&invalidPrice>0)allPrices.push(invalidPrice);
  const pMin=Math.min(...allPrices),pMax=Math.max(...allPrices),pSpan=Math.max(pMax-pMin,pMax*0.04||1);
  const yMin=pMin-pSpan*0.20,yMax=pMax+pSpan*0.16,ySpan=yMax-yMin||1;
  const yPos=(val)=>padT+((yMax-val)/ySpan)*plotH;
  nodes.forEach(n=>{n.y=yPos(n.price);});
  // Smooth clamped cubic bezier path builder (never overshoots peaks/troughs)
  const smoothPath=(pts)=>{
    if(pts.length<2)return "";
    let d=`M${pts[0].x.toFixed(1)},${pts[0].y.toFixed(1)}`;
    for(let i=0;i<pts.length-1;i++){
      const p0=pts[i],p1=pts[i+1],dx=(p1.x-p0.x)*0.42;
      d+=` C${(p0.x+dx).toFixed(1)},${p0.y.toFixed(1)} ${(p1.x-dx).toFixed(1)},${p1.y.toFixed(1)} ${p1.x.toFixed(1)},${p1.y.toFixed(1)}`;
    }
    return d;
  };
  const uid=`vcp-g-${String(row.code||"x").replace(/[^a-z0-9]/gi,"")}`;
  // Split segments: impulse (0..1), optional bridge (1..2), contraction wave (rest)
  const impPts=hasImpulse?nodes.slice(0,2):[];
  const hasBridge=hasImpulse&&nodes.length>2&&nodes[2].kind==="con-high"&&nodes[1].date!==nodes[2].date;
  const waveStart=hasImpulse?(hasBridge?2:1):0;
  const wavePts=nodes.slice(waveStart);
  const fullPath=smoothPath(nodes);
  const baseLineY=(H-padB).toFixed(1);
  const fullArea=`${fullPath} L${nodes[nodes.length-1].x.toFixed(1)},${baseLineY} L${nodes[0].x.toFixed(1)},${baseLineY} Z`;
  // Shaded contraction bands
  const bandHtml=bands.map(b=>{
    const sNode=nodes.find(n=>n.date===b.startDate&&(b.kind==="micro"?n.kind==="micro-high":n.kind==="con-high"||n.kind==="imp-peak"));
    const eNode=nodes.find(n=>n.date===b.endDate&&(b.kind==="micro"?n.kind==="micro-low":n.kind==="con-low"));
    if(!sNode||!eNode)return "";
    const x1=Math.min(sNode.x,eNode.x),w=Math.max(8,Math.abs(eNode.x-sNode.x));
    return `<rect class="vcp-ch-band band-${b.kind}" x="${x1.toFixed(1)}" y="${padT}" width="${w.toFixed(1)}" height="${plotH}"/>`;
  }).join("");
  // Subtle horizontal grid lines
  const gridHtml=[0.2,0.5,0.8].map(t=>{
    const gy=(padT+t*plotH).toFixed(1);
    return `<line class="vcp-ch-grid" x1="${padL}" y1="${gy}" x2="${W-padR}" y2="${gy}"/>`;
  }).join("");
  // Rising-lows guide line across standard contraction lows
  const conLows=nodes.filter(n=>n.kind==="con-low");
  let trendlineHtml="";
  if(conLows.length>=2){
    const firstLow=conLows[0],lastLow=conLows[conLows.length-1];
    trendlineHtml=`<line class="vcp-ch-lowline" x1="${firstLow.x.toFixed(1)}" y1="${firstLow.y.toFixed(1)}" x2="${lastLow.x.toFixed(1)}" y2="${lastLow.y.toFixed(1)}"/>`;
  }
  // Key price reference lines + non-overlapping right-axis pills
  const refDefs=[];
  if(pivotPrice!=null&&pivotPrice>0)refDefs.push({val:pivotPrice,cls:"ref-pivot",tag:`Pivot ${pivotPrice.toFixed(2)}`,prio:1});
  const lastNode=nodes[nodes.length-1];
  if(lastNode)refDefs.push({val:lastNode.price,cls:"ref-close",tag:`现价 ${lastNode.price.toFixed(2)}`,prio:0,isClose:true});
  if(supportPrice!=null&&supportPrice>0)refDefs.push({val:supportPrice,cls:"ref-support",tag:`支撑 ${supportPrice.toFixed(2)}`,prio:2});
  if(invalidPrice!=null&&invalidPrice>0)refDefs.push({val:invalidPrice,cls:"ref-invalid",tag:`失效 ${invalidPrice.toFixed(2)}`,prio:3});
  const refLinesHtml=refDefs.filter(r=>!r.isClose).map(r=>{
    const ry=yPos(r.val).toFixed(1);
    return `<line class="vcp-ch-ref ${r.cls}" x1="${padL}" y1="${ry}" x2="${W-padR}" y2="${ry}"/>`;
  }).join("");
  // Nudge right-axis pills so none overlap
  const pills=refDefs.map(r=>({...r,y:Math.max(padT+8,Math.min(H-padB-8,yPos(r.val)))})).sort((a,b)=>a.y-b.y);
  for(let i=1;i<pills.length;i++){
    if(pills[i].y-pills[i-1].y<18)pills[i].y=pills[i-1].y+18;
  }
  for(let i=pills.length-1;i>=1;i--){
    if(pills[i].y>H-padB-6)pills[i].y=H-padB-6;
    if(pills[i].y-pills[i-1].y<18)pills[i-1].y=pills[i].y-18;
  }
  const pillsHtml=pills.map(p=>{
    const pw=80,ph=17,px=W-padR+5,py=p.y-ph/2;
    return `<g class="vcp-ch-pill ${p.cls}"><rect x="${px}" y="${py.toFixed(1)}" width="${pw}" height="${ph}" rx="4"/><text x="${px+pw/2}" y="${(p.y+3.5).toFixed(1)}" text-anchor="middle">${esc(p.tag)}</text></g>`;
  }).join("");
  // Impulse gain mid-label (placed cleanly above-left of the rising curve)
  let impBadgeHtml="";
  if(hasImpulse&&impPts.length===2){
    const mx=impPts[0].x+(impPts[1].x-impPts[0].x)*0.42;
    const my=impPts[0].y+(impPts[1].y-impPts[0].y)*0.42-22;
    const g=num(imp.metrics?.gain_pct);
    if(g!=null)impBadgeHtml=`<text class="vcp-ch-imp-gain" x="${Math.max(padL+36,mx).toFixed(1)}" y="${Math.max(padT+11,my).toFixed(1)}" text-anchor="middle">推进 +${g.toFixed(1)}%</text>`;
  }
  // Node dots + crisp non-overlapping annotations
  let lastTroughLabelX=-999;
  const nodesHtml=nodes.map((n,idx)=>{
    const isEnd=idx===nodes.length-1;
    let labelSvg="";
    if(n.kind==="imp-base"){
      labelSvg=`<text class="vcp-ch-lbl lbl-imp" x="${n.x.toFixed(1)}" y="${Math.min(H-padB-4,n.y+15).toFixed(1)}" text-anchor="middle">${n.price.toFixed(2)}</text>`;
    }else if(n.kind==="imp-peak"){
      labelSvg=`<text class="vcp-ch-lbl lbl-imp" x="${n.x.toFixed(1)}" y="${Math.max(padT+9,n.y-9).toFixed(1)}" text-anchor="middle">${n.price.toFixed(2)}</text>`;
    }else if(n.kind==="con-low"){
      const txt=`C${n.round}${n.pullback!=null?` ${n.pullback.toFixed(1)}%`:""}`;
      const dy=n.x-lastTroughLabelX<56?24:14;
      lastTroughLabelX=n.x;
      labelSvg=`<text class="vcp-ch-lbl lbl-con" x="${n.x.toFixed(1)}" y="${Math.min(H-padB-3,n.y+dy).toFixed(1)}" text-anchor="middle">${esc(txt)}</text>`;
    }else if(n.kind==="micro-low"){
      labelSvg=`<text class="vcp-ch-lbl lbl-micro" x="${n.x.toFixed(1)}" y="${Math.min(H-padB-3,n.y+14).toFixed(1)}" text-anchor="middle">微缩${n.pullback!=null?` ${Math.abs(n.pullback).toFixed(1)}%`:""}</text>`;
    }
    const dot=isEnd
      ?`<circle class="vcp-ch-halo" cx="${n.x.toFixed(1)}" cy="${n.y.toFixed(1)}" r="6.5"/><circle class="vcp-ch-dot dot-end" cx="${n.x.toFixed(1)}" cy="${n.y.toFixed(1)}" r="3.2"/>`
      :`<circle class="vcp-ch-dot dot-${n.kind}" cx="${n.x.toFixed(1)}" cy="${n.y.toFixed(1)}" r="${n.kind==="con-low"||n.kind==="imp-base"||n.kind==="imp-peak"?3:2.2}"/>`;
    const tip=`${n.date} · ${n.label} ${n.price.toFixed(2)}${n.detail?` · ${n.detail}`:""}`;
    return `${dot}${labelSvg}<circle class="vcp-ch-hit" cx="${n.x.toFixed(1)}" cy="${n.y.toFixed(1)}" r="13" data-tip="${esc(tip)}" data-x="${n.x.toFixed(1)}" data-y="${n.y.toFixed(1)}"/>`;
  }).join("");
  // Bottom milestone date ticks (spaced >= 62px)
  const tickCandidates=[nodes[0],...(hasImpulse?[nodes[1]]:[]),...conLows,nodes[nodes.length-1]].filter(Boolean);
  const chosenTicks=[];
  tickCandidates.forEach(t=>{
    if(!chosenTicks.some(c=>Math.abs(c.x-t.x)<62))chosenTicks.push(t);
  });
  const ticksHtml=chosenTicks.map(t=>`<text class="vcp-ch-tick" x="${t.x.toFixed(1)}" y="${H-8}" text-anchor="middle">${esc(shortDay(t.date))}</text>`).join("");
  const impLegSvg=impPts.length===2?`<path class="vcp-ch-line-imp-glow" d="${smoothPath(impPts)}" stroke="url(#${uid}-imp)"/><path class="vcp-ch-line-imp" d="${smoothPath(impPts)}" stroke="url(#${uid}-imp)"/>`:"";
  const bridgeSvg=hasBridge?`<path class="vcp-ch-bridge" d="${smoothPath([nodes[1],nodes[2]])}"/>`:"";
  const waveSvg=wavePts.length>=2?`<path class="vcp-ch-line-wave-glow" d="${smoothPath(wavePts)}" stroke="url(#${uid}-wave)"/><path class="vcp-ch-line-wave" d="${smoothPath(wavePts)}" stroke="url(#${uid}-wave)"/>`:"";
  const legendItems=[hasImpulse?'<span><i class="lg-imp"></i>推进段</span>':"",'<span><i class="lg-wave"></i>收缩形态</span>',pivotPrice!=null&&pivotPrice>0?'<span><i class="lg-pivot"></i>Pivot</span>':""].filter(Boolean).join("");
  const distPivot=num(row?.pivot_distance),distMa20=num(row?.distance_ma20);
  const footItems=[
    ["现价",closePrice!=null?closePrice.toFixed(2):"—",""],
    ["Pivot",pivotPrice!=null&&pivotPrice>0?`${pivotPrice.toFixed(2)}${distPivot!=null?` (${distPivot>0?"+":""}${distPivot.toFixed(1)}%)`:""}`:"—","is-pivot"],
    ["距 MA20",distMa20!=null?`${distMa20>0?"+":""}${distMa20.toFixed(1)}%`:"—",""],
    ["支撑位",supportPrice!=null&&supportPrice>0?supportPrice.toFixed(2):"—",supportPrice!=null&&supportPrice>0?"is-support":"is-empty"],
    ["失效位",invalidPrice!=null&&invalidPrice>0?invalidPrice.toFixed(2):"—",invalidPrice!=null&&invalidPrice>0?"is-invalid":"is-empty"],
    ["跟踪天数",row?.days_tracked==null||row?.days_tracked===""?"—":`${esc(row.days_tracked)}日`,""],
  ];
  const footHtml=footItems.map(([k,v,c])=>`<div class="vcp-cf-item ${c}"><span>${k}</span><b>${esc(v)}</b></div>`).join("");
  return `<section class="vcp-chart-panel"><div class="vcp-chart-frame"><div class="vcp-chart-hud"><span class="vcp-chart-readout" data-default="悬停节点查看价量明细">悬停节点查看价量明细</span><div class="vcp-chart-legend">${legendItems}</div></div><svg class="vcp-chart-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(row.name||"")} VCP 推进与收缩形态示意图"><defs><linearGradient id="${uid}-imp" x1="0%" y1="0%" x2="100%" y2="0%"><stop offset="0%" stop-color="#22d3ee"/><stop offset="100%" stop-color="#60a5fa"/></linearGradient><linearGradient id="${uid}-wave" x1="0%" y1="0%" x2="100%" y2="0%"><stop offset="0%" stop-color="#60a5fa"/><stop offset="52%" stop-color="#a78bfa"/><stop offset="100%" stop-color="#e879f9"/></linearGradient><linearGradient id="${uid}-area" x1="0%" y1="0%" x2="0%" y2="100%"><stop offset="0%" stop-color="#8b5cf6" stop-opacity="0.18"/><stop offset="65%" stop-color="#38bdf8" stop-opacity="0.04"/><stop offset="100%" stop-color="#08090c" stop-opacity="0"/></linearGradient></defs>${bandHtml}${gridHtml}${refLinesHtml}${trendlineHtml}<path class="vcp-ch-area" d="${fullArea}" fill="url(#${uid}-area)"/>${impLegSvg}${bridgeSvg}${waveSvg}${impBadgeHtml}<line class="vcp-ch-xhair hidden" x1="0" y1="${padT}" x2="0" y2="${H-padB}"/><circle class="vcp-ch-xring hidden" cx="0" cy="0" r="6"/>${nodesHtml}${pillsHtml}${ticksHtml}</svg><div class="vcp-chart-foot">${footHtml}</div></div></section>`;
}
function bindVcpStructureChart(){
  const panel=$("vcp-detail")?.querySelector(".vcp-chart-panel");
  if(!panel)return;
  const readout=panel.querySelector(".vcp-chart-readout"),xhair=panel.querySelector(".vcp-ch-xhair"),ring=panel.querySelector(".vcp-ch-xring"),legend=panel.querySelector(".vcp-chart-legend");
  const fallback=readout?.dataset.default||"";
  panel.querySelectorAll(".vcp-ch-hit").forEach(hit=>{
    hit.onpointerenter=()=>{
      const x=hit.dataset.x,y=hit.dataset.y;
      if(xhair){xhair.setAttribute("x1",x);xhair.setAttribute("x2",x);xhair.classList.remove("hidden");}
      if(ring){ring.setAttribute("cx",x);ring.setAttribute("cy",y);ring.classList.remove("hidden");}
      if(readout){readout.textContent=hit.dataset.tip||fallback;readout.classList.add("is-active");}
      if(legend)legend.classList.add("is-dim");
    };
    hit.onpointerleave=()=>{
      xhair?.classList.add("hidden");ring?.classList.add("hidden");
      if(readout){readout.textContent=fallback;readout.classList.remove("is-active");}
      legend?.classList.remove("is-dim");
    };
  });
}
function vcpStructureScoreItems(row){
  const score=row.score_components||{},details=row.structure_score_details||{};
  const maxima=details.strategy_version==="model2_quant_score_v10"?{structure:40,volume:20,impulse:30,trend:5,position:5}:{};
  const items=[["阶段基础",score.structure,maxima.structure],["整理量能",score.volume,maxima.volume],
    ["推进成果",score.impulse,maxima.impulse],["趋势",score.trend,maxima.trend],["位置",score.position,maxima.position]];
  if(details.status==="COMPLETE"&&Array.isArray(details.extension_score_adjustments)&&details.terminal_micro?.status==="COMPLETE"){
    const reset=details.extension_score_adjustments.find(item=>item.type==="CONFIRMED_RESET_CONTRACTION");
    items.push(["确认型重置",reset?reset.trial_score:0,null,true],["末端承接",details.terminal_micro.score,null,true]);
  }else{
    items.push(["扩展收缩",score.contraction_extensions??row.contraction_extension_score,null,true]);
  }
  items.push(["优质收缩序列",score.contraction_quality,null,true]);
  return items
    .filter(([,value])=>value!=null&&value!==""&&Number.isFinite(Number(value)))
    .map(([label,value,maximum,bonus])=>`<div class="vcp-score-item${bonus?" score-extension":""}"><span>${label}</span><div class="vcp-score-value"><b>${vcpNumber(value,2)}</b>${maximum==null?"":`<small>满分 ${maximum}</small>`}</div></div>`).join("");
}
function vcpStructureScoreEvidence(row){
  const details=row.structure_score_details;
  if(!details||details.status!=="COMPLETE")return "";
  const notes=[],impulse=details.impulse||{},terminal=details.terminal_micro||{},quality=details.contraction_quality||{};
  const checkText=(checks,labels)=>labels.map(([key,label])=>`${label}${checks?.[key]===true?"满足":checks?.[key]===false?"未满足":"待确认"}`).join("、");
  const reasonText=value=>(value.reasons||[]).map(reason=>({NOT_ELIGIBLE:"当前结构不满足参与条件",DISABLED:"当前评分规则未启用",INSUFFICIENT_ROUNDS:"有效收缩不足两轮",INSUFFICIENT_TERMINAL_DAYS:"末段之后不足两日"}[reason]||reason)).join("、");
  if(impulse.status==="COMPLETE"){
    notes.push(`推进计分：价量质量 ${vcpNumber(impulse.quality,2)}/100，计分保留系数 ${vcpNumber(impulse.retention_coefficient==null?null:impulse.retention_coefficient*100,2)}%；贡献 ${vcpNumber(impulse.contribution,2)} 分。`);
  }else if(impulse.status==="NO_IMPULSE"){
    notes.push("推进成果：未识别到合格推进，贡献 0 分。");
  }
  if(terminal.status==="COMPLETE"){
    notes.push(`末端承接：${Object.keys(terminal.checks||{}).length?checkText(terminal.checks,[["support_held","前段低点守住"],["range_shrinking","振幅收窄"],["volume_decreasing","均量下降"],["low_stopped","最后两天低点不降低"],["close_stopped","最后两天收盘不降低"],["pivot_in_range","Pivot距离"]]):reasonText(terminal)}；${vcpNumber(terminal.score,2)} 分（计入扩展收缩）。`);
  }
  if(quality.status==="COMPLETE"){
    notes.push(`优质收缩序列：${Object.keys(quality.checks||{}).length?checkText(quality.checks,[["low_rising","首末低点抬升"],["drawdown_shrinking","回撤变浅"],["volume_decreasing","均量下降"]]):reasonText(quality)}；${vcpNumber(quality.score,2)} 分。`);
  }
  return notes.map(note=>`<p class="vcp-evidence">${esc(note)}</p>`).join("");
}
const VCP_CONTRACTION_META={STANDARD_CONTRACTION:{label:"标准段",tone:"standard"},CONFIRMED_RESET_CONTRACTION:{label:"确认型重置段",tone:"reset"},TERMINAL_MICRO_CONTRACTION:{label:"末端微收缩段",tone:"micro"}};
function vcpContractionNote(item){if(item.type==="CONFIRMED_RESET_CONTRACTION"){const volume=Number(item.confirm_volume_ratio),low=Number(item.confirm_low_ratio),parts=[item.confirm_start_date&&item.confirm_end_date?`由 ${item.confirm_start_date}—${item.confirm_end_date} 标准段确认`:"已由后续标准段确认"];if(Number.isFinite(volume))parts.push(`确认段量能降至 ${(volume*100).toFixed(0)}%`);if(Number.isFinite(low))parts.push(`低点抬高 ${((low-1)*100).toFixed(1)}%`);return parts.join(" · ");}if(item.type==="TERMINAL_MICRO_CONTRACTION"){const volume=Number(item.reference_volume_ratio),parts=[];if(Number.isFinite(volume))parts.push(`段均量为最近标准段的 ${(volume*100).toFixed(0)}%`);if(item.pivot_distance!=null)parts.push(`距 Pivot ${vcpNumber(item.pivot_distance,2)}%`);return parts.join(" · ")||"末端抛压进一步收敛";}return "正式计入标准收缩轮次与阶段判定";}
function priorBreakoutReasons(row){return Array.isArray(row?.prior_breakout_bonus_reasons)?row.prior_breakout_bonus_reasons.filter(Boolean):[];}
function vcpSpecialAnnotations(row){const tags=[],bonus=Number(row?.prior_breakout_bonus_score),extensions=Array.isArray(row?.contraction_extensions)?row.contraction_extensions:[],extensionTags=Array.isArray(row?.contraction_extension_tags)?row.contraction_extension_tags:[],extensionCount=extensions.length||extensionTags.length,extensionScore=Number(row?.contraction_extension_score)||0,reasons=priorBreakoutReasons(row),contextTag=row?.prior_breakout_context_tag||"";if(row?.prior_breakout_bonus_score!=null&&row.prior_breakout_bonus_score!==""&&Number.isFinite(bonus))tags.push(`<span class="vcp-special-pill special-bonus" title="${esc(reasons.join("；")||contextTag||"前序突破附加参考")}">附加分 +${vcpNumber(bonus,0)}</span>`);else if(contextTag)tags.push(`<span class="vcp-special-pill special-context" title="${esc(reasons.join("；")||contextTag)}">${esc(contextTag)}</span>`);if(extensionCount)tags.push(`<span class="vcp-special-pill special-extension" title="扩展收缩只增强结构质量，不计入标准收缩轮次">扩展收缩 ${extensionCount}段${extensionScore?` · +${vcpNumber(extensionScore,0)}`:""}</span>`);if(Number(row?.contraction_quality_score)>0)tags.push(`<span class="vcp-special-pill special-extension" title="低点抬升、回撤变浅、均量下降">优质收缩序列 +${vcpNumber(row.contraction_quality_score,0)}</span>`);return tags.length?`<div class="vcp-special-tags">${tags.join("")}</div>`:"<span class='muted'>—</span>";}
function vcpContractionRows(row){const standard=(Array.isArray(row.contractions)?row.contractions:[]).map(item=>({...item,type:"STANDARD_CONTRACTION"})),extensions=Array.isArray(row.contraction_extensions)?row.contraction_extensions:[],items=[...standard,...extensions].sort((a,b)=>String(a.start_date||"").localeCompare(String(b.start_date||""))||String(a.end_date||"").localeCompare(String(b.end_date||"")));if(!items.length)return "<tr><td colspan='7' class='muted'>暂无逐段收缩数据</td></tr>";let standardIndex=0,extensionIndex=0;return items.map(item=>{const meta=VCP_CONTRACTION_META[item.type]||{label:"扩展段",tone:"extension"},sequence=item.type==="STANDARD_CONTRACTION"?`标准第${++standardIndex}段`:`扩展第${++extensionIndex}段`,score=item.type==="STANDARD_CONTRACTION"?"":`<small class="vcp-segment-score">结构 +${vcpNumber(item.score,0)} 分</small>`;return `<tr class="vcp-contraction-row contraction-${meta.tone}"><td><div class="vcp-segment-kind"><span class="vcp-contraction-type type-${meta.tone}">${esc(meta.label)}</span><small>${sequence}</small>${score}</div></td><td>${esc(item.start_date||"—")}<br>${esc(item.end_date||"—")}</td><td>${vcpNumber(item.close_pullback_pct,2)}%</td><td>${item.duration_days==null?"—":`${esc(item.duration_days)}日`}</td><td>${vcpVolume(item.avg_volume)}</td><td>${item.recovery_pct==null?"—":`${vcpNumber(item.recovery_pct,2)}%`}</td><td class="vcp-segment-note">${esc(vcpContractionNote(item))}</td></tr>`;}).join("");}
const vcpSpecialAnnotationsBase=vcpSpecialAnnotations;
vcpSpecialAnnotations=function(row){
  const base=vcpSpecialAnnotationsBase(row),reset=row?.destructive_reset;
  if(!reset)return base;
  const label=row.destructive_reset_rebuild_ready?"深跌重置 · 已重建":"趋势重建中";
  const tone=row.destructive_reset_rebuild_ready?"ready":"pending";
  const title=`${reset.peak_date||"—"} 至 ${reset.low_date||"—"}，收盘回撤 ${vcpNumber(reset.close_drawdown_pct,2)}%`;
  const tag=`<span class="vcp-special-pill special-rebuild ${tone}" title="${esc(title)}">${label}</span>`;
  const existing=base.includes("vcp-special-tags")?base.replace(/^<div class="vcp-special-tags">|<\/div>$/g,""):"";
  return `<div class="vcp-special-tags">${tag}${existing}</div>`;
};
function vcpRebuildContractionRows(row){
  const items=Array.isArray(row?.rebuild_contractions)?row.rebuild_contractions:[];
  if(!items.length)return "<tr><td colspan='6' class='muted'>重置低点后尚无候选收缩</td></tr>";
  return items.map((item,index)=>`<tr><td>候选第${index+1}段</td><td>${esc(item.start_date||"—")}<br>${esc(item.end_date||"—")}</td><td>${vcpNumber(item.close_pullback_pct,2)}%</td><td>${item.duration_days==null?"—":`${esc(item.duration_days)}日`}</td><td>${vcpVolume(item.avg_volume)}</td><td>${esc(item.confirmation_status||"—")}</td></tr>`).join("");
}
function vcpRebuildCheck(label,passed,value){return `<div class="vcp-rebuild-check ${passed?"passed":"waiting"}"><span>${passed?"✓":"·"} ${esc(label)}</span><b>${esc(value)}</b></div>`;}
function vcpDestructiveResetPanel(row){
  const reset=row?.destructive_reset;
  if(!reset)return "";
  const checks=row.destructive_reset_rebuild_checks||{},ready=row.destructive_reset_rebuild_ready===true;
  const daysOk=Number(checks.days_after_low)>=Number(checks.min_days_after_low||5);
  return `<section class="vcp-rebuild-panel ${ready?"ready":"pending"}"><div class="vcp-rebuild-head"><div><span>短期深跌重置</span><b>${esc(reset.peak_date||"—")} → ${esc(reset.low_date||"—")}</b></div><span class="vcp-rebuild-state">${ready?"趋势已重建":"趋势重建中"}</span></div><div class="vcp-rebuild-event"><div><span>高点收盘</span><b>${vcpNumber(reset.peak_close,2)}</b></div><div><span>低点收盘</span><b>${vcpNumber(reset.low_close,2)}</b></div><div><span>收盘回撤</span><b>${vcpNumber(reset.close_drawdown_pct,2)}%</b></div><div><span>下跌历时</span><b>${esc(reset.decline_days)} 日</b></div></div><h5>趋势重建条件</h5><div class="vcp-rebuild-checks">${vcpRebuildCheck("低点后时间",daysOk,`${checks.days_after_low??"—"}/${checks.min_days_after_low??5} 日`)}${vcpRebuildCheck("连续站上 MA60",checks.consecutive_closes_above_ma60===true,`${checks.required_consecutive_closes_above_ma60??3} 日`)}${vcpRebuildCheck("MA20 ≥ MA60",checks.ma20_above_ma60===true,checks.ma20_above_ma60===true?"满足":"等待")}${vcpRebuildCheck("MA60 斜率 ≥ 0",checks.ma60_slope_ok===true,vcpNumber(checks.ma60_slope,4))}</div><h5>重置后的候选收缩</h5><p>候选段仅用于观察；全部重建条件满足后，才允许作为新的正式 VCP 收缩。</p><div class="vcp-detail-table"><table><thead><tr><th>候选段</th><th>时间</th><th>收盘回撤</th><th>持续</th><th>段均量</th><th>确认状态</th></tr></thead><tbody>${vcpRebuildContractionRows(row)}</tbody></table></div></section>`;
}
renderVcpDetail=function(row){if(!row){$("vcp-detail").innerHTML="<p class='muted'>请选择一只结构标的</p>";return;}const metric=(label,value,extra="",tip="")=>`<div class="vcp-metric${extra?` ${extra}`:""}"${tip?` title="${esc(tip)}"`:""}><span>${label}</span><b>${value}</b></div>`,riskValues=Array.isArray(row.structure_risk_flags)?row.structure_risk_flags:String(row.structure_risk_flags||"").split(";"),flags=[...new Set(riskValues.filter(Boolean))].map(signalRiskLabel),contractions=Array.isArray(row.contractions)?row.contractions:[],extensions=Array.isArray(row.contraction_extensions)?row.contraction_extensions:[],standardCount=Number.isFinite(Number(row.contraction_count))?Number(row.contraction_count):contractions.length,extensionCount=extensions.length,terminalCount=extensions.filter(item=>item?.type==="TERMINAL_MICRO_CONTRACTION").length,resetCount=extensions.filter(item=>item?.type==="CONFIRMED_RESET_CONTRACTION").length,roundSummary=`${standardCount}标准+${terminalCount}末端${resetCount?`+${resetCount}重置`:""}`,roundTip=`标准收缩 ${standardCount} 轮 · 末端微收缩 ${terminalCount} 段${resetCount?` · 确认型重置 ${resetCount} 段`:""}`,extensionScore=Number(row.contraction_extension_score)||0,score=row.score_components||{},conditions=Array.isArray(row.structure_conditions)?row.structure_conditions:[],misses=Array.isArray(row.structure_misses)?row.structure_misses:[],sector=row.sector||{},rawCf=sector.capital_flow||null,vcpRunDate=vcpContext?.meta?.run_date||"",cf=(rawCf&&(!rawCf.trade_date||!vcpRunDate||rawCf.trade_date===vcpRunDate))?rawCf:null,cfState=(cf&&(cf.base_ok===false||cf.flow_state==="QUALITY_FILTERED"))?"QUALITY_FILTERED":cf?.flow_state,cfOutflow=cf?.flow_direction==="OUTFLOW",sourceTone=["core","expansion","both","unknown"].includes(row.source_tone)?row.source_tone:"unknown",scoreItems=vcpStructureScoreItems(row),phaseHtml=sector.sector_phase?`${sectorPhaseTag(sector)} ${sectorHealthTag(sector)}`:sectorStateTag(sector.sector_state||"数据暂缺"),sectorBarHtml=row.sw_l2_name?(cf?`<section class="vcp-sector-card"><div class="vcp-sector-inline has-capital"><div class="vcp-sec-anchor"><span class="vcp-sec-label">所属板块</span><b>${esc(row.sw_l2_name)}</b></div><div class="vcp-sec-rows"><div class="vcp-sec-row"><div class="vcp-sector-tags"><span class="vcp-sec-sub-lbl">阶段</span>${phaseHtml}</div><div class="vcp-sec-cell"><span>20日排名</span><b>${sector.rank_20?`#${sector.rank_20}`:"—"}</b></div><div class="vcp-sec-cell" title="板块成分股20日中位涨跌幅 − 全A20日中位涨跌幅"><span>20日相对</span><b class="${cls(sector.relative_strength_20)}">${pct(sector.relative_strength_20)}</b></div></div><div class="vcp-sec-row is-capital"><div class="vcp-sector-tags"><span class="vcp-sec-sub-lbl">资金</span>${capitalState(cfState,"turnover")}${vcpSectorFlowHelpIcon(sector,cf)}${cf.concentrated?'<span class="capital-state tier-surge" title="Top1个股成交占比>45%，板块信号受单股影响较大">单股主导</span>':""}</div><div class="vcp-sec-cell" title="近5日全A成交占比相对前20日均值的变化幅度"><span>5日放量</span><b class="${cls(cf.share_lift_5v20)}">${capitalSignedPct(cf.share_lift_5v20)}</b></div><div class="vcp-sec-cell" title="${cfOutflow?`近5日中 ${cf.rel_neg_days_5d??0} 日相对承接弱于全A`:`近5日中 ${cf.rel_pos_days_5d??0} 日相对承接强于全A`}"><span class="sec-cap-metric">相对承接${relCmfHelpIcon("right",true)}</span><b class="${cls(cf.rel_cmf_5d)}">${capitalSignedNum(cf.rel_cmf_5d,2)} <small>(${cfOutflow?(cf.rel_neg_days_5d??0):(cf.rel_pos_days_5d??0)}/5日)</small></b></div></div></div></div></section>`:`<section class="vcp-sector-card"><div class="vcp-sector-inline"><div class="vcp-sec-left"><span class="vcp-sec-label">所属板块</span><b>${esc(row.sw_l2_name)}</b><div class="vcp-sector-tags">${phaseHtml}</div></div><div class="vcp-sec-right"><span>20日排名 <b>${sector.rank_20?`#${sector.rank_20}`:"—"}</b></span><i></i><span title="板块成分股20日中位涨跌幅 − 全A20日中位涨跌幅">20日相对强度 <b class="${cls(sector.relative_strength_20)}">${pct(sector.relative_strength_20)}</b></span></div></div></section>`):`<section class="vcp-sector-card"><div class="vcp-sector-inline"><span class="muted">申万二级分类暂缺</span></div></section>`;$("vcp-detail").innerHTML=`<div class="vcp-detail-head"><div class="vcp-detail-title"><h3>${esc(row.name)}</h3>${row.code?`<button type="button" class="detail-code-copy" data-copy-code="${esc(row.code)}" title="点击复制代码" aria-label="复制股票代码 ${esc(row.code)}"><span class="detail-code-text">${esc(row.code)}</span><span class="detail-code-icon" aria-hidden="true"><svg class="icon-copy" viewBox="0 0 16 16" fill="none"><rect x="5.2" y="5.2" width="8.3" height="8.3" rx="1.7" stroke="currentColor" stroke-width="1.35"/><path d="M3.6 10.6H3.3A1.5 1.5 0 0 1 1.8 9.1V3.3A1.5 1.5 0 0 1 3.3 1.8h5.8a1.5 1.5 0 0 1 1.5 1.5v.3" stroke="currentColor" stroke-width="1.35" stroke-linecap="round"/></svg><svg class="icon-check" viewBox="0 0 16 16" fill="none"><path d="M3.2 8.4 6.4 11.6 12.8 4.8" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg></span><span class="detail-code-status" aria-live="polite">已复制</span></button>`:""}</div><div class="signal-primary-tags">${vcpStatus(row.bloom_status)}<span class="signal-source-pill source-${sourceTone}">来源 · ${esc(row.source_label||"待确认")}</span></div></div><section class="vcp-core-deck"><div class="vcp-metrics">${metric("结构阶段",esc(row.model2_stage||"—"))}${metric("结构评分",vcpNumber(row.structure_score,0),"is-score")}${metric("收缩轮次",roundSummary,"",roundTip)}${metric("5/20量比",`${vcpNumber(row.volume_dry_up,2)}x`,"","5日均量 ÷ 20日均量（<0.80x 缩量，>1.00x 放量）")}</div></section>${sectorBarHtml}${vcpStructureChart(row)}${vcpImpulsePanel(row)}<section class="vcp-deck-card vcp-contractions-card"><div class="vcp-deck-head"><span class="vcp-deck-title">收缩与量能</span><span class="vcp-deck-sub">${esc(row.volume_pattern||"—")} · 5/20量比 ${vcpNumber(row.volume_dry_up,2)}x</span></div><div class="vcp-contraction-summary"><div class="summary-standard"><span>标准收缩</span><b>${standardCount} 轮</b><small>决定结构轮数与阶段</small></div><div class="summary-extension"><span>扩展收缩</span><b>${extensionCount} 轮</b><small>增强结构质量${extensionScore?` · +${vcpNumber(extensionScore,0)}分`:""}</small></div></div><div class="vcp-detail-table vcp-contraction-table"><table><thead><tr><th>段类型</th><th>时间</th><th>收盘回撤</th><th>持续天数</th><th>段均量</th><th>低点收复</th><th>量价说明</th></tr></thead><tbody>${vcpContractionRows(row)}</tbody></table></div><p class="vcp-deck-footnote">按时间排列 · 段均量为该段日均成交量，低点收复为低点后反弹幅度；扩展段不计入标准轮数</p></section><section class="vcp-deck-card vcp-score-card"><div class="vcp-deck-head"><span class="vcp-deck-title">结构评分依据</span><span class="vcp-deck-score">${vcpNumber(row.structure_score,0)} 分</span></div><div class="vcp-score-grid">${scoreItems}</div><div class="vcp-score-notes">${vcpStructureScoreEvidence(row)}<p class="vcp-evidence"><b>成立证据：</b>${esc(conditions.join("；")||"—")}</p><p class="vcp-evidence muted"><b>待改善：</b>${esc(misses.join("；")||"无")}</p></div></section><section class="vcp-deck-card vcp-watch-card"><div class="vcp-deck-head"><span class="vcp-deck-title">观察与风险</span></div><div class="vcp-watch-body"><p class="vcp-watch-main">${esc(row.watch_reason||"—")}</p>${row.next_watch_point?`<p class="vcp-watch-next">${esc(row.next_watch_point)}</p>`:""}${flags.length?`<div class="vcp-flags">${flags.map(flag=>`<span>${esc(flag)}</span>`).join("")}</div>`:""}${row.llm_insight?`<div class="vcp-llm-block"><span class="vcp-deck-title">Bloom 解读</span><p class="vcp-llm-insight">${esc(row.llm_insight)}</p></div>`:""}</div></section>`;};
const renderVcpDetailWithSummary = renderVcpDetail;
renderVcpDetail = function (row) {
  renderVcpDetailWithSummary(row);
  const detail = $("vcp-detail");
  if (row?.destructive_reset) {
    (detail.querySelector(".vcp-sector-card") || detail.querySelector(".vcp-core-deck"))?.insertAdjacentHTML("afterend",vcpDestructiveResetPanel(row));
    if(row.model2_stage==="TREND_REBUILD"){
      const tags=detail.querySelector(".signal-primary-tags");
      tags?.querySelector(".status-pill")?.remove();
      tags?.insertAdjacentHTML("afterbegin",'<span class="status-pill status-trend-rebuild">趋势重建中</span>');
    }
  }
  if (row?.tracking_scope === "POST_BREAKOUT") {
    const labels={POST_BREAKOUT_HOT:"突破后强势",POST_BREAKOUT_RETEST:"突破后回踩",POST_BREAKOUT_CONSOLIDATING:"突破后整理",POST_BREAKOUT_FAILED:"突破失败",POST_BREAKOUT_EXPIRED:"跟踪到期"};
    const tags=detail.querySelector(".signal-primary-tags");
    tags?.querySelector(".status-pill")?.remove();
    tags?.insertAdjacentHTML("afterbegin",`<span class="status-pill status-cooldown">${esc(labels[row.post_breakout_state]||row.post_breakout_state||"突破后跟踪")}</span>`);
    const metrics=detail.querySelector(".vcp-metrics");
    metrics?.insertAdjacentHTML("afterbegin",`<div class="vcp-metric"><span>突破日期</span><b>${esc(row.structure_breakout_date||"—")}</b></div><div class="vcp-metric"><span>突破后交易日</span><b>${row.breakout_days==null||row.breakout_days===""?"—":`${esc(row.breakout_days)} 日`}</b></div><div class="vcp-metric"><span>原 Pivot</span><b>${vcpNumber(row.structure_breakout_level||row.pivot_price,2)}</b></div>`);
    const currentScoreMetric=[...detail.querySelectorAll(".vcp-metric")].find(item=>item.querySelector("span")?.textContent==="结构评分");
    if(currentScoreMetric){currentScoreMetric.querySelector("span").textContent="突破时结构分";currentScoreMetric.querySelector("b").textContent=vcpNumber(row.structure_breakout_score,0);}
    const scoreGrid=detail.querySelector(".vcp-score-grid");
    scoreGrid?.previousElementSibling?.remove();
    scoreGrid?.remove();
    detail.querySelectorAll(".vcp-evidence").forEach(item=>item.remove());
    detail.querySelector(".vcp-score-card")?.remove();
  }
  detail.querySelector(".vcp-contraction-summary")?.remove();
  detail.querySelectorAll(".vcp-contraction-table tr").forEach((row) => row.lastElementChild?.remove());
  detail.querySelector(".vcp-contraction-table td[colspan]")?.setAttribute("colspan", "6");
  if (typeof document !== "undefined" && typeof bindVcpStructureChart === "function") bindVcpStructureChart();
};
const renderVcpBase = renderVcp;
function getVcpSortedRows(ctx) {
  if (!ctx) return [];
  if (!ctx._sortedCandidates) {
    ctx._sortedCandidates = [...(ctx.candidates || [])].sort((a, b) => {
      const left = vcpListScore(a), right = vcpListScore(b);
      return left === right ? 0 : right - left;
    });
    ctx._candidateByCode = new Map(ctx._sortedCandidates.map((row) => [row.code, row]));
  }
  return ctx._sortedCandidates;
}
function matchesVcpSearch(row, query) {
  const normalized = String(query || "").trim().toLowerCase();
  if (!normalized) return true;
  const tokens = normalized.split(/\s+/).filter(Boolean);
  const name = String(row?.name || "").toLowerCase();
  const compactName = name.replace(/\s+/g, "");
  const code = String(row?.code || "").toLowerCase();
  return tokens.every((token) => code.includes(token) || name.includes(token) || compactName.includes(token));
}
function syncVcpSearchUi() {
  const box = $("vcp-nav-search"), input = $("vcp-search-input"), clearBtn = $("vcp-search-clear");
  if (input && input.value !== vcpSearchQuery) input.value = vcpSearchQuery;
  const hasRaw = Boolean(input ? input.value : vcpSearchQuery);
  clearBtn?.classList.toggle("hidden", !hasRaw);
  box?.classList.toggle("has-value", Boolean(vcpSearchQuery.trim()));
}
function applyVcpSearch(value) {
  vcpSearchQuery = String(value ?? "");
  syncVcpSearchUi();
  if (activeModule === "vcp" && vcpContext) {
    const listScroll = $("vcp-list-scroll");
    if (listScroll) listScroll.scrollTop = 0;
    renderVcp();
  }
}
function initVcpSearch() {
  const input = $("vcp-search-input"), clearBtn = $("vcp-search-clear");
  if (!input) return;
  input.addEventListener("compositionstart", () => { vcpSearchComposing = true; });
  input.addEventListener("compositionend", () => {
    vcpSearchComposing = false;
    applyVcpSearch(input.value);
  });
  input.addEventListener("input", () => {
    clearBtn?.classList.toggle("hidden", !input.value);
    if (!vcpSearchComposing) applyVcpSearch(input.value);
  });
  input.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") {
      if (input.value) {
        ev.stopPropagation();
        input.value = "";
        applyVcpSearch("");
      } else {
        input.blur();
      }
    }
  });
  if (clearBtn) {
    clearBtn.onclick = () => {
      input.value = "";
      applyVcpSearch("");
      input.focus();
    };
  }
  syncVcpSearchUi();
}
renderVcp = function () {
  const summary=vcpContext.summary||{},rows=getVcpSortedRows(vcpContext),status=summary.status_dist||{};
  const filters=[["PRE_BREAKOUT_ALL","全部"],["PRE_BREAKOUT_FOCUS","突破前跟踪"],["EARLY","早期"],["FORMING","形成中"],["MATURE","成熟"],["TRIGGERED","已触发"],["POST_BREAKOUT","突破后跟踪"],["TREND_REBUILD","趋势重建"],["RISK_BLOCKED","风险阻断"]];
  const tabFiltered=vcpFilter==="PRE_BREAKOUT_FOCUS"?rows.filter(row=>row.tracking_scope!=="POST_BREAKOUT"&&row.pre_breakout_focus===true):vcpFilter==="PRE_BREAKOUT_ALL"?rows.filter(row=>row.tracking_scope!=="POST_BREAKOUT"):vcpFilter==="TREND_REBUILD"?rows.filter(row=>row.tracking_scope!=="POST_BREAKOUT"&&row.model2_stage==="TREND_REBUILD"):vcpFilter==="POST_BREAKOUT"?rows.filter(row=>row.tracking_scope==="POST_BREAKOUT"):rows.filter(row=>row.tracking_scope!=="POST_BREAKOUT"&&row.bloom_status===vcpFilter);
  const query=vcpSearchQuery.trim();
  const filtered=query?tabFiltered.filter(row=>matchesVcpSearch(row,query)):tabFiltered;
  const postLabels={POST_BREAKOUT_HOT:{label:"强势",tone:"hot"},POST_BREAKOUT_RETEST:{label:"回踩",tone:"retest"},POST_BREAKOUT_CONSOLIDATING:{label:"整理",tone:"consolidating"},POST_BREAKOUT_FAILED:{label:"失败",tone:"failed"},POST_BREAKOUT_EXPIRED:{label:"到期",tone:"expired"}};
  const kpis=[["突破前跟踪",summary.pre_breakout_focus_total||0,"is-focus"],["突破前全部",summary.pre_breakout_total||0,""],["趋势重建",summary.trend_rebuild_total||0,""],["突破后跟踪",summary.post_breakout_total||0,""],["结构成熟",status.MATURE||0,""],["形成中",status.FORMING||0,""]];
  $("vcp-summary").innerHTML=kpis.map(([k,v,clsName])=>`<div class="${clsName}${Number(v)===0?" is-zero":""}"><span>${k}</span><b>${v}</b></div>`).join("");
  const filtersEl=$("vcp-filters");
  filtersEl.innerHTML=filters.map(([key,label])=>`<button class="${key===vcpFilter?"active":""}" data-filter="${key}">${label}</button>`).join("");
  filtersEl.onclick=(ev)=>{const button=ev.target.closest("button[data-filter]");if(!button||button.dataset.filter===vcpFilter)return;vcpFilter=button.dataset.filter;const listScroll=$("vcp-list-scroll");if(listScroll)listScroll.scrollTop=0;renderVcp();};
  const scopeTotal=vcpFilter==="POST_BREAKOUT"?(summary.post_breakout_total||0):vcpFilter==="TREND_REBUILD"?(summary.trend_rebuild_total||0):(summary.pre_breakout_total||0);
  $("vcp-filter-note").innerHTML=query?`匹配 <b>${filtered.length}</b> / 当前组 ${tabFiltered.length} 只`:`<b>${filtered.length}</b> / ${scopeTotal} 只`;
  const prevSelectedCode=vcpSelectedCode;
  if(!filtered.some(row=>row.code===vcpSelectedCode))vcpSelectedCode=filtered[0]?.code;
  const stageClass=(stage)=>{const s=String(stage||"").toUpperCase();return s.includes("TIGHT")?"stage-tight":s.includes("FORMING")?"stage-forming":s.includes("REBUILD")?"stage-rebuild":"stage-early";};
  const emptyListText=query?`当前分组未匹配到“${esc(query)}”`:"该跟踪范围暂无标的";
  const tableEl=$("vcp-table");
  tableEl.innerHTML=`<thead><tr><th class="vcp-col-symbol">标的</th><th class="vcp-col-stage">${vcpFilter==="POST_BREAKOUT"?"突破后状态":"结构"}</th><th class="vcp-col-status">生命周期</th><th class="vcp-col-sector">${vcpFilter==="POST_BREAKOUT"?"突破后日数":"板块"}</th><th class="vcp-col-score">${vcpFilter==="POST_BREAKOUT"?"突破时结构分":"结构分"}</th></tr></thead><tbody>${filtered.map(row=>{const post=postLabels[row.post_breakout_state];const rawScore=Number(row.tracking_scope==="POST_BREAKOUT"?row.structure_breakout_score:row.structure_score);const scoreCls=Number.isFinite(rawScore)?(rawScore>=75?"is-high":rawScore>=65?"is-mid":""):"";return `<tr class="vcp-table-row ${row.code===vcpSelectedCode?"selected":""}" data-code="${esc(row.code)}"><td class="vcp-col-symbol"><div class="vcp-symbol"><b>${esc(row.name)}</b><span class="vcp-list-note">${esc(row.code)}</span></div></td><td class="vcp-col-stage">${row.tracking_scope==="POST_BREAKOUT"?`<span class="post-breakout-pill post-${esc(post?.tone||"unknown")}">${esc(post?.label||row.post_breakout_state||"—")}</span>`:`<span class="vcp-stage-tag ${stageClass(row.model2_stage)}">${esc(row.model2_stage||"—")}</span>`}</td><td class="vcp-col-status">${row.tracking_scope==="POST_BREAKOUT"?esc(row.structure_breakout_date||"—"):vcpStatus(row.bloom_status)}</td><td class="vcp-col-sector">${row.tracking_scope==="POST_BREAKOUT"?(row.breakout_days==null||row.breakout_days===""?"—":`${esc(row.breakout_days)} 日`):esc(row.sw_l2_name||"—")}</td><td class="vcp-col-score ${scoreCls}">${vcpNumber(row.tracking_scope==="POST_BREAKOUT"?row.structure_breakout_score:row.structure_score,0)}</td></tr>`;}).join("")||`<tr><td colspan='5' class='muted'>${emptyListText}</td></tr>`}</tbody>`;
  tableEl.onclick=(ev)=>{
    const tr=ev.target.closest("tbody tr[data-code]");
    if(!tr||tr.dataset.code===vcpSelectedCode)return;
    tableEl.querySelector("tbody tr.selected")?.classList.remove("selected");
    tr.classList.add("selected");
    vcpSelectedCode=tr.dataset.code;
    const detailEl=$("vcp-detail");
    if(detailEl)detailEl.scrollTop=0;
    renderVcpDetail(vcpContext._candidateByCode?.get(vcpSelectedCode));
  };
  const vcpDetailEl=$("vcp-detail");
  if(vcpDetailEl&&prevSelectedCode!==vcpSelectedCode)vcpDetailEl.scrollTop=0;
  const selectedRow=filtered.length?vcpContext._candidateByCode?.get(vcpSelectedCode):null;
  if(!selectedRow&&query){
    if(vcpDetailEl)vcpDetailEl.innerHTML=`<p class="muted">当前分组中未匹配到“${esc(query)}”，可清空筛选或切换上方分组。</p>`;
  }else{
    renderVcpDetail(selectedRow);
  }
  $("vcp-meta").textContent = "";
};

// Published snapshots keep their original figures and state. Only migrate superseded captions.
const LEGACY_MARKET_COPY = new Map([
  ["趋势与广度偏弱，不开放可执行信号。", "广度偏弱或波动与轮动同时偏高。关注局部强势能否在回压后保住。"],
  ["趋势未修复且没有可确认的局部强势结构，不开放可执行信号。", "大盘缺乏一致方向。观察反弹后低点能否抬高，强势能否扩散。"],
  ["六个宽基分别计算 ATR14、10 日实现波动率、10 日振幅的历史分位；每个宽基取三项均值，全体取中位数。", "各宽基取 ATR14 占收盘价比例、10 日实现波动率和 10 日振幅的历史分位均值，再取六个宽基的中位数。"],
  ["按行业、概念、风格、指数成分分别比较当日与前一日 Top10 的重合度；以 1 减去平均重合度后换算为分数。", "分类型比较今日与上个交易日的 20 日相对强度前十名，按平均更替比例打分。缺少可比较的历史时取 50 分。"]
]);

const SCORE_READING = {
  "趋势分": "宽基走强时，回撤后能否守住前一轮推进成果？若只靠少数指数反弹，还需对照市场广度。",
  "广度分": "指数回升时，站回均线的个股是否也在增加？若改善只集中在少数方向，分开评估局部机会和全市场持续性。",
  "波动风险分": "波动大时，同样的仓位会承受更大起伏。先按结构辨认失效位置，再用仓位调节风险，避免机械收紧退出线。",
  "轮动分": "更替快时，看领涨板块次日能否留住涨幅。更替慢也可能是弱市抱团，还要核对相对强度与板块内的上涨覆盖。"
};

function telemetryScoreHelpIcon(rule,label,align="left"){
  if(!rule)return "";
  return `<span class="metric-help-wrap align-${align} open-down" tabindex="0" aria-label="${esc(label)}口径说明"><span class="metric-help-icon" aria-hidden="true">?</span><span class="metric-help-pop" role="tooltip"><strong class="mh-title">${esc(label)}（${esc(rule.name||"")}）</strong>
    <em class="mh-desc">${esc(rule.direction)} ${esc(LEGACY_MARKET_COPY.get(rule.rule) ?? rule.rule)}</em>
    ${SCORE_READING[rule.name] ? `<em class="mh-focus">${esc(SCORE_READING[rule.name])}</em>` : ""}</span></span>`;
}
// Interpret the published overlay without reclassifying historical dates.
function liquidityReading(label) {
  switch (label) {
    case "缩量弱势": case "缩量偏弱":
      return "成交收缩既可能是抛压减轻，也可能是买盘退缩。先看回落能否守住前低，再看反弹能否收复失地、带动更多个股跟上。";
    case "缩量修复": case "缩量偏强":
      return "成交收缩下已有改善。观察下一次回压能否守住抬高的低点，再上试时能否越过前高附近的供给并站稳。";
    case "放量扩散": case "放量偏强":
      return "成交活跃且表现偏强。若放量后涨幅很快回吐，仍要考虑上方卖压。看随后回落能否保住推进成果。";
    case "放量承压": case "放量偏弱":
      return "成交放大但市场承压。观察再度下探时跌幅能否收窄、收盘能否明显回升，区分持续抛售和承接增强。";
    case "常量扩散": case "常量偏强":
      return "成交平稳，市场表现偏强。观察更多个股能否站稳均线，领涨方向回落时能否守住前一轮涨幅。";
    case "常量承压": case "常量偏弱":
      return "成交平稳，市场仍偏弱。看领涨方向能否守住支撑，反弹能否从少数个股扩散到板块。";
    case "缩量分化": case "常量分化": case "放量分化":
      return "涨跌双方尚未形成明显优势。对照板块内上涨覆盖与个股回压后的收盘位置，辨认局部强势能否延续。";
    default: return "";
  }
}

function liquidityHelpIcon(liquidity, stateLabel){
  if(!liquidity||!liquidity.overlay_label)return "";
  const metrics=(liquidity.metrics||[]).map((v)=>`<span class="liq-pop-kv"><small>${esc(v.label)}</small><b>${esc(v.value)}</b></span>`).join("");
  const reading = liquidity.available === false ? "" : liquidityReading(liquidity.overlay_label);
  const pills=[stateLabel,liquidity.breadth_label].filter(Boolean).map((v)=>`<span class="liq-pop-pill">${esc(v)}</span>`).join("");
  const basis = reading
    ? "比较全 A 近 5 日与近 20 日的日均成交额，再看广度。广度中性时，用上涨股成交额占比区分强弱。"
    : liquidity.summary || "当日量能数据不足，暂不能判断。";
  return `<span class="metric-help-wrap align-left open-down liquidity-help-wrap" tabindex="0" aria-label="市场量能说明"><span class="metric-help-icon" aria-hidden="true">?</span><span class="metric-help-pop liquidity-help-pop${liquidity.high_concentration?" is-concentrated":""}" role="tooltip"><span class="liq-pop-head"><strong class="mh-title">市场量能 · ${esc(liquidity.overlay_label)}</strong><span class="liq-pop-pills">${pills}</span></span><em class="mh-desc">${esc(basis)}</em>${metrics?`<span class="liq-pop-grid">${metrics}</span>`:""}
    ${reading ? `<em class="mh-focus">${esc(reading)}</em>` : ""}
    <em class="mh-scale">${liquidity.high_concentration ? "成交较集中，留意上涨覆盖。" : ""}量能不参与状态确认。</em></span></span>`;
}
function renderStateRules() {
  const e = context.market_state_explainer, slot = $("state-rules-slot");
  if (!slot) return;
  if (!e) { slot.innerHTML = ""; return; }
  const matched = (e.current?.matched || []).filter(Boolean);
  const matchedHtml = matched.length
    ? `<p class="sr-pop-matched"><span>当前命中</span>${esc(matched.join("；"))}</p>`
    : "";
  const statesHtml = (e.states || []).map((v) =>
    `<tr class="${v.active ? "is-active" : ""}"><td><span class="sr-state-name">${esc(v.name)}${v.active ? '<em class="sr-now">当前</em>' : ""}</span></td><td>${esc(v.rule)}</td><td class="sr-col-confirm">${esc(v.confirm)}</td><td>${esc(LEGACY_MARKET_COPY.get(v.meaning) ?? v.meaning)}</td></tr>`
  ).join("");
  slot.innerHTML = `
    <div class="state-rules-trigger" tabindex="0" aria-label="查看市场状态判定规则">
      <span class="sr-trigger-btn" aria-hidden="true">
        <svg class="sr-trigger-icon" viewBox="0 0 16 16" fill="none"><circle cx="8" cy="8" r="6.2" stroke="currentColor" stroke-width="1.3"/><path d="M8 7.3v3.5M8 5.1h.01" stroke="currentColor" stroke-width="1.45" stroke-linecap="round"/></svg>
      </span>
      <div class="state-rules-pop" role="tooltip">
        <div class="sr-pop-head">
          <div class="sr-pop-title"><strong>市场状态判定规则</strong><span class="sr-pop-badge">当前 · ${esc(e.current?.label || "—")}</span></div>
          ${matchedHtml}
          <p class="sr-pop-matched">环境影响风险预算和持续性预期。信号窗口独立判断，参与前仍需核对板块资格、个股承接与上方供给。</p>
        </div>
        <table class="sr-pop-table">
          <thead><tr><th>状态</th><th>触发规则</th><th>确认</th><th>含义</th></tr></thead>
          <tbody>${statesHtml}</tbody>
        </table>
      </div>
    </div>`;
}
function renderState() {
  const s = context.market_state || {}, a = context.breadth?.all_a || {}, liquidity = context.market_liquidity || context.market_state_explainer?.liquidity;
  const explainer = context.market_state_explainer || {};
  const panel = $("state-panel");
  const labelToRegime = { "防御期": "DEFENSIVE", "弱势震荡": "CONSOLIDATING", "修复期": "RECOVERY_WATCH", "结构行情": "SELECTIVE", "趋势扩散": "OFFENSIVE" };
  const regimeKey = String(s.confirmed_state || labelToRegime[s.label] || s.raw_label || "DEFENSIVE").toUpperCase();
  if (panel) panel.dataset.regime = regimeKey;
  $("market-state").textContent = s.label || "—";
  $("state-duration").textContent = `持续 ${s.duration_days ?? "—"} 交易日${s.structure_tag ? ` · ${s.structure_tag}` : ""}`;
  const liquidityMeta = explainer.liquidity || liquidity;
  const liquidityTag = liquidityMeta?.overlay_label ? `<span class="liquidity-tag-wrap"><span class="tag liquidity-tag">量能 · ${esc(liquidityMeta.overlay_label)}</span>${liquidityHelpIcon(liquidityMeta, s.label)}</span>` : "";
  const oppTag = s.local_opportunity ? `<span class="tag opp-tag" title="存在跨层级强势板块或题材：${esc(s.strong_industry_count ?? 0)}行业 / ${esc(s.strong_concept_count ?? 0)}题材">局部机会 ${esc(s.strong_industry_count ?? 0)}/${esc(s.strong_concept_count ?? 0)}</span>` : "";
  $("risk-tags").innerHTML = liquidityTag + (s.risk_tags || []).map((v) => `<span class="tag">${esc(v)}</span>`).join("") + oppTag;
  $("state-analysis").textContent = (s.analysis || "—").replace("当前按弱势震荡管理，不开放可执行信号。", "当前处于弱势震荡，局部反弹的持续性仍需验证。");
  const transition = $("state-transition");
  if (s.transition) {
    const m = String(s.transition).match(/^潜在变化[：:]\s*(.+?)信号[，,]\s*第\s*(\d+\/\d+)\s*个确认日$/);
    transition.textContent = m ? `潜在变化 · ${m[1]} ${m[2]}日` : String(s.transition);
    transition.title = String(s.transition);
    transition.classList.remove("hidden");
  } else {
    transition.textContent = "";
    transition.removeAttribute("title");
    transition.classList.add("hidden");
  }
  $("data-status").textContent = `数据更新至 ${context.meta.run_date} · 全A覆盖 ${a.valid_count}/${a.universe_size} (${pct((a.coverage_ratio || 0) * 100)})`;

  // 5-stage Market Regime Spectrum Rail (minimal, self-explanatory)
  const spectrumEl = $("state-spectrum");
  if (spectrumEl) {
    const order = ["防御期", "弱势震荡", "修复期", "结构行情", "趋势扩散"];
    const activeName = s.label || "";
    const stateList = order.map((name) => ({ name, active: name === activeName }));
    spectrumEl.innerHTML = `<div class="spectrum-track">${stateList.map((st, idx) => `<div class="spectrum-step ${st.active ? "is-active" : ""}" data-step="${idx}"><i></i><span>${esc(st.name)}</span></div>`).join("")}</div>`;
  }

  // Full-A Breadth Energy Bar fused with center Median Return
  const breadthEl = $("state-breadth");
  if (breadthEl && a.valid_count) {
    const total = Math.max(1, Number(a.valid_count));
    const up = Number(a.advance_count || 0), down = Number(a.decline_count || 0), flat = Number(a.flat_count || 0);
    const upPct = (up / total * 100).toFixed(1), downPct = (down / total * 100).toFixed(1), flatPct = Math.max(0, 100 - Number(upPct) - Number(downPct)).toFixed(1);
    const med = a.median_return_1;
    const medTxt = med == null ? "—" : `${med > 0 ? "+" : ""}${Number(med).toFixed(2)}%`;
    breadthEl.innerHTML = `<div class="breadth-bar" title="全A 涨 ${up} · 平 ${flat} · 跌 ${down}" role="img" aria-label="上涨${up}家，平盘${flat}家，下跌${down}家"><span class="bar-up" style="width:${upPct}%"></span><span class="bar-flat" style="width:${flatPct}%"></span><span class="bar-down" style="width:${downPct}%"></span></div><div class="breadth-counts"><span class="c-up">涨 <b>${up.toLocaleString("zh-CN")}</b> <small>${upPct}%</small></span><span class="c-median" title="平盘 ${flat} 家">个股中位 <b class="${cls(med)}">${medTxt}</b></span><span class="c-down">跌 <b>${down.toLocaleString("zh-CN")}</b> <small>${downPct}%</small></span></div>`;
  } else if (breadthEl) {
    breadthEl.innerHTML = "";
  }

  // 4-Axis Quant Telemetry Gauges (from explainer.current.metrics)
  const telemetryEl = $("state-telemetry");
  const metricsList = explainer.current?.metrics || [];
  const scoreRuleMap = new Map((explainer.score_rules || []).map((r) => [r.name, r]));
  if (telemetryEl && metricsList.length) {
    const scoreDefs = [
      { key: "趋势分", label: "趋势动能", tone: "blue", align: "left" },
      { key: "广度分", label: "市场广度", tone: "teal", align: "left" },
      { key: "波动风险分", label: "波动风险", tone: "warn", invert: true, align: "right" },
      { key: "轮动分", label: "板块轮动", tone: "violet", align: "right" },
    ];
    const scoreCards = scoreDefs.map((def) => {
      const hit = metricsList.find((m) => m.label === def.key);
      const raw = Number(hit?.value);
      const valid = Number.isFinite(raw);
      const clamped = valid ? Math.max(0, Math.min(100, raw)) : 0;
      const toneClass = def.invert && raw >= 75 ? "tone-danger" : `tone-${def.tone}`;
      const helpHtml = telemetryScoreHelpIcon(scoreRuleMap.get(def.key), def.label, def.align);
      return `<div class="telemetry-card ${toneClass}"><div class="telemetry-top"><span class="telemetry-lbl">${def.label}${helpHtml}</span><b>${valid ? raw.toFixed(1) : "—"}</b></div><div class="telemetry-meter"><i style="width:${clamped}%"></i></div></div>`;
    }).join("");
    telemetryEl.innerHTML = scoreCards;
  } else if (telemetryEl) {
    telemetryEl.innerHTML = "";
  }

  // Single-Line Inline Telemetry Ticker
  const microEl = $("state-micro-kpis");
  if (microEl) {
    const idxMa20 = metricsList.find((m) => m.label === "站上 MA20 宽基")?.value;
    const items = [
      idxMa20 != null ? ["宽基>MA20", String(idxMa20), "站上20日均线的宽基指数数量"] : null,
      a.above_ma20_ratio != null ? ["全A>MA20", pct(a.above_ma20_ratio, 1), "全A站上20日均线个股占比"] : null,
      a.above_ma60_ratio != null ? ["全A>MA60", pct(a.above_ma60_ratio, 1), "全A站上60日均线个股占比"] : null,
      liquidity?.turnover_ratio_5_20 != null ? ["5/20量比", `${Number(liquidity.turnover_ratio_5_20).toFixed(2)}x`, "近5日均成交额 ÷ 近20日均成交额"] : null,
      liquidity?.up_amount_share != null ? ["上涨额占比", pct(liquidity.up_amount_share, 1), "上涨个股成交额占全A总成交额比例"] : null,
    ].filter(Boolean);
    microEl.innerHTML = items.map(([k, v, tip]) => `<span title="${esc(tip)}"><small>${k}</small><b>${esc(v)}</b></span>`).join("");
  }

  renderStateRules();
}
function renderDailyMainline() {
  const m = context.daily_mainline || {}, panel = $("daily-mainline");
  if (!m.name) { panel.innerHTML = "<p class='muted'>该交易日尚未生成今日盘面主线</p>"; return; }
  const candidateView = m.selection_basis === "market_candidates" || m.status !== "clear";
  const statusLabel = { clear: "盘面共振", unclear: "事件主线待确认", degraded: "降级结果" }[m.status] || "待确认";
  const rawBlocks = m.strong_blocks || [], rawStocks = m.strong_stocks || [];
  const avgBreadth = rawBlocks.length ? rawBlocks.reduce((acc, b) => acc + Number(b.up_breadth || 0), 0) / rawBlocks.length : null;
  const resonanceSummary = rawBlocks.length
    ? `<span class="ml-head-meta">${rawBlocks.length} ${candidateView ? "候选板块" : "板块共振"}${avgBreadth != null ? ` · 均上涨占比 <b>${pct(avgBreadth, 1)}</b>` : ""}</span>`
    : "";

  const blocks = rawBlocks.map((v, i) => {
    const breadthVal = Math.max(0, Math.min(100, Number(v.up_breadth || 0)));
    const tip = `${LABELS[v.block_type] || v.block_type}${v.daily_strong_density != null ? ` · 强势密度 ${pct(v.daily_strong_density, 0)}` : ""}`;
    return `<div class="ml-block-row" title="${esc(tip)}"><div class="ml-block-main"><span class="ml-rank">${String(i + 1).padStart(2, "0")}</span><b>${esc(v.block_name)}</b><span class="ml-block-stats">上涨占比 ${pct(v.up_breadth, 1)} · 量能活跃 ${v.volume_activity == null ? "—" : `${Number(v.volume_activity).toFixed(2)}x`}</span><span class="ml-rs ${cls(v.relative_strength_1)}">${v.relative_strength_1 > 0 ? "+" : ""}${pct(v.relative_strength_1)}</span></div><div class="ml-breadth-bar"><i style="width:${breadthVal}%"></i></div></div>`;
  }).join("");

  const stocks = rawStocks.map((v) => {
    const ret = Number(v.return_1);
    const isLimit = Number.isFinite(ret) && ret >= 9.8;
    const links = (v.selected_block_names || []).join(" / ") || "—";
    const metrics = [`RPS1 ${Number(v.rps1_market).toFixed(0)}`, v.volume_ratio_20 != null ? `20日量比 ${Number(v.volume_ratio_20).toFixed(2)}x` : ""].filter(Boolean).join(" · ");
    return `<div class="ml-stock-card ${isLimit ? "is-limit" : ""}"><div class="ml-stock-top"><div class="ml-stock-id"><b>${esc(v.name)}</b><small>${esc(v.code)}</small></div><span class="ml-stock-ret ${cls(ret)}">${ret > 0 ? "+" : ""}${pct(ret)}</span></div><div class="ml-stock-foot"><span class="ml-stock-concepts" title="${esc(links)}">${esc(links)}</span><span class="ml-stock-metrics">${esc(metrics)}</span></div></div>`;
  }).join("");

  const evidence = (m.evidence || []).map((v) => `<li><span class="ml-ev-date">${esc(v.date)}</span><span class="ml-ev-source">${esc(v.source || "来源待核")}</span><span class="ml-ev-title">${esc(v.title)}</span></li>`).join("");

  panel.dataset.status = m.status || "degraded";
  panel.innerHTML = `<div class="mainline-head"><div class="ml-title-wrap"><p class="section-label ml-live-eyebrow">DAILY MAINLINE</p><h2>${esc(m.name)}</h2></div><div class="ml-head-right">${resonanceSummary}<span class="mainline-status status-${esc(m.status || "degraded")}"><i></i>${statusLabel}</span></div></div><div class="mainline-story"><div class="ml-catalyst"><p class="detail-heading">${candidateView ? "催化待核验" : "核心事件"}</p><p>${esc(m.core_event || "—")}</p></div><div class="ml-narrative"><p class="detail-heading">叙事逻辑</p><p>${esc(m.narrative_logic || "—")}</p></div></div><div class="mainline-evidence-grid"><section><div class="ml-col-head"><p class="detail-heading">${candidateView ? "行情强势候选" : "主线强势板块"}</p><span>相对强度与上涨覆盖</span></div><div class="ml-block-list">${blocks || "<p class='muted'>暂无符合门槛的行情候选</p>"}</div></section><section><div class="ml-col-head"><p class="detail-heading">${candidateView ? "候选代表股" : "主线强势个股"}</p><span>核心涨跌幅与归属概念</span></div><div class="ml-stock-grid">${stocks || "<p class='muted'>暂无通过校验的核心个股</p>"}</div></section></div>${evidence ? `<div class="mainline-news"><p class="detail-heading">${candidateView ? "参考资讯" : "催化依据"}</p><ul>${evidence}</ul></div>` : ""}${m.reason ? `<p class="detail-meta">降级原因：${esc(m.reason)}</p>` : ""}`;
}
function indexTrendState(v) {
  const state = v.above_ma20 && v.above_ma60 ? "up" : v.above_ma60 ? "pullback" : "down";
  const label = { up: "上行", pullback: "回调", down: "弱势" }[state];
  return { state, label };
}
function indexDrawdownMeta(v) {
  const value = Number(v.distance_high60_pct);
  if (!Number.isFinite(value)) return { level: "normal", label: "—", valueText: "—", pctFill: 0 };
  const pctFill = Math.max(6, Math.min(100, 100 + value * 2.5));
  if (value >= -0.005) return { level: "high", label: "60日新高", valueText: "0.00%", pctFill: 100 };
  if (value >= -5) return { level: "shallow", label: "浅回撤", valueText: `${value.toFixed(2)}%`, pctFill };
  if (value >= -15) return { level: "medium", label: "中度回撤", valueText: `${value.toFixed(2)}%`, pctFill };
  return { level: "deep", label: "深度回撤", valueText: `${value.toFixed(2)}%`, pctFill };
}
function indexVolumeMeta(v) {
  const value = Number(v.volume_ratio_5_20 ?? v.volume_ratio_20);
  if (!Number.isFinite(value)) return { level: "normal", label: "—", valueText: "—", pctFill: 0 };
  const level = value >= 1.15 ? "active" : value >= 0.9 ? "normal" : "contract";
  const label = { active: "放量活跃", normal: "量能常态", contract: "成交收缩" }[level];
  const pctFill = Math.max(8, Math.min(100, (value / 1.6) * 100));
  return { level, label, valueText: `${value.toFixed(2)}x`, pctFill };
}
function indexShortTrendMeta(v) {
  const slope = Number(v.ma20_slope_5);
  const valid = Number.isFinite(slope);
  const slopeTxt = valid ? `${slope > 0 ? "+" : ""}${slope.toFixed(2)}%` : "—";
  const mag = valid ? Math.min(50, Math.abs(slope) / 2.5 * 50) : 0;
  const barStyle = valid && slope >= 0
    ? `left:50%;width:${Math.max(4, mag).toFixed(1)}%`
    : `left:${(50 - Math.max(4, mag)).toFixed(1)}%;width:${Math.max(4, mag).toFixed(1)}%`;
  if (valid && slope >= 0.2) return { level: "up", label: "↗ 短期上行", slopeTxt, barStyle };
  if (valid && slope <= -0.2) return { level: "down", label: "↘ 短期下行", slopeTxt, barStyle };
  return { level: "flat", label: "→ 短期走平", slopeTxt, barStyle: "left:47%;width:6%" };
}
function indexVolatilityMeta(v) {
  const score = Number(v.volatility_score);
  const atr = Number(v.atr14_pct);
  const level = score >= 75 ? "high" : score >= 40 ? "medium" : "low";
  const label = { high: "高波动", medium: "中波动", low: "低波动" }[level];
  const atrTxt = Number.isFinite(atr) ? `${atr.toFixed(2)}%` : "—";
  const scoreTip = Number.isFinite(score) ? `14日平均波动 · 波动风险分 ${score.toFixed(0)}` : "14日平均波动";
  const pctFill = Number.isFinite(score) ? Math.max(6, Math.min(100, score)) : 0;
  return { level, label, atrTxt, scoreTip, pctFill };
}
const IDX_SPARK_GEOM = { width: 320, height: 74, padL: 8, padR: 8, padT: 19, padB: 19 };
function fmtIdxNodePts(val) {
  if (!Number.isFinite(val)) return "";
  return Math.round(val).toLocaleString("en-US");
}
function findIndexKeyNodes(data) {
  let hiIdx = 0, loIdx = 0;
  for (let i = 1; i < data.length; i++) {
    if (Number.isFinite(data[i].close) && data[i].close > data[hiIdx].close) hiIdx = i;
    if (Number.isFinite(data[i].close) && data[i].close < data[loIdx].close) loIdx = i;
  }
  let cross = null;
  for (let i = 1; i < data.length; i++) {
    const p = data[i - 1], c = data[i];
    if (Number.isFinite(p.close) && Number.isFinite(c.close)) {
      if (Number.isFinite(p.ma20) && Number.isFinite(c.ma20)) {
        if (p.close < p.ma20 && c.close >= c.ma20) cross = { idx: i, dir: "up", tag: "站MA20", val: c.close };
        else if (p.close >= p.ma20 && c.close < c.ma20) cross = { idx: i, dir: "down", tag: "破MA20", val: c.close };
      }
      if (Number.isFinite(p.ma60) && Number.isFinite(c.ma60)) {
        if (p.close < p.ma60 && c.close >= c.ma60) cross = { idx: i, dir: "up", tag: "站MA60", val: c.close };
        else if (p.close >= p.ma60 && c.close < c.ma60) cross = { idx: i, dir: "down", tag: "破MA60", val: c.close };
      }
    }
  }
  return { hiIdx, loIdx, cross };
}
function layoutSparkLane(items, width) {
  if (!items.length) return [];
  const margin = 4;
  const placed = items.map((it) => {
    const minL = margin + it.w / 2;
    const maxR = width - margin - it.w / 2;
    return { ...it, cx: Math.max(minL, Math.min(maxR, it.dotX)), minL, maxR };
  });
  if (placed.length === 2) {
    placed.sort((a, b) => a.dotX - b.dotX || (a.id > b.id ? 1 : -1));
    const [a, b] = placed;
    const minDist = (a.w + b.w) / 2 + 8;
    if (b.cx - a.cx < minDist) {
      const shift = (minDist - (b.cx - a.cx)) / 2;
      a.cx -= shift;
      b.cx += shift;
      if (b.cx > b.maxR) {
        const overflow = b.cx - b.maxR;
        b.cx -= overflow;
        a.cx -= overflow;
      }
      if (a.cx < a.minL) {
        const underflow = a.minL - a.cx;
        a.cx += underflow;
        b.cx += underflow;
      }
      a.cx = Math.max(a.minL, Math.min(a.maxR, a.cx));
      b.cx = Math.max(b.minL, Math.min(b.maxR, b.cx));
    }
  }
  return placed;
}
function indexAuxChart(v, keyId) {
  const data = v.trend_series || [];
  const { state } = indexTrendState(v);
  if (data.length < 2) return "";
  const { width, height, padL, padR, padT, padB } = IDX_SPARK_GEOM;
  const plotW = width - padL - padR, plotH = height - padT - padB;
  const values = data.flatMap((p) => [p.close, p.ma20, p.ma60]).filter(Number.isFinite);
  const rawMin = Math.min(...values), rawMax = Math.max(...values);
  const margin = Math.max((rawMax - rawMin) * 0.08, rawMax * 0.004 || 1);
  const min = rawMin - margin, max = rawMax + margin, span = max - min || 1;
  const x = (i) => padL + (i / (data.length - 1)) * plotW;
  const y = (val) => padT + ((max - val) / span) * plotH;
  const pts = (key) => data.map((p, i) => `${x(i).toFixed(1)},${y(p[key]).toFixed(1)}`).join(" ");
  const lastIdx = data.length - 1, lastClose = data[lastIdx].close;
  const lastX = x(lastIdx).toFixed(1), lastY = y(lastClose).toFixed(1);
  const gradId = `idx-g-${String(keyId).replace(/[^a-z0-9_-]/gi, "")}`;
  const gradColor = { up: "#f24957", pullback: "#f0b45a", down: "#1dc794" }[state];
  const areaPts = `${x(0).toFixed(1)},${(height - padB).toFixed(1)} ${pts("close")} ${lastX},${(height - padB).toFixed(1)}`;

  const { hiIdx, loIdx, cross } = findIndexKeyNodes(data);
  const hiX = x(hiIdx), hiY = y(data[hiIdx].close);
  const loX = x(loIdx), loY = y(data[loIdx].close);
  const hiText = `高 ${fmtIdxNodePts(data[hiIdx].close)}`;
  const loText = `低 ${fmtIdxNodePts(data[loIdx].close)}`;
  const topLaneRaw = [{ id: "hi", kind: "hi", dotX: hiX, dotY: hiY, text: hiText, w: Math.max(42, hiText.length * 6.4) }];
  const botLaneRaw = hiIdx !== loIdx
    ? [{ id: "lo", kind: "lo", dotX: loX, dotY: loY, text: loText, w: Math.max(42, loText.length * 6.4) }]
    : [];
  let crossMarkerHtml = "";
  if (cross) {
    const cxPos = x(cross.idx), cyPos = y(cross.val);
    const crossItem = { id: "cross", kind: "cross", dir: cross.dir, dotX: cxPos, dotY: cyPos, text: cross.tag, w: 44 };
    const distTop = Math.abs(cross.idx - hiIdx);
    const distBot = Math.abs(cross.idx - loIdx);
    if (distTop >= distBot) topLaneRaw.push(crossItem);
    else botLaneRaw.push(crossItem);
    const r = 3.1;
    const diamondPts = `${cxPos.toFixed(1)},${(cyPos - r).toFixed(1)} ${(cxPos + r).toFixed(1)},${cyPos.toFixed(1)} ${cxPos.toFixed(1)},${(cyPos + r).toFixed(1)} ${(cxPos - r).toFixed(1)},${cyPos.toFixed(1)}`;
    crossMarkerHtml = `<polygon class="idx-node-diamond ${cross.dir}" points="${diamondPts}"/>`;
  }
  const renderLaneItem = (it, lane) => {
    const isTop = lane === "top";
    const attachY = isTop ? 14.5 : 59.5;
    const dotEdgeY = isTop ? it.dotY - 2.8 : it.dotY + 2.8;
    const needsLeader = Math.abs(it.dotY - attachY) > 5.5 || Math.abs(it.cx - it.dotX) > 6;
    const leaderCls = it.kind === "cross" ? `idx-node-leader cross-${it.dir}` : "idx-node-leader";
    const leader = needsLeader
      ? `<line class="${leaderCls}" x1="${it.dotX.toFixed(1)}" y1="${dotEdgeY.toFixed(1)}" x2="${it.cx.toFixed(1)}" y2="${attachY.toFixed(1)}"/>`
      : "";
    if (it.kind === "cross") {
      const boxW = it.w, boxH = 12.5, boxX = it.cx - boxW / 2, boxY = isTop ? 1.5 : 60;
      const txtY = isTop ? 10.6 : 69.1;
      return `${leader}<rect class="idx-node-pill ${it.dir}" x="${boxX.toFixed(1)}" y="${boxY.toFixed(1)}" width="${boxW}" height="${boxH}" rx="3"/><text class="idx-node-pill-txt ${it.dir}" x="${it.cx.toFixed(1)}" y="${txtY.toFixed(1)}" text-anchor="middle">${it.text}</text>`;
    }
    const txtY = isTop ? 11 : 69.5;
    return `${leader}<text class="idx-node-lbl ${it.kind}" x="${it.cx.toFixed(1)}" y="${txtY.toFixed(1)}" text-anchor="middle">${it.text}</text>`;
  };
  const topNodesHtml = layoutSparkLane(topLaneRaw, width).map((it) => renderLaneItem(it, "top")).join("");
  const botNodesHtml = layoutSparkLane(botLaneRaw, width).map((it) => renderLaneItem(it, "bot")).join("");
  const extremeDotsHtml = `<circle class="idx-node-dot hi" cx="${hiX.toFixed(1)}" cy="${hiY.toFixed(1)}" r="2.2"/>`
    + (hiIdx !== loIdx ? `<circle class="idx-node-dot lo" cx="${loX.toFixed(1)}" cy="${loY.toFixed(1)}" r="2.2"/>` : "");

  return `<div class="idx-spark-strip ${state}" data-index-key="${esc(keyId)}">
    <span class="idx-hover-pill"></span>
    <svg viewBox="0 0 ${width} ${height}" role="img" aria-label="${esc(INDEX_LABELS[keyId] || keyId)} 20日价格与均线趋势">
      <defs>
        <linearGradient id="${gradId}" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="${gradColor}" stop-opacity="0.22"/>
          <stop offset="85%" stop-color="${gradColor}" stop-opacity="0.02"/>
          <stop offset="100%" stop-color="${gradColor}" stop-opacity="0"/>
        </linearGradient>
      </defs>
      <line class="idx-ref-line" x1="${padL}" y1="${lastY}" x2="${width - padR}" y2="${lastY}"/>
      <polygon points="${areaPts}" fill="url(#${gradId})"/>
      <polyline class="spark-ma60" points="${pts("ma60")}"/>
      <polyline class="spark-ma20" points="${pts("ma20")}"/>
      <polyline class="spark-close" points="${pts("close")}"/>
      <g class="idx-nodes-layer">
        ${topNodesHtml}
        ${botNodesHtml}
        ${extremeDotsHtml}
        ${crossMarkerHtml}
      </g>
      <circle class="spark-dot" cx="${lastX}" cy="${lastY}" r="2.3"/>
      <line class="idx-xhair hidden" x1="0" y1="${padT}" x2="0" y2="${height - padB}"/>
      <circle class="idx-xhair-dot hidden" cx="0" cy="0" r="2.6"/>
    </svg>
  </div>`;
}
function bindIndexCardCharts(entries) {
  const map = new Map(entries);
  const { width, height, padL, padR, padT, padB } = IDX_SPARK_GEOM;
  const plotW = width - padL - padR, plotH = height - padT - padB;
  document.querySelectorAll(".idx-spark-strip[data-index-key]").forEach((box) => {
    const v = map.get(box.dataset.indexKey);
    const data = v?.trend_series || [];
    if (data.length < 2) return;
    const svg = box.querySelector("svg"), xhair = box.querySelector(".idx-xhair"), dot = box.querySelector(".idx-xhair-dot"), readout = box.querySelector(".idx-hover-pill");
    const values = data.flatMap((p) => [p.close, p.ma20, p.ma60]).filter(Number.isFinite);
    const rawMin = Math.min(...values), rawMax = Math.max(...values);
    const margin = Math.max((rawMax - rawMin) * 0.08, rawMax * 0.004 || 1);
    const min = rawMin - margin, max = rawMax + margin, span = max - min || 1;
    const x = (i) => padL + (i / (data.length - 1)) * plotW;
    const y = (val) => padT + ((max - val) / span) * plotH;
    svg.onpointermove = (ev) => {
      const rect = svg.getBoundingClientRect();
      const svgX = (ev.clientX - rect.left) / Math.max(1, rect.width) * width;
      const frac = Math.max(0, Math.min(1, (svgX - padL) / plotW));
      const idx = Math.round(frac * (data.length - 1));
      const pt = data[idx];
      const cx = x(idx).toFixed(1), cy = y(pt.close).toFixed(1);
      xhair.setAttribute("x1", cx); xhair.setAttribute("x2", cx); xhair.classList.remove("hidden");
      dot.setAttribute("cx", cx); dot.setAttribute("cy", cy); dot.classList.remove("hidden");
      const dayOffset = idx === data.length - 1 ? "最新" : `T-${data.length - 1 - idx}`;
      const ma60Part = Number.isFinite(pt.ma60) ? ` · MA60 ${Number(pt.ma60).toFixed(1)}` : "";
      readout.textContent = `${dayOffset}  收 ${Number(pt.close).toFixed(1)} · MA20 ${Number(pt.ma20).toFixed(1)}${ma60Part}`;
      box.classList.add("is-hovering");
    };
    svg.onpointerleave = () => {
      xhair.classList.add("hidden"); dot.classList.add("hidden");
      readout.textContent = ""; box.classList.remove("is-hovering");
    };
  });
}
function renderIndexes() {
  const entries = Object.entries(context.indexes || {});
  const ma20Count = entries.filter(([, v]) => v.above_ma20).length;
  const ma60Count = entries.filter(([, v]) => v.above_ma60).length;
  const upCount = entries.filter(([, v]) => Number(v.return_1) > 0).length;
  const pillsEl = $("index-summary-pills");
  if (pillsEl) {
    pillsEl.innerHTML = `<span>收红 <b>${upCount}/${entries.length}</b></span><i class="idx-meta-sep"></i><span>>MA20 <b>${ma20Count}/${entries.length}</b></span><i class="idx-meta-sep"></i><span>>MA60 <b>${ma60Count}/${entries.length}</b></span>`;
  }
  const cardsEl = $("index-cards");
  if (!cardsEl) return;
  cardsEl.innerHTML = entries.map(([n, v]) => {
    const { state, label: structLabel } = indexTrendState(v);
    const dd = indexDrawdownMeta(v);
    const vol = indexVolumeMeta(v);
    const st = indexShortTrendMeta(v);
    const vt = indexVolatilityMeta(v);
    const closeTxt = v.close == null ? "—" : Number(v.close).toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const r1 = Number(v.return_1), r5 = Number(v.return_5), r20 = Number(v.return_20);
    const fmtRet = (val) => !Number.isFinite(val) ? "—" : `${val > 0 ? "+" : ""}${val.toFixed(2)}%`;
    return `<article class="idx-card state-${state}">
      <div class="idx-head">
        <div class="idx-head-top">
          <div class="idx-id"><b>${esc(INDEX_LABELS[n] || n)}</b><small>${esc(v.code || "")}</small><span class="idx-struct-txt ${state}">${structLabel}</span></div>
          <div class="idx-quote"><strong>${closeTxt}</strong><span class="idx-chg ${cls(r1)}">${fmtRet(r1)}</span></div>
        </div>
        <div class="idx-head-sub">
          <span class="idx-sub-rets">5日 <b class="${cls(r5)}">${fmtRet(r5)}</b><em>·</em>20日 <b class="${cls(r20)}">${fmtRet(r20)}</b></span>
          <span class="idx-ma-flags"><i class="${v.above_ma20 ? "is-on" : ""}">MA20</i><i class="${v.above_ma60 ? "is-on" : ""}">MA60</i></span>
        </div>
      </div>
      <div class="idx-diag-matrix">
        <div class="idx-diag-cell diag-dd-${dd.level}" title="阶段位置：收盘价距近60日高点回撤">
          <div class="idx-diag-row"><strong class="drawdown ${dd.level}">${dd.label}</strong><small>${dd.valueText}</small></div>
          <div class="idx-diag-bar"><i style="width:${dd.pctFill}%"></i></div>
        </div>
        <div class="idx-diag-cell diag-st-${st.level}" title="短期趋势：MA20 五日斜率">
          <div class="idx-diag-row"><strong class="trend-arrow ${st.level}">${st.label}</strong><small>${st.slopeTxt}</small></div>
          <div class="idx-diag-bar is-center"><i style="${st.barStyle}"></i></div>
        </div>
        <div class="idx-diag-cell diag-vol-${vol.level}" title="近期量能：5日均量 ÷ 20日均量">
          <div class="idx-diag-row"><strong class="recent-volume ${vol.level}">${vol.label}</strong><small>${vol.valueText}</small></div>
          <div class="idx-diag-bar has-mid"><i style="width:${vol.pctFill}%"></i></div>
        </div>
        <div class="idx-diag-cell diag-vt-${vt.level}" title="${esc(vt.scoreTip)}">
          <div class="idx-diag-row"><strong class="volatility ${vt.level}">${vt.label}</strong><small>${vt.atrTxt}</small></div>
          <div class="idx-diag-bar"><i style="width:${vt.pctFill}%"></i></div>
        </div>
      </div>
      ${indexAuxChart(v, n)}
    </article>`;
  }).join("");
  bindIndexCardCharts(entries);
}
function historyFor(name) { return (context.sector_history[currentKind] || []).find((v) => v.block_name === name)?.points || []; }
function renderSectorTabs() { $("sector-tabs").innerHTML = Object.entries(LABELS).map(([k,v]) => `<button class="${k === currentKind ? "active" : ""}" data-kind="${k}">${v}</button>`).join(""); $("sector-tabs").querySelectorAll("button").forEach((b) => b.onclick = () => { currentKind=b.dataset.kind; selectedName=null; renderSectors(); }); }
function renderRankTabs() { const labels={rank_20:"20日",rank_5:"5日"}; $("rank-window-tabs").innerHTML=Object.entries(labels).map(([k,v])=>`<button class="${k===rankWindow?"active":""}" data-window="${k}">${v}</button>`).join(""); $("rank-window-tabs").querySelectorAll("button").forEach((b)=>b.onclick=()=>{rankWindow=b.dataset.window;renderRankTabs();renderMatrix();}); }
function sectorStateTag(state) { const classes={"强势初现":"emerging","持续主线":"mainline","新晋强化":"strengthening","高位分歧":"divergence","轮动脉冲":"pulse","观察中":"watch","弱势退潮":"fading","历史积累中":"building"}; return `<span class="sector-state ${classes[state]||"watch"}">${esc(state)}</span>`; }
function sectorPhaseTag(row) { const phase=row.sector_phase||"NONE",status=row.data_status||"READY",classes={"转强":"emerging","主线":"mainline","退潮":"fading"}; if(status==="BUILDING")return '<span class="sector-state building">数据积累</span>'; if(status==="BACKFILL")return '<span class="sector-state building">回填数据</span>'; return phase==="NONE"?'<span class="sector-state watch">观察</span>':`<span class="sector-state ${classes[phase]||"watch"}">${esc(phase)}</span>`; }
function sectorHealthLevelText(row) { const level=Number(row.sector_health_level); return level>0?`+${level}`:level<0?`−${Math.abs(level)}`:"0"; }
function sectorHealthText(row) { const health=row.sector_health||"数据不足"; return health==="数据不足"?health:`${sectorHealthLevelText(row)} ${health}`; }
function sectorHealthTag(row) { const health=row.sector_health||"数据不足",level=Number(row.sector_health_level),classes={"2":"health-strong","1":"health-good","0":"health-stable","-1":"health-cooling","-2":"health-divergence"},hasPulse=row.short_pulse===true||row.short_pulse===1||["1","true"].includes(String(row.short_pulse).toLowerCase()),pulse=hasPulse?` <span class="sector-state pulse">短线脉冲</span>`:"",title=health==="数据不足"?"阶段趋势数据不足":`阶段趋势 ${sectorHealthLevelText(row)}；加权方向分 ${vcpNumber(row.sector_health_score,2)}，不是涨跌幅或阶段等级`; return `<span class="sector-state ${health==="数据不足"?"building":classes[String(level)]||"building"}" title="${esc(title)}">${esc(sectorHealthText(row))}</span>${pulse}`; }
function renderDetail(row) { const h=historyFor(row.block_name), hr=h.slice(-10).reverse().map((v)=>`<tr><td>${v.trade_date}</td><td>#${v.rank_20}</td><td>#${v.rank_5}</td><td class="${cls(v.relative_strength_20)}">${pct(v.relative_strength_20)}</td><td class="${cls(v.relative_strength_5)}">${pct(v.relative_strength_5)}</td></tr>`).join(""); const metric=(label,value,klass="")=>`<div><span>${label}</span><b class="${klass}">${value}</b></div>`; $("sector-detail").innerHTML=`<p class="section-label">板块详情</p><h3>${esc(row.block_name)}</h3>${sectorStateTag(row.sector_state)}<div class="detail-grid detail-primary">${metric("20日排名", `#${row.rank_20}`)}${metric("5日排名", `#${row.rank_5}`)}${metric("20日相对强度", pct(row.relative_strength_20), cls(row.relative_strength_20))}${metric("5日相对强度", pct(row.relative_strength_5), cls(row.relative_strength_5))}</div><p class="detail-heading">收益与参与度</p><div class="detail-grid">${metric("20日中位收益", pct(row.return_20), cls(row.return_20))}${metric("成员数", row.member_count)}${metric("上涨占比", pct(row.up_breadth))}${metric("量能活跃", `${row.volume_activity.toFixed(2)}x`)}</div><p class="detail-heading">趋势扩散</p><div class="detail-grid">${metric("站上 MA20", pct(row.above_ma20_ratio))}${metric("站上 MA60", pct(row.above_ma60_ratio))}${metric("60日新高", pct(row.new_high_ratio))}${metric("强势股密度", pct(row.strong_stock_density))}</div><p class="detail-meta">阶段数据 ${h.length}/20 日｜${row.history_basis==="point_in_time"?"每日快照（点时）":"当前成分快照回填（非严格点时）"}</p><p class="detail-heading">近期阶段轨迹 <span>最新 10 日</span></p><table class="detail-history"><thead><tr><th>日期</th><th>20日排名</th><th>5日排名</th><th>20日相对</th><th>5日相对</th></tr></thead><tbody>${hr||"<tr><td colspan='5' class='muted'>历史积累中</td></tr>"}</tbody></table>`; }
function renderMatrix() { const days=(context.sector_rank_matrix[currentKind]?.[rankWindow]||[]).slice(-20).reverse(), head=Array.from({length:20},(_,i)=>`<th>#${i+1}</th>`).join(""), body=days.map((d)=>{const m=new Map(d.ranks.map((v)=>[v.rank,v]));return `<tr><td>${d.trade_date}</td>${Array.from({length:20},(_,i)=>{const v=m.get(i+1);return v?`<td class="matrix-cell ${v.rank<=10?"rank-hot":"rank-mid"} ${v.block_name===matrixSelectedName?"matrix-selected":""}" data-matrix-name="${esc(v.block_name)}" title="点击高亮该板块的全部历史位置">${esc(v.block_name)}</td>`:"<td class='matrix-cell muted'>—</td>";}).join("")}</tr>`;}).join(""); $("history-matrix").innerHTML=`<thead><tr><th>日期</th>${head}</tr></thead><tbody>${body||"<tr><td class='muted'>历史积累中</td></tr>"}</tbody>`; $("history-matrix").querySelectorAll("[data-matrix-name]").forEach((cell)=>cell.onclick=()=>{matrixSelectedName=matrixSelectedName===cell.dataset.matrixName?null:cell.dataset.matrixName;renderMatrix();}); }
function renderSectors() {
  renderSectorTabs();
  const rows = context.sector_rankings[currentKind] || [];
  if (!rows.length) return;
  if (!selectedName || !rows.some((v) => v.block_name === selectedName)) selectedName = rows[0].block_name;
  const fmtSignedPct = (val) => val == null ? "—" : `${Number(val) > 0 ? "+" : ""}${Number(val).toFixed(2)}%`;
  const body = rows.map((v) => `<tr class="${v.block_name === selectedName ? "selected" : ""}" data-name="${esc(v.block_name)}"><td class="sec-col-rank"><b>#${v.rank_20}</b><small>${pct(v.rank_pct_20 * 100, 1)}</small></td><td class="sec-col-name">${esc(v.block_name)}</td><td class="sec-col-phase">${sectorPhaseTag(v)}</td><td class="sec-col-health">${sectorHealthTag(v)}</td><td class="sec-col-rs ${cls(v.relative_strength_20)}">${fmtSignedPct(v.relative_strength_20)}</td><td class="sec-col-rs ${cls(v.relative_strength_5)}">${fmtSignedPct(v.relative_strength_5)}</td></tr>`).join("");
  $("sector-table").innerHTML = `<thead><tr><th class="sec-col-rank">排名</th><th class="sec-col-name">板块</th><th class="sec-col-phase">阶段</th><th class="sec-col-health">趋势</th><th class="sec-col-rs" title="板块成分股20日中位涨跌幅 − 全A20日中位涨跌幅">20日相对强度</th><th class="sec-col-rs" title="板块成分股5日中位涨跌幅 − 全A5日中位涨跌幅">5日相对强度</th></tr></thead><tbody>${body}</tbody>`;
  $("sector-table").querySelectorAll("tbody tr").forEach((tr) => tr.onclick = () => { selectedName = tr.dataset.name; renderSectors(); });
  renderDetail(rows.find((v) => v.block_name === selectedName));
  renderRankTabs();
  renderMatrix();
}
function loadContext(date) { return loadScriptContext("QUANT_DASHBOARD_MARKET_CONTEXTS", date, `data/${monthPath(date)}/market_context_${date}.js`, `无法加载 ${date} 的市场数据`); }
async function load(date){try{const loaded=await loadContext(date);if(activeModule!=="market"||$("date-select").value!==date)return;if(!loaded)throw new Error(`缺少 ${date} 的市场数据`);$("load-error").classList.add("hidden");if(context===loaded&&marketRenderedContext===loaded)return;context=loaded;renderState();renderDailyMainline();renderIndexes();renderSectors();marketRenderedContext=loaded;}catch(error){if(activeModule!=="market"||$("date-select").value!==date)return;marketRenderedContext=null;const n=$("load-error");n.textContent=error.message;n.classList.remove("hidden");}}
function main(){const params=new URLSearchParams(window.location.search),urlMod=params.get("module"),urlDate=params.get("date");if(urlMod&&MODULES[urlMod])activeModule=urlMod;const data=window.QUANT_DASHBOARD_INDEX?.market;if(!data?.latest){const n=$("load-error");n.textContent="尚未生成市场展示数据，请先运行市场模块。";n.classList.remove("hidden");return;}const s=$("date-select");s.innerHTML=data.available.slice().sort().reverse().map((v)=>`<option value="${v}">${v}</option>`).join("");s.value=urlDate&&data.available.includes(urlDate)?urlDate:data.latest;s.onchange=()=>applyDate(s.value);$("date-prev").onclick=()=>stepDate(-1);$("date-next").onclick=()=>stepDate(1);$("date-picker-toggle").onclick=(ev)=>{ev.stopPropagation();const panel=$("date-picker-panel"),hidden=panel.classList.toggle("hidden");$("date-picker-toggle").setAttribute("aria-expanded",String(!hidden));if(!hidden){calendarMonth=`20${s.value.slice(0,4)}`;renderCalendar();}};document.addEventListener("click",(ev)=>{const copyBtn=ev.target.closest?.(".detail-code-copy[data-copy-code]");if(copyBtn){ev.stopPropagation();triggerCodeCopy(copyBtn);return;}const ctrl=$("date-control");if(ctrl&&!ctrl.contains(ev.target))closeDatePicker();});document.addEventListener("keydown",(ev)=>{if(ev.key==="Escape")closeDatePicker({ restoreFocus: true });});initSplitPaneScrollDocking();initVcpSearch();renderCalendar();applyDate(s.value);renderModuleNav();renderModule();}main();

function signalTypeLabel(value) {
  return {
    ACCUMULATION: "蓄力窗口",
    BREAKOUT: "突破中",
    RETEST: "回踩窗口",
    PULLBACK_BUY: "回踩买点",
    BREAKOUT_BUY: "突破买点",
    RETEST_BUY: "回踩确认",
  }[value] || value || "—";
}
async function loadSignals(date) {
  try {
    const loaded = await loadSignalsContext(date);
    if (activeModule !== "signals" || $("date-select").value !== date) return;
    if (!loaded) throw new Error(`缺少 ${date} 的信号发现数据`);
    signalsContext = loaded;
    signalsFilter = "ALL";
    signalsSelectedCode = null;
    renderSignals();
  } catch (error) {
    if (activeModule !== "signals" || $("date-select").value !== date) return;
    $("signals-meta").textContent = "当前日期尚未发布信号发现数据";
    $("signals-summary").innerHTML = "";
    $("signals-table").innerHTML = "";
    $("signals-detail").innerHTML = `<p class="muted">${esc(error.message)}</p>`;
  }
}
const signalRowKey = (row) => row?.schema_version === "signal_window_v1" || ["ACCUMULATION", "BREAKOUT", "RETEST"].includes(row?.signal_type) ? `${row.code}|${row.signal_type}` : `${row.code}|${row.signal_kind}|${row.setup_signal}`;
function signalPlanText(row) {
  const plan=row.plan_inputs||{}, price=(value)=>vcpNumber(value,2), volume=(value)=>vcpVolume(value);
  if(row.signal_kind==="PLAN") return `${esc(row.plan_reason||"次日买点计划")}：普通触发价 ${price(row.trigger_price_low)}–${price(row.trigger_price_high)}，触发量 ${esc(row.plan_volume_text||"—")}；A级区间 ${price(row.ideal_price_low)}–${price(row.ideal_price_high)}，A级量 ${esc(row.ideal_volume_text||"—")}；失效价 ${price(row.invalid_price)}。`;
  if(row.setup_signal==="PULLBACK_BUY") return `关注 ${esc(plan.anchor||"均线/支撑位")} 附近回踩；参考支撑 ${price(plan.support_price)}，失效 ${price(plan.invalid_price)}；低量确认阈值 ${volume(plan.ideal_volume_max)}。`;
  if(row.setup_signal==="BREAKOUT_BUY") return `收盘站上 ${price(plan.trigger_price)} 后关注；理想参与区间 ${price(plan.ideal_price_low)}–${price(plan.ideal_price_high)}，量能至少 ${volume(plan.volume_min)}，失效 ${price(plan.invalid_price)}。`;
  if(row.setup_signal==="RETEST_BUY") return `关注回踩区间 ${price(plan.price_low)}–${price(plan.price_high)}，重新确认价 ${price(plan.confirm_price)}，失效 ${price(plan.invalid_price)}。`;
  return "等待模型二给出具体触发条件。";
}
function renderSignals(){
  const summary=signalsContext.summary||{},rows=signalsContext.signals||[],filtered=signalsFilter==="ALL"?rows:rows.filter(row=>row.signal_kind===signalsFilter);
  $("signals-meta").textContent=`数据日期 ${signalsContext.meta.run_date} · 来源 ${signalsContext.meta.source}`;
  $("signals-summary").innerHTML=[["当日买点",summary.triggered||0],["记录总数",summary.total||0]].map(([label,value])=>`<div><span>${label}</span><b>${value}</b></div>`).join("");
  $("signals-filters").innerHTML=[["ALL","全部"],["TRIGGERED","当日买点"],["PLAN","次日计划"]].map(([key,label])=>`<button class="${key===signalsFilter?"active":""}" data-kind="${key}">${label}</button>`).join("");
  $("signals-filters").querySelectorAll("button").forEach(button=>button.onclick=()=>{signalsFilter=button.dataset.kind;renderSignals();});
  $("signals-note").textContent=`显示 ${filtered.length}/${rows.length} 条买点记录`;
  if(!filtered.some(row=>signalRowKey(row)===signalsSelectedCode))signalsSelectedCode=filtered[0]&&signalRowKey(filtered[0]);
  $("signals-table").innerHTML=`<thead><tr><th>标的</th><th>类型</th><th>买点</th><th>质量</th><th>建议仓位</th><th>买点分</th><th>风险</th></tr></thead><tbody>${filtered.map(row=>`<tr class="vcp-table-row ${signalRowKey(row)===signalsSelectedCode?"selected":""}" data-key="${esc(signalRowKey(row))}"><td><b>${esc(row.name)}</b><br><span class="vcp-list-note">${esc(row.code)}</span></td><td>${esc(row.signal_kind)}</td><td>${esc(signalTypeLabel(row.setup_signal))}</td><td>${esc(row.setup_quality||"—")}</td><td>${esc(row.suggested_position||"—")}</td><td>${vcpNumber(row.setup_score,0)}</td><td>${esc((row.setup_risk_flags||[]).join(" · ")||"—")}</td></tr>`).join("")||"<tr><td colspan='7' class='muted'>该筛选条件下没有买点记录</td></tr>"}</tbody>`;
  $("signals-table").querySelectorAll("[data-key]").forEach(row=>row.onclick=()=>{signalsSelectedCode=row.dataset.key;renderSignals();});
  const sigDetailEl=$("signals-detail");
  if(sigDetailEl)sigDetailEl.scrollTop=0;
  renderSignalDetail(filtered.find(row=>signalRowKey(row)===signalsSelectedCode));
}
function renderSignalDetail(row){
  if(!row){$("signals-detail").innerHTML="<p class='muted'>请选择一条买点记录</p>";return;}
  const metric=(label,value)=>`<div class="vcp-metric"><span>${label}</span><b>${value}</b></div>`,reasons=row.setup_reasons||[],misses=row.setup_misses||[],flags=signalRiskFlags(row),actual=row.signal_kind==="TRIGGERED",base=Number((reasons.join("；").match(/结构基础(-?\d+)/)||[])[1])||0,typeScore={PULLBACK_BUY:6,BREAKOUT_BUY:10,RETEST_BUY:15}[row.setup_signal]||0,pattern=Number(row.setup_pattern_score)||0,quality=Math.max(0,pattern-typeScore),risk=actual?(Number(row.setup_score)||0)-base-pattern:0;
  const scoreHtml=actual?`<div class="signal-score-grid"><div><span>结构基础</span><b>${base}</b></div><div><span>类型基础分</span><b>${typeScore}</b></div><div><span>动作质量分</span><b>${quality}</b></div><div><span>风险修正</span><b>${risk>=0?`+${risk}`:risk}</b></div></div><p class="detail-meta">买点分 ${vcpNumber(row.setup_score,0)} = 结构基础 ${base} + 动作分 ${pattern} + 风险修正 ${risk>=0?`+${risk}`:risk}</p>`:`<p class="muted">这是条件计划，尚未触发，买点评分与质量等级将在触发当日计算。</p>`;
  const status=actual?"当日触发":row.plan_action==="FOLLOW"?"次日延续计划":"次日新计划";
  $("signals-detail").innerHTML=`<p class="section-label">买点详情</p><h3>${esc(row.name)} <span class="muted">${esc(row.code)}</span></h3><span class="status-pill ${actual?"status-triggered":"status-early"}">${status}</span><div class="vcp-metrics">${metric("买点类型",esc(signalTypeLabel(row.setup_signal)))}${metric("质量等级",esc(row.setup_quality||"—"))}${metric("买点分",vcpNumber(row.setup_score,0))}${metric("建议仓位",esc(row.suggested_position||"—"))}${metric("动作提示",esc(row.action_hint||"—"))}${metric("结构阶段",esc(row.structure_stage||"—"))}</div><h4>量价参考</h4><div class="signal-reference-grid">${metric("当前价格",vcpNumber(row.close,2))}${metric("MA20 / MA60",`${vcpNumber(row.MA20,2)} / ${vcpNumber(row.MA60,2)}`)}${metric("Pivot",vcpNumber(row.pivot_price,2))}${metric("支撑 / 失效",`${vcpNumber(row.support_price,2)} / ${vcpNumber(row.invalid_price,2)}`)}${metric("距 Pivot",`${vcpNumber(row.pivot_distance)}%`)}${metric("距 MA20",`${vcpNumber(row.distance_ma20)}%`)}${metric("当日 / 20日均量",`${vcpVolume(row.volume)} / ${vcpVolume(row.vol_ma20)}`)}${metric("当日量比 / 5/20量比",`${vcpNumber(row.vol_ratio,2)}x / ${vcpNumber(row.volume_dry_up,2)}x`)}</div><h4>触发价格与量能条件</h4><p>${signalPlanText(row)}</p><h4>买点评分组成</h4>${scoreHtml}<h4>买点说明</h4><p><b>满足条件：</b>${esc(reasons.join("；")||"等待计划条件满足")}</p><p class="muted"><b>待确认 / 风险：</b>${esc(misses.join("；")||"无")}</p>${row.llm_note?`<p class="detail-meta">计划说明：${esc(row.llm_note)}</p>`:""}${flags.length?`<div class="vcp-flags">${flags.map(flag=>`<span>${esc(flag)}</span>`).join("")}</div>`:""}`;
}

function signalRiskLabel(value) {
  return {
    OVERHEAT_CHG5:"近5日涨幅过热",
    OVERHEAT_CHG20:"近20日涨幅过热",
    FAR_ABOVE_MA20:"明显远离MA20",
    EXTENDED_FROM_MA20:"偏离MA20较远",
    LONG_UPPER_SHADOW:"长上影压力",
    VOLUME_STALL:"放量滞涨",
    DOWNTREND:"下跌趋势",
    MA20_DECLINE:"MA20下行",
    DEEP_FALL:"深度下跌",
    BELOW_MA120:"位于MA120下方",
    INTRADAY_CLOSE_DIVERGENCE:"盘中振幅显著大于收盘波动",
    FAILED_RETEST_SELLING:"回踩确认日放量卖压",
  }[value] || value;
}
function signalRiskFlags(row) {
  return [...new Set((row.setup_risk_flags||[]).concat(row.structure_risk_flags||[]).filter(Boolean))];
}
function signalScoreCell(row) {
  return row.signal_kind === "PLAN"
    ? `<b>${vcpNumber(row.structure_score,0)}</b><br><span class="vcp-list-note">结构分</span>`
    : `<b>${vcpNumber(row.setup_score,0)}</b><br><span class="vcp-list-note">买点分</span>`;
}
function signalGradeLabel(row) {
  return row.setup_quality || "—";
}
function isSignalWindowContext(ctx) {
  return ctx?.meta?.schema_version === "signal_window_v1" || (ctx?.signals || []).some((row) => row?.schema_version === "signal_window_v1" || ["ACCUMULATION", "BREAKOUT", "RETEST", "DATA_PENDING"].includes(row?.signal_type));
}
function renderSignals(){
  const summary=signalsContext.summary||{},rows=signalsContext.signals||[];
  $("signals-meta").textContent="";
  if(isSignalWindowContext(signalsContext)){
    const hasPending=Number(summary.pending_data||0)>0||rows.some(row=>row.signal_type==="DATA_PENDING");
    const validFilters=new Set(hasPending?["ALL","ACCUMULATION","BREAKOUT","RETEST","DATA_PENDING"]:["ALL","ACCUMULATION","BREAKOUT","RETEST"]);
    if(!validFilters.has(signalsFilter))signalsFilter="ALL";
    const filtered=signalsFilter==="ALL"?rows:rows.filter(row=>row.signal_type===signalsFilter);
    const kpis=[["蓄力窗口",summary.accumulation||0,"is-accum"],["突破中",summary.breakout||0,"is-focus"],["回踩窗口",summary.retest||0,"is-retest"]];
    if(hasPending)kpis.push(["待核验",summary.pending_data||rows.filter(r=>r.signal_type==="DATA_PENDING").length,""]);
    kpis.push(["跟踪总数",summary.total||rows.length,""]);
    $("signals-summary").innerHTML=kpis.map(([label,value,clsName])=>`<div class="${clsName}${Number(value)===0?" is-zero":""}"><span>${label}</span><b>${value}</b></div>`).join("");
    const filterTabs=[["ALL","全部"],["ACCUMULATION","蓄力窗口"],["BREAKOUT","突破中"],["RETEST","回踩窗口"]];
    if(hasPending)filterTabs.push(["DATA_PENDING","待核验"]);
    $("signals-filters").innerHTML=filterTabs.map(([key,label])=>`<button class="${key===signalsFilter?"active":""}" data-kind="${key}">${label}</button>`).join("");
    $("signals-filters").querySelectorAll("button").forEach(button=>button.onclick=()=>{signalsFilter=button.dataset.kind;renderSignals();});
    $("signals-note").innerHTML=`<b>${filtered.length}</b> / ${rows.length} 只`;
    if(!filtered.some(row=>signalRowKey(row)===signalsSelectedCode))signalsSelectedCode=filtered[0]&&signalRowKey(filtered[0]);
    const sigPill=(row)=>{
      const t=row.signal_type;
      const isPending=t==="DATA_PENDING";
      const clsName=isPending?"is-pending":t==="BREAKOUT"?"is-breakout":t==="RETEST"?"is-retest":"is-accum";
      const label=isPending?(row.signal_label||"数据待确认"):t==="BREAKOUT"?"突破中":t==="RETEST"?"回踩窗口":"蓄力窗口";
      const sub=isPending?"缺日线核验":t==="BREAKOUT"?`第${row.window_days||1}日${row.limit_up_exempt?" · 封板":""}`:`第${row.window_days||1}日`;
      return `<div class="sig-type-cell"><span class="sig-win-pill ${clsName}">${esc(label)}</span><small class="vcp-list-note">${esc(sub)}</small></div>`;
    };
    const winCell=(row)=>{
      const hasBounds=row.window_low!=null&&row.window_high!=null;
      const range=hasBounds?`${vcpNumber(row.window_low,2)}–${vcpNumber(row.window_high,2)}`:"待确认";
      const sub=!hasBounds?"日线待补":row.signal_type==="BREAKOUT"?`高点 ${vcpNumber(row.breakout_peak,2)}`:row.signal_type==="RETEST"?`保留 ${vcpNumber(row.retention_pct,0)}%`:`距Pivot ${row.distance_pivot_pct!=null?`${Number(row.distance_pivot_pct)>0?"+":""}${Number(row.distance_pivot_pct).toFixed(1)}%`:"—"}`;
      return `<div class="sig-win-cell"><b>${range}</b><small class="vcp-list-note">${esc(sub)}</small></div>`;
    };
    const structCell=(row)=>{
      const s=Number(row.structure_score);
      const sCls=Number.isFinite(s)?(s>=75?"is-high":s>=65?"is-mid":""):"";
      return `<b class="${sCls}">${vcpNumber(row.structure_score,0)}</b>`;
    };
    $("signals-table").innerHTML=`<thead><tr><th class="sig-col-symbol">标的</th><th class="sig-col-kind">信号</th><th class="sig-col-window">观察窗口</th><th class="sig-col-score">结构分</th></tr></thead><tbody>${filtered.map(row=>`<tr class="vcp-table-row ${signalRowKey(row)===signalsSelectedCode?"selected":""}" data-key="${esc(signalRowKey(row))}"><td class="sig-col-symbol"><div class="vcp-symbol"><b>${esc(row.name)}</b><span class="vcp-list-note">${esc(row.code)}</span></div></td><td class="sig-col-kind">${sigPill(row)}</td><td class="sig-col-window">${winCell(row)}</td><td class="sig-col-score">${structCell(row)}</td></tr>`).join("")||"<tr><td colspan='4' class='muted'>当前筛选下暂无处于窗口或突破中的标的</td></tr>"}</tbody>`;
    $("signals-table").querySelectorAll("[data-key]").forEach(row=>row.onclick=()=>{signalsSelectedCode=row.dataset.key;renderSignals();});
    const sigDetailEl=$("signals-detail");
    if(sigDetailEl)sigDetailEl.scrollTop=0;
    renderSignalDetail(filtered.find(row=>signalRowKey(row)===signalsSelectedCode));
    return;
  }
  const filtered=signalsFilter==="ALL"?rows:rows.filter(row=>row.signal_kind===signalsFilter);
  const kpis=[["当日买点",summary.triggered||0,"is-focus"],["次日计划",summary.planned||0,""],["全部记录",summary.total||0,""]];
  $("signals-summary").innerHTML=kpis.map(([label,value,clsName])=>`<div class="${clsName}${Number(value)===0?" is-zero":""}"><span>${label}</span><b>${value}</b></div>`).join("");
  $("signals-filters").innerHTML=[["ALL","全部"],["TRIGGERED","当日买点"],["PLAN","次日计划"]].map(([key,label])=>`<button class="${key===signalsFilter?"active":""}" data-kind="${key}">${label}</button>`).join("");
  $("signals-filters").querySelectorAll("button").forEach(button=>button.onclick=()=>{signalsFilter=button.dataset.kind;renderSignals();});
  $("signals-note").innerHTML=`<b>${filtered.length}</b> / ${rows.length} 条`;
  if(!filtered.some(row=>signalRowKey(row)===signalsSelectedCode))signalsSelectedCode=filtered[0]&&signalRowKey(filtered[0]);
  const kindPill=(row)=>row.signal_kind==="TRIGGERED"?'<span class="sig-kind-pill is-triggered">当日触发</span>':`<span class="sig-kind-pill is-plan">${row.plan_action==="FOLLOW"?"延续计划":"次日计划"}</span>`;
  const gradePill=(row)=>{const g=String(row.setup_quality||"").toUpperCase();const clsName=g==="A"?"grade-a":g==="B"?"grade-b":g==="C"?"grade-c":"grade-other";return `<span class="sig-grade-badge ${clsName}">${esc(row.setup_quality||"—")}</span>`;};
  $("signals-table").innerHTML=`<thead><tr><th class="sig-col-symbol">标的</th><th class="sig-col-kind">性质</th><th class="sig-col-setup">买点</th><th class="sig-col-grade">等级</th><th class="sig-col-score">评分</th></tr></thead><tbody>${filtered.map(row=>`<tr class="vcp-table-row ${signalRowKey(row)===signalsSelectedCode?"selected":""}" data-key="${esc(signalRowKey(row))}"><td class="sig-col-symbol"><div class="vcp-symbol"><b>${esc(row.name)}</b><span class="vcp-list-note">${esc(row.code)}</span></div></td><td class="sig-col-kind">${kindPill(row)}</td><td class="sig-col-setup">${esc(signalTypeLabel(row.setup_signal))}</td><td class="sig-col-grade">${gradePill(row)}</td><td class="sig-col-score">${signalScoreCell(row)}</td></tr>`).join("")||"<tr><td colspan='5' class='muted'>该筛选条件下没有买点记录</td></tr>"}</tbody>`;
  $("signals-table").querySelectorAll("[data-key]").forEach(row=>row.onclick=()=>{signalsSelectedCode=row.dataset.key;renderSignals();});
  const sigDetailEl=$("signals-detail");
  if(sigDetailEl)sigDetailEl.scrollTop=0;
  renderSignalDetail(filtered.find(row=>signalRowKey(row)===signalsSelectedCode));
}
function renderSignalDetail(row){
  if(!row){$("signals-detail").innerHTML="<p class='muted'>请选择一只信号标的</p>";return;}
  const num=(v)=>{const n=Number(v);return v==null||v===""||!Number.isFinite(n)||n<=0?null:n;};
  const signedPct=(v,d=1)=>{const n=Number(v);return v==null||v===""||!Number.isFinite(n)?"—":`${n>0?"+":""}${n.toFixed(d)}%`;};
  const metric=(label,value,extra="")=>`<div class="vcp-metric${extra?` ${extra}`:""}"><span>${label}</span><b>${value}</b></div>`;
  const market = signalsContext.market_notice || {};
  const marketTone = ["supportive", "selective", "caution", "blocked"].includes(market.tone) ? market.tone : "caution";
  const sourceTone=["core","expansion","both","unknown"].includes(row.source_tone)?row.source_tone:"unknown";
  const financialTone=["verified","risk","unverified"].includes(row.financial_tone)?row.financial_tone:"unverified";
  const financialTags=Array.isArray(row.financial_tags)&&row.financial_tags.length?row.financial_tags:["财务未查询"];
  const financialTitle=[row.financial_report_period,row.financial_source].filter(Boolean).join(" · ")||"尚无可用财务快照";
  const group=(label,content,className="")=>`<div class="signal-tag-group ${className}"><span class="signal-tag-label">${label}</span><div class="signal-tag-values">${content}</div></div>`;
  const marketHtml=`<span class="market-status-pill market-${marketTone}" title="${esc((market.risk_tags||[]).join(" · ")||"同日市场环境")}">${esc(market.label||"市场状态待确认")} · ${esc(market.tag||"环境待确认")}</span>`;
  const sectorStatus=row.sector_data_status||"READY",sectorStage=sectorStatus==="BUILDING"||sectorStatus==="BACKFILL"?"building":{"主线":"mainline","转强":"emerging","退潮":"fading","NONE":"watch"}[row.sector_phase]||"unknown";
  const sectorPhaseText=sectorStatus==="BUILDING"?"数据积累":sectorStatus==="BACKFILL"?"回填数据":row.sector_phase==="NONE"?"观察":row.sector_phase||row.sector_state||"状态待确认";
  const sectorLabel=row.sector_phase?[row.sector_name||"板块待确认",sectorPhaseText,sectorHealthText(row)].join(" · "):[row.sector_name||"板块待确认",row.sector_state||"状态待确认"].join(" · ");
  const sectorTitle=!row.sector_phase?"板块状态":row.sector_health==="数据不足"?"阶段趋势数据不足":`阶段趋势 ${sectorHealthLevelText(row)}；加权方向分 ${vcpNumber(row.sector_health_score,2)}`;
  const sectorHtml=`<span class="sector-status-pill sector-stage-${sectorStage}" title="${esc(sectorTitle)}">${esc(sectorLabel)}</span>`;
  const financialHtml=financialTags.map(tag=>`<span class="signal-financial-pill financial-${financialTone}" title="${esc(financialTitle)}">${esc(tag)}</span>`).join("");
  const flags=signalRiskFlags(row);
  const technicalHtml=flags.map(flag=>`<span class="signal-technical-pill">${esc(signalRiskLabel(flag))}</span>`).join("");
  const capital=row.capital_support||{};
  const capitalHtml=`<div class="sig-cap-split"><div class="sig-cap-col"><div class="sig-cap-head"><span>主力资金动向</span>${capitalState(capital.main_order_state,"main")}</div><div class="sig-cap-metrics"><div><span>最新主力净流入率</span><b>${capitalPct(capital.main_net_inflow_ratio)}</b></div><div><span>近3日主力流入天数</span><b>${capital.main_observation_days_3d?`${capital.main_positive_days_3d}/${capital.main_observation_days_3d}日`:"—"}</b></div></div><p class="sig-cap-date">数据日期 ${esc(capital.main_data_date||"待补")}</p></div><div class="sig-cap-col"><div class="sig-cap-head"><span>融资杠杆动向</span>${capitalState(capital.margin_state,"margin")}</div><div class="sig-cap-metrics"><div><span>近5日融资余额变化</span><b>${capitalPct(capital.financing_balance_change)}</b></div><div><span>最新融资净买入额</span><b>${capitalAmount(capital.financing_net_buy)}</b></div></div><p class="sig-cap-date">数据日期 ${esc(capital.margin_data_date||"待补")}</p></div></div>`;
  const codeCopyHtml=row.code?`<button type="button" class="detail-code-copy" data-copy-code="${esc(row.code)}" title="点击复制代码" aria-label="复制股票代码 ${esc(row.code)}"><span class="detail-code-text">${esc(row.code)}</span><span class="detail-code-icon" aria-hidden="true"><svg class="icon-copy" viewBox="0 0 16 16" fill="none"><rect x="5.2" y="5.2" width="8.3" height="8.3" rx="1.7" stroke="currentColor" stroke-width="1.35"/><path d="M3.6 10.6H3.3A1.5 1.5 0 0 1 1.8 9.1V3.3A1.5 1.5 0 0 1 3.3 1.8h5.8a1.5 1.5 0 0 1 1.5 1.5v.3" stroke="currentColor" stroke-width="1.35" stroke-linecap="round"/></svg><svg class="icon-check" viewBox="0 0 16 16" fill="none"><path d="M3.2 8.4 6.4 11.6 12.8 4.8" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg></span><span class="detail-code-status" aria-live="polite">已复制</span></button>`:"";

  if(row.schema_version==="signal_window_v1"||["ACCUMULATION","BREAKOUT","RETEST","DATA_PENDING"].includes(row.signal_type)){
    const sigType=row.signal_type||"ACCUMULATION";
    const isPendingData=sigType==="DATA_PENDING";
    const statusCls=isPendingData?"status-early":sigType==="BREAKOUT"?"status-triggered":sigType==="RETEST"?"status-retest":"status-accum";
    const statusTxt=isPendingData?`${row.signal_label||"数据待确认"} · 缺日线核验`:sigType==="BREAKOUT"?`突破中 · 连续第 ${row.window_days||1} 日`:sigType==="RETEST"?`回踩窗口 · 第 ${row.window_days||1} 日`:`蓄力窗口 · 第 ${row.window_days||1} 日`;
    const closeP=num(row.close),pivotP=num(row.structure_pivot||row.pivot_price),invP=num(row.structure_invalid_price||row.invalid_price);
    const winLo=num(row.window_low),winHi=num(row.window_high),peakP=num(row.breakout_peak);
    const hasWinBounds=winLo!=null&&winHi!=null;
    const winTitle=isPendingData?"观察窗口（待日线核验）":sigType==="BREAKOUT"?"实时滚动回踩参考窗口":sigType==="RETEST"?"突破回踩承接窗口":"蓄力观察窗口";
    const winSub=!hasWinBounds?"缺少完整前复权日线 · 仅展示固定双锚点":sigType==="BREAKOUT"?`高点 ${vcpNumber(peakP,2)}（${signedPct(row.breakout_gain_pct,1)}）· 随新高滚动上移`:sigType==="RETEST"?`第 ${row.window_days||1} 日 · 突破成果保留 ${vcpNumber(row.retention_pct,0)}%`:`第 ${row.window_days||1} 日 · 位于窗口 ${vcpNumber(row.window_position_pct,0)}%`;
    const ladderMeta=sigType==="RETEST"&&row.retention_pct!=null?`突破成果保留 ${vcpNumber(row.retention_pct,0)}% · 距失效位 ${signedPct(row.distance_invalid_pct,1)}`:`距固定失效位 ${signedPct(row.distance_invalid_pct,1)} · 距Pivot ${signedPct(row.distance_pivot_pct,1)}`;

    const buildWindowLadder=()=>{
      const pts=[closeP,pivotP,invP,winLo,winHi,peakP].filter(v=>v!=null);
      if(pts.length<2||closeP==null)return "";
      const minP=Math.min(...pts),maxP=Math.max(...pts),span=Math.max(maxP-minP,closeP*0.06);
      const lo=minP-span*0.14,hi=maxP+span*0.14,W=700,H=98,padL=34,padR=34,railY=50,railW=W-padL-padR;
      const xOf=(p)=>padL+((p-lo)/(hi-lo||1))*railW;
      const zones=[];
      if(invP!=null){
        const ix=xOf(invP);
        zones.push(`<rect class="sig-ld-danger" x="${padL}" y="${railY-5}" width="${Math.max(0,ix-padL).toFixed(1)}" height="10" rx="3"/>`);
      }
      if(winLo!=null&&winHi!=null&&winHi>winLo){
        const x1=xOf(winLo),x2=xOf(winHi);
        const zoneCls=sigType==="BREAKOUT"?"sig-ld-win-ref":sigType==="RETEST"?"sig-ld-win-retest":"sig-ld-win-accum";
        zones.push(`<rect class="${zoneCls}" x="${x1.toFixed(1)}" y="${railY-8}" width="${Math.max(6,x2-x1).toFixed(1)}" height="16" rx="4"/>`);
      }
      if(sigType==="BREAKOUT"&&pivotP!=null&&peakP!=null&&peakP>pivotP){
        const x1=xOf(pivotP),x2=xOf(peakP);
        zones.push(`<rect class="sig-ld-win-breakout" x="${x1.toFixed(1)}" y="${railY-4}" width="${Math.max(5,x2-x1).toFixed(1)}" height="8" rx="3"/>`);
      }
      const markers=[];
      if(invP!=null)markers.push({p:invP,x:xOf(invP),cls:"mk-inv",side:"bot",txt:`失效 ${invP.toFixed(2)}`});
      if(winLo!=null&&(invP==null||Math.abs(winLo-invP)/closeP>=0.004)){
        markers.push({p:winLo,x:xOf(winLo),cls:"mk-win",side:"bot",txt:`${sigType==="BREAKOUT"?"参考下沿":"窗口下沿"} ${winLo.toFixed(2)}`});
      }
      if(pivotP!=null)markers.push({p:pivotP,x:xOf(pivotP),cls:"mk-pivot",side:sigType==="ACCUMULATION"?"top":"bot",txt:`Pivot ${pivotP.toFixed(2)}`});
      if(peakP!=null&&sigType!=="ACCUMULATION")markers.push({p:peakP,x:xOf(peakP),cls:"mk-peak",side:"top",txt:`突破高点 ${peakP.toFixed(2)}`});
      markers.push({p:closeP,x:xOf(closeP),cls:"mk-close",side:"top",txt:`现价 ${closeP.toFixed(2)}`,isClose:true});
      const layoutSide=(list,minGap)=>{
        const sorted=list.slice().sort((a,b)=>a.x-b.x);
        sorted.forEach(m=>{m.lx=Math.max(padL+36,Math.min(W-padR-36,m.x));});
        for(let i=1;i<sorted.length;i++){if(sorted[i].lx-sorted[i-1].lx<minGap)sorted[i].lx=sorted[i-1].lx+minGap;}
        for(let i=sorted.length-1;i>=1;i--){if(sorted[i].lx>W-padR-30)sorted[i].lx=W-padR-30;if(sorted[i].lx-sorted[i-1].lx<minGap)sorted[i-1].lx=sorted[i].lx-minGap;}
      };
      layoutSide(markers.filter(m=>m.side==="top"),92);
      layoutSide(markers.filter(m=>m.side==="bot"),92);
      const mkSvg=markers.map(m=>{
        const yLbl=m.side==="top"?20:85;
        const yStem=m.side==="top"?railY-14:railY+14;
        const guide=Math.abs(m.lx-m.x)>2?`<path class="sig-ld-stem ${m.cls}" d="M${m.x.toFixed(1)},${(m.side==="top"?railY-5:railY+5)} L${m.x.toFixed(1)},${yStem} L${m.lx.toFixed(1)},${(m.side==="top"?yLbl+5:yLbl-10)}"/>`:`<line class="sig-ld-stem ${m.cls}" x1="${m.x.toFixed(1)}" y1="${(m.side==="top"?railY-5:railY+5)}" x2="${m.x.toFixed(1)}" y2="${(m.side==="top"?yLbl+5:yLbl-10)}"/>`;
        if(m.isClose){
          const pw=74,ph=18,px=m.lx-pw/2,py=yLbl-13;
          return `${guide}<circle class="sig-ld-halo" cx="${m.x.toFixed(1)}" cy="${railY}" r="8"/><circle class="sig-ld-close" cx="${m.x.toFixed(1)}" cy="${railY}" r="4"/><g class="sig-ld-pill"><rect x="${px.toFixed(1)}" y="${py.toFixed(1)}" width="${pw}" height="${ph}" rx="4"/><text x="${m.lx.toFixed(1)}" y="${(yLbl-1).toFixed(1)}" text-anchor="middle">${esc(m.txt)}</text></g>`;
        }
        return `${guide}<circle class="sig-ld-dot ${m.cls}" cx="${m.x.toFixed(1)}" cy="${railY}" r="3.2"/><text class="sig-ld-lbl ${m.cls}" x="${m.lx.toFixed(1)}" y="${yLbl}" text-anchor="middle">${esc(m.txt)}</text>`;
      }).join("");
      const winLegend=!hasWinBounds?'<span class="muted">窗口待前复权日线核验</span>':sigType==="BREAKOUT"?'<span><i class="lg-breakout"></i>突破推进</span><span><i class="lg-win-ref"></i>滚动回踩参考</span>':sigType==="RETEST"?'<span><i class="lg-win-retest"></i>回踩承接窗口</span>':'<span><i class="lg-win-accum"></i>蓄力观察窗口</span>';
      return `<div class="sig-ladder-wrap"><div class="sig-ld-legend">${winLegend}<span><i class="lg-inv"></i>结构失效区</span></div><svg class="sig-ladder-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="双锚点与观察窗口标尺"><rect class="sig-ld-track" x="${padL}" y="${railY-2}" width="${railW}" height="4" rx="2"/>${zones.join("")}${mkSvg}</svg></div>`;
    };

    const vcr=row.volatility_contraction_ratio;
    const vcrText=vcr!=null?`${Number(vcr).toFixed(2)}x${Number(vcr)<=0.85?" 收窄":""}`:"—";
    const volMetricLabel=isPendingData?"日线量能核验":sigType==="RETEST"?"回踩/突破均量":sigType==="BREAKOUT"?"突破波段量比":"5/20量比 / 当日量比";
    const volMetricVal=isPendingData?"待确认":sigType==="RETEST"?(row.retest_volume_ratio!=null?`${(Number(row.retest_volume_ratio)*100).toFixed(0)}%`:"—"):sigType==="BREAKOUT"?(row.limit_up_exempt?"封板豁免":row.wave_volume_ratio!=null?`${vcpNumber(row.wave_volume_ratio,2)}x`:"—"):`${vcpNumber(row.volume_dry_up,2)}x / ${vcpNumber(row.vol_ratio,2)}x`;
    const factsTitle=isPendingData?"待确认状态与固定锚点":sigType==="BREAKOUT"?"突破状态特征":sigType==="RETEST"?"回踩承接特征":"蓄力状态特征";
    const factItems=Array.isArray(row.signal_facts)?row.signal_facts:(Array.isArray(row.quality_components)?row.quality_components.map(c=>({label:c.label,value:`${vcpNumber(c.score,1)}/${vcpNumber(c.max,0)}`,detail:c.detail,tone:"neutral"})):[]);
    const factCards=factItems.map(item=>`<div class="sig-fact-card${item.tone==="good"?" is-good":""}"><div class="sig-fact-top"><span>${esc(item.label)}</span><b>${esc(item.value||"—")}</b></div><p>${esc(item.detail||"—")}</p></div>`).join("");
    const evidenceHtml=(Array.isArray(row.signal_evidence)?row.signal_evidence:[]).map(line=>`<li>${esc(line)}</li>`).join("");
    const envRange=row.environment_summary?`<span class="sig-env-ref">${esc(row.environment_summary)}</span>`:"";

    $("signals-detail").innerHTML=`
      <div class="vcp-detail-head">
        <div class="vcp-detail-title"><h3>${esc(row.name)}</h3>${codeCopyHtml}</div>
        <div class="signal-primary-tags"><span class="status-pill ${statusCls}">${esc(statusTxt)}</span>${row.limit_up_exempt?'<span class="sig-exempt-pill">封板缩量豁免</span>':""}${row.data_incomplete?'<span class="signal-financial-pill financial-unverified">日线待确认</span>':""}<span class="signal-source-pill source-${sourceTone}">来源 · ${esc(row.source_label||"待确认")}</span></div>
      </div>
      <section class="vcp-deck-card sig-window-deck">
        <div class="vcp-deck-head"><span class="vcp-deck-title">固定双锚点与观察窗口</span><span class="vcp-deck-sub">${esc(ladderMeta)}</span></div>
        <div class="sig-anchor-strip">
          <div class="sig-anchor-box is-invalid"><span>结构失效位 · 固定</span><b>${vcpNumber(invP,2)}</b><small>距现价 ${signedPct(row.distance_invalid_pct,1)} · 收盘跌破失效</small></div>
          <div class="sig-anchor-box is-pivot"><span>结构突破位 · Pivot</span><b>${vcpNumber(pivotP,2)}</b><small>距现价 ${signedPct(row.distance_pivot_pct,1)} · 整轮固定上沿</small></div>
          <div class="sig-anchor-box is-window tone-${sigType.toLowerCase()}"><span>${esc(winTitle)}</span><b>${hasWinBounds?`${winLo.toFixed(2)} – ${winHi.toFixed(2)}`:"待确认"}</b><small>${esc(winSub)}</small></div>
        </div>
        ${buildWindowLadder()}
        <div class="sig-win-metrics">
          ${metric("当前收盘",vcpNumber(row.close,2))}
          ${metric("MA20 / MA60",`${vcpNumber(row.MA20,2)} / ${vcpNumber(row.MA60,2)}`)}
          ${metric(volMetricLabel,volMetricVal)}
          ${metric("近3日波动 / ATR14",vcrText,vcr!=null&&Number(vcr)<=0.85?"is-tight":"")}
          ${metric("结构阶段 / 轮次",`${esc(row.model2_stage||"—")} · ${row.contraction_count||0}段`)}
          ${metric("VCP 结构分",`${vcpNumber(row.structure_score,0)} 分`,"is-pivot")}
        </div>
        <p class="sig-window-footnote">${esc(row.window_rule_note||"")}</p>
      </section>
      <section class="vcp-deck-card sig-quality-deck">
        <div class="vcp-deck-head"><span class="vcp-deck-title">${factsTitle}</span><span class="vcp-deck-sub">客观量价与波动事实 · 按结构分排序</span></div>
        <div class="sig-fact-grid">${factCards||"<p class='muted'>暂无状态特征</p>"}</div>
        ${evidenceHtml?`<ul class="sig-evidence-list">${evidenceHtml}</ul>`:""}
      </section>
      <section class="vcp-deck-card sig-env-deck">
        <div class="vcp-deck-head"><span class="vcp-deck-title">环境与风险背景</span>${envRange}</div>
        <div class="signal-detail-tags">${group("市场板块",marketHtml+sectorHtml)}${group("财务提示",financialHtml)}${technicalHtml?group("技术风险",technicalHtml,"signal-tag-technical"):""}</div>
      </section>
      <section class="vcp-deck-card sig-capital-deck">
        <div class="vcp-deck-head"><span class="vcp-deck-title">资金验证</span></div>
        ${capitalHtml}
      </section>`;
    return;
  }

  // Legacy historical signal packet fallback (dates before signal_window_v1)
  const reasons=(row.setup_reasons||[]).filter(Boolean),actual=row.signal_kind==="TRIGGERED",components=row.setup_score_components||{},base=Number(components.structure_base??row.setup_structure_base??0),typeScore=Number(components.action_type_base??({PULLBACK_BUY:6,BREAKOUT_BUY:10,RETEST_BUY:15}[row.setup_signal]||0)),pattern=Number(row.setup_pattern_score)||0,quality=Number(components.action_quality_score??Math.max(0,pattern-typeScore)),risk=Number(components.risk_adjust??(actual?(Number(row.setup_score)||0)-base-pattern:0));
  const status=actual?"当日触发":row.plan_action==="FOLLOW"?"次日延续计划":"次日新计划";
  const scoreHeadSub=actual?`买点分 ${vcpNumber(row.setup_score,0)} = 结构 ${base} + 动作 ${pattern} + 风险 ${risk>=0?`+${risk}`:risk}`:`结构分 ${vcpNumber(row.structure_score,0)} · 最高潜在 ${esc(row.setup_quality||"—")} 级`;
  const scoreHtml=actual?`<div class="signal-score-grid"><div><span>结构基础</span><b>${base}</b></div><div><span>类型基础分</span><b>${typeScore}</b></div><div><span>动作质量分</span><b>${quality}</b></div><div><span>风险修正</span><b class="${risk>0?"is-up":risk<0?"is-down":""}">${risk>=0?`+${risk}`:risk}</b></div></div>`:`<div class="signal-score-grid"><div><span>结构分</span><b>${vcpNumber(row.structure_score,0)}</b></div><div><span>最高潜在等级</span><b>${esc(row.setup_quality||"—")}</b></div><div><span>计划优先级</span><b>${esc(row.plan_priority||"—")}</b></div><div><span>计划动作</span><b>${esc(row.plan_action==="FOLLOW"?"延续跟踪":row.plan_action==="NEW"?"新计划":row.plan_action||"—")}</b></div></div>`;
  const conditionHtml=actual?`<p class="sig-trigger-line">${signalPlanText(row)}</p>`:`<div class="signal-plan-grid"><div><span>普通触发价</span><b>${vcpNumber(row.trigger_price_low,2)} – ${vcpNumber(row.trigger_price_high,2)}</b></div><div><span>普通触发量</span><b>${esc(row.plan_volume_text||"—")}</b></div><div><span>A级价格区</span><b class="is-ideal">${vcpNumber(row.ideal_price_low,2)} – ${vcpNumber(row.ideal_price_high,2)}</b></div><div><span>A级量能</span><b>${esc(row.ideal_volume_text||"—")}</b></div><div><span>失效价</span><b class="is-invalid">${vcpNumber(row.invalid_price,2)}</b></div><div><span>计划类型</span><b>${esc(row.plan_action==="FOLLOW"?"延续参与":"首次触发")}</b></div></div>`;
  const closeP=num(row.close),ma20P=num(row.MA20),pivotP=num(row.pivot_price),supP=num(row.support_price),invP=num(row.invalid_price);
  const trigLo=num(row.trigger_price_low),trigHi=num(row.trigger_price_high),idealLo=num(row.ideal_price_low),idealHi=num(row.ideal_price_high);
  const distInvVal=closeP&&invP?((invP/closeP-1)*100):null;
  const distInvText=distInvVal!=null?(distInvVal<=0?`回撤至失效 ${distInvVal.toFixed(1)}%`:`低于失效 ${((closeP/invP-1)*100).toFixed(1)}%`):"";
  const rawPivotDist=row.pivot_distance!=null&&row.pivot_distance!==""&&Number.isFinite(Number(row.pivot_distance))?Number(row.pivot_distance):null;
  const distPivotVal=rawPivotDist!=null?rawPivotDist:(closeP&&pivotP?((closeP/pivotP-1)*100):null);
  const distPivotText=distPivotVal!=null?`距Pivot ${distPivotVal>0?"+":""}${distPivotVal.toFixed(1)}%`:"";
  const ladderMeta=[distInvText,distPivotText].filter(Boolean).join(" · ");
  const buildPriceLadder=()=>{
    const pts=[closeP,ma20P,pivotP,supP,invP,trigLo,trigHi,idealLo,idealHi].filter(v=>v!=null);
    if(pts.length<2||closeP==null)return "";
    const minP=Math.min(...pts),maxP=Math.max(...pts),span=Math.max(maxP-minP,closeP*0.06);
    const lo=minP-span*0.14,hi=maxP+span*0.14,W=700,H=96,padL=34,padR=34,railY=50,railW=W-padL-padR;
    const xOf=(p)=>padL+((p-lo)/(hi-lo||1))*railW;
    const zones=[];
    if(invP!=null){const ix=xOf(invP);zones.push(`<rect class="sig-ld-danger" x="${padL}" y="${railY-5}" width="${Math.max(0,ix-padL).toFixed(1)}" height="10" rx="3"/>`);}
    if(trigLo!=null&&trigHi!=null&&trigHi>trigLo){const x1=xOf(trigLo),x2=xOf(trigHi);zones.push(`<rect class="sig-ld-trig" x="${x1.toFixed(1)}" y="${railY-7}" width="${Math.max(6,x2-x1).toFixed(1)}" height="14" rx="4"/>`);}
    if(idealLo!=null&&idealHi!=null&&idealHi>idealLo){const x1=xOf(idealLo),x2=xOf(idealHi);zones.push(`<rect class="sig-ld-ideal" x="${x1.toFixed(1)}" y="${railY-5}" width="${Math.max(5,x2-x1).toFixed(1)}" height="10" rx="3"/>`);}
    const markers=[];
    if(invP!=null)markers.push({p:invP,x:xOf(invP),cls:"mk-inv",side:"bot",txt:`失效 ${invP.toFixed(2)}`});
    if(supP!=null&&ma20P!=null&&Math.abs(supP-ma20P)/closeP<0.004){markers.push({p:supP,x:xOf(supP),cls:"mk-sup",side:"bot",txt:`支撑/MA20 ${supP.toFixed(2)}`});}else{if(supP!=null)markers.push({p:supP,x:xOf(supP),cls:"mk-sup",side:"bot",txt:`支撑 ${supP.toFixed(2)}`});if(ma20P!=null)markers.push({p:ma20P,x:xOf(ma20P),cls:"mk-ma20",side:"bot",txt:`MA20 ${ma20P.toFixed(2)}`});}
    if(pivotP!=null)markers.push({p:pivotP,x:xOf(pivotP),cls:"mk-pivot",side:"top",txt:`Pivot ${pivotP.toFixed(2)}`});
    markers.push({p:closeP,x:xOf(closeP),cls:"mk-close",side:"top",txt:`现价 ${closeP.toFixed(2)}`,isClose:true});
    const layoutSide=(list,minGap)=>{const sorted=list.slice().sort((a,b)=>a.x-b.x);sorted.forEach(m=>{m.lx=Math.max(padL+32,Math.min(W-padR-32,m.x));});for(let i=1;i<sorted.length;i++){if(sorted[i].lx-sorted[i-1].lx<minGap)sorted[i].lx=sorted[i-1].lx+minGap;}for(let i=sorted.length-1;i>=1;i--){if(sorted[i].lx>W-padR-26)sorted[i].lx=W-padR-26;if(sorted[i].lx-sorted[i-1].lx<minGap)sorted[i-1].lx=sorted[i].lx-minGap;}};
    layoutSide(markers.filter(m=>m.side==="top"),86);layoutSide(markers.filter(m=>m.side==="bot"),86);
    const mkSvg=markers.map(m=>{const yLbl=m.side==="top"?20:84,yStem=m.side==="top"?railY-14:railY+14,guide=Math.abs(m.lx-m.x)>2?`<path class="sig-ld-stem ${m.cls}" d="M${m.x.toFixed(1)},${(m.side==="top"?railY-5:railY+5)} L${m.x.toFixed(1)},${yStem} L${m.lx.toFixed(1)},${(m.side==="top"?yLbl+5:yLbl-10)}"/>`:`<line class="sig-ld-stem ${m.cls}" x1="${m.x.toFixed(1)}" y1="${(m.side==="top"?railY-5:railY+5)}" x2="${m.x.toFixed(1)}" y2="${(m.side==="top"?yLbl+5:yLbl-10)}"/>`;if(m.isClose){const pw=74,ph=18,px=m.lx-pw/2,py=yLbl-13;return `${guide}<circle class="sig-ld-halo" cx="${m.x.toFixed(1)}" cy="${railY}" r="8"/><circle class="sig-ld-close" cx="${m.x.toFixed(1)}" cy="${railY}" r="4"/><g class="sig-ld-pill"><rect x="${px.toFixed(1)}" y="${py.toFixed(1)}" width="${pw}" height="${ph}" rx="4"/><text x="${m.lx.toFixed(1)}" y="${(yLbl-1).toFixed(1)}" text-anchor="middle">${esc(m.txt)}</text></g>`;}return `${guide}<circle class="sig-ld-dot ${m.cls}" cx="${m.x.toFixed(1)}" cy="${railY}" r="3.2"/><text class="sig-ld-lbl ${m.cls}" x="${m.lx.toFixed(1)}" y="${yLbl}" text-anchor="middle">${esc(m.txt)}</text>`;}).join("");
    const legendHtml=(trigLo!=null&&trigHi!=null)?`<div class="sig-ld-legend"><span><i class="lg-trig"></i>普通触发区</span>${idealLo!=null&&idealHi!=null?'<span><i class="lg-ideal"></i>A级理想区</span>':""}<span><i class="lg-inv"></i>失效区</span></div>`:"";
    return `<div class="sig-ladder-wrap">${legendHtml}<svg class="sig-ladder-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="关键价位标尺"><rect class="sig-ld-track" x="${padL}" y="${railY-2}" width="${railW}" height="4" rx="2"/>${zones.join("")}${mkSvg}</svg></div>`;
  };
  const additionalReasons=priorBreakoutReasons(row),retestContext=row.setup_signal==="RETEST_BUY",additionalRaw=retestContext?row.structure_score:row.prior_breakout_bonus_score,additionalScore=Number(additionalRaw),additionalTag=retestContext?"突破后正在形成新VCP":row.prior_breakout_context_tag,additionalScoreLabel=retestContext?"当前新结构分":"突破前结构分";
  const hasAdditionalScore=additionalRaw!=null&&additionalRaw!==""&&Number.isFinite(additionalScore),additionalText=hasAdditionalScore?`${additionalTag} · ${additionalScoreLabel} ${vcpNumber(additionalScore,0)}`:additionalTag;
  const additionalHtml=row.prior_breakout_context_tag?`<span class="signal-additional-pill" title="${esc(additionalReasons.join("；")||"量价附加参考")}">${esc(additionalText)}</span>`:"";
  const factor=`${Math.round(Number(row.environment_factor||0)*100)}%`;
  const rangeText=values=>Array.isArray(values)&&values.length===2?(Number(values[1])<=0?"观察":Number(values[0])<=0?`≤${vcpNumber(values[1],0)}%`:`${vcpNumber(values[0],0)}%-${vcpNumber(values[1],0)}%`):"—";
  const breakdown=row.position_guidance_mode==="MARKET_RANGE_SECTOR_GATE"?`市场配置 ${rangeText(row.market_position_range)} · 板块资格 ${row.sector_eligible?"通过":"未通过或待确认"}`:(row.signal_kind==="PLAN"?`若A级触发 ${rangeText(row.plan_position_a)} · 若B级触发 ${rangeText(row.plan_position_b)} · 市场×板块阶段系数 ${factor}`:`${row.base_position?`买点基础 ${rangeText(row.base_position)} · `:""}市场×板块阶段系数 ${factor}`);
  const summary = row.signal_kind === "PLAN"
    ? `${row.plan_reason || "次日买点计划"}，最高潜在${row.setup_quality || "—"}级；仅当上方量价条件同时满足时才转为实际买点。`
    : `${signalTypeLabel(row.setup_signal)}已在当日触发，${row.reason || "请结合上方量价参考与失效位跟踪。"}${row.previous_plan_hit ? "；前一交易日已有同类型计划。" : ""}`;
  const isActionable=row.position_status==="ACTIONABLE"||row.position_status==="PLAN_CONDITIONAL";
  $("signals-detail").innerHTML=`
    <div class="vcp-detail-head">
      <div class="vcp-detail-title"><h3>${esc(row.name)}</h3>${codeCopyHtml}</div>
      <div class="signal-primary-tags"><span class="status-pill ${actual?"status-triggered":"status-early"}">${status}</span>${row.previous_plan_hit?`<span class="sig-prev-hit" title="计划日 ${esc(row.previous_plan_source_date||"—")}">前日计划命中</span>`:""}<span class="signal-source-pill source-${sourceTone}">来源 · ${esc(row.source_label||"待确认")}</span></div>
    </div>
    <section class="sig-decision-deck">
      <div class="sig-decision-top">
        <div class="signal-position-advice ${isActionable?"position-active":"position-observe"}"><span>${row.signal_kind==="PLAN"?"条件仓位预案":"仓位建议"}</span><b>${esc(row.position_advice||"观察")}</b><p>${esc(breakdown)}</p><small>${esc(row.position_reason||"")}</small></div>
        <div class="sig-setup-kv"><div><span>买点类型</span><b>${esc(signalTypeLabel(row.setup_signal))}</b></div><div><span>结构阶段</span><b>${esc(row.structure_stage||row.model2_stage||"—")}</b></div></div>
      </div>
      <div class="signal-detail-tags">${group("市场板块",marketHtml+sectorHtml)}${group("财务提示",financialHtml)}${additionalHtml?group("附加信息",additionalHtml,"signal-tag-additional"):""}${technicalHtml?group("技术风险",technicalHtml,"signal-tag-technical"):""}</div>
    </section>
    <section class="vcp-deck-card sig-price-deck">
      <div class="vcp-deck-head"><span class="vcp-deck-title">${actual?"参考触发条件与价位":"次日触发条件与价位"}</span>${ladderMeta?`<span class="vcp-deck-sub">${esc(ladderMeta)}</span>`:""}</div>
      ${buildPriceLadder()}
      <div class="sig-cond-wrap">${conditionHtml}</div>
      <div class="signal-reference-grid">${metric("当前价格",vcpNumber(row.close,2))}${metric("MA20 / MA60",`${vcpNumber(row.MA20,2)} / ${vcpNumber(row.MA60,2)}`)}${metric("Pivot",vcpNumber(row.pivot_price,2),"is-pivot")}${metric("支撑 / 失效位",`${supP!=null?supP.toFixed(2):"—"} / ${invP!=null?invP.toFixed(2):"—"}`)}${metric("距 Pivot",`${vcpNumber(row.pivot_distance)}%`)}${metric("距 MA20",`${vcpNumber(row.distance_ma20)}%`)}${metric("当日 / 20日均量",`${vcpVolume(row.volume)} / ${vcpVolume(row.vol_ma20)}`)}${metric("当日量比 / 5/20量比",`${vcpNumber(row.vol_ratio,2)}x / ${vcpNumber(row.volume_dry_up,2)}x`)}</div>
    </section>
    <section class="vcp-deck-card sig-capital-deck">
      <div class="vcp-deck-head"><span class="vcp-deck-title">资金验证</span></div>
      ${capitalHtml}
    </section>
    <section class="vcp-deck-card sig-score-deck">
      <div class="vcp-deck-head"><span class="vcp-deck-title">${actual?"买点评分组成":"计划质量"}</span><span class="vcp-deck-sub">${esc(scoreHeadSub)}</span></div>
      ${scoreHtml}
      <p class="sig-summary-foot">${esc(summary)}</p>
    </section>`;
}

const renderSignalDetailContent = renderSignalDetail;
renderSignalDetail = function (row) {
  renderSignalDetailContent(row);
};

function renderDetail(row) {
  const history = historyFor(row.block_name);
  const leaders = (context.sector_leaders || {})[`${currentKind}:${row.block_name}`] || [];
  const rpsLabel = currentKind.startsWith("industry_") ? "行业RPS" : "市场RPS";
  const fmtSignedPct = (val, d = 2) => val == null ? "—" : `${Number(val) > 0 ? "+" : ""}${Number(val).toFixed(d)}%`;
  const clampPct = (val) => Math.max(0, Math.min(100, Number(val) || 0));
  const statRow = (label, valueText, opts = {}) => {
    const bar = opts.bar != null ? `<div class="sec-stat-bar ${opts.barTone || "blue"}"><i style="width:${clampPct(opts.bar)}%"></i></div>` : "";
    return `<div class="sec-stat-row"><div><span>${label}</span><b class="${opts.klass || ""}">${valueText}</b></div>${bar}</div>`;
  };
  const leaderRows = leaders.map((leader) => {
    const roleClass = { "领涨": "leader", "趋势核心": "core", "观察": "watch" }[leader.role] || "watch";
    const maTag = `${leader.above_ma20 ? ">20" : "<20"}/${leader.above_ma60 ? ">60" : "<60"}`;
    const rps = currentKind.startsWith("industry_") ? leader.rps20_industry : leader.rps20_market;
    return `<div class="sector-leader"><span class="sector-leader-rank">${String(leader.rank).padStart(2, "0")}</span><div class="sector-leader-name"><div class="sector-leader-top"><b>${esc(leader.name)}</b><small>${esc(leader.code)}</small><span class="leader-role ${roleClass}">${esc(leader.role)}</span></div><div class="sector-leader-meta">${rpsLabel} ${vcpNumber(rps, 0)} · 20日涨 <span class="${cls(leader.return_20)}">${fmtSignedPct(leader.return_20, 1)}</span> · ${maTag} · 20日量比 ${vcpNumber(leader.volume_ratio_20, 2)}x</div></div><div class="sector-leader-score"><b>${vcpNumber(leader.strength_score, 0)}</b><small>强度</small></div></div>`;
  }).join("");
  const basisShort = row.data_status === "READY" ? "点时快照" : row.data_status === "BACKFILL" ? "成分回填" : "历史积累";
  const fullTip = `阶段趋势只作变化提醒，不参与阶段等级或信号放行；加权方向分范围 −1～+1（不是涨跌幅）；${row.data_status === "READY" ? "每日点时快照" : row.data_status === "BACKFILL" ? "当前成分快照回填（非严格点时）" : "历史积累中"}`;
  const trajectoryRows = history.slice(-10).reverse().map((point) => {
    const phaseTxt = point.data_status === "BUILDING" ? "积累" : point.data_status === "BACKFILL" ? "回填" : point.sector_phase === "NONE" ? "观察" : point.sector_phase || "观察";
    return `<tr><td>${point.trade_date}</td><td>#${point.rank_20}</td><td>#${point.rank_5}</td><td>${esc(phaseTxt)}</td><td>${esc(sectorHealthText(point))}</td></tr>`;
  }).join("") || "<tr><td colspan='5' class='muted'>历史积累中</td></tr>";

  const hasCfKey = currentKind === "industry_sw_l2" && Object.prototype.hasOwnProperty.call(row, "capital_flow");
  const rawCf = currentKind === "industry_sw_l2" ? row.capital_flow : null;
  const runDate = context?.meta?.run_date || "";
  const cf = (rawCf && (!rawCf.trade_date || !runDate || rawCf.trade_date === runDate)) ? rawCf : null;
  const cfState = (cf && (cf.base_ok === false || cf.flow_state === "QUALITY_FILTERED")) ? "QUALITY_FILTERED" : cf?.flow_state;
  const syn = cf ? buildSectorCapitalSynthesis(row, cf) : null;
  const cfOutflow = cf?.flow_direction === "OUTFLOW";
  const capFlowBlock = (cf && syn)
    ? `<section class="sec-capital-section">
        <div class="sec-cap-top">
          <div class="sec-cap-title">
            <p class="sec-sub-title">量价资金</p>
            ${capitalState(cfState, "turnover")}
            ${cf.concentrated ? '<span class="capital-state tier-surge" title="Top1个股成交占比>45%，板块信号受单股影响较大">单股主导</span>' : ""}
          </div>
          <div class="sec-cap-nums">
            <span title="近5日全A成交占比相对前20日均值的变化幅度">5日放量 <b class="${cls(cf.share_lift_5v20)}">${capitalSignedPct(cf.share_lift_5v20)}</b></span>
            <i></i>
            <span class="sec-cap-metric">相对承接${relCmfHelpIcon("right")} <b class="${cls(cf.rel_cmf_5d)}">${capitalSignedNum(cf.rel_cmf_5d, 2)}</b></span>
            <i></i>
            <span title="${cfOutflow ? "近5个交易日中相对承接弱于全A的天数" : "近5个交易日中相对承接强于全A的天数"}">${cfOutflow ? "偏弱" : "偏强"} <b>${cfOutflow ? (cf.rel_neg_days_5d ?? 0) : (cf.rel_pos_days_5d ?? 0)}/5日</b></span>
          </div>
        </div>
        <p class="sec-cap-body"><strong class="syn-lead tone-${esc(syn.tone)}">${esc(syn.lead)}</strong>：${esc(syn.detail)}</p>
      </section>`
    : (hasCfKey ? `<section class="sec-capital-section"><div class="sec-cap-top"><div class="sec-cap-title"><p class="sec-sub-title">量价资金</p>${capitalState("INSUFFICIENT", "turnover")}</div><div class="sec-cap-nums"><span class="muted">当日日线量价数据待补</span></div></div></section>` : "");

  $("sector-detail").innerHTML = `
    <div class="sec-detail-head">
      <div>
        <div class="sec-detail-title-row"><h3>${esc(row.block_name)}</h3>${sectorPhaseTag(row)} ${sectorHealthTag(row)}</div>
      </div>
      <div class="sec-detail-badge"><b>${esc(row.sector_policy_tier || "D")}级</b><i>·</i><span>${row.member_count ?? "—"} 股</span></div>
    </div>
    <div class="sec-kpi-strip">
      <div><span>20日排名</span><b>#${row.rank_20}</b><small>前${pct(row.rank_pct_20 * 100, 1)}</small></div>
      <div><span>5日排名</span><b>#${row.rank_5}</b><small>前${pct(row.rank_pct_5 * 100, 1)}</small></div>
      <div title="板块成分股20日中位涨跌幅 − 全A20日中位涨跌幅"><span>20日相对强度</span><b class="${cls(row.relative_strength_20)}">${fmtSignedPct(row.relative_strength_20)}</b></div>
      <div title="板块成分股5日中位涨跌幅 − 全A5日中位涨跌幅"><span>5日相对强度</span><b class="${cls(row.relative_strength_5)}">${fmtSignedPct(row.relative_strength_5)}</b></div>
    </div>
    ${capFlowBlock}
    <div class="sec-telemetry-split">
      <div>
        <p class="sec-sub-title">收益与参与</p>
        ${statRow("20日中位收益", fmtSignedPct(row.return_20), { klass: cls(row.return_20) })}
        ${statRow("5日上涨扩散", pct(row.up_breadth_5, 1), { bar: row.up_breadth_5, barTone: "warm" })}
        ${statRow("今日参与度", pct(row.up_breadth, 1), { bar: row.up_breadth, barTone: "warm" })}
        ${statRow("量能活跃", `${Number(row.volume_activity).toFixed(2)}x`)}
      </div>
      <div>
        <p class="sec-sub-title">趋势扩散</p>
        ${statRow("站上 MA20", pct(row.above_ma20_ratio, 1), { bar: row.above_ma20_ratio, barTone: "blue" })}
        ${statRow("站上 MA60", pct(row.above_ma60_ratio, 1), { bar: row.above_ma60_ratio, barTone: "blue" })}
        ${statRow("60日新高", pct(row.new_high_ratio, 1))}
        ${statRow("强势股密度", pct(row.strong_stock_density, 1))}
      </div>
    </div>
    ${leaderRows ? `<section class="sector-leaders"><p class="sec-sub-title">板块强势股 <span>Top 3</span></p>${leaderRows}</section>` : ""}
    <div class="sec-traj-block">
      <p class="sec-sub-title">近期阶段轨迹 <span>最新 10 日</span></p>
      <table class="detail-history"><thead><tr><th>日期</th><th>20日排名</th><th>5日排名</th><th>阶段</th><th>趋势</th></tr></thead><tbody>${trajectoryRows}</tbody></table>
      <p class="sec-detail-foot" title="${esc(fullTip)}">方向分 ${vcpNumber(row.sector_health_score, 2)} · ${basisShort} ${history.length}/20日</p>
    </div>`;
}

function loadBacktestContext(date) {
  return loadScriptContext("QUANT_DASHBOARD_BACKTEST_CONTEXTS", date, `data/${monthPath(date)}/backtest_context_${date}.js`, `未找到 ${date} 的策略回测数据`);
}
async function loadBacktest(date) {
  try { const loaded = await loadBacktestContext(date); if (activeModule !== "backtest" || $("date-select").value !== date) return; if (!loaded) throw new Error(`缺少 ${date} 的回测数据`); backtestContext = loaded; const windows=backtestContext.sample_windows||[]; if(windows.length&&!windows.some(row=>row.id===backtestSampleWindow))backtestSampleWindow=backtestContext.meta?.default_sample_window||windows[0].id; const structure=backtestContext.structure_evaluation||{}, structureWindows=structure.sample_windows||[]; if(structureWindows.length&&!structureWindows.some(row=>row.id===backtestStructureWindow))backtestStructureWindow=structure.default_sample_window||structureWindows[0].id; backtestStructurePage=1; renderBacktest(); }
  catch (error) { if (activeModule !== "backtest" || $("date-select").value !== date) return; $("backtest-meta").textContent = "当前日期尚未发布回测数据"; $("backtest-summary").innerHTML = ""; $("backtest-window-tabs").innerHTML = ""; $("backtest-table").innerHTML = `<caption class="muted">${esc(error.message)}</caption>`; ["backtest-structure-summary", "backtest-structure-filters", "backtest-structure-window-tabs", "backtest-structure-table", "backtest-structure-pagination", "backtest-structure-stage-table", "backtest-lifecycle-summary", "backtest-lifecycle-setup-table", "backtest-lifecycle-grade-table", "backtest-lifecycle-maturity-table", "backtest-lifecycle-table", "backtest-event-table", "backtest-grade-table", "backtest-maturity-table", "backtest-condition-table"].forEach((id) => $(id).innerHTML = ""); }
}
function backtestReturn(value) {
  if (value == null) return `<span class="backtest-pending">—</span>`;
  const number = Number(value);
  return `<span class="backtest-return ${cls(number)}">${number > 0 ? "+" : ""}${number.toFixed(2)}%</span>`;
}
function backtestStat(value, suffix = "") { return value == null ? "—" : `${Number(value).toFixed(1)}${suffix}`; }
function backtestShortDate(value) { return value ? esc(String(value).slice(5)) : "—"; }
function backtestSetupLabel(value) { return ({ PULLBACK: "回踩", BREAKOUT: "突破", RETEST: "回踩确认" })[value] || esc(value || "—"); }
function backtestStageLabel(value) { return ({VCP_EARLY:"早期",VCP_FORMING:"形成期",VCP_MATURE:"成熟",VCP_TIGHT:"紧凑"})[value]||esc(value||"—"); }
function backtestBreakout(row) {
  if (!row.breakout_time) return '<span class="backtest-pending">无</span>';
  const [date, offset] = String(row.breakout_time).split(" · ");
  return `<b>${backtestShortDate(date)}</b><small>${esc(offset || "")}${offset ? " · " : ""}${backtestReturn(row.breakout_return)}</small>`;
}
function renderBacktestGroupTable(id, groups) {
  const cells = (stats, horizon) => { const item = stats?.[String(horizon)] || {}; return `<td>${item.samples || 0}</td><td class="${cls(item.avg_return)}">${backtestStat(item.avg_return, "%")}</td><td>${backtestStat(item.win_rate, "%")}</td>`; };
  $(id).innerHTML = `<thead><tr><th rowspan="2">状态</th><th colspan="3">5日</th><th colspan="3">10日</th><th colspan="3">20日</th></tr><tr><th>样本</th><th>平均</th><th>胜率</th><th>样本</th><th>平均</th><th>胜率</th><th>样本</th><th>平均</th><th>胜率</th></tr></thead><tbody>${(groups || []).map((row) => `<tr><td>${esc(row.group)}</td>${cells(row.horizons, 5)}${cells(row.horizons, 10)}${cells(row.horizons, 20)}</tr>`).join("") || "<tr><td colspan='10' class='muted'>当前窗口暂无可分组事件</td></tr>"}</tbody>`;
}
function backtestWindow() {
  const windows=backtestContext.sample_windows||[];
  if(windows.length)return windows.find(row=>row.id===backtestSampleWindow)||windows[0];
  return {id:"LEGACY",label:"历史数据",events:backtestContext.events||[],summary:backtestContext.summary||{},setup_profiles:backtestContext.setup_profiles||[],setup_groups:backtestContext.setup_groups||[]};
}
function backtestProfile(window) {
  const profiles=window.setup_profiles||[];
  return profiles.find(row=>row.setup_family===backtestFilter)||{
    setup_family:backtestFilter,
    events:(window.events||[]).filter(row=>backtestFilter==="ALL"||row.setup_family===backtestFilter).length,
    baseline:backtestFilter==="ALL"?(window.summary||{}).horizons||{}:{},
    grade_groups:backtestContext.grade_groups||[],
    maturity_groups:backtestContext.maturity_groups||[],
    condition_evaluations:[]
  };
}
function backtestDelta(value) {
  if(value==null)return "—";
  const number=Number(value);
  return `<span class="${cls(number)}">${number>0?"+":""}${number.toFixed(1)}pct</span>`;
}
function backtestSampleStatus(value) {
  const labels={INSUFFICIENT:"样本不足",PRELIMINARY:"初步观察",STABILITY_WATCH:"稳定性观察"};
  return `<span class="backtest-sample-status status-${String(value||"INSUFFICIENT").toLowerCase()}">${labels[value]||"样本不足"}</span>`;
}
function renderBacktestConditions(profile, window) {
  const horizon=String(backtestConditionHorizon), groups={market:"市场",sector:"板块",capital:"资金"};
  $("backtest-horizon-tabs").innerHTML=[5,10,20].map(value=>`<button class="${value===backtestConditionHorizon?"active":""}" data-horizon="${value}">${value}日</button>`).join("");
  $("backtest-horizon-tabs").querySelectorAll("button").forEach(button=>button.onclick=()=>{backtestConditionHorizon=Number(button.dataset.horizon);renderBacktest();});
  const rows=profile.condition_evaluations||[];
  $("backtest-condition-table").innerHTML=`<thead><tr><th>类别</th><th>观察维度</th><th>可参与基准</th><th>强势确认</th><th>保留率</th><th>强势胜率</th><th>胜率提升</th><th>平均收益提升</th><th>中性组平均</th><th>赢家遗漏</th><th>弱势对照</th><th>样本状态</th></tr></thead><tbody>${rows.map(row=>{const item=row.horizons?.[horizon]||{};return `<tr><td><span class="backtest-condition-category category-${esc(row.category)}">${esc(groups[row.category]||row.category)}</span></td><td><b>${esc(row.label)}</b></td><td>${item.baseline_samples||0}${item.unavailable_samples?`<small class="backtest-unavailable">${item.unavailable_samples}条待确认</small>`:""}</td><td>${item.retained_samples||0}</td><td>${backtestStat(item.retention_rate,"%")}</td><td>${backtestStat(item.retained_win_rate,"%")}</td><td>${backtestDelta(item.win_rate_lift)}</td><td>${backtestDelta(item.avg_return_lift)}</td><td>${backtestReturn(item.neutral_avg_return)}</td><td>${item.missed_winners||0}${item.missed_winner_rate==null?"":` / ${backtestStat(item.missed_winner_rate,"%")}`}</td><td>${item.weak_samples||0} / ${backtestReturn(item.weak_avg_return)}</td><td>${backtestSampleStatus(item.sample_status)}</td></tr>`;}).join("")||"<tr><td colspan='12' class='muted'>该历史数据包尚未包含条件价值评价；重新发布后即可查看</td></tr>"}</tbody>`;
  const start=backtestContext.meta.capital_observation_start_date;
  const sectorBackfilled=(window.events||[]).filter(row=>row.sector_history_basis==="current_snapshot_backfill"||row.sector_membership_basis==="earliest_available_backfill").length;
  const sectorNote=sectorBackfilled?`板块历史回填 ${sectorBackfilled} 条，使用同日状态但行业成分为非严格点时口径。`:"";
  const capitalNote=start?`资金观察自 ${start} 起；更早资金行只用于首个观察日的状态窗口，不作为独立回测样本。`:"历史数据包尚未记录资金观察起点。";
  $("backtest-condition-note").textContent=[sectorNote,capitalNote].filter(Boolean).join(" ");
}
function renderBacktestStructures() {
  const evaluation=backtestContext.structure_evaluation||{}, windows=evaluation.sample_windows||[];
  const window=windows.find(row=>row.id===backtestStructureWindow)||windows[0];
  if(!window){$("backtest-structure-summary").innerHTML="";$("backtest-structure-filters").innerHTML="";$("backtest-structure-window-tabs").innerHTML="";$("backtest-structure-table").innerHTML="<caption class='muted'>该历史数据包尚未包含VCP结构入选回测</caption>";$("backtest-structure-pagination").innerHTML="";$("backtest-structure-stage-table").innerHTML="";return;}
  const summary=window.summary||{}, allRows=window.events||[], filteredRows=backtestStructureStage==="ALL"?allRows:allRows.filter(row=>row.initial_stage===backtestStructureStage);
  const rows=[...filteredRows].sort((left,right)=>Number(left.return_5d==null)-Number(right.return_5d==null)||String(right.selection_date||"").localeCompare(String(left.selection_date||""))||String(left.code||"").localeCompare(String(right.code||"")));
  const stageGroup=(window.stage_groups||[]).find(row=>row.group===backtestStructureStage), horizon=backtestStructureStage==="ALL"?summary.horizons||{}:stageGroup?.horizons||{};
  const matureAge=Number(backtestContext.meta?.window_min_days||5), matureEvents=rows.filter(row=>Number(row.age_days)>=matureAge).length, pendingEvents=rows.length-matureEvents;
  const stageOptions=[["ALL","全部"],["VCP_EARLY","早期"],["VCP_FORMING","形成期"],["VCP_MATURE","成熟"],["VCP_TIGHT","紧凑"],["NONE","阶段缺失"]];
  const pages=Math.max(1,Math.ceil(rows.length/BACKTEST_STRUCTURE_PAGE_SIZE));backtestStructurePage=Math.min(Math.max(1,backtestStructurePage),pages);
  const start=(backtestStructurePage-1)*BACKTEST_STRUCTURE_PAGE_SIZE, pageRows=rows.slice(start,start+BACKTEST_STRUCTURE_PAGE_SIZE);
  const stageLabel=stageOptions.find(row=>row[0]===backtestStructureStage)?.[1]||backtestStageLabel(backtestStructureStage);
  $("backtest-structure-note").textContent=`${window.label} · ${stageLabel} · 入选 ${rows.length} 个结构轮次 · 已满5日 ${matureEvents} · 待观察 ${pendingEvents} · 第 ${backtestStructurePage}/${pages} 页`;
  $("backtest-structure-summary").innerHTML=[["结构轮次",rows.length],["5日平均",horizon["5"]?.avg_return==null?"—":`${Number(horizon["5"].avg_return).toFixed(1)}%`],["5日胜率",horizon["5"]?.win_rate==null?"—":`${Number(horizon["5"].win_rate).toFixed(1)}%`],["10日胜率",horizon["10"]?.win_rate==null?"—":`${Number(horizon["10"].win_rate).toFixed(1)}%`],["20日胜率",horizon["20"]?.win_rate==null?"—":`${Number(horizon["20"].win_rate).toFixed(1)}%`]].map(([label,value])=>`<div><span>${label}</span><b>${value}</b></div>`).join("");
  $("backtest-structure-filters").innerHTML=stageOptions.map(([key,label])=>`<button class="${key===backtestStructureStage?"active":""}" data-stage="${key}">${label}</button>`).join("");
  $("backtest-structure-filters").querySelectorAll("button[data-stage]").forEach(button=>button.onclick=()=>{backtestStructureStage=button.dataset.stage;backtestStructurePage=1;renderBacktestStructures();});
  $("backtest-structure-window-tabs").innerHTML=windows.map(row=>`<button class="${row.id===window.id?"active":""}" data-window="${esc(row.id)}">${esc(row.label)}</button>`).join("");
  $("backtest-structure-window-tabs").querySelectorAll("button[data-window]").forEach(button=>button.onclick=()=>{backtestStructureWindow=button.dataset.window;backtestStructurePage=1;renderBacktestStructures();});
  $("backtest-structure-table").innerHTML=`<thead><tr><th>首次入选</th><th>标的</th><th>入选阶段</th><th>Bloom状态</th><th>结构分</th><th>入选价</th><th>年龄</th><th>5日</th><th>10日</th><th>20日</th></tr></thead><tbody>${pageRows.map(row=>`<tr><td>${backtestShortDate(row.selection_date)}</td><td><b>${esc(row.name)}</b><small>${esc(row.code)}</small></td><td>${backtestStageLabel(row.initial_stage)}</td><td>${esc(row.initial_bloom_status||"—")}</td><td>${row.structure_score==null?"—":Number(row.structure_score).toFixed(0)}</td><td>${row.selection_close==null?"—":Number(row.selection_close).toFixed(2)}</td><td>${Number(row.age_days)}日</td><td>${backtestReturn(row.return_5d)}</td><td>${backtestReturn(row.return_10d)}</td><td>${backtestReturn(row.return_20d)}</td></tr>`).join("")||"<tr><td colspan='10' class='muted'>当前范围没有VCP结构入选事件</td></tr>"}</tbody>`;
  const pageNumbers=[];for(let page=Math.max(1,backtestStructurePage-2);page<=Math.min(pages,backtestStructurePage+2);page++)pageNumbers.push(page);
  $("backtest-structure-pagination").innerHTML=rows.length?`<span>显示 ${start+1}–${Math.min(start+BACKTEST_STRUCTURE_PAGE_SIZE,rows.length)} / ${rows.length}</span><div><button data-page="${backtestStructurePage-1}" ${backtestStructurePage===1?"disabled":""}>上一页</button>${pageNumbers.map(page=>`<button class="${page===backtestStructurePage?"active":""}" data-page="${page}">${page}</button>`).join("")}<button data-page="${backtestStructurePage+1}" ${backtestStructurePage===pages?"disabled":""}>下一页</button></div>`:"";
  $("backtest-structure-pagination").querySelectorAll("button[data-page]").forEach(button=>button.onclick=()=>{backtestStructurePage=Number(button.dataset.page);renderBacktestStructures();});
  renderBacktestGroupTable("backtest-structure-stage-table",(window.stage_groups||[]).map(row=>({...row,group:backtestStageLabel(row.group)})));
}
function backtestLifecycleStatus(value){return {OPEN:"观察中",INVALID_TOUCHED:"曾触止损",INVALID_CONFIRMED:"止损确认",TIMEOUT:"观察结束",AMBIGUOUS:"同日歧义",DATA_INSUFFICIENT:"数据不足"}[value]||value||"—";}
function backtestLifecycleRate(value){return value==null?"—":`${Number(value).toFixed(1)}%`;}
function backtestLifecycleR(value){return value==null?"—":`${Number(value).toFixed(2)}R`;}
function backtestLifecycleHit(row,multiple){const date=row[`hit_${multiple}r_date`],days=row[`hit_${multiple}r_days`];return date?`${backtestShortDate(date)}<small>T+${Number(days)}</small>`:"—";}
function renderBacktestLifecycleGroupTable(id,groups,labeler){
  $(id).innerHTML=`<thead><tr><th>分组</th><th>可评估/全部</th><th>1R前止损</th><th>1R</th><th>1R用时</th><th>2R</th><th>3R</th><th>MFE中位</th><th>MAE中位</th><th>最大回撤中位</th></tr></thead><tbody>${(groups||[]).map(row=>`<tr><td>${esc(labeler(row.group))}</td><td>${row.evaluable_events||0}/${row.events||0}</td><td>${backtestLifecycleRate(row.invalid_confirmed_before_1r_rate)}</td><td>${backtestLifecycleRate(row.hit_1r_rate)}</td><td>${row.avg_hit_1r_days==null?"—":`${Number(row.avg_hit_1r_days).toFixed(1)}日`}</td><td>${backtestLifecycleRate(row.hit_2r_rate)}</td><td>${backtestLifecycleRate(row.hit_3r_rate)}</td><td>${backtestLifecycleR(row.median_mfe_r)}</td><td>${backtestLifecycleR(row.median_mae_r)}</td><td>${backtestLifecycleR(row.median_max_peak_giveback_r)}</td></tr>`).join("")||"<tr><td colspan='10' class='muted'>当前范围没有生命周期样本</td></tr>"}</tbody>`;
}
function renderBacktestLifecycle(){
  const evaluation=backtestContext.lifecycle_evaluation||{}, windows=evaluation.sample_windows||[], window=windows.find(row=>row.id===backtestSampleWindow)||windows[0];
  if(!window){$("backtest-lifecycle-note").textContent="该历史数据包尚未包含生命周期统计";["backtest-lifecycle-summary","backtest-lifecycle-setup-table","backtest-lifecycle-grade-table","backtest-lifecycle-maturity-table","backtest-lifecycle-table"].forEach(id=>$(id).innerHTML="");return;}
  const summary=window.summary||{}, rows=window.events||[];
  $("backtest-lifecycle-note").textContent=`${window.label} · 全部 ${summary.events||0} 条 · 可评估 ${summary.evaluable_events||0} 条 · 数据不足 ${summary.data_insufficient||0} 条`;
  $("backtest-lifecycle-summary").innerHTML=[["可评估",summary.evaluable_events||0],["止损触碰",backtestLifecycleRate(summary.invalid_touched_rate)],["止损确认",backtestLifecycleRate(summary.invalid_confirmed_rate)],["1R前止损确认",backtestLifecycleRate(summary.invalid_confirmed_before_1r_rate)],["达到1R",backtestLifecycleRate(summary.hit_1r_rate)],["达到2R",backtestLifecycleRate(summary.hit_2r_rate)],["达到3R",backtestLifecycleRate(summary.hit_3r_rate)],["MFE中位",backtestLifecycleR(summary.median_mfe_r)],["MAE中位",backtestLifecycleR(summary.median_mae_r)],["最大回撤中位",backtestLifecycleR(summary.median_max_peak_giveback_r)],["初始风险中位",summary.median_initial_risk_pct==null?"—":`${Number(summary.median_initial_risk_pct).toFixed(2)}%`],["同日歧义",`${summary.ambiguous||0}条`]].map(([label,value])=>`<div><span>${label}</span><b>${value}</b></div>`).join("");
  renderBacktestLifecycleGroupTable("backtest-lifecycle-setup-table",window.setup_groups||[],backtestSetupLabel);
  renderBacktestLifecycleGroupTable("backtest-lifecycle-grade-table",window.grade_groups||[],value=>value==="A"?"A类":value==="REGULAR"?"常规":value);
  renderBacktestLifecycleGroupTable("backtest-lifecycle-maturity-table",window.maturity_groups||[],backtestStageLabel);
  $("backtest-lifecycle-table").innerHTML=`<thead><tr><th>买点日</th><th>标的</th><th>买点/等级</th><th>VCP阶段</th><th>状态</th><th>观察</th><th>初始R%</th><th>止损触碰</th><th>止损确认</th><th>1R</th><th>2R</th><th>3R</th><th>MFE</th><th>MAE</th><th>最大回撤</th></tr></thead><tbody>${rows.map(row=>`<tr><td>${backtestShortDate(row.entry_date)}</td><td><b>${esc(row.name||row.code)}</b><small>${esc(row.code)}</small></td><td>${backtestSetupLabel(row.setup_family)}<small>${row.entry_grade==="A"?"A类":row.entry_grade==="REGULAR"?"常规":esc(row.entry_grade||"—")}</small></td><td>${backtestStageLabel(row.maturity_stage)}</td><td>${backtestLifecycleStatus(row.lifecycle_status)}</td><td>T+${Number(row.age_trade_days||0)}</td><td>${row.initial_risk_pct==null?"—":`${Number(row.initial_risk_pct).toFixed(2)}%`}</td><td>${backtestShortDate(row.invalid_touch_date)}</td><td>${backtestShortDate(row.invalid_close_date)}</td><td>${backtestLifecycleHit(row,1)}</td><td>${backtestLifecycleHit(row,2)}</td><td>${backtestLifecycleHit(row,3)}</td><td>${backtestLifecycleR(row.mfe_r)}</td><td>${backtestLifecycleR(row.mae_r)}</td><td>${backtestLifecycleR(row.max_peak_giveback_r)}</td></tr>`).join("")||"<tr><td colspan='15' class='muted'>当前范围没有生命周期样本</td></tr>"}</tbody>`;
}
function renderBacktest() {
  const window=backtestWindow(), summary=window.summary||{}, rows=window.events||[];
  const filtered = backtestFilter === "ALL" ? rows : rows.filter((row) => row.setup_family === backtestFilter), profile=backtestProfile(window);
  const horizon = profile.baseline || summary.horizons || {};
  const profileLabel=backtestFilter==="ALL"?"全部买点":backtestSetupLabel(backtestFilter);
  const sampleSpan=profile.sample_start_date&&profile.sample_end_date?`${profile.sample_start_date}–${profile.sample_end_date}`:"尚无成熟样本";
  $("backtest-meta").textContent = `报告日 ${backtestContext.meta.report_date} · ${window.label} · ${profileLabel}成熟样本 ${profile.events||0} 条 · 买点成立区间 ${sampleSpan}`;
  const windows=backtestContext.sample_windows||[];
  $("backtest-window-tabs").innerHTML=(windows.length?windows:[window]).map(row=>`<button class="${row.id===window.id?"active":""}" data-window="${esc(row.id)}">${esc(row.label)}</button>`).join("");
  $("backtest-window-tabs").querySelectorAll("button").forEach(button=>button.onclick=()=>{backtestSampleWindow=button.dataset.window;renderBacktest();});
  $("backtest-summary").innerHTML = [
    ["统计样本", profile.events || 0],
    ["A类 / 常规", `${(profile.grade_groups||[]).find(row=>row.group==="A")?.events||0} / ${(profile.grade_groups||[]).find(row=>row.group==="REGULAR")?.events||0}`],
    ["5日胜率", horizon["5"]?.win_rate == null ? "—" : `${horizon["5"].win_rate.toFixed(1)}%`],
    ["10日胜率", horizon["10"]?.win_rate == null ? "—" : `${horizon["10"].win_rate.toFixed(1)}%`],
    ["20日胜率", horizon["20"]?.win_rate == null ? "—" : `${horizon["20"].win_rate.toFixed(1)}%`],
  ].map(([label, value]) => `<div><span>${label}</span><b>${value}</b></div>`).join("");
  $("backtest-filters").innerHTML = [["ALL", "全部买点"], ["PULLBACK", "回踩"], ["BREAKOUT", "突破"], ["RETEST", "回踩确认"]].map(([key, label]) => `<button class="${key === backtestFilter ? "active" : ""}" data-filter="${key}">${label}</button>`).join("");
  $("backtest-filters").querySelectorAll("button").forEach((button) => button.onclick = () => { backtestFilter = button.dataset.filter; renderBacktest(); });
  $("backtest-note").textContent = `${window.label}明细 ${filtered.length}/${rows.length} 条；所有板块使用同一成立范围`;
  $("backtest-table").innerHTML = `<thead><tr><th>日期</th><th>标的</th><th>买点</th><th>形态</th><th>成立</th><th>突破</th><th>5日</th><th>10日</th><th>20日</th><th>成立时环境</th><th>计划日资金</th></tr></thead><tbody>${filtered.map((row) => `<tr><td class="backtest-stack"><b>${backtestShortDate(row.entry_date)}</b><small>Plan ${backtestShortDate(row.plan_date)}</small></td><td><b>${esc(row.name)}</b><br><span class="vcp-list-note">${esc(row.code)}</span></td><td class="backtest-stack"><b>${backtestSetupLabel(row.setup_family)}</b><small>${esc(row.entry_grade === "A" ? "A类" : "常规")}</small></td><td class="backtest-stack"><b>${esc(row.maturity_stage)}</b><small>${row.age_days == null ? "—" : `${Number(row.age_days)}日`}</small></td><td class="backtest-stack"><b>${row.signal_close == null ? "—" : Number(row.signal_close).toFixed(2)}</b><small>收盘价</small></td><td class="backtest-stack backtest-breakout">${backtestBreakout(row)}</td><td>${backtestReturn(row.return_5d)}</td><td>${backtestReturn(row.return_10d)}</td><td>${backtestReturn(row.return_20d)}</td><td class="backtest-context"><b>${esc(row.market_state_label || "—")}</b><small>${esc(row.sector_state || "—")} · ${esc(row.sector_name || "—")}</small></td><td class="backtest-capital-context"><span>主力 ${capitalState(row.main_order_state,"main")}</span><span>融资 ${capitalState(row.margin_state,"margin")}</span></td></tr>`).join("") || "<tr><td colspan='11' class='muted'>当前窗口没有已满5个交易日的实际买点事件</td></tr>"}</tbody>`;
  renderBacktestGroupTable("backtest-event-table", window.setup_groups);
  renderBacktestGroupTable("backtest-grade-table", (profile.grade_groups || []).map((row) => ({ ...row, group: row.group === "A" ? "A类" : row.group === "REGULAR" ? "常规" : row.group })));
  renderBacktestGroupTable("backtest-maturity-table", profile.maturity_groups);
  $("backtest-profile-note").textContent=`当前基准：${window.label} · ${profileLabel} · ${profile.events||0} 条成熟样本 · ${sampleSpan}`;
  renderBacktestStructures();
  renderBacktestLifecycle();
  renderBacktestConditions(profile, window);
}

function moduleDateData(module) {
  const key = ["capital", "signals", "vcp", "backtest"].includes(module) ? module : "market";
  return window.QUANT_DASHBOARD_INDEX?.[key] || window.QUANT_DASHBOARD_INDEX?.market || { latest: null, available: [] };
}
function setModuleDates(module) {
  const data = moduleDateData(module), select = $("date-select"), current = select.value;
  select.innerHTML = (data.available || []).slice().sort().reverse().map((date) => `<option value="${date}">${date}</option>`).join("");
  select.value = data.available?.includes(current) ? current : data.latest;
  calendarMonth = null;
}
applyDate = function (date) {
  const select = $("date-select");
  select.value = date;
  calendarMonth = date && date.length >= 4 ? `20${date.slice(0,4)}` : calendarMonth;
  renderDateToggle(date);
  if (activeModule === "market") load(date);
  if (activeModule === "capital") loadCapital(date);
  if (activeModule === "vcp") loadVcp(date);
  if (activeModule === "signals") loadSignals(date);
  if (activeModule === "backtest") loadBacktest(date);
  renderCalendar();
};
const renderModuleBase = renderModule;
renderModule = function () {
  setModuleDates(activeModule);
  renderModuleBase();
  applyDate($("date-select").value);
};

// Model 3 consumes its own verified data package.  It never parses Markdown
// reports or reaches into cache/ from the browser.
let valuationContext, valuationSelectedCode;
const moduleDateDataBase = moduleDateData;
moduleDateData = function (module) {
  if (module === "valuation") return window.QUANT_DASHBOARD_INDEX?.valuation || { latest: null, available: [] };
  return moduleDateDataBase(module);
};
function loadValuationContext(date) {
  return loadScriptContext("QUANT_DASHBOARD_VALUATION_CONTEXTS", date, `data/${monthPath(date)}/valuation_context_${date}.js`, `未找到 ${date} 的模型三估值数据`);
}
async function loadValuation(date) {
  try { const loaded = window.QUANT_DASHBOARD_VALUATION_CATALOG || window.QUANT_DASHBOARD_VALUATION_LATEST || await loadValuationContext(date); if (activeModule !== "valuation") return; valuationContext = loaded; renderValuation(); }
  catch (error) { if (activeModule !== "valuation") return; $("valuation-meta").textContent = "当前日期尚未发布已验证估值"; $("valuation-summary").innerHTML = ""; $("valuation-table").innerHTML = `<caption class="muted">${esc(error.message)}</caption>`; }
}
function valuationNumber(value, digits = 2) { const n = Number(value); return Number.isFinite(n) ? n.toFixed(digits) : "—"; }
function renderValuation() {
  const summary = valuationContext.summary || {}, rows = valuationContext.valuations || [];
  const active = (window.QUANT_DASHBOARD_VALUATION_PROGRESS?.runs || []).filter((item) => item.status === "running");
  $("valuation-meta").textContent = `每只标的展示最新一次已验证分析 · 数据包 ${String(valuationContext.meta?.generated_at || "—").replace("T", " ")}`;
  $("valuation-summary").innerHTML = [["完成估值", summary.total || 0], ["共识合格", summary.with_consensus || 0], ["研究证据", summary.evidence_count || 0]].map(([label, value]) => `<div><span>${label}</span><b>${value}</b></div>`).join("");
  $("valuation-note").textContent = `已完成 ${rows.length} 只 · 分析中 ${active.length} 只；点击查看报告或进度`;
  const activeRows = active.map((row) => { const href = `valuation-progress.html?run=${encodeURIComponent(row.run_id)}`; const done = row.stages.filter((s) => s.status === "done").length; const current = row.stages.find((s) => s.status === "running")?.name || row.stages.find((s) => s.status === "pending")?.name || "收尾"; return `<tr class="vcp-table-row" data-href="${esc(href)}"><td><b>${esc(row.name || row.code)}</b><br><span class="vcp-list-note">${esc(row.code)}</span></td><td colspan="6" class="muted">分析中 · ${esc(current)} · 已完成 ${done}/${row.stages.length} 个阶段</td><td>进行中</td><td><a class="valuation-link" href="${esc(href)}">查看进度 →</a></td></tr>`; }).join("");
  $("valuation-table").innerHTML = `<thead><tr><th>标的</th><th>报告日期</th><th>当前价</th><th>悲观</th><th>基准</th><th>乐观</th><th>基准空间</th><th>共识</th><th></th></tr></thead><tbody>${activeRows}${rows.map((row) => { const v = row.valuation || {}, consensus = row.status?.consensus?.status || "—", href = `valuation-report.html?code=${encodeURIComponent(row.code)}`; const d=row.analysis_date||""; const reportDate=d.length===6?`20${d.slice(0,2)}-${d.slice(2,4)}-${d.slice(4,6)}`:"—"; return `<tr class="vcp-table-row" data-href="${esc(href)}"><td><b>${esc(row.name)}</b><br><span class="vcp-list-note">${esc(row.code)}</span></td><td>${reportDate}</td><td>${valuationNumber(v.current_price)}</td><td>${valuationNumber(v.pessimistic)}</td><td>${valuationNumber(v.base)}</td><td>${valuationNumber(v.optimistic)}</td><td class="${cls(v.base_upside_pct)}">${v.base_upside_pct == null ? "—" : `${valuationNumber(v.base_upside_pct, 1)}%`}</td><td>${esc(consensus)}</td><td><a class="valuation-link" href="${esc(href)}">查看报告 →</a></td></tr>`; }).join("") || "<tr><td colspan='9' class='muted'>暂无已验证估值运行</td></tr>"}</tbody>`;
  $("valuation-table").querySelectorAll("[data-href]").forEach((row) => row.onclick = (event) => { if (event.target.tagName !== "A") window.location.href = row.dataset.href; });
}
const applyDateBase = applyDate;
applyDate = function (date) {
  if (activeModule !== "valuation") return applyDateBase(date);
  const select = $("date-select"); select.value = date;
  renderDateToggle(date);
  loadValuation(date); renderCalendar();
};
const renderModuleWithValuationBase = renderModule;
renderModule = function () {
  if (activeModule !== "valuation") {
    $("valuation-content").classList.add("hidden");
    return renderModuleWithValuationBase();
  }
  document.querySelector(".shell")?.classList.remove("is-split-workspace");
  resetSplitScrollState();
  setModuleDates("valuation");
  ["market-content", "capital-content", "vcp-content", "signals-content", "backtest-content", "module-placeholder"].forEach((id) => $(id).classList.add("hidden"));
  $("vcp-nav-search")?.classList.add("hidden");
  $("valuation-content").classList.remove("hidden"); $("date-control").classList.remove("hidden");
  $("date-control").classList.add("hidden");
  loadValuation(window.QUANT_DASHBOARD_INDEX?.valuation?.latest);
};
if (activeModule === "valuation") renderModule();
