#!/usr/bin/env python3
"""
Deterministic read-only analytics shared by daily AI reports (lightweight pulse)
and on-demand weekly review packages (D2-D6).

Reads only local authoritative SQLite databases:
  - cache/market_data/market_data.sqlite
  - cache/market_regime/market_regime.sqlite
  - cache/strategy/strategy_data.sqlite
Never calls external APIs, never mutates strategy/market state.
"""

from __future__ import annotations

from collections import Counter, defaultdict
import json
from pathlib import Path
import sqlite3
from statistics import median
from typing import Any


def _safe_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _round_opt(val: float | None, digits: int = 3) -> float | None:
    return round(val, digits) if val is not None else None


def get_trading_dates_up_to(
    date_iso: str,
    market_data_db: Path | None = None,
    market_regime_db: Path | None = None,
    limit: int = 90,
) -> list[str]:
    """Return chronological trading dates <= date_iso (most recent `limit` dates)."""
    if market_regime_db and market_regime_db.exists():
        try:
            conn = sqlite3.connect(str(market_regime_db))
            rows = conn.execute(
                """
                SELECT DISTINCT trade_date
                FROM sector_daily_metrics
                WHERE block_kind = 'industry_sw_l1' AND trade_date <= ?
                ORDER BY trade_date DESC
                LIMIT ?
                """,
                (date_iso, int(limit)),
            ).fetchall()
            conn.close()
            if rows:
                return [str(r[0]) for r in reversed(rows)]
        except sqlite3.Error:
            pass
    if market_data_db and market_data_db.exists():
        try:
            conn = sqlite3.connect(str(market_data_db))
            rows = conn.execute(
                """
                SELECT DISTINCT trade_date
                FROM daily_bars
                WHERE code = 'IDX:000001' AND trade_date <= ?
                ORDER BY trade_date DESC
                LIMIT ?
                """,
                (date_iso, int(limit)),
            ).fetchall()
            if not rows:
                rows = conn.execute(
                    """
                    SELECT DISTINCT trade_date
                    FROM daily_bars
                    WHERE trade_date <= ?
                    ORDER BY trade_date DESC
                    LIMIT ?
                    """,
                    (date_iso, int(limit)),
                ).fetchall()
            conn.close()
            if rows:
                return [str(r[0]) for r in reversed(rows)]
        except sqlite3.Error:
            pass
    return []


def load_sw_industry_map(
    date_iso: str,
    market_data_db: Path | None = None,
) -> dict[str, dict[str, str | None]]:
    """Map stock code -> Shenwan L1/L2 codes & names on latest snapshot <= date_iso."""
    if not market_data_db or not market_data_db.exists():
        return {}
    try:
        conn = sqlite3.connect(str(market_data_db))
        snap_row = conn.execute(
            "SELECT MAX(snapshot_date) FROM stock_industries WHERE snapshot_date <= ?",
            (date_iso,),
        ).fetchone()
        if not snap_row or not snap_row[0]:
            conn.close()
            return {}
        snap_date = str(snap_row[0])
        def_row = conn.execute(
            "SELECT MAX(snapshot_date) FROM industry_definitions WHERE industry_system='sw' AND snapshot_date <= ?",
            (date_iso,),
        ).fetchone()
        def_snap = str(def_row[0]) if def_row and def_row[0] else snap_date
        sw_names = {
            str(code): str(name)
            for code, name in conn.execute(
                """
                SELECT industry_code, industry_name
                FROM industry_definitions
                WHERE industry_system='sw' AND snapshot_date=?
                """,
                (def_snap,),
            ).fetchall()
            if code and name
        }
        result: dict[str, dict[str, str | None]] = {}
        for code, sw_code in conn.execute(
            "SELECT code, sw_industry_code FROM stock_industries WHERE snapshot_date=?",
            (snap_date,),
        ).fetchall():
            if not code or not sw_code:
                continue
            code_s = str(code).strip()
            sw_s = str(sw_code).strip()
            l1 = sw_s[:3] if len(sw_s) >= 3 else None
            l2 = sw_s[:5] if len(sw_s) >= 5 else None
            result[code_s] = {
                "sw_l1_code": l1,
                "sw_l1_name": sw_names.get(l1) if l1 else None,
                "sw_l2_code": l2,
                "sw_l2_name": sw_names.get(l2) if l2 else None,
            }
        conn.close()
        return result
    except sqlite3.Error:
        return {}


def _load_strategy_doc(
    conn: sqlite3.Connection,
    module: str,
    trade_date: str,
) -> tuple[str | None, dict | None]:
    try:
        row = conn.execute(
            """
            SELECT d.strategy_version, d.payload_json
            FROM current_documents c
            JOIN strategy_documents d ON c.document_id = d.document_id
            WHERE c.module = ? AND c.trade_date = ?
            """,
            (module, trade_date),
        ).fetchone()
    except sqlite3.Error:
        return None, None
    if not row or not row[1]:
        return None, None
    try:
        return str(row[0] or ""), json.loads(row[1])
    except json.JSONDecodeError:
        return None, None


# ---------------------------------------------------------------------------
# D5: Sector 20d strength roll-in / roll-out attribution
# ---------------------------------------------------------------------------

