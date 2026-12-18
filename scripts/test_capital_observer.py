import copy
import sqlite3
import tempfile
import unittest
from pathlib import Path

from scripts.capital_observer import (
    CONFIG,
    _capped_sector_cmf,
    _stock_clv,
    apply_main_order_adjustments,
    attach_sector_regime,
    build_threshold_reference,
    calculate_sw_l2_flow_map,
    calculate_turnover_candidates,
    classify_main_order,
    classify_stock_capital,
    select_stock_check_candidates,
)


class CapitalObserverTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tempdir.name) / "market.sqlite"
        conn = sqlite3.connect(self.db_path)
        conn.executescript(
            """
            CREATE TABLE securities(code TEXT PRIMARY KEY, name TEXT);
            CREATE TABLE daily_bars(
                code TEXT, trade_date TEXT,
                open REAL, high REAL, low REAL, close REAL, amount REAL
            );
            CREATE TABLE stock_industries(snapshot_date TEXT, code TEXT, sw_industry_code TEXT);
            CREATE TABLE industry_definitions(
                snapshot_date TEXT, industry_system TEXT, industry_code TEXT, industry_name TEXT
            );
            """
        )
        # 30 trading days: 0..19 baseline, 20..24 prev5, 25..29 recent5
        dates = [f"2026-06-{day:02d}" for day in range(1, 31)]
        industries = (
            ("X1001", "潜伏流入"),
            ("X1002", "放量派发"),
            ("X1003", "缩量洗盘"),
            ("X1004", "退潮失血"),
            ("X1005", "平稳对照"),
        )
        for sw_code, sw_name in industries:
            conn.execute("INSERT INTO industry_definitions VALUES(?,?,?,?)", (dates[-1], "sw", sw_code, sw_name))

        stock_idx = 1
        for sw_code, _ in industries:
            for _ in range(4):
                code = f"{stock_idx:06d}"
                stock_idx += 1
                conn.execute("INSERT INTO securities VALUES(?,?)", (code, f"N{code}"))
                conn.execute("INSERT INTO stock_industries VALUES(?,?,?)", (dates[-1], code, sw_code + "01"))
                for offset, date in enumerate(dates):
                    in_prev5 = 20 <= offset < 25
                    in_recent5 = offset >= 25
                    # Default neutral bar (clv = 0.0)
                    low, high, close, amount = 9.5, 10.5, 10.0, 200.0
                    if sw_code == "X1001":  # Quiet prior20, moderate lift + strong positive CLV in recent5
                        if in_recent5:
                            amount = 270.0
                            close = 10.42  # clv = +0.84
                    elif sw_code == "X1002":  # Active & elevated volume in recent5, weak close (distribution)
                        if in_prev5:
                            amount = 240.0
                        elif in_recent5:
                            amount = 290.0
                            close = 9.58  # clv = -0.84
                    elif sw_code == "X1003":  # Elevated in prev5, shrinking in recent5 BUT strong positive CLV (washout)
                        if in_prev5:
                            amount = 300.0
                            close = 10.35
                        elif in_recent5:
                            amount = 180.0
                            close = 10.38  # clv = +0.76 -> NOT outflow!
                    elif sw_code == "X1004":  # Elevated in prev5, shrinking in recent5 AND weak close (retreat outflow)
                        if in_prev5:
                            amount = 300.0
                        elif in_recent5:
                            amount = 180.0
                            close = 9.65  # clv = -0.70 -> RETREAT_OUTFLOW
                    else:  # X1005 large neutral market anchor
                        amount = 1000.0
                        close = 10.0
                    conn.execute(
                        "INSERT INTO daily_bars VALUES(?,?,?,?,?,?,?)",
                        (code, date, 10.0, high, low, close, amount),
                    )
        conn.commit()
        conn.close()
        self.config = copy.deepcopy(CONFIG)
        self.config["turnover"]["minimum_market_share"] = 0.0

    def tearDown(self):
        self.tempdir.cleanup()

    def test_v2_directional_inflow_and_outflow_are_mutually_exclusive(self):
        result = calculate_turnover_candidates("2026-06-30", self.db_path, self.config)
        self.assertEqual(result["trade_date"], "2026-06-30")
        inflow_map = {row["sw_code"]: row for row in result["inflow_candidates"]}
        outflow_map = {row["sw_code"]: row for row in result["outflow_candidates"]}

        # Strict mutual exclusivity
        self.assertEqual(set(inflow_map) & set(outflow_map), set())
        # X1001 qualifies as EARLY_INFLOW
        self.assertIn("X1001", inflow_map)
        self.assertEqual(inflow_map["X1001"]["flow_state"], "EARLY_INFLOW")
        self.assertGreater(inflow_map["X1001"]["rel_cmf_5d"], 0.5)
        # X1002 qualifies as DISTRIBUTION, X1004 qualifies as RETREAT_OUTFLOW
        self.assertIn("X1002", outflow_map)
        self.assertEqual(outflow_map["X1002"]["flow_state"], "DISTRIBUTION")
        self.assertIn("X1004", outflow_map)
        self.assertEqual(outflow_map["X1004"]["flow_state"], "RETREAT_OUTFLOW")
        # X1003 shrinking with positive absorption (washout) must NOT be flagged as outflow
        self.assertNotIn("X1003", outflow_map)
        # Backward-compat alias
        self.assertEqual(result["candidates"], result["inflow_candidates"])

    def test_single_stock_weight_cap_prevents_small_sector_hijack(self):
        # One huge stock (70% amount, clv=+1.0) vs 5 peers (6% each, clv=-0.8)
        amounts = [700.0, 60.0, 60.0, 60.0, 60.0, 60.0]
        clvs = [1.0, -0.8, -0.8, -0.8, -0.8, -0.8]
        uncapped = sum(a * c for a, c in zip(amounts, clvs)) / sum(amounts)
        capped = _capped_sector_cmf(amounts, clvs, weight_cap=0.25)
        self.assertGreater(uncapped, 0.4)
        self.assertLess(capped, 0.0)

    def test_limit_up_one_word_clv_handles_equal_high_low(self):
        self.assertEqual(_stock_clv(11.0, 11.0, 11.0, 10.0), 1.0)
        self.assertEqual(_stock_clv(9.0, 9.0, 9.0, 10.0), -1.0)
        self.assertEqual(_stock_clv(10.0, 10.0, 10.0, 10.0), 0.0)

    def test_main_order_divergence_demotes_inflow_and_confirmation_boosts_outflow(self):
        inflow = [
            {
                "sw_code": "X1", "flow_direction": "INFLOW", "flow_state": "SURGE_INFLOW",
                "flow_score": 88.0, "base_flow_score": 88.0,
                "main_order": {"state": "OUTFLOW_PERSISTENT"},
            },
            {
                "sw_code": "X2", "flow_direction": "INFLOW", "flow_state": "EARLY_INFLOW",
                "flow_score": 72.0, "base_flow_score": 72.0,
                "main_order": {"state": "INFLOW_PERSISTENT"},
            },
            {
                "sw_code": "X3", "flow_direction": "INFLOW", "flow_state": "SURGE_INFLOW",
                "flow_score": 76.0, "base_flow_score": 76.0,
                "main_order": {"state": "INFLOW_ACCELERATING"},
            },
        ]
        outflow = [
            {
                "sw_code": "X4", "flow_direction": "OUTFLOW", "flow_state": "DISTRIBUTION",
                "flow_score": 70.0, "base_flow_score": 70.0,
                "main_order": {"state": "BALANCED"},
            },
            {
                "sw_code": "X5", "flow_direction": "OUTFLOW", "flow_state": "DISTRIBUTION",
                "flow_score": 68.0, "base_flow_score": 68.0,
                "main_order": {"state": "OUTFLOW_ACCELERATING"},
            },
        ]
        apply_main_order_adjustments(inflow, outflow, self.config)
        # X1 had highest base score but persistent main outflow -> penalized & demoted to last
        self.assertEqual([r["sw_code"] for r in inflow], ["X3", "X2", "X1"])
        self.assertTrue(inflow[-1]["main_divergence"])
        self.assertLess(inflow[-1]["flow_score"], 65.0)
        self.assertTrue(inflow[0]["crowded_warning"])
        # X5 confirmed by main outflow -> boosted above X4
        self.assertEqual([r["sw_code"] for r in outflow], ["X5", "X4"])
        self.assertTrue(outflow[0]["main_outflow_confirmed"])

    def test_main_order_state_uses_order_flow_only(self):
        rows = [
            {"trade_date": f"2026-07-{day:02d}", "main_net_inflow_ratio": ratio}
            for day, ratio in enumerate((0.001, 0.002, 0.006, 0.011, 0.018), 1)
        ]
        result = classify_main_order(rows, self.config)
        self.assertEqual(result["state"], "INFLOW_ACCELERATING")
        self.assertEqual(result["positive_days_5d"], 5)

    def test_main_order_marks_recent_inflow_as_weakening_when_latest_turns_negative(self):
        rows = [
            {"trade_date": f"2026-07-{day:02d}", "main_net_inflow_ratio": ratio}
            for day, ratio in enumerate((0.02, 0.03, 0.04, 0.02, -0.001), 1)
        ]
        self.assertEqual(classify_main_order(rows, self.config)["state"], "INFLOW_WEAKENING")

    def test_stock_margin_is_independent_from_main_order(self):
        stock = {"amount": 1_000_000.0, "amount_ratio_20d": 1.8}
        rows = [
            {"trade_date": "2026-07-01", "main_net_inflow": -20_000.0, "amount": 1_000_000.0, "financing_balance": 1_000_000.0},
            {"trade_date": "2026-07-02", "main_net_inflow": -15_000.0, "amount": 1_000_000.0, "financing_buy": 100_000.0, "financing_repay": 80_000.0, "financing_balance": 1_020_000.0},
        ]
        result = classify_stock_capital(stock, rows, self.config)
        self.assertEqual(result["turnover_state"], "ENHANCED")
        self.assertEqual(result["main_order_state"], "OUTFLOW")
        self.assertEqual(result["margin_state"], "LEVERAGING")

    def test_threshold_reference_is_derived_from_config(self):
        reference = build_threshold_reference(self.config)
        inflow_entry = {row["metric"]: row["standard"] for row in reference["inflow_entry_rules"]}
        self.assertIn("5日份额抬升", inflow_entry)
        self.assertEqual(inflow_entry["5日放量扩散度"], "≥ 25%")
        self.assertTrue(any(row["state"] == "温和初显" for row in reference["state_rules"]))
        self.assertTrue(any(row["state"] == "放量过热" for row in reference["state_rules"]))
        self.assertTrue(any(row["state"] == "放量派发" for row in reference["state_rules"]))
        self.assertTrue(any(row["state"] == "主力背离" for row in reference["state_rules"]))
        self.assertTrue(any(row["state"] == "融资增加" for row in reference["state_rules"]))

    def test_unmapped_sector_can_still_enter_stock_check(self):
        candidates = [
            {"sw_code": "X1", "flow_direction": "INFLOW", "migration_score": 90, "mapping": {"quality": "high"}, "main_order": {"state": "INFLOW_PERSISTENT"}},
            {"sw_code": "X2", "flow_direction": "INFLOW", "migration_score": 85, "mapping": {"quality": "unavailable"}, "main_order": {"state": "MAPPING_UNRELIABLE"}},
            {"sw_code": "X3", "flow_direction": "OUTFLOW", "migration_score": 80, "mapping": {"quality": "high"}, "main_order": {"state": "OUTFLOW_PERSISTENT"}},
        ]
        main_confirmed, selected, fallback = select_stock_check_candidates(candidates, self.config)
        self.assertEqual([row["sw_code"] for row in main_confirmed], ["X1", "X3"])
        self.assertEqual([row["sw_code"] for row in selected], ["X1", "X2", "X3"])
        self.assertEqual([row["sw_code"] for row in fallback], ["X2"])

    def test_stale_or_incomplete_main_order_does_not_adjust_ranking(self):
        required = ["2026-07-03", "2026-07-04", "2026-07-05"]
        # Stale: missing 2026-07-05 (latest observation day)
        stale_rows = [
            {"trade_date": "2026-07-02", "main_net_inflow_ratio": -0.02},
            {"trade_date": "2026-07-03", "main_net_inflow_ratio": -0.02},
            {"trade_date": "2026-07-04", "main_net_inflow_ratio": -0.02},
        ]
        stale_mo = classify_main_order(stale_rows, self.config, required_dates=required)
        self.assertEqual(stale_mo["state"], "OUTFLOW_PERSISTENT")
        self.assertEqual(stale_mo["data_date"], "2026-07-04")
        self.assertFalse(stale_mo["recent_3d_complete"])
        self.assertEqual(stale_mo["missing_recent_3d_dates"], ["2026-07-05"])

        # Short: only 2 valid days including latest
        short_rows = [
            {"trade_date": "2026-07-04", "main_net_inflow_ratio": -0.02},
            {"trade_date": "2026-07-05", "main_net_inflow_ratio": -0.02},
        ]
        short_mo = classify_main_order(short_rows, self.config, required_dates=required)
        self.assertEqual(short_mo["state"], "OUTFLOW_PERSISTENT")
        self.assertFalse(short_mo["recent_3d_complete"])

        inflow = [
            {"sw_code": "X1", "flow_direction": "INFLOW", "flow_state": "EARLY_INFLOW", "flow_score": 88.0, "base_flow_score": 88.0, "main_order": stale_mo},
            {"sw_code": "X2", "flow_direction": "INFLOW", "flow_state": "EARLY_INFLOW", "flow_score": 72.0, "base_flow_score": 72.0, "main_order": {"state": "BALANCED", "recent_3d_complete": True}},
        ]
        outflow = [
            {"sw_code": "X3", "flow_direction": "OUTFLOW", "flow_state": "DISTRIBUTION", "flow_score": 70.0, "base_flow_score": 70.0, "main_order": {"state": "BALANCED", "recent_3d_complete": True}},
            {"sw_code": "X4", "flow_direction": "OUTFLOW", "flow_state": "DISTRIBUTION", "flow_score": 68.0, "base_flow_score": 68.0, "main_order": short_mo},
        ]
        apply_main_order_adjustments(inflow, outflow, self.config)
        # Neither stale nor <3d main_order should alter ranking or scores
        self.assertEqual([r["sw_code"] for r in inflow], ["X1", "X2"])
        self.assertFalse(inflow[0]["main_divergence"])
        self.assertEqual(inflow[0]["flow_score"], 88.0)
        self.assertEqual([r["sw_code"] for r in outflow], ["X3", "X4"])
        self.assertFalse(outflow[1]["main_outflow_confirmed"])
        self.assertEqual(outflow[1]["flow_score"], 68.0)

    def test_missing_turnover_days_skipped_from_cmf_counts_and_zero_latest_excluded(self):
        conn = sqlite3.connect(self.db_path)
        dates = [f"2026-06-{day:02d}" for day in range(1, 31)]
        # Make market anchor (X1005) close weak on last 5 days so mkt_cmf < 0
        for d in dates[-5:]:
            conn.execute(
                "UPDATE daily_bars SET close=9.55 WHERE code IN ('000017','000018','000019','000020') AND trade_date=?",
                (d,),
            )
        # Add X1006: 3 of last 5 days have zero turnover (missing valid turnover), only 2 valid days
        conn.execute("INSERT INTO industry_definitions VALUES(?,?,?,?)", (dates[-1], "sw", "X1006", "缺日行业"))
        for idx in range(21, 25):
            code = f"{idx:06d}"
            conn.execute("INSERT INTO securities VALUES(?,?)", (code, f"N{code}"))
            conn.execute("INSERT INTO stock_industries VALUES(?,?,?)", (dates[-1], code, "X100601"))
            for offset, d in enumerate(dates):
                if offset in (25, 26, 27):
                    amt, close = 0.0, 10.0  # No valid turnover on 3 of last 5 days
                elif offset in (28, 29):
                    amt, close = 500.0, 10.45  # Valid positive turnover on only 2 days
                else:
                    amt, close = 150.0, 10.0
                conn.execute("INSERT INTO daily_bars VALUES(?,?,?,?,?,?,?)", (code, d, 10.0, 10.5, 9.5, close, amt))
        # Also zero out 1 of 4 stocks on latest day in X1001 -> coverage drops to 3/4 = 0.75 < 0.90
        conn.execute("UPDATE daily_bars SET amount=0.0 WHERE code='000004' AND trade_date=?", (dates[-1],))
        conn.commit()
        conn.close()

        result = calculate_turnover_candidates("2026-06-30", self.db_path, self.config)
        inflow_codes = {r["sw_code"] for r in result["inflow_candidates"]}
        # X1006 only has 2 valid days in last 5 -> must NOT pass >=3 positive days gate
        self.assertNotIn("X1006", inflow_codes)
        # X1001 now only has 3/4 positive-turnover stocks on latest day -> coverage 75% < 90% -> excluded
        self.assertNotIn("X1001", inflow_codes)

        # Lower coverage gate to inspect X1001 directly: effective=3, effective_cap=1/3, zero-amount stock excluded
        relaxed = copy.deepcopy(self.config)
        relaxed["turnover"]["minimum_data_coverage"] = 0.70
        res2 = calculate_turnover_candidates("2026-06-30", self.db_path, relaxed)
        x1 = next(r for r in res2["inflow_candidates"] if r["sw_code"] == "X1001")
        self.assertEqual(x1["effective_members"], 3)
        self.assertAlmostEqual(x1["cmf_weight_cap_effective"], 0.3333, places=4)
        self.assertNotIn("000004", [s["code"] for s in x1["top_stocks"]])

    def test_concentration_penalized_flag_matches_direction(self):
        # Make X1001 (inflow) and X1002 (outflow) both have Top1 > 45% on latest day
        conn = sqlite3.connect(self.db_path)
        conn.execute("UPDATE daily_bars SET amount=1200.0 WHERE code='000001' AND trade_date='2026-06-30'")
        conn.execute("UPDATE daily_bars SET amount=1400.0 WHERE code='000005' AND trade_date='2026-06-30'")
        conn.commit()
        conn.close()
        result = calculate_turnover_candidates("2026-06-30", self.db_path, self.config)
        x1 = next(r for r in result["inflow_candidates"] if r["sw_code"] == "X1001")
        x2 = next(r for r in result["outflow_candidates"] if r["sw_code"] == "X1002")
        self.assertTrue(x1["concentrated"])
        self.assertTrue(x1["concentration_penalized"])
        self.assertEqual(x1["cmf_weight_cap_effective"], 0.25)
        self.assertTrue(x2["concentrated"])
        self.assertFalse(x2["concentration_penalized"])

    def test_stock_margin_t_minus_1_requires_confirmed_previous_trading_day(self):
        trade_dates = ["2026-07-01", "2026-07-02", "2026-07-03", "2026-07-06", "2026-07-07"]
        stock = {"amount": 1_000_000.0, "amount_ratio_20d": 1.2}
        # Confirmed T-1 (2026-07-06 on trade_date 2026-07-07 across weekend)
        res_t1 = classify_stock_capital(
            stock,
            [
                {"trade_date": "2026-07-03", "financing_balance": 100.0},
                {"trade_date": "2026-07-06", "financing_balance": 105.0},
            ],
            self.config,
            trade_dates=trade_dates,
        )
        self.assertEqual(res_t1["margin_lag_trade_days"], 1)
        self.assertTrue(res_t1["margin_is_t_minus_1"])

        # Stale T-2 (2026-07-03 on trade_date 2026-07-07) must NOT be marked T-1
        res_t2 = classify_stock_capital(
            stock,
            [
                {"trade_date": "2026-07-02", "financing_balance": 100.0},
                {"trade_date": "2026-07-03", "financing_balance": 105.0},
            ],
            self.config,
            trade_dates=trade_dates,
        )
        self.assertEqual(res_t2["margin_lag_trade_days"], 2)
        self.assertFalse(res_t2["margin_is_t_minus_1"])

        # Same-day T0 must NOT be marked T-1
        res_t0 = classify_stock_capital(
            stock,
            [
                {"trade_date": "2026-07-06", "financing_balance": 100.0},
                {"trade_date": "2026-07-07", "financing_balance": 105.0},
            ],
            self.config,
            trade_dates=trade_dates,
        )
        self.assertEqual(res_t0["margin_lag_trade_days"], 0)
        self.assertFalse(res_t0["margin_is_t_minus_1"])

    def test_sw_l2_flow_map_covers_all_industries_including_neutral(self):
        flow_map = calculate_sw_l2_flow_map("2026-06-30", self.db_path, self.config)
        self.assertEqual(set(flow_map), {"潜伏流入", "放量派发", "缩量洗盘", "退潮失血", "平稳对照"})
        self.assertEqual(flow_map["潜伏流入"]["flow_direction"], "INFLOW")
        self.assertEqual(flow_map["潜伏流入"]["flow_state"], "EARLY_INFLOW")
        self.assertEqual(flow_map["放量派发"]["flow_direction"], "OUTFLOW")
        self.assertEqual(flow_map["放量派发"]["flow_state"], "DISTRIBUTION")
        self.assertEqual(flow_map["缩量洗盘"]["flow_direction"], "NEUTRAL")
        self.assertEqual(flow_map["缩量洗盘"]["flow_state"], "NEUTRAL")
        self.assertIsNone(flow_map["缩量洗盘"]["flow_score"])
        self.assertEqual(flow_map["退潮失血"]["flow_state"], "RETREAT_OUTFLOW")

    def test_sw_l2_flow_map_requires_exact_trade_date_by_default(self):
        # Latest bar in test DB is 2026-06-30; requesting a missing future date must NOT silently return 2026-06-30
        self.assertEqual(calculate_sw_l2_flow_map("2026-07-03", self.db_path, self.config), {})
        # Explicit opt-out still allows fallback when desired
        fallback = calculate_sw_l2_flow_map("2026-07-03", self.db_path, self.config, require_exact_date=False)
        self.assertIn("潜伏流入", fallback)
        self.assertEqual(fallback["潜伏流入"]["trade_date"], "2026-06-30")

    def test_sw_l2_flow_map_marks_base_gate_failures_as_quality_filtered(self):
        # Set X1003's latest-day bars to zero amount for 2 of 4 members -> coverage 50% < 90% -> base_ok=False
        conn = sqlite3.connect(self.db_path)
        conn.execute("UPDATE daily_bars SET amount=0.0 WHERE code IN ('000009','000010') AND trade_date='2026-06-30'")
        conn.commit()
        conn.close()
        flow_map = calculate_sw_l2_flow_map("2026-06-30", self.db_path, self.config)
        self.assertFalse(flow_map["缩量洗盘"]["base_ok"])
        self.assertEqual(flow_map["缩量洗盘"]["flow_direction"], "FILTERED")
        self.assertEqual(flow_map["缩量洗盘"]["flow_state"], "QUALITY_FILTERED")

    def test_universe_members_excludes_non_eligible_st_from_coverage_denominator(self):
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "CREATE TABLE universe_members(trade_date TEXT, code TEXT, eligible INTEGER, exclusion_reason TEXT)"
        )
        # Mark all 20 existing stocks as eligible=1 on snapshot 2026-06-30
        for idx in range(1, 21):
            conn.execute("INSERT INTO universe_members VALUES('2026-06-30', ?, 1, NULL)", (f"{idx:06d}",))
        # Add 2 ST stocks (eligible=0, no daily bars) to X1001; without filtering, coverage would drop to 4/6 = 66.7% < 90%
        for st_code in ("090001", "090002"):
            conn.execute("INSERT INTO securities VALUES(?, ?)", (st_code, f"ST{st_code}"))
            conn.execute("INSERT INTO stock_industries VALUES('2026-06-30', ?, 'X100101')", (st_code,))
            conn.execute("INSERT INTO universe_members VALUES('2026-06-30', ?, 0, 'ST')", (st_code,))
        conn.commit()
        conn.close()

        result = calculate_turnover_candidates("2026-06-30", self.db_path, self.config)
        x1 = next(row for row in result["inflow_candidates"] if row["sw_code"] == "X1001")
        self.assertEqual(x1["member_count"], 4)
        self.assertEqual(x1["effective_members"], 4)
        self.assertEqual(x1["data_coverage"], 1.0)
        self.assertTrue(result["all_sectors"]["潜伏流入"]["base_ok"])

    def test_attach_sector_regime_overlays_read_only_without_mutating_scores(self):
        regime_db = Path(self.tempdir.name) / "market_regime.sqlite"
        conn = sqlite3.connect(regime_db)
        conn.executescript(
            """
            CREATE TABLE sector_daily_metrics(
                trade_date TEXT, block_kind TEXT, block_name TEXT,
                sector_phase TEXT, sector_health TEXT, sector_health_level INTEGER,
                sector_health_score REAL, sector_policy_tier TEXT, short_pulse INTEGER,
                data_status TEXT, rank_20 INTEGER, rank_5 INTEGER,
                rank_pct_20 REAL, rank_pct_5 REAL,
                relative_strength_20 REAL, relative_strength_5 REAL, history_basis TEXT
            );
            """
        )
        conn.execute(
            "INSERT INTO sector_daily_metrics VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("2026-06-30", "industry_sw_l2", "潜伏流入", "转强", "转强延续", 1, 0.42, "B", 0, "READY", 8, 5, 0.08, 0.05, 6.5, 3.2, "point_in_time"),
        )
        conn.commit()
        conn.close()

        inflow_row = {"sw_code": "X1001", "sw_name": "潜伏流入", "flow_score": 78.5, "rank": 1}
        outflow_row = {"sw_code": "X1002", "sw_name": "放量派发", "flow_score": 71.0, "rank": 1}
        ctx = {
            "meta": {"trade_date": "2026-06-30"},
            "sectors": [inflow_row],
            "inflow_sectors": [inflow_row],
            "outflow_sectors": [outflow_row],
        }
        attach_sector_regime(ctx, state_db_path=regime_db)
        self.assertEqual(inflow_row["flow_score"], 78.5)
        self.assertEqual(inflow_row["rank"], 1)
        self.assertEqual(inflow_row["sector_regime"]["sector_phase"], "转强")
        self.assertEqual(inflow_row["sector_regime"]["rank_20"], 8)
        self.assertIsNone(outflow_row["sector_regime"])

    def test_main_order_reports_valid_count_and_missing_dates(self):
        rows = [
            {"trade_date": "2026-12-18", "main_net_inflow_ratio": -0.042},
        ]
        res = classify_main_order(
            rows,
            required_dates=["2026-12-16", "2026-12-17", "2026-12-18"],
        )
        self.assertFalse(res["recent_3d_complete"])
        self.assertEqual(res["recent_3d_valid_count"], 1)
        self.assertEqual(res["valid_sample_count"], 1)
        self.assertEqual(res["missing_recent_3d_dates"], ["2026-12-16", "2026-12-17"])

    def test_inflow_exposes_same_dir_days_5d_and_consecutive_days_separately(self):
        result = calculate_turnover_candidates("2026-06-30", self.db_path, self.config)
        for item in result["inflow_candidates"] + result["outflow_candidates"]:
            self.assertIn("same_dir_days_5d", item)
            self.assertIn("consecutive_days", item)
            self.assertEqual(item["persistence_days"], item["same_dir_days_5d"])
            self.assertLessEqual(item["consecutive_days"], item["same_dir_days_5d"])
            self.assertGreaterEqual(item["consecutive_days"], 0)


if __name__ == "__main__":
    unittest.main()
