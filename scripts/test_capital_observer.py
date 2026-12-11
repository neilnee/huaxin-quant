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
    build_threshold_reference,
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
        self.assertTrue(any(row["state"] == "早期潜伏" for row in reference["state_rules"]))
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


if __name__ == "__main__":
    unittest.main()
