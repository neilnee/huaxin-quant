#!/usr/bin/env python3
"""
On-demand weekly fixed-sample analytics package for Huaxin Quant.

Generates `reports/ai_daily/<YYYYMM>/<YYYY-WXX>_weekly.md` from local
authoritative SQLite databases and published daily Dashboard/Market contexts.
Covers:
  1. Weekly daily-check summary table (state, breadth, liquidity, pool, signals)
  2. D2 Cross-week breakout event tracking (current week + prior 2 weeks, T+1/3/5/10)
  3. D3 Dual-window VCP lifecycle migration matrices (PrevFri->Fri & Mon->Fri)
  4. D4/D5 Shenwan L1 industry structure density, conversion & 20d roll attribution
  5. D6 Event mainline retention (T+1/3/5) & strong concept overlap deduplication

Zero external API calls; idempotent overwrite within the same ISO week.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
from statistics import median
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.daily_ai_report import DASHBOARD_DATA_DIR, OUTPUT_ROOT, normalize_date
from scripts.io_utils import atomic_write_text
from scripts.report_analytics import (
    compute_breakout_ecosystem,
    compute_concept_overlap,
    compute_event_mainline_retention,
    compute_industry_structure_density,
    compute_industry_weekly_conversion,
    compute_sector_roll_attribution,
    compute_vcp_lifecycle_migration,
    get_trading_dates_up_to,
)
from scripts.shared import PROJECT_ROOT

ROOT = Path(PROJECT_ROOT)
MARKET_DATA_DB = ROOT / "cache" / "market_data" / "market_data.sqlite"
MARKET_REGIME_DB = ROOT / "cache" / "market_regime" / "market_regime.sqlite"
STRATEGY_DB = ROOT / "cache" / "strategy" / "strategy_data.sqlite"
MARKET_CONTEXT_DIR = ROOT / "market" / "data"


def _fmt_num(val: Any, digits: int = 2, suffix: str = "") -> str:
    if val is None or val == "":
        return "-"
    try:
        return f"{float(val):.{digits}f}{suffix}"
    except (TypeError, ValueError):
        return str(val)


def _fmt_signed(val: Any, digits: int = 2, suffix: str = "%") -> str:
    if val is None or val == "":
        return "-"
    try:
        num = float(val)
    except (TypeError, ValueError):
        return str(val)
    sign = "+" if num > 0 else ""
    return f"{sign}{num:.{digits}f}{suffix}"


def _fmt_ratio(num: int, den: int, digits: int = 1) -> str:
    if den <= 0:
        return f"{num}/{den} (-)"
    return f"{num}/{den} ({num / den * 100.0:.{digits}f}%)"


def iso_week_label(date_iso: str) -> str:
    dt = datetime.strptime(date_iso, "%Y-%m-%d")
    iso_year, iso_week, _ = dt.isocalendar()
    return f"{iso_year}-W{iso_week:02d}"


def split_recent_weeks(trade_dates: list[str], end_date: str) -> dict[str, Any]:
    """Group chronological trade_dates <= end_date by ISO week and locate current & prior 2 weeks."""
    filtered = [d for d in trade_dates if d <= end_date]
    by_week: dict[str, list[str]] = defaultdict(list)
    week_order: list[str] = []
    for d in filtered:
        wk = iso_week_label(d)
        if wk not in by_week:
            week_order.append(wk)
        by_week[wk].append(d)
    if not week_order:
        return {
            "iso_week": iso_week_label(end_date),
            "current_week_dates": [end_date],
            "prev_week_end": None,
            "prior_weeks": [],
        }
    cur_wk = week_order[-1]
    prior_wks = []
    for wk in reversed(week_order[:-1][-2:]):
        ds = by_week[wk]
        prior_wks.append({"iso_week": wk, "start": ds[0], "end": ds[-1], "dates": ds})
    prev_week_end = by_week[week_order[-2]][-1] if len(week_order) >= 2 else None
    return {
        "iso_week": cur_wk,
        "current_week_dates": by_week[cur_wk],
        "prev_week_end": prev_week_end,
        "prior_weeks": prior_wks,
    }


def _load_js_context(data_dir: Path, module: str, date_iso: str) -> dict | None:
    yy = date_iso[2:4] + date_iso[5:7] + date_iso[8:10]
    month = f"20{yy[:4]}"
    path = data_dir / month / f"{module}_context_{yy}.js"
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8")
    pos = text.find("= {")
    if pos < 0:
        return None
    try:
        return json.loads(text[pos + 2:].rstrip(";\n "))
    except json.JSONDecodeError:
        return None


def _load_daily_check_row(
    date_iso: str,
    market_context_dir: Path,
    dashboard_data_dir: Path,
) -> dict[str, Any]:
    yy = date_iso[2:4] + date_iso[5:7] + date_iso[8:10]
    mc_path = market_context_dir / f"market_context_{yy}.json"
    mc = json.loads(mc_path.read_text(encoding="utf-8")) if mc_path.exists() else {}
    vc = _load_js_context(dashboard_data_dir, "vcp", date_iso) or {}
    sc = _load_js_context(dashboard_data_dir, "signals", date_iso) or {}

    ms = mc.get("market_state") or {}
    expl_metrics = {
        m.get("label"): m.get("value")
        for m in (((mc.get("market_state_explainer") or {}).get("current") or {}).get("metrics") or [])
        if isinstance(m, dict)
    }
    liq = mc.get("market_liquidity") or {}
    v_sum = vc.get("summary") or {}
    v_cands = vc.get("candidates") or []
    s_items = [x for x in (sc.get("signals") or []) if isinstance(x, dict)]
    acc = sum(1 for x in s_items if str(x.get("signal_type") or "").upper() == "ACCUMULATION")
    brk_items = [x for x in s_items if str(x.get("signal_type") or "").upper() == "BREAKOUT"]
    new_brk = sum(1 for x in brk_items if str(x.get("breakout_date") or "") == date_iso)
    ret = sum(1 for x in s_items if str(x.get("signal_type") or "").upper() == "RETEST")
    elig_known = [x for x in s_items if x.get("sector_eligible") is not None]
    elig_pass = sum(1 for x in elig_known if x.get("sector_eligible") is True)

    return {
        "date": date_iso,
        "confirmed_state": ms.get("label") or ms.get("confirmed_state") or "-",
        "candidate_state": ms.get("candidate_state") or "-",
        "breadth_score": expl_metrics.get("广度分"),
        "turnover_ratio_5_20": liq.get("turnover_ratio_5_20"),
        "vcp_display": len(v_cands) if v_cands else None,
        "vcp_active": v_sum.get("active_total"),
        "vcp_post_breakout": v_sum.get("post_breakout_total"),
        "signals_total": len(s_items),
        "acc": acc,
        "brk": len(brk_items),
        "new_brk": new_brk,
        "ret": ret,
        "sector_pass": elig_pass,
        "sector_known": len(elig_known),
    }


def _summarize_events_subset(events: list[dict[str, Any]], horizons: tuple[int, ...]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for h in horizons:
        matured = [
            (ev, ev["horizons"][h])
            for ev in events
            if (ev.get("horizons") or {}).get(h, {}).get("status") == "matured"
        ]
        pending = sum(
            1 for ev in events
            if (ev.get("horizons") or {}).get(h, {}).get("status") == "pending"
        )
        rets = [m[1]["return_pct"] for m in matured]
        excesses = [m[1]["excess_pct"] for m in matured if m[1].get("excess_pct") is not None]
        dds = [m[1]["max_drawdown_pct"] for m in matured if m[1].get("max_drawdown_pct") is not None]
        pos = sum(1 for r in rets if r > 0)
        pk = [m[1]["held_pivot"] for m in matured if m[1].get("held_pivot") is not None]
        hold = sum(1 for ok in pk if ok)
        worst = None
        if matured:
            we, wr = min(matured, key=lambda pair: pair[1]["return_pct"])
            worst = {
                "code": we["code"],
                "name": we["name"],
                "event_date": we["event_date"],
                "return_pct": wr["return_pct"],
                "held_pivot": wr.get("held_pivot"),
            }
        out[f"T+{h}"] = {
            "matured": len(matured),
            "pending": pending,
            "positive": pos,
            "hold_pivot": hold,
            "pivot_known": len(pk),
            "median_return_pct": round(float(median(rets)), 2) if rets else None,
            "median_excess_pct": round(float(median(excesses)), 2) if excesses else None,
            "median_max_drawdown_pct": round(float(median(dds)), 2) if dds else None,
            "worst": worst,
        }
    return out


def build_weekly_payload(
    date_value: str,
    market_data_db: Path = MARKET_DATA_DB,
    market_regime_db: Path = MARKET_REGIME_DB,
    strategy_db: Path = STRATEGY_DB,
    market_context_dir: Path = MARKET_CONTEXT_DIR,
    dashboard_data_dir: Path = DASHBOARD_DATA_DIR,
) -> dict[str, Any]:
    _, date_iso = normalize_date(date_value)
    trade_dates = get_trading_dates_up_to(
        date_iso,
        market_data_db=market_data_db,
        market_regime_db=market_regime_db,
        limit=60,
    )
    if not trade_dates:
        trade_dates = [date_iso]
    week_info = split_recent_weeks(trade_dates, date_iso)
    cur_dates = week_info["current_week_dates"]
    week_start = cur_dates[0]
    week_end = cur_dates[-1]
    prev_week_end = week_info["prev_week_end"]

    # 1. Daily summary table for current week
    daily_rows = [
        _load_daily_check_row(d, market_context_dir, dashboard_data_dir)
        for d in cur_dates
    ]

    # 2. D2 Cross-week breakout events (current week + prior 2 weeks, T+1/3/5/10)
    earliest_brk_date = (
        week_info["prior_weeks"][-1]["start"]
        if week_info["prior_weeks"]
        else week_start
    )
    horizons = (1, 3, 5, 10)
    brk_all = compute_breakout_ecosystem(
        week_end,
        strategy_db=strategy_db,
        market_data_db=market_data_db,
        market_regime_db=market_regime_db,
        start_date=earliest_brk_date,
        horizons=horizons,
    )
    all_events = (brk_all.get("events") or []) if brk_all else []
    week_buckets: list[dict[str, Any]] = []
    cur_evs = [e for e in all_events if week_start <= e["event_date"] <= week_end]
    week_buckets.append({
        "label": f"本周（{week_info['iso_week']}：{week_start} 至 {week_end}）",
        "start": week_start,
        "end": week_end,
        "events": cur_evs,
        "summary": _summarize_events_subset(cur_evs, horizons),
    })
    for pw in week_info["prior_weeks"]:
        pevs = [e for e in all_events if pw["start"] <= e["event_date"] <= pw["end"]]
        week_buckets.append({
            "label": f"前周续追（{pw['iso_week']}：{pw['start']} 至 {pw['end']}）",
            "start": pw["start"],
            "end": pw["end"],
            "events": pevs,
            "summary": _summarize_events_subset(pevs, horizons),
        })

    # 3. D3 Dual-window VCP lifecycle migration
    mig_prev_fri = (
        compute_vcp_lifecycle_migration(
            prev_week_end, week_end,
            strategy_db=strategy_db, market_data_db=market_data_db, market_regime_db=market_regime_db,
        )
        if prev_week_end
        else {}
    )
    mig_mon_fri = (
        compute_vcp_lifecycle_migration(
            week_start, week_end,
            strategy_db=strategy_db, market_data_db=market_data_db, market_regime_db=market_regime_db,
        )
        if week_start != week_end
        else {}
    )

    # 4. D4 Industry structure density + weekly conversion & D5 roll attribution
    vc_end = _load_js_context(dashboard_data_dir, "vcp", week_end) or {}
    sc_end = _load_js_context(dashboard_data_dir, "signals", week_end) or {}
    mc_path_end = market_context_dir / f"market_context_{week_end[2:4]}{week_end[5:7]}{week_end[8:10]}.json"
    mc_end = json.loads(mc_path_end.read_text(encoding="utf-8")) if mc_path_end.exists() else {}
    all_a_valid = ((mc_end.get("breadth") or {}).get("all_a") or {}).get("valid_count")
    v_sum_end = vc_end.get("summary") or {}
    quant_scan = (v_sum_end.get("quant_stats") or {}).get("pull_ok") or v_sum_end.get("result_total") or v_sum_end.get("input_total")
    ind_density = compute_industry_structure_density(
        week_end,
        vc_end.get("candidates") or [],
        sc_end.get("signals") or [],
        market_regime_db=market_regime_db,
        market_data_db=market_data_db,
        all_a_valid_count=int(all_a_valid) if all_a_valid is not None else None,
        quant_scan_total=int(quant_scan) if quant_scan is not None else None,
    )
    conv_start = prev_week_end or week_start
    ind_conv = compute_industry_weekly_conversion(
        conv_start,
        week_end,
        strategy_db=strategy_db,
        market_data_db=market_data_db,
        market_regime_db=market_regime_db,
    )
    sector_roll = compute_sector_roll_attribution(week_end, market_regime_db=market_regime_db)

    # 5. D6 Event mainline retention & concept overlap
    event_retention = compute_event_mainline_retention(
        week_end,
        market_data_db=market_data_db,
        market_regime_db=market_regime_db,
        market_context_dir=market_context_dir,
        lookback_days=10,
        horizons=(1, 3, 5),
    )
    concept_overlap = compute_concept_overlap(
        week_end,
        market_data_db=market_data_db,
        market_context_dir=market_context_dir,
        top_n=10,
    )

    return {
        "iso_week": week_info["iso_week"],
        "week_start": week_start,
        "week_end": week_end,
        "prev_week_end": prev_week_end,
        "daily_rows": daily_rows,
        "breakout_meta": {
            "strategy_versions": brk_all.get("strategy_versions") or [] if brk_all else [],
            "ex_date_crossed_count": brk_all.get("ex_date_crossed_count", 0) if brk_all else 0,
        },
        "breakout_weeks": week_buckets,
        "migration_prev_fri": mig_prev_fri,
        "migration_mon_fri": mig_mon_fri,
        "industry_density": ind_density,
        "industry_conversion": ind_conv,
        "sector_roll": sector_roll,
        "event_retention": event_retention,
        "concept_overlap": concept_overlap,
    }


def _render_migration_block(title: str, mig: dict[str, Any]) -> list[str]:
    if not mig:
        return [f"### {title}", "- 数据不足，暂缺该窗口迁移记录。"]
    kf = mig.get("key_flows") or {}
    ef_delta = int(mig.get("end_early_forming") or 0) - int(mig.get("start_early_forming") or 0)
    lines = [
        f"### {title}（{mig['start_date']} → {mig['end_date']}）",
        f"- 展示池代码变化：{mig['start_total']} → {mig['end_total']}（净增减 {mig['net_change']:+d}：保留 {mig['retained_count']} / 仅期末有 {mig['only_end_count']} / 仅期初有 {mig['only_start_count']}）",
        f"- 新进与回流区分：区间内 Bloom 新进事件累计 {mig['bloom_new_entry_events']} 起（独立代码 {mig['bloom_new_entry_unique_codes']} 只），非新进回流 {mig['reentry_count']} 只（注：新进事件 ≠ 展示池成员净增减）",
        f"- 底层蓄水 vs 晋级：EARLY+FORMING {mig['start_early_forming']} → {mig['end_early_forming']}（{ef_delta:+d}） | 晋级率 {_fmt_num(mig.get('promotion_rate_pct'), 1, '%')} | 退出/冷却率 {_fmt_num(mig.get('exit_rate_pct'), 1, '%')}",
        f"- 关键流转：EARLY→FORMING {kf.get('early_to_forming', 0)} / FORMING→MATURE·TIGHT {kf.get('forming_to_mature_tight', 0)} / →突破后 {kf.get('to_post_breakout', 0)} / →退出·冷却 {kf.get('to_exit_or_cooldown', 0)}",
    ]
    matrix = mig.get("matrix") or {}
    if matrix:
        dest_cols = sorted({d for row in matrix.values() for d in row})
        lines.extend([
            "",
            "| 期初阶段 \\ 期末状态 | " + " | ".join(dest_cols) + " | 合计 |",
            "|---|" + "|".join("---:" for _ in dest_cols) + "|---:|",
        ])
        for src, row in matrix.items():
            tot = sum(row.values())
            vals = [str(row.get(dc, 0)) for dc in dest_cols]
            lines.append(f"| {src} | " + " | ".join(vals) + f" | {tot} |")
    avg_d = mig.get("avg_days_tracked_by_stage") or {}
    if avg_d:
        lines.append("- 期末各阶段平均跟踪天数：" + " / ".join(f"{k} {v}天" for k, v in avg_d.items()))
    return lines


def render_weekly_markdown(payload: dict[str, Any]) -> str:
    iso_wk = payload["iso_week"]
    w_start = payload["week_start"]
    w_end = payload["week_end"]
    lines: list[str] = [
        f"# Huaxin Quant 周度固定样本统计包 ({iso_wk} · 截至 {w_end})",
        "",
        f"- 统计周期：{w_start} 至 {w_end}（上一周收盘基线：{payload.get('prev_week_end') or '-'}）",
        "- 口径边界：全部来自本地权威 SQLite 与同日发布包，零外部请求；仅作固定样本复盘统计，不回写历史判断，不改动现行策略阈值。",
        "",
        "## 一、周内逐日数据核对",
        "",
        "| 日期 | 确认状态 | 当日候选 | 广度分 | 5日/20日量比 | VCP展示池(活跃/突破后) | 总信号 | 蓄力/突破中/回踩 | 当日新突破 | 板块通过率 |",
        "|---|---|---|---:|---:|---|---:|---|---:|---|",
    ]
    for r in payload.get("daily_rows") or []:
        pool_s = (
            f"{r['vcp_display']} ({r['vcp_active']}/{r['vcp_post_breakout']})"
            if r.get("vcp_display") is not None
            else "-"
        )
        sig_split = f"{r['acc']}/{r['brk']}/{r['ret']}"
        pass_s = _fmt_ratio(r["sector_pass"], r["sector_known"]) if r.get("sector_known") else "-"
        lines.append(
            f"| {r['date']} | {r['confirmed_state']} | {r['candidate_state']} | "
            f"{_fmt_num(r.get('breadth_score'), 2)} | {_fmt_num(r.get('turnover_ratio_5_20'), 3)} | "
            f"{pool_s} | {r['signals_total']} | {sig_split} | {r['new_brk']} | {pass_s} |"
        )

    # Section 2: D2 cross-week breakout events
    b_meta = payload.get("breakout_meta") or {}
    vers = "、".join(b_meta.get("strategy_versions") or []) or "-"
    lines.extend([
        "",
        "## 二、突破事件与后续表现统计（D2）",
        f"- 事件定义：`signal_type=BREAKOUT` 且 `breakout_date==信号日`（含重新突破，收盘起算未扣费；版本 `{vers}`；全样本跨除权 {b_meta.get('ex_date_crossed_count', 0)} 起；小样本不可直接推断胜率变化）。",
    ])
    for bucket in payload.get("breakout_weeks") or []:
        evs = bucket.get("events") or []
        lines.extend([
            "",
            f"### {bucket['label']}（共 {len(evs)} 起事件）",
            "",
            "| 窗口 | 已走完/待观察 | 正收益比 | 守住枢轴比 | 收益中位数 | 相对全A中位 | 最大回撤中位 | 最差样本 |",
            "|---|---|---|---|---:|---:|---:|---|",
        ])
        for h_key in ("T+1", "T+3", "T+5", "T+10"):
            hs = (bucket.get("summary") or {}).get(h_key) or {}
            mat = int(hs.get("matured") or 0)
            pend = int(hs.get("pending") or 0)
            pos_s = _fmt_ratio(int(hs.get("positive") or 0), mat) if mat else "-"
            pk = int(hs.get("pivot_known") or 0)
            hold_s = _fmt_ratio(int(hs.get("hold_pivot") or 0), pk) if pk else "-"
            w = hs.get("worst")
            if isinstance(w, dict):
                wh = "守位" if w.get("held_pivot") else ("破位" if w.get("held_pivot") is False else "-")
                w_s = f"{w['code']} {w['name']}({str(w['event_date'])[5:]}, {_fmt_signed(w['return_pct'])}, {wh})"
            else:
                w_s = "-"
            lines.append(
                f"| {h_key} | {mat} / 待观察 {pend} | {pos_s} | {hold_s} | "
                f"{_fmt_signed(hs.get('median_return_pct'))} | {_fmt_signed(hs.get('median_excess_pct'))} | "
                f"{_fmt_signed(hs.get('median_max_drawdown_pct'))} | {w_s} |"
            )
        if evs:
            lines.extend([
                "",
                "| 事件日 | 代码 | 名称 | 信号日收盘 | 枢轴 | T+1 | T+3 | T+5 | 截至期末 | 期末守位 | 跨除权 |",
                "|---|---|---|---:|---:|---:|---:|---:|---:|---|---|",
            ])
            for ev in evs:
                def _h_cell(h: int) -> str:
                    res = (ev.get("horizons") or {}).get(h) or {}
                    if res.get("status") == "matured":
                        return _fmt_signed(res.get("return_pct"))
                    return "待观察" if res.get("status") == "pending" else "-"
                lh = "是" if ev.get("latest_held_pivot") else ("否" if ev.get("latest_held_pivot") is False else "-")
                ex_s = "是" if ev.get("crossed_ex_date") else "否"
                lines.append(
                    f"| {ev['event_date']} | {ev['code']} | {ev['name']} | {_fmt_num(ev.get('entry_close'))} | "
                    f"{_fmt_num(ev.get('pivot'))} | {_h_cell(1)} | {_h_cell(3)} | {_h_cell(5)} | "
                    f"{_fmt_signed(ev.get('latest_return_pct'))} | {lh} | {ex_s} |"
                )

    # Section 3: D3 Dual-window VCP lifecycle migration
    lines.extend(["", "## 三、VCP 生命周期双窗口迁移统计（D3）", ""])
    lines.extend(_render_migration_block("跨周口径（上周收盘 → 本周收盘）", payload.get("migration_prev_fri") or {}))
    lines.append("")
    lines.extend(_render_migration_block("周内口径（本周首日 → 本周收盘）", payload.get("migration_mon_fri") or {}))

    # Section 4: D4 + D5 Industry density, conversion & 20d roll attribution
    ind_den = payload.get("industry_density") or {}
    ind_conv = payload.get("industry_conversion") or {}
    roll_all = payload.get("sector_roll") or {}
    roll_l1 = (roll_all.get("by_kind") or {}).get("industry_sw_l1") or {}
    roll_date = roll_all.get("roll_out_date") or "-"

    lines.extend([
        "",
        "## 四、申万一级行业结构密度、周度转化与排名归因（D4 / D5）",
        f"- 全市场基准：{ind_den.get('total_vcp', '-')}/{ind_den.get('all_a_valid_count', '-')} ({_fmt_num(ind_den.get('market_vcp_density_pct'), 1, '%')}) | Quant 实际扫描母体：{ind_den.get('quant_scan_total', '-')} 只",
        f"- 排名归因口径：对比本周 5 日相对全 A 收益与 20 个交易日前（{roll_date}）滚出窗口的 5 日相对全 A 收益（中位数不可直接相加，仅作近似归因）。",
        "",
        "| 申万一级 | VCP/成员 | 密度 | 成熟 | 信号(通过) | 蓄力→突破 | 突破后存续 | 剔前3上涨覆盖 | 20日排名(周变) | 近5日RS5 | 滚出5日RS5 |",
        "|---|---|---:|---:|---|---|---|---|---|---:|---:|",
    ])
    for r in ind_den.get("industries") or []:
        nm = r["sw_l1_name"]
        cv = ind_conv.get(nm) or {}
        rl = roll_l1.get(nm) or {}
        sig_s = f"{r['signal_count']}({r['signal_eligible_count']})" if r["signal_count"] else "0"
        a2b = f"{cv.get('accum_to_breakout_count', 0)}/{cv.get('accum_start_count', 0)}" if cv.get("accum_start_count") else "-"
        pbs = f"{cv.get('post_breakout_survived_count', 0)}/{cv.get('post_breakout_start_count', 0)}" if cv.get("post_breakout_start_count") else "-"
        rk = rl.get("rank_20")
        rk_imp = rl.get("rank_20_improve_5d")
        rk_s = f"{rk} ({rk_imp:+d})" if (rk is not None and rk_imp is not None) else (str(rk) if rk is not None else "-")
        lines.append(
            f"| {nm} | {r['vcp_count']}/{r['member_count'] if r.get('member_count') is not None else '-'} | "
            f"{_fmt_num(r.get('vcp_density_pct'), 1, '%')} | {r['mature_tight_count']} | {sig_s} | "
            f"{a2b} | {pbs} | {_fmt_num(cv.get('ex_top3_up_ratio_pct'), 1, '%')} | {rk_s} | "
            f"{_fmt_signed(rl.get('rs_5'), 2, '')} | {_fmt_signed(rl.get('roll_out_rs_5'), 2, '')} |"
        )

    # Section 5: D6 Event mainline retention & concept overlap
    ev_ret = payload.get("event_retention") or {}
    c_ov = payload.get("concept_overlap") or {}
    lines.extend(["", "## 五、事件主线留存追踪与强势概念重合分析（D6）"])
    ev_list = ev_ret.get("events") or []
    if ev_list:
        lines.extend([
            f"- 事件主线窗口：{ev_ret.get('window_start')} 至 {ev_ret.get('window_end')}（{ev_ret.get('note')}）",
            "",
            "| 事件日 | 状态 | 主线名称 | 成分数 | T+1 相对全A / 上涨覆盖 / 核心股 | T+3 相对全A / 剔核中位 | T+5 相对全A / 剔核中位 |",
            "|---|---|---|---:|---|---|---|",
        ])
        for ev in ev_list:
            hs = ev.get("horizons") or {}
            t1 = hs.get("T+1") or {}
            t3 = hs.get("T+3") or {}
            t5 = hs.get("T+5") or {}
            t1_s = (
                f"{_fmt_signed(t1.get('excess_vs_all_a_pct'))} / {_fmt_num(t1.get('up_ratio_pct'), 1, '%')} / 核心{_fmt_signed(t1.get('core_median_return_pct'))}({t1.get('core_positive_ratio')})"
                if t1.get("status") == "matured"
                else "待观察"
            )
            t3_s = (
                f"{_fmt_signed(t3.get('excess_vs_all_a_pct'))} / 剔核{_fmt_signed(t3.get('ex_core_median_return_pct'))}"
                if t3.get("status") == "matured"
                else "待观察"
            )
            t5_s = (
                f"{_fmt_signed(t5.get('excess_vs_all_a_pct'))} / 剔核{_fmt_signed(t5.get('ex_core_median_return_pct'))}"
                if t5.get("status") == "matured"
                else "待观察"
            )
            lines.append(
                f"| {ev['event_date']} | {ev['status']} | {ev['name']} | {ev['member_count']} | {t1_s} | {t3_s} | {t5_s} |"
            )

    if c_ov:
        lines.extend([
            "",
            f"### 强势概念重合度去重（截至 {c_ov.get('as_of')}，样本 {c_ov.get('concept_count')} 个概念）",
            f"- 概念列表：{'、'.join(c_ov.get('concepts') or [])}",
            f"- 成分去重：合计成员人次 {c_ov.get('summed_member_count')} → 合并独立成员 {c_ov.get('union_member_count')} 只（跨概念共享成分 {c_ov.get('shared_member_count')} 只）",
            f"- 代表股与强势股去重：前三大代表股槽位 {c_ov.get('top3_total_slots')} → 独立代表股 {c_ov.get('top3_unique_count')} 只（重复率 {_fmt_num(c_ov.get('top3_duplication_rate_pct'), 1, '%')}）；当日大涨≥3% 强势股合计人次 {c_ov.get('strong_stock_summed_count')} → 独立强势股 {c_ov.get('strong_stock_unique_count')} 只",
        ])
        pairs = c_ov.get("top_pairs") or []
        if pairs:
            lines.extend([
                "",
                "| 概念 A | 概念 B | 重合成分数 | 最小集重合率 | Jaccard | 共享前三大代表股 |",
                "|---|---|---:|---:|---:|---:|",
            ])
            for p in pairs[:8]:
                lines.append(
                    f"| {p['concept_a']} | {p['concept_b']} | {p['overlap_members']} | "
                    f"{_fmt_num(p['min_overlap_pct'], 1, '%')} | {_fmt_num(p['jaccard_pct'], 1, '%')} | {p['shared_top3']} |"
                )
        ex_rows = c_ov.get("concept_ex_shared") or []
        if ex_rows:
            lines.extend([
                "",
                "| 概念 | 总成分 | 共享成分 | 全部成分1日中位 | 剔共享成分1日中位 |",
                "|---|---:|---:|---:|---:|",
            ])
            for er in ex_rows:
                lines.append(
                    f"| {er['concept']} | {er['member_count']} | {er['shared_member_count']} | "
                    f"{_fmt_signed(er.get('median_ret_1d_pct'))} | {_fmt_signed(er.get('ex_shared_median_ret_1d_pct'))} |"
                )

    lines.append("")
    return "\n".join(lines)


def publish(
    date_value: str,
    output_root: Path = OUTPUT_ROOT,
    market_data_db: Path = MARKET_DATA_DB,
    market_regime_db: Path = MARKET_REGIME_DB,
    strategy_db: Path = STRATEGY_DB,
    market_context_dir: Path = MARKET_CONTEXT_DIR,
    dashboard_data_dir: Path = DASHBOARD_DATA_DIR,
) -> Path:
    date_yy, date_iso = normalize_date(date_value)
    payload = build_weekly_payload(
        date_iso,
        market_data_db=market_data_db,
        market_regime_db=market_regime_db,
        strategy_db=strategy_db,
        market_context_dir=market_context_dir,
        dashboard_data_dir=dashboard_data_dir,
    )
    md = render_weekly_markdown(payload)
    month_dir = output_root / f"20{date_yy[:4]}"
    out_path = month_dir / f"{payload['iso_week']}_weekly.md"
    atomic_write_text(out_path, md)
    return out_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate on-demand weekly fixed-sample analytics package.")
    parser.add_argument("--date", required=True, help="Target date (YYYY-MM-DD or YYMMDD).")
    parser.add_argument("--output-root", default=str(OUTPUT_ROOT), help="Output root directory.")
    args = parser.parse_args(argv)
    out_path = publish(args.date, output_root=Path(args.output_root))
    print(json.dumps({
        "date": args.date,
        "output": str(out_path),
        "size_bytes": out_path.stat().st_size,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
