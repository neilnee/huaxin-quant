#!/usr/bin/env python3
"""
Deterministic Markdown renderers for Huaxin Quant AI daily reports.

Splits the full machine JSON (`huaxin_quant_ai_report_<YYMMDD>.json`) into two
lightweight Markdown files optimized for web AI (Gemini / NotebookLM) indexing
and multi-day continuity reading:
  1. `YYYY-MM-DD_market.md` — market trend, indexes, breadth, daily hotspot,
     sector strength rankings, and sector capital flows.
  2. `YYYY-MM-DD_stocks.md` — trading signal conclusions and full VCP universe
     status conclusions without verbose per-stock scoring internals.
"""

from collections import Counter
import math

INDEX_LABELS = {
    "shanghai_composite": "上证指数",
    "csi300": "沪深300",
    "csi500": "中证500",
    "csi1000": "中证1000",
    "chinext": "创业板指",
    "star50": "科创50",
}

CATEGORY_LABELS = {
    "industry_sw_l1": "申万一级行业",
    "industry_sw_l2": "申万二级行业",
    "gn": "概念板块",
    "fg": "风格板块",
}

FOCUS_BLOOM_STATUSES = ("TRIGGERED", "MATURE", "COOLDOWN", "RISK_BLOCKED")

LEGACY_ROLE_LABELS = {
    "TODAY_TRIGGER": "当日触发",
    "TRIGGERED": "当日触发",
    "NEXT_DAY_PLAN": "次日计划",
    "PLAN": "次日计划",
}

LEGACY_SETUP_LABELS = {
    "PULLBACK_BUY": "回踩",
    "BREAKOUT_BUY": "突破",
    "RETEST_BUY": "回踩确认",
}

LEGACY_POSITION_LABELS = {
    "OBSERVE_MARKET": "市场观察",
    "OBSERVE_SECTOR": "板块观察",
    "OBSERVE_QUALITY": "质量观察",
    "PLAN_CONDITIONAL": "条件计划",
    "ACTIONABLE": "可执行",
}


def _fmt_num(value, digits: int = 2, suffix: str = "") -> str:
    if value is None or value == "":
        return "-"
    try:
        num = float(value)
    except (TypeError, ValueError):
        return str(value)
    return f"{num:.{digits}f}{suffix}"


def _sort_num(value, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) else default


def _fmt_signed(value, digits: int = 2, suffix: str = "%") -> str:
    if value is None or value == "":
        return "-"
    try:
        num = float(value)
    except (TypeError, ValueError):
        return str(value)
    sign = "+" if num > 0 else ""
    return f"{sign}{num:.{digits}f}{suffix}"


def _fmt_pct_ratio(value, digits: int = 2) -> str:
    """Format a 0..1 ratio as percentage (e.g. 0.0084 -> 0.84%)."""
    if value is None or value == "":
        return "-"
    try:
        return f"{float(value) * 100:.{digits}f}%"
    except (TypeError, ValueError):
        return str(value)


def _fmt_signed_pct_ratio(value, digits: int = 1) -> str:
    """Format a relative ratio lift as signed percentage (e.g. 0.383 -> +38.3%)."""
    if value is None or value == "":
        return "-"
    try:
        num = float(value) * 100
    except (TypeError, ValueError):
        return str(value)
    sign = "+" if num > 0 else ""
    return f"{sign}{num:.{digits}f}%"


def _fmt_bool_ma(above_ma20, above_ma60) -> str:
    m20 = "MA20上" if above_ma20 else ("MA20下" if above_ma20 is False else "-")
    m60 = "MA60上" if above_ma60 else ("MA60下" if above_ma60 is False else "-")
    return f"{m20}/{m60}"


def _clean_cell(value) -> str:
    if value is None or value == "":
        return "-"
    return str(value).replace("|", "/").replace("\n", " ").strip()


