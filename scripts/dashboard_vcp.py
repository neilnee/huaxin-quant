#!/usr/bin/env python3
"""Publish a read-only VCP dashboard package from Bloom and Model 2 outputs."""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parents[1]))
from scripts.shared import PROJECT_ROOT
from scripts.plan_realization import iso_date, realized_events_for_date
from scripts.dashboard_index import update_dashboard_module
from scripts.data.strategy_data_store import connect as connect_strategy_db, require_quant_document


ROOT = Path(PROJECT_ROOT)
BLOOM_INPUT_DIR = ROOT / "bloom" / "state"
POOL_DIR = ROOT / "pool"
MARKET_DATA_DB = ROOT / "cache" / "market_data" / "market_data.sqlite"
MARKET_REGIME_DB = ROOT / "cache" / "market_regime" / "market_regime.sqlite"
SIGNAL_PLAN_DIR = ROOT / "signal_plan"
MARKET_OUTPUT_DIR = ROOT / "market"
DASHBOARD_DATA_DIR = ROOT / "dashboard" / "data"
DASHBOARD_START_DATE = "260506"
VOLUME_PATTERN_LABELS = {
    "decreasing": "量能持续递减",
    "drying": "量能逐步萎缩",
    "flat": "量能基本持平",
    "mixed": "量能未呈持续缩减",
    "failed": "量能未达到缩量要求",
}
SOURCE_LABELS = {
    "CORE_QUALITY": ("核心质量池", "core"),
    "EXPANSION_RS": ("RS扩展池", "expansion"),
    "BOTH": ("双通道", "both"),
}
SCORE_DETAIL_TOP_FIELDS = (
    "schema", "strategy_version", "status", "total", "basic", "extension",
    "score_maximum", "structure_stage", "extension_score_adjustments", "reasons",
)
SCORE_DETAIL_IMPULSE_FIELDS = (
    "status", "anchor_id", "base_date", "base_close", "peak_date", "peak_close",
    "retention_low_date", "retention_low_close", "retention_raw", "retention_coefficient",
    "quality", "contribution", "no_down_days", "metrics", "reasons",
)
SCORE_DETAIL_SUMMARY_FIELDS = ("status", "score", "checks", "reasons")
CONTRACTION_DISPLAY_FIELDS = (
    "start_date", "end_date", "start_close", "end_close", "high_price", "low_price",
    "close_pullback_pct", "duration_days", "avg_volume", "recovery_pct", "confirmation_status",
)
SECTOR_DISPLAY_FIELDS = (
    "block_name", "sector_state", "sector_phase", "sector_health", "sector_health_level",
    "sector_health_score", "short_pulse", "data_status", "rank_20", "relative_strength_20",
    "history_basis", "capital_flow",
)
CAPITAL_FLOW_DISPLAY_FIELDS = (
    "trade_date", "base_ok", "flow_direction", "flow_state",
    "share_lift_5v20", "rel_cmf_5d", "rel_pos_days_5d", "rel_neg_days_5d", "concentrated",
)


def compact_structure_score_details(details):
    """Keep display & consistency-check score facts; full scan traces remain in Model 2 SQLite/CSV."""
    if not isinstance(details, dict):
        return details
    compact = {field: details[field] for field in SCORE_DETAIL_TOP_FIELDS if field in details}
    impulse = details.get("impulse")
    if isinstance(impulse, dict):
        compact["impulse"] = {field: impulse[field] for field in SCORE_DETAIL_IMPULSE_FIELDS if field in impulse}
    elif "impulse" in details:
        compact["impulse"] = impulse
    evidence = details.get("impulse_evidence")
    if isinstance(evidence, dict):
        selected = evidence.get("selected")
        if isinstance(selected, dict):
            compact_selected = {}
            anchor = selected.get("anchor")
            if isinstance(anchor, dict):
                compact_selected["anchor"] = {k: anchor[k] for k in ("anchor_id",) if k in anchor}
            if "group_round_numbers" in selected:
                compact_selected["group_round_numbers"] = selected["group_round_numbers"]
            price = selected.get("price")
            if isinstance(price, dict):
                compact_selected["price"] = {k: price[k] for k in ("advance_days",) if k in price}
            retention = selected.get("retention")
            if isinstance(retention, dict):
                compact_selected["retention"] = {
                    k: retention[k] for k in ("current_close_retention_pct",) if k in retention
                }
            compact["impulse_evidence"] = {"selected": compact_selected}
    for key in ("terminal_micro", "contraction_quality"):
        section = details.get(key)
        if isinstance(section, dict):
            compact[key] = {field: section[field] for field in SCORE_DETAIL_SUMMARY_FIELDS if field in section}
        elif key in details:
            compact[key] = section
    return compact


