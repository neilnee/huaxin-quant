#!/usr/bin/env python3
"""Publish Model 4 Signal & Window Tracker packets for the dashboard."""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parents[1]))
from scripts.shared import PROJECT_ROOT
from scripts.strategy_config import load_strategy_config
from scripts.capital_observer import classify_stock_capital
from scripts.data.capital_data_service import CapitalDataService
from scripts.data.capital_data_sources import MiaoxiangCapitalSource, RequestBudget
from scripts.plan_realization import date_yy, iso_date
from scripts.data.strategy_data_store import (
    connect as connect_strategy_db,
    document_dates,
    load_document as load_strategy_document,
    require_quant_document,
)
from scripts.dashboard_index import update_dashboard_module
from scripts.io_utils import atomic_write_text
from scripts.signal_plan import build_signal_plan

ROOT = Path(PROJECT_ROOT)
PLAN_RUNS = ROOT / "signal_plan"
POOL_DIR = ROOT / "pool"
SIGNAL_FIN_DIR = ROOT / "cache" / "signal_fundamentals"
MARKET_DB = ROOT / "cache" / "market_data" / "market_data.sqlite"
MARKET_DIR = ROOT / "market"
MARKET_CONTEXT_DIR = MARKET_DIR / "data"
OUT = ROOT / "dashboard" / "data"
START = "260506"

PLAN_CONFIG, _ = load_strategy_config("04-signal-plan.json")
POSITION_CFG = PLAN_CONFIG["position_guidance"]

MARKET_ADVICE = {
    "OFFENSIVE": ("广泛参与", "supportive", "市场处于趋势扩散，风险预算上限参考 80%；仍须结合个股结构与承接。"),
    "SELECTIVE": ("结构参与", "selective", "市场处于结构行情，风险预算参考 40%—60%；优先聚焦主线与转强板块。"),
    "RECOVERY_WATCH": ("修复参与", "caution", "市场处于修复观察，风险预算参考 20%—40%；注重承接质量与回撤控制。"),
    "CONSOLIDATING": ("小额参与", "caution", "市场处于弱势震荡，风险预算参考 10%—20%；严控仓位与追高风险。"),
    "DEFENSIVE": ("防御试探", "caution", "市场处于防御期，风险预算参考 10%—20%；以观察和严选结构为主。"),
}
MARKET_LABEL_CODES = {
    "趋势扩散": "OFFENSIVE",
    "结构性强势": "OFFENSIVE",
    "结构行情": "SELECTIVE",
    "结构分化": "SELECTIVE",
    "修复期": "RECOVERY_WATCH",
    "修复观察": "RECOVERY_WATCH",
    "弱势震荡": "CONSOLIDATING",
    "弱势收敛": "CONSOLIDATING",
    "防御期": "DEFENSIVE",
    "弱势下行": "DEFENSIVE",
}
SOURCE_LABELS = {
    "CORE_QUALITY": ("核心质量池", "core"),
    "EXPANSION_RS": ("RS扩展池", "expansion"),
    "BOTH": ("双通道", "both"),
}
POOL_RISK_LABELS = {
    "LOW_ROE": "低 ROE",
    "WEAK_ROE": "ROE 偏弱",
    "WEAK_CASHFLOW": "现金流偏弱",
    "SEMI_CASHFLOW_RELAX": "现金流门槛放宽",
    "HIGH_DEBT_EDGE": "负债率偏高",
    "HIGH_VALUATION": "估值偏高",
}


def stamp(v: str) -> str:
    d = re.sub(r"\D", "", v)
    return d[2:] if len(d) == 8 else d


def published_dates(kind: str) -> list[str]:
    return sorted(path.stem.rsplit("_", 1)[-1] for path in OUT.glob(f"*/{kind}_context_*.js"))


def write_dashboard_index() -> None:
    for kind in ("signals", "vcp"):
        dates = published_dates(kind)
        if dates:
            update_dashboard_module(OUT, kind, dates, defaults=("market",))


def pool_code(value) -> str:
    match = re.search(r"\d{6}", str(value or ""))
    return match.group(0) if match else ""


def pool_number(value) -> float | None:
    try:
        number = float(str(value).replace(",", "").strip())
        return number if number == number else None
    except (TypeError, ValueError):
        return None