def _report_date_iso(report: dict) -> str:
    if report.get("report_date"):
        return str(report["report_date"])
    yy = str(report.get("report_date_yy") or "")
    if len(yy) == 6 and yy.isdigit():
        return f"20{yy[:2]}-{yy[2:4]}-{yy[4:6]}"
    return "unknown-date"


def render_market_markdown(report: dict) -> str:
    date_iso = _report_date_iso(report)
    mt = report.get("market_trend") or {}
    meta = mt.get("meta") or {}
    state = mt.get("state") or {}
    lv = mt.get("llm_validation") or {}

    lines: list[str] = [
        f"# Huaxin Quant 市场行情与板块资金 ({date_iso})",
        "",
        f"- 日期：{date_iso} | 数据状态：{_clean_cell(meta.get('data_status'))} | 策略版本：{_clean_cell(meta.get('strategy_version'))}",
    ]

    # 1. Market state & LLM commentary
    lines.extend(["", "## 一、市场状态与解读"])
    risk_tags = "、".join(state.get("risk_tags") or []) or "无"
    local_opp = "有" if state.get("local_opportunity") else "无"
    lines.append(
        f"- 市场状态：**{_clean_cell(state.get('label'))}** (`{_clean_cell(state.get('confirmed_state'))}`，"
        f"候选 `{_clean_cell(state.get('candidate_state'))}`，持续 {state.get('duration_days', '-')} 天)"
    )
    lines.append(
        f"- 局部机会：{local_opp}（{_clean_cell(state.get('local_opportunity_basis'))}） | "
        f"持续主线 {state.get('persistent_mainline_count', '-')} | "
        f"强势行业 {state.get('strong_industry_count', '-')} | "
        f"强势概念 {state.get('strong_concept_count', '-')} | "
        f"风险标签：{risk_tags}"
    )
    if state.get("transition"):
        lines.append(f"- 状态切换：{_clean_cell(state.get('transition'))}")
    if state.get("analysis"):
        safe_flag = lv.get("analysis_safe_to_use")
        val_note = f"来源={_clean_cell(state.get('analysis_source'))}, 校验={_clean_cell(lv.get('status'))}, safe={safe_flag}"
        lines.append(f"- 市场解读（{val_note}）：{str(state['analysis']).strip()}")
        conflicts = lv.get("fact_conflicts") or []
        if conflicts:
            lines.append(f"- 解读校验冲突：{'; '.join(str(c) for c in conflicts)}")

    # 2. Broad indexes & breadth
    lines.extend([
        "",
        "## 二、宽基指数与全A广度",
        "",
        "| 指数 | 收盘 | 1日 | 5日 | 20日 | 均线位置 | 20日量比 | 趋势分 |",
        "|---|---:|---:|---:|---:|---|---:|---:|",
    ])
    indexes = mt.get("indexes") or {}
    for key, idx_data in indexes.items():
        if not isinstance(idx_data, dict):
            continue
        label = INDEX_LABELS.get(key, key)
        lines.append(
            f"| {label} | {_fmt_num(idx_data.get('close'))} | {_fmt_signed(idx_data.get('return_1'))} | "
            f"{_fmt_signed(idx_data.get('return_5'))} | {_fmt_signed(idx_data.get('return_20'))} | "
            f"{_fmt_bool_ma(idx_data.get('above_ma20'), idx_data.get('above_ma60'))} | "
            f"{_fmt_num(idx_data.get('volume_ratio_20'), 2, 'x')} | {_fmt_num(idx_data.get('trend_score'), 1)} |"
        )

    all_a = (mt.get("breadth") or {}).get("all_a") or {}
    if all_a:
        lines.append("")
        lines.append(
            f"- 全A广度（有效 {all_a.get('valid_count', '-')}/{all_a.get('universe_size', '-')}）："
            f"涨 {all_a.get('advance_count', '-')} / 跌 {all_a.get('decline_count', '-')} / 平 {all_a.get('flat_count', '-')} | "
            f"上涨占比 {_fmt_num(all_a.get('advance_ratio'), 2, '%')} | "
            f"中位数 {_fmt_signed(all_a.get('median_return_1'))} | "
            f"站上MA20 {_fmt_num(all_a.get('above_ma20_ratio'), 2, '%')} | "
            f"站上MA60 {_fmt_num(all_a.get('above_ma60_ratio'), 2, '%')} | "
            f"新高/新低 {_fmt_num(all_a.get('new_high_ratio'), 2, '%')}/{_fmt_num(all_a.get('new_low_ratio'), 2, '%')}"
        )

    # 3. Daily hotspot
    dh = report.get("daily_hotspot") or {}
    lines.extend(["", "## 三、每日主线热点"])
    lines.append(
        f"- 主线：**{_clean_cell(dh.get('name'))}**（状态={_clean_cell(dh.get('status'))}，催化={_clean_cell(dh.get('catalyst_status'))}）"
    )
    if dh.get("core_event"):
        lines.append(f"- 核心事件：{str(dh['core_event']).strip()}")
    if dh.get("narrative_logic"):
        lines.append(f"- 传导逻辑：{str(dh['narrative_logic']).strip()}")
    blocks = dh.get("strong_blocks") or []
    if blocks:
        blk_text = "；".join(
            f"{_clean_cell(b.get('block_name'))}(日分{_fmt_num(b.get('daily_score'), 1)},中位{_fmt_signed(b.get('median_return_1'))},广度{_fmt_num(b.get('up_breadth'), 0, '%')})"
            for b in blocks
        )
        lines.append(f"- 强势板块：{blk_text}")
    stocks = dh.get("strong_stocks") or []
    if stocks:
        stk_text = "；".join(
            f"{_clean_cell(s.get('code'))} {_clean_cell(s.get('name'))}({_fmt_signed(s.get('return_1'))},量比{_fmt_num(s.get('volume_ratio_20'), 2, 'x')})"
            for s in stocks
        )
        lines.append(f"- 代表股：{stk_text}")
    evidence = dh.get("evidence") or []
    if evidence:
        ev_text = "；".join(
            f"[{_clean_cell(e.get('date'))}] {_clean_cell(e.get('title'))}"
            for e in evidence[:5]
            if isinstance(e, dict)
        )
        if ev_text:
            lines.append(f"- 催化证据：{ev_text}")

    # 4. Sector strength rankings
    lines.extend(["", "## 四、板块强度排名（20日相对强度）"])
    categories = (report.get("sector_strength_rankings") or {}).get("categories") or {}
    for cat_key in ("industry_sw_l1", "industry_sw_l2", "gn", "fg"):
        items = categories.get(cat_key) or []
        if not items:
            continue
        cat_label = CATEGORY_LABELS.get(cat_key, cat_key)
        lines.extend([
            "",
            f"### {cat_label}（Top {len(items)}）",
            "",
            "| 排名 | 板块 | 1日 | 5日 | 20日 | RS20 | 阶段/健康/层 | 代表股 |",
            "|---:|---|---:|---:|---:|---:|---|---|",
        ])
        for it in items:
            if not isinstance(it, dict):
                continue
            reps = it.get("representative_stocks") or []
            rep_s = "、".join(_clean_cell(r.get("name")) for r in reps[:3] if isinstance(r, dict)) or "-"
            phase = "/".join(
                str(x)
                for x in (it.get("sector_phase"), it.get("sector_health"), it.get("sector_policy_tier"))
                if x
            ) or "-"
            lines.append(
                f"| {it.get('rank_20', it.get('rank', '-'))} | {_clean_cell(it.get('block_name'))} | "
                f"{_fmt_signed(it.get('return_1'))} | {_fmt_signed(it.get('return_5'))} | "
                f"{_fmt_signed(it.get('return_20'))} | {_fmt_signed(it.get('relative_strength_20'), 2, '')} | "
                f"{_clean_cell(phase)} | {rep_s} |"
            )

    # 5. Sector capital observer
    sc = report.get("sector_capital") or {}
    sc_meta = sc.get("meta") or {}
    inflow = sc.get("inflow_sectors") or []
    outflow = sc.get("outflow_sectors") or []
    legacy_sectors = sc.get("sectors") or []
    if not inflow and not outflow and legacy_sectors:
        lines.extend([
            "",
            "## 五、板块资金观测",
            f"- 资金观测状态：{_clean_cell(sc_meta.get('status'))} | 资金迁移候选 {len(legacy_sectors)} 个（v1 口径）",
            "",
            "### 资金迁移候选板块",
            "",
            "| 板块 | 状态 | 持续 | 迁移分 | 成交占比 | 历史分位 | 1日/3日抬升 | 主力/集中 | 代表股 |",
            "|---|---|---:|---:|---:|---:|---|---|---|",
        ])
        for s in legacy_sectors:
            if not isinstance(s, dict):
                continue
            tops = s.get("top_stocks") or []
            top_s = "、".join(_clean_cell(t.get("name")) for t in tops[:3] if isinstance(t, dict)) or "-"
            flags = []
            main_order = s.get("main_order") or {}
            if isinstance(main_order, dict) and main_order.get("state"):
                flags.append(str(main_order["state"]))
            if s.get("concentrated"):
                flags.append("高度集中")
            flag_s = "/".join(flags) or "-"
            lift_s = f"{_fmt_signed_pct_ratio(s.get('share_lift_1d'))}/{_fmt_signed_pct_ratio(s.get('share_lift_3d'))}"
            lines.append(
                f"| {_clean_cell(s.get('sw_name'))} | {_clean_cell(s.get('turnover_state'))} | "
                f"{s.get('persistence_days', '-')}天 | {_fmt_num(s.get('migration_score'), 1)} | "
                f"{_fmt_pct_ratio(s.get('market_share'))} | {_fmt_num(s.get('share_history_percentile'), 0, '%')} | "
                f"{lift_s} | {_clean_cell(flag_s)} | {top_s} |"
            )
    else:
        lines.extend([
            "",
            "## 五、板块资金观测",
            f"- 资金观测状态：{_clean_cell(sc_meta.get('status'))} | 流入候选 {len(inflow)} 个 | 流出警示 {len(outflow)} 个",
        ])
        for title, bucket in (("流入板块", inflow), ("流出板块", outflow)):
            if not bucket:
                continue
            lines.extend([
                "",
                f"### {title}",
                "",
                "| 板块 | 状态 | 持续 | 资金分 | 成交占比 | 历史分位 | 1日相对CMF | 主力/背离 | 代表股 |",
                "|---|---|---:|---:|---:|---:|---:|---|---|",
            ])
            for s in bucket:
                if not isinstance(s, dict):
                    continue
                tops = s.get("top_stocks") or []
                top_s = "、".join(_clean_cell(t.get("name")) for t in tops[:3] if isinstance(t, dict)) or "-"
                flags = []
                if s.get("main_divergence"):
                    flags.append("背离")
                if s.get("main_outflow_confirmed"):
                    flags.append("主力流出确认")
                if s.get("crowded_warning"):
                    flags.append("拥挤预警")
                main_order = s.get("main_order") or {}
                if isinstance(main_order, dict) and main_order.get("state"):
                    flags.insert(0, str(main_order["state"]))
                flag_s = "/".join(flags) or "-"
                lines.append(
                    f"| {_clean_cell(s.get('sw_name'))} | {_clean_cell(s.get('flow_state'))} | "
                    f"{s.get('persistence_days', '-')}天 | {_fmt_num(s.get('flow_score'), 1)} | "
                    f"{_fmt_pct_ratio(s.get('market_share'))} | {_fmt_num(s.get('share_history_percentile'), 0, '%')} | "
                    f"{_fmt_signed(s.get('rel_cmf_1d'), 3, '')} | {_clean_cell(flag_s)} | {top_s} |"
                )

    lines.append("")
    return "\n".join(lines)


