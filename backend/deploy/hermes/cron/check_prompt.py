#!/usr/bin/env python3
"""静态检查早报提示词的必需内容；不验证模型输出或线上工具权限。"""

import argparse
from pathlib import Path
import sys


PROMPT_PATH = Path(__file__).with_name("morning-brief.md")
REQUIRED_TEXT = (
    "get_context",
    "唯一允许的写入是 complete_task 和 update_waiting（仅改为 received）",
    "不得调用 move_day_plan",
    "成功写入后重新读",
    "空清单不算缺失",
    "不要遗漏任何确认通知或重排日期",
    "today_commitments",
    "today_work",
    "day_plans",
    "unfinished_yesterday",
    "unplaced",
    "missing_minutes",
    "confirm",
    "evidence",
    "changed_locked_days",
    "考勤和 Moodle 已废除",
    "已替你收掉",
    "过去 24 小时",
    "促销邮件永不列出",
    "另有 N 条，问我就列",
)
# 考勤和 Moodle 已于 2026-10 废除，早报不再读取或报告它们。
RETIRED_TEXT = ("get_moodle_assignments", "attendance.week", "Moodle 作业（")


def find_issues(prompt: str) -> list[str]:
    """只检查必需文字，权限约束使用明确原句，避免误认成授权。"""
    issues = [f"缺少必需内容：{text}" for text in REQUIRED_TEXT if text not in prompt]
    return issues + [f"含已废除的内容：{text}" for text in RETIRED_TEXT if text in prompt]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prompt", nargs="?", type=Path, default=PROMPT_PATH)
    args = parser.parse_args(argv)
    try:
        issues = find_issues(args.prompt.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        print(f"无法读取提示词：{exc}", file=sys.stderr)
        return 2
    if issues:
        print("\n".join(issues), file=sys.stderr)
        return 1
    print(f"检查通过：{args.prompt.name} 包含早报必需内容。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