def market_notice(date: str) -> dict:
    path = MARKET_CONTEXT_DIR / f"market_context_{date}.json"
    fallback = {
        "state": "UNKNOWN",
        "label": "市场状态待确认",
        "tag": "环境待确认",
        "tone": "caution",
        "advice": "未找到有效的同日市场状态，请先核对市场环境。",
        "risk_tags": [],
        "source": None,
    }
    if not path.exists():
        return fallback
    try:
        state = json.loads(path.read_text(encoding="utf-8")).get("market_state") or {}
    except (OSError, json.JSONDecodeError):
        return fallback
    confirmed = str(
        state.get("confirmed_state")
        or MARKET_LABEL_CODES.get(str(state.get("label") or "").strip())
        or ""
    ).upper()
    if confirmed not in MARKET_ADVICE:
        return {**fallback, "source": path.name}
    tag, tone, advice = MARKET_ADVICE[confirmed]
    return {
        "state": confirmed,
        "candidate_state": str(state.get("candidate_state") or state.get("raw_label") or "").upper() or None,
        "label": state.get("label") or confirmed,
        "tag": tag,
        "tone": tone,
        "advice": advice,
        "risk_tags": state.get("risk_tags") or [],
        "source": path.name,
    }


def sector_notices(date: str) -> dict[str, dict]:
    stock_path = MARKET_DIR / f"stock_strength_{date}.csv"
    sector_path = MARKET_DIR / f"sector_heat_{date}.csv"
    if not stock_path.exists() or not sector_path.exists():
        return {}
    sectors = {}
    with sector_path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if row.get("block_type") == "industry_sw_l2":
                sectors[row.get("block_name", "")] = row
    notices = {}
    with stock_path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            code = pool_code(row.get("code"))
            name = str(row.get("sw_l2_name") or "").strip()
            sector = sectors.get(name, {})
            if not code:
                continue
            phase = str(sector.get("sector_phase") or "").strip()
            notices[code] = {
                "sector_name": name or "板块待确认",
                "sector_state": str(sector.get("sector_state") or "").strip() or "状态待确认",
                "sector_phase": phase or None,
                "sector_health": str(sector.get("sector_health") or "").strip() or "数据不足",
                "sector_health_level": pool_number(sector.get("sector_health_level")),
                "sector_health_score": pool_number(sector.get("sector_health_score")),
                "sector_policy_tier": str(sector.get("sector_policy_tier") or "").strip() or None,
                "sector_data_status": str(sector.get("data_status") or "").strip() or None,
                "sector_rank_20": pool_number(sector.get("rank_20")),
                "sector_history_basis": sector.get("history_basis") or None,
            }
    return notices


def default_sector_notice() -> dict:
    return {
        "sector_name": "板块待确认",
        "sector_state": "状态待确认",
        "sector_phase": None,
        "sector_health": "数据不足",
        "sector_health_level": None,
        "sector_health_score": None,
        "sector_policy_tier": None,
        "sector_data_status": None,
        "sector_rank_20": None,
        "sector_history_basis": None,
    }


def position_range_text(values) -> str:
    if not values or values[1] <= 0:
        return "观察"
    low, high = (int(value) if float(value).is_integer() else value for value in values)
    if low <= 0:
        return f"≤{high}%"
    if low == high:
        return f"{high}%"
    return f"{low}%-{high}%"


def environment_reference(row: dict, market: dict, sector: dict) -> dict:
    """Compute objective market & sector environment reference (no buy/sell verdict)."""
    state = market.get("state") or "UNKNOWN"
    phase = sector.get("sector_phase")
    level = pool_number(sector.get("sector_health_level"))
    level_valid = level is not None and math.isfinite(level) and level.is_integer() and -2 <= level <= 2
    ready = (
        sector.get("sector_data_status") == "READY"
        and sector.get("sector_history_basis") != "current_snapshot_backfill"
        and phase in POSITION_CFG["sector_allowed_health_levels"]
        and level_valid
        and sector.get("sector_health") != "数据不足"
    )
    eligible = ready and int(level) in POSITION_CFG["sector_allowed_health_levels"][phase]
    raw_range = POSITION_CFG["market_position_pct"].get(state)
    market_range = (
        [pool_number(value) for value in raw_range]
        if isinstance(raw_range, list) and len(raw_range) == 2
        else None
    )
    if market_range is not None and (
        any(value is None or not math.isfinite(value) for value in market_range)
        or not 0 <= market_range[0] <= market_range[1] <= 80
    ):
        market_range = None

    phase_label = "观察" if phase == "NONE" else phase or "板块待确认"
    if market_range is None:
        env_status, env_summary = "MARKET_PENDING", "市场状态待确认"
    elif not ready:
        env_status, env_summary = "SECTOR_PENDING", f"市场参考 {position_range_text(market_range)} · 板块数据待确认"
    elif not eligible:
        env_status, env_summary = "SECTOR_CAUTION", f"市场参考 {position_range_text(market_range)} · 板块{phase_label}({int(level):+d})偏弱"
    else:
        env_status, env_summary = "ENV_ALIGNED", f"市场参考 {position_range_text(market_range)} · 板块{phase_label}({int(level):+d})通过"

    return {
        "market_state": state,
        "sector_phase": phase,
        "sector_health_level": int(level) if level_valid else None,
        "sector_eligible": bool(eligible),
        "position_strategy_version": POSITION_CFG["strategy_version"],
        "market_position_range": market_range,
        "environment_status": env_status,
        "environment_summary": env_summary,
    }


