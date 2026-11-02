import json
import unittest
from datetime import datetime
from pathlib import Path

from adapters.lark_status.brief import _schedule_md, render_brief


def schedule(**fields):
    return {
        "status": "ok", "today_commitments": [], "today_work": [],
        "unfinished_yesterday": [], "unplaced": [], "gaps": [],
        "lock_conflicts": [], **fields,
    }


class BriefScheduleTests(unittest.TestCase):
    def setUp(self):
        self.commitment = {
            "event_id": "event-1", "title": "讨论课",
            "starts_at": "2026-10-19T02:00:00Z", "ends_at": "2026-10-19T03:00:00Z",
            "kind": "SEMI_FIXED", "status": "confirmed", "task_id": None,
        }
        self.work = {
            "plan_id": "plan-1", "task_id": "task-1", "plan_date": "2026-10-19",
            "title": "写报告", "minutes": 90, "due_at": "2026-10-20T18:00:00Z",
            "status": "planned", "estimate_assumed": False,
        }
        self.unplaced = {
            "title": "读文献", "missing_minutes": 45,
            "due_at": "2026-10-21T12:00:00Z", "reason": "capacity",
        }

    def test_schema18_schedule_renders_commitments_work_and_unplaced(self):
        text = _schedule_md(schedule(today_commitments=[self.commitment],
                                     today_work=[self.work], unplaced=[self.unplaced]))
        self.assertIn("10:00–11:00　讨论课（可商量）", text)
        self.assertIn("\n工作　写报告　90 分钟", text)
        self.assertIn("<font color='grey'>截止 10-21</font>", text)
        self.assertIn("排不下</font>　读文献", text)
        self.assertIn("还差 45 分钟", text)
        self.assertNotIn("今天没有安排", text)

    def test_each_schema18_group_prevents_empty_message(self):
        cases = [
            ("today_commitments", self.commitment, "10:00–11:00　讨论课（可商量）"),
            ("today_work", self.work, "工作　写报告　90 分钟"),
            ("unfinished_yesterday", self.work, "昨天没做完 1 项：写报告"),
            ("unplaced", self.unplaced, "还差 45 分钟"),
        ]
        for field, row, expected in cases:
            with self.subTest(field=field):
                text = _schedule_md(schedule(**{field: [row]}))
                self.assertIn(expected, text)
                self.assertNotIn("今天没有安排", text)

    def test_locked_work_without_deadline_and_unfinished_summary(self):
        text = _schedule_md(schedule(
            today_work=[dict(self.work, status="locked", due_at=None)],
            unfinished_yesterday=[self.work, dict(self.work, title="准备演示")],
        ))
        self.assertIn("工作　写报告　90 分钟", text)
        self.assertNotIn("截止", text)
        self.assertIn("<font color='orange'>昨天没做完 2 项：写报告、准备演示</font>", text)

    def test_all_groups_empty(self):
        text = _schedule_md(schedule(status="empty"))
        self.assertIn("今天没有安排", text)
        self.assertIn("每 15 分钟同步到 Google 日历", text)

    def test_legacy_items_keep_time_kind_and_confirmation_markers(self):
        text = _schedule_md({"status": "ok", "items": [
            self.commitment,
            dict(self.commitment, title="固定会议", kind="FIXED", status="tentative"),
        ]})
        self.assertIn("10:00–11:00　讨论课（可商量）", text)
        self.assertIn("10:00–11:00　固定会议（待确认）", text)
        self.assertNotIn("今天没有安排", text)

    def test_unavailable_remains_unavailable(self):
        self.assertEqual(_schedule_md({"status": "unavailable", "error": "offline"}),
                         "日程读不到（offline）")

    def test_card_filters_commitments_by_brief_local_date(self):
        response = json.loads((Path(__file__).parents[1] / "fixtures/brief_sample.json").read_text())
        response["data"]["date"] = "2026-10-19"
        response["data"]["schedule"] = schedule(today_commitments=[
            self.commitment,
            dict(self.commitment, title="凌晨课", starts_at="2026-10-18T16:30:00Z"),
            dict(self.commitment, title="明天课", starts_at="2026-10-19T16:30:00Z"),
            dict(self.commitment, title="昨天课", starts_at="2026-10-18T15:30:00Z"),
        ])
        # Rendering can happen later; the response's brief date is authoritative.
        card = render_brief(response, datetime.fromisoformat("2026-10-20T08:00:00+08:00"))
        text = card["body"]["elements"][0]["content"]
        self.assertIn("讨论课", text)
        self.assertIn("凌晨课", text)
        self.assertNotIn("明天课", text)
        self.assertNotIn("昨天课", text)


if __name__ == "__main__":
    unittest.main()