def compute_sector_roll_attribution(
    date_iso: str,
    market_regime_db: Path | None = None,
    block_kinds: tuple[str, ...] = ("industry_sw_l1", "industry_sw_l2"),
) -> dict[str, Any]:
    """
    Compare current 5d return/RS5 against the 5d window rolling out of the 20d
    calculation (20 trading days prior) and rank_20 change over the last 5 days.
    """
    if not market_regime_db or not market_regime_db.exists():
        return {}
    try:
        conn = sqlite3.connect(str(market_regime_db))
        dates_desc = [
            str(r[0])
            for r in conn.execute(
                """
                SELECT DISTINCT trade_date
                FROM sector_daily_metrics
                WHERE block_kind = 'industry_sw_l1' AND trade_date <= ?
                ORDER BY trade_date DESC
                LIMIT 25
                """,
                (date_iso,),
            ).fetchall()
        ]
        if not dates_desc or dates_desc[0] != date_iso:
            conn.close()
            return {}
        prev_5d_date = dates_desc[5] if len(dates_desc) > 5 else None
        roll_out_date = dates_desc[20] if len(dates_desc) > 20 else None

        by_kind: dict[str, dict[str, dict[str, Any]]] = {}
        for kind in block_kinds:
            cur_rows = conn.execute(
                """
                SELECT block_name, rank_20, return_5, relative_strength_5,
                       return_20, relative_strength_20, member_count,
                       above_ma20_ratio, advance_ratio, advance_ratio_5,
                       sector_phase, sector_health
                FROM sector_daily_metrics
                WHERE block_kind = ? AND trade_date = ?
                """,
                (kind, date_iso),
            ).fetchall()
            prev_map: dict[str, dict[str, Any]] = {}
            if prev_5d_date:
                for r in conn.execute(
                    """
                    SELECT block_name, rank_20, return_5, relative_strength_5
                    FROM sector_daily_metrics
                    WHERE block_kind = ? AND trade_date = ?
                    """,
                    (kind, prev_5d_date),
                ).fetchall():
                    prev_map[str(r[0])] = {
                        "rank_20": int(r[1]) if r[1] is not None else None,
                        "return_5": _safe_float(r[2]),
                        "rs_5": _safe_float(r[3]),
                    }
            roll_map: dict[str, dict[str, Any]] = {}
            if roll_out_date:
                for r in conn.execute(
                    """
                    SELECT block_name, rank_20, return_5, relative_strength_5
                    FROM sector_daily_metrics
                    WHERE block_kind = ? AND trade_date = ?
                    """,
                    (kind, roll_out_date),
                ).fetchall():
                    roll_map[str(r[0])] = {
                        "rank_20": int(r[1]) if r[1] is not None else None,
                        "return_5": _safe_float(r[2]),
                        "rs_5": _safe_float(r[3]),
                    }
            kind_result: dict[str, dict[str, Any]] = {}
            for r in cur_rows:
                name = str(r[0])
                rank_cur = int(r[1]) if r[1] is not None else None
                prev = prev_map.get(name) or {}
                roll = roll_map.get(name) or {}
                rank_prev = prev.get("rank_20")
                rank_delta = (rank_prev - rank_cur) if (rank_prev is not None and rank_cur is not None) else None
                kind_result[name] = {
                    "block_name": name,
                    "rank_20": rank_cur,
                    "rank_20_prev_5d": rank_prev,
                    "rank_20_improve_5d": rank_delta,
                    "return_5": _safe_float(r[2]),
                    "rs_5": _safe_float(r[3]),
                    "return_20": _safe_float(r[4]),
                    "rs_20": _safe_float(r[5]),
                    "roll_out_date": roll_out_date,
                    "roll_out_return_5": roll.get("return_5"),
                    "roll_out_rs_5": roll.get("rs_5"),
                    "member_count": int(r[6]) if r[6] is not None else None,
                    "above_ma20_ratio": _safe_float(r[7]),
                    "up_breadth": _safe_float(r[8]),
                    "up_breadth_5": _safe_float(r[9]),
                    "sector_phase": r[10],
                    "sector_health": r[11],
                }
            by_kind[kind] = kind_result
        conn.close()
        return {
            "as_of": date_iso,
            "prev_5d_date": prev_5d_date,
            "roll_out_date": roll_out_date,
            "by_kind": by_kind,
            "methodology_note": "中位数不可直接相加，近5日与滚出5日对比为近似归因；精确归因需固定成分逐股重算。",
        }
    except sqlite3.Error:
        return {}


# ---------------------------------------------------------------------------
# D2: Breakout event ecosystem & forward T+1/T+3/T+5/T+10 tracking
# ---------------------------------------------------------------------------

def _load_all_a_median_return_between(
    mconn: sqlite3.Connection,
    start_date: str,
    end_date: str,
    cache: dict[tuple[str, str], float | None],
) -> float | None:
    key = (start_date, end_date)
    if key in cache:
        return cache[key]
    rows = mconn.execute(
        """
        SELECT a.close, b.close
        FROM daily_bars a
        JOIN daily_bars b ON a.code = b.code
        WHERE a.trade_date = ? AND b.trade_date = ?
          AND a.code NOT LIKE 'IDX:%'
          AND a.close > 0 AND b.close > 0
        """,
        (start_date, end_date),
    ).fetchall()
    if not rows:
        cache[key] = None
        return None
    rets = [(float(c1) / float(c0) - 1.0) * 100.0 for c0, c1 in rows]
    val = round(float(median(rets)), 3)
    cache[key] = val
    return val


