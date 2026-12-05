#!/usr/bin/env python3
"""Unit tests for Model 4 Signal & Window Tracker (signal_window_v1)."""

import unittest
from pathlib import Path
import pandas as pd

from scripts.signal_plan import (
    build_markdown,
    build_signal_plan,
    compute_retest_window_bounds,
    evaluate_accumulation,
    evaluate_breakout_or_retest,
    fixed_structure_anchors,
    prepare_bars,
)


def make_bars(rows):
    """Build OHLCV DataFrame from tuples of (date, open, high, low, close, volume)."""
    df = pd.DataFrame(rows, columns=["date", "open", "high", "low", "close", "volume"])
    return prepare_bars(df)


def base_vcp_row(**overrides):
    row = {
        "code": "002262",
        "name": "恩华药业",
        "model2_include": True,
        "structure_type": "VCP",
        "structure_valid": True,
        "structure_stage": "VCP_TIGHT",
        "post_breakout_state": "PRE_BREAKOUT",
        "structure_score": 78.0,
        "structure_risk_score": 0.0,
        "structure_risk_flags": [],
        "structure_pivot": 23.65,
        "pivot_price": 23.65,
        "last_contraction_low": 21.98,
        "close": 22.80,
        "MA20": 22.40,
        "MA60": 21.50,
        "distance_ma20": 1.8,
        "volume": 60000.0,
        "vol_ma5": 65000.0,
        "vol_ma20": 95000.0,
        "vol_ratio": 0.63,
        "volume_dry_up": 0.68,
        "volume_pattern": "decreasing",
        "contraction_group": [
            {"start_date": "2026-10-08", "end_date": "2026-10-16", "high_price": 23.65, "low_price": 20.50, "end_close": 20.80, "close_pullback_pct": -8.5},
            {"start_date": "2026-10-26", "end_date": "2026-11-02", "high_price": 23.20, "low_price": 21.98, "end_close": 22.10, "close_pullback_pct": -4.2},
        ],
    }
    row.update(overrides)
    return row


def quiet_history_bars(n_base=16, last_bars=None):
    rows = []
    for i in range(n_base):
        day = f"2026-10-{i + 1:02d}"
        rows.append((day, 22.0, 22.6, 21.4, 22.1, 100000.0))
    for item in (last_bars or []):
        rows.append(item)
    return make_bars(rows)