def compact_contractions(items) -> list:
    if not isinstance(items, list):
        return []
    return [
        {field: item[field] for field in CONTRACTION_DISPLAY_FIELDS if field in item}
        if isinstance(item, dict) else item
        for item in items
    ]


def compact_capital_flow(flow) -> dict | None:
    if not isinstance(flow, dict):
        return None
    return {field: flow[field] for field in CAPITAL_FLOW_DISPLAY_FIELDS if field in flow}


def _load_sw_l2_capital_flow(run_date: str) -> dict[str, dict]:
    """Read-only Layer-1 SW L2 turnover/absorption flow for VCP sector bar (zero external calls)."""
    if not run_date or not MARKET_DATA_DB.exists():
        return {}
    try:
        from scripts.capital_observer import calculate_sw_l2_flow_map
        return calculate_sw_l2_flow_map(run_date, market_db_path=MARKET_DATA_DB, require_exact_date=True)
    except Exception:
        return {}


def compact_sector(sector) -> dict:
    if not isinstance(sector, dict):
        return {}
    result = {field: sector[field] for field in SECTOR_DISPLAY_FIELDS if field in sector}
    if "capital_flow" in result:
        result["capital_flow"] = compact_capital_flow(result["capital_flow"])
    return result


def normalize_date(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    if len(digits) == 8:
        return digits[2:]
    if len(digits) == 6:
        return digits
    raise ValueError("日期应为 YYMMDD 或 YYYY-MM-DD")


def latest_date() -> str:
    files = sorted(BLOOM_INPUT_DIR.glob("bloom_input_*.json"))
    if not files:
        raise FileNotFoundError("未找到 Bloom 输入文件")
    return files[-1].stem.rsplit("_", 1)[-1]


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def load_pool_sources(date_yy: str) -> dict[str, dict]:
    """Load same-day Pool provenance without falling back to another date."""
    path = POOL_DIR / f"pool_{date_yy}.csv"
    if not path.exists():
        return {}
    result = {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            match = re.search(r"\d{6}", str(row.get("股票代码") or ""))
            if not match:
                continue
            channel = str(row.get("pool_channel") or "").strip()
            label, tone = SOURCE_LABELS.get(channel, ("来源待确认", "unknown"))
            result[match.group(0)] = {
                "pool_channel": channel or "UNKNOWN",
                "source_label": label,
                "source_tone": tone,
            }
    return result


def write_dashboard_index() -> None:
    for kind in ("signals", "vcp"):
        dates = sorted(path.stem.rsplit("_", 1)[-1] for path in DASHBOARD_DATA_DIR.glob(f"*/{kind}_context_*.js"))
        if dates:
            update_dashboard_module(DASHBOARD_DATA_DIR, kind, dates, defaults=("market",))


def display_vcp_text(value):
    """Translate Model 2's stable enum terms only in the dashboard package."""
    if isinstance(value, list):
        return [display_vcp_text(item) for item in value]
    text = str(value or "")
    for raw, label in VOLUME_PATTERN_LABELS.items():
        text = text.replace(f"量能{raw}", label)
    return VOLUME_PATTERN_LABELS.get(text, text)


def load_industry_context(codes: list[str], run_date: str) -> dict[str, dict]:
    if not codes:
        return {}
    sw_l2_flow = _load_sw_l2_capital_flow(run_date)
    def _with_flow(name: str, sector_row: dict | None) -> dict:
        row = dict(sector_row or {})
        flow = sw_l2_flow.get(name) if name else None
        if flow and flow.get("trade_date") == run_date:
            row["capital_flow"] = flow
        return row
    date_yy = run_date.replace("-", "")[2:] if len(run_date.replace("-", "")) == 8 else run_date.replace("-", "")
    stock_path = MARKET_OUTPUT_DIR / f"stock_strength_{date_yy}.csv"
    sector_path = MARKET_OUTPUT_DIR / f"sector_heat_{date_yy}.csv"
    if stock_path.exists() and sector_path.exists():
        with sector_path.open(encoding="utf-8-sig", newline="") as handle:
            sector_by_name = {
                row.get("block_name", ""): row
                for row in csv.DictReader(handle)
                if row.get("block_type") == "industry_sw_l2"
            }
        wanted = set(codes)
        with stock_path.open(encoding="utf-8-sig", newline="") as handle:
            rows = {
                str(row.get("code", "")).zfill(6): row
                for row in csv.DictReader(handle)
                if str(row.get("code", "")).zfill(6) in wanted
            }
        return {
            code: {
                "sw_l2_name": row.get("sw_l2_name", ""),
                "sector": _with_flow(row.get("sw_l2_name", ""), sector_by_name.get(row.get("sw_l2_name", ""), {})),
            }
            for code, row in rows.items()
        }
    if not MARKET_DATA_DB.exists() or not MARKET_REGIME_DB.exists():
        return {}
    placeholders = ",".join("?" for _ in codes)
    try:
        market_conn = sqlite3.connect(f"file:{MARKET_DATA_DB}?mode=ro", uri=True)
        market_conn.row_factory = sqlite3.Row
        rows = market_conn.execute(
            f"""SELECT si.code, id.industry_name
                FROM stock_industries si LEFT JOIN industry_definitions id
                  ON id.snapshot_date=si.snapshot_date AND id.industry_system='sw'
                 AND id.industry_code=substr(si.sw_industry_code, 1, 5)
                WHERE si.snapshot_date=? AND si.code IN ({placeholders})""",
            [run_date, *codes],
        ).fetchall()
        market_conn.close()
        state_conn = sqlite3.connect(f"file:{MARKET_REGIME_DB}?mode=ro", uri=True)
        state_conn.row_factory = sqlite3.Row
        sector_rows = state_conn.execute(
            """SELECT block_name, sector_state, sector_phase, sector_health, sector_health_level,
                       sector_health_score, short_pulse,
                       sector_policy_tier, data_status, rank_20, rank_pct_20, relative_strength_20,
                       advance_ratio AS up_breadth, advance_ratio_5 AS up_breadth_5
                 FROM sector_daily_metrics
                 WHERE trade_date=? AND block_kind='industry_sw_l2'""",
            (run_date,),
        ).fetchall()
        state_conn.close()
    except sqlite3.Error:
        return {}
    sector_by_name = {row["block_name"]: dict(row) for row in sector_rows}
    return {
        row["code"]: {
            "sw_l2_name": row["industry_name"] or "",
            "sector": _with_flow(row["industry_name"] or "", sector_by_name.get(row["industry_name"], {})),
        }
        for row in rows
    }


def compact_candidate(row: dict, quant: dict, industry: dict) -> dict:
    fields = (
        "code", "name", "bloom_status", "bloom_signal", "event_type", "pool_decision",
        "signal_quality", "risk_level", "model2_stage", "model2_setup_signal", "model2_action_hint",
        "structure_score", "structure_risk_score", "structure_risk_flags", "setup_score", "setup_quality",
        "setup_reasons", "setup_misses", "close", "MA20", "MA60", "distance_ma20", "pivot_distance",
        "volume_dry_up", "volume_pattern", "contraction_count", "contraction_pcts", "contraction_days",
        "contraction_extension_tags", "contraction_extension_score", "contraction_extensions",
        "days_tracked", "days_in_observation", "score_change", "watch_reason", "next_watch_point",
        "llm_insight", "valuation_candidate", "valuation_priority", "post_breakout_state",
        "structure_breakout_date", "structure_breakout_score", "breakout_days", "structure_breakout_level",
        "prior_breakout_bonus_score", "prior_breakout_bonus_reasons", "prior_breakout_context_tag",
    )
    result = {field: row.get(field, "") for field in fields}
    quant_overrides = {
        "model2_stage": "structure_stage",
        "model2_setup_signal": "setup_signal",
        "model2_action_hint": "action_hint",
        "structure_score": "structure_score",
        "structure_risk_score": "structure_risk_score",
        "structure_risk_flags": "structure_risk_flags",
        "setup_score": "setup_score",
        "setup_quality": "setup_quality",
        "setup_reasons": "setup_reasons",
        "setup_misses": "setup_misses",
        "close": "close",
        "MA20": "MA20",
        "MA60": "MA60",
        "distance_ma20": "distance_ma20",
        "pivot_distance": "pivot_distance",
        "volume_dry_up": "volume_dry_up",
        "volume_pattern": "volume_pattern",
        "contraction_count": "contraction_count",
        "contraction_pcts": "contraction_pcts",
        "contraction_days": "contraction_days",
        "contraction_extension_tags": "contraction_extension_tags",
        "contraction_extension_score": "contraction_extension_score",
        "contraction_extensions": "contraction_extensions",
        "post_breakout_state": "post_breakout_state",
        "structure_breakout_date": "structure_breakout_date",
        "structure_breakout_score": "structure_breakout_score",
        "breakout_days": "breakout_days",
        "structure_breakout_level": "structure_breakout_level",
        "prior_breakout_bonus_score": "prior_breakout_bonus_score",
        "prior_breakout_bonus_reasons": "prior_breakout_bonus_reasons",
        "prior_breakout_context_tag": "prior_breakout_context_tag",
        "destructive_reset": "destructive_reset",
        "destructive_reset_rebuild_ready": "destructive_reset_rebuild_ready",
        "destructive_reset_rebuild_checks": "destructive_reset_rebuild_checks",
        "rebuild_contraction_count": "rebuild_contraction_count",
    }
    for target, source in quant_overrides.items():
        if source in quant:
            result[target] = quant[source]
    for field in ("support_price", "invalid_price", "pivot_price", "breakout_level", "structure_type", "score_components", "structure_conditions", "structure_misses"):
        result[field] = quant.get(field, "")
    # The full contraction scan is retained in Model 2 for audit.  The dashboard
    # must show only the group selected as the current valid VCP structure.
    result["contractions"] = compact_contractions(quant.get("contraction_group", []))
    result["rebuild_contractions"] = compact_contractions(quant.get("rebuild_contraction_group", []) or [])
    result["contraction_extension_tags"] = quant.get("contraction_extension_tags", []) or []
    result["contraction_extension_score"] = quant.get("contraction_extension_score", 0) or 0
    result["contraction_extensions"] = quant.get("contraction_extensions", []) or []
    for field in ("structure_score_policy_id", "structure_score_calibration_date", "structure_score_maximum",
                  "structure_scoring_status", "contraction_quality_score", "contraction_quality_tags"):
        result[field] = quant.get(field)
    result["structure_score_details"] = compact_structure_score_details(quant.get("structure_score_details"))
    result["volume_pattern"] = display_vcp_text(result.get("volume_pattern"))
    result["structure_conditions"] = display_vcp_text(result["structure_conditions"])
    result["structure_misses"] = display_vcp_text(result["structure_misses"])
    if result.get("model2_stage") == "TREND_REBUILD":
        candidate_count = int(result.get("rebuild_contraction_count") or 0)
        result["source_bloom_status"] = result.get("bloom_status", "")
        result["source_bloom_signal"] = result.get("bloom_signal", "")
        result["bloom_status"] = "TREND_REBUILD"
        result["bloom_signal"] = "NONE"
        result["watch_reason"] = f"短期深跌后趋势重建中；当前有 {candidate_count} 轮候选收缩，尚不计入正式 VCP"
        result["next_watch_point"] = "等待 MA20 站上 MA60、MA60 不再下行，并连续 3 日收盘站上 MA60"
        result["llm_insight"] = ""
    result["sw_l2_name"] = industry.get("sw_l2_name", "")
    result["sector"] = compact_sector(industry.get("sector", {}))
    return result


def display_structure_score(row: dict) -> float:
    field = "structure_breakout_score" if row.get("tracking_scope") == "POST_BREAKOUT" else "structure_score"
    try:
        score = float(row.get(field))
    except (TypeError, ValueError, OverflowError):
        return -math.inf
    return score if math.isfinite(score) else -math.inf


def build_context(date_yy: str) -> dict:
    bloom_path = BLOOM_INPUT_DIR / f"bloom_input_{date_yy}.json"
    if not bloom_path.exists():
        raise FileNotFoundError(f"未找到 {bloom_path.name}")
    bloom = load_json(bloom_path)
    with connect_strategy_db() as conn:
        quant = require_quant_document(conn, iso_date(date_yy))
        realized = realized_events_for_date(conn, date_yy, SIGNAL_PLAN_DIR, MARKET_DATA_DB, quant)
    quant_results = quant.get("results", [])
    quant_by_code = {str(row.get("code", "")).zfill(6): row for row in quant_results}
    sections = bloom.get("sections", {})
    active = sections.get("active", [])
    post_breakout = sections.get("post_breakout", [])
    has_watching_section = "watching" in sections
    watching_codes = {
        str(row.get("code", "")).zfill(6)
        for row in sections.get("watching", [])
        if row.get("code")
    }
    display_rows = [(row, "PRE_BREAKOUT") for row in active]
    display_rows.extend((row, "POST_BREAKOUT") for row in post_breakout)
    realized_by_key = {
        (str(event.get("code", "")).zfill(6), event.get("setup_type")): event
        for event in realized
    }
    bloom_by_code = {str(row.get("code", "")).zfill(6): (row, scope) for row, scope in display_rows}
    codes = list(bloom_by_code)
    industry_by_code = load_industry_context(codes, bloom.get("summary", {}).get("date", ""))
    pool_sources = load_pool_sources(date_yy)
    candidates = []
    for code in codes:
        bloom_row, tracking_scope = bloom_by_code.get(code, ({}, "PRE_BREAKOUT"))
        candidate = compact_candidate(bloom_row, quant_by_code.get(code, {}), industry_by_code.get(code, {}))
        candidate["tracking_scope"] = tracking_scope
        candidate["pre_breakout_focus"] = (
            tracking_scope == "PRE_BREAKOUT"
            and (code in watching_codes if has_watching_section else True)
        )
        candidate.update(pool_sources.get(code, {
            "pool_channel": "UNKNOWN", "source_label": "来源待确认", "source_tone": "unknown",
        }))
        event = realized_by_key.get((code, candidate.get("model2_setup_signal")))
        candidate["previous_plan_hit"] = bool(event)
        candidate["previous_plan_source_date"] = event.get("plan_date") if event else None
        candidates.append(candidate)
    candidates.sort(key=display_structure_score, reverse=True)
    summary = dict(bloom.get("summary", {}))
    summary["source_status_dist"] = summary.get("status_dist", {})
    summary["status_dist"] = {
        status: sum(row.get("bloom_status") == status for row in candidates)
        for status in ("TRIGGERED", "MATURE", "FORMING", "EARLY", "RISK_BLOCKED", "COOLDOWN")
    }
    summary["plan_hit_total"] = sum(row.get("previous_plan_hit", False) for row in candidates)
    summary["display_total"] = len(candidates)
    summary["pre_breakout_total"] = sum(row.get("tracking_scope") == "PRE_BREAKOUT" for row in candidates)
    summary["pre_breakout_focus_total"] = sum(row.get("pre_breakout_focus", False) for row in candidates)
    summary["post_breakout_total"] = sum(row.get("tracking_scope") == "POST_BREAKOUT" for row in candidates)
    summary["trend_rebuild_total"] = sum(row.get("model2_stage") == "TREND_REBUILD" for row in candidates)
    return {
        "meta": {"run_date": bloom.get("summary", {}).get("date"), "source": bloom_path.name,
                 "quant_source": "strategy_data.sqlite"},
        "summary": summary,
        "candidates": candidates,
    }


def publish(date_yy: str) -> Path:
    context = build_context(date_yy)
    DASHBOARD_DATA_DIR.mkdir(parents=True, exist_ok=True)
    month_dir = DASHBOARD_DATA_DIR / f"20{date_yy[:4]}"
    month_dir.mkdir(parents=True, exist_ok=True)
    output = month_dir / f"vcp_context_{date_yy}.js"
    output.write_text(
        "window.QUANT_DASHBOARD_VCP_CONTEXTS = window.QUANT_DASHBOARD_VCP_CONTEXTS || {};\n"
        f"window.QUANT_DASHBOARD_VCP_CONTEXTS[{json.dumps(date_yy)}] = "
        + json.dumps(context, ensure_ascii=False, separators=(",", ":")) + ";\n",
        encoding="utf-8",
    )
    write_dashboard_index()
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description="发布 VCP 结构页数据包")
    parser.add_argument("--date", help="Bloom 日期，支持 YYMMDD 或 YYYY-MM-DD；默认最新 Bloom 输出")
    parser.add_argument("--all", action="store_true", help="发布所有已有 Bloom 日期")
    args = parser.parse_args()
    dates = sorted(path.stem.rsplit("_", 1)[-1] for path in BLOOM_INPUT_DIR.glob("bloom_input_*.json") if path.stem.rsplit("_", 1)[-1] >= DASHBOARD_START_DATE) if args.all else [normalize_date(args.date) if args.date else latest_date()]
    outputs = [str(publish(date_yy)) for date_yy in dates]
    print(json.dumps({"dates": dates, "outputs": outputs}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