def _format_signal_prices(item: dict) -> tuple[str, str]:
    sem = item.get("trade_price_semantics") or {}
    structure = sem.get("structure") or {}
    window = sem.get("window") or {}
    w_low = window.get("window_low")
    w_high = window.get("window_high")
    matched = sem.get("matched_plan")
    plan = (sem.get("plans") or {}).get(matched) if matched else None
    if not isinstance(plan, dict):
        plan = {}

    if w_low is not None and w_high is not None:
        win_s = f"{_fmt_num(w_low)}–{_fmt_num(w_high)}"
    elif matched == "breakout" and plan.get("trigger_price") is not None:
        win_s = f"触发{_fmt_num(plan.get('trigger_price'))}"
    elif matched == "pullback" and plan.get("support_price") is not None:
        win_s = f"支撑{_fmt_num(plan.get('support_price'))}"
    elif matched == "retest":
        if plan.get("price_low") is not None and plan.get("price_high") is not None:
            win_s = f"回踩{_fmt_num(plan.get('price_low'))}–{_fmt_num(plan.get('price_high'))}"
        elif plan.get("confirm_price") is not None:
            win_s = f"确认{_fmt_num(plan.get('confirm_price'))}"
        else:
            win_s = "-"
    else:
        win_s = "-"

    pivot = next(
        (
            v
            for v in (
                structure.get("structure_pivot"),
                structure.get("pivot_price"),
                item.get("structure_pivot"),
                item.get("pivot_price"),
            )
            if v is not None
        ),
        None,
    )
    invalid = structure.get("structure_invalid_price")
    if invalid is None:
        invalid = item.get("structure_invalid_price")
    if invalid is None:
        invalid = plan.get("invalid_price")
    struct_s = f"{_fmt_num(pivot)}/{_fmt_num(invalid)}"
    return win_s, struct_s