class SignalWindowTests(unittest.TestCase):
    def test_fixed_anchors_stay_at_whole_structure_base_low(self):
        row = base_vcp_row()
        invalid, pivot = fixed_structure_anchors(row)
        self.assertEqual(invalid, 20.50)
        self.assertEqual(pivot, 23.65)
        # Adding a tighter 3rd contraction does NOT ratchet up structure_invalid_price
        row["contraction_group"].append(
            {"start_date": "2026-11-10", "end_date": "2026-11-14", "high_price": 23.50, "low_price": 22.60, "end_close": 22.70, "close_pullback_pct": -2.5}
        )
        row["last_contraction_low"] = 22.60
        invalid2, pivot2 = fixed_structure_anchors(row)
        self.assertEqual(invalid2, 20.50)
        self.assertEqual(pivot2, 23.65)

    def test_accumulation_window_opens_with_volatility_contraction(self):
        bars = quiet_history_bars(16, [
            ("2026-11-02", 22.30, 22.50, 22.10, 22.40, 62000.0),
            ("2026-11-03", 22.40, 22.65, 22.30, 22.60, 58000.0),
            ("2026-11-04", 22.60, 22.90, 22.55, 22.80, 55000.0),
        ])
        rec, reason = evaluate_accumulation(base_vcp_row(close=22.80), bars)
        self.assertIsNone(reason)
        self.assertEqual(rec["signal_type"], "ACCUMULATION")
        self.assertTrue(rec["has_window"])
        self.assertEqual(rec["structure_invalid_price"], 20.50)
        self.assertEqual(rec["structure_pivot"], 23.65)
        self.assertEqual(rec["window_low"], 21.98)
        self.assertEqual(rec["window_high"], 23.65)
        self.assertEqual(rec["window_days"], 3)
        self.assertLess(rec["volatility_contraction_ratio"], 0.85)
        self.assertEqual(len(rec["signal_facts"]), 4)
        self.assertNotIn("signal_quality_score", rec)
        self.assertIsNone(rec["target_quality"])

    def test_accumulation_rejects_expanding_volume_or_volatility(self):
        quiet = quiet_history_bars(16, [
            ("2026-11-02", 22.30, 22.50, 22.10, 22.40, 62000.0),
            ("2026-11-03", 22.40, 22.65, 22.30, 22.60, 58000.0),
            ("2026-11-04", 22.60, 22.90, 22.55, 22.80, 55000.0),
        ])
        rec_vol, reason_vol = evaluate_accumulation(base_vcp_row(close=22.80, volume_dry_up=1.12), quiet)
        self.assertIsNone(rec_vol)
        self.assertIn("量能未收敛", reason_vol)

        noisy = quiet_history_bars(16, [
            ("2026-11-02", 22.10, 23.40, 21.80, 22.50, 70000.0),
            ("2026-11-03", 22.50, 23.50, 21.90, 22.60, 70000.0),
            ("2026-11-04", 22.60, 23.60, 21.95, 22.80, 70000.0),
        ])
        rec_vcr, reason_vcr = evaluate_accumulation(base_vcp_row(close=22.80, volume_dry_up=0.75), noisy)
        self.assertIsNone(rec_vcr)
        self.assertIn("波动未收窄", reason_vcr)

    def test_accumulation_window_closes_when_close_breaks_window_low(self):
        bars = quiet_history_bars(16, [
            ("2026-11-02", 22.20, 22.30, 21.50, 21.80, 70000.0),
        ])
        rec, reason = evaluate_accumulation(base_vcp_row(close=21.80), bars)
        self.assertIsNone(rec)
        self.assertIn("跌破蓄力窗口下沿", reason)

    def test_accumulation_rejects_heavy_volume_selloff(self):
        bars = quiet_history_bars(16, [
            ("2026-11-02", 22.30, 22.45, 22.15, 22.35, 60000.0),
            ("2026-11-03", 22.35, 22.50, 22.20, 22.40, 58000.0),
            ("2026-11-04", 23.15, 23.20, 22.10, 22.15, 190000.0),
        ])
        rec, reason = evaluate_accumulation(base_vcp_row(close=22.15, vol_ratio=1.9, volume_dry_up=0.85), bars)
        self.assertIsNone(rec)
        self.assertIn("放量长阴", reason)

    def test_continuous_multi_day_breakout_rolls_retest_reference_window(self):
        bars = quiet_history_bars(15, [
            ("2026-11-02", 23.50, 24.50, 23.40, 24.40, 180000.0),
            ("2026-11-03", 24.50, 26.20, 24.30, 26.00, 210000.0),
        ])
        row = base_vcp_row(
            post_breakout_state="POST_BREAKOUT_HOT",
            structure_breakout_date="2026-11-02",
            structure_breakout_level=23.65,
            structure_breakout_score=78.0,
            breakout_days=1,
            close=26.00,
        )
        rec, reason = evaluate_breakout_or_retest(row, bars, "2026-11-03")
        self.assertIsNone(reason)
        self.assertEqual(rec["signal_type"], "BREAKOUT")
        self.assertFalse(rec["has_window"])
        self.assertEqual(rec["window_kind"], "ROLLING_RETEST_REF")
        self.assertEqual(rec["window_days"], 2)
        self.assertEqual(rec["breakout_peak"], 26.20)
        expected_low, expected_high = compute_retest_window_bounds(23.65, 26.00, 26.20)
        self.assertEqual(rec["window_low"], expected_low)
        self.assertEqual(rec["window_high"], expected_high)
        self.assertGreaterEqual(rec["window_low"], 23.65)

    def test_retest_window_never_drops_below_pivot_and_closes_on_pivot_break(self):
        # Small breakout (+3.1%, like 000568): window_low clamps cleanly to Pivot, never below
        low, high = compute_retest_window_bounds(82.29, 84.84, 85.19)
        self.assertEqual(low, 82.29)
        self.assertEqual(high, 85.19)
        # Moderate breakout (+5.3%, like 000400): window_low sits cleanly above Pivot
        low2, high2 = compute_retest_window_bounds(25.50, 26.85, 27.61)
        self.assertEqual(low2, 25.66)
        self.assertEqual(high2, 27.61)
        # Closing below Pivot invalidates the breakout retest window
        bars_break_pivot = make_bars([
            *[("2026-10-%02d" % (i + 1), 80.0, 81.5, 79.0, 80.5, 100000.0) for i in range(15)],
            ("2026-11-02", 82.0, 85.19, 81.51, 84.84, 180000.0),
            ("2026-11-03", 84.0, 84.20, 81.80, 82.10, 90000.0),  # close 82.10 < Pivot 82.29
        ])
        row = base_vcp_row(
            post_breakout_state="POST_BREAKOUT_HOT",
            structure_pivot=82.29,
            structure_breakout_date="2026-11-02",
            structure_breakout_level=82.29,
            structure_breakout_score=65.0,
            contraction_group=[
                {"start_date": "2026-10-01", "end_date": "2026-10-10", "high_price": 82.29, "low_price": 75.77, "end_close": 76.0, "close_pullback_pct": -8.0},
                {"start_date": "2026-10-12", "end_date": "2026-10-15", "high_price": 82.00, "low_price": 78.50, "end_close": 79.0, "close_pullback_pct": -4.0},
            ],
            close=82.10,
        )
        rec, reason = evaluate_breakout_or_retest(row, bars_break_pivot, "2026-11-03")
        self.assertIsNone(rec)
        self.assertIn("突破失效", reason)

    def test_sealed_limit_up_breakout_exempts_volume_requirement(self):
        bars = quiet_history_bars(15, [
            ("2026-11-02", 24.31, 24.31, 24.31, 24.31, 8000.0),  # +10% sealed one-line board, ultra-low volume
        ])
        row = base_vcp_row(
            post_breakout_state="PRE_BREAKOUT",
            close=24.31,
            volume=8000.0,
        )
        rec, reason = evaluate_breakout_or_retest(row, bars, "2026-11-02")
        self.assertIsNone(reason)
        self.assertEqual(rec["signal_type"], "BREAKOUT")
        self.assertTrue(rec["limit_up_exempt"])

    def test_retest_window_opens_when_breakout_pauses_and_invalidates_below_floor(self):
        # +20% surge above Pivot 20.0 -> peak_close = 24.0 -> 60% pullback floor ~ 21.30
        bars_hold = make_bars([
            *[("2026-10-%02d" % (i + 1), 19.5, 19.9, 19.0, 19.6, 100000.0) for i in range(15)],
            ("2026-11-02", 20.0, 22.0, 19.9, 21.8, 220000.0),
            ("2026-11-03", 22.0, 24.2, 21.9, 24.0, 240000.0),
            ("2026-11-04", 23.6, 23.8, 22.8, 23.0, 90000.0),
            ("2026-11-05", 23.0, 23.3, 22.9, 23.2, 75000.0),
        ])
        row = base_vcp_row(
            post_breakout_state="POST_BREAKOUT_HOT",
            structure_pivot=20.0,
            structure_breakout_date="2026-11-02",
            structure_breakout_level=20.0,
            structure_breakout_score=76.0,
            contraction_group=[
                {"start_date": "2026-10-01", "end_date": "2026-10-10", "high_price": 20.0, "low_price": 18.0, "end_close": 18.2, "close_pullback_pct": -8.0},
                {"start_date": "2026-10-12", "end_date": "2026-10-15", "high_price": 19.9, "low_price": 19.0, "end_close": 19.1, "close_pullback_pct": -4.0},
            ],
            close=23.2,
        )
        rec, reason = evaluate_breakout_or_retest(row, bars_hold, "2026-11-05")
        self.assertIsNone(reason)
        self.assertEqual(rec["signal_type"], "RETEST")
        self.assertTrue(rec["has_window"])
        self.assertEqual(rec["window_days"], 2)
        self.assertGreater(rec["retention_pct"], 70.0)
        self.assertLess(rec["retest_volume_ratio"], 0.5)

        # Now close breaks below 60% pullback floor (21.30)
        bars_break = make_bars([
            *[("2026-10-%02d" % (i + 1), 19.5, 19.9, 19.0, 19.6, 100000.0) for i in range(15)],
            ("2026-11-02", 20.0, 22.0, 19.9, 21.8, 220000.0),
            ("2026-11-03", 22.0, 24.2, 21.9, 24.0, 240000.0),
            ("2026-11-04", 23.0, 23.1, 20.8, 20.9, 120000.0),
        ])
        rec2, reason2 = evaluate_breakout_or_retest({**row, "close": 20.9}, bars_break, "2026-11-04")
        self.assertIsNone(rec2)
        self.assertIn("跌破窗口下沿", reason2)

        # High-volume pullback exceeding breakout wave avg volume is rejected
        bars_heavy = make_bars([
            *[("2026-10-%02d" % (i + 1), 19.5, 19.9, 19.0, 19.6, 100000.0) for i in range(15)],
            ("2026-11-02", 20.0, 22.0, 19.9, 21.8, 160000.0),
            ("2026-11-03", 22.0, 24.2, 21.9, 24.0, 180000.0),
            ("2026-11-04", 23.5, 23.7, 22.8, 23.1, 220000.0),
        ])
        rec3, reason3 = evaluate_breakout_or_retest({**row, "close": 23.1}, bars_heavy, "2026-11-04")
        self.assertIsNone(rec3)
        self.assertIn("回踩均量高于突破波段均量", reason3)

    def test_failed_breakout_restarts_on_fresh_volume_rebreakout(self):
        # Ma Yinglong pattern: initial breakout, 1-day close below Pivot (failed), later fresh volume breakout
        bars = make_bars([
            *[("2026-10-%02d" % (i + 1), 24.5, 25.4, 24.2, 25.0, 100000.0) for i in range(15)],
            ("2026-11-02", 25.2, 26.4, 25.1, 26.2, 220000.0),  # initial breakout above 25.58
            ("2026-11-03", 26.0, 26.1, 25.4, 25.54, 100000.0), # close below Pivot 25.58 -> failed pending
            ("2026-11-04", 25.6, 26.0, 25.5, 25.85, 85000.0),  # low-vol bounce above Pivot -> still pending
            ("2026-11-05", 26.2, 27.34, 26.1, 27.19, 230000.0),# fresh volume breakout!
        ])
        row = base_vcp_row(
            post_breakout_state="POST_BREAKOUT_RETEST",
            structure_pivot=25.58,
            structure_breakout_date="2026-11-02",
            structure_breakout_level=25.58,
            structure_breakout_score=70.0,
            contraction_group=[
                {"start_date": "2026-10-01", "end_date": "2026-10-08", "high_price": 25.58, "low_price": 23.0, "end_close": 23.2, "close_pullback_pct": -9.0},
                {"start_date": "2026-10-10", "end_date": "2026-10-15", "high_price": 25.4, "low_price": 24.2, "end_close": 24.4, "close_pullback_pct": -4.0},
            ],
            last_contraction_low=24.2,
            close=27.19,
        )
        rec, reason = evaluate_breakout_or_retest(row, bars, "2026-11-05")
        self.assertIsNone(reason)
        self.assertEqual(rec["signal_type"], "BREAKOUT")
        self.assertEqual(rec["breakout_date"], "2026-11-05")
        self.assertEqual(rec["breakout_wave_days"], 1)
        self.assertEqual(rec["prior_failed_breakouts"], 1)
        self.assertEqual(rec["last_failed_breakout_date"], "2026-11-03")
        self.assertGreaterEqual(rec["window_low"], 25.58)

    def test_failed_breakout_returns_to_accumulation_when_reconverged(self):
        # Initial breakout fails back below Pivot, then dries up & narrows inside [window_low, Pivot]
        bars = make_bars([
            *[("2026-10-%02d" % (i + 1), 22.0, 22.9, 21.6, 22.4, 140000.0) for i in range(15)],
            ("2026-11-02", 22.8, 23.8, 22.7, 23.7, 240000.0),  # initial breakout above 23.0
            ("2026-11-03", 23.2, 23.3, 22.4, 22.6, 120000.0),  # fails back below Pivot 23.0
            ("2026-11-04", 22.5, 22.75, 22.35, 22.65, 70000.0),
            ("2026-11-05", 22.6, 22.80, 22.45, 22.70, 62000.0),
            ("2026-11-06", 22.65, 22.85, 22.55, 22.75, 58000.0),
        ])
        row = base_vcp_row(
            post_breakout_state="POST_BREAKOUT_RETEST",
            structure_pivot=23.0,
            structure_breakout_date="2026-11-02",
            structure_breakout_level=23.0,
            structure_breakout_score=74.0,
            contraction_group=[
                {"start_date": "2026-10-01", "end_date": "2026-10-08", "high_price": 23.0, "low_price": 20.5, "end_close": 20.8, "close_pullback_pct": -9.5},
                {"start_date": "2026-10-10", "end_date": "2026-10-15", "high_price": 22.9, "low_price": 21.8, "end_close": 22.0, "close_pullback_pct": -4.0},
            ],
            last_contraction_low=21.8,
            close=22.75,
        )
        rec, reason = evaluate_breakout_or_retest(row, bars, "2026-11-06")
        self.assertIsNone(reason)
        self.assertEqual(rec["signal_type"], "ACCUMULATION")
        self.assertTrue(rec["reset_from_failed_breakout"])
        self.assertEqual(rec["last_failed_breakout_date"], "2026-11-03")
        self.assertEqual(rec["window_days"], 4)
        self.assertEqual(rec["window_low"], 21.8)
        self.assertEqual(rec["window_high"], 23.0)

        # If volume is still heavy (not converged), do NOT re-enter ACCUMULATION
        bars_noisy = make_bars([
            *[("2026-10-%02d" % (i + 1), 22.0, 22.9, 21.6, 22.4, 100000.0) for i in range(15)],
            ("2026-11-02", 22.8, 23.8, 22.7, 23.7, 200000.0),
            ("2026-11-03", 23.2, 23.3, 22.4, 22.6, 180000.0),
            ("2026-11-04", 22.5, 22.8, 22.3, 22.65, 170000.0),
            ("2026-11-05", 22.6, 22.8, 22.4, 22.70, 175000.0),
            ("2026-11-06", 22.65, 22.85, 22.55, 22.75, 165000.0),
        ])
        rec_noisy, reason_noisy = evaluate_breakout_or_retest(row, bars_noisy, "2026-11-06")
        self.assertIsNone(rec_noisy)
        self.assertIn("蓄力量能未收敛", reason_noisy)

    def test_retest_does_not_flip_to_breakout_on_low_volume_creep_under_upper_shadow(self):
        # Pinggao Electric pattern: re-breakout -> spike high -> 4d low-vol consolidation slightly edging above prior close
        bars = make_bars([
            *[("2026-10-%02d" % (i + 1), 21.2, 22.0, 20.9, 21.6, 120000.0) for i in range(15)],
            ("2026-11-24", 21.93, 22.77, 21.35, 22.56, 160000.0),  # initial breakout
            ("2026-11-25", 22.40, 22.40, 21.81, 21.93, 95000.0),   # failed Pivot 22.08
            ("2026-11-26", 21.89, 22.45, 21.80, 22.11, 75000.0),   # low-vol reclaim
            ("2026-11-27", 22.10, 22.63, 21.66, 22.56, 140000.0),  # fresh volume re-breakout
            ("2026-11-30", 23.10, 23.90, 21.99, 22.52, 250000.0),  # spike high 23.90
            ("2026-12-01", 22.37, 23.10, 22.29, 22.52, 125000.0),
            ("2026-12-02", 22.55, 22.89, 22.15, 22.50, 100000.0),
            ("2026-12-03", 22.44, 22.84, 22.18, 22.65, 88000.0),
            ("2026-12-04", 22.69, 22.93, 22.40, 22.72, 85000.0),   # low-vol +0.31% creep under 23.90
        ])
        row = base_vcp_row(
            post_breakout_state="POST_BREAKOUT_RETEST",
            structure_pivot=22.08,
            structure_breakout_date="2026-11-24",
            structure_breakout_level=22.08,
            structure_breakout_score=60.06,
            contraction_group=[
                {"start_date": "2026-10-01", "end_date": "2026-10-08", "high_price": 22.08, "low_price": 19.5, "end_close": 19.8, "close_pullback_pct": -10.0},
                {"start_date": "2026-10-10", "end_date": "2026-10-15", "high_price": 21.9, "low_price": 20.9, "end_close": 21.0, "close_pullback_pct": -4.5},
            ],
            last_contraction_low=20.9,
            close=22.72,
        )
        rec, reason = evaluate_breakout_or_retest(row, bars, "2026-12-04")
        self.assertIsNone(reason)
        self.assertEqual(rec["signal_type"], "RETEST")
        self.assertEqual(rec["breakout_date"], "2026-11-27")
        self.assertEqual(rec["window_low"], 22.08)
        self.assertEqual(rec["window_high"], 23.9)
        self.assertEqual(rec["prior_failed_breakouts"], 1)

    def test_sealed_limit_up_persists_across_following_days_and_enters_retest(self):
        # Day 1 sealed limit-up while Model 2 remains PRE_BREAKOUT; Day 2 continues new high (non-limit-up);
        # Day 3 pauses inside retest window -> must stay tracked without dropping on Day 2!
        day2_bars = quiet_history_bars(15, [
            ("2026-11-02", 24.31, 24.31, 24.31, 24.31, 8000.0),   # sealed limit-up above Pivot 23.65
            ("2026-11-03", 24.40, 25.20, 24.20, 24.90, 120000.0), # non-limit-up continuation new high
        ])
        row_d2 = base_vcp_row(
            post_breakout_state="PRE_BREAKOUT",
            close=24.90,
            volume=120000.0,
        )
        rec_d2, reason_d2 = evaluate_breakout_or_retest(row_d2, day2_bars, "2026-11-03")
        self.assertIsNone(reason_d2)
        self.assertEqual(rec_d2["signal_type"], "BREAKOUT")
        self.assertTrue(rec_d2["limit_up_exempt"])
        self.assertEqual(rec_d2["breakout_date"], "2026-11-02")
        self.assertEqual(rec_d2["breakout_wave_days"], 2)
        self.assertEqual(rec_d2["breakout_peak"], 25.2)

        # Same bars when Model 2 takes over on Day 2 (POST_BREAKOUT_HOT with bo_date=11-03):
        # must preserve Day 1 sealed limit-up start, Day 2 count, and limit_up_exempt!
        row_d2_m2_takeover = base_vcp_row(
            post_breakout_state="POST_BREAKOUT_HOT",
            structure_breakout_date="2026-11-03",
            structure_breakout_level=23.65,
            structure_breakout_score=78.0,
            close=24.90,
            volume=120000.0,
        )
        rec_takeover, reason_takeover = evaluate_breakout_or_retest(row_d2_m2_takeover, day2_bars, "2026-11-03")
        self.assertIsNone(reason_takeover)
        self.assertEqual(rec_takeover["signal_type"], "BREAKOUT")
        self.assertTrue(rec_takeover["limit_up_exempt"])
        self.assertEqual(rec_takeover["breakout_date"], "2026-11-02")
        self.assertEqual(rec_takeover["breakout_wave_days"], 2)
        self.assertEqual(rec_takeover["breakout_peak"], 25.2)

        day3_bars = quiet_history_bars(15, [
            ("2026-11-02", 24.31, 24.31, 24.31, 24.31, 8000.0),
            ("2026-11-03", 24.40, 25.20, 24.20, 24.90, 120000.0),
            ("2026-11-04", 24.60, 24.80, 24.10, 24.30, 50000.0),  # low-vol retest holding above Pivot 23.65
        ])
        rec_d3, reason_d3 = evaluate_breakout_or_retest({**row_d2, "close": 24.30}, day3_bars, "2026-11-04")
        self.assertIsNone(reason_d3)
        self.assertEqual(rec_d3["signal_type"], "RETEST")
        self.assertTrue(rec_d3["limit_up_exempt"])
        self.assertEqual(rec_d3["window_days"], 1)

    def test_missing_bars_degrades_honestly_without_fabricating_retest_window(self):
        row = base_vcp_row(
            post_breakout_state="POST_BREAKOUT_RETEST",
            structure_pivot=23.65,
            structure_breakout_date="2026-11-02",
            structure_breakout_level=23.65,
            structure_breakout_score=74.0,
            breakout_days=3,
            close=24.20,
        )
        rec, reason = evaluate_breakout_or_retest(row, None, "2026-11-05")
        self.assertIsNone(reason)
        self.assertEqual(rec["signal_type"], "DATA_PENDING")
        self.assertEqual(rec["pending_signal_type"], "RETEST")
        self.assertEqual(rec["signal_label"], "回踩待确认")
        self.assertEqual(rec["window_status"], "PENDING_DATA")
        self.assertFalse(rec["has_window"])
        self.assertTrue(rec["data_incomplete"])
        self.assertIsNone(rec["window_low"])
        self.assertIsNone(rec["window_high"])
        self.assertIsNone(rec["breakout_peak"])
        self.assertIsNone(rec["retention_pct"])
        self.assertEqual(rec["structure_pivot"], 23.65)
        self.assertEqual(rec["structure_invalid_price"], 20.5)

        # Verify summary does NOT inflate retest_total with unconfirmed DATA_PENDING clues
        doc = build_signal_plan(
            {"meta": {"run_date": "2026-11-05"}, "results": [row]},
            "261105",
            bars_by_code={},
        )
        self.assertEqual(doc["summary"]["retest_total"], 0)
        self.assertEqual(doc["summary"]["pending_data_total"], 1)
        self.assertEqual(doc["summary"]["signal_total"], 1)

    def test_partial_missing_bars_missing_breakout_or_target_day_degrades_to_pending(self):
        row = base_vcp_row(
            post_breakout_state="POST_BREAKOUT_RETEST",
            structure_pivot=23.65,
            structure_breakout_date="2026-11-02",
            structure_breakout_level=23.65,
            structure_breakout_score=76.0,
            breakout_days=2,
            close=24.60,
        )
        # Missing breakout date 2026-11-02 (only has 11-03 & 11-04): must NOT shift breakout_date to 11-03!
        bars_missing_bo = quiet_history_bars(15, [
            ("2026-11-03", 24.0, 25.0, 23.9, 24.8, 180000.0),
            ("2026-11-04", 24.7, 24.9, 24.3, 24.6, 80000.0),
        ])
        rec_bo, reason_bo = evaluate_breakout_or_retest(row, bars_missing_bo, "2026-11-04")
        self.assertIsNone(reason_bo)
        self.assertEqual(rec_bo["signal_type"], "DATA_PENDING")
        self.assertTrue(rec_bo["data_incomplete"])
        self.assertEqual(rec_bo["breakout_date"], "2026-11-02")
        self.assertIn("2026-11-02", rec_bo["data_incomplete_reason"])

        # Missing target trade date 2026-11-04 (bars stop at 11-03): must NOT emit yesterday's confirmed state!
        bars_missing_target = quiet_history_bars(15, [
            ("2026-11-02", 23.5, 24.5, 23.4, 24.4, 180000.0),
            ("2026-11-03", 24.5, 25.2, 24.3, 25.0, 190000.0),
        ])
        rec_tgt, reason_tgt = evaluate_breakout_or_retest(row, bars_missing_target, "2026-11-04")
        self.assertIsNone(reason_tgt)
        self.assertEqual(rec_tgt["signal_type"], "DATA_PENDING")
        self.assertTrue(rec_tgt["data_incomplete"])
        self.assertEqual(rec_tgt["missing_dates"], ["2026-11-04"])
        self.assertIn("2026-11-04", rec_tgt["data_incomplete_reason"])

    def test_intermediate_missing_trading_day_vs_confirmed_suspension(self):
        # Trading calendar has 11-02, 11-03, 11-04; stock bars have 11-02 (breakout) and 11-04 (retest),
        # omitting 11-03.
        trading_days = [f"2026-10-{i + 1:02d}" for i in range(15)] + ["2026-11-02", "2026-11-03", "2026-11-04"]
        bars_gap = quiet_history_bars(15, [
            ("2026-11-02", 23.50, 25.20, 23.40, 25.00, 200000.0),
            ("2026-11-04", 24.70, 24.90, 24.30, 24.50, 75000.0),
        ])
        row = base_vcp_row(
            post_breakout_state="POST_BREAKOUT_RETEST",
            structure_pivot=23.65,
            structure_breakout_date="2026-11-02",
            structure_breakout_level=23.65,
            structure_breakout_score=76.0,
            breakout_days=2,
            close=24.50,
        )

        # 1) Unknown intermediate gap (no suspension evidence) -> DATA_PENDING with missing_dates
        rec_gap, reason_gap = evaluate_breakout_or_retest(
            row, bars_gap, "2026-11-04", trading_dates=trading_days
        )
        self.assertIsNone(reason_gap)
        self.assertEqual(rec_gap["signal_type"], "DATA_PENDING")
        self.assertEqual(rec_gap["pending_signal_type"], "RETEST")
        self.assertFalse(rec_gap["has_window"])
        self.assertTrue(rec_gap["data_incomplete"])
        self.assertEqual(rec_gap["missing_dates"], ["2026-11-03"])
        self.assertEqual(rec_gap["structure_pivot"], 23.65)
        self.assertEqual(rec_gap["structure_invalid_price"], 20.5)

        doc_gap = build_signal_plan(
            {"meta": {"run_date": "2026-11-04"}, "results": [row]},
            "261104",
            bars_by_code={"002262": bars_gap},
            trading_dates=trading_days,
        )
        self.assertEqual(doc_gap["summary"]["retest_total"], 0)
        self.assertEqual(doc_gap["summary"]["pending_data_total"], 1)

        # 2) Confirmed suspension on 2026-11-03 -> NOT an unknown gap, proceeds as confirmed RETEST
        rec_susp, reason_susp = evaluate_breakout_or_retest(
            row, bars_gap, "2026-11-04", trading_dates=trading_days, suspended_dates={"2026-11-03"}
        )
        self.assertIsNone(reason_susp)
        self.assertEqual(rec_susp["signal_type"], "RETEST")
        self.assertTrue(rec_susp["has_window"])
        self.assertFalse(rec_susp["data_incomplete"])
        self.assertEqual(rec_susp["missing_dates"], [])
        self.assertEqual(rec_susp["suspended_dates_in_wave"], ["2026-11-03"])

        # Also verify SQLite loader extracts confirmed suspension evidence from universe_members
        import sqlite3
        import tempfile
        from scripts.signal_plan import load_suspended_dates_for_codes

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "market.sqlite"
            with sqlite3.connect(str(db_path)) as conn:
                conn.execute("CREATE TABLE universe_members (trade_date TEXT, code TEXT, eligible INTEGER, exclusion_reason TEXT)")
                conn.execute("CREATE TABLE daily_bars (code TEXT, trade_date TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL)")
                conn.execute("INSERT INTO universe_members VALUES ('2026-11-03', '002262', 0, '停牌')")
            loaded_susp = load_suspended_dates_for_codes(["002262"], "2026-11-04", market_db_path=db_path)
            self.assertEqual(loaded_susp.get("002262"), {"2026-11-03"})

    def test_accumulation_missing_target_day_or_qfq_failure_degrades_to_data_pending(self):
        # Bars end at 2026-11-03 while run_date is 2026-11-04 -> MUST NOT confirm ACCUMULATION using stale bars!
        stale_bars = quiet_history_bars(16, [
            ("2026-11-02", 22.30, 22.50, 22.10, 22.40, 62000.0),
            ("2026-11-03", 22.40, 22.65, 22.30, 22.60, 58000.0),
        ])
        row = base_vcp_row(close=22.80)
        rec, reason = evaluate_accumulation(row, stale_bars, trade_date_iso="2026-11-04")
        self.assertIsNone(reason)
        self.assertEqual(rec["signal_type"], "DATA_PENDING")
        self.assertEqual(rec["pending_signal_type"], "ACCUMULATION")
        self.assertEqual(rec["signal_label"], "蓄力待确认")
        self.assertFalse(rec["has_window"])
        self.assertTrue(rec["data_incomplete"])
        self.assertEqual(rec["missing_dates"], ["2026-11-04"])
        self.assertIsNone(rec["window_low"])
        self.assertIsNone(rec["window_high"])
        self.assertEqual(rec["structure_pivot"], 23.65)
        self.assertEqual(rec["structure_invalid_price"], 20.5)

        doc = build_signal_plan(
            {"meta": {"run_date": "2026-11-04"}, "results": [row]},
            "261104",
            bars_by_code={"002262": stale_bars},
        )
        self.assertEqual(doc["summary"]["accumulation_total"], 0)
        self.assertEqual(doc["summary"]["pending_data_total"], 1)

        # qfq failure (data_issue set, df=None) also degrades to DATA_PENDING rather than confirming ACCUMULATION
        rec_qfq, reason_qfq = evaluate_accumulation(row, None, trade_date_iso="2026-11-04", data_issue="bad factor")
        self.assertIsNone(reason_qfq)
        self.assertEqual(rec_qfq["signal_type"], "DATA_PENDING")
        self.assertEqual(rec_qfq["pending_signal_type"], "ACCUMULATION")
        self.assertIn("前复权失败", rec_qfq["data_incomplete_reason"])

    def test_qfq_failure_discards_raw_bars_and_records_error(self):
        import sqlite3
        import tempfile
        from unittest.mock import patch
        from scripts.signal_plan import load_adjusted_bars_for_codes

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "market.sqlite"
            with sqlite3.connect(str(db_path)) as conn:
                conn.execute(
                    "CREATE TABLE daily_bars (code TEXT, trade_date TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL)"
                )
                conn.execute(
                    "INSERT INTO daily_bars VALUES ('002262', '2026-11-01', 20.0, 21.0, 19.8, 20.5, 100000)"
                )
            errors = {}
            with (
                patch("scripts.signal_plan.load_actions", return_value=[{"ex_date": "2026-11-01"}]),
                patch("scripts.signal_plan.apply_point_in_time_qfq", side_effect=ValueError("bad factor")),
            ):
                loaded = load_adjusted_bars_for_codes(["002262"], "2026-11-01", market_db_path=db_path, errors_out=errors)
            self.assertEqual(loaded, {})
            self.assertIn("002262", errors)
            self.assertIn("bad factor", errors["002262"])

    def test_retest_heavy_volume_exit_does_not_silently_resurrect_next_day(self):
        # Day 1 retest exceeds breakout wave avg volume -> exits into BREAKOUT_FAILED_PENDING.
        # Day 2 super-low volume pulls 2-day avg < wave avg -> MUST NOT resurrect as Retest Day 2!
        bars = make_bars([
            *[("2026-10-%02d" % (i + 1), 19.5, 19.9, 19.0, 19.6, 100000.0) for i in range(15)],
            ("2026-11-02", 20.0, 22.0, 19.9, 21.8, 160000.0),
            ("2026-11-03", 22.0, 24.2, 21.9, 24.0, 180000.0),  # wave avg = 170000
            ("2026-11-04", 23.5, 23.7, 22.8, 23.1, 220000.0),  # Day 1 retest: 220k > 170k -> exit!
            ("2026-11-05", 23.0, 23.2, 22.7, 23.0, 50000.0),   # Day 2 low vol: 2-day avg 135k < 170k, still dead!
        ])
        row = base_vcp_row(
            post_breakout_state="POST_BREAKOUT_RETEST",
            structure_pivot=20.0,
            structure_breakout_date="2026-11-02",
            structure_breakout_level=20.0,
            structure_breakout_score=76.0,
            contraction_group=[
                {"start_date": "2026-10-01", "end_date": "2026-10-10", "high_price": 20.0, "low_price": 18.0, "end_close": 18.2, "close_pullback_pct": -8.0},
                {"start_date": "2026-10-12", "end_date": "2026-10-15", "high_price": 19.9, "low_price": 19.0, "end_close": 19.1, "close_pullback_pct": -4.0},
            ],
            close=23.0,
        )
        rec, reason = evaluate_breakout_or_retest(row, bars, "2026-11-05")
        self.assertIsNone(rec)
        self.assertIn("回踩均量高于突破波段均量", reason)

    def test_structure_invalid_price_uses_group_minimum_for_anchor_invariant(self):
        # C2 intraday low slightly below C1 low while end_close rises -> invalid_price = min(lows) <= window_low
        row = base_vcp_row(
            structure_pivot=35.64,
            contraction_group=[
                {"start_date": "2026-10-01", "end_date": "2026-10-10", "high_price": 35.64, "low_price": 33.73, "end_close": 33.80, "close_pullback_pct": -5.2},
                {"start_date": "2026-10-12", "end_date": "2026-10-20", "high_price": 35.20, "low_price": 33.02, "end_close": 34.10, "close_pullback_pct": -3.1},
            ],
            last_contraction_low=33.02,
            close=34.50,
        )
        inv, piv = fixed_structure_anchors(row)
        self.assertEqual(inv, 33.02)
        self.assertEqual(piv, 35.64)
        bars = quiet_history_bars(15, [
            ("2026-11-02", 34.2, 34.6, 34.0, 34.4, 55000.0),
            ("2026-11-03", 34.3, 34.7, 34.2, 34.5, 52000.0),
        ])
        rec, reason = evaluate_accumulation(row, bars)
        self.assertIsNone(reason)
        self.assertLessEqual(rec["structure_invalid_price"], rec["window_low"])
        self.assertLess(rec["window_low"], rec["structure_pivot"])

    def test_build_signal_plan_and_markdown_contract(self):
        quant_payload = {
            "meta": {"run_date": "2026-11-04", "strategy_version": "model2_quant_v36"},
            "results": [base_vcp_row(close=22.80)],
        }
        bars = {
            "002262": quiet_history_bars(16, [
                ("2026-11-02", 22.30, 22.50, 22.10, 22.40, 62000.0),
                ("2026-11-03", 22.40, 22.65, 22.30, 22.60, 58000.0),
                ("2026-11-04", 22.60, 22.90, 22.55, 22.80, 55000.0),
            ])
        }
        doc = build_signal_plan(quant_payload, "261104", bars_by_code=bars)
        self.assertEqual(doc["meta"]["schema"], "signal_window_v1")
        self.assertEqual(doc["summary"]["accumulation_total"], 1)
        self.assertEqual(doc["summary"]["signal_total"], 1)
        md = build_markdown(doc)
        self.assertIn("蓄力窗口", md)
        self.assertNotIn("A级价", md)


if __name__ == "__main__":
    unittest.main()