def compute_breakout_ecosystem(
    end_date: str,
    strategy_db: Path | None = None,
    market_data_db: Path | None = None,
    market_regime_db: Path | None = None,
    lookback_days: int = 10,
    start_date: str | None = None,
    horizons: tuple[int, ...] = (1, 3, 5),
) -> dict[str, Any]:
    """
    Track breakout events defined as:
      signal_type == 'BREAKOUT' AND breakout_date == signal_date
    (includes re-breakouts, repeatable across dates, observed from signal-day
    close, unadjusted for fees/slippage, version-tagged).
    """
    if not strategy_db or not strategy_db.exists() or not market_data_db or not market_data_db.exists():
        return {}
    trade_dates = get_trading_dates_up_to(
        end_date,
        market_data_db=market_data_db,
        market_regime_db=market_regime_db,
        limit=max(lookback_days + 25, 60),
    )
    if not trade_dates or trade_dates[-1] != end_date:
        return {}

    date_to_idx = {d: i for i, d in enumerate(trade_dates)}
    end_idx = date_to_idx[end_date]
    if start_date is not None:
        window_dates = [d for d in trade_dates if start_date <= d <= end_date]
    else:
        window_dates = trade_dates[max(0, len(trade_dates) - lookback_days):]
    if not window_dates:
        return {}

    try:
        sconn = sqlite3.connect(str(strategy_db))
        mconn = sqlite3.connect(str(market_data_db))
    except sqlite3.Error:
        return {}

    try:
        events: list[dict[str, Any]] = []
        versions_seen: set[str] = set()
        today_sig_by_code: dict[str, dict[str, Any]] = {}
        prev_sig_by_code: dict[str, dict[str, Any]] = {}
        prev_trade_date = trade_dates[end_idx - 1] if end_idx > 0 else None

        for d in window_dates:
            ver, doc = _load_strategy_doc(sconn, "signal_plan", d)
            if not doc:
                continue
            sigs = doc.get("signals") or []
            if d == end_date:
                today_sig_by_code = {str(s.get("code")): s for s in sigs if isinstance(s, dict) and s.get("code")}
            if prev_trade_date and d == prev_trade_date:
                prev_sig_by_code = {str(s.get("code")): s for s in sigs if isinstance(s, dict) and s.get("code")}
            for s in sigs:
                if not isinstance(s, dict):
                    continue
                if str(s.get("signal_type") or "").upper() == "BREAKOUT" and str(s.get("breakout_date") or "") == d:
                    eff_ver = str(s.get("strategy_version") or ver or "unknown")
                    versions_seen.add(eff_ver)
                    events.append({
                        "code": str(s.get("code") or ""),
                        "name": str(s.get("name") or ""),
                        "event_date": d,
                        "strategy_version": eff_ver,
                        "entry_close": _safe_float(s.get("close")),
                        "pivot": _safe_float(s.get("structure_pivot") or s.get("pivot_price")),
                        "invalid_price": _safe_float(s.get("structure_invalid_price")),
                        "structure_anchor": s.get("structure_anchor"),
                        "sector_name": s.get("sector_name"),
                    })

        # Ensure prev_trade_date loaded even if window_dates had length 1
        if prev_trade_date and not prev_sig_by_code and prev_trade_date not in window_dates:
            _, pdoc = _load_strategy_doc(sconn, "signal_plan", prev_trade_date)
            if pdoc:
                prev_sig_by_code = {
                    str(s.get("code")): s for s in (pdoc.get("signals") or []) if isinstance(s, dict) and s.get("code")
                }

        # Today's breakout state transitions
        new_breakouts_today = sum(
            1 for s in today_sig_by_code.values()
            if str(s.get("signal_type") or "").upper() == "BREAKOUT" and str(s.get("breakout_date") or "") == end_date
        )
        continuing_breakouts = sum(
            1 for s in today_sig_by_code.values()
            if str(s.get("signal_type") or "").upper() == "BREAKOUT"
            and s.get("breakout_date") and str(s.get("breakout_date")) < end_date
        )
        breakout_to_retest = 0
        fell_below_pivot = 0
        tracked_brk_codes = {
            c for c, s in prev_sig_by_code.items()
            if str(s.get("signal_type") or "").upper() == "BREAKOUT"
        }
        for c in tracked_brk_codes:
            ts = today_sig_by_code.get(c)
            if ts and str(ts.get("signal_type") or "").upper() == "RETEST":
                breakout_to_retest += 1
        # Check fell_below_pivot among today's BREAKOUT/RETEST or prior-day BREAKOUT
        pivot_check_codes: dict[str, float] = {}
        for c, s in list(prev_sig_by_code.items()) + list(today_sig_by_code.items()):
            if str(s.get("signal_type") or "").upper() in ("BREAKOUT", "RETEST"):
                pv = _safe_float(s.get("structure_pivot") or s.get("pivot_price"))
                if pv is not None:
                    pivot_check_codes[c] = pv
        if pivot_check_codes:
            placeholders = ",".join("?" for _ in pivot_check_codes)
            close_map = {
                str(r[0]): float(r[1])
                for r in mconn.execute(
                    f"SELECT code, close FROM daily_bars WHERE trade_date = ? AND code IN ({placeholders})",
                    (end_date, *pivot_check_codes.keys()),
                ).fetchall()
                if r[1] is not None
            }
            for c, pv in pivot_check_codes.items():
                cl = close_map.get(c)
                if cl is not None and cl < pv:
                    fell_below_pivot += 1

        # Load daily bars & corporate actions for all event codes across [window_dates[0], end_date]
        ev_codes = sorted({e["code"] for e in events if e["code"]})
        bars_by_code: dict[str, dict[str, tuple[float, float]]] = defaultdict(dict)
        ex_dates_by_code: dict[str, set[str]] = defaultdict(set)
        if ev_codes:
            placeholders = ",".join("?" for _ in ev_codes)
            for code, tdate, low, close in mconn.execute(
                f"""
                SELECT code, trade_date, low, close
                FROM daily_bars
                WHERE code IN ({placeholders})
                  AND trade_date >= ? AND trade_date <= ?
                """,
                (*ev_codes, window_dates[0], end_date),
            ).fetchall():
                if close is not None:
                    bars_by_code[str(code)][str(tdate)] = (
                        float(low) if low is not None else float(close),
                        float(close),
                    )
            try:
                for code, ex_d in mconn.execute(
                    f"""
                    SELECT code, ex_date
                    FROM corporate_actions
                    WHERE code IN ({placeholders})
                      AND ex_date > ? AND ex_date <= ?
                    """,
                    (*ev_codes, window_dates[0], end_date),
                ).fetchall():
                    if ex_d:
                        ex_dates_by_code[str(code)].add(str(ex_d))
            except sqlite3.Error:
                pass

        mkt_ret_cache: dict[tuple[str, str], float | None] = {}
        event_details: list[dict[str, Any]] = []
        for ev in events:
            code = ev["code"]
            ed = ev["event_date"]
            e_idx = date_to_idx.get(ed)
            code_bars = bars_by_code.get(code) or {}
            entry_close = ev["entry_close"]
            if entry_close is None and ed in code_bars:
                entry_close = code_bars[ed][1]
            pivot = ev["pivot"]
            crossed_ex = any(ed < ex_d <= end_date for ex_d in ex_dates_by_code.get(code, set()))
            horizon_results: dict[int, dict[str, Any]] = {}
            for h in horizons:
                if e_idx is None or e_idx + h > end_idx or not entry_close or entry_close <= 0:
                    horizon_results[h] = {"status": "pending"}
                    continue
                target_d = trade_dates[e_idx + h]
                t_bar = code_bars.get(target_d)
                if not t_bar:
                    horizon_results[h] = {"status": "missing_bar", "target_date": target_d}
                    continue
                t_close = t_bar[1]
                ret_pct = (t_close / entry_close - 1.0) * 100.0
                mkt_ret = _load_all_a_median_return_between(mconn, ed, target_d, mkt_ret_cache)
                excess_pct = (ret_pct - mkt_ret) if mkt_ret is not None else None
                held_pivot = (t_close >= pivot) if pivot is not None else None
                # Max drawdown from entry_close across T+1..T+h lows
                lows = [
                    code_bars[trade_dates[k]][0]
                    for k in range(e_idx + 1, e_idx + h + 1)
                    if trade_dates[k] in code_bars
                ]
                min_low = min(lows) if lows else t_close
                max_dd_pct = min(0.0, (min_low / entry_close - 1.0) * 100.0)
                horizon_results[h] = {
                    "status": "matured",
                    "target_date": target_d,
                    "close": round(t_close, 3),
                    "return_pct": round(ret_pct, 2),
                    "excess_pct": round(excess_pct, 2) if excess_pct is not None else None,
                    "held_pivot": held_pivot,
                    "max_drawdown_pct": round(max_dd_pct, 2),
                }
            # Also track latest status as of end_date
            latest_bar = code_bars.get(end_date)
            latest_ret = (
                round((latest_bar[1] / entry_close - 1.0) * 100.0, 2)
                if (latest_bar and entry_close and entry_close > 0)
                else None
            )
            latest_held = (
                (latest_bar[1] >= pivot)
                if (latest_bar and pivot is not None)
                else None
            )
            event_details.append({
                **ev,
                "entry_close": entry_close,
                "crossed_ex_date": crossed_ex,
                "latest_return_pct": latest_ret,
                "latest_held_pivot": latest_held,
                "horizons": horizon_results,
            })

        horizon_summary: dict[str, dict[str, Any]] = {}
        for h in horizons:
            matured = [
                (ev, ev["horizons"][h])
                for ev in event_details
                if ev["horizons"].get(h, {}).get("status") == "matured"
            ]
            pending = sum(
                1 for ev in event_details
                if ev["horizons"].get(h, {}).get("status") == "pending"
            )
            rets = [m[1]["return_pct"] for m in matured]
            excesses = [m[1]["excess_pct"] for m in matured if m[1].get("excess_pct") is not None]
            dds = [m[1]["max_drawdown_pct"] for m in matured if m[1].get("max_drawdown_pct") is not None]
            pos_cnt = sum(1 for r in rets if r > 0)
            pivot_known = [m[1]["held_pivot"] for m in matured if m[1].get("held_pivot") is not None]
            hold_cnt = sum(1 for ok in pivot_known if ok)
            worst = None
            if matured:
                w_ev, w_res = min(matured, key=lambda pair: pair[1]["return_pct"])
                worst = {
                    "code": w_ev["code"],
                    "name": w_ev["name"],
                    "event_date": w_ev["event_date"],
                    "return_pct": w_res["return_pct"],
                    "held_pivot": w_res.get("held_pivot"),
                }
            horizon_summary[f"T+{h}"] = {
                "matured_count": len(matured),
                "pending_count": pending,
                "positive_count": pos_cnt,
                "hold_pivot_count": hold_cnt,
                "pivot_known_count": len(pivot_known),
                "median_return_pct": round(float(median(rets)), 2) if rets else None,
                "median_excess_pct": round(float(median(excesses)), 2) if excesses else None,
                "median_max_drawdown_pct": round(float(median(dds)), 2) if dds else None,
                "worst_sample": worst,
            }

        return {
            "window_start": window_dates[0],
            "window_end": end_date,
            "event_count": len(event_details),
            "strategy_versions": sorted(versions_seen),
            "ex_date_crossed_count": sum(1 for e in event_details if e["crossed_ex_date"]),
            "today_counts": {
                "new_breakouts": new_breakouts_today,
                "continuing_breakouts": continuing_breakouts,
                "breakout_to_retest": breakout_to_retest,
                "fell_below_pivot": fell_below_pivot,
            },
            "horizons": horizon_summary,
            "events": event_details,
        }
    finally:
        sconn.close()
        mconn.close()


