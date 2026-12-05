#!/usr/bin/env python3
"""Regression tests for Signal Window dashboard publisher."""

import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import dashboard_signals
from scripts.data.strategy_data_store import connect, save_quant, save_signal_plan


def sample_window_doc(run_date="2026-12-04"):
    return {
        "meta": {"date": run_date, "schema": "signal_window_v1", "strategy_version": "model4_signal_window_v1"},
        "summary": {"date": run_date, "accumulation_total": 1, "breakout_total": 1, "retest_total": 0, "signal_total": 2},
        "signals": [
            {
                "code": "002262", "name": "恩华药业", "schema_version": "signal_window_v1",
                "signal_type": "ACCUMULATION", "signal_label": "蓄力窗口",
                "structure_anchor": "2026-09-30", "setup_family": "ACCUMULATION", "plan_action": "WINDOW",
                "structure_score": 78.22,
                "structure_pivot": 23.65, "structure_invalid_price": 21.02, "invalid_price": 21.02,
                "close": 22.46, "has_window": True, "window_kind": "ACCUMULATION_WINDOW",
                "window_low": 21.98, "window_high": 23.65, "window_days": 5,
                "signal_facts": [], "signal_evidence": [],
            },
            {
                "code": "000568", "name": "泸州老窖", "schema_version": "signal_window_v1",
                "signal_type": "BREAKOUT", "signal_label": "突破中",
                "structure_anchor": "2026-10-12", "setup_family": "BREAKOUT", "plan_action": "ACTIVE",
                "structure_score": 61.39,
                "structure_pivot": 82.29, "structure_invalid_price": 75.77, "invalid_price": 75.77,
                "close": 84.84, "has_window": False, "window_kind": "ROLLING_RETEST_REF",
                "window_low": 81.06, "window_high": 85.19, "window_days": 1,
                "breakout_peak": 85.19, "signal_facts": [], "signal_evidence": [],
            },
        ],
        "plans": [],
    }


