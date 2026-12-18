#!/usr/bin/env python3
"""Unit tests for deterministic D2-D5 analytics in scripts/report_analytics.py."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from scripts.report_analytics import (
    compute_breakout_ecosystem,
    compute_industry_structure_density,
    compute_sector_roll_attribution,
    compute_vcp_lifecycle_migration,
)


def _create_fixture_dbs(root: Path) -> tuple[Path, Path, Path]:
    mdb = root / "market_data.sqlite"
    rdb = root / "market_regime.sqlite"
    sdb = root / "strategy_data.sqlite"

    # 25 synthetic trading dates: 2026-06-01 .. 2026-06-25
    dates = [f"2026-06-{d:02d}" for d in range(1, 26)]

    # 1. market_data.sqlite
    mc = sqlite3.connect(str(mdb))
    mc.executescript(
        """
        CREATE TABLE daily_bars(code TEXT, trade_date TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL, amount REAL);
        CREATE TABLE corporate_actions(code TEXT, ex_date TEXT);
        CREATE TABLE industry_definitions(snapshot_date TEXT, industry_system TEXT, industry_code TEXT, industry_name TEXT, source_section TEXT);
        CREATE TABLE stock_industries(snapshot_date TEXT, code TEXT, tdx_industry_code TEXT, sw_industry_code TEXT);
        """
    )
    for d in dates:
        mc.execute("INSERT INTO daily_bars VALUES('IDX:000001',?,100,101,99,100,1000,1000)", (d,))
    # 000001 breaks out on 2026-06-20 at close=10.0, pivot=9.8
    # T+1 (06-21): close=10.5 (pos, held), T+3 (06-23): close=11.0, T+5 (06-25): close=10.2
    prices_1 = {d: (10.0, 10.0) for d in dates}
    prices_1["2026-06-20"] = (9.9, 10.0)
    prices_1["2026-06-21"] = (10.1, 10.5)
    prices_1["2026-06-22"] = (10.3, 10.8)
    prices_1["2026-06-23"] = (10.6, 11.0)
    prices_1["2026-06-24"] = (10.1, 10.4)
    prices_1["2026-06-25"] = (9.9, 10.2)
    # 000002 breaks out on 2026-06-23 at close=20.0, pivot=19.5
    # T+1 (06-24): low=18.5, close=19.0 (neg, broke pivot), T+3 pending
    prices_2 = {d: (20.0, 20.0) for d in dates}
    prices_2["2026-06-23"] = (19.6, 20.0)
    prices_2["2026-06-24"] = (18.5, 19.0)
    prices_2["2026-06-25"] = (18.8, 19.2)
    # 000003 flat benchmark stock
    for d in dates:
        l1, c1 = prices_1[d]
        l2, c2 = prices_2[d]
        mc.execute("INSERT INTO daily_bars VALUES('000001',?,?,?, ?,?,100,1000)", (d, c1, c1, l1, c1))
        mc.execute("INSERT INTO daily_bars VALUES('000002',?,?,?, ?,?,100,1000)", (d, c2, c2, l2, c2))
        mc.execute("INSERT INTO daily_bars VALUES('000003',?,10,10,10,10,100,1000)", (d,))
    mc.execute("INSERT INTO corporate_actions VALUES('000002','2026-06-24')")
    mc.execute("INSERT INTO industry_definitions VALUES('2026-06-25','sw','X10','机械设备','TDX')")
    mc.execute("INSERT INTO industry_definitions VALUES('2026-06-25','sw','X1001','通用设备','TDX')")
    mc.execute("INSERT INTO industry_definitions VALUES('2026-06-25','sw','X20','食品饮料','TDX')")
    mc.execute("INSERT INTO industry_definitions VALUES('2026-06-25','sw','X2001','食品加工','TDX')")
    mc.execute("INSERT INTO stock_industries VALUES('2026-06-25','000001','T1','X100101')")
    mc.execute("INSERT INTO stock_industries VALUES('2026-06-25','000002','T2','X200101')")
    mc.commit()
    mc.close()

    # 2. market_regime.sqlite
    rc = sqlite3.connect(str(rdb))
    rc.executescript(
        """
        CREATE TABLE sector_daily_metrics(
            trade_date TEXT, block_kind TEXT, block_name TEXT, member_count INTEGER,
            rank_20 INTEGER, return_5 REAL, relative_strength_5 REAL,
            return_20 REAL, relative_strength_20 REAL,
            above_ma20_ratio REAL, advance_ratio REAL, advance_ratio_5 REAL,
            sector_phase TEXT, sector_health TEXT
        );
        """
    )
    for d in dates:
        rank = 2 if d == "2026-06-25" else (20 if d == "2026-06-20" else 15)
        r5 = 0.0 if d == "2026-06-25" else (-15.0 if d == "2026-06-05" else 1.0)
        rs5 = 0.9 if d == "2026-06-25" else (-3.0 if d == "2026-06-05" else 0.2)
        rc.execute(
            "INSERT INTO sector_daily_metrics VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (d, "industry_sw_l1", "机械设备", 100, rank, r5, rs5, 10.0, 4.0, 70.0, 50.0, 55.0, "转强", "转强延续"),
        )
        rc.execute(
            "INSERT INTO sector_daily_metrics VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (d, "industry_sw_l1", "食品饮料", 50, 8, 2.0, 1.5, 5.0, 1.0, 60.0, 45.0, 50.0, "观察", "温和改善"),
        )
    rc.commit()
    rc.close()

    # 3. strategy_data.sqlite
    sc = sqlite3.connect(str(sdb))
    sc.executescript(
        """
        CREATE TABLE strategy_documents(document_id TEXT PRIMARY KEY, module TEXT, trade_date TEXT, strategy_version TEXT, payload_json TEXT);
        CREATE TABLE current_documents(module TEXT, trade_date TEXT, document_id TEXT);
        """
    )
    def _put(mod: str, tdate: str, ver: str, payload: dict) -> None:
        doc_id = f"{mod}:{tdate}"
        sc.execute(
            "INSERT INTO strategy_documents VALUES(?,?,?,?,?)",
            (doc_id, mod, tdate, ver, json.dumps(payload, ensure_ascii=False)),
        )
        sc.execute("INSERT INTO current_documents VALUES(?,?,?)", (mod, tdate, doc_id))

    _put("signal_plan", "2026-06-20", "model4_signal_window_v1", {
        "signals": [{
            "code": "000001", "name": "股票甲", "signal_type": "BREAKOUT",
            "breakout_date": "2026-06-20", "close": 10.0, "structure_pivot": 9.8,
            "strategy_version": "model4_signal_window_v1",
        }]
    })
    _put("signal_plan", "2026-06-23", "model4_signal_window_v1", {
        "signals": [{
            "code": "000002", "name": "股票乙", "signal_type": "BREAKOUT",
            "breakout_date": "2026-06-23", "close": 20.0, "structure_pivot": 19.5,
            "strategy_version": "model4_signal_window_v1",
        }]
    })
    _put("signal_plan", "2026-06-24", "model4_signal_window_v1", {
        "signals": [{
            "code": "000002", "name": "股票乙", "signal_type": "BREAKOUT",
            "breakout_date": "2026-06-23", "close": 19.0, "structure_pivot": 19.5,
            "strategy_version": "model4_signal_window_v1",
        }]
    })
    _put("signal_plan", "2026-06-25", "model4_signal_window_v1", {
        "signals": [{
            "code": "000002", "name": "股票乙", "signal_type": "RETEST",
            "breakout_date": "2026-06-23", "close": 19.2, "structure_pivot": 19.5,
            "strategy_version": "model4_signal_window_v1",
        }]
    })
    _put("bloom", "2026-06-24", "model4_bloom_signal_v7", {
        "sections": {
            "active": [
                {"code": "000001", "name": "股票甲", "bloom_status": "EARLY", "model2_stage": "VCP_EARLY", "days_tracked": 3},
                {"code": "000002", "name": "股票乙", "bloom_status": "FORMING", "model2_stage": "VCP_FORMING", "days_tracked": 8},
                {"code": "000003", "name": "股票丙", "bloom_status": "EARLY", "model2_stage": "VCP_EARLY", "days_tracked": 2},
            ],
            "post_breakout": [],
            "new_entries": [],
            "cooldown": [],
            "exits": [],
            "data_issues": [],
            "risk_blocked": [],
        }
    })
    _put("bloom", "2026-06-25", "model4_bloom_signal_v7", {
        "sections": {
            "active": [
                {"code": "000001", "name": "股票甲", "bloom_status": "FORMING", "model2_stage": "VCP_FORMING", "days_tracked": 4},
                {"code": "000002", "name": "股票乙", "bloom_status": "MATURE", "model2_stage": "VCP_TIGHT", "days_tracked": 9},
                {"code": "000004", "name": "股票丁", "bloom_status": "EARLY", "model2_stage": "VCP_EARLY", "days_tracked": 1},
                {"code": "000005", "name": "股票戊", "bloom_status": "FORMING", "model2_stage": "VCP_FORMING", "days_tracked": 5},
            ],
            "post_breakout": [],
            "new_entries": [{"code": "000004"}],
            "cooldown": [{"code": "000003"}],
            "exits": [],
            "data_issues": [],
            "risk_blocked": [],
        }
    })
    sc.commit()
    sc.close()
    return mdb, rdb, sdb


class ReportAnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mdb, self.rdb, self.sdb = _create_fixture_dbs(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_d5_sector_roll_attribution_matches_20d_rollout(self):
        res = compute_sector_roll_attribution("2026-06-25", market_regime_db=self.rdb)
        self.assertEqual(res["roll_out_date"], "2026-06-05")
        self.assertEqual(res["prev_5d_date"], "2026-06-20")
        mach = res["by_kind"]["industry_sw_l1"]["机械设备"]
        self.assertEqual(mach["rank_20"], 2)
        self.assertEqual(mach["rank_20_improve_5d"], 18)
        self.assertEqual(mach["rs_5"], 0.9)
        self.assertEqual(mach["roll_out_rs_5"], -3.0)

    def test_d2_breakout_ecosystem_tracks_matured_pending_and_ex_date(self):
        res = compute_breakout_ecosystem(
            "2026-06-25",
            strategy_db=self.sdb,
            market_data_db=self.mdb,
            market_regime_db=self.rdb,
            lookback_days=10,
            horizons=(1, 3, 5),
        )
        self.assertEqual(res["event_count"], 2)
        self.assertEqual(res["ex_date_crossed_count"], 1)
        self.assertEqual(res["today_counts"]["new_breakouts"], 0)
        self.assertEqual(res["today_counts"]["breakout_to_retest"], 1)
        self.assertEqual(res["today_counts"]["fell_below_pivot"], 1)
        t1 = res["horizons"]["T+1"]
        self.assertEqual(t1["matured_count"], 2)
        self.assertEqual(t1["pending_count"], 0)
        self.assertEqual(t1["positive_count"], 1)
        self.assertEqual(t1["hold_pivot_count"], 1)
        self.assertEqual(t1["worst_sample"]["code"], "000002")
        self.assertEqual(t1["worst_sample"]["return_pct"], -5.0)
        t3 = res["horizons"]["T+3"]
        self.assertEqual(t3["matured_count"], 1)
        self.assertEqual(t3["pending_count"], 1)
        t5 = res["horizons"]["T+5"]
        self.assertEqual(t5["matured_count"], 1)
        self.assertEqual(t5["pending_count"], 1)

    def test_d3_vcp_lifecycle_migration_separates_new_entries_and_reentries(self):
        res = compute_vcp_lifecycle_migration(
            "2026-06-24",
            "2026-06-25",
            strategy_db=self.sdb,
            market_data_db=self.mdb,
            market_regime_db=self.rdb,
        )
        self.assertEqual(res["start_total"], 3)
        self.assertEqual(res["end_total"], 4)
        self.assertEqual(res["net_change"], 1)
        self.assertEqual(res["retained_count"], 2)
        self.assertEqual(res["only_end_count"], 2)
        self.assertEqual(res["only_start_count"], 1)
        self.assertEqual(res["bloom_new_entry_events"], 1)
        self.assertEqual(res["reentry_count"], 1)
        self.assertEqual(res["key_flows"]["early_to_forming"], 1)
        self.assertEqual(res["key_flows"]["forming_to_mature_tight"], 1)
        self.assertEqual(res["key_flows"]["to_exit_or_cooldown"], 1)

    def test_d4_industry_structure_density_computes_denominators(self):
        vcp_items = [
            {"code": "000001", "model2_stage": "VCP_FORMING"},
            {"code": "000002", "model2_stage": "VCP_TIGHT"},
        ]
        sig_items = [
            {"code": "000001", "sector_eligible": True},
            {"code": "000002", "sector_eligible": False},
        ]
        res = compute_industry_structure_density(
            "2026-06-25",
            vcp_items,
            sig_items,
            market_regime_db=self.rdb,
            market_data_db=self.mdb,
            all_a_valid_count=150,
            quant_scan_total=80,
        )
        self.assertEqual(res["total_vcp"], 2)
        self.assertEqual(res["all_a_valid_count"], 150)
        self.assertEqual(res["quant_scan_total"], 80)
        by_name = {r["sw_l1_name"]: r for r in res["industries"]}
        self.assertEqual(by_name["食品饮料"]["vcp_density_pct"], 2.0)
        self.assertEqual(by_name["机械设备"]["vcp_density_pct"], 1.0)
        self.assertEqual(by_name["机械设备"]["signal_eligible_count"], 1)


if __name__ == "__main__":
    unittest.main()
