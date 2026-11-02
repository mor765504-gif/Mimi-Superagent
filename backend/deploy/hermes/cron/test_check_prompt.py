"""早报静态检查的回归测试；不调用 Core、Gmail 或模型。"""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from check_prompt import PROMPT_PATH, find_issues, main


class MorningBriefPromptContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.prompt = PROMPT_PATH.read_text(encoding="utf-8")

    def test_morning_brief_contains_the_required_contract(self) -> None:
        self.assertEqual([], find_issues(self.prompt))

    def test_checker_rejects_missing_required_elements(self) -> None:
        for element in (
            "get_context", "today_work", "confirm", "考勤和 Moodle 已废除", "已替你收掉",
            "today_commitments", "unfinished_yesterday", "unplaced", "changed_locked_days",
        ):
            with self.subTest(element=element):
                self.assertTrue(find_issues(self.prompt.replace(element, "")))

    def test_checker_rejects_retired_moodle_and_attendance_reads(self) -> None:
        for retired in ("get_moodle_assignments", "attendance.week"):
            with self.subTest(retired=retired):
                self.assertTrue(find_issues(self.prompt + retired))

    def test_checker_rejects_relaxed_write_limits(self) -> None:
        for original, relaxed in (
            ("唯一允许的写入", "允许的写入"),
            ("仅改为 received", "可改为 done"),
            ("不得调用 move_day_plan", "可以调用 move_day_plan"),
        ):
            with self.subTest(original=original):
                self.assertTrue(find_issues(self.prompt.replace(original, relaxed)))

    def test_checker_rejects_removed_refresh_fallback_or_notice_rules(self) -> None:
        for rule in (
            "成功写入后重新读",
            "空清单不算缺失",
            "不要遗漏任何确认通知或重排日期",
        ):
            with self.subTest(rule=rule):
                self.assertTrue(find_issues(self.prompt.replace(rule, "")))

    def test_command_returns_success_for_default_prompt(self) -> None:
        with redirect_stdout(StringIO()):
            self.assertEqual(0, main([]))

    def test_command_reports_invalid_and_unreadable_files(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "prompt.md"
            path.write_text("缺少早报规则", encoding="utf-8")
            with redirect_stderr(StringIO()) as output:
                self.assertEqual(1, main([str(path)]))
                self.assertIn("get_context", output.getvalue())
            with redirect_stderr(StringIO()):
                self.assertEqual(2, main([str(path.with_name("missing.md"))]))


if __name__ == "__main__":
    unittest.main()
