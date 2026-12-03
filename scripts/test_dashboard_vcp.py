#!/usr/bin/env python3
"""Regression tests for historical VCP dashboard publishing."""

import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import dashboard_vcp
from scripts.data.strategy_data_store import connect, save_quant


class DashboardVcpIndustryContextTests(unittest.TestCase):
    def quant_db(self, date, results=()):
        conn = connect(":memory:")
        self.addCleanup(conn.close)
        save_quant(conn, {"meta": {"run_date": date}, "results": list(results)})
        return conn

    def test_list_orders_only_by_displayed_score_without_status_priority(self):
        rows = [
            {"code": "000001", "bloom_status": "TRIGGERED", "structure_score": 60},
            {"code": "000002", "bloom_status": "MATURE", "structure_score": 70},
            {"code": "000003", "bloom_status": "FORMING", "structure_score": 90},
            {"code": "000004", "bloom_status": "EARLY", "structure_score": ""},
            {"code": "000005", "bloom_status": "EARLY", "structure_score": 0},
            {"code": "000006", "bloom_status": "RISK_BLOCKED", "structure_score": 90},
        ]
        post = [{"code": "000007", "structure_score": 100, "structure_breakout_score": 80}]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bloom = {"summary": {"date": "2026-10-08"}, "sections": {"active": rows, "post_breakout": post}}
            (root / "bloom_input_261008.json").write_text(json.dumps(bloom), encoding="utf-8")
            with patch.object(dashboard_vcp, "BLOOM_INPUT_DIR", root), patch.object(
                dashboard_vcp, "connect_strategy_db", return_value=self.quant_db("2026-10-08")
            ), patch.object(dashboard_vcp, "realized_events_for_date", return_value=[]), patch.object(
                dashboard_vcp, "load_industry_context", return_value={}
            ), patch.object(dashboard_vcp, "load_pool_sources", return_value={}):
                result = dashboard_vcp.build_context("261008")
        self.assertEqual([row["code"] for row in result["candidates"]],
                         ["000003", "000006", "000007", "000002", "000001", "000005", "000004"])

    def test_compact_candidate_keeps_prior_breakout_reference(self):
        quant = {
            "prior_breakout_bonus_score": 47,
            "prior_breakout_bonus_reasons": ["前序突破", "强势整理形成新VCP"],
            "prior_breakout_context_tag": "之前已有突破并强势整理",
        }

        result = dashboard_vcp.compact_candidate({}, quant, {})

        self.assertEqual(result["prior_breakout_bonus_score"], 47)
        self.assertEqual(result["prior_breakout_bonus_reasons"], ["前序突破", "强势整理形成新VCP"])
        self.assertEqual(result["prior_breakout_context_tag"], "之前已有突破并强势整理")

    def test_compact_candidate_keeps_standard_and_extension_contractions_separate(self):
        quant = {
            "structure_stage": "VCP_EARLY",
            "contraction_count": 1,
            "contraction_group": [{"start_date": "2026-07-27", "end_date": "2026-07-30"}],
            "contraction_extension_tags": [
                "CONFIRMED_RESET_CONTRACTION", "TERMINAL_MICRO_CONTRACTION",
            ],
            "contraction_extension_score": 12,
            "contraction_extensions": [
                {"type": "CONFIRMED_RESET_CONTRACTION", "start_date": "2026-07-16", "end_date": "2026-07-20"},
                {"type": "TERMINAL_MICRO_CONTRACTION", "start_date": "2026-07-31", "end_date": "2026-08-03"},
            ],
        }

        result = dashboard_vcp.compact_candidate({}, quant, {})

        self.assertEqual(result["contraction_count"], 1)
        self.assertEqual(len(result["contractions"]), 1)
        self.assertEqual(len(result["contraction_extensions"]), 2)
        self.assertEqual(result["contraction_extension_score"], 12)

    def test_compact_candidate_defaults_missing_extension_fields_for_old_history(self):
        result = dashboard_vcp.compact_candidate(
            {"contraction_count": "2"},
            {"contraction_group": [{"start_date": "2026-05-01"}]},
            {},
        )

        self.assertEqual(result["contraction_count"], "2")
        self.assertEqual(result["contraction_extension_tags"], [])
        self.assertEqual(result["contraction_extension_score"], 0)
        self.assertEqual(result["contraction_extensions"], [])

    def test_compact_candidate_trims_audit_traces_while_preserving_display_facts(self):
        quant = {
            "structure_score_details": {
                "strategy_version": "model2_quant_score_v10",
                "status": "COMPLETE",
                "total": 78.43,
                "extension_score_adjustments": [{"type": "TERMINAL_MICRO_CONTRACTION", "trial_score": 6}],
                "impulse": {
                    "status": "COMPLETE", "anchor_id": "a1", "base_date": "2026-08-07", "base_close": 6.55,
                    "peak_date": "2026-08-20", "peak_close": 7.6, "retention_raw": 0.55,
                    "retention_coefficient": 0.8, "quality": 67.2, "contribution": 16.1,
                    "metrics": {"gain_pct": 16.03, "up_volume_ratio": 4.59, "up_down_volume_ratio": 1.75},
                    "indicator_scores": {"gain_pct": 50},
                },
                "impulse_evidence": {
                    "windows": [{"lookback_days": 60, "candidate_summaries": [{"big": True}]}],
                    "selected": {
                        "anchor": {"anchor_id": "a1", "base_idx": 100},
                        "group_round_numbers": [1, 2],
                        "price": {"advance_days": 9, "path_efficiency": 0.5},
                        "retention": {"current_close_retention_pct": 90.0, "post_group": {"big": True}},
                        "episodes": [{"huge": True}],
                        "candidate_summaries": [{"huge": True}],
                    },
                },
                "terminal_micro": {"status": "COMPLETE", "score": 6, "checks": {"support_held": True}, "candidates": [{"huge": True}]},
                "contraction_quality": {"status": "COMPLETE", "score": 6, "checks": {"low_rising": True}, "rounds": [{"huge": True}]},
            },
            "contraction_group": [{
                "start_date": "2026-08-21", "end_date": "2026-08-27", "start_close": 7.6, "end_close": 7.13,
                "close_pullback_pct": -6.18, "duration_days": 5, "avg_volume": 1000, "recovery_pct": 3.2,
                "historical_trend_ma120": 6.1,
            }],
        }
        industry = {
            "sw_l2_name": "银行",
            "sector": {"block_name": "银行", "sector_phase": "主线", "rank_20": "1", "relative_strength_20": "5.2", "daily_score": "99"},
        }

        result = dashboard_vcp.compact_candidate({}, quant, industry)
        details = result["structure_score_details"]

        self.assertEqual(details["impulse"]["anchor_id"], "a1")
        self.assertNotIn("indicator_scores", details["impulse"])
        self.assertNotIn("windows", details["impulse_evidence"])
        selected = details["impulse_evidence"]["selected"]
        self.assertEqual(selected, {
            "anchor": {"anchor_id": "a1"},
            "group_round_numbers": [1, 2],
            "price": {"advance_days": 9},
            "retention": {"current_close_retention_pct": 90.0},
        })
        self.assertNotIn("candidates", details["terminal_micro"])
        self.assertNotIn("rounds", details["contraction_quality"])
        self.assertNotIn("historical_trend_ma120", result["contractions"][0])
        self.assertNotIn("daily_score", result["sector"])
        self.assertEqual(result["sector"]["sector_phase"], "主线")

    def test_compact_candidate_keeps_destructive_reset_rebuild_audit_separate(self):
        quant = {
            "structure_stage": "TREND_REBUILD",
            "contraction_count": 0,
            "contraction_group": [],
            "destructive_reset": {"peak_date": "2026-07-01", "low_date": "2026-07-20"},
            "destructive_reset_rebuild_ready": False,
            "rebuild_contraction_count": 1,
            "rebuild_contraction_group": [{"start_date": "2026-08-13"}],
        }

        result = dashboard_vcp.compact_candidate({}, quant, {})

        self.assertEqual(result["contractions"], [])
        self.assertEqual(result["rebuild_contraction_count"], 1)
        self.assertEqual(len(result["rebuild_contractions"]), 1)
        self.assertFalse(result["destructive_reset_rebuild_ready"])
        self.assertEqual(result["bloom_status"], "TREND_REBUILD")
        self.assertEqual(result["bloom_signal"], "NONE")
        self.assertIn("尚不计入正式 VCP", result["watch_reason"])
        self.assertIn("MA20 站上 MA60", result["next_watch_point"])
        self.assertEqual(result["llm_insight"], "")

    def test_same_day_pool_source_is_exposed_for_vcp_detail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (root / "pool_260811.csv").open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=["股票代码", "pool_channel"])
                writer.writeheader()
                writer.writerow({"股票代码": '="002517"', "pool_channel": "BOTH"})
            with patch.object(dashboard_vcp, "POOL_DIR", root):
                result = dashboard_vcp.load_pool_sources("260811")

        self.assertEqual(result["002517"]["source_label"], "双通道")
        self.assertEqual(result["002517"]["source_tone"], "both")

    def test_plan_hit_does_not_add_a_vcp_display_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bloom_dir = root / "bloom"
            bloom_dir.mkdir()
            bloom = {
                "summary": {"date": "2026-08-10", "status_dist": {"COOLDOWN": 1}},
                "sections": {
                    "active": [],
                    "cooldown": [{
                        "code": "603882", "name": "金域医学", "bloom_status": "COOLDOWN",
                        "model2_setup_signal": "NONE", "structure_score": "62",
                    }],
                },
            }
            quant = {"results": [{
                "code": "603882", "name": "金域医学", "structure_stage": "VCP_FORMING",
                "setup_signal": "NONE", "structure_score": 62,
            }]}
            (bloom_dir / "bloom_input_260810.json").write_text(json.dumps(bloom, ensure_ascii=False), encoding="utf-8")
            event = {
                "code": "603882", "setup_type": "BREAKOUT_BUY", "entry_grade": "REGULAR",
                "plan_date": "2026-08-07",
            }
            with patch.object(dashboard_vcp, "BLOOM_INPUT_DIR", bloom_dir), patch.object(
                dashboard_vcp, "connect_strategy_db", return_value=self.quant_db("2026-08-10", quant["results"])
            ), patch.object(dashboard_vcp, "realized_events_for_date", return_value=[event]), patch.object(
                dashboard_vcp, "load_industry_context", return_value={}
            ):
                result = dashboard_vcp.build_context("260810")

        self.assertEqual(result["candidates"], [])
        self.assertEqual(result["summary"]["plan_hit_total"], 0)
        self.assertEqual(result["summary"]["status_dist"]["TRIGGERED"], 0)

    def test_native_trigger_can_be_annotated_with_previous_plan_hit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bloom_dir = root / "bloom"
            bloom_dir.mkdir()
            row = {
                "code": "603882", "name": "金域医学", "bloom_status": "TRIGGERED",
                "model2_setup_signal": "BREAKOUT_BUY", "structure_score": "62",
            }
            bloom = {
                "summary": {"date": "2026-08-10", "status_dist": {"TRIGGERED": 1}},
                "sections": {"active": [row]},
            }
            quant = {"results": [{
                "code": "603882", "name": "金域医学", "structure_stage": "VCP_FORMING",
                "setup_signal": "BREAKOUT_BUY", "structure_score": 62,
            }]}
            (bloom_dir / "bloom_input_260810.json").write_text(json.dumps(bloom, ensure_ascii=False), encoding="utf-8")
            event = {"code": "603882", "setup_type": "BREAKOUT_BUY", "plan_date": "2026-08-07"}
            with patch.object(dashboard_vcp, "BLOOM_INPUT_DIR", bloom_dir), patch.object(
                dashboard_vcp, "connect_strategy_db", return_value=self.quant_db("2026-08-10", quant["results"])
            ), patch.object(dashboard_vcp, "realized_events_for_date", return_value=[event]), patch.object(
                dashboard_vcp, "load_industry_context", return_value={}
            ):
                result = dashboard_vcp.build_context("260810")

        self.assertEqual(len(result["candidates"]), 1)
        self.assertTrue(result["candidates"][0]["previous_plan_hit"])
        self.assertEqual(result["candidates"][0]["bloom_status"], "TRIGGERED")
        self.assertEqual(result["summary"]["plan_hit_total"], 1)

    def test_post_breakout_section_is_published_as_separate_tracking_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bloom_dir = root / "bloom"
            bloom_dir.mkdir()
            row = {
                "code": "600547", "name": "山东黄金", "bloom_status": "COOLDOWN",
                "post_breakout_state": "POST_BREAKOUT_HOT", "structure_breakout_date": "2026-07-30",
                "structure_breakout_score": "81", "breakout_days": "15", "structure_score": "62",
            }
            bloom = {
                "summary": {"date": "2026-08-20", "status_dist": {"COOLDOWN": 1}},
                "sections": {"active": [], "post_breakout": [row]},
            }
            quant = {"results": [{
                "code": "600547", "name": "山东黄金", "structure_stage": "VCP_FORMING",
                "post_breakout_state": "POST_BREAKOUT_HOT", "structure_breakout_date": "2026-07-30",
                "structure_breakout_score": 81, "breakout_days": 15,
                "structure_breakout_level": 27.33, "structure_score": 62,
            }]}
            (bloom_dir / "bloom_input_260820.json").write_text(json.dumps(bloom, ensure_ascii=False), encoding="utf-8")
            with patch.object(dashboard_vcp, "BLOOM_INPUT_DIR", bloom_dir), patch.object(
                dashboard_vcp, "connect_strategy_db", return_value=self.quant_db("2026-08-20", quant["results"])
            ), patch.object(dashboard_vcp, "realized_events_for_date", return_value=[]), patch.object(
                dashboard_vcp, "load_industry_context", return_value={}
            ):
                result = dashboard_vcp.build_context("260820")

        self.assertEqual(result["summary"]["pre_breakout_total"], 0)
        self.assertEqual(result["summary"]["post_breakout_total"], 1)
        self.assertEqual(result["candidates"][0]["tracking_scope"], "POST_BREAKOUT")
        self.assertEqual(result["candidates"][0]["post_breakout_state"], "POST_BREAKOUT_HOT")
        self.assertEqual(result["candidates"][0]["structure_breakout_score"], 81)

    def test_pre_breakout_focus_reuses_bloom_watching_section(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bloom_dir = root / "bloom"
            bloom_dir.mkdir()
            focus = {
                "code": "600000", "name": "浦发银行", "bloom_status": "FORMING",
                "model2_stage": "VCP_FORMING", "structure_score": "60",
            }
            all_only = {
                "code": "600001", "name": "邯郸钢铁", "bloom_status": "EARLY",
                "model2_stage": "VCP_EARLY", "structure_score": "59",
            }
            bloom = {
                "summary": {"date": "2026-08-21"},
                "sections": {"active": [focus, all_only], "watching": [focus]},
            }
            (bloom_dir / "bloom_input_260821.json").write_text(
                json.dumps(bloom, ensure_ascii=False), encoding="utf-8"
            )
            with patch.object(dashboard_vcp, "BLOOM_INPUT_DIR", bloom_dir), patch.object(
                dashboard_vcp, "connect_strategy_db", return_value=self.quant_db("2026-08-21")
            ), patch.object(dashboard_vcp, "realized_events_for_date", return_value=[]), patch.object(
                dashboard_vcp, "load_industry_context", return_value={}
            ), patch.object(dashboard_vcp, "load_pool_sources", return_value={}):
                result = dashboard_vcp.build_context("260821")

        by_code = {row["code"]: row for row in result["candidates"]}
        self.assertTrue(by_code["600000"]["pre_breakout_focus"])
        self.assertFalse(by_code["600001"]["pre_breakout_focus"])
        self.assertEqual(result["summary"]["pre_breakout_focus_total"], 1)
        self.assertEqual(result["summary"]["pre_breakout_total"], 2)

    def test_vcp_page_has_focus_all_tabs_and_independent_scroll_containers(self):
        dashboard = Path(__file__).resolve().parents[1] / "dashboard"
        app = (dashboard / "app.js").read_text(encoding="utf-8")
        page = (dashboard / "index.html").read_text(encoding="utf-8")
        css = (dashboard / "vcp.css").read_text(encoding="utf-8")

        self.assertIn('["PRE_BREAKOUT_FOCUS","突破前跟踪"]', app)
        self.assertIn('["PRE_BREAKOUT_ALL","全部"]', app)
        self.assertIn('["TREND_REBUILD","趋势重建"]', app)
        self.assertIn("vcpDestructiveResetPanel", app)
        self.assertIn("rebuild_contractions", app)
        self.assertNotIn('$("vcp-detail").scrollTop=0', app)
        self.assertIn('id="vcp-list-scroll"', page)
        self.assertNotIn("vcp-detail-scroll", page)
        self.assertIn("max-height:min(1236px,calc(100dvh - 24px))", css)
        self.assertIn("#vcp-table tbody tr{height:60px}", css)

    def test_same_day_market_csv_enriches_historical_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (root / "stock_strength_260506.csv").open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=["code", "sw_l2_name"])
                writer.writeheader()
                writer.writerow({"code": "000001", "sw_l2_name": "银行"})
            with (root / "sector_heat_260506.csv").open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=["block_type", "block_name", "sector_state", "history_basis"])
                writer.writeheader()
                writer.writerow({
                    "block_type": "industry_sw_l2", "block_name": "银行",
                    "sector_state": "持续主线", "history_basis": "current_snapshot_backfill",
                })
            with patch.object(dashboard_vcp, "MARKET_OUTPUT_DIR", root):
                result = dashboard_vcp.load_industry_context(["000001"], "2026-05-06")

        self.assertEqual(result["000001"]["sw_l2_name"], "银行")
        self.assertEqual(result["000001"]["sector"]["sector_state"], "持续主线")
        self.assertEqual(result["000001"]["sector"]["history_basis"], "current_snapshot_backfill")

    def test_market_csv_does_not_fall_back_to_another_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "stock_strength_260507.csv").write_text("code,sw_l2_name\n000001,银行\n", encoding="utf-8")
            (root / "sector_heat_260507.csv").write_text(
                "block_type,block_name,sector_state\nindustry_sw_l2,银行,持续主线\n", encoding="utf-8"
            )
            with patch.object(dashboard_vcp, "MARKET_OUTPUT_DIR", root), patch.object(
                dashboard_vcp, "MARKET_DATA_DB", root / "missing.sqlite"
            ), patch.object(dashboard_vcp, "MARKET_REGIME_DB", root / "missing_state.sqlite"):
                result = dashboard_vcp.load_industry_context(["000001"], "2026-05-06")

        self.assertEqual(result, {})


if __name__ == "__main__":
    unittest.main()
