# Signal Plan 参考：公式、质量拆解与输出契约（Signal Window v1）

2026-12-05。配合 [Signal Plan 指令卡](signal-plan.md) 使用，参数由 `strategies/04-signal-plan.json` 维护。

## 一、固定结构锚点与波动指标

- `structure_pivot`：模型二 `structure_pivot`；进入突破/回踩后锁定为 `structure_breakout_level`（缺省回退 `pivot_price`）。
- `structure_invalid_price`：有效收缩组最低基准底 `min(contraction_group[i].low_price)`（无收缩组时回退 `last_contraction_low`）；整轮结构固定不变，收盘跌破视为结构失效。
- `ATR14` 与 `ATR14_pct`：基于点时前复权日线的 14 日真实波幅均值，`ATR14_pct = ATR14 / close × 100`。
- `range_pct`：单日振幅 `(high - low) / prev_close × 100`。
- `volatility_contraction_ratio`：`近 3 日平均振幅 / ATR14_pct`（`< 0.85` 视为明显波动收窄）；同时输出 `today_range_vs_atr = 当日振幅 / ATR14_pct`。

## 二、窗口与状态公式

### 1. 蓄力窗口（`ACCUMULATION`）

- 窗口下沿：`window_low = last_contraction_low`（最近抬升收缩段低点，要求高于首段低点或末段 `end_close` 高于首段 `end_close`）。
- 窗口上沿：`window_high = structure_pivot`。
- 窗口位置：`window_position_pct = (close - window_low) / (window_high - window_low) × 100`。
- 窗口持续天数 `window_days`：自最近收缩段结束日（或进入窗口后未收盘跌破 `window_low`）起累计的交易日数。
- 蓄力开窗门槛：`5/20量比 <= 1.0` 且 `volatility_contraction_ratio <= 0.95`，不设额外 Pivot 距离上限；必须覆盖目标交易日的前复权日线，若缺失目标日或点时前复权失败，则降级为 `DATA_PENDING`（`pending_signal_type = "ACCUMULATION"`，`signal_label = "蓄力待确认"`），禁止复用前一日日线确认当日量幅。
- 放量破位排除：当日阴线且 `daily_return_pct <= -4.0%`（或实体跌幅 `<= -4.0%`）且 `vol_ratio >= 1.5`，或连续 3 日收跌且均量放大（`avg_vol_3d >= vol_ma20 × 1.2`）。

### 2. 突破信号（`BREAKOUT`）与封板豁免

- 板块涨停判定基准：主板 `9.5%`、创业板/科创板（`300/301/688/689`）`19.5%`、北交所（`4/8/92`）`29.5%`。
- 封板缩量豁免：`daily_return_pct >= limit_threshold` 且 `close >= high × 0.998`，豁免突破放量要求并记录 `limit_up_exempt = true`。无论模型二仍处于 `PRE_BREAKOUT` 或已接管为 `POST_BREAKOUT_*`，均在最近收缩段结束后的观察期内（不超过 `max_days_after_breakout`）扫描首个满足封板且收盘站上 `Pivot × min_close_above_pivot_ratio` 的交易日；若早于模型二记录的 `structure_breakout_date`，统一以该封板日作为波段起点交由三态状态机回放。
- 连续突破追踪：自突破起点至目标日维护显式三态状态机（`WAVE_ACTIVE` / `RETEST` / `BREAKOUT_FAILED_PENDING`）：
  - 在 `WAVE_ACTIVE` 下，只要收盘守住 `Pivot` 且满足 `high > prev_peak_high`、`close > prev_peak_close` 或触发封板，即延续 `BREAKOUT` 并更新高点；首次未创新高则校验回踩窗口下沿、回踩量能及放量暴跌条件，全部通过才切入 `RETEST`。
  - 在 `RETEST` 下，逐日检查以下退出事件：收盘跌破 `window_low`（含 `Pivot` 硬底线）、累计回踩均量超过突破波段均量（`retest_volume_ratio > 1.0`）、命中 `FAILED_RETEST_SELLING`、或超出高点后/突破后最长观察期；任一命中即在当日切入 `BREAKOUT_FAILED_PENDING`，后续不再无提示恢复原回踩窗口。未退出时，须满足 `high > prev_peak_high`、封板，或放量强阳创收盘新高（`close > prev_peak_close` 且量能不低于 20/5 日均量、收阳且收盘留存 `>= min_close_position`）才重新切回 `BREAKOUT`。
  - 在 `BREAKOUT_FAILED_PENDING` 下，若后续交易日重新通过完整突破质量门槛（含封板豁免），立即重置 `breakout_date / wave_start_idx / peak_high / peak_close` 开启新一轮 `BREAKOUT`；若截至目标日仍停留在 `[window_low, Pivot]` 且满足全部蓄力窗口门槛，则回流 `ACCUMULATION` 并记录 `reset_from_failed_breakout = true`。
