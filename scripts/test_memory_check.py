"""All fixtures are synthetic and live outside the user's memory."""

import io
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from scripts import memory_check as memory


class MemoryCheckTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.runtime, self.repo = root / "runtime", root / "source"
        self.runtime.mkdir()
        self.folder = self.repo / "memory"
        self.folder.mkdir(parents=True)
        (self.runtime / "memory").symlink_to(self.folder)
        self.pages = {
            "companion.md": "记得先听完。",
            "recent.md": "### 一\n### 二\n### 三",
            "episodes.md": '<a id="a"></a>\n## 故事\n一件往事',
            "turns.md": '<a id="b"></a>\n## 转折\n澄清误解',
            "cues.md": "- [a](episodes.md#a) · 故事\n- [b](turns.md#b) · 转折",
        }
        for name, value in self.pages.items():
            (self.folder / name).write_text(value, encoding="utf-8")

    def test_budgets_links_and_scope(self):
        memory.check_pages(self.folder)
        for name, extra in [
            ("companion.md", "字" * 800),
            ("recent.md", "\n### 四"),
            ("recent.md", "字" * 600),
            ("episodes.md", "字" * 880),
            ("turns.md", '\n<a id="a"></a>\n## 重复'),
            ("cues.md", "\n- [a](episodes.md#a) · 重复"),
            ("recent.md", "[旧事](turns.md#a)"),
            ("companion.md", "[外链](../rules.md)"),
            ("turns.md", "筛选条件改为示例"),
        ]:
            with self.subTest(name=name):
                path = self.folder / name
                path.write_text(self.pages[name] + extra, encoding="utf-8")
                with self.assertRaises(ValueError):
                    memory.check_pages(self.folder)
                path.write_text(self.pages[name], encoding="utf-8")
        path = self.folder / "turns.md"
        path.unlink()
        path.symlink_to(self.folder / "recent.md")
        with self.assertRaises(ValueError):
            memory.check_pages(self.folder)

    def test_strategy_content_in_any_layer(self):
        for name, sentence in [
            ("companion.md", "以后只选低点抬高的票"),
            ("recent.md", "### 缩量回踩就可以参与"),
            ("episodes.md", "风险预算控制在两成"),
            ("turns.md", "突破后要等回踩"),
            ("cues.md", "板块走弱不参与"),
            ("recent.md", "需求响应可以作为参与依据"),
            ("turns.md", "缩量就是供给衰竭"),
            ("turns.md", "收盘跌破ＭＡ２０就走"),
            ("episodes.md", "止 **损** 线"),
            ("recent.md", "仓位控制在２０％"),
        ]:
            with self.subTest(name=name, sentence=sentence):
                path = self.folder / name
                path.write_text(self.pages[name] + "\n" + sentence, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "疑似交易策略"):
                    memory.check_pages(self.folder)
                path.write_text(self.pages[name], encoding="utf-8")

    def test_conversation_is_not_a_rule(self):
        for sentence in (
            "这次沟通有突破，12 月再看。",
            "我们之前对一笔交易的看法有分歧。",
            "策略必须以正式规范为准。",
            "复盘时我也想听听你自己的判断。",
        ):
            self.assertFalse(memory.has_policy(sentence))

    def test_limits_are_inclusive(self):
        for name, size in [
            ("companion.md", 800), ("recent.md", 600),
            ("episodes.md", 450), ("turns.md", 450),
        ]:
            (self.folder / name).write_text(self.pages[name].ljust(size, "字"), encoding="utf-8")
        report = memory.check_pages(self.folder)
        for counter in ("800/800", "600/600", "3/3", "900/900"):
            self.assertIn(counter, report)
        for name in ("companion.md", "recent.md", "episodes.md", "turns.md"):
            with self.subTest(name=name):
                path = self.folder / name
                original = path.read_text(encoding="utf-8")
                path.write_text(original + "字", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "容量超限"):
                    memory.check_pages(self.folder)
                path.write_text(original, encoding="utf-8")

    @patch.object(memory.subprocess, "run")
    def test_storage_before_read(self, git):
        git.return_value = CompletedProcess([], 0, stdout=b"")
        self.assertEqual(memory.check_location(self.runtime, self.repo), self.folder)
        with patch.object(memory, "check_pages") as read, redirect_stderr(io.StringIO()):
            for result in (CompletedProcess([], 1), CompletedProcess([], 0, stdout=b"tracked")):
                git.return_value = result
                self.assertEqual(memory.run(self.runtime, self.repo), 2)
            (self.runtime / "memory").unlink()
            git.reset_mock()
            self.assertEqual(memory.run(self.runtime, self.repo), 2)
            git.assert_not_called()
            read.assert_not_called()

    @patch.object(memory, "check_location")
    def test_diagnostics_do_not_quote_text(self, locate):
        locate.return_value = self.folder
        (self.folder / "recent.md").write_text("模拟隐私内容，买入测试", encoding="utf-8")
        with redirect_stderr(io.StringIO()) as output:
            self.assertEqual(memory.run(self.runtime, self.repo), 2)
        self.assertIn("recent.md", output.getvalue())
        self.assertNotIn("模拟隐私", output.getvalue())