# ---------------------------------------------------------------------------
# D3: VCP lifecycle migration (daily 1d delta & weekly fixed-sample matrix)
# ---------------------------------------------------------------------------

def _extract_bloom_display_pool(doc: dict) -> dict[str, dict[str, Any]]:
    secs = doc.get("sections") or {}
    pool: dict[str, dict[str, Any]] = {}
    for role, key in (("ACTIVE", "active"), ("POST_BREAKOUT", "post_breakout")):
        for item in secs.get(key) or []:
            if not isinstance(item, dict) or not item.get("code"):
                continue
            code = str(item["code"])
            stage = "POST_BREAKOUT" if role == "POST_BREAKOUT" else str(item.get("model2_stage") or item.get("bloom_status") or "UNKNOWN")
            pool[code] = {
                "code": code,
                "name": str(item.get("name") or ""),
                "pool_role": role,
                "bloom_status": str(item.get("bloom_status") or "UNKNOWN"),
                "model2_stage": str(item.get("model2_stage") or "UNKNOWN"),
                "lifecycle_bucket": stage,
                "event_type": item.get("event_type"),
                "days_tracked": item.get("days_tracked"),
                "structure_anchor": item.get("structure_anchor") or item.get("best_date"),
            }
    return pool


def _extract_bloom_exit_buckets(doc: dict) -> dict[str, str]:
    secs = doc.get("sections") or {}
    reasons: dict[str, str] = {}
    for label, key in (
        ("RISK_BLOCKED", "risk_blocked"),
        ("COOLDOWN", "cooldown"),
        ("DATA_ISSUE", "data_issues"),
        ("EXIT", "exits"),
    ):
        for item in secs.get(key) or []:
            if isinstance(item, dict) and item.get("code"):
                code = str(item["code"])
                if code not in reasons:
                    reasons[code] = label
    return reasons