class DashboardSignalsWindowTests(unittest.TestCase):
    def make_db(self, quant_payload, window_doc=None):
        conn = connect(":memory:")
        self.addCleanup(conn.close)
        save_quant(conn, quant_payload)
        if window_doc is not None:
            window_doc = dict(window_doc)
            window_doc["plans"] = list(window_doc.get("signals") or [])
            save_signal_plan(conn, window_doc)
        return conn

    def test_build_publishes_signal_window_v1_with_market_sector_and_pool_context(self):
        quant = {"meta": {"run_date": "2026-12-04", "strategy_version": "model2_quant_v36"}, "results": []}
        win_doc = sample_window_doc("2026-12-04")
        conn = self.make_db(quant, win_doc)
        market = {"state": "DEFENSIVE", "label": "防御期", "tag": "防御试探", "tone": "caution", "risk_tags": []}
        sectors = {
            "002262": {
                "sector_name": "化学制药", "sector_phase": "主线", "sector_health": "主线健康",
                "sector_health_level": 1, "sector_health_score": 0.42, "sector_data_status": "READY",
                "sector_history_basis": "point_in_time",
            },
        }
        pools = {
            "002262": {
                "pool_channel": "CORE_QUALITY", "source_label": "核心质量池", "source_tone": "core",
                "financial_status": "CORE_VERIFIED", "financial_tone": "verified",
                "financial_tags": ["财务硬筛通过"], "financial_report_period": "2026Q3", "financial_source": "模型一",
            },
        }
        with patch.object(dashboard_signals, "connect_strategy_db", return_value=conn), \
             patch.object(dashboard_signals, "market_notice", return_value=market), \
             patch.object(dashboard_signals, "sector_notices", return_value=sectors), \
             patch.object(dashboard_signals, "pool_notices", return_value=pools), \
             patch.object(dashboard_signals, "capital_notices", return_value=({}, 0, [])):
            result = dashboard_signals.build("261204")

        self.assertEqual(result["meta"]["schema_version"], "signal_window_v1")
        self.assertEqual(result["summary"], {"accumulation": 1, "breakout": 1, "retest": 0, "pending_data": 0, "total": 2})
        self.assertEqual([r["code"] for r in result["signals"]], ["002262", "000568"])
        first = result["signals"][0]
        self.assertEqual(first["source_label"], "核心质量池")
        self.assertEqual(first["sector_name"], "化学制药")
        self.assertTrue(first["sector_eligible"])
        self.assertIn("10%-20%", first["environment_summary"])

    def test_market_notice_does_not_fallback_to_other_dates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "market_context_261203.json").write_text(
                json.dumps({"market_state": {"confirmed_state": "OFFENSIVE", "label": "趋势扩散"}}),
                encoding="utf-8",
            )
            with patch.object(dashboard_signals, "MARKET_CONTEXT_DIR", root):
                notice = dashboard_signals.market_notice("261204")
        self.assertEqual(notice["state"], "UNKNOWN")
        self.assertEqual(notice["label"], "市场状态待确认")

    def test_environment_reference_checks_sector_gate(self):
        market = {"state": "SELECTIVE"}
        passed = dashboard_signals.environment_reference({}, market, {
            "sector_phase": "转强", "sector_health": "转强延续", "sector_health_level": 0,
            "sector_data_status": "READY", "sector_history_basis": "point_in_time",
        })
        self.assertTrue(passed["sector_eligible"])
        self.assertEqual(passed["environment_status"], "ENV_ALIGNED")

        blocked = dashboard_signals.environment_reference({}, market, {
            "sector_phase": "退潮", "sector_health": "退潮延续", "sector_health_level": -1,
            "sector_data_status": "READY", "sector_history_basis": "point_in_time",
        })
        self.assertFalse(blocked["sector_eligible"])
        self.assertEqual(blocked["environment_status"], "SECTOR_CAUTION")

    def test_refresh_position_updates_environment_and_writes_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_dir = root / "dashboard" / "data"
            month_dir = out_dir / "202612"
            month_dir.mkdir(parents=True)
            packet = {
                "meta": {"run_date": "2026-12-04", "schema_version": "signal_window_v1"},
                "market_notice": {"state": "UNKNOWN"},
                "summary": {"accumulation": 1, "breakout": 0, "retest": 0, "total": 1},
                "signals": [{"code": "002262", "name": "恩华药业", "signal_type": "ACCUMULATION"}],
            }
            target = month_dir / "signals_context_261204.js"
            target.write_text(
                'window.QUANT_DASHBOARD_SIGNALS_CONTEXTS = window.QUANT_DASHBOARD_SIGNALS_CONTEXTS || {};\n'
                f'window.QUANT_DASHBOARD_SIGNALS_CONTEXTS["261204"] = {json.dumps(packet, ensure_ascii=False)};\n',
                encoding="utf-8",
            )
            market = {"state": "RECOVERY_WATCH", "label": "修复期", "tag": "修复参与", "tone": "caution", "risk_tags": []}
            sectors = {
                "002262": {
                    "sector_name": "化学制药", "sector_phase": "转强", "sector_health": "转强加速",
                    "sector_health_level": 2, "sector_data_status": "READY", "sector_history_basis": "point_in_time",
                }
            }
            with patch.object(dashboard_signals, "ROOT", root), \
                 patch.object(dashboard_signals, "OUT", out_dir), \
                 patch.object(dashboard_signals, "market_notice", return_value=market), \
                 patch.object(dashboard_signals, "sector_notices", return_value=sectors):
                info = dashboard_signals.refresh_position("261204")

            self.assertTrue(Path(info["backup"]).exists())
            updated = target.read_text(encoding="utf-8")
            self.assertIn("20%-40%", updated)
            self.assertIn("ENV_ALIGNED", updated)


if __name__ == "__main__":
    unittest.main()