def financial_notice(row: dict) -> dict:
    status = str(row.get("fundamental_status") or "").strip()
    if status != "CORE_VERIFIED":
        return {
            "financial_status": "FUNDAMENTAL_UNVERIFIED",
            "financial_tone": "unverified",
            "financial_tags": ["财务未查询"],
            "financial_report_period": None,
            "financial_source": None,
        }
    tags = []
    checks = (
        ("归母净利润_元", lambda v: v < 0, "净利润为负"),
        ("资产负债率_pct", lambda v: v >= 70, "高负债"),
        ("经营现金流_元", lambda v: v < 0, "经营现金流为负"),
        ("营收同比增速_pct", lambda v: v <= -20, "营收明显下滑"),
        ("净利润同比增速_pct", lambda v: v <= -30, "利润明显下滑"),
        ("毛利率_pct", lambda v: v <= 0, "毛利率为负"),
        ("毛利率_pct", lambda v: 0 < v < 10, "毛利率偏低"),
    )
    for field, predicate, label in checks:
        value = pool_number(row.get(field))
        if value is not None and predicate(value) and label not in tags:
            tags.append(label)
    for raw_tag in str(row.get("风险标签") or "").split(";"):
        label = POOL_RISK_LABELS.get(raw_tag.strip())
        if label and label not in tags:
            tags.append(label)
    return {
        "financial_status": "CORE_VERIFIED",
        "financial_tone": "risk" if tags else "verified",
        "financial_tags": tags or ["财务硬筛通过"],
        "financial_report_period": row.get("数据周期") or None,
        "financial_source": "模型一同日财务筛选",
    }


def pool_notices(date: str) -> dict[str, dict]:
    path = POOL_DIR / f"pool_{date}.csv"
    notices = {}
    if not path.exists():
        return notices
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            code = pool_code(row.get("股票代码"))
            if not code:
                continue
            channel = str(row.get("pool_channel") or "").strip()
            label, tone = SOURCE_LABELS.get(channel, ("来源待确认", "unknown"))
            notices[code] = {
                "pool_channel": channel or "UNKNOWN",
                "source_label": label,
                "source_tone": tone,
                **financial_notice(row),
            }
    return notices


def missing_pool_notice() -> dict:
    return {
        "pool_channel": "UNKNOWN",
        "source_label": "来源待确认",
        "source_tone": "unknown",
        "financial_status": "FUNDAMENTAL_UNVERIFIED",
        "financial_tone": "unverified",
        "financial_tags": ["财务未查询"],
        "financial_report_period": None,
        "financial_source": None,
    }


def capital_notice(rows: list[dict]) -> dict:
    result = classify_stock_capital({"amount": None, "amount_ratio_20d": None}, rows)
    valid_main = [item for item in rows if item.get("main_net_inflow") is not None]
    main_available = result["main_order_state"] != "INSUFFICIENT"
    margin_available = result["margin_state"] != "INSUFFICIENT"
    return {
        "status": "complete" if main_available and margin_available else "partial" if main_available else "unavailable",
        "main_order_state": result["main_order_state"],
        "main_net_inflow_ratio": result["main_net_inflow_ratio"],
        "main_positive_days_3d": sum(float(item["main_net_inflow"]) > 0 for item in valid_main[-3:]),
        "main_observation_days_3d": len(valid_main[-3:]),
        "main_data_date": result["main_data_date"],
        "margin_state": result["margin_state"],
        "financing_balance_change": result["financing_balance_change"],
        "financing_net_buy": result["financing_net_buy"],
        "margin_data_date": result["margin_data_date"],
        "source": "capital_data.sqlite",
    }


def missing_capital_notice() -> dict:
    return capital_notice([])


