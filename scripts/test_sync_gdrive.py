import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import ai_daily_markdown, sync_gdrive


def _sample_report(report_date: str = "2026-12-18") -> dict:
    return {
        "schema_version": "huaxin_ai_daily_v1.1",
        "report_date": report_date,
        "market_trend": {
            "meta": {"data_status": "READY", "strategy_version": "v8"},
            "state": {
                "label": "防御期",
                "confirmed_state": "DEFENSIVE",
                "candidate_state": "DEFENSIVE",
                "duration_days": 1,
                "local_opportunity": True,
                "local_opportunity_basis": "persistent_mainline",
                "persistent_mainline_count": 2,
                "strong_industry_count": 15,
                "strong_concept_count": 17,
                "risk_tags": ["市场广度偏弱"],
                "analysis": "市场短期修复但中期承压。",
                "analysis_source": "llm",
            },
            "llm_validation": {"status": "PASS", "analysis_safe_to_use": True, "fact_conflicts": []},
            "indexes": {
                "shanghai_composite": {
                    "close": 3619.74,
                    "return_1": 0.1,
                    "return_5": -0.26,
                    "return_20": 2.43,
                    "above_ma20": True,
                    "above_ma60": False,
                    "volume_ratio_20": 0.864,
                    "trend_score": 56.5,
                }
            },
            "breadth": {
                "all_a": {
                    "universe_size": 5052,
                    "valid_count": 5011,
                    "advance_count": 1486,
                    "decline_count": 3324,
                    "flat_count": 201,
                    "advance_ratio": 29.65,
                    "median_return_1": -0.63,
                    "above_ma20_ratio": 62.12,
                    "above_ma60_ratio": 22.89,
                    "new_high_ratio": 0.14,
                    "new_low_ratio": 0.3,
                }
            },
        },
        "daily_hotspot": {
            "status": "clear",
            "name": "测试主线",
            "catalyst_status": "verified",
            "core_event": "测试催化事件",
            "narrative_logic": "测试传导逻辑",
            "strong_blocks": [{"block_name": "通信", "daily_score": 88.5, "median_return_1": 2.1, "up_breadth": 80.0}],
            "strong_stocks": [{"code": "000001", "name": "平安银行", "return_1": 3.2, "volume_ratio_20": 1.8}],
            "evidence": [{"date": report_date, "title": "测试公告"}],
        },
        "sector_strength_rankings": {
            "categories": {
                "industry_sw_l1": [
                    {
                        "rank_20": 1,
                        "block_name": "通信",
                        "return_1": -1.6,
                        "return_5": 0.12,
                        "return_20": 12.86,
                        "relative_strength_20": 6.41,
                        "sector_phase": "主线",
                        "sector_health": "主线健康",
                        "sector_policy_tier": "A",
                        "representative_stocks": [{"name": "二六三"}],
                    }
                ]
            }
        },
        "sector_capital": {
            "meta": {"status": "complete"},
            "inflow_sectors": [
                {
                    "sw_name": "电力",
                    "flow_state": "EARLY_INFLOW",
                    "persistence_days": 3,
                    "flow_score": 90.4,
                    "market_share": 0.0084,
                    "share_history_percentile": 95.0,
                    "rel_cmf_1d": 0.738,
                    "top_stocks": [{"name": "长江电力"}],
                }
            ],
            "outflow_sectors": [],
        },
        "trading_signals": {
            "market_notice": {"label": "防御期", "advice": "轻仓试探"},
            "summary": {"total": 1, "accumulation": 1, "breakout": 0, "retest": 0, "pending_data": 0},
            "items": [
                {
                    "code": "001328",
                    "name": "登康口腔",
                    "sector_name": "日用化工",
                    "signal_label": "蓄力窗口",
                    "close": 37.69,
                    "structure_score": 90.6,
                    "environment_summary": "市场参考 10%-20%",
                    "financial_status": "SIGNAL_VERIFIED",
                    "capital_support": {"status": "complete", "main_order_state": "INFLOW"},
                    "trade_price_semantics": {
                        "structure": {"structure_pivot": 39.5, "structure_invalid_price": 33.2},
                        "window": {"window_low": 36.9, "window_high": 39.5},
                    },
                }
            ],
        },
        "vcp_structures": {
            "summary": {"active_total": 3, "post_breakout_total": 0, "new_entries": 1, "cooldown": 0, "exits": 0, "data_issues": 0},
            "items": [
                {
                    "code": "001328",
                    "name": "登康口腔",
                    "sw_l2_name": "日用化工",
                    "bloom_status": "TRIGGERED",
                    "model2_stage": "VCP_TIGHT",
                    "event_type": "NEW_ENTRY",
                    "close": 37.69,
                    "pivot_price": 39.5,
                    "invalid_price": 33.2,
                    "structure_score": 90.6,
                    "model2_setup_signal": "PULLBACK_BUY",
                    "model2_action_hint": "BUY_LIGHT",
                },
                {
                    "code": "600000",
                    "name": "浦发银行",
                    "sw_l2_name": "银行",
                    "bloom_status": "FORMING",
                    "model2_stage": "VCP_FORMING",
                    "event_type": "CONTINUED",
                    "close": 10.2,
                    "structure_score": 72.5,
                },
                {
                    "code": "000002",
                    "name": "万科A",
                    "sw_l2_name": "房地产",
                    "bloom_status": "EARLY",
                    "model2_stage": "VCP_EARLY",
                    "event_type": "CONTINUED",
                    "close": 7.5,
                    "structure_score": 61.0,
                },
            ],
        },
    }


