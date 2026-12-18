#!/usr/bin/env python3
"""Regression tests for the deterministic daily AI report publisher."""

import json
import tempfile
import unittest
from pathlib import Path

from scripts import daily_ai_report


def contexts():
    return {
        "market": {
            "meta": {"run_date": "2026-08-17", "strategy_version": "market_v1", "data_status": "VALID"},
            "market_state": {
                "label": "弱势震荡",
                "analysis": "宽基指数全部站上MA20。继续观察更多宽基能否重回 MA20 上方。",
                "analysis_source": "llm",
            },
            "market_state_explainer": {"current": {"metrics": []}},
            "indexes": {"csi300": {"return_1": 1.2, "above_ma20": True, "above_ma60": False}},
            "breadth": {"all_a": {"advance_ratio": 60}},
            "daily_mainline": {"status": "clear", "name": "测试主线", "provider": "deepseek"},
            "sector_rankings": {
                "industry_sw_l1": [{"block_type": "industry_sw_l1", "block_name": "电子", "rank_20": 1}],
                "industry_sw_l2": [], "gn": [], "fg": [],
            },
            "sector_history": {"industry_sw_l1": [{"date": "2026-08-16"}]},
            "sector_rank_matrix": {"industry_sw_l1": [{"date": "2026-08-16"}]},
            "sector_leaders": {
                "industry_sw_l1:电子": [{"code": "000001", "name": "代表股"}],
                "industry_sw_l1:未排名": [{"code": "000002", "name": "不应输出"}],
            },
        },
        "capital": {
            "meta": {"trade_date": "2026-08-17", "status": "complete", "errors": []},
            "summary": {"candidate_count": 1},
            "thresholds": {"entry_rules": {}},
            "sectors": [{"sw_code": "X1", "sw_name": "电子", "top_stocks": [{"code": "000001"}]}],
        },
        "vcp": {
            "meta": {"run_date": "2026-08-17"},
            "summary": {
                "quant_stats": {"pull_fail": 0},
                "strategy_file": "/Users/example/huaxin_quant/strategies/04-bloom.json",
                "source_status_dist": {"FORMING": 2, "EXIT": 3},
                "status_dist": {"FORMING": 1},
            },
            "candidates": [{
                "code": "000001",
                "bloom_status": "FORMING",
                "structure_score": 70,
                "days_tracked": "3",
                "valuation_candidate": "true",
                "contractions": [{"start_date": "2026-07-01", "end_date": "2026-07-10"}],
                "sector": {
                    "block_name": "电子",
                    "member_count": "120",
                    "return_20": "17.196",
                    "rank_20": "2",
                    "sector_health_level": "2",
                    "short_pulse": "False",
                },
            }],
        },
        "signals": {
            "meta": {"run_date": "2026-08-17", "capital_errors": []},
            "market_notice": {"label": "弱势震荡"},
            "summary": {"total": 1},
            "signals": [{
                "code": "000001",
                "signal_kind": "TRIGGERED",
                "setup_signal": "PULLBACK_BUY",
                "pivot_price": 10.0,
                "support_price": 10.0,
                "invalid_price": 9.7,
                "setup_plan_inputs": {
                    "breakout": {"trigger_price": 10.1, "invalid_price": 9.7},
                    "pullback": {"support_price": 8.5, "invalid_price": 7.0},
                    "retest": {},
                },
            }],
        },
    }


