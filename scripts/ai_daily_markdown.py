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


def _fmt_ratio_with_pct(num: int, den: int, digits: int = 1) -> str:
    if den <= 0:
        return f"{num}/{den} (-)"
    return f"{num}/{den} ({num / den * 100:.{digits}f}%)"


def _format_data_quality_lines(report: dict) -> list[str]:
    dq = report.get("data_quality") or {}
    mt = report.get("market_trend") or {}
    mt_meta = mt.get("meta") or {}
    lv = mt.get("llm_validation") or {}
    sc_meta = (report.get("sector_capital") or {}).get("meta") or {}

    m_status = _clean_cell(dq.get("market_data_status") or mt_meta.get("data_status"))
    llm_status = _clean_cell(dq.get("market_llm_validation_status") or lv.get("status"))
    llm_safe = dq.get("market_llm_safe_to_use") if "market_llm_safe_to_use" in dq else lv.get("analysis_safe_to_use")

    cap_status = _clean_cell(dq.get("capital_status") or sc_meta.get("status"))
    used = dq.get("capital_requests_used") if dq.get("capital_requests_used") is not None else sc_meta.get("requests_used")
    budget = dq.get("capital_request_budget") if dq.get("capital_request_budget") is not None else sc_meta.get("request_budget")
    cap_errs = dq.get("capital_errors") or sc_meta.get("errors") or []
    budget_s = f"{used}/{budget}" if used is not None and budget is not None else "-"

    quant_stats = dq.get("quant_stats") or {}
    adj_warnings = dq.get("quant_adjustment_warnings") or quant_stats.get("adjustment_warnings") or []
    pull_fail = quant_stats.get("pull_fail")
    if adj_warnings:
        adj_parts = []
        for w in adj_warnings:
            if isinstance(w, dict):
                adj_parts.append(
                    f"{_clean_cell(w.get('code'))} {_clean_cell(w.get('name'))}"
                    f"({w.get('ex_date') or '-'}): {_clean_cell(w.get('reason'))}"
                )
            else:
                adj_parts.append(_clean_cell(w))
        quant_s = f"复权提示 {len(adj_warnings)} 项（{'；'.join(adj_parts)}）"
    else:
        quant_s = "无复权冲突拦截"
    if pull_fail is not None and int(pull_fail) > 0:
        quant_s += f"；行情拉取失败 {int(pull_fail)} 只"

    return [
        f"- 数据质量（三项分列，互不背书）：",
        f"  - 市场数据与解读：数据状态 `{m_status}` | 市场解读校验 `{llm_status}`（`safe={llm_safe}`）",
        f"  - 资金观测：状态 `{cap_status}` | 请求预算 `{budget_s}` | 报错 `{len(cap_errs)}`",
        f"  - Quant 覆盖与复权：{quant_s}",
    ]


def _format_sector_eligibility(item: dict) -> tuple[str, str]:
    elig = item.get("sector_eligible")
    flag_s = "是" if elig is True else ("否" if elig is False else "-")
    parts = []
    phase = item.get("sector_phase") or item.get("sector_state")
    health = item.get("sector_health")
    h_level = item.get("sector_health_level")
    if phase:
        sec_str = str(phase)
        if health:
            lvl_s = f"{int(h_level):+d}" if isinstance(h_level, (int, float)) and not isinstance(h_level, bool) else (str(h_level) if h_level is not None else "")
            sec_str += f"/{health}({lvl_s})" if lvl_s else f"/{health}"
        parts.append(sec_str)
    env_s = _format_environment_summary(item)
    if env_s and env_s != "-":
        if not parts or env_s not in parts[0]:
            parts.append(env_s)
    reason_s = " · ".join(parts) if parts else "-"
    return flag_s, _clean_cell(reason_s)