def capital_notices(date: str, codes: list[str], fetch: bool = False, maximum_requests: int | None = None):
    cfg = PLAN_CONFIG["capital_support"]
    requested = int(maximum_requests if maximum_requests is not None else cfg["default_maximum_requests_per_publish"])
    hard = int(cfg["hard_maximum_requests_per_publish"])
    if requested < 0 or requested > hard:
        raise ValueError(f"max-mx-requests 必须在 0 到 {hard} 之间")
    budget = RequestBudget(requested if fetch else 0)
    service = CapitalDataService(capital_source=MiaoxiangCapitalSource(request_budget=budget))
    target = datetime.strptime(date, "%y%m%d").strftime("%Y-%m-%d")
    with sqlite3.connect(str(service.market_db_path)) as conn:
        dates = [
            row[0]
            for row in conn.execute(
                "SELECT DISTINCT trade_date FROM daily_bars WHERE trade_date<=? ORDER BY trade_date DESC LIMIT ?",
                (target, int(cfg["lookback_trade_days"])),
            )
        ][::-1]
    if not dates:
        return ({code: missing_capital_notice() for code in dict.fromkeys(codes)}, budget.used, [{"error": "缺少交易日行情"}])
    result = service.fetch_stock_capital(list(dict.fromkeys(codes)), dates[0], dates[-1])
    notices = {code: capital_notice(item.get("rows", [])) for code, item in result.get("stocks", {}).items()}
    return notices, budget.used, result.get("errors", [])


def signal_financial_notice(date: str, code: str) -> dict | None:
    path = SIGNAL_FIN_DIR / f"{code}.json"
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    iso = datetime.strptime(date, "%y%m%d").strftime("%Y-%m-%d")
    snapshots = [item for item in payload.get("snapshots", []) if item.get("available_from", "9999") <= iso]
    if snapshots:
        item = max(snapshots, key=lambda value: value.get("report_end", ""))
        tags = item.get("risk_tags") or []
        return {
            "financial_status": "SIGNAL_VERIFIED",
            "financial_tone": "risk" if tags else "verified",
            "financial_tags": tags or ["暂无明显财务风险"],
            "financial_report_period": item.get("label"),
            "financial_source": item.get("source") or "信号财务缓存",
        }
    attempt = payload.get("last_attempt") or {}
    if attempt.get("as_of_date") != iso:
        return None
    status = attempt.get("status")
    label = {"failed": "财务查询失败", "insufficient": "财务数据不足"}.get(status)
    return (
        {
            "financial_status": str(status or "FUNDAMENTAL_UNVERIFIED").upper(),
            "financial_tone": "unverified",
            "financial_tags": [label],
            "financial_report_period": None,
            "financial_source": "信号财务缓存",
        }
        if label
        else None
    )


def load_window_document(conn, date: str, quant_doc: dict) -> tuple[dict, str]:
    """Load same-day signal_window_v1 document from SQLite/file, or compute fresh."""
    trade_date = iso_date(date)
    plan_path = PLAN_RUNS / f"signal_plan_{date}.json"
    doc = load_strategy_document(conn, "signal_plan", trade_date)
    if doc and (doc.get("meta") or {}).get("schema") == "signal_window_v1":
        return doc, "strategy_data.sqlite"
    if plan_path.exists():
        try:
            file_doc = json.loads(plan_path.read_text(encoding="utf-8"))
            if (file_doc.get("meta") or {}).get("schema") == "signal_window_v1":
                return file_doc, plan_path.name
        except (OSError, json.JSONDecodeError):
            pass
    computed = build_signal_plan(quant_doc, date, market_db_path=MARKET_DB)
    return computed, "computed_from_quant"