def compute_vcp_lifecycle_migration(
    start_date: str,
    end_date: str,
    strategy_db: Path | None = None,
    market_data_db: Path | None = None,
    market_regime_db: Path | None = None,
) -> dict[str, Any]:
    """Compare Bloom display pool (active + post_breakout) between start_date and end_date."""
    if not strategy_db or not strategy_db.exists():
        return {}
    try:
        sconn = sqlite3.connect(str(strategy_db))
    except sqlite3.Error:
        return {}
    try:
        _, doc_start = _load_strategy_doc(sconn, "bloom", start_date)
        _, doc_end = _load_strategy_doc(sconn, "bloom", end_date)
        if not doc_start or not doc_end:
            return {}

        pool_start = _extract_bloom_display_pool(doc_start)
        pool_end = _extract_bloom_display_pool(doc_end)
        end_other = _extract_bloom_exit_buckets(doc_end)

        codes_start = set(pool_start)
        codes_end = set(pool_end)
        retained = codes_start & codes_end
        only_end = codes_end - codes_start
        only_start = codes_start - codes_end

        # Count Bloom NEW_ENTRY events strictly inside (start_date, end_date]
        trade_dates = get_trading_dates_up_to(
            end_date, market_data_db=market_data_db, market_regime_db=market_regime_db, limit=60
        )
        in_range = [d for d in trade_dates if start_date < d <= end_date] or [end_date]
        new_entry_event_count = 0
        new_entry_codes: set[str] = set()
        for d in in_range:
            _, d_doc = _load_strategy_doc(sconn, "bloom", d)
            if not d_doc:
                continue
            for item in (d_doc.get("sections") or {}).get("new_entries") or []:
                if isinstance(item, dict) and item.get("code"):
                    new_entry_event_count += 1
                    new_entry_codes.add(str(item["code"]))

        # Transition matrix on fixed start_date cohort
        matrix: dict[str, Counter] = defaultdict(Counter)
        early_to_forming = 0
        forming_to_mature = 0
        to_post_breakout = 0
        to_exit_or_cooldown = 0
        promoted_total = 0
        stage_rank = {
            "VCP_EARLY": 1,
            "VCP_FORMING": 2,
            "VCP_MATURE": 3,
            "VCP_TIGHT": 4,
            "POST_BREAKOUT": 5,
        }

        for code in codes_start:
            s_row = pool_start[code]
            s_bkt = s_row["lifecycle_bucket"]
            if code in pool_end:
                e_bkt = pool_end[code]["lifecycle_bucket"]
            else:
                e_bkt = end_other.get(code, "DROPPED")
            matrix[s_bkt][e_bkt] += 1
            if s_bkt == "VCP_EARLY" and e_bkt == "VCP_FORMING":
                early_to_forming += 1
            if s_bkt == "VCP_FORMING" and e_bkt in ("VCP_MATURE", "VCP_TIGHT"):
                forming_to_mature += 1
            if s_bkt != "POST_BREAKOUT" and e_bkt == "POST_BREAKOUT":
                to_post_breakout += 1
            if e_bkt in ("EXIT", "COOLDOWN", "RISK_BLOCKED", "DATA_ISSUE", "DROPPED"):
                to_exit_or_cooldown += 1
            if stage_rank.get(e_bkt, 0) > stage_rank.get(s_bkt, 0) and s_bkt in stage_rank:
                promoted_total += 1

        # Re-entry count: in only_end and NOT in new_entry_codes (returned from cooldown/exits)
        reentry_codes = [c for c in only_end if c not in new_entry_codes]

        # Average days tracked by end stage
        days_by_stage: dict[str, list[float]] = defaultdict(list)
        for row in pool_end.values():
            dt = _safe_float(row.get("days_tracked"))
            if dt is not None:
                days_by_stage[row["lifecycle_bucket"]].append(dt)
        avg_days = {
            st: round(sum(vals) / len(vals), 1)
            for st, vals in sorted(days_by_stage.items())
            if vals
        }

        start_early_forming = sum(
            1 for r in pool_start.values() if r["model2_stage"] in ("VCP_EARLY", "VCP_FORMING")
        )
        end_early_forming = sum(
            1 for r in pool_end.values() if r["model2_stage"] in ("VCP_EARLY", "VCP_FORMING")
        )

        return {
            "start_date": start_date,
            "end_date": end_date,
            "start_total": len(codes_start),
            "end_total": len(codes_end),
            "net_change": len(codes_end) - len(codes_start),
            "retained_count": len(retained),
            "only_end_count": len(only_end),
            "only_start_count": len(only_start),
            "bloom_new_entry_events": new_entry_event_count,
            "bloom_new_entry_unique_codes": len(new_entry_codes),
            "reentry_count": len(reentry_codes),
            "start_early_forming": start_early_forming,
            "end_early_forming": end_early_forming,
            "key_flows": {
                "early_to_forming": early_to_forming,
                "forming_to_mature_tight": forming_to_mature,
                "to_post_breakout": to_post_breakout,
                "to_exit_or_cooldown": to_exit_or_cooldown,
                "promoted_total": promoted_total,
            },
            "promotion_rate_pct": round(promoted_total / len(codes_start) * 100.0, 2) if codes_start else 0.0,
            "exit_rate_pct": round(to_exit_or_cooldown / len(codes_start) * 100.0, 2) if codes_start else 0.0,
            "matrix": {k: dict(v) for k, v in sorted(matrix.items())},
            "avg_days_tracked_by_stage": avg_days,
        }
    finally:
        sconn.close()


# ---------------------------------------------------------------------------
# D4: Industry structure density (Shenwan L1)
# ---------------------------------------------------------------------------

def compute_industry_structure_density(
    date_iso: str,
    vcp_items: list[dict[str, Any]],
    signal_items: list[dict[str, Any]],
    market_regime_db: Path | None = None,
    market_data_db: Path | None = None,
    all_a_valid_count: int | None = None,
    quant_scan_total: int | None = None,
) -> dict[str, Any]:
    """Compute Shenwan L1 VCP density = VCP display count / same-day industry valid members."""
    if not vcp_items:
        return {}
    sw_map = load_sw_industry_map(date_iso, market_data_db=market_data_db)

    member_counts: dict[str, int] = {}
    if market_regime_db and market_regime_db.exists():
        try:
            conn = sqlite3.connect(str(market_regime_db))
            for name, cnt in conn.execute(
                """
                SELECT block_name, member_count
                FROM sector_daily_metrics
                WHERE block_kind = 'industry_sw_l1' AND trade_date = ?
                """,
                (date_iso,),
            ).fetchall():
                if name and cnt is not None:
                    member_counts[str(name)] = int(cnt)
            conn.close()
        except sqlite3.Error:
            pass

    by_ind: dict[str, dict[str, int]] = defaultdict(
        lambda: {
            "vcp_count": 0,
            "mature_tight_count": 0,
            "signal_count": 0,
            "signal_eligible_count": 0,
        }
    )
    for item in vcp_items:
        code = str(item.get("code") or "").strip()
        l1 = item.get("sw_l1_name") or (sw_map.get(code) or {}).get("sw_l1_name") or "未分类"
        rec = by_ind[str(l1)]
        rec["vcp_count"] += 1
        if str(item.get("model2_stage") or "") in ("VCP_MATURE", "VCP_TIGHT"):
            rec["mature_tight_count"] += 1

    for sig in signal_items:
        code = str(sig.get("code") or "").strip()
        l1 = sig.get("sw_l1_name") or (sw_map.get(code) or {}).get("sw_l1_name") or "未分类"
        rec = by_ind[str(l1)]
        rec["signal_count"] += 1
        if sig.get("sector_eligible") is True:
            rec["signal_eligible_count"] += 1

    rows: list[dict[str, Any]] = []
    for ind_name, rec in by_ind.items():
        members = member_counts.get(ind_name)
        density = round(rec["vcp_count"] / members * 100.0, 2) if members and members > 0 else None
        mature_density = round(rec["mature_tight_count"] / members * 100.0, 2) if members and members > 0 else None
        rows.append({
            "sw_l1_name": ind_name,
            "vcp_count": rec["vcp_count"],
            "member_count": members,
            "vcp_density_pct": density,
            "mature_tight_count": rec["mature_tight_count"],
            "mature_density_pct": mature_density,
            "signal_count": rec["signal_count"],
            "signal_eligible_count": rec["signal_eligible_count"],
        })

    rows.sort(
        key=lambda r: (
            r["vcp_density_pct"] if r["vcp_density_pct"] is not None else -1.0,
            r["vcp_count"],
        ),
        reverse=True,
    )
    total_vcp = len(vcp_items)
    mkt_den = all_a_valid_count if (all_a_valid_count and all_a_valid_count > 0) else (sum(member_counts.values()) or None)
    mkt_density = round(total_vcp / mkt_den * 100.0, 2) if mkt_den else None
    return {
        "as_of": date_iso,
        "total_vcp": total_vcp,
        "all_a_valid_count": mkt_den,
        "market_vcp_density_pct": mkt_density,
        "quant_scan_total": quant_scan_total,
        "industries": rows,
        "note": "密度 = VCP展示池数 / 同日申万一级有效成员数，受上游筛选池与行业结构影响，不代表全市场无条件比例。",
    }