def render_market_markdown(report: dict) -> str:
    date_iso = _report_date_iso(report)
    mt = report.get("market_trend") or {}
    meta = mt.get("meta") or {}
    state = mt.get("state") or {}
    explainer = mt.get("state_explainer") or {}
    recent_hits = mt.get("recent_state_hits") or []
    liquidity = mt.get("liquidity") or {}
    lv = mt.get("llm_validation") or {}

    lines: list[str] = [
        f"# Huaxin Quant 市场行情与板块资金 ({date_iso})",
        "",
        f"- 日期：{date_iso} | 策略版本：{_clean_cell(meta.get('strategy_version'))}",
    ]
    lines.extend(_format_data_quality_lines(report))

    # 1. Market state & LLM commentary
    lines.extend(["", "## 一、市场状态与解读"])
    risk_tags = "、".join(state.get("risk_tags") or []) or "无"
    local_opp = "有" if state.get("local_opportunity") else "无"
    lines.append(
        f"- 市场状态（确认 vs 候选）：**{_clean_cell(state.get('label'))}**（确认 `{_clean_cell(state.get('confirmed_state'))}`，"
        f"当日候选 `{_clean_cell(state.get('candidate_state'))}`，持续 {state.get('duration_days', '-')} 天）"
    )
    matched = ((explainer.get("current") or {}).get("matched")) or []
    if matched:
        lines.append(f"- 触发分项：{'；'.join(str(x) for x in matched)}")
    if recent_hits:
        hit_parts = [
            f"{_clean_cell(h.get('trade_date'))} 候选 `{_clean_cell(h.get('raw_state'))}` / 确认 `{_clean_cell(h.get('confirmed_state'))}`"
            for h in recent_hits
            if isinstance(h, dict)
        ]
        if hit_parts:
            lines.append(f"- 最近{len(hit_parts)}日状态命中：{'；'.join(hit_parts)}")
    if liquidity:
        affects = liquidity.get("affects_market_state")
        affect_s = "是" if affects is True else "否（仅观察叠加，不改变市场状态）"
        lines.append(
            f"- 市场量能叠加：5日/20日成交额比 {_fmt_num(liquidity.get('turnover_ratio_5_20'), 3, 'x')}"
            f"（{_clean_cell(liquidity.get('level_label'))} · {_clean_cell(liquidity.get('overlay_label'))}）"
            f" | 上涨股成交占比 {_fmt_num(liquidity.get('up_amount_share'), 2, '%')}"
            f" | Top10%成交集中 {_fmt_num(liquidity.get('top10_amount_share'), 2, '%')}"
            f" | 量能是否参与状态判定：{affect_s}"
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
    sector_roll = ((report.get("daily_analytics") or {}).get("sector_roll")) or {}
    roll_by_kind = sector_roll.get("by_kind") or {}
    roll_out_date = sector_roll.get("roll_out_date")
    if roll_out_date:
        lines.append(
            f"- 滚动归因口径（D5）：`近5日/滚出5日(RS5)` 对照当日5日相对全A收益与20个交易日前（{roll_out_date}）滚出窗口的5日相对全A收益；中位数不可直接相加，仅作近似归因。"
        )
    for cat_key in ("industry_sw_l1", "industry_sw_l2", "gn", "fg"):
        items = categories.get(cat_key) or []
        if not items:
            continue
        cat_label = CATEGORY_LABELS.get(cat_key, cat_key)
        kind_roll = roll_by_kind.get(cat_key) or {}
        has_roll = cat_key in ("industry_sw_l1", "industry_sw_l2") and bool(kind_roll) and bool(roll_out_date)
        if has_roll:
            lines.extend([
                "",
                f"### {cat_label}（Top {len(items)}）",
                "",
                "| 排名 | 板块 | 1日 | 5日 | 20日 | RS20 | 近5日/滚出5日(RS5) | 阶段/健康/层 | 代表股 |",
                "|---:|---|---:|---:|---:|---:|---|---|---|",
            ])
        else:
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
            if has_roll:
                rinfo = kind_roll.get(str(it.get("block_name") or "")) or {}
                roll_cell = f"{_fmt_signed(rinfo.get('rs_5'), 2, '')} / {_fmt_signed(rinfo.get('roll_out_rs_5'), 2, '')}"
                lines.append(
                    f"| {it.get('rank_20', it.get('rank', '-'))} | {_clean_cell(it.get('block_name'))} | "
                    f"{_fmt_signed(it.get('return_1'))} | {_fmt_signed(it.get('return_5'))} | "
                    f"{_fmt_signed(it.get('return_20'))} | {_fmt_signed(it.get('relative_strength_20'), 2, '')} | "
                    f"{roll_cell} | {_clean_cell(phase)} | {rep_s} |"
                )
            else:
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
        used_req = sc_meta.get("requests_used")
        budget_req = sc_meta.get("request_budget")
        req_s = f"{used_req}/{budget_req}" if used_req is not None and budget_req is not None else "-"
        lines.extend([
            "",
            "## 五、板块资金观测",
            f"- 资金观测状态：`{_clean_cell(sc_meta.get('status'))}` | 请求预算 `{req_s}` | 流入候选 {len(inflow)} 个 | 流出警示 {len(outflow)} 个",
            "- 口径说明：`近5日同向` 为近5日相对承接同向日数（≠连续天数）；`当日主力占比` 与 `有效样本均值` 分列；映射为 `weak/unavailable` 时不引用大单幅度；`系统拥挤预警` 为系统字段（仅放量过热且近3日主力完整流入时为“是”），`60日分位` 仅为描述性历史位置。",
        ])
        for title, bucket, is_inflow in (("流入板块", inflow, True), ("流出板块", outflow, False)):
            if not bucket:
                continue
            lines.extend([
                "",
                f"### {title}",
                "",
                "| 板块 | 状态 | 近5日同向 | 连续天数 | 资金分 | 成交占比 | 60日分位 | 系统拥挤预警 | 1日相对CMF | 映射状态 | 主力数据日 | 近3日有效/缺日 | 当日主力占比 | 有效样本均值 | 主力状态/提示 | 代表股 |",
                "|---|---|---:|---:|---:|---:|---:|---|---:|---|---|---|---:|---:|---|---|",
            ])
            for s in bucket:
                if not isinstance(s, dict):
                    continue
                tops = s.get("top_stocks") or []
                top_s = "、".join(_clean_cell(t.get("name")) for t in tops[:3] if isinstance(t, dict)) or "-"
                same_dir = s.get("same_dir_days_5d")
                if same_dir is None:
                    same_dir = s.get("rel_pos_days_5d") if is_inflow else s.get("rel_neg_days_5d")
                if same_dir is None:
                    same_dir = s.get("persistence_days")
                same_dir_s = f"{int(same_dir)}/5" if same_dir is not None else "-"
                consec = s.get("consecutive_days")
                consec_s = f"{int(consec)}天" if consec is not None else "-"
                crowded_s = "是" if s.get("crowded_warning") else "否"

                mapping = s.get("mapping") or {}
                map_quality = str(mapping.get("quality") or "").strip() if isinstance(mapping, dict) else ""
                map_s = map_quality or "-"
                map_unusable = map_quality in ("weak", "unavailable")

                main_order = s.get("main_order") or {}
                flags = []
                if map_unusable:
                    mo_date_s = "-"
                    recent_3d_s = "映射不可用"
                    latest_mo_s = "映射不可用"
                    mean_mo_s = "映射不可用"
                    flags.append("映射不可用(不引用大单)")
                else:
                    mo_date_s = _clean_cell(main_order.get("data_date"))
                    missing_dates = main_order.get("missing_recent_3d_dates") or []
                    valid_cnt = main_order.get("recent_3d_valid_count")
                    if valid_cnt is None and "missing_recent_3d_dates" in main_order:
                        valid_cnt = max(0, 3 - len(missing_dates))
                    if valid_cnt is not None:
                        if missing_dates:
                            short_miss = ",".join(str(d)[5:] if len(str(d)) == 10 else str(d) for d in missing_dates)
                            recent_3d_s = f"{int(valid_cnt)}/3(缺{short_miss})"
                        else:
                            recent_3d_s = f"{int(valid_cnt)}/3(完整)"
                    else:
                        recent_3d_s = "-"
                    latest_r = main_order.get("latest_ratio")
                    mean_r = main_order.get("mean_3d_ratio")
                    latest_mo_s = _fmt_signed_pct_ratio(latest_r, 2)
                    mean_mo_s = _fmt_signed_pct_ratio(mean_r, 2)
                    if main_order.get("state"):
                        flags.append(str(main_order["state"]))
                    if main_order.get("recent_3d_complete") is False:
                        flags.append("近3日待补")
                    if latest_r is not None and mean_r is not None:
                        if float(latest_r) > 0 and float(mean_r) <= 0:
                            flags.append("当日转正/均值仍负")
                        elif float(latest_r) > 0 and float(mean_r) > 0 and main_order.get("recent_3d_complete") is True:
                            flags.append("多日转正")
                if s.get("main_divergence"):
                    flags.append("主力背离")
                if s.get("main_outflow_confirmed"):
                    flags.append("主力共振流出")
                if s.get("concentrated"):
                    flags.append("单股主导")
                flag_s = "/".join(flags) or "-"
                lines.append(
                    f"| {_clean_cell(s.get('sw_name'))} | {_clean_cell(s.get('flow_state'))} | "
                    f"{same_dir_s} | {consec_s} | {_fmt_num(s.get('flow_score'), 1)} | "
                    f"{_fmt_pct_ratio(s.get('market_share'))} | {_fmt_num(s.get('share_history_percentile'), 0, '%')} | "
                    f"{crowded_s} | {_fmt_signed(s.get('rel_cmf_1d'), 3, '')} | {_clean_cell(map_s)} | "
                    f"{mo_date_s} | {_clean_cell(recent_3d_s)} | {latest_mo_s} | {mean_mo_s} | "
                    f"{_clean_cell(flag_s)} | {top_s} |"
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
    ts_items = [x for x in (ts.get("items") or []) if isinstance(x, dict)]
    ts_summary = ts.get("summary") or {}
    notice = ts.get("market_notice") or {}

    total_sig = len(ts_items) if ts_items else int(ts_summary.get("total") or 0)
    is_legacy_sig = (
        not any(k in ts_summary for k in ("accumulation", "breakout", "retest", "pending_data"))
        and any(k in ts_summary for k in ("triggered", "planned", "plan_hits"))
    )
    if is_legacy_sig:
        count_line = (
            f"- 信号汇总（{date_iso}，总计 {total_sig}）："
            f"当日触发 {_fmt_ratio_with_pct(int(ts_summary.get('triggered') or 0), total_sig)} / "
            f"计划命中 {ts_summary.get('plan_hits', 0)} / "
            f"次日计划 {_fmt_ratio_with_pct(int(ts_summary.get('planned') or 0), total_sig)}"
        )
    else:
        acc_cnt = sum(1 for x in ts_items if str(x.get("signal_type") or "").upper() == "ACCUMULATION") if ts_items else int(ts_summary.get("accumulation") or 0)
        brk_items = [x for x in ts_items if str(x.get("signal_type") or "").upper() == "BREAKOUT"]
        brk_cnt = len(brk_items) if ts_items else int(ts_summary.get("breakout") or 0)
        new_brk_cnt = sum(1 for x in brk_items if str(x.get("breakout_date") or "") == date_iso)
        ret_cnt = sum(1 for x in ts_items if str(x.get("signal_type") or "").upper() == "RETEST") if ts_items else int(ts_summary.get("retest") or 0)
        pend_cnt = sum(1 for x in ts_items if str(x.get("signal_type") or "").upper() == "DATA_PENDING") if ts_items else int(ts_summary.get("pending_data") or 0)
        count_line = (
            f"- 信号汇总（{date_iso}，总计 {total_sig}）："
            f"蓄力 {_fmt_ratio_with_pct(acc_cnt, total_sig)} / "
            f"突破中 {_fmt_ratio_with_pct(brk_cnt, total_sig)}（其中突破日为当日 {new_brk_cnt}/{brk_cnt}） / "
            f"回踩 {_fmt_ratio_with_pct(ret_cnt, total_sig)} / "
            f"数据待补 {_fmt_ratio_with_pct(pend_cnt, total_sig)}"
        )

    elig_known = [x for x in ts_items if x.get("sector_eligible") is not None]
    elig_pass = sum(1 for x in elig_known if x.get("sector_eligible") is True)
    elig_line = (
        f"- 板块通过率（{date_iso}）：{_fmt_ratio_with_pct(elig_pass, len(elig_known))}"
        if elig_known
        else None
    )

    lines: list[str] = [
        f"# Huaxin Quant 交易信号与股票池状态 ({date_iso})",
        "",
    ]
    lines.extend(_format_data_quality_lines(report))
    lines.extend([
        "",
        "## 一、交易信号结论",
        f"- 市场提示：**{_clean_cell(notice.get('label'))}** — {_clean_cell(notice.get('advice'))}",
        count_line,
    ])
    if elig_line:
        lines.append(elig_line)

    if ts_items:
        lines.extend([
            "",
            "| 代码 | 名称 | 申万一级 | 申万二级 | 结构锚点 | 信号类型 | 突破日 | 收盘 | 窗口区间 | 枢轴/失效 | 结构分 | 板块通过 | 板块原因/环境 | 财务 | 资金 |",
            "|---|---|---|---|---|---|---|---:|---|---|---:|---|---|---|---|",
        ])
        for it in ts_items:
            win_s, struct_s = _format_signal_prices(it)
            elig_flag, elig_reason = _format_sector_eligibility(it)
            fin_s = _clean_cell(it.get("financial_status"))
            cap_s = _clean_cell(_format_capital_hint(it))
            sig_label = _format_signal_label(it)
            sw_l1 = _clean_cell(it.get("sw_l1_name"))
            sw_l2 = _clean_cell(it.get("sw_l2_name") or it.get("sector_name"))
            anchor_s = _clean_cell(it.get("structure_anchor"))
            brk_date_s = _clean_cell(it.get("breakout_date"))
            lines.append(
                f"| {_clean_cell(it.get('code'))} | {_clean_cell(it.get('name'))} | {sw_l1} | {sw_l2} | "
                f"{anchor_s} | {sig_label} | {brk_date_s} | {_fmt_num(it.get('close'))} | {win_s} | {struct_s} | "
                f"{_fmt_num(it.get('structure_score'), 1)} | {elig_flag} | {elig_reason} | {fin_s} | {cap_s} |"
            )

    # 1b. D2 lightweight breakout ecosystem summary
    analytics = report.get("daily_analytics") or {}
    brk_eco = analytics.get("breakout_ecosystem") or {}
    if brk_eco and brk_eco.get("window_start"):
        tc = brk_eco.get("today_counts") or {}
        vers = "、".join(brk_eco.get("strategy_versions") or []) or "-"
        lines.extend([
            "",
            f"### 近期突破生态（D2，{brk_eco.get('window_start')} 至 {brk_eco.get('window_end')}）",
            f"- 口径：以 `signal_type=BREAKOUT` 且 `breakout_date==信号日` 为事件（含重新突破，收盘起算未扣费；版本 `{vers}`；近10交易日共 {brk_eco.get('event_count', 0)} 起，观察期跨除权 {brk_eco.get('ex_date_crossed_count', 0)} 起；样本偏小时不可据此外推胜率变化）。",
            f"- 当日突破动态（{date_iso}）：当日新增突破 {tc.get('new_breakouts', 0)} / 原有突破延续 {tc.get('continuing_breakouts', 0)} / 昨日突破转回踩 {tc.get('breakout_to_retest', 0)} / 收盘跌回枢轴 {tc.get('fell_below_pivot', 0)}",
            "",
            "| 窗口 | 已走完/待观察 | 正收益比 | 守住枢轴比 | 收益中位数 | 相对全A中位 | 最大回撤中位 | 最差样本 |",
            "|---|---|---|---|---:|---:|---:|---|",
        ])
        horizons_map = brk_eco.get("horizons") or {}
        for h_key in ("T+1", "T+3", "T+5"):
            hs = horizons_map.get(h_key)
            if not isinstance(hs, dict):
                continue
            mat = int(hs.get("matured_count") or 0)
            pend = int(hs.get("pending_count") or 0)
            pos_s = _fmt_ratio_with_pct(int(hs.get("positive_count") or 0), mat) if mat else "-"
            p_den = int(hs.get("pivot_known_count") or 0)
            hold_s = _fmt_ratio_with_pct(int(hs.get("hold_pivot_count") or 0), p_den) if p_den else "-"
            worst = hs.get("worst_sample")
            if isinstance(worst, dict):
                w_hold = "守位" if worst.get("held_pivot") else ("破位" if worst.get("held_pivot") is False else "-")
                worst_s = f"{worst.get('code')} {worst.get('name')}({str(worst.get('event_date') or '')[5:]}, {_fmt_signed(worst.get('return_pct'))}, {w_hold})"
            else:
                worst_s = "-"
            lines.append(
                f"| {h_key} | {mat} / 待观察 {pend} | {pos_s} | {hold_s} | "
                f"{_fmt_signed(hs.get('median_return_pct'))} | {_fmt_signed(hs.get('median_excess_pct'))} | "
                f"{_fmt_signed(hs.get('median_max_drawdown_pct'))} | {_clean_cell(worst_s)} |"
            )

    # 2. Full VCP stock pool status conclusions
    vcp = report.get("vcp_structures") or {}
    vcp_summary = vcp.get("summary") or {}
    vcp_items = [x for x in (vcp.get("items") or []) if isinstance(x, dict)]
    bloom_counts = Counter(x.get("bloom_status") or "UNKNOWN" for x in vcp_items)
    stage_counts = Counter(x.get("model2_stage") or "UNKNOWN" for x in vcp_items)

    active_total = vcp_summary.get("active_total")
    post_brk_total = vcp_summary.get("post_breakout_total")
    pool_formula = (
        f"展示池 {len(vcp_items)} = 活跃结构 {active_total} + 突破后跟踪 {post_brk_total}"
        if active_total is not None and post_brk_total is not None
        else f"展示池 {len(vcp_items)}（活跃 {active_total if active_total is not None else '-'} / 突破后 {post_brk_total if post_brk_total is not None else '-'}）"
    )
    lines.extend([
        "",
        f"## 二、VCP 股票池全量状态结论（共 {len(vcp_items)} 只）",
        f"- 池容口径（{date_iso}）：{pool_formula}（注：不可将展示池整体视作待突破结构；结构入池不代表资金净流入）",
        "- Bloom 状态分布：" + (" / ".join(f"{k}:{v}" for k, v in bloom_counts.most_common()) or "-"),
        "- 模型二阶段分布：" + (" / ".join(f"{k}:{v}" for k, v in stage_counts.most_common()) or "-"),
        f"- 生命周期事件：当日新进事件 {vcp_summary.get('new_entries', '-')} 只（注：新进事件 ≠ 展示池成员净增减） / "
        f"冷却 {vcp_summary.get('cooldown', '-')} / "
        f"退出 {vcp_summary.get('exits', '-')} / 数据异常 {vcp_summary.get('data_issues', '-')}",
    ])

    # 2b. D3 daily 1d VCP lifecycle migration summary
    vcp_mig = analytics.get("vcp_daily_migration") or {}
    if vcp_mig and vcp_mig.get("start_date"):
        kf = vcp_mig.get("key_flows") or {}
        ef_delta = int(vcp_mig.get("end_early_forming") or 0) - int(vcp_mig.get("start_early_forming") or 0)
        lines.extend([
            "",
            f"### 较昨日 VCP 生命周期迁移（D3，{vcp_mig.get('start_date')} → {vcp_mig.get('end_date')}）",
            f"- 展示池代码变化：{vcp_mig.get('start_total')} → {vcp_mig.get('end_total')}（净变动 {int(vcp_mig.get('net_change') or 0):+d}：保留 {vcp_mig.get('retained_count')} / 今日新入 {vcp_mig.get('only_end_count')} / 昨日移出 {vcp_mig.get('only_start_count')}；其中非新进回流 {vcp_mig.get('reentry_count')} 只）",
            f"- 底层蓄水 vs 晋级：EARLY+FORMING {vcp_mig.get('start_early_forming')} → {vcp_mig.get('end_early_forming')}（{ef_delta:+d}）；关键流转：EARLY→FORMING {kf.get('early_to_forming', 0)} / FORMING→MATURE·TIGHT {kf.get('forming_to_mature_tight', 0)} / →突破后 {kf.get('to_post_breakout', 0)} / →退出·冷却 {kf.get('to_exit_or_cooldown', 0)}",
        ])

    # 2c. D4 Shenwan L1 industry structure density (compact table)
    ind_den = analytics.get("industry_density") or {}
    ind_rows = ind_den.get("industries") or []
    if ind_rows:
        mkt_tot = ind_den.get("total_vcp", len(vcp_items))
        mkt_all = ind_den.get("all_a_valid_count")
        mkt_pct = _fmt_num(ind_den.get("market_vcp_density_pct"), 1, "%")
        scan_tot = ind_den.get("quant_scan_total")
        lines.extend([
            "",
            f"### 申万一级行业结构密度（D4，截至 {date_iso}，Top {min(len(ind_rows), 15)}）",
            f"- 全市场基准：{mkt_tot}/{mkt_all if mkt_all is not None else '-'} ({mkt_pct}) | Quant 实际扫描母体：{scan_tot if scan_tot is not None else '-'} 只（注：密度受上游筛选池与行业结构影响）",
            "",
            "| 申万一级 | VCP数/有效成员 | 结构密度 | 成熟/收紧 | 信号数 | 板块通过 |",
            "|---|---|---:|---:|---:|---:|",
        ])
        for r in ind_rows[:15]:
            mem = r.get("member_count")
            den_s = _fmt_num(r.get("vcp_density_pct"), 1, "%")
            sig_c = int(r.get("signal_count") or 0)
            elig_c = int(r.get("signal_eligible_count") or 0)
            elig_s = f"{elig_c}/{sig_c}" if sig_c > 0 else "-"
            lines.append(
                f"| {_clean_cell(r.get('sw_l1_name'))} | {r.get('vcp_count', 0)}/{mem if mem is not None else '-'} | "
                f"{den_s} | {r.get('mature_tight_count', 0)} | {sig_c} | {elig_s} |"
            )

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
            "| 代码 | 名称 | 申万一级 | 申万二级 | 结构锚点 | 状态 | 阶段 | 事件 | 收盘 | 枢轴/失效 | 结构分 | 提示 |",
            "|---|---|---|---|---|---|---|---|---:|---|---:|---|",
        ])
        for x in sorted(
            focus_items,
            key=lambda r: (status_order.get(r.get("bloom_status"), 99), -_sort_num(r.get("structure_score"))),
        ):
            hint_parts = [p for p in (x.get("model2_setup_signal"), x.get("model2_action_hint")) if p and p != "NONE"]
            hint_s = "/".join(hint_parts) or "-"
            lines.append(
                f"| {_clean_cell(x.get('code'))} | {_clean_cell(x.get('name'))} | {_clean_cell(x.get('sw_l1_name'))} | "
                f"{_clean_cell(x.get('sw_l2_name'))} | {_clean_cell(x.get('structure_anchor'))} | "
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