def _format_signal_label(item: dict) -> str:
    label = item.get("signal_label") or item.get("signal_type")
    if label:
        return _clean_cell(label)
    role_raw = item.get("record_role") or item.get("signal_kind")
    role_s = LEGACY_ROLE_LABELS.get(role_raw, role_raw)
    setup_raw = item.get("setup_signal")
    setup_s = LEGACY_SETUP_LABELS.get(setup_raw, setup_raw)
    parts = [p for p in (role_s, setup_s) if p]
    return _clean_cell("·".join(parts)) if parts else "-"


def _format_environment_summary(item: dict) -> str:
    if item.get("environment_summary"):
        return _clean_cell(item["environment_summary"])
    pos = item.get("market_position_range")
    if isinstance(pos, list) and len(pos) == 2:
        return f"{pos[0]:g}%-{pos[1]:g}%"
    parts = []
    pos_status = item.get("position_status")
    if pos_status:
        parts.append(LEGACY_POSITION_LABELS.get(pos_status, str(pos_status)))
    sec_bits = []
    if item.get("sector_state"):
        sec_bits.append(str(item["sector_state"]))
    if item.get("sector_health"):
        sec_bits.append(str(item["sector_health"]))
    sec_s = "/".join(sec_bits)
    if sec_s:
        tier = item.get("sector_policy_tier")
        parts.append(f"板块{sec_s}({tier})" if tier else f"板块{sec_s}")
    return _clean_cell(" · ".join(parts)) if parts else _clean_cell(pos)