# ---------------------------------------------------------------------------
# D4 (weekly): Industry conversion efficiency & ex-top3 breadth
# ---------------------------------------------------------------------------

def compute_industry_weekly_conversion(
    start_date: str,
    end_date: str,
    strategy_db: Path | None = None,
    market_data_db: Path | None = None,
    market_regime_db: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """
    Compute per Shenwan L1 industry weekly conversion metrics between start_date
    and end_date:
      - accum_start_count & accum_to_breakout_count
      - post_breakout_start_count & post_breakout_survived_count
      - ex_top3_up_ratio_pct on end_date (excluding top 3 single-day gainers)
    """
    if not strategy_db or not strategy_db.exists() or not market_data_db or not market_data_db.exists():
        return {}
    sw_map = load_sw_industry_map(end_date, market_data_db=market_data_db)
    trade_dates = get_trading_dates_up_to(
        end_date, market_data_db=market_data_db, market_regime_db=market_regime_db, limit=30
    )
    in_week = [d for d in trade_dates if start_date <= d <= end_date]
    prev_day = trade_dates[trade_dates.index(end_date) - 1] if (end_date in trade_dates and trade_dates.index(end_date) > 0) else None

    try:
        sconn = sqlite3.connect(str(strategy_db))
        mconn = sqlite3.connect(str(market_data_db))
    except sqlite3.Error:
        return {}
    try:
        _, sig_start = _load_strategy_doc(sconn, "signal_plan", start_date)
        _, bloom_start = _load_strategy_doc(sconn, "bloom", start_date)
        _, bloom_end = _load_strategy_doc(sconn, "bloom", end_date)

        accum_start_codes: dict[str, set[str]] = defaultdict(set)
        if sig_start:
            for s in sig_start.get("signals") or []:
                if isinstance(s, dict) and str(s.get("signal_type") or "").upper() == "ACCUMULATION" and s.get("code"):
                    code = str(s["code"])
                    l1 = (sw_map.get(code) or {}).get("sw_l1_name") or "未分类"
                    accum_start_codes[str(l1)].add(code)

        # Collect all codes that broke out during (start_date, end_date]
        week_breakout_codes: set[str] = set()
        for d in in_week:
            if d <= start_date:
                continue
            _, d_sig = _load_strategy_doc(sconn, "signal_plan", d)
            if not d_sig:
                continue
            for s in d_sig.get("signals") or []:
                if (
                    isinstance(s, dict)
                    and str(s.get("signal_type") or "").upper() == "BREAKOUT"
                    and str(s.get("breakout_date") or "") == d
                    and s.get("code")
                ):
                    week_breakout_codes.add(str(s["code"]))

        # Post-breakout survival from bloom start_date -> end_date
        pb_start_by_l1: dict[str, set[str]] = defaultdict(set)
        pb_end_codes: set[str] = set()
        if bloom_start:
            for item in (bloom_start.get("sections") or {}).get("post_breakout") or []:
                if isinstance(item, dict) and item.get("code"):
                    code = str(item["code"])
                    l1 = (sw_map.get(code) or {}).get("sw_l1_name") or "未分类"
                    pb_start_by_l1[str(l1)].add(code)
        if bloom_end:
            for item in (bloom_end.get("sections") or {}).get("post_breakout") or []:
                if isinstance(item, dict) and item.get("code"):
                    pb_end_codes.add(str(item["code"]))

        # Ex-top3 breadth on end_date (1d return vs prev_day)
        ex_top3_breadth: dict[str, float | None] = {}
        if prev_day:
            ret_by_l1: dict[str, list[float]] = defaultdict(list)
            for code, c0, c1 in mconn.execute(
                """
                SELECT a.code, a.close, b.close
                FROM daily_bars a
                JOIN daily_bars b ON a.code = b.code
                WHERE a.trade_date = ? AND b.trade_date = ?
                  AND a.code NOT LIKE 'IDX:%' AND a.close > 0 AND b.close > 0
                """,
                (prev_day, end_date),
            ).fetchall():
                l1 = (sw_map.get(str(code)) or {}).get("sw_l1_name")
                if l1:
                    ret_by_l1[str(l1)].append((float(c1) / float(c0) - 1.0) * 100.0)
            for l1, rets in ret_by_l1.items():
                rets.sort(reverse=True)
                trimmed = rets[3:] if len(rets) > 3 else rets
                ex_top3_breadth[l1] = round(sum(1 for r in trimmed if r > 0) / len(trimmed) * 100.0, 1) if trimmed else None

        all_l1 = set(accum_start_codes) | set(pb_start_by_l1) | set(ex_top3_breadth)
        out: dict[str, dict[str, Any]] = {}
        for l1 in all_l1:
            acc_set = accum_start_codes.get(l1, set())
            acc_conv = len(acc_set & week_breakout_codes)
            pb_set = pb_start_by_l1.get(l1, set())
            pb_surv = len(pb_set & pb_end_codes)
            out[l1] = {
                "accum_start_count": len(acc_set),
                "accum_to_breakout_count": acc_conv,
                "post_breakout_start_count": len(pb_set),
                "post_breakout_survived_count": pb_surv,
                "ex_top3_up_ratio_pct": ex_top3_breadth.get(l1),
            }
        return out
    finally:
        sconn.close()
        mconn.close()


# ---------------------------------------------------------------------------
# D6: Event mainline retention & concept overlap analysis
# ---------------------------------------------------------------------------

def _load_block_member_codes(
    mconn: sqlite3.Connection,
    snapshot_date: str,
    block_kind: str,
    block_name: str,
) -> set[str]:
    snap_row = mconn.execute(
        """
        SELECT MAX(snapshot_date)
        FROM block_members
        WHERE block_kind = ? AND block_name = ? AND snapshot_date <= ?
        """,
        (block_kind, block_name, snapshot_date),
    ).fetchone()
    if not snap_row or not snap_row[0]:
        return set()
    rows = mconn.execute(
        """
        SELECT code
        FROM block_members
        WHERE snapshot_date = ? AND block_kind = ? AND block_name = ?
        """,
        (str(snap_row[0]), block_kind, block_name),
    ).fetchall()
    return {str(r[0]) for r in rows if r[0]}


def compute_event_mainline_retention(
    end_date: str,
    market_data_db: Path | None = None,
    market_regime_db: Path | None = None,
    market_context_dir: Path | None = None,
    lookback_days: int = 10,
    horizons: tuple[int, ...] = (1, 3, 5),
) -> dict[str, Any]:
    """
    Track fixed event-day daily_mainline cohorts across T+1/T+3/T+5:
    equal-weight member median return vs all-A, up ratio, core stock median
    return, and ex-core member performance.
    """
    if not market_data_db or not market_data_db.exists() or not market_context_dir or not market_context_dir.exists():
        return {}
    trade_dates = get_trading_dates_up_to(
        end_date, market_data_db=market_data_db, market_regime_db=market_regime_db, limit=max(lookback_days + 10, 30)
    )
    if not trade_dates or trade_dates[-1] != end_date:
        return {}
    date_to_idx = {d: i for i, d in enumerate(trade_dates)}
    end_idx = date_to_idx[end_date]
    window_dates = trade_dates[max(0, len(trade_dates) - lookback_days):]

    try:
        mconn = sqlite3.connect(str(market_data_db))
    except sqlite3.Error:
        return {}

    try:
        mkt_cache: dict[tuple[str, str], float | None] = {}
        records: list[dict[str, Any]] = []
        for d in window_dates:
            yy = d[2:4] + d[5:7] + d[8:10]
            ctx_path = market_context_dir / f"market_context_{yy}.json"
            if not ctx_path.exists():
                continue
            try:
                mc = json.loads(ctx_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            dm = mc.get("daily_mainline") or {}
            status = str(dm.get("status") or "unclear")
            name = str(dm.get("name") or "当日无清晰主线")
            blocks = [b for b in (dm.get("strong_blocks") or []) if isinstance(b, dict)]
            core_stocks = [
                str(s["code"]) for s in (dm.get("strong_stocks") or [])
                if isinstance(s, dict) and s.get("code")
            ]
            member_codes: set[str] = set()
            block_labels: list[str] = []
            for b in blocks:
                bt = str(b.get("block_type") or "")
                bn = str(b.get("block_name") or "")
                if bt and bn:
                    block_labels.append(bn)
                    member_codes |= _load_block_member_codes(mconn, d, bt, bn)
            if not member_codes:
                member_codes = set(core_stocks)
            ex_core_codes = member_codes - set(core_stocks)
            e_idx = date_to_idx[d]

            h_stats: dict[str, dict[str, Any]] = {}
            for h in horizons:
                h_key = f"T+{h}"
                if e_idx + h > end_idx or not member_codes:
                    h_stats[h_key] = {"status": "pending"}
                    continue
                target_d = trade_dates[e_idx + h]
                placeholders = ",".join("?" for _ in member_codes)
                code_rets: dict[str, float] = {}
                for code, c0, c1 in mconn.execute(
                    f"""
                    SELECT a.code, a.close, b.close
                    FROM daily_bars a
                    JOIN daily_bars b ON a.code = b.code
                    WHERE a.trade_date = ? AND b.trade_date = ?
                      AND a.code IN ({placeholders})
                      AND a.close > 0 AND b.close > 0
                    """,
                    (d, target_d, *member_codes),
                ).fetchall():
                    code_rets[str(code)] = (float(c1) / float(c0) - 1.0) * 100.0
                all_rets = list(code_rets.values())
                if not all_rets:
                    h_stats[h_key] = {"status": "missing"}
                    continue
                mkt_ret = _load_all_a_median_return_between(mconn, d, target_d, mkt_cache)
                med_ret = round(float(median(all_rets)), 2)
                excess = round(med_ret - mkt_ret, 2) if mkt_ret is not None else None
                up_pct = round(sum(1 for r in all_rets if r > 0) / len(all_rets) * 100.0, 1)
                core_rets = [code_rets[c] for c in core_stocks if c in code_rets]
                core_med = round(float(median(core_rets)), 2) if core_rets else None
                core_pos = f"{sum(1 for r in core_rets if r > 0)}/{len(core_rets)}" if core_rets else "-"
                ex_rets = [code_rets[c] for c in ex_core_codes if c in code_rets]
                ex_med = round(float(median(ex_rets)), 2) if ex_rets else None
                ex_up = round(sum(1 for r in ex_rets if r > 0) / len(ex_rets) * 100.0, 1) if ex_rets else None
                h_stats[h_key] = {
                    "status": "matured",
                    "target_date": target_d,
                    "sample_count": len(all_rets),
                    "median_return_pct": med_ret,
                    "excess_vs_all_a_pct": excess,
                    "up_ratio_pct": up_pct,
                    "core_median_return_pct": core_med,
                    "core_positive_ratio": core_pos,
                    "ex_core_median_return_pct": ex_med,
                    "ex_core_up_ratio_pct": ex_up,
                }
            records.append({
                "event_date": d,
                "status": status,
                "name": name,
                "blocks": block_labels[:6],
                "member_count": len(member_codes),
                "core_stock_count": len(core_stocks),
                "horizons": h_stats,
            })

        return {
            "window_start": window_dates[0],
            "window_end": end_date,
            "events": records,
            "note": "按事件日当日成分快照固定追踪，收益以事件日收盘起算，不含费用；未走完窗口标待观察。",
        }
    finally:
        mconn.close()


def compute_concept_overlap(
    date_iso: str,
    market_data_db: Path | None = None,
    market_context_dir: Path | None = None,
    top_n: int = 10,
) -> dict[str, Any]:
    """
    Analyze overlap among top-N strong concepts on date_iso (from market_context
    sector_rankings['gn'] and daily_mainline concept blocks):
      - pairwise member overlap & Jaccard ratio
      - top-3 representative stock duplication across concepts
      - merged unique strong stock count vs summed count
      - ex-shared-core concept median 1d return
    """
    if not market_data_db or not market_data_db.exists() or not market_context_dir or not market_context_dir.exists():
        return {}
    yy = date_iso[2:4] + date_iso[5:7] + date_iso[8:10]
    ctx_path = market_context_dir / f"market_context_{yy}.json"
    if not ctx_path.exists():
        return {}
    try:
        mc = json.loads(ctx_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}

    gn_rankings = ((mc.get("sector_rankings") or {}).get("gn")) or []
    leaders_raw = mc.get("sector_leaders") or {}
    leaders_nested = leaders_raw.get("gn") if isinstance(leaders_raw.get("gn"), dict) else {}
    dm_gn = [
        str(b.get("block_name"))
        for b in ((mc.get("daily_mainline") or {}).get("strong_blocks") or [])
        if isinstance(b, dict) and b.get("block_type") == "gn" and b.get("block_name")
    ]
    selected_names: list[str] = []
    for name in dm_gn:
        if name not in selected_names:
            selected_names.append(name)
    for row in gn_rankings:
        if isinstance(row, dict) and row.get("block_name"):
            nm = str(row["block_name"])
            if nm not in selected_names:
                selected_names.append(nm)
        if len(selected_names) >= top_n:
            break
    selected_names = selected_names[:top_n]
    if len(selected_names) < 2:
        return {}

    try:
        mconn = sqlite3.connect(str(market_data_db))
    except sqlite3.Error:
        return {}
    try:
        members_by_gn: dict[str, set[str]] = {}
        top3_by_gn: dict[str, set[str]] = {}
        for nm in selected_names:
            members_by_gn[nm] = _load_block_member_codes(mconn, date_iso, "gn", nm)
            reps = leaders_raw.get(f"gn:{nm}") or leaders_nested.get(nm) or []
            top3_by_gn[nm] = {
                str(r.get("code")) for r in reps[:3]
                if isinstance(r, dict) and r.get("code")
            }

        # Find stocks appearing in >= 2 selected concepts
        code_freq: Counter = Counter()
        for codes in members_by_gn.values():
            for c in codes:
                code_freq[c] += 1
        shared_codes = {c for c, cnt in code_freq.items() if cnt >= 2}

        # Pairwise overlaps
        pairs: list[dict[str, Any]] = []
        for i in range(len(selected_names)):
            for j in range(i + 1, len(selected_names)):
                a, b = selected_names[i], selected_names[j]
                sa, sb = members_by_gn[a], members_by_gn[b]
                if not sa or not sb:
                    continue
                inter = sa & sb
                union = sa | sb
                if not inter:
                    continue
                jaccard = round(len(inter) / len(union) * 100.0, 1)
                min_ov = round(len(inter) / min(len(sa), len(sb)) * 100.0, 1)
                shared_top3 = len(top3_by_gn[a] & top3_by_gn[b])
                pairs.append({
                    "concept_a": a,
                    "concept_b": b,
                    "overlap_members": len(inter),
                    "jaccard_pct": jaccard,
                    "min_overlap_pct": min_ov,
                    "shared_top3": shared_top3,
                })
        pairs.sort(key=lambda r: (r["min_overlap_pct"], r["jaccard_pct"], r["overlap_members"]), reverse=True)

        # Representative stock duplication & strong stock (>= 3% on date_iso) deduplication
        total_top3_slots = sum(len(s) for s in top3_by_gn.values())
        unique_top3 = set().union(*top3_by_gn.values()) if top3_by_gn else set()
        top3_dup_rate = (
            round((1.0 - len(unique_top3) / total_top3_slots) * 100.0, 1)
            if total_top3_slots > 0
            else 0.0
        )

        # 1d returns for union members to count independent strong stocks (ret >= +3%)
        all_union = set().union(*members_by_gn.values()) if members_by_gn else set()
        trade_dates = get_trading_dates_up_to(date_iso, market_data_db=market_data_db, limit=5)
        prev_d = trade_dates[-2] if len(trade_dates) >= 2 and trade_dates[-1] == date_iso else None
        ret_1d_map: dict[str, float] = {}
        if prev_d and all_union:
            placeholders = ",".join("?" for _ in all_union)
            for code, c0, c1 in mconn.execute(
                f"""
                SELECT a.code, a.close, b.close
                FROM daily_bars a
                JOIN daily_bars b ON a.code = b.code
                WHERE a.trade_date = ? AND b.trade_date = ?
                  AND a.code IN ({placeholders})
                  AND a.close > 0 AND b.close > 0
                """,
                (prev_d, date_iso, *all_union),
            ).fetchall():
                ret_1d_map[str(code)] = (float(c1) / float(c0) - 1.0) * 100.0

        summed_strong = 0
        unique_strong: set[str] = set()
        concept_ex_shared: list[dict[str, Any]] = []
        for nm in selected_names:
            mem = members_by_gn[nm]
            strong_in_gn = {c for c in mem if ret_1d_map.get(c, -999.0) >= 3.0}
            summed_strong += len(strong_in_gn)
            unique_strong |= strong_in_gn
            all_r = [ret_1d_map[c] for c in mem if c in ret_1d_map]
            ex_r = [ret_1d_map[c] for c in (mem - shared_codes) if c in ret_1d_map]
            concept_ex_shared.append({
                "concept": nm,
                "member_count": len(mem),
                "shared_member_count": len(mem & shared_codes),
                "median_ret_1d_pct": round(float(median(all_r)), 2) if all_r else None,
                "ex_shared_median_ret_1d_pct": round(float(median(ex_r)), 2) if ex_r else None,
            })

        return {
            "as_of": date_iso,
            "concept_count": len(selected_names),
            "concepts": selected_names,
            "union_member_count": len(all_union),
            "summed_member_count": sum(len(s) for s in members_by_gn.values()),
            "shared_member_count": len(shared_codes),
            "top3_total_slots": total_top3_slots,
            "top3_unique_count": len(unique_top3),
            "top3_duplication_rate_pct": top3_dup_rate,
            "strong_stock_summed_count": summed_strong,
            "strong_stock_unique_count": len(unique_strong),
            "top_pairs": pairs[:10],
            "concept_ex_shared": concept_ex_shared,
        }
    finally:
        mconn.close()
