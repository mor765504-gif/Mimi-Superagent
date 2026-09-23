"""Lark status cards: view semantics, card shape, transitions, delivery rules, the Lark
client's outcome classes, and one smoke through a real Core socket."""
import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

from adapters.lark_status import brief, card, cli, views
from adapters.lark_status.lark import LarkClient, LarkRejected, LarkUnknown
from adapters.lark_status.state import StateStore, detect_transitions
from assisthub_core.core_protocol import CoreUnavailable

FIXTURES = Path(__file__).resolve().parents[1] / "lark_status" / "fixtures"
NOW = datetime(2026, 9, 22, 12, 0, tzinfo=timezone.utc)


def fixture(name):
    return json.loads((FIXTURES / ("%s.json" % name)).read_text(encoding="utf-8"))


def at(response, when):
    """The same overview observed at another time (as_of moves, content unchanged)."""
    return dict(response, as_of=when.isoformat())


class FakeCore:
    def __init__(self, *responses):
        self.responses = list(responses)

    def tool(self, name, args=None):
        item = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(item, Exception):
            raise item
        return item


class FakeLark:
    def __init__(self):
        self.calls, self.send_errors, self.update_errors, self.n = [], [], [], 0

    def send_card(self, chat_id, card_, uuid):
        self.calls.append(("send", chat_id, card_, uuid))
        if self.send_errors:
            raise self.send_errors.pop(0)
        self.n += 1
        return "om_%d" % self.n

    def update_card(self, message_id, card_):
        self.calls.append(("update", message_id, card_))
        if self.update_errors:
            raise self.update_errors.pop(0)


class ViewsTest(unittest.TestCase):
    def test_functional_view_schedule_first_and_grey_reasons(self):
        snap = views.build_snapshot(fixture("all_ok"))
        items = {i["key"]: i for i in snap["functional"]}
        self.assertEqual(snap["functional"][0]["key"], "schedule")
        self.assertEqual((items["schedule"]["color"], items["schedule"]["state"]), ("grey", "未上线"))
        self.assertEqual((items["whatsapp"]["color"], items["whatsapp"]["state"]), ("grey", "已停用"))
        self.assertEqual(items["moodle"]["color"], "green")

    def test_check_time_and_data_time_stay_separate(self):
        moodle = [i for i in views.build_snapshot(fixture("all_ok"))["functional"] if i["key"] == "moodle"][0]
        self.assertIsNotNone(moodle["checked_at"])
        self.assertIsNotNone(moodle["data_updated_at"])
        self.assertNotEqual(moodle["checked_at"], moodle["data_updated_at"])

    def test_colours_come_from_core_unchanged(self):
        response = fixture("all_ok")
        response["data"]["sources"]["moodle"]["color"] = "yellow"  # e.g. Core saw a stale probe
        moodle = [i for i in views.build_snapshot(response)["functional"] if i["key"] == "moodle"][0]
        self.assertEqual((moodle["color"], moodle["state"]), ("yellow", "注意"))

    def test_unavailable_is_explicit(self):
        for snap in (views.build_snapshot(fixture("core_unavailable")),
                     views.build_snapshot(None, error="Core 不可达", now=NOW)):
            self.assertFalse(snap["available"])
            self.assertEqual(views.notifiable_items(snap)[0]["color"], "red")


class CardTest(unittest.TestCase):
    def test_current_card_shape(self):
        c = card.render_current(views.build_snapshot(fixture("degraded")), NOW)
        self.assertEqual(c["schema"], "2.0")
        self.assertTrue(c["config"]["update_multi"])
        self.assertEqual(c["header"]["template"], "red")
        self.assertIn("日程", c["body"]["elements"][0]["content"].splitlines()[0])
        self.assertEqual(c["body"]["elements"][1]["tag"], "collapsible_panel")
        self.assertIn("卡片生成", c["body"]["elements"][-1]["content"])

    def test_unavailable_card_says_so(self):
        c = card.render_current(views.build_snapshot(fixture("core_unavailable")), NOW)
        self.assertEqual(c["header"]["template"], "grey")
        self.assertIn("无法读取系统状态", c["body"]["elements"][0]["content"])

    def test_oversized_engineering_view_is_truncated_under_limit(self):
        response = fixture("degraded")
        eng = response["data"]["engineering"]
        for i in range(600):
            eng["component-%03d" % i] = {"color": "yellow", "reason_code": "x", "summary": "长说明" * 20,
                                         "freshness_s": 10}
        c = card.render_current(views.build_snapshot(response), NOW)
        self.assertLessEqual(len(json.dumps(c, ensure_ascii=False).encode("utf-8")), card.MAX_CARD_BYTES)
        self.assertIn("已截断", json.dumps(c, ensure_ascii=False))