def build(date: str, fetch_capital: bool = False, max_mx_requests: int | None = None) -> dict:
    with connect_strategy_db() as conn:
        quant_doc = require_quant_document(conn, iso_date(date))
        window_doc, plan_source = load_window_document(conn, date, quant_doc)

    rows = [dict(item) for item in (window_doc.get("signals") or [])]
    notices = pool_notices(date)
    market = market_notice(date)
    sectors = sector_notices(date)
    capital, capital_requests, capital_errors = capital_notices(
        date, [str(row.get("code", "")).zfill(6) for row in rows], fetch_capital, max_mx_requests
    )
    for row in rows:
        code = str(row.get("code", "")).zfill(6)
        notice = dict(notices.get(code, missing_pool_notice()))
        if notice.get("financial_status") != "CORE_VERIFIED":
            notice.update(signal_financial_notice(date, code) or {})
        sector = dict(sectors.get(code, default_sector_notice()))
        row.update(notice)
        row.update(sector)
        row["capital_support"] = capital.get(code, missing_capital_notice())
        row.update(environment_reference(row, market, sector))

    rows.sort(
        key=lambda r: (
            -(float(r.get("structure_score") or 0.0)),
            str(r.get("code") or ""),
        )
    )
    summary = {
        "accumulation": sum(r.get("signal_type") == "ACCUMULATION" for r in rows),
        "breakout": sum(r.get("signal_type") == "BREAKOUT" for r in rows),
        "retest": sum(r.get("signal_type") == "RETEST" for r in rows),
        "pending_data": sum(r.get("signal_type") == "DATA_PENDING" for r in rows),
        "total": len(rows),
    }
    return {
        "meta": {
            "run_date": quant_doc["meta"]["run_date"],
            "schema_version": "signal_window_v1",
            "strategy_version": (window_doc.get("meta") or {}).get("strategy_version") or PLAN_CONFIG["strategy_version"],
            "source": "strategy_data.sqlite",
            "plan_source": plan_source,
            "position_strategy_version": POSITION_CFG["strategy_version"],
            "capital_fetch_enabled": fetch_capital,
            "capital_requests_used": capital_requests,
            "capital_errors": capital_errors,
            "adjustment_warnings": (window_doc.get("summary") or {}).get("adjustment_warnings") or [],
        },
        "market_notice": market,
        "summary": summary,
        "signals": rows,
    }


def publish(date: str, fetch_capital: bool = False, max_mx_requests: int | None = None) -> Path:
    data = build(date, fetch_capital, max_mx_requests)
    folder = OUT / f"20{date[:4]}"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"signals_context_{date}.js"
    atomic_write_text(
        target,
        "window.QUANT_DASHBOARD_SIGNALS_CONTEXTS = window.QUANT_DASHBOARD_SIGNALS_CONTEXTS || {};\n"
        + f"window.QUANT_DASHBOARD_SIGNALS_CONTEXTS[{json.dumps(date)}] = "
        + json.dumps(data, ensure_ascii=False)
        + ";\n",
    )
    write_dashboard_index()
    return target


def refresh_position(date: str) -> dict:
    target = OUT / f"20{date[:4]}" / f"signals_context_{date}.js"
    source = target.read_text(encoding="utf-8")
    match = re.search(r"\[" + re.escape(json.dumps(date)) + r"\]\s*=\s*(\{.*\});\s*$", source, re.S)
    if not match:
        raise ValueError(f"invalid signal context: {target.name}")
    data = json.loads(match.group(1))
    iso = datetime.strptime(date, "%y%m%d").strftime("%Y-%m-%d")
    if data.get("meta", {}).get("run_date") != iso:
        raise ValueError("signal context date mismatch")
    market = market_notice(date)
    sectors = sector_notices(date)
    for row in data.get("signals", []):
        sector = dict(sectors.get(str(row.get("code", "")).zfill(6), default_sector_notice()))
        row.update(sector)
        row.update(environment_reference(row, market, sector))
    data["market_notice"] = market
    data.setdefault("meta", {})["position_strategy_version"] = POSITION_CFG["strategy_version"]
    backup = ROOT / ".tmp" / "position_guidance_refresh" / datetime.now().strftime("%Y%m%d_%H%M%S_%f") / target.name
    backup.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(target, backup)
    text = source[: match.start(1)] + json.dumps(data, ensure_ascii=False) + source[match.end(1) :]
    atomic_write_text(target, text)
    return {
        "output": str(target),
        "backup": str(backup),
        "signals": len(data.get("signals", [])),
        "position_strategy_version": POSITION_CFG["strategy_version"],
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--date")
    p.add_argument("--all", action="store_true")
    p.add_argument("--fetch-capital", action="store_true")
    p.add_argument("--max-mx-requests", type=int)
    p.add_argument("--refresh-position", action="store_true", help="仅刷新同日市场与板块环境参考并备份，不重算信号")
    a = p.parse_args()
    if a.refresh_position:
        if not a.date or a.all or a.fetch_capital:
            p.error("--refresh-position requires --date and cannot use --all or --fetch-capital")
        print(json.dumps(refresh_position(stamp(a.date)), ensure_ascii=False))
        return
    if a.date and not a.all:
        dates = [stamp(a.date)]
    else:
        with connect_strategy_db() as conn:
            available = [date_yy(value) for value in document_dates(conn, "quant")]
        dates = [value for value in available if value >= START] if a.all else available[-1:]
    if not dates:
        p.error("策略库中没有可发布的 Quant 日期")
    print(json.dumps({"outputs": [str(publish(d, a.fetch_capital, a.max_mx_requests)) for d in dates]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
