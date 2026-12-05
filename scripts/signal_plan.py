#!/usr/bin/env python3
"""
Signal Window Tracker (Model 4 Signal Discovery layer).

Reads same-day Model 2 Quant snapshots from strategy_data.sqlite and
point-in-time adjusted daily OHLCV bars from market_data.sqlite to emit:
  - Two fixed VCP structure anchors: structure_invalid_price & structure_pivot
  - Three mutually exclusive signals: ACCUMULATION / BREAKOUT / RETEST
  - Two tracking windows: accumulation window & retest window (plus rolling
    retest reference while a breakout wave is active)
  - Objective factual metrics (sorted strictly by V10 structure_score)
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.shared import PROJECT_ROOT
from scripts.strategy_config import load_strategy_config
from scripts.progress_utils import ProgressTracker
from scripts.data.corporate_actions import apply_point_in_time_qfq, load_actions
from scripts.data.strategy_data_store import (
    connect as connect_strategy_db,
    document_dates as strategy_document_dates,
    load_document as load_strategy_document,
    require_quant_document,
    save_signal_plan,
)


STRATEGY_FILE = "04-signal-plan.json"
CONFIG, STRATEGY_PATH = load_strategy_config(STRATEGY_FILE)
STRATEGY_VERSION = CONFIG["strategy_version"]
SCHEMA_VERSION = CONFIG.get("schema_version", "signal_window_v1")

PLAN_DIR = Path(PROJECT_ROOT) / CONFIG["outputs"]["plan_dir"]
MARKET_DB = Path(PROJECT_ROOT) / "cache" / "market_data" / "market_data.sqlite"

SIGNAL_LABELS = {
    "ACCUMULATION": "蓄力窗口",
    "BREAKOUT": "突破中",
    "RETEST": "回踩窗口",
    "DATA_PENDING": "数据待确认",
}

WINDOW_KIND_LABELS = {
    "ACCUMULATION_WINDOW": "蓄力观察窗口",
    "ROLLING_RETEST_REF": "滚动回踩参考窗口",
    "RETEST_WINDOW": "突破回踩承接窗口",
    "DATA_PENDING": "窗口待前复权日线核验",
}


def normalize_date_arg(value):
    if not value:
        return None
    raw = value.strip()
    if re.fullmatch(r"\d{6}", raw):
        return raw
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return datetime.strptime(raw, "%Y-%m-%d").strftime("%y%m%d")
    raise ValueError("date must be YYMMDD or YYYY-MM-DD")


def iso_from_yy(date_yy: str) -> str:
    return datetime.strptime(date_yy, "%y%m%d").strftime("%Y-%m-%d")


def safe_float(value, default=None):
    try:
        if value in (None, ""):
            return default
        number = float(value)
        return number if math.isfinite(number) else default
    except (TypeError, ValueError):
        return default


def normalize_bool(value):
    if isinstance(value, bool):
        return value
    if value in ("True", "true", "TRUE", "1", 1):
        return True
    if value in ("False", "false", "FALSE", "0", 0):
        return False
    return None


def as_list(value):
    if isinstance(value, list):
        return value
    if value in (None, ""):
        return []
    if isinstance(value, str) and ";" in value:
        return [item for item in value.split(";") if item]
    return [str(value)]


def round_price(value):
    number = safe_float(value)
    return None if number is None else round(number, 2)


def round_num(value, digits=2):
    number = safe_float(value)
    return None if number is None else round(number, digits)


def round_volume(value):
    number = safe_float(value)
    return None if number is None else int(round(number))


def clamp(value, lo, hi):
    return max(lo, min(hi, value))


def fmt_price(value):
    number = safe_float(value)
    return "-" if number is None else f"{number:.2f}"


def fmt_price_range(low, high):
    if low is None and high is None:
        return "-"
    if low is None:
        return f"{fmt_price(high)}以下"
    if high is None:
        return f"{fmt_price(low)}以上"
    return f"{fmt_price(low)}–{fmt_price(high)}"


def fmt_pct(value, digits=1, signed=False):
    number = safe_float(value)
    if number is None:
        return "-"
    prefix = "+" if signed and number > 0 else ""
    return f"{prefix}{number:.{digits}f}%"


def fmt_ratio(value, digits=2, suffix="x"):
    number = safe_float(value)
    return "-" if number is None else f"{number:.{digits}f}{suffix}"


def _load_dotenv():
    """Load local .env values without overriding existing environment variables."""
    env_path = Path(PROJECT_ROOT) / ".env"
    if not env_path.exists():
        return
    with open(env_path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


def normalize_code(code) -> str:
    match = re.search(r"\d{6}", str(code or ""))
    return match.group(0) if match else str(code or "").strip()


def board_limit_pct(code: str, limits_cfg: dict) -> float:
    code = normalize_code(code)
    if code.startswith(("300", "301", "688", "689")):
        return float(limits_cfg.get("growth", 19.5))
    if code.startswith(("4", "8", "92")):
        return float(limits_cfg.get("beijing", 29.5))
    return float(limits_cfg.get("mainboard", 9.5))


def board_price_limit(code: str) -> float:
    code = normalize_code(code)
    if code.startswith(("300", "301", "688", "689")):
        return 20.0
    if code.startswith(("4", "8", "92")):
        return 30.0
    return 10.0


def risk_flags(row: dict) -> list[str]:
    return [str(flag) for flag in as_list(row.get("structure_risk_flags")) if str(flag)]


def risk_blocked(row: dict, cfg: dict | None = None) -> bool:
    rules = (cfg or CONFIG)["candidate_rules"]
    risk_score = safe_float(row.get("structure_risk_score"), 0.0)
    flags = set(risk_flags(row))
    hard = flags.intersection(rules["hard_risk_flags"])
    return risk_score >= rules["risk_block_min_score"] or bool(hard)


def structure_anchor(row: dict) -> str:
    group = row.get("contraction_group") or []
    if group and isinstance(group[0], dict) and group[0].get("start_date"):
        return str(group[0]["start_date"])
    contractions = row.get("contractions") or []
    if contractions and isinstance(contractions[-1], dict) and contractions[-1].get("start_date"):
        return str(contractions[-1]["start_date"])
    return str(row.get("structure_breakout_date") or "unanchored")


def post_breakout_state(row: dict) -> str:
    return str(row.get("post_breakout_state") or "PRE_BREAKOUT").strip().upper()


def fixed_structure_anchors(row: dict) -> tuple[float | None, float | None]:
    """Return the two fixed structure anchors: (structure_invalid_price, structure_pivot).

    structure_invalid_price stays fixed at the minimum contraction low of the
    whole VCP group so sub-contraction fluctuations never prematurely ratchet up
    the overarching structure floor.
    """
    state = post_breakout_state(row)
    if state != "PRE_BREAKOUT":
        pivot = safe_float(
            row.get("structure_breakout_level")
            or row.get("structure_pivot")
            or row.get("pivot_price")
        )
    else:
        pivot = safe_float(row.get("structure_pivot") or row.get("pivot_price"))

    group = row.get("contraction_group") or []
    invalid = None
    if group:
        lows = [
            safe_float(seg.get("low_price") or seg.get("intraday_low") or seg.get("end_close"))
            for seg in group
            if isinstance(seg, dict)
        ]
        lows = [val for val in lows if val is not None and val > 0]
        if lows:
            invalid = min(lows)
    if invalid is None:
        invalid = safe_float(row.get("last_contraction_low"))
    if invalid is None:
        invalid = safe_float(row.get("invalid_price"))
    return round_price(invalid), round_price(pivot)


def load_adjusted_bars_for_codes(
    codes: list[str],
    trade_date_iso: str,
    market_db_path: Path | None = None,
    lookback_rows: int = 80,
    errors_out: dict[str, str] | None = None,
) -> dict[str, pd.DataFrame]:
    """Load point-in-time qfq OHLCV history up to trade_date_iso for codes.

    If point-in-time qfq adjustment fails with ValueError, the raw unadjusted frame
    is intentionally discarded and recorded in errors_out so unadjusted prices are
    never mixed with Quant's qfq anchors.
    """
    db_path = Path(market_db_path or MARKET_DB)
    if not codes or not db_path.exists():
        return {}
    result: dict[str, pd.DataFrame] = {}
    unique_codes = list(dict.fromkeys(normalize_code(c) for c in codes if normalize_code(c)))
    with sqlite3.connect(str(db_path)) as conn:
        for code in unique_codes:
            raw_rows = conn.execute(
                """SELECT trade_date, open, high, low, close, volume
                     FROM daily_bars
                    WHERE code=? AND trade_date<=?
                    ORDER BY trade_date DESC
                    LIMIT ?""",
                (code, trade_date_iso, lookback_rows),
            ).fetchall()
            if not raw_rows:
                continue
            raw_rows.reverse()
            frame = pd.DataFrame(
                raw_rows, columns=["date", "open", "high", "low", "close", "volume"]
            )
            for col in ("open", "high", "low", "close", "volume"):
                frame[col] = pd.to_numeric(frame[col], errors="coerce")
            frame = frame.dropna(subset=["open", "high", "low", "close"]).reset_index(drop=True)
            if frame.empty:
                continue
            actions = load_actions(conn, code, trade_date_iso)
            if actions:
                try:
                    frame, _ = apply_point_in_time_qfq(frame, actions, trade_date_iso)
                except ValueError as exc:
                    if errors_out is not None:
                        errors_out[code] = str(exc) or "point-in-time qfq failed"
                    continue
            result[code] = frame
    return result


def load_trading_dates(
    trade_date_iso: str,
    market_db_path: Path | None = None,
    lookback_days: int = 120,
) -> list[str]:
    """Load market trading calendar dates up to trade_date_iso from market_data.sqlite."""
    db_path = Path(market_db_path or MARKET_DB)
    if not trade_date_iso or not db_path.exists():
        return []
    with sqlite3.connect(str(db_path)) as conn:
        rows = conn.execute(
            """SELECT DISTINCT trade_date
                 FROM daily_bars
                WHERE trade_date <= ?
                ORDER BY trade_date DESC
                LIMIT ?""",
            (trade_date_iso, lookback_days),
        ).fetchall()
    return [str(r[0])[:10] for r in reversed(rows) if r and r[0]]


def load_suspended_dates_for_codes(
    codes: list[str],
    trade_date_iso: str,
    market_db_path: Path | None = None,
) -> dict[str, set[str]]:
    """Load confirmed suspension dates per code from market_data.sqlite evidence."""
    db_path = Path(market_db_path or MARKET_DB)
    unique_codes = list(dict.fromkeys(normalize_code(c) for c in codes if normalize_code(c)))
    if not unique_codes or not trade_date_iso or not db_path.exists():
        return {}
    suspended: dict[str, set[str]] = {}
    placeholders = ",".join("?" for _ in unique_codes)
    with sqlite3.connect(str(db_path)) as conn:
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "universe_members" in tables:
            rows = conn.execute(
                f"""SELECT code, trade_date, exclusion_reason
                      FROM universe_members
                     WHERE code IN ({placeholders})
                       AND trade_date <= ?
                       AND exclusion_reason IS NOT NULL""",
                (*unique_codes, trade_date_iso),
            ).fetchall()
            for code, tdate, reason in rows:
                reason_txt = str(reason or "")
                if "SUSPEND" in reason_txt.upper() or "停牌" in reason_txt:
                    suspended.setdefault(normalize_code(code), set()).add(str(tdate)[:10])
        if "daily_bars" in tables:
            zero_rows = conn.execute(
                f"""SELECT code, trade_date
                      FROM daily_bars
                     WHERE code IN ({placeholders})
                       AND trade_date <= ?
                       AND volume <= 0""",
                (*unique_codes, trade_date_iso),
            ).fetchall()
            for code, tdate in zero_rows:
                suspended.setdefault(normalize_code(code), set()).add(str(tdate)[:10])
    return suspended


def prepare_bars(frame: pd.DataFrame | None) -> pd.DataFrame | None:
    if frame is None or frame.empty:
        return None
    df = frame.copy()
    if "trade_date" in df.columns and "date" not in df.columns:
        df["date"] = df["trade_date"]
    df["date"] = df["date"].astype(str).str.slice(0, 10)
    for col in ("open", "high", "low", "close", "volume"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["open", "high", "low", "close"]).sort_values("date").reset_index(drop=True)
    if df.empty:
        return None
    prev_close = df["close"].shift(1)
    df["prev_close"] = prev_close
    df["daily_return_pct"] = (df["close"] / prev_close - 1.0) * 100.0
    hl = (df["high"] - df["low"]).abs()
    hpc = (df["high"] - prev_close).abs()
    lpc = (df["low"] - prev_close).abs()
    df["tr"] = pd.concat([hl, hpc, lpc], axis=1).max(axis=1)
    df["atr14"] = df["tr"].rolling(14, min_periods=5).mean()
    df["atr14_pct"] = (df["atr14"] / df["close"]) * 100.0
    base_price = prev_close.where(prev_close > 0, df["open"])
    df["range_pct"] = ((df["high"] - df["low"]) / base_price) * 100.0
    df["vol_ma5"] = df["volume"].rolling(5, min_periods=1).mean()
    df["vol_ma20"] = df["volume"].rolling(20, min_periods=5).mean()
    return df


def bar_close_position(bar) -> float:
    high = safe_float(bar["high"], 0.0)
    low = safe_float(bar["low"], 0.0)
    close = safe_float(bar["close"], 0.0)
    if high <= low:
        ret = safe_float(bar.get("daily_return_pct"), 0.0)
        return 1.0 if ret > 0 else 0.0 if ret < 0 else 0.5
    return clamp((close - low) / (high - low), 0.0, 1.0)


def bar_upper_shadow_ratio(bar) -> float:
    high = safe_float(bar["high"], 0.0)
    low = safe_float(bar["low"], 0.0)
    open_p = safe_float(bar["open"], 0.0)
    close = safe_float(bar["close"], 0.0)
    if high <= low:
        return 0.0
    return clamp((high - max(open_p, close)) / (high - low), 0.0, 1.0)


def is_sealed_limit_up(bar, code: str, cfg: dict | None = None) -> bool:
    bo_cfg = (cfg or CONFIG)["breakout"]
    ret = safe_float(bar.get("daily_return_pct"))
    high = safe_float(bar.get("high"))
    close = safe_float(bar.get("close"))
    if ret is None or high is None or close is None or high <= 0:
        return False
    threshold = board_limit_pct(code, bo_cfg.get("limit_up_pct", {}))
    ratio = float(bo_cfg.get("limit_up_close_to_high_ratio", 0.998))
    return ret >= threshold and close >= high * ratio


def compute_volatility_stats(df: pd.DataFrame | None, lookback: int = 3) -> dict:
    if df is None or df.empty:
        return {
            "atr14_pct": None,
            "recent_range_pct": None,
            "today_range_pct": None,
            "volatility_contraction_ratio": None,
            "today_range_vs_atr": None,
        }
    latest = df.iloc[-1]
    atr14_pct = safe_float(latest.get("atr14_pct"))
    recent_ranges = df["range_pct"].tail(lookback).dropna()
    recent_range_pct = safe_float(recent_ranges.mean()) if not recent_ranges.empty else None
    today_range_pct = safe_float(latest.get("range_pct"))
    vol_ratio = (
        recent_range_pct / atr14_pct
        if recent_range_pct is not None and atr14_pct is not None and atr14_pct > 0
        else None
    )
    today_vs_atr = (
        today_range_pct / atr14_pct
        if today_range_pct is not None and atr14_pct is not None and atr14_pct > 0
        else None
    )
    return {
        "atr14_pct": round_num(atr14_pct, 2),
        "recent_range_pct": round_num(recent_range_pct, 2),
        "today_range_pct": round_num(today_range_pct, 2),
        "volatility_contraction_ratio": round_num(vol_ratio, 2),
        "today_range_vs_atr": round_num(today_vs_atr, 2),
    }


def compute_retest_window_bounds(
    pivot: float,
    peak_close: float,
    peak_high: float | None = None,
    retest_cfg: dict | None = None,
) -> tuple[float, float]:
    """60% max pullback from closing wave peak with Pivot as a strict hard floor."""
    cfg = retest_cfg or CONFIG["retest"]
    max_pb = float(cfg.get("max_pullback_ratio", 0.60))
    cushion = float(cfg.get("pivot_cushion_pct", 1.5)) / 100.0
    floor_ratio = float(cfg.get("min_pivot_floor_ratio", 1.0))
    gain = max(0.0, peak_close - pivot)
    retrace_low = peak_close - max_pb * gain
    pivot_floor = pivot * floor_ratio
    window_low = max(pivot_floor, retrace_low - cushion * pivot)
    window_high = max(peak_high if peak_high is not None else peak_close, peak_close, pivot)
    return round_price(window_low), round_price(window_high)


def failed_retest_selling(df: pd.DataFrame | None, bo_volume: float, post_volumes: list[float], code: str, cfg: dict) -> bool:
    if df is None or len(df) < 2:
        return False
    latest = df.iloc[-1]
    if safe_float(latest.get("close"), 0.0) >= safe_float(latest.get("open"), 0.0):
        return False
    daily_drop = safe_float(latest.get("daily_return_pct"), 0.0)
    limit_pct = board_price_limit(code)
    if limit_pct >= 30.0:
        base_drop = float(cfg.get("beijing_drop_pct", 15.0))
    elif limit_pct >= 20.0:
        base_drop = float(cfg.get("growth_board_drop_pct", 10.0))
    else:
        base_drop = float(cfg.get("mainboard_drop_pct", 7.0))
    atr_pct = safe_float(latest.get("atr14_pct"), 0.0)
    atr_cap = limit_pct * float(cfg.get("atr14_threshold_cap_of_limit", 0.75))
    drop_threshold = max(base_drop, min(atr_pct * float(cfg.get("atr14_multiple", 2.0)), atr_cap))
    if daily_drop > -drop_threshold:
        return False
    latest_vol = safe_float(latest.get("volume"), 0.0)
    prev_avg = sum(post_volumes[:-1]) / len(post_volumes[:-1]) if len(post_volumes) > 1 else 0.0
    heavy_vs_bo = bo_volume > 0 and latest_vol >= bo_volume * float(cfg.get("volume_vs_breakout", 0.8))
    heavy_vs_post = prev_avg > 0 and latest_vol >= prev_avg * float(cfg.get("volume_vs_post_avg", 1.35))
    return heavy_vs_bo or heavy_vs_post


def is_valid_breakout_bar(
    bar: pd.Series,
    pivot: float,
    code: str,
    full_cfg: dict,
    *,
    force_limit_up: bool = False,
) -> tuple[bool, bool, str | None]:
    """Validate whether a bar qualifies as an initial or restarted breakout."""
    bo_cfg = full_cfg["breakout"]
    b_close = safe_float(bar.get("close"), 0.0)
    day_limit_up = force_limit_up or is_sealed_limit_up(bar, code, full_cfg)
    if day_limit_up:
        if b_close < pivot:
            return False, True, "突破日收盘未有效站上Pivot"
        return True, True, None

    if b_close < pivot * float(bo_cfg.get("min_close_above_pivot_ratio", 1.005)):
        return False, False, "突破日收盘未有效站上Pivot"

    b_vol = safe_float(bar.get("volume"), 0.0)
    vma20 = safe_float(bar.get("vol_ma20"))
    vma5 = safe_float(bar.get("vol_ma5"))
    min_vr = float(bo_cfg.get("min_volume_ratio", 1.0))
    vol_ok = (
        (vma20 is not None and vma20 > 0 and b_vol >= vma20 * min_vr)
        or (vma5 is not None and vma5 > 0 and b_vol >= vma5 * min_vr)
        or (vma20 is None and vma5 is None)
    )
    if not vol_ok:
        return False, False, "突破日未放量且非封板"

    upper_shadow = bar_upper_shadow_ratio(bar)
    close_pos = bar_close_position(bar)
    if upper_shadow > float(bo_cfg.get("max_upper_shadow_ratio", 0.38)) and close_pos < float(bo_cfg.get("min_close_position", 0.55)):
        return False, False, "突破日长上影回落"

    return True, False, None


def resumes_breakout_from_retest(
    bar: pd.Series,
    peak_high: float,
    peak_close: float,
    pivot: float,
    code: str,
    full_cfg: dict,
) -> bool:
    """From RETEST, require new wave intraday high, sealed limit-up, or volume-confirmed strong closing high."""
    bo_cfg = full_cfg["breakout"]
    b_high = safe_float(bar.get("high"), 0.0)
    b_close = safe_float(bar.get("close"), 0.0)
    b_open = safe_float(bar.get("open"), 0.0)
    if b_close < pivot:
        return False
    if is_sealed_limit_up(bar, code, full_cfg):
        return True
    if b_high > peak_high:
        return True
    if b_close > peak_close and b_close > b_open:
        b_vol = safe_float(bar.get("volume"), 0.0)
        vma20 = safe_float(bar.get("vol_ma20"))
        vma5 = safe_float(bar.get("vol_ma5"))
        min_vr = float(bo_cfg.get("resume_min_volume_ratio", bo_cfg.get("min_volume_ratio", 1.0)))
        vol_ok = (
            (vma20 is not None and vma20 > 0 and b_vol >= vma20 * min_vr)
            or (vma5 is not None and vma5 > 0 and b_vol >= vma5 * min_vr)
            or (vma20 is None and vma5 is None)
        )
        close_pos = bar_close_position(bar)
        upper_shadow = bar_upper_shadow_ratio(bar)
        if (
            vol_ok
            and close_pos >= float(bo_cfg.get("min_close_position", 0.55))
            and upper_shadow <= float(bo_cfg.get("max_upper_shadow_ratio", 0.38))
        ):
            return True
    return False


def find_sealed_limit_up_breakout_date(
    row: dict,
    df: pd.DataFrame | None,
    pivot: float,
    full_cfg: dict,
) -> str | None:
    """Scan post-contraction bars for the first sealed limit-up breakout above Pivot."""
    if df is None or df.empty or pivot <= 0:
        return None
    bo_cfg = full_cfg["breakout"]
    rt_cfg = full_cfg["retest"]
    min_close_ratio = float(bo_cfg.get("min_close_above_pivot_ratio", 1.005))
    max_bo_days = int(rt_cfg.get("max_days_after_breakout", 20))

    group = row.get("contraction_group") or []
    last_end_date = ""
    if group and isinstance(group[-1], dict):
        last_end_date = str(group[-1].get("end_date") or "").strip()

    start_idx = max(0, len(df) - max_bo_days - 1)
    if last_end_date:
        after_idxs = df.index[df["date"] >= last_end_date].tolist()
        if after_idxs:
            start_idx = max(start_idx, after_idxs[0])
        else:
            start_idx = len(df) - 1

    code = row.get("code", "")
    for i in range(start_idx, len(df)):
        bar = df.iloc[i]
        b_close = safe_float(bar.get("close"), 0.0)
        if b_close >= pivot * min_close_ratio and is_sealed_limit_up(bar, code, full_cfg):
            return str(bar.get("date") or "")
    return None


def _check_retest_bar_exit(
    df: pd.DataFrame,
    bar_idx: int,
    wave_start_idx: int,
    peak_idx: int,
    wave_bo_idx: int,
    bo_vol: float,
    code: str,
    rt_cfg: dict,
) -> str | None:
    """Evaluate day-by-day retest exit conditions inside the state machine."""
    if bar_idx - peak_idx > int(rt_cfg.get("max_days_after_peak", 15)):
        return "回踩窗口超过高点后最长观察期"
    if bar_idx - wave_bo_idx > int(rt_cfg.get("max_days_after_breakout", 20)):
        return "回踩窗口超过突破后最长观察期"

    retest_slice = df.iloc[peak_idx + 1:bar_idx + 1]
    retest_volumes = [safe_float(v, 0.0) for v in retest_slice["volume"].tolist()]
    if not retest_volumes:
        return None
    if failed_retest_selling(
        df.iloc[:bar_idx + 1],
        bo_vol,
        retest_volumes,
        code,
        rt_cfg.get("failed_retest_selling", {}),
    ):
        return "回踩日放量暴跌阴线破坏承接"

    wave_slice = df.iloc[wave_start_idx:peak_idx + 1]
    wave_avg_vol = safe_float(wave_slice["volume"].mean(), bo_vol)
    retest_avg_vol = sum(retest_volumes) / len(retest_volumes)
    max_rt_vr = safe_float(rt_cfg.get("max_retest_volume_ratio"), 1.0)
    if (
        wave_avg_vol
        and wave_avg_vol > 0
        and max_rt_vr is not None
        and (retest_avg_vol / wave_avg_vol) > max_rt_vr
    ):
        return "回踩均量高于突破波段均量"
    return None


def make_fact(key: str, label: str, value: str, detail: str, tone: str = "neutral") -> dict:
    return {
        "key": key,
        "label": label,
        "value": value,
        "detail": detail,
        "tone": tone,
    }


def evaluate_accumulation(
    row: dict,
    df: pd.DataFrame | None,
    cfg: dict | None = None,
    *,
    trade_date_iso: str | None = None,
    allow_post_breakout_reset: bool = False,
    prior_failed_date: str | None = None,
    prior_failed_reason: str | None = None,
    data_issue: str | None = None,
) -> tuple[dict | None, str | None]:
    full_cfg = cfg or CONFIG
    acc_cfg = full_cfg["accumulation"]
    if not allow_post_breakout_reset and post_breakout_state(row) != "PRE_BREAKOUT":
        return None, None
    structure_score = safe_float(
        row.get("structure_breakout_score")
        if allow_post_breakout_reset and row.get("structure_breakout_score") not in (None, "")
        else row.get("structure_score"),
        0.0,
    )
    if structure_score < float(acc_cfg.get("min_structure_score", 60.0)):
        return None, "结构分低于蓄力底线"

    group = row.get("contraction_group") or []
    min_rounds = int(acc_cfg.get("min_contractions", 2))
    if len(group) < min_rounds:
        return None, "收缩段不足两轮"

    invalid_price, pivot = fixed_structure_anchors(row)
    close = safe_float(row.get("close"))
    if invalid_price is None or pivot is None or close is None or pivot <= invalid_price:
        return None, "缺少有效双锚点"
    if close < invalid_price:
        return None, "收盘跌破结构失效位"

    first_seg, last_seg = group[0], group[-1]
    first_low = safe_float(first_seg.get("low_price") or first_seg.get("intraday_low") or first_seg.get("end_close"))
    last_low = safe_float(row.get("last_contraction_low") or last_seg.get("low_price") or last_seg.get("intraday_low") or last_seg.get("end_close"))
    first_close = safe_float(first_seg.get("end_close"), first_low)
    last_close = safe_float(last_seg.get("end_close"), last_low)
    if first_low is None or last_low is None:
        return None, "缺少收缩低点"

    if acc_cfg.get("require_rising_low", True):
        if not (last_low > first_low or (last_close is not None and first_close is not None and last_close > first_close)):
            return None, "收缩低点未抬升"

    window_low = round_price(max(invalid_price, last_low))
    window_high = round_price(pivot)
    if window_low is None or window_high is None or window_high <= window_low:
        return None, "蓄力窗口上下沿无效"
    if close < window_low:
        return None, "收盘跌破蓄力窗口下沿"
    if close > window_high:
        return None, "收盘已超过结构Pivot"

    # Target-day daily bar & qfq coverage check: never confirm today's accumulation with stale bars or raw OHLC
    df_acc = None
    acc_missing_issue = (
        f"点时前复权失败（{data_issue}），已禁用未复权原始日线" if data_issue else None
    )
    acc_missing_dates: list[str] = []
    if df is not None and not df.empty:
        if trade_date_iso:
            exact_target = df.index[df["date"] == trade_date_iso].tolist()
            if exact_target:
                df_acc = df.iloc[:exact_target[-1] + 1].reset_index(drop=True)
            else:
                acc_missing_issue = acc_missing_issue or f"本地日线缺少目标交易日 {trade_date_iso}"
                acc_missing_dates = [trade_date_iso]
        else:
            df_acc = df.reset_index(drop=True)
    else:
        acc_missing_issue = acc_missing_issue or (
            f"本地日线缺少目标交易日 {trade_date_iso}" if trade_date_iso else "本地日线历史缺失"
        )
        if trade_date_iso:
            acc_missing_dates = [trade_date_iso]

    if acc_missing_issue or df_acc is None or df_acc.empty:
        if data_issue and trade_date_iso and not acc_missing_dates:
            acc_missing_dates = [trade_date_iso]
        last_pb = abs(safe_float(last_seg.get("close_pullback_pct"), 0.0))
        pending_facts = [
            make_fact(
                "tightness", "收缩结构", f"{len(group)}段 · 末段 -{last_pb:.1f}%",
                f"低点抬升 {fmt_price(first_low)} → {fmt_price(last_low)}",
                "good" if last_pb <= 7.0 else "neutral",
            ),
            make_fact("volume", "量能收敛", "待确认", "缺少目标交易日前复权日线，当日量能与卖压留待核验", "neutral"),
            make_fact("volatility", "波动收窄", "待确认", "缺少目标交易日前复权日线，不用前一日波动替代", "neutral"),
            make_fact("anchors", "固定结构锚点", f"Pivot {fmt_price(pivot)}", f"结构失效位 {fmt_price(invalid_price)} · 现价 {fmt_price(close)}", "neutral"),
        ]
        pending_evidence = [
            f"{acc_missing_issue}，仅保留策略库已核验的固定双锚点（Pivot {fmt_price(pivot)} / 失效位 {fmt_price(invalid_price)}）。",
            "当日波动收窄与放量下行检查留待补齐目标交易日前复权日线后核验，不计入已确认蓄力窗口。",
        ]
        if allow_post_breakout_reset:
            pending_evidence.insert(
                0,
                f"前序试探突破于 {prior_failed_date or '前期'} 失效后回落至 Pivot 下方，但当日日线未就绪，暂标为待核线索。",
            )
        return build_signal_record(
            row=row,
            signal_type="DATA_PENDING",
            structure_pivot=pivot,
            structure_invalid_price=invalid_price,
            has_window=False,
            window_kind="DATA_PENDING",
            window_low=None,
            window_high=None,
            window_days=1,
            window_position_pct=None,
            signal_facts=pending_facts,
            signal_evidence=pending_evidence,
            window_rule_note=f"数据待确认（{acc_missing_issue}）：固定结构锚点 Pivot {fmt_price(pivot)} / 失效位 {fmt_price(invalid_price)}，蓄力窗口与当日量幅条件待补齐目标日前复权日线后核验。",
            vol_stats=compute_volatility_stats(None),
            extra={
                "signal_label_override": "蓄力待确认",
                "pending_signal_type": "ACCUMULATION",
                "window_status": "PENDING_DATA",
                "data_incomplete": True,
                "data_incomplete_reason": acc_missing_issue,
                "missing_dates": acc_missing_dates,
                "reset_from_failed_breakout": bool(allow_post_breakout_reset),
                "last_failed_breakout_date": prior_failed_date if allow_post_breakout_reset else None,
                "structure_score_display": round_num(structure_score, 2),
            },
        ), None

    df = df_acc

    # Volume convergence gate
    vol_dry = safe_float(row.get("volume_dry_up"))
    if allow_post_breakout_reset and df is not None and not df.empty:
        latest_bar = df.iloc[-1]
        vma5 = safe_float(latest_bar.get("vol_ma5"))
        vma20 = safe_float(latest_bar.get("vol_ma20"))
        if vma5 is not None and vma20 is not None and vma20 > 0:
            vol_dry = round_num(vma5 / vma20, 2)
    max_dry = safe_float(acc_cfg.get("max_volume_dry_up"), 1.0)
    if vol_dry is not None and max_dry is not None and vol_dry > max_dry:
        return None, "蓄力量能未收敛"

    # Volatility contraction gate
    vol_stats = compute_volatility_stats(df, int(acc_cfg.get("volatility_lookback_days", 3)))
    vcr = vol_stats["volatility_contraction_ratio"]
    max_vcr = safe_float(acc_cfg.get("max_volatility_ratio"), 0.95)
    if vcr is not None and max_vcr is not None and vcr > max_vcr:
        return None, "蓄力波动未收窄"

    # Guard against heavy-volume selloff
    vol_ratio = safe_float(row.get("vol_ratio"))
    if df is not None and len(df) >= 2:
        latest = df.iloc[-1]
        latest_ret = safe_float(latest.get("daily_return_pct"), 0.0)
        latest_vr = vol_ratio
        if latest_vr is None:
            vma20 = safe_float(latest.get("vol_ma20"))
            latest_vr = safe_float(latest.get("volume"), 0.0) / vma20 if vma20 and vma20 > 0 else None
        latest_close = safe_float(latest.get("close"), 0.0)
        latest_open = safe_float(latest.get("open"), 0.0)
        body_drop_pct = ((latest_close / latest_open - 1.0) * 100.0) if latest_open > 0 else 0.0
        drop_limit = float(acc_cfg.get("exclude_down_day_return_pct", -4.0))
        if (
            latest_close < latest_open
            and (latest_ret <= drop_limit or body_drop_pct <= drop_limit)
            and latest_vr is not None
            and latest_vr >= float(acc_cfg.get("exclude_down_day_vol_ratio", 1.5))
        ):
            return None, "当日放量长阴下行"
        if len(df) >= 3:
            tail3 = df.tail(3)
            if (tail3["daily_return_pct"] < 0).all():
                vma20 = safe_float(latest.get("vol_ma20"))
                if vma20 and vma20 > 0 and safe_float(tail3["volume"].mean(), 0.0) >= vma20 * float(acc_cfg.get("exclude_three_down_vol_ratio", 1.2)):
                    return None, "连续三日放量收跌"

    # Window duration: consecutive trading days inside [window_low, window_high]
    window_days = 1
    anchor_start_date = str(prior_failed_date or last_seg.get("end_date") or "")
    if df is not None and not df.empty and anchor_start_date:
        sub = df[df["date"] >= anchor_start_date]
        if not sub.empty:
            days = 0
            for _, bar in sub.iloc[::-1].iterrows():
                b_c = safe_float(bar["close"], 0.0)
                if window_low <= b_c <= window_high:
                    days += 1
                else:
                    break
            window_days = max(1, days)

    last_pb = abs(safe_float(last_seg.get("close_pullback_pct"), 0.0))
    window_pos_pct = clamp((close - window_low) / (window_high - window_low) * 100.0, 0.0, 100.0)
    dist_pivot_pct = (close / pivot - 1.0) * 100.0
    dist_invalid_pct = (close / invalid_price - 1.0) * 100.0
    vol_detail = (
        f"近3日均幅 {fmt_pct(vol_stats['recent_range_pct'])} / ATR14 {fmt_pct(vol_stats['atr14_pct'])}"
        if vcr is not None else "本地日线波动基准待补"
    )

    facts = [
        make_fact(
            "tightness", "收缩结构", f"{len(group)}段 · 末段 -{last_pb:.1f}%",
            f"低点抬升 {fmt_price(first_low)} → {fmt_price(last_low)}",
            "good" if last_pb <= 7.0 else "neutral",
        ),
        make_fact(
            "volume", "量能收敛", fmt_ratio(vol_dry),
            f"5/20量比 · 量能形态 {row.get('volume_pattern') or '—'}",
            "good" if vol_dry is not None and vol_dry <= 0.80 else "neutral",
        ),
        make_fact(
            "volatility", "波动收窄", fmt_ratio(vcr) if vcr is not None else "待补",
            vol_detail,
            "good" if vcr is not None and vcr <= 0.75 else "neutral",
        ),
        make_fact(
            "position", "窗口位置", f"窗口 {window_pos_pct:.0f}%",
            f"距窗口下沿 {fmt_pct((close / window_low - 1.0) * 100.0, 1, signed=True)} · 距Pivot {fmt_pct(dist_pivot_pct, 1, signed=True)}",
            "neutral",
        ),
    ]

    evidence = [
        f"结构已形成 {len(group)} 段收缩，低点由 {fmt_price(first_low)} 抬升至 {fmt_price(last_low)}，末段收盘回撤 {last_pb:.2f}%。",
        f"当前价 {fmt_price(close)} 位于蓄力窗口 {fmt_price_range(window_low, window_high)}（第 {window_days} 个交易日），距固定结构失效位 {fmt_price(invalid_price)} 空间 {fmt_pct(dist_invalid_pct, 1, signed=True)}。",
        f"5/20量比 {fmt_ratio(vol_dry)}；近3日波动相对 ATR14 为 {fmt_ratio(vcr)}（{vol_detail}）。",
    ]
    if allow_post_breakout_reset:
        reason_text = f"（{prior_failed_reason}）" if prior_failed_reason else ""
        evidence.insert(
            0,
            f"前序试探突破于 {prior_failed_date or '前期'} 失效{reason_text}，但整轮结构未破位；现已回落 Pivot 下方并重新满足缩量收窄蓄力条件。",
        )
    if data_issue:
        evidence.append(f"行情复权降级提示：{data_issue}；未混用未复权原始日线，波动收缩指标标为待补。")

    rule_note = (
        f"突破失败后回流蓄力窗口：整轮结构未破位，重新满足缩量（≤{max_dry:g}x）与波动收窄（≤{max_vcr:g}x），收盘守住 {fmt_price(window_low)} 且位于 Pivot {fmt_price(pivot)} 下方持续有效；固定结构失效线 {fmt_price(invalid_price)}。"
        if allow_post_breakout_reset
        else f"蓄力窗口：满足缩量（≤{max_dry:g}x）与波动收窄（≤{max_vcr:g}x），收盘守住 {fmt_price(window_low)} 且位于 Pivot {fmt_price(pivot)} 下方即持续有效；整轮结构失效线固定为 {fmt_price(invalid_price)}。"
    )

    extra_fields = {
        "structure_score_display": round_num(structure_score, 2),
    }
    if allow_post_breakout_reset:
        extra_fields["reset_from_failed_breakout"] = True
        extra_fields["last_failed_breakout_date"] = prior_failed_date
    if data_issue:
        extra_fields["data_incomplete"] = True
        extra_fields["data_incomplete_reason"] = f"点时前复权失败：{data_issue}"

    record = build_signal_record(
        row=row,
        signal_type="ACCUMULATION",
        structure_pivot=pivot,
        structure_invalid_price=invalid_price,
        has_window=True,
        window_kind="ACCUMULATION_WINDOW",
        window_low=window_low,
        window_high=window_high,
        window_days=window_days,
        window_position_pct=round_num(window_pos_pct, 1),
        signal_facts=facts,
        signal_evidence=evidence,
        window_rule_note=rule_note,
        vol_stats=vol_stats,
        extra=extra_fields,
    )
    return record, None


def evaluate_breakout_or_retest(
    row: dict,
    df: pd.DataFrame | None,
    trade_date_iso: str,
    cfg: dict | None = None,
    *,
    data_issue: str | None = None,
    trading_dates: list[str] | set[str] | None = None,
    suspended_dates: set[str] | list[str] | None = None,
) -> tuple[dict | None, str | None]:
    full_cfg = cfg or CONFIG
    bo_cfg = full_cfg["breakout"]
    rt_cfg = full_cfg["retest"]

    state = post_breakout_state(row)
    if state in {"POST_BREAKOUT_FAILED", "POST_BREAKOUT_EXPIRED"}:
        return None, "突破后结构已失效或到期"

    invalid_price, pivot = fixed_structure_anchors(row)
    close = safe_float(row.get("close"))
    if invalid_price is None or pivot is None or close is None or pivot <= 0:
        return None, "缺少有效突破锚点"
    if close < invalid_price:
        return None, "收盘跌破结构失效位"

    bo_date = str(row.get("structure_breakout_date") or "").strip()
    is_direct_limit_up_breakout = False

    # Require exact coverage of trade_date_iso before running the day-by-day state machine
    df_walk = None
    missing_dates: list[str] = []
    suspended_in_wave: list[str] = []
    coverage_issue = (
        f"点时前复权失败（{data_issue}），已禁用未复权原始日线" if data_issue else None
    )
    if df is not None and not df.empty:
        if trade_date_iso:
            exact_target = df.index[df["date"] == trade_date_iso].tolist()
            if exact_target:
                df_walk = df.iloc[:exact_target[-1] + 1].reset_index(drop=True)
            else:
                coverage_issue = coverage_issue or f"本地日线缺少目标交易日 {trade_date_iso}"
                missing_dates = [trade_date_iso]
        else:
            df_walk = df.reset_index(drop=True)
    elif trade_date_iso:
        missing_dates = [trade_date_iso]

    # Unify sealed limit-up start across both PRE_BREAKOUT and Model 2 POST_BREAKOUT takeover
    if df_walk is not None:
        lu_date = find_sealed_limit_up_breakout_date(row, df_walk, pivot, full_cfg)
        if state == "PRE_BREAKOUT":
            if lu_date:
                bo_date = lu_date
                is_direct_limit_up_breakout = True
            else:
                return None, None
        elif lu_date and (not bo_date or lu_date < bo_date):
            bo_date = lu_date
            is_direct_limit_up_breakout = True
    elif state == "PRE_BREAKOUT":
        return None, None

    eff_structure_score = safe_float(
        row.get("structure_breakout_score")
        if row.get("structure_breakout_score") not in (None, "")
        else row.get("structure_score"),
        0.0,
    )
    if eff_structure_score < float(bo_cfg.get("min_structure_score", 55.0)):
        return None, "突破前结构分低于底线"

    # Exact match on breakout_date (never substitute the next trading day)
    if df_walk is not None and bo_date:
        matches = df_walk.index[df_walk["date"] == bo_date].tolist()
        if matches:
            bo_idx = matches[0]
        else:
            bo_idx = None
            coverage_issue = coverage_issue or f"本地日线缺少突破日 {bo_date}"
            missing_dates = [bo_date]
    else:
        bo_idx = None
        coverage_issue = coverage_issue or "本地日线历史缺失"

    # Check intermediate trading-day coverage between bo_date and trade_date_iso:
    # distinguish confirmed suspension evidence from unknown missing bars.
    if bo_idx is not None and df_walk is not None and trading_dates:
        end_date = trade_date_iso or str(df_walk.iloc[-1]["date"])
        expected_dates = [
            str(d)[:10]
            for d in sorted(set(trading_dates))
            if bo_date <= str(d)[:10] <= end_date
        ]
        actual_dates = set(df_walk["date"].iloc[bo_idx:].tolist())
        confirmed_suspended = {
            str(d)[:10] for d in (suspended_dates or ()) if d
        } | {
            str(d)[:10] for d in (row.get("suspended_dates") or ()) if d
        }
        unknown_missing = [
            d for d in expected_dates if d not in actual_dates and d not in confirmed_suspended
        ]
        suspended_in_wave = [
            d for d in expected_dates if d not in actual_dates and d in confirmed_suspended
        ]
        if unknown_missing:
            missing_dates = unknown_missing
            preview = ", ".join(unknown_missing[:5]) + (" 等" if len(unknown_missing) > 5 else "")
            coverage_issue = f"突破至目标日之间缺少 {len(unknown_missing)} 个交易日行情（{preview}）"
            bo_idx = None

    if bo_idx is None or df_walk is None or df_walk.empty:
        bo_days = int(safe_float(row.get("breakout_days"), 0))
        if bo_days == 0 or state == "POST_BREAKOUT_HOT":
            intended_type = "BREAKOUT"
            pending_label = "突破待确认"
        else:
            if close < pivot:
                return None, "收盘跌破结构Pivot（缺日线待核验）"
            intended_type = "RETEST"
            pending_label = "回踩待确认"
        issue_desc = coverage_issue or "本地日线历史缺失或未覆盖突破日"
        pending_facts = (
            [
                make_fact("momentum", "突破推进", "待确认", "缺少完整前复权波段日线，未推算波段高点", "neutral"),
                make_fact("volume", "量能配合", "待确认", "缺少前复权日线量能序列", "neutral"),
                make_fact("retention", "收盘留存", "待确认", "缺少突破日、中间交易日或目标日高低价", "neutral"),
                make_fact("structure", "结构底色", f"{eff_structure_score:.0f} 分", f"固定锚点 Pivot {fmt_price(pivot)} / 失效 {fmt_price(invalid_price)}", "good" if eff_structure_score >= 70 else "neutral"),
            ]
            if intended_type == "BREAKOUT"
            else [
                make_fact("retention", "突破成果保留", "待确认", "缺少完整前复权波段高点，不以现价替代", "neutral"),
                make_fact("volume", "回踩量能", "待确认", "缺少完整前复权突破与回踩量能序列", "neutral"),
                make_fact("volatility", "回踩波动", "待确认", "缺少前复权日线 ATR14 基准", "neutral"),
                make_fact("anchors", "固定结构锚点", f"Pivot {fmt_price(pivot)}", f"结构失效位 {fmt_price(invalid_price)} · 现价 {fmt_price(close)}", "neutral"),
            ]
        )
        return build_signal_record(
            row=row,
            signal_type="DATA_PENDING",
            structure_pivot=pivot,
            structure_invalid_price=invalid_price,
            has_window=False,
            window_kind="DATA_PENDING",
            window_low=None,
            window_high=None,
            window_days=max(1, bo_days),
            window_position_pct=None,
            signal_facts=pending_facts,
            signal_evidence=[
                f"{issue_desc}，仅保留策略库已核验的固定双锚点（Pivot {fmt_price(pivot)} / 失效位 {fmt_price(invalid_price)}）。",
                "波段高点、回踩窗口区间与突破成果保留率均标为待确认，不计入已确认突破/回踩窗口统计，也不使用现价或未复权行情替代。",
            ],
            window_rule_note=f"数据待确认（{issue_desc}）：固定结构锚点 Pivot {fmt_price(pivot)} / 失效位 {fmt_price(invalid_price)}，回踩窗口与成果保留率待补齐前复权日线后核验。",
            vol_stats=compute_volatility_stats(None),
            extra={
                "signal_label_override": pending_label,
                "pending_signal_type": intended_type,
                "window_status": "PENDING_DATA",
                "breakout_date": bo_date or trade_date_iso,
                "breakout_days": bo_days,
                "breakout_wave_days": None,
                "breakout_peak": None,
                "breakout_peak_close": None,
                "breakout_gain_pct": None,
                "retention_pct": None,
                "limit_up_exempt": False,
                "data_incomplete": True,
                "data_incomplete_reason": issue_desc,
                "missing_dates": missing_dates,
                "structure_score_display": round_num(eff_structure_score, 2),
            },
        ), None

    df = df_walk

    # Validate initial breakout bar quality (with limit-up exemption)
    bo_bar = df.iloc[bo_idx]
    bo_ok, bo_limit_up, bo_reject = is_valid_breakout_bar(
        bo_bar,
        pivot,
        row.get("code", ""),
        full_cfg,
        force_limit_up=is_direct_limit_up_breakout,
    )
    if not bo_ok:
        return None, bo_reject

    bo_vol = safe_float(bo_bar.get("volume"), 0.0)
    bo_vol_ma20 = safe_float(bo_bar.get("vol_ma20"))
    bo_close = safe_float(bo_bar.get("close"), 0.0)

    # Walk forward day-by-day with explicit 3-state machine:
    # WAVE_ACTIVE -> RETEST -> BREAKOUT_FAILED_PENDING (recoverable if structure holds)
    last_idx = len(df) - 1
    wave_bo_idx = bo_idx
    wave_start_idx = bo_idx
    peak_high = safe_float(bo_bar.get("high"), bo_close)
    peak_close = bo_close
    peak_idx = bo_idx
    phase = "WAVE_ACTIVE"
    any_limit_up = bo_limit_up
    prior_failed_attempts = 0
    last_failed_date: str | None = None
    last_failed_reason: str | None = None
    allow_rebreakout = bool(bo_cfg.get("allow_rebreakout_after_failed_pivot", True))
    code_str = row.get("code", "")

    for i in range(bo_idx + 1, last_idx + 1):
        bar = df.iloc[i]
        b_high = safe_float(bar.get("high"), 0.0)
        b_close = safe_float(bar.get("close"), 0.0)
        b_date = str(bar.get("date") or "")

        if b_close < invalid_price:
            return None, "收盘跌破结构失效位"

        day_limit_up = is_sealed_limit_up(bar, code_str, full_cfg)

        if phase == "WAVE_ACTIVE":
            if b_close < pivot:
                phase = "BREAKOUT_FAILED_PENDING"
                prior_failed_attempts += 1
                last_failed_date = b_date
                last_failed_reason = "回踩收盘跌破窗口下沿"
            elif b_high > peak_high or b_close > peak_close or day_limit_up:
                peak_high = max(peak_high, b_high)
                peak_close = max(peak_close, b_close)
                peak_idx = i
                any_limit_up = any_limit_up or day_limit_up
            else:
                w_low, _ = compute_retest_window_bounds(pivot, peak_close, peak_high, rt_cfg)
                if b_close < w_low:
                    phase = "BREAKOUT_FAILED_PENDING"
                    prior_failed_attempts += 1
                    last_failed_date = b_date
                    last_failed_reason = "回踩收盘跌破窗口下沿"
                else:
                    retest_exit = _check_retest_bar_exit(
                        df, i, wave_start_idx, peak_idx, wave_bo_idx, bo_vol, code_str, rt_cfg
                    )
                    if retest_exit is not None:
                        phase = "BREAKOUT_FAILED_PENDING"
                        prior_failed_attempts += 1
                        last_failed_date = b_date
                        last_failed_reason = retest_exit
                    else:
                        phase = "RETEST"
        elif phase == "RETEST":
            w_low, _ = compute_retest_window_bounds(pivot, peak_close, peak_high, rt_cfg)
            if b_close < w_low:
                phase = "BREAKOUT_FAILED_PENDING"
                prior_failed_attempts += 1
                last_failed_date = b_date
                last_failed_reason = "回踩收盘跌破窗口下沿"
            elif resumes_breakout_from_retest(bar, peak_high, peak_close, pivot, code_str, full_cfg):
                phase = "WAVE_ACTIVE"
                wave_start_idx = i
                peak_high = max(peak_high, b_high)
                peak_close = max(peak_close, b_close)
                peak_idx = i
                any_limit_up = any_limit_up or day_limit_up
            else:
                retest_exit = _check_retest_bar_exit(
                    df, i, wave_start_idx, peak_idx, wave_bo_idx, bo_vol, code_str, rt_cfg
                )
                if retest_exit is not None:
                    phase = "BREAKOUT_FAILED_PENDING"
                    prior_failed_attempts += 1
                    last_failed_date = b_date
                    last_failed_reason = retest_exit
        else:  # BREAKOUT_FAILED_PENDING
            if allow_rebreakout:
                re_ok, re_limit_up, _ = is_valid_breakout_bar(bar, pivot, code_str, full_cfg)
                if re_ok:
                    phase = "WAVE_ACTIVE"
                    wave_bo_idx = i
                    wave_start_idx = i
                    bo_bar = bar
                    bo_vol = safe_float(bar.get("volume"), 0.0)
                    bo_vol_ma20 = safe_float(bar.get("vol_ma20"))
                    bo_close = b_close
                    peak_high = safe_float(bar.get("high"), b_close)
                    peak_close = b_close
                    peak_idx = i
                    any_limit_up = re_limit_up

    if phase == "BREAKOUT_FAILED_PENDING":
        if bool(bo_cfg.get("allow_accumulation_after_failed_pivot", True)) and close <= pivot:
            acc_record, acc_reason = evaluate_accumulation(
                row,
                df,
                full_cfg,
                trade_date_iso=trade_date_iso,
                allow_post_breakout_reset=True,
                prior_failed_date=last_failed_date,
                prior_failed_reason=last_failed_reason,
                data_issue=data_issue,
            )
            if acc_record is not None:
                return acc_record, None
            return None, f"突破失效后未满足回流蓄力：{acc_reason}" if acc_reason else (last_failed_reason or "回踩收盘跌破窗口下沿")
        return None, last_failed_reason or "回踩收盘跌破窗口下沿"

    active_bo_date = str(df.iloc[wave_bo_idx].get("date") or bo_date)
    window_low, window_high = compute_retest_window_bounds(pivot, peak_close, peak_high, rt_cfg)
    breakout_days = last_idx - wave_bo_idx
    days_after_peak = last_idx - peak_idx
    breakout_gain_pct = (peak_close / pivot - 1.0) * 100.0
    retention_pct = ((close - pivot) / (peak_close - pivot) * 100.0) if peak_close > pivot else 100.0
    vol_stats = compute_volatility_stats(df, int(rt_cfg.get("volatility_lookback_days", 3)))

    # Use ONLY the current breakout wave's bars (wave_start_idx..peak_idx) for wave volume!
    wave_slice = df.iloc[wave_start_idx:peak_idx + 1]
    wave_avg_vol = safe_float(wave_slice["volume"].mean(), bo_vol)
    latest_bar = df.iloc[last_idx]

    if phase == "WAVE_ACTIVE":
        wave_days = last_idx - wave_start_idx + 1
        latest_limit_up = is_sealed_limit_up(latest_bar, row.get("code", ""), full_cfg)
        latest_close_pos = bar_close_position(latest_bar)
        latest_upper = bar_upper_shadow_ratio(latest_bar)
        vma20 = safe_float(latest_bar.get("vol_ma20")) or bo_vol_ma20
        wave_vol_ratio = (wave_avg_vol / vma20) if vma20 and vma20 > 0 else safe_float(row.get("vol_ratio"))

        if any_limit_up or latest_limit_up:
            vol_val = "封板豁免"
            vol_detail = f"一字/封板缩量豁免（波段均量 {fmt_ratio(wave_vol_ratio)} 20日均量）"
            vol_tone = "good"
        else:
            vol_val = fmt_ratio(wave_vol_ratio)
            vol_detail = "当前突破波段均量 ÷ 20日均量"
            vol_tone = "good" if wave_vol_ratio is not None and wave_vol_ratio >= 1.3 else "neutral"

        facts = [
            make_fact(
                "momentum", "突破推进", fmt_pct(breakout_gain_pct, 1, signed=True),
                f"连续第 {wave_days} 日 · 最高收盘 {fmt_price(peak_close)} / 盘中高点 {fmt_price(peak_high)}",
                "good" if breakout_gain_pct >= 3.0 else "neutral",
            ),
            make_fact("volume", "量能配合", vol_val, vol_detail, vol_tone),
            make_fact(
                "retention", "收盘留存", f"{latest_close_pos * 100:.0f}%",
                f"当日收盘在日内振幅位置 · 上影占比 {latest_upper * 100:.0f}%",
                "good" if latest_close_pos >= 0.75 and latest_upper <= 0.25 else "neutral",
            ),
            make_fact(
                "structure", "结构底色", f"{eff_structure_score:.0f} 分",
                f"突破前VCP结构分 · 固定失效位 {fmt_price(invalid_price)}",
                "good" if eff_structure_score >= 70 else "neutral",
            ),
        ]
        evidence = [
            f"自 {active_bo_date} 突破 Pivot {fmt_price(pivot)}，当前处于突破推进第 {wave_days} 日，波段最高收盘 {fmt_price(peak_close)}（{fmt_pct(breakout_gain_pct, 1, signed=True)}）。",
            f"{vol_detail}；当日收盘留存 {latest_close_pos * 100:.0f}%，上影占比 {latest_upper * 100:.0f}%。",
            f"实时滚动回踩参考窗口：{fmt_price_range(window_low, window_high)}（按最大回吐 60% 并以 Pivot 为硬底线随新高动态上移）。",
        ]
        if prior_failed_attempts > 0:
            fail_tag = f"（{last_failed_reason}）" if last_failed_reason else ""
            evidence.insert(
                0,
                f"前序试探突破曾于 {last_failed_date or '前期'} 失效{fail_tag}，本轮于 {active_bo_date} 放量重启新一轮突破（波段起点与峰值已重置）。",
            )
        if suspended_in_wave:
            evidence.append(f"波段期间包含已确认停牌日（{', '.join(suspended_in_wave)}），已按停牌排除，不视为行情缺口。")
        win_pos = clamp((close - window_low) / max(0.01, window_high - window_low) * 100.0, 0.0, 100.0)
        return build_signal_record(
            row=row,
            signal_type="BREAKOUT",
            structure_pivot=pivot,
            structure_invalid_price=invalid_price,
            has_window=False,
            window_kind="ROLLING_RETEST_REF",
            window_low=window_low,
            window_high=window_high,
            window_days=wave_days,
            window_position_pct=round_num(win_pos, 1),
            signal_facts=facts,
            signal_evidence=evidence,
            window_rule_note=f"突破进行中无固定窗口期；当前按最高收盘 {fmt_price(peak_close)} 滚动映射回踩参考窗口 {fmt_price_range(window_low, window_high)}，若次日不再创新高则切入回踩窗口跟踪。",
            vol_stats=vol_stats,
            extra={
                "breakout_date": active_bo_date,
                "breakout_days": breakout_days,
                "breakout_wave_days": wave_days,
                "breakout_peak": round_price(peak_high),
                "breakout_peak_close": round_price(peak_close),
                "breakout_gain_pct": round_num(breakout_gain_pct, 2),
                "retention_pct": round_num(retention_pct, 1),
                "wave_volume_ratio": round_num(wave_vol_ratio, 2),
                "limit_up_exempt": bool(any_limit_up or latest_limit_up),
                "prior_failed_breakouts": prior_failed_attempts,
                "last_failed_breakout_date": last_failed_date,
                "suspended_dates_in_wave": suspended_in_wave,
                "structure_score_display": round_num(eff_structure_score, 2),
            },
        ), None

    # ── RETEST (post-breakout pullback window) ──
    if days_after_peak > int(rt_cfg.get("max_days_after_peak", 15)):
        return None, "回踩窗口超过高点后最长观察期"
    if breakout_days > int(rt_cfg.get("max_days_after_breakout", 20)):
        return None, "回踩窗口超过突破后最长观察期"

    retest_slice = df.iloc[peak_idx + 1:last_idx + 1]
    retest_volumes = [safe_float(v, 0.0) for v in retest_slice["volume"].tolist()]
    if failed_retest_selling(df, bo_vol, retest_volumes, row.get("code", ""), rt_cfg.get("failed_retest_selling", {})):
        return None, "回踩日放量暴跌阴线破坏承接"

    retest_avg_vol = sum(retest_volumes) / len(retest_volumes) if retest_volumes else 0.0
    retest_vol_ratio = (retest_avg_vol / wave_avg_vol) if wave_avg_vol and wave_avg_vol > 0 else None

    # Retest volume contraction gate
    max_rt_vr = safe_float(rt_cfg.get("max_retest_volume_ratio"), 1.0)
    if retest_vol_ratio is not None and max_rt_vr is not None and retest_vol_ratio > max_rt_vr:
        return None, "回踩均量高于突破波段均量"

    vcr = vol_stats["volatility_contraction_ratio"]
    vol_detail = (
        f"近3日均幅 {fmt_pct(vol_stats['recent_range_pct'])} / ATR14 {fmt_pct(vol_stats['atr14_pct'])}"
        if vcr is not None else "本地日线波动基准待补"
    )

    prev_bar = df.iloc[last_idx - 1] if last_idx >= 1 else latest_bar
    low_held = safe_float(latest_bar["low"], 0.0) >= safe_float(prev_bar["low"], 0.0) * 0.998
    close_held = safe_float(latest_bar["close"], 0.0) >= safe_float(prev_bar["close"], 0.0) * 0.998
    close_pos = bar_close_position(latest_bar)
    stab_tags = []
    if low_held:
        stab_tags.append("低点止降")
    if close_held:
        stab_tags.append("收盘企稳")
    stab_label = " · ".join(stab_tags) if stab_tags else "仍在回落消化"

    facts = [
        make_fact(
            "retention", "突破成果保留", fmt_pct(retention_pct, 0),
            f"按最高收盘 {fmt_price(peak_close)} 计（Pivot {fmt_price(pivot)}）",
            "good" if retention_pct >= 50.0 else "neutral",
        ),
        make_fact(
            "volume", "回踩量能", fmt_pct(retest_vol_ratio * 100 if retest_vol_ratio is not None else None, 0),
            "回踩期均量 ÷ 突破波段均量",
            "good" if retest_vol_ratio is not None and retest_vol_ratio <= 0.70 else "neutral",
        ),
        make_fact(
            "volatility", "回踩波动", fmt_ratio(vcr) if vcr is not None else "待补",
            vol_detail,
            "good" if vcr is not None and vcr <= 0.85 else "neutral",
        ),
        make_fact(
            "stabilization", "企稳迹象", stab_label,
            f"当日收盘位于日内振幅 {close_pos * 100:.0f}%",
            "good" if low_held and close_held else "neutral",
        ),
    ]
    evidence = [
        f"本轮突破自 {active_bo_date} 启动（Pivot {fmt_price(pivot)} → 最高收盘 {fmt_price(peak_close)}，推进 {fmt_pct(breakout_gain_pct, 1, signed=True)}），当前为回踩窗口第 {days_after_peak} 个交易日。",
        f"当前价 {fmt_price(close)} 守在回踩窗口 {fmt_price_range(window_low, window_high)} 内，收盘成果保留 {fmt_pct(retention_pct, 0)}。",
        f"回踩均量为突破波段 {fmt_pct(retest_vol_ratio * 100 if retest_vol_ratio is not None else None, 0)}；近3日波动相对 ATR14 为 {fmt_ratio(vcr)}；{stab_label}。",
    ]
    if prior_failed_attempts > 0:
        fail_tag = f"（{last_failed_reason}）" if last_failed_reason else ""
        evidence.insert(
            0,
            f"前序试探突破曾于 {last_failed_date or '前期'} 失效{fail_tag}，本轮于 {active_bo_date} 放量重启突破后进入当前回踩窗口。",
        )
    if suspended_in_wave:
        evidence.append(f"波段期间包含已确认停牌日（{', '.join(suspended_in_wave)}），已按停牌排除，不视为行情缺口。")
    win_pos = clamp((close - window_low) / max(0.01, window_high - window_low) * 100.0, 0.0, 100.0)
    return build_signal_record(
        row=row,
        signal_type="RETEST",
        structure_pivot=pivot,
        structure_invalid_price=invalid_price,
        has_window=True,
        window_kind="RETEST_WINDOW",
        window_low=window_low,
        window_high=window_high,
        window_days=days_after_peak,
        window_position_pct=round_num(win_pos, 1),
        signal_facts=facts,
        signal_evidence=evidence,
        window_rule_note=f"回踩承接窗口：按最高收盘 {fmt_price(peak_close)} 最多回吐 60% 且以 Pivot {fmt_price(pivot)} 为硬底线，定为 {fmt_price_range(window_low, window_high)}，要求回踩缩量（≤突破波段均量）；收盘跌穿 {fmt_price(window_low)} 或超 15 日即视为本轮突破失效。",
        vol_stats=vol_stats,
        extra={
            "breakout_date": active_bo_date,
            "breakout_days": breakout_days,
            "breakout_wave_days": peak_idx - wave_start_idx + 1,
            "breakout_peak": round_price(peak_high),
            "breakout_peak_close": round_price(peak_close),
            "breakout_gain_pct": round_num(breakout_gain_pct, 2),
            "retention_pct": round_num(retention_pct, 1),
            "retest_volume_ratio": round_num(retest_vol_ratio, 2),
            "limit_up_exempt": bool(any_limit_up),
            "prior_failed_breakouts": prior_failed_attempts,
            "last_failed_breakout_date": last_failed_date,
            "suspended_dates_in_wave": suspended_in_wave,
            "structure_score_display": round_num(eff_structure_score, 2),
        },
    ), None


def build_signal_record(
    *,
    row: dict,
    signal_type: str,
    structure_pivot: float,
    structure_invalid_price: float,
    has_window: bool,
    window_kind: str,
    window_low: float | None,
    window_high: float | None,
    window_days: int,
    window_position_pct: float | None,
    signal_facts: list[dict],
    signal_evidence: list[str],
    window_rule_note: str,
    vol_stats: dict,
    extra: dict | None = None,
) -> dict:
    extra = extra or {}
    close = round_price(row.get("close"))
    dist_pivot = round_num((close / structure_pivot - 1.0) * 100.0, 2) if close and structure_pivot else None
    dist_invalid = round_num((close / structure_invalid_price - 1.0) * 100.0, 2) if close and structure_invalid_price else None
    structure_score_val = extra.get("structure_score_display")
    if structure_score_val is None:
        structure_score_val = round_num(row.get("structure_score"), 2)

    return {
        "code": normalize_code(row.get("code")),
        "name": str(row.get("name") or ""),
        "schema_version": SCHEMA_VERSION,
        "strategy_version": STRATEGY_VERSION,
        "structure_anchor": structure_anchor(row),
        "signal_type": signal_type,
        "signal_label": extra.get("signal_label_override") or SIGNAL_LABELS.get(signal_type, signal_type),
        "pending_signal_type": extra.get("pending_signal_type"),
        "window_status": extra.get("window_status") or ("PENDING_DATA" if signal_type == "DATA_PENDING" else "ACTIVE"),
        "model2_stage": str(row.get("structure_stage") or ""),
        "post_breakout_state": post_breakout_state(row),
        "structure_score": structure_score_val,
        "structure_risk_score": round_num(row.get("structure_risk_score"), 1),
        "structure_risk_flags": risk_flags(row),
        "contraction_count": len(row.get("contraction_group") or []) or int(safe_float(row.get("contraction_count"), 0)),
        "close": close,
        "MA20": round_price(row.get("MA20")),
        "MA60": round_price(row.get("MA60")),
        "structure_pivot": round_price(structure_pivot),
        "structure_invalid_price": round_price(structure_invalid_price),
        "last_contraction_low": round_price(row.get("last_contraction_low")),
        "distance_pivot_pct": dist_pivot,
        "distance_invalid_pct": dist_invalid,
        "distance_ma20": round_num(row.get("distance_ma20"), 2),
        "has_window": bool(has_window),
        "window_kind": window_kind,
        "window_label": WINDOW_KIND_LABELS.get(window_kind, window_kind),
        "window_low": round_price(window_low),
        "window_high": round_price(window_high),
        "window_days": int(window_days),
        "window_position_pct": window_position_pct,
        "breakout_date": extra.get("breakout_date"),
        "breakout_days": extra.get("breakout_days"),
        "breakout_wave_days": extra.get("breakout_wave_days"),
        "breakout_peak": extra.get("breakout_peak"),
        "breakout_peak_close": extra.get("breakout_peak_close"),
        "breakout_gain_pct": extra.get("breakout_gain_pct"),
        "retention_pct": extra.get("retention_pct"),
        "wave_volume_ratio": extra.get("wave_volume_ratio"),
        "retest_volume_ratio": extra.get("retest_volume_ratio"),
        "limit_up_exempt": bool(extra.get("limit_up_exempt", False)),
        "prior_failed_breakouts": int(extra.get("prior_failed_breakouts", 0) or 0),
        "reset_from_failed_breakout": bool(extra.get("reset_from_failed_breakout", False)),
        "last_failed_breakout_date": extra.get("last_failed_breakout_date"),
        "data_incomplete": bool(extra.get("data_incomplete", False)),
        "data_incomplete_reason": extra.get("data_incomplete_reason"),
        "missing_dates": list(extra.get("missing_dates") or []),
        "suspended_dates_in_wave": list(extra.get("suspended_dates_in_wave") or []),
        "volume": round_volume(row.get("volume")),
        "vol_ma5": round_volume(row.get("vol_ma5")),
        "vol_ma20": round_volume(row.get("vol_ma20")),
        "vol_ratio": round_num(row.get("vol_ratio"), 2),
        "volume_dry_up": round_num(row.get("volume_dry_up"), 2),
        "volume_pattern": str(row.get("volume_pattern") or ""),
        "atr14_pct": vol_stats.get("atr14_pct"),
        "recent_range_pct": vol_stats.get("recent_range_pct"),
        "today_range_pct": vol_stats.get("today_range_pct"),
        "volatility_contraction_ratio": vol_stats.get("volatility_contraction_ratio"),
        "today_range_vs_atr": vol_stats.get("today_range_vs_atr"),
        "signal_facts": signal_facts,
        "signal_evidence": signal_evidence,
        "window_rule_note": window_rule_note,
        # Storage & read-only downstream compatibility keys (strategy_data_store.save_signal_plan)
        "setup_family": signal_type,
        "plan_action": "PENDING_DATA" if signal_type == "DATA_PENDING" else ("ACTIVE" if signal_type == "BREAKOUT" else "WINDOW"),
        "setup_signal": signal_type,
        "target_quality": None,
        "invalid_price": round_price(structure_invalid_price),
    }


def build_signal_plan(
    quant_payload: dict,
    date_yy: str,
    *,
    bars_by_code: dict[str, pd.DataFrame] | None = None,
    trading_dates: list[str] | set[str] | None = None,
    suspended_dates_by_code: dict[str, set[str] | list[str]] | None = None,
    market_db_path: Path | None = None,
    progress_file: str | None = None,
    config: dict | None = None,
) -> dict:
    """Build the Signal Window Tracker document from a same-day Quant snapshot."""
    cfg = config or CONFIG
    pt = ProgressTracker(progress_file) if progress_file else None
    results = quant_payload.get("results", []) or []
    run_date = str((quant_payload.get("meta") or {}).get("run_date") or iso_from_yy(date_yy))
    if pt:
        pt.step_start("signal_plan", total=len(results), current_stage="信号与窗口追踪")

    eligible_rows = []
    excluded = []
    for row in results:
        if not normalize_bool(row.get("model2_include")):
            continue
        if row.get("structure_type") != "VCP" or not normalize_bool(row.get("structure_valid")):
            continue
        if risk_blocked(row, cfg):
            excluded.append({"code": normalize_code(row.get("code")), "name": row.get("name", ""), "reason": "风险阻断"})
            continue
        eligible_rows.append(row)

    adjustment_errors: dict[str, str] = {}
    if bars_by_code is None:
        eligible_codes = [row.get("code", "") for row in eligible_rows]
        raw_bars = load_adjusted_bars_for_codes(
            eligible_codes,
            run_date,
            market_db_path=market_db_path,
            errors_out=adjustment_errors,
        )
        eff_trading_dates = (
            list(trading_dates)
            if trading_dates is not None
            else load_trading_dates(run_date, market_db_path=market_db_path)
        )
        eff_suspended = (
            {normalize_code(k): set(v) for k, v in suspended_dates_by_code.items()}
            if suspended_dates_by_code is not None
            else load_suspended_dates_for_codes(eligible_codes, run_date, market_db_path=market_db_path)
        )
    else:
        raw_bars = {normalize_code(k): v for k, v in bars_by_code.items()}
        eff_trading_dates = list(trading_dates) if trading_dates is not None else None
        eff_suspended = (
            {normalize_code(k): set(v) for k, v in suspended_dates_by_code.items()}
            if suspended_dates_by_code is not None
            else {}
        )

    prepared_bars = {code: prepare_bars(frame) for code, frame in raw_bars.items()}

    signals: list[dict] = []
    for idx, row in enumerate(eligible_rows, 1):
        code = normalize_code(row.get("code"))
        df = prepared_bars.get(code)
        issue = adjustment_errors.get(code)
        susp = eff_suspended.get(code)
        record, reason = evaluate_breakout_or_retest(
            row,
            df,
            run_date,
            cfg,
            data_issue=issue,
            trading_dates=eff_trading_dates,
            suspended_dates=susp,
        )
        if record is None and reason is None and post_breakout_state(row) == "PRE_BREAKOUT":
            record, reason = evaluate_accumulation(
                row,
                df,
                cfg,
                trade_date_iso=run_date,
                data_issue=issue,
            )
        if record is not None:
            signals.append(record)
        elif reason:
            excluded.append({"code": code, "name": row.get("name", ""), "reason": reason})
        if pt and (idx % 20 == 0 or idx == len(eligible_rows)):
            pt.step_update("signal_plan", current=idx, total=len(eligible_rows), current_stage=f"追踪 {code}")

    # Sort strictly by V10 structure_score descending
    signals.sort(
        key=lambda item: (
            -(safe_float(item.get("structure_score"), 0.0)),
            item.get("code", ""),
        )
    )

    by_type = {
        "ACCUMULATION": [item for item in signals if item["signal_type"] == "ACCUMULATION"],
        "BREAKOUT": [item for item in signals if item["signal_type"] == "BREAKOUT"],
        "RETEST": [item for item in signals if item["signal_type"] == "RETEST"],
        "DATA_PENDING": [item for item in signals if item["signal_type"] == "DATA_PENDING"],
    }

    summary = {
        "date": run_date,
        "strategy_version": cfg["strategy_version"],
        "schema_version": cfg.get("schema_version", SCHEMA_VERSION),
        "result_total": len(results),
        "vcp_eligible_total": len(eligible_rows),
        "signal_total": len(signals),
        "plan_total": len(signals),
        "stock_total": len({item["code"] for item in signals}),
        "accumulation_total": len(by_type["ACCUMULATION"]),
        "breakout_total": len(by_type["BREAKOUT"]),
        "retest_total": len(by_type["RETEST"]),
        "pending_data_total": len(by_type["DATA_PENDING"]),
        "excluded_total": len(excluded),
        "adjustment_warnings": [
            {"code": code, "reason": msg} for code, msg in sorted(adjustment_errors.items())
        ],
        "llm": {
            "status": "skipped",
            "reason": "disabled",
            "requested": 0,
            "returned": 0,
        },
    }

    payload = {
        "meta": {
            "date": run_date,
            "date_yy": date_yy,
            "schema": cfg.get("schema_version", SCHEMA_VERSION),
            "strategy_version": cfg["strategy_version"],
            "quant_strategy_version": (quant_payload.get("meta") or {}).get("strategy_version", ""),
            "generated_at": datetime.now().isoformat(timespec="seconds"),
        },
        "summary": summary,
        "signals": signals,
        "plans": signals,
        "sections": {
            "by_type": by_type,
        },
        "excluded": excluded[:100],
    }

    if pt:
        pt.step_done(
            "signal_plan",
            summary=f"蓄力{summary['accumulation_total']} / 突破{summary['breakout_total']} / 回踩{summary['retest_total']}",
        )
    return payload


def write_json_plan(date_yy: str, payload: dict) -> Path:
    PLAN_DIR.mkdir(parents=True, exist_ok=True)
    path = PLAN_DIR / f"signal_plan_{date_yy}.json"
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    return path


def signal_table(rows: list[dict], signal_type: str, limit: int | None = None) -> list[str]:
    if limit is not None:
        rows = rows[:limit]
    if signal_type == "DATA_PENDING":
        lines = [
            "| 代码 | 名称 | 结构分 | 现价 | 状态 | Pivot | 失效位 | 待确认原因 |",
            "|---|---|---:|---:|---|---:|---:|---|",
        ]
        for r in rows:
            lines.append(
                f"| {r['code']} | {r['name']} | {fmt_price(r.get('structure_score'))} | "
                f"{fmt_price(r.get('close'))} | {r.get('signal_label') or '数据待确认'} | "
                f"{fmt_price(r.get('structure_pivot'))} | {fmt_price(r.get('structure_invalid_price'))} | "
                f"{r.get('data_incomplete_reason') or '日线覆盖不足'} |"
            )
        return lines

    if signal_type == "BREAKOUT":
        lines = [
            "| 代码 | 名称 | 结构分 | 现价 | Pivot | 最高收盘 | 滚动回踩参考 | 失效位 | 说明 |",
            "|---|---|---:|---:|---:|---:|---|---:|---|",
        ]
        for r in rows:
            tag = "（封板缩量豁免）" if r.get("limit_up_exempt") else ""
            lines.append(
                f"| {r['code']} | {r['name']} | {fmt_price(r.get('structure_score'))} | "
                f"{fmt_price(r.get('close'))} | {fmt_price(r.get('structure_pivot'))} | {fmt_price(r.get('breakout_peak_close') or r.get('breakout_peak'))} | "
                f"{fmt_price_range(r.get('window_low'), r.get('window_high'))} | {fmt_price(r.get('structure_invalid_price'))} | "
                f"连续突破第{r.get('window_days', 1)}日{tag} |"
            )
        return lines

    lines = [
        "| 代码 | 名称 | 结构分 | 现价 | 窗口区间 | 持续 | Pivot | 失效位 | 量能 | 波动收窄 |",
        "|---|---|---:|---:|---|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        vol_txt = (
            fmt_pct(r["retest_volume_ratio"] * 100, 0)
            if signal_type == "RETEST" and r.get("retest_volume_ratio") is not None
            else fmt_ratio(r.get("volume_dry_up"))
        )
        lines.append(
            f"| {r['code']} | {r['name']} | {fmt_price(r.get('structure_score'))} | "
            f"{fmt_price(r.get('close'))} | {fmt_price_range(r.get('window_low'), r.get('window_high'))} | "
            f"{r.get('window_days', 1)}日 | {fmt_price(r.get('structure_pivot'))} | {fmt_price(r.get('structure_invalid_price'))} | "
            f"{vol_txt} | {fmt_ratio(r.get('volatility_contraction_ratio'))} |"
        )
    return lines


def build_markdown(payload: dict) -> str:
    summary = payload["summary"]
    by_type = payload["sections"]["by_type"]
    limit = int(CONFIG["reporting"].get("main_limit", 40))
    lines = [
        f"# 信号与窗口追踪 {summary['date']}",
        "",
        f"- 策略版本：{summary['strategy_version']}",
        f"- 输入 Quant：{summary['result_total']} 只（有效 VCP {summary['vcp_eligible_total']} 只）",
        f"- 信号总数：{summary['signal_total']} 只（蓄力窗口 {summary['accumulation_total']} / 突破中 {summary['breakout_total']} / 回踩窗口 {summary['retest_total']}"
        + (f" / 待核验 {summary['pending_data_total']}" if summary.get("pending_data_total") else "")
        + "）",
        "",
        "> 固定双结构锚点（结构失效位、Pivot）绑定在整轮有效 VCP 上；列表按 V10 结构分降序排列，仅输出客观量价波动事实，不设主观信号分或买点结论。",
    ]
    titles = [
        ("ACCUMULATION", "蓄力窗口（突破前收紧）"),
        ("BREAKOUT", "突破中（单日及连续突破）"),
        ("RETEST", "回踩窗口（突破后承接）"),
    ]
    if by_type.get("DATA_PENDING"):
        titles.append(("DATA_PENDING", "数据待确认线索（仅固定双锚点）"))
    for sig_type, title in titles:
        lines.extend(["", f"## {title}", ""])
        rows = by_type.get(sig_type, [])
        if rows:
            lines.extend(signal_table(rows, sig_type, limit))
        else:
            lines.append("当前无处于该状态的标的。")
    return "\n".join(lines) + "\n"


def write_markdown_plan(date_yy: str, markdown: str) -> Path:
    PLAN_DIR.mkdir(parents=True, exist_ok=True)
    path = PLAN_DIR / f"signal_plan_{date_yy}.md"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(markdown)
    return path


def main():
    _load_dotenv()
    parser = argparse.ArgumentParser(description="Model 4 Signal & Window Tracker")
    parser.add_argument("--date", help="运行日期，支持 YYMMDD 或 YYYY-MM-DD；默认取最新 quant run")
    parser.add_argument("--no-llm", action="store_true", help="兼容参数（LLM 备注当前停用）")
    parser.add_argument("--progress-file", default=None, help="进度文件路径（供 daily.py 流水线使用）")
    args = parser.parse_args()

    try:
        date_yy = normalize_date_arg(args.date)
        with connect_strategy_db() as strategy_conn:
            dates = strategy_document_dates(strategy_conn, "quant")
            if not dates:
                raise FileNotFoundError("策略库中没有 Quant 日快照")
            trade_date = datetime.strptime(date_yy, "%y%m%d").date().isoformat() if date_yy else dates[-1]
            quant_payload = require_quant_document(strategy_conn, trade_date)
        date_yy = trade_date.replace("-", "")[2:]
    except (FileNotFoundError, ValueError) as exc:
        print(f"错误: {exc}")
        sys.exit(1)

    payload = build_signal_plan(quant_payload, date_yy, progress_file=args.progress_file)
    with connect_strategy_db() as strategy_conn:
        save_signal_plan(strategy_conn, payload, f"signal_plan/signal_plan_{date_yy}.json")
        payload = load_strategy_document(strategy_conn, "signal_plan", payload["meta"]["date"])
    json_path = write_json_plan(date_yy, payload)
    md_path = write_markdown_plan(date_yy, build_markdown(payload))

    print("=" * 70)
    print("Model 4 Signal & Window Tracker")
    print("=" * 70)
    print(f"Quant 策略库日期: {trade_date}")
    print(f"json: {json_path}")
    print(f"markdown: {md_path}")
    print(f"summary: {payload['summary']}")


if __name__ == "__main__":
    main()