def item(key, color):
    return {"key": key, "label": key, "color": color}


class TransitionsTest(unittest.TestCase):
    def test_first_run_is_a_silent_baseline(self):
        transitions, colours = detect_transitions(None, [item("moodle", "red")])
        self.assertEqual((transitions, colours), ([], {"moodle": "red"}))

    def test_degrade_recover_and_no_repeat(self):
        t, _ = detect_transitions({"moodle": "green"}, [item("moodle", "red")])
        self.assertEqual([(x["from"], x["to"], x["kind"]) for x in t], [("green", "red", "degraded")])
        self.assertEqual(detect_transitions({"moodle": "red"}, [item("moodle", "red")])[0], [])
        t, _ = detect_transitions({"moodle": "red"}, [item("moodle", "green")])
        self.assertEqual(t[0]["kind"], "recovered")

    def test_grey_never_notifies_and_red_to_yellow_is_quiet(self):
        self.assertEqual(detect_transitions({"wa": "green"}, [item("wa", "grey")])[0], [])
        self.assertEqual(detect_transitions({"wa": "grey"}, [item("wa", "green")])[0], [])
        self.assertEqual(detect_transitions({"m": "red"}, [item("m", "yellow")])[0], [])
        # a problem on something previously grey or never seen still notifies
        self.assertEqual(len(detect_transitions({"wa": "grey"}, [item("wa", "red")])[0]), 1)
        self.assertEqual(len(detect_transitions({}, [item("new", "yellow")])[0]), 1)


class RunOnceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = StateStore(self.tmp / "state.json")
        self.lark = FakeLark()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_at(self, response, minutes):
        when = NOW + timedelta(minutes=minutes)
        if not isinstance(response, Exception):
            response = at(response, when)
        return cli.run_once(FakeCore(response), self.lark, self.store, "oc_chat", when)

    def kinds(self):
        return [c[0] for c in self.lark.calls]

    def test_first_send_then_in_place_updates_without_notification(self):
        self.assertEqual(self.run_at(fixture("all_ok"), 0)["current"], "ok")
        self.run_at(fixture("all_ok"), 1)
        self.run_at(fixture("degraded"), 2)  # baseline was all_ok, so this one notifies
        self.run_at(fixture("degraded"), 3)  # same problem again: no second notification
        self.assertEqual(self.kinds(), ["send", "update", "update", "send", "update"])
        state = self.store.load()
        self.assertEqual(state["current"]["message_id"], "om_1")
        self.assertEqual(state["notified"]["moodle"], "red")

    def test_first_run_with_problems_does_not_notify(self):
        self.run_at(fixture("degraded"), 0)
        self.assertEqual(self.kinds(), ["send"])

    def test_older_snapshot_cannot_overwrite_newer_card(self):
        self.run_at(fixture("all_ok"), 10)
        summary = self.run_at(fixture("degraded"), 5)
        self.assertEqual(summary["action"], "stale_skipped")
        self.assertEqual(self.kinds(), ["send"])

    def test_recovery_notifies_once(self):
        self.run_at(fixture("all_ok"), 0)
        self.run_at(fixture("degraded"), 1)
        self.run_at(fixture("all_ok"), 2)
        notes = [c for c in self.lark.calls if c[0] == "send"][1:]
        self.assertEqual([n[2]["header"]["title"]["content"] for n in notes], ["状态变差", "已恢复"])

    def test_expired_card_is_replaced_and_reference_updated(self):
        self.run_at(fixture("all_ok"), 0)
        self.lark.update_errors = [LarkRejected(230031, "older than 14 days")]
        summary = self.run_at(fixture("all_ok"), 1)
        self.assertEqual(summary["current"], "ok")
        self.assertEqual(self.store.load()["current"]["message_id"], "om_2")
        self.assertEqual([d["kind"] for d in self.store.load()["deliveries"]][-2:],
                         ["current_update", "current_replace"])

    def test_other_rejections_do_not_create_replacement_cards(self):
        self.run_at(fixture("all_ok"), 0)
        self.lark.update_errors = [LarkRejected(230001, "bad request")]
        summary = self.run_at(fixture("all_ok"), 1)
        self.assertEqual(summary["current"], "rejected")
        self.assertEqual(self.kinds(), ["send", "update"])
        self.assertEqual(self.store.load()["last_as_of"], at(fixture("all_ok"), NOW)["as_of"])

    def test_unknown_notification_is_retried_with_same_uuid(self):
        self.run_at(fixture("all_ok"), 0)
        self.lark.send_errors = [LarkUnknown("timeout")]
        self.assertEqual(self.run_at(fixture("degraded"), 1)["notification"], "unknown")
        self.assertNotEqual(self.store.load()["notified"].get("moodle"), "red")  # not yet delivered
        self.assertEqual(self.run_at(fixture("degraded"), 2)["notification"], "ok")
        sends = [c for c in self.lark.calls if c[0] == "send"][1:]
        self.assertEqual(len(sends), 2)
        self.assertEqual(sends[0][3], sends[1][3])  # same uuid: Lark delivers at most once
        self.assertEqual(self.store.load()["notified"]["moodle"], "red")
        self.assertEqual(self.run_at(fixture("degraded"), 3).get("notification"), None)

    def test_core_down_is_shown_and_notified(self):
        self.run_at(fixture("all_ok"), 0)
        summary = self.run_at(CoreUnavailable("no socket"), 1)
        self.assertFalse(summary["available"])
        self.assertEqual(summary["transitions"], [("core", "green", "red")])
        updated = [c for c in self.lark.calls if c[0] == "update"][-1][2]
        self.assertIn("无法读取系统状态", json.dumps(updated, ensure_ascii=False))