def _format_capital_hint(item: dict) -> str:
    cap = item.get("capital_support") or {}
    if not isinstance(cap, dict) or cap.get("status") in (None, "unavailable"):
        return "-"
    parts = []
    if cap.get("main_order_state"):
        parts.append(str(cap["main_order_state"]))
    if cap.get("margin_state"):
        parts.append(str(cap["margin_state"]))
    return "/".join(parts) or str(cap.get("status"))


def render_stocks_markdown(report: dict) -> str:
    date_iso = _report_date_iso(report)
    ts = report.get("trading_signals") or {}
    ts_items = ts.get("items") or []
    ts_summary = ts.get("summary") or {}
    notice = ts.get("market_notice") or {}

    if any(k in ts_summary for k in ("accumulation", "breakout", "retest", "pending_data")):
        count_line = (
            f"- 信号计数：总计 {ts_summary.get('total', len(ts_items))} "
            f"（蓄力 {ts_summary.get('accumulation', 0)} / 突破 {ts_summary.get('breakout', 0)} / "
            f"回踩 {ts_summary.get('retest', 0)} / 数据待补 {ts_summary.get('pending_data', 0)}）"
        )
    elif any(k in ts_summary for k in ("triggered", "planned", "plan_hits")):
        count_line = (
            f"- 信号计数：总计 {ts_summary.get('total', len(ts_items))} "
            f"（当日触发 {ts_summary.get('triggered', 0)} / 计划命中 {ts_summary.get('plan_hits', 0)} / "
            f"次日计划 {ts_summary.get('planned', 0)}）"
        )
    else:
        count_line = (
            f"- 信号计数：总计 {ts_summary.get('total', len(ts_items))} "
            f"（蓄力 {ts_summary.get('accumulation', 0)} / 突破 {ts_summary.get('breakout', 0)} / "
            f"回踩 {ts_summary.get('retest', 0)} / 数据待补 {ts_summary.get('pending_data', 0)}）"
        )

    lines: list[str] = [
        f"# Huaxin Quant 交易信号与股票池状态 ({date_iso})",
        "",
        "## 一、交易信号结论",
        f"- 市场提示：**{_clean_cell(notice.get('label'))}** — {_clean_cell(notice.get('advice'))}",
        count_line,
    ]

    if ts_items:
        lines.extend([
            "",
            "| 代码 | 名称 | 板块 | 信号 | 收盘 | 窗口区间 | 枢轴/失效 | 结构分 | 环境/仓位 | 财务 | 资金 |",
            "|---|---|---|---|---:|---|---|---:|---|---|---|",
        ])
        for it in ts_items:
            if not isinstance(it, dict):
                continue
            win_s, struct_s = _format_signal_prices(it)
            env_s = _format_environment_summary(it)
            fin_s = _clean_cell(it.get("financial_status"))
            cap_s = _clean_cell(_format_capital_hint(it))
            sig_label = _format_signal_label(it)
            lines.append(
                f"| {_clean_cell(it.get('code'))} | {_clean_cell(it.get('name'))} | {_clean_cell(it.get('sector_name'))} | "
                f"{sig_label} | {_fmt_num(it.get('close'))} | {win_s} | {struct_s} | "
                f"{_fmt_num(it.get('structure_score'), 1)} | {env_s} | {fin_s} | {cap_s} |"
            )

    # 2. Full VCP stock pool status conclusions
    vcp = report.get("vcp_structures") or {}
    vcp_summary = vcp.get("summary") or {}
    vcp_items = [x for x in (vcp.get("items") or []) if isinstance(x, dict)]
    bloom_counts = Counter(x.get("bloom_status") or "UNKNOWN" for x in vcp_items)
    stage_counts = Counter(x.get("model2_stage") or "UNKNOWN" for x in vcp_items)

    lines.extend([
        "",
        f"## 二、VCP 股票池全量状态结论（共 {len(vcp_items)} 只）",
        "- Bloom 状态分布：" + (" / ".join(f"{k}:{v}" for k, v in bloom_counts.most_common()) or "-"),
        "- 模型二阶段分布：" + (" / ".join(f"{k}:{v}" for k, v in stage_counts.most_common()) or "-"),
        f"- 生命周期摘要：活跃 {vcp_summary.get('active_total', '-')} / 突破后 {vcp_summary.get('post_breakout_total', '-')} / "
        f"新进 {vcp_summary.get('new_entries', '-')} / 冷却 {vcp_summary.get('cooldown', '-')} / "
        f"退出 {vcp_summary.get('exits', '-')} / 数据异常 {vcp_summary.get('data_issues', '-')}",
    ])

    focus_set = set(FOCUS_BLOOM_STATUSES)
    focus_items = [
        x for x in vcp_items
        if x.get("bloom_status") in focus_set or x.get("event_type") == "NEW_ENTRY"
    ]
    focus_codes = {x.get("code") for x in focus_items}
    status_order = {name: i for i, name in enumerate(FOCUS_BLOOM_STATUSES)}

    if focus_items:
        lines.extend([
            "",
            f"### 重点状态标的（TRIGGERED / MATURE / COOLDOWN / RISK_BLOCKED / NEW_ENTRY，共 {len(focus_items)} 只）",
            "",
            "| 代码 | 名称 | 行业 | 状态 | 阶段 | 事件 | 收盘 | 枢轴/失效 | 结构分 | 提示 |",
            "|---|---|---|---|---|---|---:|---|---:|---|",
        ])
        for x in sorted(
            focus_items,
            key=lambda r: (status_order.get(r.get("bloom_status"), 99), -_sort_num(r.get("structure_score"))),
        ):
            hint_parts = [p for p in (x.get("model2_setup_signal"), x.get("model2_action_hint")) if p and p != "NONE"]
            hint_s = "/".join(hint_parts) or "-"
            lines.append(
                f"| {_clean_cell(x.get('code'))} | {_clean_cell(x.get('name'))} | {_clean_cell(x.get('sw_l2_name'))} | "
                f"{_clean_cell(x.get('bloom_status'))} | {_clean_cell(x.get('model2_stage'))} | "
                f"{_clean_cell(x.get('event_type'))} | {_fmt_num(x.get('close'))} | "
                f"{_fmt_num(x.get('pivot_price'))}/{_fmt_num(x.get('invalid_price'))} | "
                f"{_fmt_num(x.get('structure_score'), 1)} | {_clean_cell(hint_s)} |"
            )

    # All remaining stocks grouped by bloom_status (compact single-entry conclusions)
    remaining_groups = ["FORMING", "EARLY"]
    other_statuses = sorted(
        {x.get("bloom_status") or "OTHER" for x in vcp_items if x.get("code") not in focus_codes}
        - set(remaining_groups)
    )
    for st_name in remaining_groups + other_statuses:
        group = [
            x for x in vcp_items
            if x.get("code") not in focus_codes and (x.get("bloom_status") or "OTHER") == st_name
        ]
        if not group:
            continue
        group.sort(key=lambda r: -_sort_num(r.get("structure_score")))
        lines.extend([
            "",
            f"### {st_name} 状态（共 {len(group)} 只，格式：代码 名称｜行业｜阶段｜结构分｜收盘）",
        ])
        entries = [
            f"{_clean_cell(x.get('code'))} {_clean_cell(x.get('name'))}｜{_clean_cell(x.get('sw_l2_name'))}｜"
            f"{_clean_cell(x.get('model2_stage'))}｜{_fmt_num(x.get('structure_score'), 1)}｜{_fmt_num(x.get('close'))}"
            for x in group
        ]
        lines.append("；".join(entries))

    lines.append("")
    return "\n".join(lines)


def render_ai_daily_markdown_pair(report: dict) -> tuple[tuple[str, str], tuple[str, str]]:
    """Return ((market_filename, market_md), (stocks_filename, stocks_md))."""
    date_iso = _report_date_iso(report)
    return (
        (f"{date_iso}_market.md", render_market_markdown(report)),
        (f"{date_iso}_stocks.md", render_stocks_markdown(report)),
    )
