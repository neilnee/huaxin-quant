#!/usr/bin/env python3
"""Unit tests for D6 analytics and scripts/weekly_review.py."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from scripts.report_analytics import (
    compute_concept_overlap,
    compute_event_mainline_retention,
)
from scripts.weekly_review import iso_week_label, publish, split_recent_weeks


class WeeklyReviewTests(unittest.TestCase):
    def test_iso_week_label_and_split_recent_weeks(self):
        dates = [
            "2026-12-01", "2026-12-04",
            "2026-12-07", "2026-12-11",
            "2026-12-14", "2026-12-15", "2026-12-18",
        ]
        self.assertEqual(iso_week_label("2026-12-18"), "2026-W51")
        info = split_recent_weeks(dates, "2026-12-18")
        self.assertEqual(info["iso_week"], "2026-W51")
        self.assertEqual(info["current_week_dates"], ["2026-12-14", "2026-12-15", "2026-12-18"])
        self.assertEqual(info["prev_week_end"], "2026-12-11")
        self.assertEqual(len(info["prior_weeks"]), 2)
        self.assertEqual(info["prior_weeks"][0]["start"], "2026-12-07")

    def test_d6_event_retention_and_concept_overlap_and_weekly_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mdb = root / "market_data.sqlite"
            rdb = root / "market_regime.sqlite"
            sdb = root / "strategy_data.sqlite"
            mc_dir = root / "market_data_json"
            dash_dir = root / "dash"
            out_dir = root / "out"
            mc_dir.mkdir()
            (dash_dir / "202612").mkdir(parents=True)

            # Build market_data.sqlite with 2 days: 2026-12-17, 2026-12-18
            mc = sqlite3.connect(str(mdb))
            mc.executescript(
                """
                CREATE TABLE daily_bars(code TEXT, trade_date TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL, amount REAL);
                CREATE TABLE corporate_actions(code TEXT, ex_date TEXT);
                CREATE TABLE block_members(snapshot_date TEXT, block_kind TEXT, block_name TEXT, code TEXT);
                CREATE TABLE industry_definitions(snapshot_date TEXT, industry_system TEXT, industry_code TEXT, industry_name TEXT, source_section TEXT);
                CREATE TABLE stock_industries(snapshot_date TEXT, code TEXT, tdx_industry_code TEXT, sw_industry_code TEXT);
                """
            )
            for d in ("2026-12-17", "2026-12-18"):
                mc.execute("INSERT INTO daily_bars VALUES('IDX:000001',?,100,101,99,100,1000,1000)", (d,))
            # 000001 shared core (+5% on 12-18), 000002 only in gnA (+4%), 000003 only in gnB (-1%)
            mc.execute("INSERT INTO daily_bars VALUES('000001','2026-12-17',10,10,10,10.0,100,1000)")
            mc.execute("INSERT INTO daily_bars VALUES('000001','2026-12-18',10,10.6,10,10.5,100,1000)")
            mc.execute("INSERT INTO daily_bars VALUES('000002','2026-12-17',10,10,10,10.0,100,1000)")
            mc.execute("INSERT INTO daily_bars VALUES('000002','2026-12-18',10,10.5,10,10.4,100,1000)")
            mc.execute("INSERT INTO daily_bars VALUES('000003','2026-12-17',10,10,10,10.0,100,1000)")
            mc.execute("INSERT INTO daily_bars VALUES('000003','2026-12-18',10,10,9.8,9.9,100,1000)")
            for d in ("2026-12-17", "2026-12-18"):
                mc.execute("INSERT INTO block_members VALUES(?,'gn','概念甲','000001')", (d,))
                mc.execute("INSERT INTO block_members VALUES(?,'gn','概念甲','000002')", (d,))
                mc.execute("INSERT INTO block_members VALUES(?,'gn','概念乙','000001')", (d,))
                mc.execute("INSERT INTO block_members VALUES(?,'gn','概念乙','000003')", (d,))
            mc.commit()
            mc.close()

            # Build market_context_261217.json and 261218.json
            ctx17 = {
                "market_state": {"label": "修复期", "candidate_state": "RECOVERY_WATCH"},
                "market_state_explainer": {"current": {"metrics": [{"label": "广度分", "value": 49.0}]}},
                "market_liquidity": {"turnover_ratio_5_20": 0.9},
                "daily_mainline": {
                    "status": "clear",
                    "name": "测试主线",
                    "strong_blocks": [{"block_type": "gn", "block_name": "概念甲"}],
                    "strong_stocks": [{"code": "000001"}],
                },
                "sector_rankings": {"gn": [{"block_name": "概念甲"}, {"block_name": "概念乙"}]},
                "sector_leaders": {"gn": {"概念甲": [{"code": "000001"}, {"code": "000002"}], "概念乙": [{"code": "000001"}, {"code": "000003"}]}},
            }
            ctx18 = dict(ctx17)
            (mc_dir / "market_context_261217.json").write_text(json.dumps(ctx17, ensure_ascii=False), encoding="utf-8")
            (mc_dir / "market_context_261218.json").write_text(json.dumps(ctx18, ensure_ascii=False), encoding="utf-8")

            # D6 event retention check
            ev_res = compute_event_mainline_retention(
                "2026-12-18",
                market_data_db=mdb,
                market_context_dir=mc_dir,
                lookback_days=5,
                horizons=(1, 3),
            )
            self.assertEqual(len(ev_res["events"]), 2)
            ev17 = ev_res["events"][0]
            self.assertEqual(ev17["horizons"]["T+1"]["status"], "matured")
            self.assertEqual(ev17["horizons"]["T+1"]["core_median_return_pct"], 5.0)
            self.assertEqual(ev17["horizons"]["T+1"]["ex_core_median_return_pct"], 4.0)
            self.assertEqual(ev17["horizons"]["T+3"]["status"], "pending")

            # D6 concept overlap check
            ov = compute_concept_overlap("2026-12-18", market_data_db=mdb, market_context_dir=mc_dir, top_n=5)
            self.assertEqual(ov["concept_count"], 2)
            self.assertEqual(ov["union_member_count"], 3)
            self.assertEqual(ov["shared_member_count"], 1)
            self.assertEqual(ov["top3_total_slots"], 4)
            self.assertEqual(ov["top3_unique_count"], 3)
            self.assertEqual(ov["strong_stock_summed_count"], 3)
            self.assertEqual(ov["strong_stock_unique_count"], 2)
            self.assertEqual(ov["top_pairs"][0]["shared_top3"], 1)

            # Empty regime & strategy dbs for graceful publish test
            sqlite3.connect(str(rdb)).close()
            sqlite3.connect(str(sdb)).close()
            out_path = publish(
                "2026-12-18",
                output_root=out_dir,
                market_data_db=mdb,
                market_regime_db=rdb,
                strategy_db=sdb,
                market_context_dir=mc_dir,
                dashboard_data_dir=dash_dir,
            )
            self.assertEqual(out_path.name, "2026-W51_weekly.md")
            text = out_path.read_text(encoding="utf-8")
            self.assertIn("2026-W51", text)
            self.assertIn("测试主线", text)
            self.assertIn("强势概念重合度去重", text)


if __name__ == "__main__":
    unittest.main()