class MainTest(unittest.TestCase):
    def test_dry_run_touches_neither_lark_nor_state(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            lark = FakeLark()
            env = {"ASSISTHUB_CORE_SOCKET": "unused", "ASSISTHUB_LARK_STATUS_STATE": str(tmp / "s.json")}
            with redirect_stdout(io.StringIO()) as out:
                code = cli.main([], env=env, core=FakeCore(fixture("degraded")), lark=lark)
            self.assertEqual(code, 0)
            self.assertEqual(lark.calls, [])
            self.assertFalse((tmp / "s.json").exists())
            self.assertIn("current_card", json.loads(out.getvalue()))
        finally:
            shutil.rmtree(tmp)

    def test_send_requires_all_settings(self):
        with redirect_stdout(io.StringIO()):
            code = cli.main(["--send"], env={"ASSISTHUB_CORE_SOCKET": "x"}, core=FakeCore(fixture("all_ok")),
                            lark=FakeLark())
        self.assertEqual(code, 2)


class BriefTest(unittest.TestCase):
    MORNING = datetime(2026, 9, 23, 0, 0, tzinfo=timezone.utc)  # 08:00 UTC+8

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = StateStore(self.tmp / "state.json")
        self.lark = FakeLark()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def text(self, card_):
        return json.dumps(card_, ensure_ascii=False)

    def test_card_states_gaps_and_puts_today_first(self):
        c = brief.render_brief(fixture("brief_sample"), self.MORNING)
        text = self.text(c)
        self.assertIn("同步到 Google 日历", text)
        self.assertIn("👉 今天 **MGW3681**", text)
        self.assertIn("已过截止", text)
        self.assertIn("未提交", text)
        self.assertIn("费用未知", text)
        self.assertEqual(c["header"]["template"], "orange")  # something overdue

    def test_unwired_cost_ledger_is_not_reported_as_zero_spend(self):
        response = fixture("brief_sample")
        response["data"]["ai_cost"].update(call_count=0, cost_usd=0, ledger_ever_used=False)
        text = self.text(brief.render_brief(response, self.MORNING))
        self.assertIn("不代表没花钱", text)
        self.assertNotIn("没有记录到模型调用", text)

    def test_tasks_section(self):
        response = fixture("brief_sample")
        response["data"]["deadlines"]["overdue"] = []
        response["data"]["tasks"] = {"status": "ok", "overdue": [{"task_id": "t1", "title": "回复导师邮件",
                                     "due_at": "2026-09-22T10:00:00+00:00", "due_kind": "datetime"}],
                                     "today": [{"task_id": "t2", "title": "交报告", "due_at": "2026-09-23",
                                                "due_kind": "date"}],
                                     "upcoming_count": 2, "undated_count": 1, "snoozed_count": 0}
        c = brief.render_brief(response, self.MORNING)
        text = self.text(c)
        self.assertIn("已逾期", text)
        self.assertIn("交报告", text)
        self.assertIn("之后到期 2 项", text)
        self.assertEqual(c["header"]["template"], "orange")
        self.assertLess(text.index("待办"), text.index("签到码"))

    def test_schedule_section_lists_today_and_overload(self):
        response = fixture("brief_sample")
        response["data"]["deadlines"]["overdue"] = []
        response["data"]["schedule"] = {"status": "ok", "gaps": ["not projected to Google Calendar yet"],
            "items": [{"event_id": "e1", "title": "MGW3681 Tutorial", "starts_at": "2026-09-23T02:00:00+00:00",
                       "ends_at": "2026-09-23T04:00:00+00:00", "kind": "FIXED", "status": "confirmed",
                       "task_id": None},
                      {"event_id": "e2", "title": "写论文", "starts_at": "2026-09-23T06:00:00+00:00",
                       "ends_at": "2026-09-23T08:00:00+00:00", "kind": "WORK_BLOCK", "status": "planned",
                       "task_id": "t1"}],
            "unplaced": [{"task_id": "t2", "title": "复习", "missing_minutes": 90,
                          "due_at": "2026-09-24T12:00:00+00:00", "reason": "no_capacity_before_due"}]}
        c = brief.render_brief(response, self.MORNING)
        text = self.text(c)
        self.assertIn("10:00–12:00　MGW3681 Tutorial", text)
        self.assertIn("安排的工作块", text)
        self.assertIn("待确认", text)
        self.assertIn("排不下", text)
        self.assertIn("还差 90 分钟", text)
        self.assertIn("同步到 Google 日历", text)
        self.assertEqual(c["header"]["template"], "orange")

    def test_mail_and_drive_sections(self):
        response = fixture("brief_sample")
        self.assertNotIn("📧", self.text(brief.render_brief(response, self.MORNING)))  # older Core: no section
        response["data"]["mail"] = {"status": "ok", "gaps": [], "unread_more": 0, "bulk_unread": 4,
            "unread": [{"from": "Tutor", "subject": "Quiz moved", "snippet": "the quiz", "important": True,
                        "at": "2026-09-22T23:30:00+00:00"}],
            "no_reply": [{"to": "Prof", "subject": "Extension?", "last_at": "2026-09-19T00:00:00+00:00"}],
            "no_reply_more": 0}
        response["data"]["drive"] = {"status": "ok", "gaps": [], "more": 0, "items": [
            {"name": "Group report", "link": "https://docs/f1", "by": "Alex", "at": "2026-09-22T20:00:00+00:00",
             "newly_shared": False}]}
        text = self.text(brief.render_brief(response, self.MORNING))
        self.assertIn("⭐ **Tutor**　Quiz moved", text)
        self.assertIn("推广/通知类未读 4 封", text)
        self.assertIn("没回音　Extension?", text)
        self.assertIn("[Group report](https://docs/f1)", text)
        self.assertIn("Alex 改了", text)
        response["data"]["mail"] = {"status": "unknown", "gaps": ["gmail: nothing in Core yet"], "unread": [],
                                    "no_reply": []}
        self.assertIn("还没读到邮件", self.text(brief.render_brief(response, self.MORNING)))

    def test_pending_decisions_go_first(self):
        response = fixture("brief_sample")
        response["data"]["actions"] = {"status": "ok", "approved_count": 1, "waiting_for_you": [
            {"id": "a1", "action_type": "move_event", "level": "P1", "target": "calendar",
             "summary": "和导师碰头挪到周四 16:00", "subject_id": "e9"},
            {"id": "a2", "action_type": "followup_draft", "level": "P2", "target": "导师",
             "summary": "催一下选题", "subject_id": "w1"}]}
        c = brief.render_brief(response, self.MORNING)
        text = self.text(c)
        self.assertIn("等你决定", c["body"]["elements"][0]["content"])
        self.assertIn("改时间", text)
        self.assertIn("催办草稿", text)
        self.assertIn("还没执行", text)
        self.assertIn("已同意待执行 1 项", text)
        # nothing to decide: the section is absent rather than an empty heading
        response["data"]["actions"] = {"status": "empty", "waiting_for_you": [], "approved_count": 0}
        self.assertNotIn("等你决定", self.text(brief.render_brief(response, self.MORNING)))

    def test_waiting_section(self):
        response = fixture("brief_sample")
        response["data"]["deadlines"]["overdue"] = []
        response["data"]["waiting"] = {
            "status": "ok",
            "overdue": [{"waiting_id": "w1", "subject": "导师确认选题", "counterparty": "导师",
                         "expect_by": "2026-09-22", "last_event_at": "2026-09-18T02:00:00+00:00"}],
            "quiet": [{"waiting_id": "w2", "subject": "退款", "counterparty": None, "expect_by": None,
                       "last_event_at": "2026-09-15T02:00:00+00:00"}],
            "received": [{"waiting_id": "w3", "subject": "成绩复核", "counterparty": "教务",
                          "expect_by": None, "last_event_at": "2026-09-22T02:00:00+00:00"}],
            "waiting_count": 2, "needs_more_count": 1}
        text = self.text(brief.render_brief(response, self.MORNING))
        self.assertIn("过了期望时间", text)
        self.assertIn("可以催一下", text)
        self.assertIn("要不要算办完", text)
        self.assertIn("还缺材料 1 项", text)

    def test_failed_brief_never_reads_as_a_quiet_day(self):
        c = brief.render_brief(None, self.MORNING)
        self.assertEqual(c["header"]["template"], "red")
        self.assertIn("不代表今天没事", self.text(c))

    def send(self, minutes=0, test=False, response="brief_sample"):
        core = FakeCore(fixture(response) if response else CoreUnavailable("down"))
        return cli.run_brief(core, self.lark, self.store, "oc_chat", self.MORNING + timedelta(minutes=minutes), test=test)

    def test_once_per_day(self):
        self.assertEqual(self.send()["brief"], "ok")
        self.assertEqual(self.send(5)["brief"], "already_sent")
        self.assertEqual(len(self.lark.calls), 1)

    def test_unknown_is_retried_with_the_same_uuid(self):
        self.lark.send_errors = [LarkUnknown("timeout")]
        self.assertEqual(self.send()["brief"], "unknown")
        self.assertEqual(self.send(10)["brief"], "ok")
        self.assertEqual(self.lark.calls[0][3], self.lark.calls[1][3])

    def test_late_catch_up_is_skipped_and_recorded(self):
        self.assertEqual(self.send(minutes=5 * 60)["brief"], "outside_window")  # 13:00
        self.assertEqual(self.lark.calls, [])
        self.assertEqual(self.store.load()["briefs"]["2026-09-23"]["outcome"], "missed_window")

    def test_test_send_is_marked_and_does_not_use_up_the_day(self):
        self.assertEqual(self.send(minutes=-10 * 60, test=True)["brief"], "ok")  # 22:00 the evening before
        self.assertIn("【测试】", self.text(self.lark.calls[0][2]))
        self.assertEqual(self.send()["brief"], "ok")
        self.assertEqual(len(self.lark.calls), 2)

    def test_core_down_still_sends_an_honest_card(self):
        summary = self.send(response=None)
        self.assertEqual((summary["brief"], summary["core"]), ("ok", "unavailable"))
        self.assertIn("生成失败", self.text(self.lark.calls[0][2]))

    def test_dry_run_sends_nothing(self):
        with redirect_stdout(io.StringIO()) as out:
            code = cli.main(["--brief"], env={"ASSISTHUB_CORE_SOCKET": "x"},
                            core=FakeCore(fixture("brief_sample")), lark=self.lark)
        self.assertEqual(code, 0)
        self.assertEqual(self.lark.calls, [])
        self.assertIn("早安", out.getvalue())


class LarkClientTest(unittest.TestCase):
    def client(self, replies):
        self.requests = []

        def http(method, url, headers, body, timeout_s):
            self.requests.append((method, url, headers, json.loads(body)))
            reply = replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply[0], json.dumps(reply[1]).encode()
        return LarkClient("cli_app", "s3cret", "lark", http=http, clock=lambda: 0.0)

    TOKEN = (200, {"code": 0, "tenant_access_token": "t-1", "expire": 7200})

    def test_send_uses_lark_domain_uuid_and_caches_token(self):
        c = self.client([self.TOKEN, (200, {"code": 0, "data": {"message_id": "om_9"}}),
                         (200, {"code": 0, "data": {}})])
        self.assertEqual(c.send_card("oc_1", {"schema": "2.0"}, "u-1"), "om_9")
        c.update_card("om_9", {"schema": "2.0"})
        urls = [r[1] for r in self.requests]
        self.assertEqual(len(urls), 3)  # one token fetch for two calls
        self.assertTrue(all(u.startswith("https://open.larksuite.com/") for u in urls))
        self.assertEqual(self.requests[1][3]["uuid"], "u-1")
        self.assertIn("receive_id_type=chat_id", urls[1])
        self.assertEqual(self.requests[2][0], "PATCH")

    def test_outcome_classes(self):
        cases = [((400, {"code": 230031, "msg": "too old"}), LarkRejected, True),
                 ((400, {"code": 230001, "msg": "bad"}), LarkRejected, False),
                 ((400, {"code": 230020, "msg": "rate"}), LarkUnknown, None),
                 ((502, {}), LarkUnknown, None),
                 (LarkUnknown("network: TimeoutError"), LarkUnknown, None)]
        for reply, exc_type, replaceable in cases:
            c = self.client([self.TOKEN, reply])
            with self.assertRaises(exc_type) as cm:
                c.update_card("om_1", {})
            if replaceable is not None:
                self.assertEqual(cm.exception.replaceable, replaceable)

    def test_secret_never_in_error_text(self):
        c = self.client([(400, {"code": 10014, "msg": "app secret invalid"})])
        with self.assertRaises(LarkRejected) as cm:
            c.send_card("oc_1", {}, "u")
        self.assertNotIn("s3cret", str(cm.exception))


class CoreSocketSmokeTest(unittest.TestCase):
    """Cross-boundary: a real Core server answers get_system_overview over its socket,
    including the new data_updated_at, and the adapter renders it."""

    def test_overview_over_socket_renders(self):
        from adapters.mapping.moodle import map_moodle_assignment
        from assisthub_core import server as srv
        from assisthub_core.core_protocol import CoreClient

        tmp = Path(tempfile.mkdtemp(dir="/tmp"))
        server = srv.CoreServer(tmp / "core.db", tmp / "blobs", tmp / "core.sock")
        server.start()
        try:
            client = CoreClient(tmp / "core.sock")
            now = datetime.now(timezone.utc)
            client.ingest(map_moodle_assignment(
                {"externalId": 1, "courseExternalId": "FIT5147", "title": "A1", "url": "https://moodle.invalid/1",
                 "dueAt": None, "dueText": "TBC", "submissionStatus": "not submitted"}, now.isoformat()))
            client.report_health([{"component_id": "moodle-full-sync", "source": "moodle", "health": "healthy",
                                   "reason_code": "ok", "summary": None, "observed_at": now.isoformat()}])
            snap = cli.fetch_snapshot(client, now)
            moodle = [i for i in snap["functional"] if i["key"] == "moodle"][0]
            self.assertEqual(moodle["color"], "green")
            self.assertIsNotNone(moodle["data_updated_at"])
            self.assertIn("课程与作业", json.dumps(card.render_current(snap, now), ensure_ascii=False))
        finally:
            server.stop()
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
