#!/usr/bin/env python3
"""Independent SW L2 directional capital-flow (inflow & outflow) observer."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from statistics import median

import pandas as pd

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parents[1]))

from scripts.data.capital_data_service import CapitalDataService
from scripts.data import capital_etf
from scripts.data.capital_data_sources import MiaoxiangCapitalSource, RequestBudget
from scripts.data.capital_data_store import DB_PATH as CAPITAL_DB_PATH, connect_capital_db
from scripts.data.market_data_store import DB_PATH as MARKET_DB_PATH
from scripts.shared import PROJECT_ROOT, expected_trade_date, normalize_date_arg
from scripts.strategy_config import load_strategy_config
from scripts.dashboard_index import update_dashboard_module
from scripts.io_utils import atomic_write_text


ROOT = Path(PROJECT_ROOT)
OUTPUT_DIR = ROOT / "capital"
DASHBOARD_DATA_DIR = ROOT / "dashboard" / "data"
CONFIG, CONFIG_PATH = load_strategy_config("capital-observer.json")
DATA_CONFIG, _ = load_strategy_config("capital-data.json")


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _ratio(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or denominator in (None, 0):
        return None
    return float(numerator) / float(denominator)


def _percentile(values: list[float], value: float) -> float:
    if not values:
        return 0.0
    return 100.0 * sum(item <= value for item in values) / len(values)


def _round(value, digits=4):
    if value is None or not math.isfinite(float(value)):
        return None
    return round(float(value), digits)


def _stamp(value: str) -> str:
    return normalize_date_arg(value).replace("-", "")[2:]


def _resolve_market_date(conn: sqlite3.Connection, target: str) -> str:
    row = conn.execute("SELECT MAX(trade_date) FROM daily_bars WHERE trade_date<=?", (target,)).fetchone()
    if not row or not row[0]:
        raise RuntimeError(f"{target} 之前没有共享日线")
    return str(row[0])


def _cross_percentiles(rows: list[dict], key: str) -> dict[str, float]:
    ordered = sorted((float(row.get(key) or 0.0), row["sw_code"]) for row in rows)
    count = len(ordered)
    return {code: 100.0 * (index + 1) / count for index, (_, code) in enumerate(ordered)} if count else {}


def _stock_clv(high: float | None, low: float | None, close: float | None, prev_close: float | None) -> float:
    if close is None or high is None or low is None:
        return 0.0
    span = high - low
    if span > 0:
        val = ((close - low) - (high - close)) / span
        return max(-1.0, min(1.0, val))
    if prev_close is not None and prev_close > 0:
        if close > prev_close:
            return 1.0
        if close < prev_close:
            return -1.0
    return 0.0


def _capped_sector_cmf(amounts: list[float], clvs: list[float], weight_cap: float) -> float:
    pairs = [(a, c) for a, c in zip(amounts, clvs) if a > 0]
    if not pairs:
        return 0.0
    n = len(pairs)
    effective_cap = max(float(weight_cap), 1.0 / n)
    total = sum(a for a, _ in pairs)
    weights = [a / total for a, _ in pairs]
    # Iterative water-filling so no single stock exceeds effective_cap after normalization
    for _ in range(n):
        excess = sum(w - effective_cap for w in weights if w > effective_cap)
        if excess <= 1e-12:
            break
        free_idx = [i for i, w in enumerate(weights) if w < effective_cap - 1e-12]
        if not free_idx:
            weights = [1.0 / n] * n
            break
        free_sum = sum(weights[i] for i in free_idx)
        for i in range(n):
            if weights[i] > effective_cap:
                weights[i] = effective_cap
        if free_sum > 0:
            for i in free_idx:
                weights[i] += excess * (weights[i] / free_sum)
        else:
            share = excess / len(free_idx)
            for i in free_idx:
                weights[i] += share
    w_sum = sum(weights)
    return sum((w / w_sum) * c for w, (_, c) in zip(weights, pairs)) if w_sum > 0 else 0.0


def calculate_turnover_candidates(
    as_of: str,
    market_db_path: Path | str = MARKET_DB_PATH,
    config: dict | None = None,
) -> dict:
    """Calculate SW L2 5d/20d/60d directional inflow and outflow candidates from shared market DB."""
    full_cfg = config or CONFIG
    cfg = full_cfg["turnover"]
    in_cfg = cfg["inflow"]
    out_cfg = cfg["outflow"]
    conn = sqlite3.connect(str(market_db_path))
    conn.row_factory = sqlite3.Row
    try:
        trade_date = _resolve_market_date(conn, normalize_date_arg(as_of))
        dates = [row[0] for row in conn.execute(
            "SELECT DISTINCT trade_date FROM daily_bars WHERE trade_date<=? ORDER BY trade_date DESC LIMIT ?",
            (trade_date, int(cfg["history_days"])),
        )][::-1]
        recent_days = int(cfg["recent_days"])
        baseline_days = int(cfg["baseline_days"])
        needed = recent_days + baseline_days
        if len(dates) < needed:
            raise RuntimeError(f"资金流向历史不足: {len(dates)}/{needed}")
        snapshot_row = conn.execute(
            "SELECT MAX(snapshot_date) FROM stock_industries WHERE snapshot_date<=?", (trade_date,)
        ).fetchone()
        snapshot = snapshot_row[0] if snapshot_row else None
        if not snapshot:
            raise RuntimeError(f"{trade_date} 之前没有申万行业快照")
        definitions = {row[0]: row[1] for row in conn.execute(
            """SELECT industry_code,industry_name FROM industry_definitions
               WHERE snapshot_date=? AND industry_system='sw' AND LENGTH(industry_code)=5""",
            (snapshot,),
        )}
        members = pd.read_sql_query(
            """SELECT si.code,substr(si.sw_industry_code,1,5) AS sw_code,s.name
               FROM stock_industries si JOIN securities s ON s.code=si.code
               WHERE si.snapshot_date=? AND si.sw_industry_code IS NOT NULL""",
            conn,
            params=(snapshot,),
        )
        placeholders = ",".join("?" for _ in dates)
        bars = pd.read_sql_query(
            f"SELECT code,trade_date,open,high,low,close,amount FROM daily_bars WHERE trade_date IN ({placeholders})",
            conn,
            params=dates,
        )
    finally:
        conn.close()

    for col in ("open", "high", "low", "close", "amount"):
        bars[col] = pd.to_numeric(bars[col], errors="coerce")
    bars = bars.sort_values(["code", "trade_date"]).reset_index(drop=True)
    bars["prev_close"] = bars.groupby("code")["close"].shift(1)
    bars["clv"] = [
        _stock_clv(
            None if pd.isna(h) else float(h),
            None if pd.isna(l) else float(l),
            None if pd.isna(c) else float(c),
            None if pd.isna(pc) else float(pc),
        )
        for h, l, c, pc in zip(bars["high"], bars["low"], bars["close"], bars["prev_close"])
    ]
    bars["signed_clv"] = bars["amount"].fillna(0.0) * bars["clv"]

    market_totals = bars.groupby("trade_date")["amount"].sum(min_count=1).to_dict()
    market_signed = bars.groupby("trade_date")["signed_clv"].sum(min_count=1).to_dict()
    market_cmf_by_date = {
        d: (float(market_signed.get(d) or 0.0) / float(market_totals.get(d) or 0.0)) if float(market_totals.get(d) or 0.0) > 0 else 0.0
        for d in dates
    }
    recent_date_list = dates[-recent_days:]
    mkt_amt_5d = sum(float(market_totals.get(d) or 0.0) for d in recent_date_list)
    mkt_cmf_5d = (
        sum(float(market_signed.get(d) or 0.0) for d in recent_date_list) / mkt_amt_5d
        if mkt_amt_5d > 0 else 0.0
    )

    joined = members.merge(bars, on="code", how="inner")
    joined = joined[joined["sw_code"].isin(definitions)]
    sector_daily_amt = joined.groupby(["sw_code", "trade_date"])["amount"].sum(min_count=1).to_dict()
    member_counts = members[members["sw_code"].isin(definitions)].groupby("sw_code")["code"].nunique().to_dict()

    recent_date_set = set(recent_date_list)
    recent_joined = joined[joined["trade_date"].isin(recent_date_set)]
    recent_by_sector_day = {
        key: (frame["amount"].fillna(0.0).tolist(), frame["clv"].tolist())
        for key, frame in recent_joined.groupby(["sw_code", "trade_date"])
    }
    latest_bars = joined[joined["trade_date"] == trade_date]
    latest_by_sector = {code: frame.copy() for code, frame in latest_bars.groupby("sw_code")}
    history_by_stock = {code: frame.sort_values("trade_date") for code, frame in joined.groupby("code")}

    steady_days = int(cfg["steady_baseline_days"])
    stock_base_days = int(cfg["stock_baseline_days"])
    weight_cap = float(cfg["cmf_stock_weight_cap"])
    active_ratio_5d = float(cfg["stock_active_ratio_5d"])
    active_ratio_1d = float(cfg["stock_active_ratio_1d"])
    recent_start_date = recent_date_list[0]

    rows = []
    for sw_code, sw_name in sorted(definitions.items()):
        shares = []
        sec_amts = []
        for date in dates:
            total = float(market_totals.get(date) or 0.0)
            sec_amt = float(sector_daily_amt.get((sw_code, date)) or 0.0)
            sec_amts.append(sec_amt)
            shares.append(sec_amt / total if total else 0.0)

        recent_shares = shares[-recent_days:]
        prev5_shares = shares[-(2 * recent_days):-recent_days]
        prior20_shares = shares[-(baseline_days + recent_days):-recent_days]
        steady_window = shares[-(steady_days + 1):-1]
        prev20_window = shares[-(baseline_days + 1):-1]

        share_5d = _mean(recent_shares)
        share_prev5 = _mean(prev5_shares)
        baseline_20 = _mean(prior20_shares)
        baseline_60 = float(median(steady_window)) if steady_window else 0.0
        mean_20_prev1 = _mean(prev20_window)
        current_share = shares[-1]

        share_lift_5v20 = share_5d / baseline_20 - 1.0 if baseline_20 > 0 else 0.0
        share_lift_5v60 = share_5d / baseline_60 - 1.0 if baseline_60 > 0 else 0.0
        share_chg_5v5 = share_5d / share_prev5 - 1.0 if share_prev5 > 0 else 0.0
        share_lift_1v20 = current_share / mean_20_prev1 - 1.0 if mean_20_prev1 > 0 else 0.0
        prior20_vs_60 = baseline_20 / baseline_60 if baseline_60 > 0 else 1.0
        prev5_vs_60 = share_prev5 / baseline_60 if baseline_60 > 0 else 1.0
        cur5_vs_60 = share_5d / baseline_60 if baseline_60 > 0 else 1.0
        share_hist_pct = _percentile(steady_window, share_5d)

        # Capped-weight daily & 5-day CMF and market-relative CMF
        daily_cmfs = []
        daily_rel_cmfs = []
        daily_amts_recent = []
        for date in recent_date_list:
            amts_d, clvs_d = recent_by_sector_day.get((sw_code, date), ([], []))
            sec_amt_d = sum(a for a in amts_d if a > 0)
            cmf_d = _capped_sector_cmf(amts_d, clvs_d, weight_cap)
            daily_cmfs.append(cmf_d)
            daily_rel_cmfs.append(cmf_d - market_cmf_by_date[date])
            daily_amts_recent.append(sec_amt_d)

        tot_recent_amt = sum(daily_amts_recent)
        cmf_5d = (
            sum(a * c for a, c in zip(daily_amts_recent, daily_cmfs)) / tot_recent_amt
            if tot_recent_amt > 0 else 0.0
        )
        cmf_1d = daily_cmfs[-1] if daily_cmfs else 0.0
        rel_cmf_5d = cmf_5d - mkt_cmf_5d
        rel_cmf_1d = daily_rel_cmfs[-1] if daily_rel_cmfs else 0.0
        rel_pos_days_5d = sum(val > 0 for val in daily_rel_cmfs)
        rel_neg_days_5d = sum(val < 0 for val in daily_rel_cmfs)

        frame = latest_by_sector.get(sw_code, pd.DataFrame())
        effective = int(frame["code"].nunique()) if not frame.empty else 0
        total_members = int(member_counts.get(sw_code) or 0)
        coverage = effective / total_members if total_members else 0.0
        active_1d = 0
        active_5d = 0
        stock_rows = []
        frame_total_amount = float(frame["amount"].sum()) if not frame.empty else 0.0
        if not frame.empty:
            for item in frame.itertuples(index=False):
                stock_history = history_by_stock.get(item.code)
                amount = float(item.amount or 0.0)
                if stock_history is not None:
                    prev_1d = stock_history[stock_history["trade_date"] < trade_date]["amount"].dropna().tail(stock_base_days).tolist()
                    base_1d = float(median(prev_1d)) if prev_1d else None
                    recent_5_amts = stock_history[stock_history["trade_date"] >= recent_start_date]["amount"].dropna().tolist()
                    prev_5d = stock_history[stock_history["trade_date"] < recent_start_date]["amount"].dropna().tail(stock_base_days).tolist()
                    base_5d = float(median(prev_5d)) if prev_5d else base_1d
                    ratio_5d = (_mean(recent_5_amts) / base_5d) if (recent_5_amts and base_5d) else None
                else:
                    base_1d = None
                    ratio_5d = None
                amount_ratio_20d = amount / base_1d if base_1d else None
                if amount_ratio_20d is not None and amount_ratio_20d >= active_ratio_1d:
                    active_1d += 1
                if ratio_5d is not None and ratio_5d >= active_ratio_5d:
                    active_5d += 1
                stock_rows.append({
                    "code": item.code,
                    "name": item.name,
                    "amount": amount,
                    "sector_amount_share": amount / frame_total_amount if frame_total_amount else 0.0,
                    "amount_ratio_20d": amount_ratio_20d,
                    "amount_ratio_5d": ratio_5d,
                })
        stock_rows.sort(key=lambda item: (item["amount"], item["code"]), reverse=True)
        breadth_1d = active_1d / effective if effective else 0.0
        breadth_5d = active_5d / effective if effective else 0.0
        top1 = stock_rows[0]["sector_amount_share"] if stock_rows else 0.0
        top5 = sum(item["sector_amount_share"] for item in stock_rows[:5]) if stock_rows else 0.0
        concentrated = top1 > float(cfg["top1_concentration_limit"])

        base_ok = (
            effective >= int(cfg["minimum_effective_members"])
            and coverage >= float(cfg["minimum_data_coverage"])
            and current_share >= float(cfg["minimum_market_share"])
        )
        day1_dump = (
            share_lift_1v20 >= float(out_cfg["day1_dump_lift_1v20_min"])
            and rel_cmf_1d <= float(out_cfg["day1_dump_rel_cmf_1d_max"])
            and cmf_1d <= float(out_cfg["day1_dump_cmf_1d_max"])
        )
        day1_rebound = rel_cmf_1d >= float(out_cfg["day1_rebound_rel_cmf_1d_min"])

        inflow_eligible = (
            base_ok
            and (
                share_lift_5v20 >= float(in_cfg["minimum_share_lift_5v20"])
                or share_lift_5v60 >= float(in_cfg["minimum_share_lift_5v60"])
            )
            and share_chg_5v5 >= float(in_cfg["minimum_share_chg_5v5"])
            and rel_cmf_5d >= float(in_cfg["minimum_rel_cmf_5d"])
            and rel_pos_days_5d >= int(in_cfg["minimum_rel_pos_days_5d"])
            and breadth_5d >= float(in_cfg["minimum_breadth_5d"])
            and not day1_dump
        )
        if not inflow_eligible:
            inflow_state = "NONE"
        elif (
            share_lift_5v20 >= float(in_cfg["surge_lift_5v20_min"])
            or share_lift_5v60 >= float(in_cfg["surge_lift_5v60_min"])
            or share_lift_1v20 >= float(in_cfg["surge_lift_1v20_min"])
        ):
            inflow_state = "SURGE_INFLOW"
        elif prior20_vs_60 <= float(in_cfg["early_prior20_vs_60_max"]):
            inflow_state = "EARLY_INFLOW"
        else:
            inflow_state = "STEADY_INFLOW"

        active_base = (
            prev5_vs_60 >= float(out_cfg["active_prev5_vs_60_min"])
            or cur5_vs_60 >= float(out_cfg["active_cur5_vs_60_min"])
        )
        dist_5d = (
            active_base
            and (
                share_lift_5v20 >= float(out_cfg["distribution_lift_5v20_min"])
                or share_lift_5v60 >= float(out_cfg["distribution_lift_5v60_min"])
            )
            and rel_cmf_5d <= float(out_cfg["distribution_rel_cmf_5d_max"])
            and rel_neg_days_5d >= int(out_cfg["distribution_min_rel_neg_days_5d"])
        )
        dist_1d = active_base and day1_dump and rel_cmf_5d <= float(out_cfg["day1_dump_rel_cmf_5d_max"])
        retreat = (
            prev5_vs_60 >= float(out_cfg["retreat_prev5_vs_60_min"])
            and share_chg_5v5 <= float(out_cfg["retreat_share_chg_5v5_max"])
            and rel_cmf_5d <= float(out_cfg["retreat_rel_cmf_5d_max"])
            and rel_neg_days_5d >= int(out_cfg["retreat_min_rel_neg_days_5d"])
        )
        outflow_eligible = base_ok and (not inflow_eligible) and (not day1_rebound) and (dist_5d or dist_1d or retreat)
        outflow_state = "NONE" if not outflow_eligible else ("DISTRIBUTION" if (dist_5d or dist_1d) else "RETREAT_OUTFLOW")

        vol_pressure = (
            max(0.0, share_lift_5v60) + max(0.0, share_lift_1v20) * 0.5
            if outflow_state == "DISTRIBUTION"
            else max(0.0, -share_chg_5v5) + max(0.0, prev5_vs_60 - 1.0)
        )

        rows.append({
            "sw_code": sw_code,
            "sw_name": sw_name,
            "trade_date": trade_date,
            "market_share": current_share,
            "share_5d": share_5d,
            "share_lift_1d": share_lift_1v20,
            "share_lift_5v20": share_lift_5v20,
            "share_lift_5v60": share_lift_5v60,
            "share_chg_5v5": share_chg_5v5,
            "prior20_vs_60": prior20_vs_60,
            "prev5_vs_60": prev5_vs_60,
            "share_history_percentile": share_hist_pct,
            "cmf_1d": cmf_1d,
            "cmf_5d": cmf_5d,
            "rel_cmf_1d": rel_cmf_1d,
            "rel_cmf_5d": rel_cmf_5d,
            "rel_pos_days_5d": rel_pos_days_5d,
            "rel_neg_days_5d": rel_neg_days_5d,
            "breadth_1d": breadth_1d,
            "breadth_5d": breadth_5d,
            "breadth": breadth_5d,
            "effective_members": effective,
            "member_count": total_members,
            "data_coverage": coverage,
            "top1_concentration": top1,
            "top5_concentration": top5,
            "concentrated": concentrated,
            "inflow_eligible": inflow_eligible,
            "inflow_state": inflow_state,
            "outflow_eligible": outflow_eligible,
            "outflow_state": outflow_state,
            # Internal scoring helper fields
            "_share_lift_5v20_capped": max(0.0, min(float(in_cfg["lift_score_cap"]), share_lift_5v20)),
            "_neg_rel_cmf_5d": -rel_cmf_5d,
            "_volume_pressure": vol_pressure,
            "top_stocks": stock_rows[:int(full_cfg["stock"]["maximum_per_sector"])],
        })

    inflow_ranks = {
        "rel_cmf_5d": _cross_percentiles(rows, "rel_cmf_5d"),
        "share_lift_5v20_capped": _cross_percentiles(rows, "_share_lift_5v20_capped"),
        "share_lift_5v60": _cross_percentiles(rows, "share_lift_5v60"),
        "breadth_5d": _cross_percentiles(rows, "breadth_5d"),
    }
    outflow_ranks = {
        "neg_rel_cmf_5d": _cross_percentiles(rows, "_neg_rel_cmf_5d"),
        "volume_pressure": _cross_percentiles(rows, "_volume_pressure"),
        "rel_neg_days_5d": _cross_percentiles(rows, "rel_neg_days_5d"),
    }
    in_weights = in_cfg["score_weights"]
    out_weights = out_cfg["score_weights"]

    def _finalize_row(row: dict, direction: str) -> dict:
        code = row["sw_code"]
        item = {k: v for k, v in row.items() if not k.startswith("_")}
        if direction == "INFLOW":
            score = sum(float(in_weights[k]) * inflow_ranks[k].get(code, 0.0) for k in in_weights)
            if item["inflow_state"] == "EARLY_INFLOW":
                score += float(in_cfg["early_bonus"])
            elif item["inflow_state"] == "SURGE_INFLOW":
                score -= float(in_cfg["surge_penalty"])
            if item["concentrated"]:
                score -= float(cfg["concentration_penalty"])
            score = max(0.0, min(100.0, score))
            item["flow_direction"] = "INFLOW"
            item["flow_state"] = item["inflow_state"]
            item["turnover_state"] = item["inflow_state"]
            item["persistence_days"] = int(item["rel_pos_days_5d"])
        else:
            score = sum(float(out_weights[k]) * outflow_ranks[k].get(code, 0.0) for k in out_weights)
            if item["outflow_state"] == "DISTRIBUTION":
                score += float(out_cfg["distribution_bonus"])
            score = max(0.0, min(100.0, score))
            item["flow_direction"] = "OUTFLOW"
            item["flow_state"] = item["outflow_state"]
            item["turnover_state"] = item["outflow_state"]
            item["persistence_days"] = int(item["rel_neg_days_5d"])

        item["flow_score"] = _round(score, 2)
        item["base_flow_score"] = item["flow_score"]
        item["migration_score"] = item["flow_score"]
        item["main_divergence"] = False
        item["main_outflow_confirmed"] = False
        item["crowded_warning"] = False

        for key in (
            "market_share", "share_5d", "share_lift_1d", "share_lift_5v20", "share_lift_5v60",
            "share_chg_5v5", "prior20_vs_60", "prev5_vs_60", "cmf_1d", "cmf_5d",
            "rel_cmf_1d", "rel_cmf_5d", "breadth_1d", "breadth_5d", "breadth",
            "data_coverage", "top1_concentration", "top5_concentration",
        ):
            item[key] = _round(item[key])
        item["share_history_percentile"] = _round(item["share_history_percentile"], 2)
        stocks_copy = []
        for stock in item["top_stocks"]:
            s_copy = dict(stock)
            s_copy["amount"] = _round(s_copy["amount"], 2)
            s_copy["sector_amount_share"] = _round(s_copy["sector_amount_share"])
            s_copy["amount_ratio_20d"] = _round(s_copy["amount_ratio_20d"])
            s_copy["amount_ratio_5d"] = _round(s_copy["amount_ratio_5d"])
            stocks_copy.append(s_copy)
        item["top_stocks"] = stocks_copy
        return item

    inflow_all = [_finalize_row(row, "INFLOW") for row in rows if row["inflow_eligible"]]
    outflow_all = [_finalize_row(row, "OUTFLOW") for row in rows if row["outflow_eligible"]]

    inflow_candidates = sorted(inflow_all, key=lambda item: (item["flow_score"], item["sw_code"]), reverse=True)[
        :int(in_cfg["maximum_candidates"])
    ]
    outflow_candidates = sorted(outflow_all, key=lambda item: (item["flow_score"], item["sw_code"]), reverse=True)[
        :int(out_cfg["maximum_candidates"])
    ]
    for rank, row in enumerate(inflow_candidates, 1):
        row["rank"] = rank
    for rank, row in enumerate(outflow_candidates, 1):
        row["rank"] = rank

    return {
        "trade_date": trade_date,
        "snapshot_date": snapshot,
        "industry_count": len(rows),
        "eligible_count": len(inflow_all),
        "inflow_eligible_count": len(inflow_all),
        "outflow_eligible_count": len(outflow_all),
        "candidates": inflow_candidates,
        "inflow_candidates": inflow_candidates,
        "outflow_candidates": outflow_candidates,
    }


def classify_main_order(rows: list[dict], config: dict | None = None) -> dict:
    cfg = (config or CONFIG)["main_order"]
    valid = [row for row in rows if row.get("main_net_inflow_ratio") is not None]
    if not valid:
        return {"state": "INSUFFICIENT", "latest_ratio": None, "mean_3d_ratio": None, "positive_days_5d": 0, "data_date": None}
    ratios = [float(row["main_net_inflow_ratio"]) for row in valid]
    mean3 = _mean(ratios[-3:])
    positive_days = sum(value > 0 for value in ratios[-5:])
    delta = _mean(ratios[-2:]) - _mean(ratios[-5:-2]) if len(ratios) >= 5 else 0.0
    latest = ratios[-1]
    if mean3 >= float(cfg["inflow_ratio"]):
        if latest < 0 or delta <= -float(cfg["acceleration_delta"]):
            state = "INFLOW_WEAKENING"
        else:
            state = "INFLOW_ACCELERATING" if delta >= float(cfg["acceleration_delta"]) else "INFLOW_PERSISTENT"
    elif mean3 <= float(cfg["outflow_ratio"]):
        if latest > 0 or delta >= float(cfg["acceleration_delta"]):
            state = "OUTFLOW_WEAKENING"
        else:
            state = "OUTFLOW_ACCELERATING" if delta <= -float(cfg["acceleration_delta"]) else "OUTFLOW_PERSISTENT"
    else:
        state = "BALANCED"
    return {
        "state": state,
        "latest_ratio": _round(ratios[-1]),
        "mean_3d_ratio": _round(mean3),
        "positive_days_5d": positive_days,
        "momentum_delta": _round(delta),
        "data_date": valid[-1]["trade_date"],
    }


def classify_stock_capital(stock: dict, rows: list[dict], config: dict | None = None) -> dict:
    cfg = (config or CONFIG)["stock"]
    amount_ratio = stock.get("amount_ratio_20d")
    turnover_state = (
        "ENHANCED" if amount_ratio is not None and amount_ratio >= float(cfg["turnover_enhanced_ratio"])
        else "WEAKENED" if amount_ratio is not None and amount_ratio <= float(cfg["turnover_weakened_ratio"])
        else "STABLE" if amount_ratio is not None else "INSUFFICIENT"
    )
    valid_main = [row for row in rows if row.get("main_net_inflow") is not None]
    latest = valid_main[-1] if valid_main else None
    source_amount = latest.get("amount") if latest else None
    if not source_amount:
        source_amount = stock.get("amount")
    main_ratio = _ratio(latest.get("main_net_inflow") if latest else None, source_amount)
    main_state = (
        "INFLOW" if main_ratio is not None and main_ratio >= float(cfg["main_inflow_ratio"])
        else "OUTFLOW" if main_ratio is not None and main_ratio <= float(cfg["main_outflow_ratio"])
        else "BALANCED" if main_ratio is not None else "INSUFFICIENT"
    )
    margin_rows = [row for row in rows if row.get("financing_balance") is not None]
    balance_change = None
    if len(margin_rows) >= 2 and margin_rows[0].get("financing_balance"):
        balance_change = margin_rows[-1]["financing_balance"] / margin_rows[0]["financing_balance"] - 1
    latest_margin = margin_rows[-1] if margin_rows else None
    margin_net = None
    if latest_margin and latest_margin.get("financing_buy") is not None and latest_margin.get("financing_repay") is not None:
        margin_net = latest_margin["financing_buy"] - latest_margin["financing_repay"]
    margin_state = (
        "LEVERAGING" if balance_change is not None and balance_change >= float(cfg["margin_balance_change"])
        else "DELEVERAGING" if balance_change is not None and balance_change <= -float(cfg["margin_balance_change"])
        else "STABLE" if balance_change is not None else "INSUFFICIENT"
    )
    return {
        "turnover_state": turnover_state,
        "main_order_state": main_state,
        "main_net_inflow_ratio": _round(main_ratio),
        "margin_state": margin_state,
        "financing_net_buy": _round(margin_net, 2),
        "financing_balance_change": _round(balance_change),
        "main_data_date": latest.get("trade_date") if latest else None,
        "margin_data_date": latest_margin.get("trade_date") if latest_margin else None,
    }


def apply_main_order_adjustments(
    inflow_candidates: list[dict],
    outflow_candidates: list[dict],
    config: dict | None = None,
) -> None:
    """Apply Layer-2 main-order divergence/confirmation adjustments and re-rank each list."""
    cfg = (config or CONFIG)["turnover"]
    in_cfg = cfg["inflow"]
    out_cfg = cfg["outflow"]
    outflow_states = {"OUTFLOW_PERSISTENT", "OUTFLOW_ACCELERATING"}
    inflow_states = {"INFLOW_PERSISTENT", "INFLOW_ACCELERATING"}

    for candidate in inflow_candidates:
        mo_state = (candidate.get("main_order") or {}).get("state")
        base_score = float(candidate.get("base_flow_score", candidate.get("flow_score") or 0.0))
        divergence = mo_state in outflow_states
        candidate["main_divergence"] = divergence
        candidate["crowded_warning"] = candidate.get("flow_state") == "SURGE_INFLOW" and mo_state in inflow_states
        adjusted = max(0.0, base_score - float(in_cfg["main_outflow_divergence_penalty"])) if divergence else base_score
        candidate["flow_score"] = _round(adjusted, 2)
        candidate["migration_score"] = candidate["flow_score"]

    inflow_candidates.sort(
        key=lambda item: (0 if item.get("main_divergence") else 1, float(item.get("flow_score") or 0.0), item["sw_code"]),
        reverse=True,
    )
    for rank, row in enumerate(inflow_candidates, 1):
        row["rank"] = rank

    for candidate in outflow_candidates:
        mo_state = (candidate.get("main_order") or {}).get("state")
        base_score = float(candidate.get("base_flow_score", candidate.get("flow_score") or 0.0))
        confirmed = mo_state in outflow_states
        candidate["main_outflow_confirmed"] = confirmed
        adjusted = min(100.0, base_score + float(out_cfg["main_outflow_confirm_bonus"])) if confirmed else base_score
        candidate["flow_score"] = _round(adjusted, 2)
        candidate["migration_score"] = candidate["flow_score"]

    outflow_candidates.sort(
        key=lambda item: (float(item.get("flow_score") or 0.0), item["sw_code"]),
        reverse=True,
    )
    for rank, row in enumerate(outflow_candidates, 1):
        row["rank"] = rank


def build_threshold_reference(config: dict | None = None) -> dict:
    cfg = config or CONFIG
    t = cfg["turnover"]
    in_c, out_c, main, stock = t["inflow"], t["outflow"], cfg["main_order"], cfg["stock"]
    pct = lambda value: f"{float(value) * 100:g}%"
    signed_pct = lambda value: f"{'+' if float(value) > 0 else ''}{float(value) * 100:g}%"
    inflow_entry = [
        {"metric": "5日份额抬升", "standard": f"5v20 ≥ {pct(in_c['minimum_share_lift_5v20'])} 或 5v60 ≥ {pct(in_c['minimum_share_lift_5v60'])}", "meaning": "对齐市场5/20日周期；用60日中位基线防止主线走稳后掉榜"},
        {"metric": "5日环比稳健", "standard": f"5v5 ≥ {signed_pct(in_c['minimum_share_chg_5v5'])}", "meaning": "排除份额已经明显掉头萎缩的行业"},
        {"metric": "5日相对承接 (rCMF5)", "standard": f"≥ +{float(in_c['minimum_rel_cmf_5d']):g} 且近5日 ≥ {int(in_c['minimum_rel_pos_days_5d'])} 日为正", "meaning": "单股权重封顶25%并剥离全A涨跌，确认筹码偏向买盘承接"},
        {"metric": "5日放量扩散度", "standard": f"≥ {pct(in_c['minimum_breadth_5d'])}", "meaning": f"近5日均额达自身前20日中位 {float(t['stock_active_ratio_5d']):g} 倍的成分股占比"},
        {"metric": "基础质量与排雷", "standard": f"成员 ≥ {int(t['minimum_effective_members'])} · 覆盖 ≥ {pct(t['minimum_data_coverage'])} · 占比 ≥ {pct(t['minimum_market_share'])}", "meaning": "同时排除当日放量砸盘；最多展示 " + str(int(in_c['maximum_candidates'])) + " 个，不凑数"},
    ]
    outflow_entry = [
        {"metric": "近期活跃前提", "standard": f"前5日或近5日份额 ≥ 60日中位 {float(out_c['active_prev5_vs_60_min']):g}x", "meaning": "只警示原本有资金在场的行业，过滤长期沉底的冷门板块"},
        {"metric": "放量派发路径", "standard": f"放量且 rCMF5 ≤ {float(out_c['distribution_rel_cmf_5d_max']):g}（≥{int(out_c['distribution_min_rel_neg_days_5d'])}日负）或单日放量砸盘", "meaning": "识别高位高换手但收盘持续偏弱的资金派发"},
        {"metric": "退潮失血路径", "standard": f"前5日 ≥ {float(out_c['retreat_prev5_vs_60_min']):g}x、5v5 ≤ {signed_pct(out_c['retreat_share_chg_5v5_max'])} 且 rCMF5 ≤ {float(out_c['retreat_rel_cmf_5d_max']):g}", "meaning": "识别资金明显撤离且承接转弱；自动排除缩量正承接洗盘"},
        {"metric": "反包保护与上限", "standard": f"排除当日 rCMF1 ≥ +{float(out_c['day1_rebound_rel_cmf_1d_min']):g} · 最多 {int(out_c['maximum_candidates'])} 个", "meaning": "与流入侧100%互斥，强反包日不误报流出"},
    ]
    return {
        "entry_rules": inflow_entry,
        "inflow_entry_rules": inflow_entry,
        "outflow_entry_rules": outflow_entry,
        "score_rules": [
            {"metric": "流入：5日相对承接分位", "standard": f"权重 {pct(in_c['score_weights']['rel_cmf_5d'])}", "meaning": "资金买盘承接强度相对全市场的优势"},
            {"metric": "流入：5v20温和抬升分位", "standard": f"权重 {pct(in_c['score_weights']['share_lift_5v20_capped'])}（上限 {pct(in_c['lift_score_cap'])}）", "meaning": "对极端暴量封顶，防止情绪高潮挤掉温和吸筹"},
            {"metric": "流入：5v60稳态水位 & 扩散", "standard": f"权重 {pct(in_c['score_weights']['share_lift_5v60'])} + {pct(in_c['score_weights']['breadth_5d'])}", "meaning": "兼顾持续主线水位与成分股扩散质量"},
            {"metric": "流入加减分调整", "standard": f"早期潜伏 +{float(in_c['early_bonus']):g} · 放量加速 −{float(in_c['surge_penalty']):g} · 单股主导 −{float(t['concentration_penalty']):g} · 主力背离 −{float(in_c['main_outflow_divergence_penalty']):g}", "meaning": "优先凸显温和潜伏；主力持续流出自动置底警示"},
            {"metric": "流出：负相对承接 & 压力", "standard": f"权重 {pct(out_c['score_weights']['neg_rel_cmf_5d'])} / {pct(out_c['score_weights']['volume_pressure'])} / {pct(out_c['score_weights']['rel_neg_days_5d'])}", "meaning": f"放量派发 +{float(out_c['distribution_bonus']):g} · 主力共振流出 +{float(out_c['main_outflow_confirm_bonus']):g}"},
        ],
        "state_rules": [
            {"scope": "板块流入状态", "state": "早期潜伏", "standard": f"通过流入准入；前20日份额/60日中位 ≤ {float(in_c['early_prior20_vs_60_max']):g}x 且未暴量", "meaning": "价格与成交尚未拥挤，出现温和放量承接的早期线索"},
            {"scope": "板块流入状态", "state": "持续承接", "standard": "通过流入准入；此前已活跃且保持温和放量与正承接", "meaning": "活跃主线或强势方向继续获得资金接力"},
            {"scope": "板块流入状态", "state": "放量加速", "standard": f"5v20 ≥ {pct(in_c['surge_lift_5v20_min'])} 或 5v60 ≥ {pct(in_c['surge_lift_5v60_min'])} 或单日放量 ≥ {pct(in_c['surge_lift_1v20_min'])}", "meaning": "资金显著加速或处于高换手拥挤区，留意短线高潮节奏"},
            {"scope": "板块流出警示", "state": "放量派发", "standard": f"高活跃下放量且 rCMF5 ≤ {float(out_c['distribution_rel_cmf_5d_max']):g} 或单日放量砸盘", "meaning": "放量但日内承接偏弱，警惕高位分歧与派发"},
            {"scope": "板块流出警示", "state": "退潮失血", "standard": f"原高活跃后 5v5 ≤ {signed_pct(out_c['retreat_share_chg_5v5_max'])} 且 rCMF5 ≤ {float(out_c['retreat_rel_cmf_5d_max']):g}", "meaning": "成交份额明显撤离且收盘走弱（缩量正承接洗盘不触发）"},
            {"scope": "板块主力资金", "state": "流入增强", "standard": f"3日均值 ≥ {pct(main['inflow_ratio'])}；动量增量 ≥ {pct(main['acceleration_delta'])}", "meaning": "盘口主力净流入且加速；高位加速时需留意一致拥挤"},
            {"scope": "板块主力资金", "state": "持续流入", "standard": f"3日均值 ≥ {pct(main['inflow_ratio'])}；动量增量 < {pct(main['acceleration_delta'])}", "meaning": "主力资金维持净流入但没有明显加速"},
            {"scope": "板块主力资金", "state": "流入减弱", "standard": f"3日均值 ≥ {pct(main['inflow_ratio'])}；最新日转负或动量增量 ≤ -{pct(main['acceleration_delta'])}", "meaning": "近期仍为净流入，但最新力度已经下降"},
            {"scope": "板块主力资金", "state": "资金平衡", "standard": f"3日均值在 {pct(main['outflow_ratio'])} 至 {pct(main['inflow_ratio'])} 之间", "meaning": "主力资金没有形成明确方向"},
            {"scope": "板块主力资金", "state": "流出减弱", "standard": f"3日均值 ≤ {pct(main['outflow_ratio'])}；最新日转正或动量增量 ≥ {pct(main['acceleration_delta'])}", "meaning": "近期仍为净流出，但流出压力已经下降"},
            {"scope": "板块主力资金", "state": "持续流出", "standard": f"3日均值 ≤ {pct(main['outflow_ratio'])}；未达到流出加速", "meaning": "主力资金维持净流出；若出现在流入榜则触发主力背离置底"},
            {"scope": "板块主力资金", "state": "流出增强", "standard": f"3日均值 ≤ {pct(main['outflow_ratio'])}；动量增量 ≤ -{pct(main['acceleration_delta'])}", "meaning": "主力资金净流出压力继续扩大"},
            {"scope": "个股成交活跃度", "state": "成交放大", "standard": f"当日成交额/20日中位数 ≥ {float(stock['turnover_enhanced_ratio']):g}x", "meaning": "个股成交活跃度显著提高"},
            {"scope": "个股成交活跃度", "state": "成交正常", "standard": f"> {float(stock['turnover_weakened_ratio']):g}x 且 < {float(stock['turnover_enhanced_ratio']):g}x", "meaning": "成交额处于自身常态区间"},
            {"scope": "个股成交活跃度", "state": "成交收缩", "standard": f"当日成交额/20日中位数 ≤ {float(stock['turnover_weakened_ratio']):g}x", "meaning": "个股成交活跃度明显下降"},
            {"scope": "个股主力资金", "state": "主力流入", "standard": f"主力净流入额/成交额 ≥ {pct(stock['main_inflow_ratio'])}", "meaning": "当日主动性资金净流入"},
            {"scope": "个股主力资金", "state": "资金平衡", "standard": f"净流入率在 {pct(stock['main_outflow_ratio'])} 至 {pct(stock['main_inflow_ratio'])} 之间", "meaning": "主力资金没有明确方向"},
            {"scope": "个股主力资金", "state": "主力流出", "standard": f"主力净流入额/成交额 ≤ {pct(stock['main_outflow_ratio'])}", "meaning": "当日主动性资金净流出"},
            {"scope": "个股融资资金", "state": "融资增加", "standard": f"区间融资余额变化 ≥ {pct(stock['margin_balance_change'])}", "meaning": "杠杆资金余额增加（两融通常为 T-1 日数据）"},
            {"scope": "个股融资资金", "state": "融资稳定", "standard": f"区间融资余额变化在 -{pct(stock['margin_balance_change'])} 至 {pct(stock['margin_balance_change'])} 之间", "meaning": "融资余额没有显著变化"},
            {"scope": "个股融资资金", "state": "融资下降", "standard": f"区间融资余额变化 ≤ -{pct(stock['margin_balance_change'])}", "meaning": "杠杆资金余额减少"},
            {"scope": "数据质量", "state": "单股主导", "standard": f"Top1 成交占比 > {pct(t['top1_concentration_limit'])}", "meaning": "单只股票占行业成交过高；承接计算已封顶25%并扣分降权"},
            {"scope": "数据质量", "state": "主力背离", "standard": "流入候选但板块主力为持续/加速流出", "meaning": "量价收强但盘口大单持续撤离，自动置底并提示风险"},
            {"scope": "数据质量", "state": "映射不足", "standard": "申万—财富通映射为 weak/unavailable", "meaning": "跳过板块主力资金；仍可直接查询前5只核心个股的主力与融资资金"},
            {"scope": "数据质量", "state": "数据待补", "standard": "缓存缺少所需字段或有效日期", "meaning": "保持空值，不解释为资金平衡"},
        ],
    }


def _mapping_metadata(service: CapitalDataService, candidates: list[dict], as_of: str) -> None:
    status = service.mapping_status(as_of, 2)
    version = status.get("mapping_version")
    with connect_capital_db(service.capital_db_path) as conn:
        for candidate in candidates:
            mappings = [] if not version else [dict(row) for row in conn.execute(
                "SELECT bk_code,bk_name,mapping_rank,mapping_weight,mapping_quality,coverage,purity FROM sector_mappings WHERE mapping_version=? AND sw_code=? ORDER BY mapping_rank",
                (version, candidate["sw_code"]),
            )]
            candidate["mapping"] = {
                "version": version,
                "quality": mappings[0]["mapping_quality"] if mappings else "unavailable",
                "blocks": mappings,
            }


def _decorate_stock_rows(service: CapitalDataService, candidate: dict, start: str, end: str) -> None:
    codes = [item["code"] for item in candidate["top_stocks"]]
    if not codes:
        return
    cached_service = CapitalDataService(
        config=DATA_CONFIG,
        market_db_path=service.market_db_path,
        capital_db_path=service.capital_db_path,
        capital_source=MiaoxiangCapitalSource(request_budget=RequestBudget(0)),
    )
    result = cached_service.fetch_stock_capital(codes, start, end)
    for stock in candidate["top_stocks"]:
        rows = result.get("stocks", {}).get(stock["code"], {}).get("rows", [])
        stock.update(classify_stock_capital(stock, rows))


def select_stock_check_candidates(candidates: list[dict], config: dict | None = None) -> tuple[list[dict], list[dict], list[dict]]:
    main_confirmed = [
        candidate for candidate in candidates
        if (
            candidate.get("flow_direction") != "OUTFLOW"
            and candidate["main_order"]["state"] in {"INFLOW_ACCELERATING", "INFLOW_PERSISTENT", "INFLOW_WEAKENING"}
        )
        or (
            candidate.get("flow_direction") == "OUTFLOW"
            and candidate["main_order"]["state"] in {"OUTFLOW_ACCELERATING", "OUTFLOW_PERSISTENT", "OUTFLOW_WEAKENING"}
        )
    ]
    mapping_fallback = [
        candidate for candidate in candidates
        if candidate["mapping"]["quality"] not in {"high", "usable"}
    ]
    return main_confirmed, list(candidates), mapping_fallback


def build_observer_context(
    as_of: str,
    fetch: bool = False,
    maximum_requests: int | None = None,
    market_db_path: Path | str = MARKET_DB_PATH,
    capital_db_path: Path | str = CAPITAL_DB_PATH,
    config: dict | None = None,
) -> dict:
    cfg = config or CONFIG
    turnover = calculate_turnover_candidates(as_of, market_db_path, cfg)
    requested = int(maximum_requests if maximum_requests is not None else cfg["miaoxiang"]["default_maximum_requests_per_run"])
    hard = int(cfg["miaoxiang"]["hard_maximum_requests_per_run"])
    if requested < 0 or requested > hard:
        raise ValueError(f"max-mx-requests 必须在 0 到 {hard} 之间")
    budget = RequestBudget(requested if fetch else 0)
    service = CapitalDataService(
        config=DATA_CONFIG,
        market_db_path=market_db_path,
        capital_db_path=capital_db_path,
        capital_source=MiaoxiangCapitalSource(request_budget=budget),
    )
    inflow_candidates = turnover["inflow_candidates"]
    outflow_candidates = turnover["outflow_candidates"]
    all_candidates = inflow_candidates + outflow_candidates
    _mapping_metadata(service, all_candidates, turnover["trade_date"])

    market_conn = sqlite3.connect(str(market_db_path))
    try:
        dates = [row[0] for row in market_conn.execute(
            "SELECT DISTINCT trade_date FROM daily_bars WHERE trade_date<=? ORDER BY trade_date DESC LIMIT ?",
            (turnover["trade_date"], int(cfg["main_order"]["lookback_days"])),
        )][::-1]
    finally:
        market_conn.close()
    start = dates[0]
    errors = []

    # Priority 1: sector main order for ALL inflow + outflow mapped candidates
    for candidate in all_candidates:
        mapping_quality = candidate["mapping"]["quality"]
        if mapping_quality not in {"high", "usable"}:
            candidate["main_order"] = {"state": "MAPPING_UNRELIABLE", "data_date": None}
            continue
        result = service.fetch_sector_capital(candidate["sw_code"], start, turnover["trade_date"])
        candidate["main_order"] = classify_main_order(result.get("rows", []), cfg)
        cache_only_miss = not fetch and result.get("status") == "budget_exhausted" and not result.get("rows")
        candidate["main_order"]["fetch_status"] = "cache_missing" if cache_only_miss else result.get("status")
        if not cache_only_miss:
            errors.extend(result.get("errors", []))

    # Apply Layer-2 divergence/confirmation adjustments and re-rank each list
    apply_main_order_adjustments(inflow_candidates, outflow_candidates, cfg)
    all_candidates = inflow_candidates + outflow_candidates

    # Priority 2: core top-5 stocks (inflow first, then outflow)
    inflow_confirmed, _, inflow_fallback = select_stock_check_candidates(inflow_candidates, cfg)
    outflow_confirmed, _, outflow_fallback = select_stock_check_candidates(outflow_candidates, cfg)
    main_confirmed = inflow_confirmed + outflow_confirmed
    fallback = inflow_fallback + outflow_fallback
    if fetch:
        for candidate in all_candidates:
            if budget.used >= budget.maximum_requests:
                break
            codes = [item["code"] for item in candidate["top_stocks"]]
            result = service.fetch_stock_capital(codes, start, turnover["trade_date"])
            errors.extend(result.get("errors", []))
    for candidate in all_candidates:
        candidate["selected_for_stock_check"] = True
        if candidate in fallback:
            reason = "mapping_fallback"
        elif candidate.get("main_divergence"):
            reason = "main_capital_divergence"
        elif candidate in main_confirmed:
            reason = "main_outflow_confirmed" if candidate.get("flow_direction") == "OUTFLOW" else "main_capital_confirmed"
        else:
            reason = "turnover_candidate"
        candidate["stock_check_reason"] = reason
        _decorate_stock_rows(service, candidate, start, turnover["trade_date"])

    status = "partial" if errors or (fetch and budget.used >= budget.maximum_requests) else "complete"
    in_limit = int(cfg["turnover"]["inflow"]["maximum_candidates"])
    out_limit = int(cfg["turnover"]["outflow"]["maximum_candidates"])
    return {
        "meta": {
            "strategy_version": cfg["strategy_version"],
            "trade_date": turnover["trade_date"],
            "snapshot_date": turnover["snapshot_date"],
            "generated_for": "capital_dashboard",
            "fetch_enabled": fetch,
            "request_budget": requested if fetch else 0,
            "requests_used": budget.used,
            "status": status,
            "errors": errors,
        },
        "summary": {
            "industry_count": turnover["industry_count"],
            "eligible_count": turnover["inflow_eligible_count"],
            "inflow_eligible_count": turnover["inflow_eligible_count"],
            "outflow_eligible_count": turnover["outflow_eligible_count"],
            "candidate_limit": in_limit,
            "inflow_limit": in_limit,
            "outflow_limit": out_limit,
            "candidate_count": len(inflow_candidates),
            "inflow_count": len(inflow_candidates),
            "outflow_count": len(outflow_candidates),
            "main_confirmed_count": len(inflow_confirmed),
            "inflow_main_confirmed_count": len(inflow_confirmed),
            "inflow_divergence_count": sum(1 for c in inflow_candidates if c.get("main_divergence")),
            "outflow_main_confirmed_count": len(outflow_confirmed),
            "stock_checked_sector_count": sum(candidate["selected_for_stock_check"] for candidate in all_candidates),
            "stock_fallback_sector_count": len(fallback),
        },
        "thresholds": build_threshold_reference(cfg),
        "sectors": inflow_candidates,
        "inflow_sectors": inflow_candidates,
        "outflow_sectors": outflow_candidates,
    }


def _load_dashboard_index() -> dict:
    path = DASHBOARD_DATA_DIR / "index.js"
    if not path.exists():
        return {}
    match = re.search(r"=\s*(\{.*\});\s*$", path.read_text(encoding="utf-8"), re.S)
    return json.loads(match.group(1)) if match else {}


def _write_dashboard_index() -> None:
    dates = sorted(path.stem.rsplit("_", 1)[-1] for path in DASHBOARD_DATA_DIR.glob("*/capital_context_*.js"))
    update_dashboard_module(DASHBOARD_DATA_DIR, "capital", dates)


def write_outputs(context: dict) -> dict:
    stamp = _stamp(context["meta"]["trade_date"])
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    json_path = OUTPUT_DIR / f"capital_observer_{stamp}.json"
    md_path = OUTPUT_DIR / f"capital_observer_{stamp}.md"
    atomic_write_text(json_path, json.dumps(context, ensure_ascii=False, indent=2))
    summary = context["summary"]
    inflow = context.get("inflow_sectors", context.get("sectors", []))
    outflow = context.get("outflow_sectors", [])
    lines = [
        f"# 资金观测｜{context['meta']['trade_date']}", "",
        f"- 策略版本：{context['meta'].get('strategy_version', 'capital_observer_v2')}",
        f"- 申万二级行业：{summary['industry_count']}",
        f"- 流入达标 / 展示：{summary.get('inflow_eligible_count', summary['eligible_count'])} / {len(inflow)}",
        f"- 流出警示 / 展示：{summary.get('outflow_eligible_count', 0)} / {len(outflow)}",
        f"- 妙想请求：{context['meta']['requests_used']}/{context['meta']['request_budget']}", "",
        "## 资金流入候选", "",
        "| 排名 | 申万二级行业 | 资金状态 | 5日份额(vs20日/60日) | 5日相对承接 | 主力资金 | 标记 |",
        "|---:|---|---|---:|---:|---|---|",
    ]
    for sector in inflow:
        flags = []
        if sector.get("concentrated"):
            flags.append("单股主导")
        if sector.get("main_divergence"):
            flags.append("主力背离")
        if sector.get("crowded_warning"):
            flags.append("高位拥挤")
        l20 = sector.get("share_lift_5v20", sector.get("share_lift_3d", 0.0)) or 0.0
        l60 = sector.get("share_lift_5v60")
        rcmf = sector.get("rel_cmf_5d")
        lift_txt = f"{l20 * 100:+.1f}%" + (f" / {l60 * 100:+.1f}%" if l60 is not None else "")
        rcmf_txt = f"{rcmf:+.2f}" if rcmf is not None else "—"
        lines.append(
            f"| {sector['rank']} | {sector['sw_name']} | {sector.get('flow_state', sector.get('turnover_state'))} | "
            f"{lift_txt} | {rcmf_txt} | {sector['main_order']['state']} | {'·'.join(flags) or '—'} |"
        )
    if not inflow:
        lines.append("| — | 当日无行业通过资金流入门槛 | — | — | — | — | — |")

    lines.extend([
        "", "## 资金流出警示", "",
        "| 排名 | 申万二级行业 | 警示状态 | 5日环比(vs60日) | 5日相对承接 | 主力资金 | 标记 |",
        "|---:|---|---|---:|---:|---|---|",
    ])
    for sector in outflow:
        flags = []
        if sector.get("main_outflow_confirmed"):
            flags.append("主力共振")
        if sector.get("concentrated"):
            flags.append("单股主导")
        c5 = sector.get("share_chg_5v5") or 0.0
        l60 = sector.get("share_lift_5v60")
        rcmf = sector.get("rel_cmf_5d")
        chg_txt = f"{c5 * 100:+.1f}%" + (f" ({l60 * 100:+.1f}%)" if l60 is not None else "")
        rcmf_txt = f"{rcmf:+.2f}" if rcmf is not None else "—"
        lines.append(
            f"| {sector['rank']} | {sector['sw_name']} | {sector.get('flow_state', sector.get('turnover_state'))} | "
            f"{chg_txt} | {rcmf_txt} | {sector['main_order']['state']} | {'·'.join(flags) or '—'} |"
        )
    if not outflow:
        lines.append("| — | 当日无行业触发资金流出警示 | — | — | — | — | — |")

    atomic_write_text(md_path, "\n".join(lines) + "\n")
    publish_context(context)
    return {"json": str(json_path), "markdown": str(md_path)}


def publish_context(context: dict) -> Path:
    stamp = _stamp(context["meta"]["trade_date"])
    month_dir = DASHBOARD_DATA_DIR / f"20{stamp[:4]}"
    month_dir.mkdir(parents=True, exist_ok=True)
    path = month_dir / f"capital_context_{stamp}.js"
    atomic_write_text(
        path,
        "window.QUANT_DASHBOARD_CAPITAL_CONTEXTS = window.QUANT_DASHBOARD_CAPITAL_CONTEXTS || {};\n"
        f"window.QUANT_DASHBOARD_CAPITAL_CONTEXTS[{json.dumps(stamp)}] = "
        + json.dumps(context, ensure_ascii=False) + ";\n",
    )
    _write_dashboard_index()
    return path


def publish_archives() -> list[str]:
    outputs = []
    for path in sorted(OUTPUT_DIR.glob("capital_observer_*.json")):
        context = json.loads(path.read_text(encoding="utf-8"))
        outputs.append(str(publish_context(context)))
    return outputs


def update_etf(target: str, *, fetch: bool, backfill: bool = False, anchors: bool = False) -> dict:
    dates = capital_etf.trade_dates(target)
    with closing(capital_etf.connect(CAPITAL_DB_PATH)) as conn:
        errors = []
        if fetch and dates:
            errors = capital_etf.refresh(conn, dates if backfill else dates[-3:], anchors=anchors)
        capital_etf.track_data_gaps(conn, dates[-3:] if fetch else [])
        quality = capital_etf.data_quality(conn, dates[-1]) if dates else {"overdue": []}
        if dates and (fetch or backfill):
            for day in dates if backfill or anchors else dates[-3:]:
                archive = OUTPUT_DIR / f"capital_observer_{_stamp(day)}.json"
                if archive.exists():
                    archived = json.loads(archive.read_text(encoding="utf-8"))
                    archived["etf"] = capital_etf.context(conn, capital_etf.trade_dates(day))
                    if day == dates[-1]:
                        archived["etf"]["errors"] = errors
                        archived["etf"]["data_quality"] = quality
                    write_outputs(archived)
        result = capital_etf.context(conn, dates)
        result["errors"] = errors
        result["data_quality"] = quality
        return result


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description="独立资金观测业务层")
    sub = root.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="生成申万二级双向资金观测结果")
    run.add_argument("--date")
    run.add_argument("--fetch", action="store_true", help="显式允许按预算调用妙想")
    run.add_argument("--max-mx-requests", type=int)
    run.add_argument("--dry-run", action="store_true")
    sub.add_parser("publish-dashboard", help="从本地归档重建面板数据包")
    etf = sub.add_parser("etf-refresh", help="定向补取并发布宽基ETF申赎")
    etf.add_argument("--date", required=True)
    etf.add_argument("--backfill", action="store_true")
    etf.add_argument("--anchors", action="store_true")
    etf.add_argument("--cached", action="store_true", help="从缓存重发，搭配 --backfill")
    etf.add_argument("--history-days", type=int, choices=range(21, 121), metavar="21–120",
                     help="额外回补最近若干交易日的总份额曲线")
    etf.add_argument("--weekly-from", metavar="YYYY-MM-DD", help="回补历史每周最后一个交易日的份额")
    etf.add_argument("--nav-history", action="store_true", help="回补历史正式单位净值")
    return root


def main() -> int:
    args = parser().parse_args()
    try:
        if args.command == "publish-dashboard":
            print(json.dumps({"outputs": publish_archives()}, ensure_ascii=False, indent=2))
            return 0
        target = normalize_date_arg(args.date) if args.date else expected_trade_date()
        if args.command == "etf-refresh":
            history_errors = []
            if args.weekly_from:
                dates = capital_etf.trade_dates(target, 85)
                start = normalize_date_arg(args.weekly_from)
                if dates and start < dates[0]:
                    with closing(capital_etf.connect(CAPITAL_DB_PATH)) as conn:
                        history_errors.extend(capital_etf.refresh_weekly(conn, start, dates[0]))
            if args.history_days:
                with closing(capital_etf.connect(CAPITAL_DB_PATH)) as conn:
                    history_errors.extend(capital_etf.refresh(
                        conn, capital_etf.trade_dates(target, args.history_days), shares_only=True
                    ))
            if args.nav_history:
                with closing(capital_etf.connect(CAPITAL_DB_PATH)) as conn:
                    history_errors.extend(capital_etf.refresh_nav_history(conn, target))
            etf = update_etf(target, fetch=not args.cached, backfill=args.backfill or args.cached, anchors=args.anchors)
            etf["errors"] = history_errors + etf["errors"]
            print(json.dumps(etf, ensure_ascii=False, indent=2))
            return 0
        context = build_observer_context(target, fetch=False if args.dry_run else args.fetch, maximum_requests=args.max_mx_requests)
        if args.dry_run:
            all_sectors = context.get("inflow_sectors", []) + context.get("outflow_sectors", [])
            maximum_sector_requests = sum(len(row["mapping"]["blocks"]) for row in all_sectors if row["mapping"]["quality"] in {"high", "usable"})
            maximum_stock_requests = len(all_sectors)
            maximum_total_requests = maximum_sector_requests + maximum_stock_requests
            request_budget = int(args.max_mx_requests if args.max_mx_requests is not None else CONFIG["miaoxiang"]["default_maximum_requests_per_run"])
            print(json.dumps({
                "dry_run": True,
                "trade_date": context["meta"]["trade_date"],
                "inflow_candidates": [{"sw_code": row["sw_code"], "sw_name": row["sw_name"], "flow_state": row["flow_state"]} for row in context.get("inflow_sectors", [])],
                "outflow_candidates": [{"sw_code": row["sw_code"], "sw_name": row["sw_name"], "flow_state": row["flow_state"]} for row in context.get("outflow_sectors", [])],
                "maximum_sector_requests": maximum_sector_requests,
                "maximum_stock_requests": maximum_stock_requests,
                "maximum_total_requests": maximum_total_requests,
                "single_run_budget": request_budget,
                "minimum_runs_without_cache": (maximum_total_requests + request_budget - 1) // request_budget if request_budget else None,
            }, ensure_ascii=False, indent=2))
            return 0
        try:
            context["etf"] = update_etf(context["meta"]["trade_date"], fetch=args.fetch)
        except (OSError, ValueError, sqlite3.Error) as exc:
            context["etf"] = {"groups": [], "errors": [str(exc)]}
        outputs = write_outputs(context)
        print(json.dumps({"meta": context["meta"], "summary": context["summary"], "outputs": outputs}, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    sys.exit(main())