- 缺日线或点时前复权失败降级：逐日回放按市场交易日历校验 `[breakout_date, trade_date]` 完整覆盖（区分已有停牌证据的停牌日与未知缺口，存在任一未知缺口或缺失突破日/目标日不得跨缺口继续回放）；蓄力同样校验目标交易日覆盖；前复权抛 `ValueError` 时禁止回退原始 OHLC，记录复权警告并降级。降级线索统一输出 `signal_type = "DATA_PENDING"`（`pending_signal_type = "ACCUMULATION" | "BREAKOUT" | "RETEST"`、`window_status = "PENDING_DATA"`、`has_window = false`、`data_incomplete = true`、`missing_dates = [...]`），仅保留固定双锚点并将 `window_low / window_high / breakout_peak / breakout_peak_close / retention_pct` 置 `null`，单独计入 `pending_data_total`，不计入已确认三类信号统计。

### 3. 回踩窗口（`RETEST`）与滚动参考

设 `P = structure_pivot`，`PeakClose = breakout_peak_close`，`PeakHigh = breakout_peak_high`，突破净涨幅 `H = max(0, PeakClose - P)`：

```text
retrace_60 = PeakClose - 0.60 × H
window_low = max(P, retrace_60 - 0.015 × P)
window_high = max(PeakHigh, PeakClose, P)
retention_pct = (close - P) / (PeakClose - P) × 100   （PeakClose > P 时）
```

> `Pivot` 为回踩窗口硬底线（`window_low >= P` 恒成立），盘中允许小幅下探，但**收盘跌破 `window_low`（或跌破 `Pivot`）即判定本轮突破波段失效**，切入待恢复状态；后续仍可在满足条件时回流蓄力窗口或放量重启新一轮突破。

- 突破进行中（`BREAKOUT`）：以当日累计 `PeakClose / PeakHigh` 实时计算并展示 `rolling_retest_window = [window_low, window_high]`；突破波段均量仅取当前突破波段（`wave_start_idx..last_idx`），不混入前序回踩缩量期。
- 回踩窗口（`RETEST`）：锁定突破波段高点，要求收盘 `close >= window_low` 且 `close >= structure_invalid_price`，回踩均量不超过突破波段均量（`retest_volume_ratio <= 1.0`），距高点交易日数 `<= 15`、距突破日 `<= 20`，未命中放量暴跌阴线（`FAILED_RETEST_SELLING`）。

## 三、三类信号客观事实维度（不设主观信号分，列表统一按结构分排序）

| 信号类型 | 维度 1 | 维度 2 | 维度 3 | 维度 4 |
|---|---|---|---|---|
| `ACCUMULATION` | 收缩结构 | 量能收敛 | 波动收窄 | 窗口位置 |
| `BREAKOUT` | 突破推进 | 量能配合（含封板豁免） | 收盘留存 | 结构底色 |
| `RETEST` | 突破成果保留 | 回踩量能 | 回踩波动 | 企稳迹象 |

## 四、核心输出字段

每条信号记录统一包含：

- 基础标识：`code`、`name`、`signal_type`（`ACCUMULATION` / `BREAKOUT` / `RETEST`）、`signal_label`、`structure_anchor`、`model2_stage`、`structure_score`、`structure_risk_score`、`structure_risk_flags`、`strategy_version`。
- 固定双锚点：`structure_pivot`、`structure_invalid_price`、`close`、`distance_pivot_pct`、`distance_invalid_pct`。
- 窗口字段：`has_window`、`window_kind`（`ACCUMULATION_WINDOW` / `ROLLING_RETEST_REF` / `RETEST_WINDOW`）、`window_low`、`window_high`、`window_days`、`window_position_pct`、`breakout_date`、`breakout_days`、`breakout_wave_days`、`breakout_peak`、`breakout_gain_pct`、`retention_pct`、`limit_up_exempt`。
- 量价与波动：`volume`、`vol_ma5`、`vol_ma20`、`vol_ratio`、`volume_dry_up`、`volume_pattern`、`atr14_pct`、`recent_range_pct`、`volatility_contraction_ratio`、`today_range_vs_atr`、`retest_volume_ratio`。
- 事实与说明：`signal_facts`（4 项客观事实卡片：`key / label / value / detail / tone`）、`signal_evidence`、`window_rule_note`。不再输出 `signal_quality_score` 或主观分项打分。
- 存储兼容字段：`setup_family`、`plan_action`、`invalid_price`（与 `structure_invalid_price` 一致，供既有 SQLite 索引与下游只读消费）。

## 五、市场与板块环境参考（Dashboard 展示层）

Dashboard 信号发现页保留同日市场状态与申万二级板块阶段/趋势核验作为人工环境参考：

| 市场确认状态 | 环境参考 | 计划仓位参考区间 |
|---|---|---:|
| `CONSOLIDATING` / `DEFENSIVE` | 防御试探 / 小额参与 | 10%—20% |
| `RECOVERY_WATCH` | 修复参与 | 20%—40% |
| `SELECTIVE` | 结构参与 | 40%—60% |
| `OFFENSIVE` | 广泛参与 | 最高 80% |

板块资格：观察（`NONE`）趋势 `≥ +1`，转强 `≥ 0`，主线 `≥ -1`，退潮暂不放行；须同日 `READY` 且非回填。环境信息仅作人工研究参考，不改写信号与窗口状态。