class AiDailyMarkdownTests(unittest.TestCase):
    def test_render_pair_splits_market_and_all_stock_statuses_cleanly(self):
        report = _sample_report("2026-12-18")
        (m_name, m_md), (s_name, s_md) = ai_daily_markdown.render_ai_daily_markdown_pair(report)
        self.assertEqual(m_name, "2026-12-18_market.md")
        self.assertEqual(s_name, "2026-12-18_stocks.md")
        self.assertIn("防御期", m_md)
        self.assertIn("上证指数", m_md)
        self.assertIn("测试主线", m_md)
        self.assertIn("电力", m_md)
        self.assertIn("001328", s_md)
        self.assertIn("36.90–39.50", s_md)
        self.assertIn("600000 浦发银行", s_md)
        self.assertIn("000002 万科A", s_md)
        self.assertNotIn("None", m_md)
        self.assertNotIn("None", s_md)


class SyncGdriveAuthTests(unittest.TestCase):
    def test_auth_fails_when_gws_not_installed(self):
        with patch.object(sync_gdrive.shutil, "which", return_value=None):
            ok, msg = sync_gdrive.check_gdrive_auth()
        self.assertFalse(ok)
        self.assertIn("gws", msg)

    def test_auth_fails_when_unauthenticated(self):
        with (
            patch.object(sync_gdrive.shutil, "which", return_value="/opt/homebrew/bin/gws"),
            patch.dict(sync_gdrive.os.environ, {"GOOGLE_WORKSPACE_CLI_TOKEN": ""}, clear=False),
            patch.object(sync_gdrive, "run_gws", return_value={"auth_method": "none", "scopes": []}),
        ):
            ok, msg = sync_gdrive.check_gdrive_auth()
        self.assertFalse(ok)
        self.assertIn("gws auth login", msg)

    def test_auth_fails_when_drive_scope_missing(self):
        status = {"auth_method": "oauth2", "scopes": ["openid", "email"]}
        with (
            patch.object(sync_gdrive.shutil, "which", return_value="/opt/homebrew/bin/gws"),
            patch.dict(sync_gdrive.os.environ, {"GOOGLE_WORKSPACE_CLI_TOKEN": ""}, clear=False),
            patch.object(sync_gdrive, "run_gws", return_value=status),
        ):
            ok, msg = sync_gdrive.check_gdrive_auth()
        self.assertFalse(ok)
        self.assertIn("Drive", msg)

    def test_auth_returns_false_when_probe_reports_expired_token(self):
        status = {"auth_method": "oauth2", "scopes": ["https://www.googleapis.com/auth/drive"]}
        expired = sync_gdrive.GwsError("invalid_grant: Token has been expired or revoked", is_auth=True, returncode=2)
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(sync_gdrive.shutil, "which", return_value="/opt/homebrew/bin/gws"),
            patch.object(sync_gdrive, "_gws_config_dir", return_value=Path(tmp)),
            patch.object(sync_gdrive, "run_gws", side_effect=[status, expired]),
        ):
            ok, msg = sync_gdrive.check_gdrive_auth()
        self.assertFalse(ok)
        self.assertIn("gws auth login", msg)

    def test_auth_recovers_after_clearing_stale_token_cache(self):
        status = {"auth_method": "oauth2", "scopes": ["https://www.googleapis.com/auth/drive"]}
        stale_err = sync_gdrive.GwsError("insufficientPermissions", is_auth=True, returncode=1)
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            cache = cfg / "token_cache.json"
            cache.write_text("{}", encoding="utf-8")
            with (
                patch.object(sync_gdrive.shutil, "which", return_value="/opt/homebrew/bin/gws"),
                patch.object(sync_gdrive, "_gws_config_dir", return_value=cfg),
                patch.object(sync_gdrive, "run_gws", side_effect=[status, stale_err, {"storageQuota": {}}]),
            ):
                ok, msg = sync_gdrive.check_gdrive_auth()
            self.assertTrue(ok)
            self.assertFalse(cache.exists())
            self.assertIn("正常", msg)


