// Verify Signal Window v1 renderer and legacy historical packet compatibility.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../dashboard/app.js"), "utf8");
const start = source.lastIndexOf("function renderSignalDetail(row){");
const end = source.indexOf("\nconst renderSignalDetailContent", start);
assert(start >= 0 && end > start);
const detail = { innerHTML: "" };
const context = {
  $: () => detail,
  signalsContext: { market_notice: { label: "防御期", tag: "防御试探", tone: "caution" } },
  esc: (value) => String(value ?? ""),
  vcpNumber: (value, digits = 1) => value == null ? "—" : Number(value).toFixed(digits),
  vcpVolume: () => "—",
  signalRiskFlags: (row) => row.structure_risk_flags || [],
  signalTypeLabel: (value) => value,
  signalPlanText: () => "量价条件",
  signalRiskLabel: (value) => value,
  priorBreakoutReasons: () => [],
  sectorHealthLevelText: (row) => String(row.sector_health_level),
  sectorHealthText: (row) => row.sector_health,
  capitalState: () => "待补",
  capitalPct: () => "—",
  capitalAmount: () => "—",
};
vm.createContext(context);
vm.runInContext(source.slice(start, end), context);

// 1) Signal Window v1: ACCUMULATION
const accRow = {
  schema_version: "signal_window_v1",
  code: "002262",
  name: "恩华药业",
  signal_type: "ACCUMULATION",
  model2_stage: "VCP_TIGHT",
  contraction_count: 3,
  structure_score: 78.2,
  close: 22.46,
  MA20: 22.62,
  MA60: 21.80,
  structure_pivot: 23.65,
  structure_invalid_price: 21.02,
  distance_pivot_pct: -5.03,
  distance_invalid_pct: 6.85,
  window_low: 21.98,
  window_high: 23.65,
  window_days: 7,
  window_position_pct: 28.7,
  volume_dry_up: 0.72,
  vol_ratio: 0.65,
  volatility_contraction_ratio: 0.60,
  sector_name: "化学制药",
  sector_phase: "主线",
  sector_health_level: 1,
  sector_health: "主线健康",
  environment_summary: "市场参考 10%-20% · 板块主线(+1)通过",
  signal_facts: [
    { key: "tightness", label: "收缩结构", value: "3段 · 末段 -4.1%", detail: "低点抬升 21.02 → 21.98", tone: "good" },
    { key: "volume", label: "量能收敛", value: "0.72x", detail: "5/20量比", tone: "good" },
    { key: "volatility", label: "波动收窄", value: "0.60x", detail: "近3日/ATR14", tone: "good" },
    { key: "position", label: "窗口位置", value: "窗口 29%", detail: "距Pivot -5.0%", tone: "neutral" },
  ],
  signal_evidence: ["测试证据1"],
  window_rule_note: "蓄力窗口说明",
};
context.renderSignalDetail(accRow);
assert(detail.innerHTML.includes('class="detail-code-copy" data-copy-code="002262"'));
assert(detail.innerHTML.includes("结构失效位 · 固定"));
assert(detail.innerHTML.includes("结构突破位 · Pivot"));
assert(detail.innerHTML.includes("蓄力观察窗口"));
assert(detail.innerHTML.includes("蓄力状态特征"));
assert(detail.innerHTML.includes("0.60x 收窄"));
assert(!detail.innerHTML.includes("信号质量"));
assert(!detail.innerHTML.includes("A级价格区"));
assert(!detail.innerHTML.includes("仓位建议"));
assert(!detail.innerHTML.includes("次日计划"));

// 2) Signal Window v1: BREAKOUT with limit-up exemption
context.renderSignalDetail({
  ...accRow,
  code: "000568",
  name: "泸州老窖",
  signal_type: "BREAKOUT",
  window_days: 2,
  breakout_peak: 85.19,
  breakout_gain_pct: 3.52,
  limit_up_exempt: true,
});
assert(detail.innerHTML.includes("突破中 · 连续第 2 日"));
assert(detail.innerHTML.includes("封板缩量豁免"));
assert(detail.innerHTML.includes("实时滚动回踩参考窗口"));
assert(detail.innerHTML.includes("突破状态特征"));

// 3) Signal Window v1: RETEST
context.renderSignalDetail({
  ...accRow,
  code: "000400",
  name: "许继电气",
  signal_type: "RETEST",
  window_days: 4,
  breakout_peak: 27.61,
  retention_pct: 64.0,
  retest_volume_ratio: 0.52,
});
assert(detail.innerHTML.includes("回踩窗口 · 第 4 日"));
assert(detail.innerHTML.includes("突破回踩承接窗口"));
assert(detail.innerHTML.includes("回踩承接特征"));

// 3b) Signal Window v1: Degraded missing-bars DATA_PENDING (must show 回踩待确认, no fabricated window box)
context.renderSignalDetail({
  ...accRow,
  code: "002262",
  name: "缺日线测试",
  signal_type: "DATA_PENDING",
  signal_label: "回踩待确认",
  pending_signal_type: "RETEST",
  window_status: "PENDING_DATA",
  has_window: false,
  window_low: null,
  window_high: null,
  breakout_peak: null,
  retention_pct: null,
  data_incomplete: true,
  data_incomplete_reason: "本地日线缺少突破日 2026-11-02",
});
assert(detail.innerHTML.includes("回踩待确认 · 缺日线核验"));
assert(detail.innerHTML.includes("日线待确认"));
assert(detail.innerHTML.includes("待确认"));
assert(!detail.innerHTML.includes("sig-ld-win-retest"));
assert(!detail.innerHTML.includes("回踩窗口 · 第"));
assert(!detail.innerHTML.includes("突破成果保留 100%"));

// 4) Legacy packet read-only fallback compatibility
context.renderSignalDetail({
  code: "000001", name: "旧版测试", signal_kind: "TRIGGERED", setup_signal: "PULLBACK_BUY",
  setup_quality: "A", sector_phase: "NONE", sector_health_level: 1, sector_health: "温和改善",
  position_guidance_mode: "MARKET_RANGE_SECTOR_GATE",
  market_position_range: [10, 20], sector_eligible: true,
  position_status: "ACTIONABLE", position_advice: "10%-20%",
});
assert(detail.innerHTML.includes("市场配置 10%-20%"));

if (process.argv[2]) {
  const packet = { window: {} };
  vm.createContext(packet);
  vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), packet);
  const data = Object.values(packet.window.QUANT_DASHBOARD_SIGNALS_CONTEXTS)[0];
  context.signalsContext = data;
  for (const actualRow of data.signals) {
    context.renderSignalDetail(actualRow);
    assert(detail.innerHTML.includes(`data-copy-code="${actualRow.code}"`));
    if (data.meta?.schema_version === "signal_window_v1") {
      assert(detail.innerHTML.includes("固定双锚点与观察窗口"));
      assert(!detail.innerHTML.includes("A级价格区"));
      assert(!detail.innerHTML.includes("NaN"));
    }
  }
  console.log(`Published packet: ${data.signals.length} signal details rendered.`);
}
console.log("Signal Window v1 & legacy fallback renderer tests passed.");