class DailyAiReportTests(unittest.TestCase):
    def test_build_report_keeps_current_rankings_and_excludes_history(self):
        report = daily_ai_report.build_report(
            contexts(), {key: f"{key}.js" for key in daily_ai_report.MODULES}, "260817", "2026-08-17"
        )

        rankings = report["sector_strength_rankings"]
        row = rankings["categories"]["industry_sw_l1"][0]
        self.assertEqual(row["representative_stocks"], [{"code": "000001", "name": "代表股"}])
        self.assertNotIn("sector_history", rankings)
        self.assertNotIn("sector_rank_matrix", rankings)
        self.assertNotIn("backtest", report)
        self.assertNotIn("valuation", report)

    def test_build_report_normalizes_machine_values_and_counts(self):
        report = daily_ai_report.build_report(
            contexts(), {key: f"{key}.js" for key in daily_ai_report.MODULES}, "260817", "2026-08-17"
        )

        self.assertEqual(report["content_index"]["sector_ranking_items"], 1)
        self.assertEqual(report["content_index"]["capital_sectors"], 1)
        self.assertEqual(report["content_index"]["vcp_structures"], 1)
        self.assertEqual(report["content_index"]["trading_signals"], 1)
        self.assertEqual(report["vcp_structures"]["items"][0]["days_tracked"], 3)
        self.assertIs(report["vcp_structures"]["items"][0]["valuation_candidate"], True)
        self.assertEqual(report["vcp_structures"]["summary"]["strategy_file"], "04-bloom.json")
        daily_ai_report.validate_report(report)

    def test_vcp_sector_types_and_status_count_basis_are_explicit(self):
        report = daily_ai_report.build_report(
            contexts(), {key: f"{key}.js" for key in daily_ai_report.MODULES}, "260817", "2026-08-17"
        )
        vcp = report["vcp_structures"]
        sector = vcp["items"][0]["sector"]

        self.assertEqual(sector["member_count"], 120)
        self.assertIsInstance(sector["member_count"], int)
        self.assertEqual(sector["return_20"], 17.196)
        self.assertIsInstance(sector["return_20"], float)
        self.assertIs(sector["short_pulse"], False)
        counts = vcp["summary"]["status_counts"]
        self.assertNotIn("source_status_dist", vcp["summary"])
        self.assertEqual(counts["source_lifecycle_snapshot"]["total"], 5)
        self.assertIs(counts["source_lifecycle_snapshot"]["mutually_exclusive"], True)
        self.assertEqual(counts["display_vcp_items"]["total"], 1)

    def test_legacy_vcp_status_dist_is_source_scope_and_display_is_recounted(self):
        payloads = contexts()
        summary = payloads["vcp"]["summary"]
        summary.pop("source_status_dist")
        summary["status_dist"] = {"FORMING": 7, "COOLDOWN": 10, "EXIT": 3}
        report = daily_ai_report.build_report(
            payloads, {key: f"{key}.js" for key in daily_ai_report.MODULES}, "260817", "2026-08-17"
        )
        counts = report["vcp_structures"]["summary"]["status_counts"]

        self.assertEqual(counts["source_lifecycle_snapshot"]["total"], 20)
        self.assertEqual(counts["display_vcp_items"]["total"], 1)
        self.assertEqual(counts["display_vcp_items"]["counts"]["FORMING"], 1)

    def test_display_vcp_status_counts_include_data_issues(self):
        payloads = contexts()
        data_issue = dict(payloads["vcp"]["candidates"][0])
        data_issue["code"] = "000002"
        data_issue["bloom_status"] = "DATA_ISSUE"
        payloads["vcp"]["candidates"].append(data_issue)

        report = daily_ai_report.build_report(
            payloads, {key: f"{key}.js" for key in daily_ai_report.MODULES}, "260817", "2026-08-17"
        )
        display = report["vcp_structures"]["summary"]["status_counts"]["display_vcp_items"]

        self.assertEqual(display["total"], 2)
        self.assertEqual(display["counts"]["FORMING"], 1)
        self.assertEqual(display["counts"]["DATA_ISSUE"], 1)
        daily_ai_report.validate_report(report)

    def test_invalid_declared_vcp_sector_type_fails(self):
        payloads = contexts()
        payloads["vcp"]["candidates"][0]["sector"]["short_pulse"] = "maybe"

        with self.assertRaisesRegex(ValueError, "invalid boolean machine value"):
            daily_ai_report.build_report(
                payloads, {key: f"{key}.js" for key in daily_ai_report.MODULES}, "260817", "2026-08-17"
            )

    def test_signal_prices_are_scoped_to_trade_plan(self):
        report = daily_ai_report.build_report(
            contexts(), {key: f"{key}.js" for key in daily_ai_report.MODULES}, "260817", "2026-08-17"
        )
        signal = report["trading_signals"]["items"][0]

        self.assertNotIn("support_price", signal)
        self.assertNotIn("invalid_price", signal)
        semantics = signal["trade_price_semantics"]
        self.assertEqual(semantics["matched_plan"], "pullback")
        self.assertEqual(semantics["structure"]["pivot_price"], 10.0)
        self.assertEqual(semantics["plans"]["breakout"]["invalid_price"], 9.7)
        self.assertEqual(semantics["plans"]["pullback"]["support_price"], 8.5)
        self.assertEqual(semantics["plans"]["pullback"]["invalid_price"], 7.0)
        self.assertIs(semantics["canonical_for_ai_and_downstream"], True)

    def test_signal_and_structure_identifiers_are_stable_and_linked(self):
        report = daily_ai_report.build_report(
            contexts(), {key: f"{key}.js" for key in daily_ai_report.MODULES}, "260817", "2026-08-17"
        )
        structure = report["vcp_structures"]["items"][0]
        signal = report["trading_signals"]["items"][0]

        self.assertEqual(structure["structure_anchor"], "2026-07-01")
        self.assertEqual(structure["structure_id"], "000001:2026-07-01")
        self.assertEqual(signal["record_role"], "TODAY_TRIGGER")
        self.assertEqual(signal["parent_structure_id"], structure["structure_id"])
        self.assertEqual(
            signal["signal_id"],
            "000001:2026-08-17:TODAY_TRIGGER:PULLBACK_BUY",
        )
        self.assertIn("OBSERVE_QUALITY", report["dictionaries"]["enums"]["position_status"])

    def test_market_llm_fact_conflict_is_reported_without_rewriting_analysis(self):
        report = daily_ai_report.build_report(
            contexts(), {key: f"{key}.js" for key in daily_ai_report.MODULES}, "260817", "2026-08-17"
        )

        market = report["market_trend"]
        validation = market["llm_validation"]
        self.assertEqual(validation["status"], "WARNING")
        self.assertIs(validation["analysis_safe_to_use"], False)
        self.assertEqual(validation["structured_facts"]["above_ma20_count"], 1)
        self.assertEqual(
            validation["fact_conflicts"][0]["code"],
            "ALL_ABOVE_MA20_BUT_MORE_RECOVERY_REQUESTED",
        )
        self.assertIn("更多宽基", market["state"]["analysis"])
        self.assertTrue(any(row["module"] == "market_llm_validation" for row in report["data_quality"]["warnings"]))

    def test_market_llm_validator_does_not_cross_match_ma20_and_ma60_clauses(self):
        payloads = contexts()
        payloads["market"]["market_state"]["analysis"] = (
            "宽基指数全部站上MA20（1/1），但无一站上MA60。"
            "继续观察更多宽基能否重回 MA20 上方。"
        )
        validation = daily_ai_report.market_llm_validation(payloads["market"])

        self.assertEqual(validation["status"], "WARNING")
        self.assertIs(validation["analysis_safe_to_use"], False)
        self.assertEqual(len(validation["fact_conflicts"]), 1)
        self.assertEqual(
            validation["fact_conflicts"][0]["code"],
            "ALL_ABOVE_MA20_BUT_MORE_RECOVERY_REQUESTED",
        )

    def test_extract_context_and_publish_are_date_scoped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            month = data_dir / "202608"
            month.mkdir(parents=True)
            payloads = contexts()
            for module, (variable, _) in daily_ai_report.MODULES.items():
                path = month / f"{module}_context_260817.js"
                path.write_text(
                    f"window.{variable} = window.{variable} || {{}};\n"
                    f"window.{variable}[\"260817\"] = {json.dumps(payloads[module], ensure_ascii=False)};\n",
                    encoding="utf-8",
                )
            market_path, stocks_path = daily_ai_report.publish("2026-08-17", data_dir, root / "reports")
            market_text = market_path.read_text(encoding="utf-8")
            stocks_text = stocks_path.read_text(encoding="utf-8")
            json_files = list((root / "reports" / "202608").glob("*.json"))

        self.assertEqual(market_path.parent.name, "202608")
        self.assertEqual(market_path.name, "2026-08-17_market.md")
        self.assertEqual(stocks_path.name, "2026-08-17_stocks.md")
        self.assertIn("(2026-08-17)", market_text.splitlines()[0])
        self.assertIn("(2026-08-17)", stocks_text.splitlines()[0])
        self.assertIn("弱势震荡", market_text)
        self.assertIn("000001", stocks_text)
        self.assertEqual(json_files, [])

    def test_volume_units_are_path_scoped_and_use_lots(self):
        report = daily_ai_report.build_report(
            contexts(), {key: f"{key}.js" for key in daily_ai_report.MODULES}, "260817", "2026-08-17"
        )
        dictionaries = report["dictionaries"]
        units = dictionaries["units_by_path"]

        self.assertNotIn("volume", dictionaries["units"])
        self.assertEqual(units["trading_signals.items[]"]["unit"], "lot")
        self.assertEqual(units["trading_signals.items[]"]["lot_size_shares"], 100)
        self.assertIn(
            "volume_floor_threshold",
            units["trading_signals.items[].plan_inputs"]["fields"],
        )
        self.assertIn(
            "vcp_structures.items[].contractions[]",
            units,
        )
        daily_ai_report.validate_report(report)

    def test_undocumented_absolute_volume_field_fails_validation(self):
        report = daily_ai_report.build_report(
            contexts(), {key: f"{key}.js" for key in daily_ai_report.MODULES}, "260817", "2026-08-17"
        )
        report["trading_signals"]["items"][0]["plan_inputs"] = {
            "mystery_volume_limit": 12345,
        }

        with self.assertRaisesRegex(ValueError, "undocumented nested signal volume fields"):
            daily_ai_report.validate_report(report)

    def test_volume_vs_fields_are_ratios_not_absolute_volume(self):
        fields = daily_ai_report.numeric_absolute_volume_fields({
            "volume_vs_breakout": 0.75,
            "volume_vs_previous_avg": 1.2,
            "breakout_volume": 50000,
        })

        self.assertEqual(fields, {"breakout_volume"})

    def test_signal_window_v1_signals_pass_validation_without_legacy_fields(self):
        payloads = contexts()
        payloads["signals"] = {
            "meta": {
                "run_date": "2026-08-17",
                "schema_version": "signal_window_v1",
                "capital_errors": [],
            },
            "market_notice": {"label": "弱势震荡"},
            "summary": {"accumulation": 1, "breakout": 1, "retest": 1, "total": 3},
            "signals": [
                {
                    "code": "000001",
                    "name": "蓄力示例",
                    "schema_version": "signal_window_v1",
                    "signal_type": "ACCUMULATION",
                    "structure_anchor": "2026-07-01",
                    "structure_pivot": 23.65,
                    "structure_invalid_price": 21.02,
                    "last_contraction_low": 21.98,
                    "invalid_price": 21.02,
                    "has_window": True,
                    "window_kind": "ACCUMULATION_WINDOW",
                    "window_low": 21.98,
                    "window_high": 23.65,
                    "window_days": 5,
                    "volume": 12000,
                    "vol_ma5": 11000,
                    "vol_ma20": 15000,
                },
                {
                    "code": "000002",
                    "name": "突破示例",
                    "schema_version": "signal_window_v1",
                    "signal_type": "BREAKOUT",
                    "structure_anchor": "2026-07-02",
                    "structure_pivot": 25.58,
                    "structure_invalid_price": 23.31,
                    "invalid_price": 23.31,
                    "has_window": False,
                    "window_kind": "ROLLING_RETEST_REF",
                    "window_low": 25.84,
                    "window_high": 27.34,
                    "window_days": 2,
                    "breakout_peak": 27.34,
                    "breakout_peak_close": 27.19,
                    "volume": 28000,
                    "vol_ma5": 19000,
                    "vol_ma20": 14000,
                },
                {
                    "code": "000003",
                    "name": "回踩示例",
                    "schema_version": "signal_window_v1",
                    "signal_type": "RETEST",
                    "structure_anchor": "2026-07-03",
                    "structure_pivot": 22.08,
                    "structure_invalid_price": 20.00,
                    "invalid_price": 20.00,
                    "has_window": True,
                    "window_kind": "RETEST_WINDOW",
                    "window_low": 22.08,
                    "window_high": 23.90,
                    "window_days": 4,
                    "breakout_peak": 23.90,
                    "breakout_peak_close": 22.56,
                    "volume": 9000,
                    "vol_ma5": 10000,
                    "vol_ma20": 12000,
                },
                {
                    "code": "000004",
                    "name": "待确认示例",
                    "schema_version": "signal_window_v1",
                    "signal_type": "DATA_PENDING",
                    "pending_signal_type": "RETEST",
                    "window_status": "PENDING_DATA",
                    "structure_anchor": "2026-07-04",
                    "structure_pivot": 23.65,
                    "structure_invalid_price": 20.50,
                    "invalid_price": 20.50,
                    "has_window": False,
                    "window_kind": "DATA_PENDING",
                    "window_low": None,
                    "window_high": None,
                    "window_days": 2,
                    "data_incomplete": True,
                },
            ],
        }
        report = daily_ai_report.build_report(
            payloads, {key: f"{key}.js" for key in daily_ai_report.MODULES}, "260817", "2026-08-17"
        )
        daily_ai_report.validate_report(report)
        items = report["trading_signals"]["items"]
        self.assertEqual([item["record_role"] for item in items], ["ACCUMULATION", "BREAKOUT", "RETEST", "DATA_PENDING"])
        for item in items:
            self.assertNotIn("invalid_price", item)
            self.assertNotIn("support_price", item)
            self.assertTrue(item["trade_price_semantics"]["canonical_for_ai_and_downstream"])
            self.assertEqual(item["trade_price_semantics"]["schema"], "signal_window_v1")
            self.assertIn("structure_pivot", item["trade_price_semantics"]["structure"])
            self.assertIn("window_low", item["trade_price_semantics"]["window"])

    def test_dual_capital_v2_inflow_and_outflow_are_preserved_and_validated(self):
        payloads = contexts()
        payloads["capital"] = {
            "meta": {"trade_date": "2026-08-17", "strategy_version": "capital_observer_v2", "status": "complete", "errors": []},
            "summary": {"inflow_count": 1, "outflow_count": 1, "candidate_count": 1},
            "thresholds": {"entry_rules": []},
            "sectors": [{"sw_code": "X1", "sw_name": "电子", "flow_direction": "INFLOW", "top_stocks": [{"code": "000001"}]}],
            "inflow_sectors": [{"sw_code": "X1", "sw_name": "电子", "flow_direction": "INFLOW", "top_stocks": [{"code": "000001"}]}],
            "outflow_sectors": [{"sw_code": "X2", "sw_name": "半导体", "flow_direction": "OUTFLOW", "top_stocks": [{"code": "000002"}]}],
        }
        report = daily_ai_report.build_report(
            payloads, {key: f"{key}.js" for key in daily_ai_report.MODULES}, "260817", "2026-08-17"
        )
        daily_ai_report.validate_report(report)
        self.assertEqual(report["content_index"]["capital_sectors"], 1)
        self.assertEqual(report["content_index"]["capital_inflow_sectors"], 1)
        self.assertEqual(report["content_index"]["capital_outflow_sectors"], 1)
        self.assertEqual(report["content_index"]["capital_stock_entries"], 2)
        self.assertEqual(len(report["sector_capital"]["outflow_sectors"]), 1)

    def test_markdown_renderer_handles_string_structure_scores(self):
        payloads = contexts()
        payloads["vcp"]["candidates"] = [
            {"code": "000001", "name": "焦点甲", "bloom_status": "MATURE", "structure_score": "72.5"},
            {"code": "000002", "name": "焦点乙", "bloom_status": "MATURE", "structure_score": 80},
            {"code": "000003", "name": "成型甲", "bloom_status": "FORMING", "structure_score": "50.54"},
            {"code": "000004", "name": "成型乙", "bloom_status": "FORMING", "structure_score": 65},
            {"code": "000005", "name": "成型丙", "bloom_status": "FORMING", "structure_score": None},
        ]
        report = daily_ai_report.build_report(
            payloads, {key: f"{key}.js" for key in daily_ai_report.MODULES}, "260817", "2026-08-17"
        )
        (_, _), (stocks_name, stocks_md) = daily_ai_report.render_ai_daily_markdown_pair(report)
        self.assertEqual(stocks_name, "2026-08-17_stocks.md")
        self.assertLess(stocks_md.index("焦点乙"), stocks_md.index("焦点甲"))
        self.assertLess(stocks_md.index("成型乙"), stocks_md.index("成型甲"))
        self.assertLess(stocks_md.index("成型甲"), stocks_md.index("成型丙"))

    def test_markdown_renderer_handles_legacy_signals_and_capital_v1(self):
        payloads = contexts()
        payloads["capital"] = {
            "meta": {"trade_date": "2026-08-17", "strategy_version": "capital_observer_v1", "status": "complete", "errors": []},
            "summary": {"candidate_count": 1},
            "thresholds": {"entry_rules": {}},
            "sectors": [{
                "sw_code": "X1",
                "sw_name": "通信工程",
                "turnover_state": "ACCELERATING",
                "persistence_days": 3,
                "migration_score": 93.55,
                "market_share": 0.0007,
                "share_history_percentile": 85.0,
                "share_lift_1d": 0.3911,
                "share_lift_3d": 0.3976,
                "concentrated": False,
                "main_order": {"state": "INFLOW_PERSISTENT"},
                "top_stocks": [{"code": "000001", "name": "代表股"}],
            }],
        }
        payloads["signals"] = {
            "meta": {"run_date": "2026-08-17", "capital_errors": []},
            "market_notice": {"label": "弱势震荡", "advice": "观察为主"},
            "summary": {"triggered": 1, "plan_hits": 0, "planned": 1, "total": 2},
            "signals": [
                {
                    "code": "301377",
                    "name": "鼎泰高科",
                    "sector_name": "通用设备",
                    "signal_kind": "TRIGGERED",
                    "setup_signal": "PULLBACK_BUY",
                    "close": 462.9,
                    "structure_score": 76.0,
                    "pivot_price": 505.5,
                    "position_status": "OBSERVE_QUALITY",
                    "sector_state": "观察中",
                    "sector_health": "蓄势增强",
                    "sector_policy_tier": "D",
                    "setup_plan_inputs": {
                        "breakout": {"trigger_price": 510.56, "invalid_price": 490.34},
                        "pullback": {"support_price": 451.59, "invalid_price": 317.12},
                        "retest": {},
                    },
                },
                {
                    "code": "301377",
                    "name": "鼎泰高科",
                    "sector_name": "通用设备",
                    "signal_kind": "PLAN",
                    "setup_signal": "BREAKOUT_BUY",
                    "close": 462.9,
                    "structure_score": 76.0,
                    "pivot_price": 505.5,
                    "position_status": "OBSERVE_MARKET",
                    "sector_state": "观察中",
                    "sector_health": "蓄势增强",
                    "sector_policy_tier": "D",
                    "setup_plan_inputs": {
                        "breakout": {"trigger_price": 510.56, "invalid_price": 490.34},
                        "pullback": {"support_price": 451.59, "invalid_price": 317.12},
                        "retest": {},
                    },
                },
            ],
        }
        report = daily_ai_report.build_report(
            payloads, {key: f"{key}.js" for key in daily_ai_report.MODULES}, "260817", "2026-08-17"
        )
        (_, market_md), (_, stocks_md) = daily_ai_report.render_ai_daily_markdown_pair(report)
        self.assertIn("资金迁移候选 1 个（v1 口径）", market_md)
        self.assertIn("| 通信工程 | ACCELERATING | 3天 | 93.5 | 0.07% | 85% | +39.1%/+39.8% | INFLOW_PERSISTENT | 代表股 |", market_md)
        self.assertIn("当日触发 1/2 (50.0%) / 计划命中 0 / 次日计划 1/2 (50.0%)", stocks_md)
        self.assertIn("| 当日触发·回踩 | - | 462.90 | 支撑451.59 | 505.50/317.12 | 76.0 | - |", stocks_md)
        self.assertIn("| 次日计划·突破 | - | 462.90 | 触发510.56 | 505.50/490.34 | 76.0 | - |", stocks_md)

    def test_d1_markdown_exposes_data_quality_capital_gaps_and_stock_ratios(self):
        payloads = contexts()
        payloads["market"]["market_state"]["confirmed_state"] = "DEFENSIVE"
        payloads["market"]["market_state"]["candidate_state"] = "DEFENSIVE"
        payloads["market"]["market_state_explainer"] = {
            "current": {"matched": ["广度分不高于 45，满足弱势广度条件"]}
        }
        payloads["market"]["market_liquidity"] = {
            "turnover_ratio_5_20": 0.854,
            "level_label": "缩量",
            "overlay_label": "缩量弱势",
            "up_amount_share": 33.53,
            "top10_amount_share": 57.01,
            "affects_market_state": False,
        }
        payloads["capital"]["meta"].update({"status": "partial", "requests_used": 20, "request_budget": 20, "errors": []})
        inflow_items = [
            {
                "sw_code": "X1",
                "sw_name": "电力",
                "flow_state": "EARLY_INFLOW",
                "same_dir_days_5d": 3,
                "consecutive_days": 2,
                "persistence_days": 3,
                "flow_score": 78.2,
                "market_share": 0.032,
                "share_history_percentile": 92.0,
                "crowded_warning": False,
                "rel_cmf_1d": 0.055,
                "mapping": {"quality": "high"},
                "main_order": {
                    "state": "OUTFLOW_WEAKENING",
                    "data_date": "2026-08-17",
                    "recent_3d_complete": True,
                    "recent_3d_valid_count": 3,
                    "missing_recent_3d_dates": [],
                    "latest_ratio": 0.0404,
                    "mean_3d_ratio": -0.0106,
                },
                "top_stocks": [{"name": "长江电力"}],
            },
            {
                "sw_code": "X2",
                "sw_name": "基础建设",
                "flow_state": "EARLY_INFLOW",
                "same_dir_days_5d": 3,
                "consecutive_days": 1,
                "persistence_days": 3,
                "flow_score": 72.0,
                "market_share": 0.015,
                "share_history_percentile": 80.0,
                "crowded_warning": False,
                "rel_cmf_1d": 0.031,
                "mapping": {"quality": "high"},
                "main_order": {
                    "state": "OUTFLOW_PERSISTENT",
                    "data_date": "2026-08-17",
                    "recent_3d_complete": False,
                    "missing_recent_3d_dates": ["2026-08-13", "2026-08-14"],
                    "latest_ratio": -0.042,
                    "mean_3d_ratio": -0.042,
                },
                "top_stocks": [{"name": "中国建筑"}],
            },
            {
                "sw_code": "X3",
                "sw_name": "云服务",
                "flow_state": "STEADY_INFLOW",
                "same_dir_days_5d": 3,
                "consecutive_days": 1,
                "persistence_days": 3,
                "flow_score": 68.0,
                "market_share": 0.011,
                "share_history_percentile": 70.0,
                "crowded_warning": False,
                "rel_cmf_1d": 0.02,
                "mapping": {"quality": "unavailable"},
                "main_order": {"state": "INSUFFICIENT", "latest_ratio": 0.09, "mean_3d_ratio": 0.05},
                "top_stocks": [{"name": "润泽科技"}],
            },
        ]
        payloads["capital"]["inflow_sectors"] = inflow_items
        payloads["capital"]["outflow_sectors"] = []
        payloads["capital"]["sectors"] = inflow_items
        payloads["vcp"]["summary"]["active_total"] = 1
        payloads["vcp"]["summary"]["post_breakout_total"] = 0
        payloads["vcp"]["summary"]["new_entries"] = 1
        payloads["vcp"]["summary"]["quant_stats"] = {
            "pull_fail": 1,
            "adjustment_warnings": [
                {"code": "688069", "name": "德林海", "ex_date": "2026-06-16", "reason": "复权冲突已拦截"}
            ],
        }
        payloads["signals"] = {
            "meta": {"run_date": "2026-08-17", "capital_errors": []},
            "market_notice": {"label": "防御期", "advice": "谨慎观察"},
            "summary": {"accumulation": 1, "breakout": 1, "retest": 0, "pending_data": 0, "total": 2},
            "signals": [
                {
                    "code": "000001",
                    "name": "平安银行",
                    "schema_version": "signal_window_v1",
                    "signal_type": "ACCUMULATION",
                    "signal_label": "蓄力窗口",
                    "structure_anchor": "2026-07-01",
                    "breakout_date": None,
                    "close": 11.8,
                    "structure_score": 72.5,
                    "structure_pivot": 12.2,
                    "structure_invalid_price": 11.1,
                    "window_low": 11.4,
                    "window_high": 12.1,
                    "sw_l1_name": "银行",
                    "sector_name": "全国性银行",
                    "sector_eligible": True,
                    "sector_phase": "转强",
                    "sector_health": "转强延续",
                    "sector_health_level": 1,
                },
                {
                    "code": "000002",
                    "name": "万科A",
                    "schema_version": "signal_window_v1",
                    "signal_type": "BREAKOUT",
                    "signal_label": "突破中",
                    "structure_anchor": "2026-07-05",
                    "breakout_date": "2026-08-17",
                    "close": 8.5,
                    "structure_score": 78.0,
                    "structure_pivot": 8.2,
                    "structure_invalid_price": 7.6,
                    "window_low": 8.2,
                    "window_high": 8.7,
                    "sw_l1_name": "房地产",
                    "sector_name": "房地产开发",
                    "sector_eligible": False,
                    "sector_phase": "退潮",
                    "sector_health": "退潮延续",
                    "sector_health_level": -1,
                },
            ],
        }
        report = daily_ai_report.build_report(
            payloads, {key: f"{key}.js" for key in daily_ai_report.MODULES}, "260817", "2026-08-17"
        )
        (_, market_md), (_, stocks_md) = daily_ai_report.render_ai_daily_markdown_pair(report)
        self.assertIn("数据质量（三项分列，互不背书）", market_md)
        self.assertIn("688069 德林海", market_md)
        self.assertIn("触发分项：广度分不高于 45", market_md)
        self.assertIn("量能是否参与状态判定：否", market_md)
        self.assertIn("| 电力 | EARLY_INFLOW | 3/5 | 2天 |", market_md)
        self.assertIn("| +4.04% | -1.06% | OUTFLOW_WEAKENING/当日转正/均值仍负 |", market_md)
        self.assertIn("1/3(缺08-13,08-14)", market_md)
        self.assertIn("| 云服务 | STEADY_INFLOW | 3/5 | 1天 |", market_md)
        self.assertIn("| unavailable | - | 映射不可用 | 映射不可用 | 映射不可用 | 映射不可用(不引用大单) |", market_md)
        self.assertIn("突破中 1/2 (50.0%)（其中突破日为当日 1/1）", stocks_md)
        self.assertIn("板块通过率（2026-08-17）：1/2 (50.0%)", stocks_md)
        self.assertIn("展示池 1 = 活跃结构 1 + 突破后跟踪 0", stocks_md)
        self.assertIn("新进事件 ≠ 展示池成员净增减", stocks_md)
        self.assertIn("| 000002 | 万科A | 房地产 | 房地产开发 | 2026-07-05 | 突破中 | 2026-08-17 |", stocks_md)

    def test_missing_required_context_fails_without_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(daily_ai_report.ReportInputError):
                daily_ai_report.publish("260817", root / "data", root / "reports")
            self.assertFalse((root / "reports").exists())


if __name__ == "__main__":
    unittest.main()