class SyncGdriveTransferTests(unittest.TestCase):
    def test_collect_local_reports_ignores_non_report_markdown_on_catch_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            month = root / "reports" / "ai_daily" / "202612"
            month.mkdir(parents=True)
            (month / "ARCHIVE.md").write_text("# archive\n", encoding="utf-8")
            (month / "2026-12-17_market.md").write_text("# m17\n", encoding="utf-8")
            (month / "2026-12-17_stocks.md").write_text("# s17\n", encoding="utf-8")
            (month / "2026-12-18_market.md").write_text("# m18\n", encoding="utf-8")
            (month / "2026-12-18_stocks.md").write_text("# s18\n", encoding="utf-8")

            selected = sync_gdrive.collect_local_reports("261218", root=root, catch_up=True)
            self.assertEqual(
                [p.name for p in selected],
                ["2026-12-17_market.md", "2026-12-17_stocks.md", "2026-12-18_market.md", "2026-12-18_stocks.md"],
            )

    def test_sync_ai_daily_skips_matching_md5_updates_changed_and_uploads_new(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            month = root / "reports" / "ai_daily" / "202612"
            month.mkdir(parents=True)
            m17_text = "# m17\n"
            s17_text = "# s17 updated\n"
            (month / "2026-12-17_market.md").write_text(m17_text, encoding="utf-8")
            (month / "2026-12-17_stocks.md").write_text(s17_text, encoding="utf-8")
            (month / "2026-12-18_market.md").write_text("# m18\n", encoding="utf-8")
            (month / "2026-12-18_stocks.md").write_text("# s18\n", encoding="utf-8")

            m17_md5 = hashlib.md5(m17_text.encode("utf-8")).hexdigest()
            remote_existing = {
                "2026-12-17_market.md": {"id": "id_m17", "name": "2026-12-17_market.md", "md5Checksum": m17_md5},
                "2026-12-17_stocks.md": {"id": "id_s17", "name": "2026-12-17_stocks.md", "md5Checksum": "0000deadbeef"},
            }
            calls = []

            def fake_run_gws(args, *, timeout=120):
                calls.append(args)
                return {"id": "id_resp", "name": "ok"}

            with (
                patch.object(sync_gdrive, "ensure_folder", side_effect=["root_id", "ai_id", "month_id"]),
                patch.object(sync_gdrive, "list_folder_files", return_value=remote_existing),
                patch.object(sync_gdrive, "run_gws", side_effect=fake_run_gws),
            ):
                summary = sync_gdrive.sync_ai_daily("261218", catch_up=True, dry_run=False, project_root=root)

            self.assertEqual(summary["skipped"], ["2026-12-17_market.md"])
            self.assertEqual(summary["updated"], ["2026-12-17_stocks.md"])
            self.assertEqual(summary["uploaded"], ["2026-12-18_market.md", "2026-12-18_stocks.md"])
            self.assertEqual(len(calls), 3)
            self.assertEqual(calls[0][:3], ["drive", "files", "update"])
            self.assertIn("id_s17", calls[0][4])
            self.assertEqual(calls[1][:2], ["drive", "+upload"])
            self.assertEqual(calls[2][:2], ["drive", "+upload"])

    def test_sync_ai_daily_dry_run_makes_no_mutating_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            month = root / "reports" / "ai_daily" / "202612"
            month.mkdir(parents=True)
            (month / "2026-12-18_market.md").write_text("# m18\n", encoding="utf-8")
            (month / "2026-12-18_stocks.md").write_text("# s18\n", encoding="utf-8")

            with (
                patch.object(sync_gdrive, "ensure_folder", return_value=None) as ensure_mock,
                patch.object(sync_gdrive, "run_gws") as run_mock,
            ):
                summary = sync_gdrive.sync_ai_daily("261218", dry_run=True, project_root=root)

            ensure_mock.assert_called_once_with("Huaxin_Quant", None, dry_run=True)
            run_mock.assert_not_called()
            self.assertEqual(summary["uploaded"], ["2026-12-18_market.md", "2026-12-18_stocks.md"])

    def test_collect_local_reports_include_weekly_is_opt_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            month = root / "reports" / "ai_daily" / "202612"
            month.mkdir(parents=True)
            (month / "2026-12-18_market.md").write_text("# m18\n", encoding="utf-8")
            (month / "2026-12-18_stocks.md").write_text("# s18\n", encoding="utf-8")
            (month / "2026-W51_weekly.md").write_text("# w51\n", encoding="utf-8")
            (month / "notes.md").write_text("# ignore\n", encoding="utf-8")

            default_files = [p.name for p in sync_gdrive.collect_local_reports("261218", root=root, catch_up=True)]
            self.assertEqual(default_files, ["2026-12-18_market.md", "2026-12-18_stocks.md"])

            with_weekly = [
                p.name for p in sync_gdrive.collect_local_reports("261218", root=root, catch_up=True, include_weekly=True)
            ]
            self.assertEqual(with_weekly, ["2026-12-18_market.md", "2026-12-18_stocks.md", "2026-W51_weekly.md"])


if __name__ == "__main__":
    unittest.main()
