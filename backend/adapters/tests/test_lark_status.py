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
from unittest.mock import patch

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
    def test_cli_private_binding_reads_real_socket_and_denies_missing_or_revoked(self):
        from assisthub_core.server import CoreServer
        from assisthub_core.core_protocol import CoreClient, CoreError
        from core.tests.authority_fixture import client_for
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir='/tmp') as scratch:
            root = Path(scratch)
            server = CoreServer(root/'core.db', root/'blobs', root/'core.sock')
            server.start()
            try:
                trusted = client_for(server)
                clients = []
                def connect(*args, **kwargs):
                    client = CoreClient(*args, **kwargs)
                    clients.append(client)
                    return client
                env = {'ASSISTHUB_CORE_SOCKET': str(root/'core.sock')}
                lark = FakeLark()
                with patch.object(cli, 'CoreClient', side_effect=connect):
                    with redirect_stdout(io.StringIO()):
                        self.assertEqual(cli.main([], env=env, lark=lark,
                                                  binding_ref=trusted.binding_ref), 0)
                    self.assertIsInstance(clients[-1].tool('get_system_overview')['data'], dict)
                    server.tool_authority.revoke(trusted.binding_ref)
                    for reference in (None, trusted.binding_ref):
                        with self.subTest(reference='missing' if reference is None else 'revoked'):
                            with redirect_stdout(io.StringIO()):
                                cli.main([], env=env, lark=lark, binding_ref=reference)
                            with self.assertRaises(CoreError):
                                clients[-1].tool('get_system_overview')
                self.assertEqual(lark.calls, [])
            finally:
                server.stop()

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
        from core.tests.authority_fixture import client_for

        tmp = Path(tempfile.mkdtemp(dir="/tmp"))
        server = srv.CoreServer(tmp / "core.db", tmp / "blobs", tmp / "core.sock")
        server.start()
        try:
            client = client_for(server)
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



class D14BriefDeliveryTest(unittest.TestCase):
    """Actual daily consumer and LarkClient through synthetic HTTP; no network."""
    MORNING = BriefTest.MORNING
    REVISION = 'a' * 64
    OTHER_REVISION = 'b' * 64
    TOKEN = LarkClientTest.TOKEN

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = StateStore(self.tmp / 'state.json')
        self.requests = []
        self.before_effect = None

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def response(self, revision=None, changed=False):
        response = fixture('brief_sample')
        response['data']['revision'] = self.REVISION if revision is None else revision
        response['data']['notification'] = {'material_change':False, 'last_notified_revision':'untrusted'}
        if changed:
            response['data']['deadlines']['due_soon'][0]['title'] = 'Synthetic changed title'
        return response

    def client(self, replies):
        replies = list(replies)
        def http(method, url, headers, body, timeout_s):
            if '/auth/' in url:
                return self.TOKEN[0], json.dumps(self.TOKEN[1]).encode()
            self.requests.append((method, url, body))
            if self.before_effect is not None:
                self.before_effect()
            reply = replies.pop(0)
            if isinstance(reply, BaseException):
                raise reply
            return reply[0], json.dumps(reply[1]).encode()
        return LarkClient('synthetic-app', 'synthetic-secret', http=http, clock=lambda:0.0)

    def deliver(self, client, response=None, minutes=0, chat='oc_chat', test=False, now=None):
        core = FakeCore(self.response() if response is None else response)
        return cli.run_brief(core, client, self.store, chat,
                             now or self.MORNING+timedelta(minutes=minutes), test=test)

    def success(self, message_id='om_bound'):
        return 200, {'code':0, 'data':{'message_id':message_id}}

    def test_real_code_zero_valid_id_binds_and_records_success_revision(self):
        checked=[]
        def durable():
            state=self.store.load()
            pending=state['briefs']['2026-09-23']
            wire=json.loads(self.requests[-1][2])
            self.assertEqual(pending['outcome'],'pending')
            self.assertEqual(pending['card'],json.loads(wire['content']))
            self.assertEqual(pending['uuid'],wire['uuid'])
            self.assertEqual(pending['chat_id'],wire['receive_id'])
            self.assertEqual(pending['revision'],self.REVISION)
            self.assertNotIn('oc_chat',state.get('brief_last_success',{}))
            checked.append(True)
        self.before_effect=durable
        result=self.deliver(self.client([self.success()]))
        self.assertEqual(result['brief'],'ok')
        state=self.store.load()
        self.assertEqual(state['brief_last_success']['oc_chat']['revision'],self.REVISION)
        self.assertEqual(state['brief_last_success']['oc_chat']['message_id'],'om_bound')
        self.assertEqual(state['briefs']['2026-09-23']['outcome'],'ok')
        self.assertEqual(checked,[True])

    def test_missing_null_blank_and_nonstring_ids_are_unknown_not_success(self):
        for data in ({},{'message_id':None},{'message_id':''},{'message_id':'  \t'},
                     {'message_id':17},None):
            with self.subTest(data=data):
                self.store=StateStore(self.tmp / ('invalid-%s.json'%len(self.requests)))
                reply=(200,{'code':0,'data':data})
                result=self.deliver(self.client([reply]))
                self.assertEqual(result['brief'],'unknown')
                state=self.store.load()
                self.assertEqual(state['briefs']['2026-09-23']['outcome'],'unknown')
                self.assertIsNone(state['deliveries'][-1]['message_id'])
                self.assertNotIn('oc_chat',state.get('brief_last_success',{}))
                self.assertNotEqual(state['deliveries'][-1]['outcome'],'ok')

    def test_unknown_retry_after_core_and_body_change_is_exact_original_request(self):
        client=self.client([(502,{}), self.success()])
        self.assertEqual(self.deliver(client)['brief'],'unknown')
        first=self.requests[0][2]
        changed=self.response(self.OTHER_REVISION,changed=True)
        result=self.deliver(client,changed,minutes=10)
        self.assertEqual(result['brief'],'ok')
        self.assertEqual(first,self.requests[1][2])
        state=self.store.load()
        self.assertEqual(state['brief_last_success']['oc_chat']['revision'],self.REVISION)
        self.assertNotIn('Synthetic changed title',json.loads(self.requests[1][2])['content'])

    def test_changed_target_refuses_pending_replay_without_fetch_or_send(self):
        client=self.client([(502,{})])
        self.deliver(client)
        before=self.store.path.read_bytes()
        class NoRead:
            def tool(self,*args):
                raise AssertionError('must not fetch a fresh body for pending target mismatch')
        result=cli.run_brief(NoRead(),client,self.store,'oc_elsewhere',self.MORNING+timedelta(minutes=5))
        self.assertEqual(result['brief'],'unknown')
        self.assertEqual(len(self.requests),1)
        self.assertEqual(before,self.store.path.read_bytes())

    def test_legacy_unknown_and_pending_without_original_body_refuse_unsafe_replay(self):
        for outcome in ('unknown','pending'):
            with self.subTest(outcome=outcome):
                state=self.store.load()
                state['briefs']={'2026-09-23':{'outcome':outcome,'uuid':'legacy','at':self.MORNING.isoformat()}}
                self.store.save(state)
                before=self.store.path.read_bytes()
                result=self.deliver(self.client([]),minutes=5)
                self.assertEqual(result['brief'],'unknown')
                self.assertEqual(self.requests,[])
                self.assertEqual(before,self.store.path.read_bytes())
                self.assertNotIn('oc_chat',self.store.load().get('brief_last_success',{}))

    def test_crash_after_durable_pending_before_effect_recovers_identical_binding(self):
        class Crash(BaseException):
            pass
        checked=[]
        def crash():
            pending=self.store.load()['briefs']['2026-09-23']
            self.assertEqual(pending['outcome'],'pending')
            checked.append(pending)
            raise Crash('synthetic interruption before effect')
        self.before_effect=crash
        with self.assertRaises(Crash):
            self.deliver(self.client([self.success()]))
        original=self.requests[0][2]
        self.before_effect=None
        self.store=StateStore(self.store.path)  # restart with only the durable state file
        result=self.deliver(self.client([self.success()]),self.response(self.OTHER_REVISION,True),minutes=10)
        self.assertEqual(result['brief'],'ok')
        self.assertEqual(original,self.requests[1][2])
        self.assertEqual(self.store.load()['brief_last_success']['oc_chat']['revision'],self.REVISION)
        self.assertEqual(len(checked),1)

    def test_unknown_rejected_and_none_sends_preserve_prior_success_revision(self):
        self.deliver(self.client([self.success()]))
        original=self.store.load()['brief_last_success']['oc_chat']
        for index,reply in enumerate(((502,{}),(400,{'code':230001,'msg':'synthetic refusal'}),self.success(None)),1):
            result=self.deliver(self.client([reply]),self.response(self.OTHER_REVISION),
                                now=self.MORNING+timedelta(days=index))
            self.assertIn(result['brief'],('unknown','rejected'))
            self.assertEqual(original,self.store.load()['brief_last_success']['oc_chat'])

    def test_test_send_and_unknown_recovery_are_separate_from_normal_pending(self):
        self.deliver(self.client([(502,{})]))
        normal=self.store.load()['briefs']['2026-09-23']
        result=self.deliver(self.client([self.success('om_test')]),minutes=5,test=True)
        self.assertEqual(result['brief'],'ok')
        state=self.store.load()
        self.assertEqual(normal,state['briefs']['2026-09-23'])
        self.assertNotIn('oc_chat',state.get('brief_last_success',{}))
        self.assertNotEqual(json.loads(self.requests[0][2])['uuid'],json.loads(self.requests[1][2])['uuid'])
        self.deliver(self.client([self.success('om_daily')]),minutes=10)
        self.assertEqual(self.requests[0][2],self.requests[2][2])
        self.assertEqual(self.store.load()['brief_last_success']['oc_chat']['message_id'],'om_daily')

    def test_next_day_same_revision_still_sends_daily_with_distinct_uuid(self):
        client=self.client([self.success('om_day1'),self.success('om_day2')])
        self.assertEqual(self.deliver(client)['brief'],'ok')
        self.assertEqual(self.deliver(client,now=self.MORNING+timedelta(days=1))['brief'],'ok')
        self.assertEqual(len(self.requests),2)
        first,second=(json.loads(r[2]) for r in self.requests)
        self.assertNotEqual(first['uuid'],second['uuid'])
        self.assertEqual(self.store.load()['brief_last_success']['oc_chat']['revision'],self.REVISION)
        self.assertEqual(self.store.load()['brief_last_success']['oc_chat']['date'],'2026-09-24')

    def test_success_is_scoped_to_target_and_core_gets_no_delivery_state_args(self):
        calls=[]
        response=self.response()
        class ReadCore:
            def tool(self,name,args=None):
                calls.append((name,args))
                return response
        client=self.client([self.success('om_a'),self.success('om_b')])
        self.assertEqual(cli.run_brief(ReadCore(),client,self.store,'oc_chat',self.MORNING)['brief'],'ok')
        self.assertEqual(cli.run_brief(ReadCore(),client,self.store,'oc_other',self.MORNING)['brief'],'ok')
        state=self.store.load()
        self.assertEqual(state['brief_last_success']['oc_chat']['message_id'],'om_a')
        self.assertEqual(state['brief_last_success']['oc_other']['message_id'],'om_b')
        self.assertEqual(calls,[('get_brief',None),('get_brief',None)])
        self.assertEqual(cli.run_brief(ReadCore(),client,self.store,'oc_chat',self.MORNING)['brief'],'already_sent')
        self.assertEqual(cli.run_brief(ReadCore(),client,self.store,'oc_other',self.MORNING)['brief'],'already_sent')


    def test_real_unknown_and_rejected_response_classes_keep_receipts_and_revision(self):
        cases=[((429,{'code':230020,'msg':'synthetic rate limit'}),'unknown'),
               (LarkUnknown('synthetic network timeout'),'unknown'),
               ((400,{'code':230001,'msg':'synthetic rejection'}),'rejected')]
        for index,(reply,outcome) in enumerate(cases):
            with self.subTest(outcome=outcome,index=index):
                self.store=StateStore(self.tmp/('class-%d.json'%index))
                client=self.client([reply,self.success()])
                self.assertEqual(self.deliver(client)['brief'],outcome)
                state=self.store.load()
                self.assertEqual(state['deliveries'][-1]['outcome'],outcome)
                self.assertEqual(state['briefs']['2026-09-23']['outcome'],outcome)
                first=self.requests[-1][2]
                self.assertEqual(self.deliver(client,self.response(self.OTHER_REVISION,True),minutes=10)['brief'],'ok')
                self.assertEqual(self.requests[-1][2],first)
                state=self.store.load()
                self.assertEqual([entry['outcome'] for entry in state['deliveries']],[outcome,'ok'])
                self.assertEqual(state['brief_last_success']['oc_chat']['revision'],self.REVISION)

    def test_code_zero_missing_data_and_missing_id_retry_same_request(self):
        for index,body in enumerate(({'code':0},{'code':0,'data':{}})):
            with self.subTest(body=body):
                self.store=StateStore(self.tmp/('missing-%d.json'%index))
                client=self.client([(200,body),self.success()])
                self.assertEqual(self.deliver(client)['brief'],'unknown')
                first=self.requests[-1][2]
                self.assertEqual(self.deliver(client,self.response(self.OTHER_REVISION,True),minutes=10)['brief'],'ok')
                self.assertEqual(self.requests[-1][2],first)
                self.assertEqual(self.store.load()['brief_last_success']['oc_chat']['revision'],self.REVISION)

    def test_unknown_test_retry_preserves_test_payload_and_normal_success(self):
        self.deliver(self.client([self.success('om_daily')]))
        original=self.store.load()['brief_last_success']['oc_chat']
        client=self.client([(502,{}),self.success('om_test')])
        self.assertEqual(self.deliver(client,self.response(self.OTHER_REVISION),minutes=5,test=True)['brief'],'unknown')
        first=self.requests[-1][2]
        self.assertIn('【测试】',json.loads(first)['content'])
        self.assertEqual(self.deliver(client,self.response('c'*64,True),minutes=10,test=True)['brief'],'ok')
        self.assertEqual(self.requests[-1][2],first)
        self.assertEqual(self.store.load()['brief_last_success']['oc_chat'],original)
        self.assertEqual(self.store.load()['briefs']['2026-09-23']['message_id'],'om_daily')

    def test_legacy_claimed_success_cannot_initialize_success_revision(self):
        for index,record in enumerate(({'outcome':'ok','uuid':'legacy','message_id':'om_legacy'},
            {'outcome':'ok','uuid':'legacy','message_id':None,'chat_id':'oc_chat'})):
            with self.subTest(record=record):
                self.store=StateStore(self.tmp/('legacy-ok-%d.json'%index))
                state=self.store.load()
                state['briefs']={'2026-09-23':record}
                self.store.save(state)
                before=self.store.path.read_bytes()
                self.assertEqual(self.deliver(self.client([]))['brief'],'unknown')
                self.assertEqual(self.store.path.read_bytes(),before)
                self.assertNotIn('oc_chat',self.store.load().get('brief_last_success',{}))

    def test_outside_window_pending_is_not_sent_and_missing_core_revision_does_not_advance(self):
        client=self.client([(502,{})])
        self.deliver(client)
        original=self.store.path.read_bytes()
        self.assertEqual(self.deliver(client,minutes=5*60)['brief'],'outside_window')
        self.assertEqual(self.store.path.read_bytes(),original)
        self.assertEqual(len(self.requests),1)
        self.deliver(self.client([self.success('om_recovered')]),minutes=10)
        success=self.store.load()['brief_last_success']['oc_chat']
        no_revision=fixture('brief_sample')
        self.assertEqual(self.deliver(self.client([self.success('om_no_revision')]),no_revision,
                                     now=self.MORNING+timedelta(days=1))['brief'],'ok')
        self.assertEqual(success,self.store.load()['brief_last_success']['oc_chat'])
        unavailable=CoreUnavailable('synthetic offline')
        self.assertEqual(self.deliver(self.client([self.success('om_offline')]),unavailable,
                                     now=self.MORNING+timedelta(days=2))['brief'],'ok')
        self.assertEqual(success,self.store.load()['brief_last_success']['oc_chat'])

    def test_actual_core_socket_to_consumer_and_real_lark_client_records_core_revision(self):
        from assisthub_core import server as srv
        from core.tests.authority_fixture import client_for
        socket_home=Path(tempfile.mkdtemp(dir='/tmp'))
        server=srv.CoreServer(socket_home/'core.db',socket_home/'blobs',socket_home/'core.sock')
        server.start()
        try:
            core=client_for(server)
            response=core.tool('get_brief')
            revision=response['data']['revision']
            self.assertEqual(len(revision),64)
            client=self.client([self.success('om_socket')])
            result=cli.run_brief(core,client,self.store,'oc_socket',self.MORNING)
            self.assertEqual(result['brief'],'ok')
            state=self.store.load()
            self.assertEqual(state['brief_last_success']['oc_socket']['revision'],revision)
            self.assertEqual(state['brief_last_success']['oc_socket']['message_id'],'om_socket')
            sent=json.loads(self.requests[-1][2])
            self.assertEqual(json.loads(sent['content']),state['briefs']['2026-09-23']['card'])
        finally:
            server.stop()
            shutil.rmtree(socket_home,ignore_errors=True)


    def test_test_send_does_not_prune_normal_daily_records(self):
        state=self.store.load()
        state['briefs']={'2026-08-%02d'%day:{'outcome':'ok','message_id':'om_%d'%day} for day in range(1,21)}
        original=json.loads(json.dumps(state['briefs']))
        self.store.save(state)
        self.assertEqual(self.deliver(self.client([self.success('om_test')]),test=True)['brief'],'ok')
        self.assertEqual(self.store.load()['briefs'],original)


class D14RetryWindowRepairTest(unittest.TestCase):
    """Bounded retry timing with actual StateStore/LarkClient and synthetic HTTP."""
    MORNING = D14BriefDeliveryTest.MORNING
    REVISION = D14BriefDeliveryTest.REVISION
    OTHER_REVISION = D14BriefDeliveryTest.OTHER_REVISION
    TOKEN = D14BriefDeliveryTest.TOKEN
    setUp = D14BriefDeliveryTest.setUp
    tearDown = D14BriefDeliveryTest.tearDown
    response = D14BriefDeliveryTest.response
    client = D14BriefDeliveryTest.client
    deliver = D14BriefDeliveryTest.deliver
    success = D14BriefDeliveryTest.success

    def assert_refused(self, minutes=10, test=False, expected='unknown'):
        before = self.store.path.read_bytes()
        count = len(self.requests)
        result = self.deliver(self.client([self.success('om_unsafe')]),
                              self.response(self.OTHER_REVISION, True),
                              minutes=minutes, test=test)
        self.assertEqual(result['brief'], expected)
        self.assertEqual(len(self.requests), count)
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_original_one_hour_interval_is_durable_before_first_effect(self):
        observed = []
        def durable():
            record = self.store.load()['briefs']['2026-09-23']
            self.assertEqual(record['outcome'], 'pending')
            self.assertEqual(record.get('first_attempt_at'), self.MORNING.isoformat())
            self.assertEqual(record.get('retry_deadline'),
                             (self.MORNING+timedelta(hours=1)).isoformat())
            observed.append(record['uuid'])
        self.before_effect = durable
        self.assertEqual(self.deliver(self.client([self.success()]))['brief'], 'ok')
        self.assertEqual(len(observed), 1)

    def test_expired_unknown_and_crash_pending_preserve_receipt_and_last_success(self):
        for outcome in ('unknown', 'pending'):
            for minutes in (60, 61):
                with self.subTest(outcome=outcome, minutes=minutes):
                    self.store = StateStore(self.tmp/('%s-%d.json'%(outcome, minutes)))
                    self.deliver(self.client([self.success('om_previous')]),
                                 now=self.MORNING-timedelta(days=1))
                    self.deliver(self.client([(502, {})]), self.response(self.OTHER_REVISION))
                    state = self.store.load()
                    state['briefs']['2026-09-23']['outcome'] = outcome
                    self.store.save(state)
                    self.assert_refused(minutes=minutes)
                    self.assertEqual(self.store.load()['brief_last_success']['oc_chat']['message_id'],
                                     'om_previous')

    def test_missing_timing_is_not_reconstructed_from_mutable_at(self):
        for missing in (('first_attempt_at',), ('retry_deadline',),
                        ('first_attempt_at', 'retry_deadline'), ('at',)):
            with self.subTest(missing=missing):
                self.store = StateStore(self.tmp/('missing-%d.json'%len(self.requests)))
                self.deliver(self.client([(502, {})]))
                state = self.store.load()
                record = state['briefs']['2026-09-23']
                for field in missing:
                    record.pop(field, None)
                self.store.save(state)
                self.assert_refused()

    def test_invalid_naive_future_and_inconsistent_timing_fail_closed(self):
        cases = [
            {'first_attempt_at': 'bad timestamp'},
            {'first_attempt_at': None},
            {'first_attempt_at': 17},
            {'first_attempt_at': self.MORNING.replace(tzinfo=None).isoformat()},
            {'retry_deadline': 'bad timestamp'},
            {'retry_deadline': (self.MORNING+timedelta(hours=1)).replace(tzinfo=None).isoformat()},
            {'retry_deadline': self.MORNING.isoformat()},
            {'retry_deadline': (self.MORNING-timedelta(seconds=1)).isoformat()},
            {'retry_deadline': (self.MORNING+timedelta(hours=1, seconds=1)).isoformat()},
            {'first_attempt_at': (self.MORNING+timedelta(minutes=11)).isoformat()},
            {'at': (self.MORNING-timedelta(seconds=1)).isoformat()},
            {'at': (self.MORNING+timedelta(minutes=11)).isoformat()},
            {'at': self.MORNING.replace(tzinfo=None).isoformat()},
            {'at': 'bad timestamp'},
        ]
        for index, changes in enumerate(cases):
            with self.subTest(changes=changes):
                self.store = StateStore(self.tmp/('invalid-%d.json'%index))
                self.deliver(self.client([(502, {})]))
                state = self.store.load()
                state['briefs']['2026-09-23'].update(changes)
                self.store.save(state)
                self.assert_refused()

    def test_clock_rollback_after_retry_does_not_replay_or_extend(self):
        self.deliver(self.client([(502, {})]))
        self.assertEqual(self.deliver(self.client([(502, {})]), minutes=20)['brief'], 'unknown')
        self.assert_refused(minutes=10)

    def test_retries_and_state_store_reconstruction_never_extend_deadline(self):
        client = self.client([(502, {}), (502, {}), (502, {})])
        for minutes in (0, 20, 50):
            self.store = StateStore(self.store.path)
            self.assertEqual(self.deliver(client, minutes=minutes)['brief'], 'unknown')
            record = self.store.load()['briefs']['2026-09-23']
            self.assertEqual(record.get('first_attempt_at'), self.MORNING.isoformat())
            self.assertEqual(record.get('retry_deadline'),
                             (self.MORNING+timedelta(hours=1)).isoformat())
        self.assertEqual(self.requests[0][2], self.requests[1][2])
        self.assertEqual(self.requests[0][2], self.requests[2][2])
        self.assert_refused(minutes=60)

    def test_within_window_duplicate_ack_uses_original_body_and_revision_after_restore(self):
        self.deliver(self.client([(502, {})]))
        original = self.requests[-1][2]
        self.store = StateStore(self.store.path)
        self.assertEqual(self.deliver(self.client([self.success('om_original')]),
                                     self.response(self.OTHER_REVISION, True), minutes=59)['brief'], 'ok')
        self.assertEqual(self.requests[-1][2], original)
        state = self.store.load()
        self.assertEqual(state['brief_last_success']['oc_chat']['revision'], self.REVISION)
        self.assertEqual(state['brief_last_success']['oc_chat']['message_id'], 'om_original')
        self.assertEqual(state['briefs']['2026-09-23'].get('first_attempt_at'), self.MORNING.isoformat())
        self.assertEqual(state['briefs']['2026-09-23'].get('retry_deadline'),
                         (self.MORNING+timedelta(hours=1)).isoformat())

    def test_expired_test_retry_preserves_normal_and_test_receipts(self):
        self.deliver(self.client([self.success('om_daily')]))
        self.deliver(self.client([(502, {})]), test=True)
        self.assert_refused(minutes=61, test=True)

    def test_day_one_unknown_stays_frozen_while_day_two_sends_its_daily_identity(self):
        self.deliver(self.client([self.success('om_previous')]),
                     now=self.MORNING-timedelta(days=1))
        self.deliver(self.client([(502, {})]))
        day_one = self.store.load()['briefs']['2026-09-23']
        day_one_wire = json.loads(self.requests[-1][2])
        self.assert_refused(minutes=61)
        self.assertEqual(self.deliver(self.client([self.success('om_day_two')]),
                                     self.response(self.OTHER_REVISION, True),
                                     now=self.MORNING+timedelta(days=1))['brief'], 'ok')
        state = self.store.load()
        self.assertEqual(state['briefs']['2026-09-23'], day_one)
        day_two = state['briefs']['2026-09-24']
        day_two_wire = json.loads(self.requests[-1][2])
        self.assertNotEqual(day_two_wire['uuid'], day_one_wire['uuid'])
        self.assertNotEqual(day_two_wire['content'], day_one_wire['content'])
        self.assertEqual(day_two.get('first_attempt_at'),
                         (self.MORNING+timedelta(days=1)).isoformat())
        self.assertEqual(state['brief_last_success']['oc_chat']['message_id'], 'om_day_two')
        self.assertEqual(state['brief_last_success']['oc_chat']['date'], '2026-09-24')

    def test_known_rejection_stays_rejected_when_retry_interval_expires(self):
        self.assertEqual(self.deliver(self.client([(400, {'code':230001, 'msg':'refused'})]))['brief'],
                         'rejected')
        self.assert_refused(minutes=61, expected='rejected')
        self.assertNotIn('oc_chat', self.store.load().get('brief_last_success', {}))

    def test_aware_non_utc_timing_represents_the_same_safe_interval(self):
        self.deliver(self.client([(502, {})]))
        state = self.store.load()
        record = state['briefs']['2026-09-23']
        local = timezone(timedelta(hours=8))
        for field in ('first_attempt_at', 'at'):
            record[field] = self.MORNING.astimezone(local).isoformat()
        record['retry_deadline'] = (self.MORNING+timedelta(hours=1)).astimezone(local).isoformat()
        self.store.save(state)
        self.assertEqual(self.deliver(self.client([self.success()]), minutes=59)['brief'], 'ok')

    def test_time_spent_fetching_counts_against_original_interval(self):
        with patch('time.monotonic', side_effect=[0.0, 3601.0]):
            result = self.deliver(self.client([self.success('om_too_late')]))
        self.assertEqual(result['brief'], 'unknown')
        self.assertEqual(self.requests, [])
        self.assertNotIn('oc_chat', self.store.load().get('brief_last_success', {}))

    def test_expiry_during_durable_save_refuses_effect_and_preserves_original_receipt(self):
        self.deliver(self.client([(502, {})]))
        before = self.store.path.read_bytes()
        count = len(self.requests)
        with patch('time.monotonic', side_effect=[0.0, 0.0, 3601.0]):
            result = self.deliver(self.client([self.success('om_too_late')]), minutes=10)
        self.assertEqual(result['brief'], 'unknown')
        self.assertEqual(len(self.requests), count)
        self.assertEqual(self.store.path.read_bytes(), before)


class DarwinStatePathCompatibilityTest(unittest.TestCase):
    def test_native_default_temp_state_lock_save_load(self):
        from adapters.lark_status.state import empty_state
        # Use the real native path on every platform, including Darwin's /var alias.
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / 'state.json')
            expected = empty_state()
            expected['pending_notification'] = {
                'uuid': 'synthetic-original', 'card': {'body': 'original'},
                'outcome': 'unknown'}
            with store.locked():
                self.assertEqual(store.load(), empty_state())
                store.save(expected)
                self.assertEqual(store.load(), expected)
            self.assertEqual(json.loads(store.path.read_text()), expected)

    def test_unknown_ancestor_and_leaf_symlinks_still_refuse(self):
        from adapters.lark_status.state import empty_state
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            real = base / 'real'
            real.mkdir()
            (base / 'alias').symlink_to(real, target_is_directory=True)
            original = real / 'original.json'
            original.write_text('{"unchanged": true}')
            (base / 'leaf.json').symlink_to(original)
            for path in (base / 'alias' / 'state.json', base / 'leaf.json'):
                with self.subTest(path=path.name):
                    store = StateStore(path)
                    with self.assertRaisesRegex(ValueError, 'recovery_path_unsafe'):
                        with store.locked():
                            self.fail('unsafe lock admitted')
                    with self.assertRaisesRegex(ValueError, 'recovery_path_unsafe'):
                        store.load()
                    with self.assertRaisesRegex(ValueError, 'recovery_path_unsafe'):
                        store.save(empty_state())
            self.assertEqual(original.read_text(), '{"unchanged": true}')
            self.assertFalse((real / 'state.json').exists())
            self.assertFalse((real / 'state.json.lock').exists())
            self.assertFalse((base / 'leaf.json.lock').exists())

    def test_var_alias_wrong_destination_or_owner_refuses(self):
        import os
        import stat
        from types import SimpleNamespace
        from adapters.lark_status.state import _safe_recovery_path
        native_lstat, native_readlink = os.lstat, os.readlink
        # Only the OS alias is synthetic; unrelated filesystem checks stay real.
        for destination, owner in (('private/elsewhere', 0), ('private/var', 1)):
            with self.subTest(destination=destination, owner=owner):
                info = SimpleNamespace(st_mode=stat.S_IFLNK | 0o755, st_uid=owner)
                with patch('adapters.lark_status.state.os.sys.platform', 'darwin'), \
                     patch('adapters.lark_status.state.os.lstat', side_effect=
                           lambda path, *args, **kwargs: info if os.fspath(path) == '/var'
                           else native_lstat(path, *args, **kwargs)), \
                     patch('adapters.lark_status.state.os.readlink', side_effect=
                           lambda path, *args, **kwargs: destination if os.fspath(path) == '/var'
                           else native_readlink(path, *args, **kwargs)):
                    with self.assertRaisesRegex(ValueError, 'recovery_path_unsafe'):
                        _safe_recovery_path('/var/synthetic-state.json')


class RecoveredLarkConsumerTests(unittest.TestCase):
    """Real StateStore + installed recovery APIs + actual LarkClient synthetic HTTP."""
    def setUp(self):
        import os
        self.temp=tempfile.TemporaryDirectory(dir=os.environ.get('MIMI_TEST_TMP'))
        self.addCleanup(self.temp.cleanup);self.base=Path(self.temp.name).resolve()
        from deploy.mimi_cli.install import install,install_fence
        from assisthub_core.store import Store
        from deploy.mimi_cli.recovery import backup_core_lark,restore_core_lark_isolated
        self.root=self.base/'source';self.target=self.base/'target';self.snapshot=self.base/'snapshot'
        desired=json.loads((Path(__file__).resolve().parents[2]/'deploy/mimi.example.json').read_text())
        desired['model']['provider']='synthetic'
        config=self.base/'desired.json';config.write_text(json.dumps(desired))
        self.assertEqual(install(self.root,config)['state'],'prepared')
        core=Store(self.root/'data/core.sqlite3',self.root/'data/blobs');core.close()
        self.old_store=StateStore(self.root/'lark/state.json')
        self.requests=[]
        self.response=fixture('brief_sample');self.response['data']['revision']='a'*64
        local=datetime.now(timezone.utc).astimezone(brief.LOCAL_TZ)
        self.old_now=(local-timedelta(days=1)).replace(hour=8,minute=0,second=0,microsecond=0)
        self.new_now=(local+timedelta(days=1)).replace(hour=8,minute=0,second=0,microsecond=0)
        result=cli.run_brief(FakeCore(self.response),self.client(unknown=True),self.old_store,'oc_chat',self.old_now)
        self.assertEqual(result['brief'],'unknown')
        with self.old_store.locked():
            state=self.old_store.load();state['current']={'message_id':'om_unknown','outcome':'unknown'}
            state['pending_notification']={'uuid':'old_notification','card':{'original':True},'as_of':'old'}
            state['brief_tests']={'oc_chat':{'outcome':'unknown'}}
            state['brief_last_success']={'oc_chat':{'revision':'old','message_id':'om_old'}}
            self.old_store.save(state)
        self.original=self.old_store.load()
        with install_fence(self.root) as fence:
            self.assertEqual(backup_core_lark(self.root,self.snapshot,fence=fence,
                lark_state=self.old_store.path,lark_chat_id='oc_chat')['state'],'backed_up_core_lark')
        restored=restore_core_lark_isolated(self.snapshot,self.target)
        self.assertEqual(restored['state'],'restored_offline_core_lark',restored)
        self.store=StateStore(self.target/'lark/state.json')
        self.credential=self.base/'credentials.json'
        self.credential.write_text(json.dumps({'app_id':'synthetic-app','app_secret':'synthetic-secret'}));self.credential.chmod(0o600)
        self.host=self.base/'current-host.json'
        self.host_value=dict(version=1,enabled=True,owner_ref='synthetic-owner',chat_id='oc_chat',
            state_path=str(self.store.path),domain='lark',credential_file=str(self.credential))
        self.write_host();self.requests.clear()

    def client(self,unknown=False):
        def http(method,url,headers,body,timeout_s):
            if '/auth/' in url:return 200,json.dumps({'code':0,'tenant_access_token':'synthetic-token','expire':3600}).encode()
            self.requests.append(json.loads(body))
            if unknown:return 503,b'{}'
            return 200,json.dumps({'code':0,'data':{'message_id':'om_new'}}).encode()
        return LarkClient('synthetic-app','synthetic-secret',http=http)

    def write_host(self):
        self.host.write_text(json.dumps(self.host_value));self.host.chmod(0o600)

    def authorize(self):
        from deploy.mimi_cli.recovery import authorize_lark_brief
        return authorize_lark_brief(self.target,self.host)

    def assert_original(self):
        after=self.store.load()
        for key in ('current','pending_notification','brief_tests'):
            self.assertEqual(after[key],self.original[key])
        for key,record in self.original['briefs'].items():self.assertEqual(after['briefs'][key],record)

    def test_unknown_zero_effects_before_and_after_authorization_immutable_old_day(self):
        before=self.store.path.read_bytes()
        core=FakeCore(AssertionError('restored quarantine must precede RPC'))
        result=cli.run_once(core,self.client(),self.store,'oc_chat',self.new_now)
        self.assertTrue(result.get('blocked'),result)
        result=cli.run_brief(core,self.client(),self.store,'oc_chat',self.new_now)
        self.assertTrue(result.get('blocked'),result)
        self.assertEqual(self.store.path.read_bytes(),before);self.assertEqual(self.requests,[])
        self.assertEqual(self.authorize()['state'],'authorized_new_daily_brief')
        result=cli.run_brief(core,self.client(),self.store,'oc_chat',self.old_now)
        self.assertTrue(result.get('blocked'),result)
        self.assertEqual(self.requests,[]);self.assert_original()

    def test_fresh_current_host_new_day_only_positive_no_old_replay_or_ttl_refresh(self):
        self.assertEqual(self.authorize()['state'],'authorized_new_daily_brief')
        result=cli.run_brief(FakeCore(self.response),self.client(),self.store,'oc_chat',self.new_now)
        self.assertEqual(result['brief'],'ok',result);self.assertEqual(len(self.requests),1)
        self.assertEqual(self.requests[0]['receive_id'],'oc_chat')
        old=next(iter(self.original['briefs'].values()))
        self.assertNotEqual(self.requests[0]['uuid'],old['uuid']);self.assert_original()
        new=self.store.load()['briefs'][self.new_now.date().isoformat()]
        self.assertEqual(new['first_attempt_at'],self.new_now.isoformat())
        self.assertEqual(new['retry_deadline'],(self.new_now+timedelta(hours=1)).isoformat())
        self.assertEqual(self.store.load()['brief_last_success']['oc_chat']['message_id'],'om_new')

    def test_new_daily_unknown_retry_expiring_during_recovery_receipt_write_preserves_record(self):
        from adapters.lark_status.state import private_json, write_recovery_json
        self.assertEqual(self.authorize()['state'], 'authorized_new_daily_brief')
        with patch('adapters.lark_status.cli.time.monotonic', return_value=0.0):
            result = cli.run_brief(FakeCore(self.response), self.client(unknown=True),
                                   self.store, 'oc_chat', self.new_now)
        self.assertEqual(result['brief'], 'unknown', result)
        key = self.new_now.date().isoformat()
        original_record = self.store.load()['briefs'][key]
        retry_now = datetime.fromisoformat(original_record['retry_deadline']) - timedelta(seconds=1)
        before = self.store.path.read_bytes()
        request_count = len(self.requests)
        elapsed = [0.0]
        writes = []

        def slow_receipt_write(path, value, **kwargs):
            write_recovery_json(path, value, **kwargs)  # Includes real file/directory fsync.
            writes.append(private_json(path)[0]['last_observed_at'])
            elapsed[0] += 2.0

        client = self.client()
        with patch('adapters.lark_status.cli.time.monotonic', side_effect=lambda: elapsed[0]), \
                patch('adapters.lark_status.state.write_recovery_json', side_effect=slow_receipt_write), \
                patch.object(client, 'send_card', wraps=client.send_card) as send:
            result = cli.run_brief(FakeCore(AssertionError('retry must reuse the bound card')),
                                   client, self.store, 'oc_chat', retry_now)
        self.assertEqual(writes, [retry_now.isoformat()])
        send.assert_not_called()
        self.assertEqual(result['brief'], 'unknown', result)
        self.assertEqual(result['detail'], 'retry_window_expired', result)
        self.assertEqual(len(self.requests), request_count)
        self.assertEqual(self.store.load()['briefs'][key], original_record)
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assert_original()

    def test_wrong_owner_target_state_config_and_credential_refuse(self):
        for key,value in (('owner_ref','other'),('chat_id','oc_other'),('state_path',str(self.base/'other-state'))):
            with self.subTest(key=key):
                original=self.host_value[key];self.host_value[key]=value;self.write_host()
                self.assertEqual(self.authorize()['state'],'failed');self.host_value[key]=original
        self.write_host();self.assertEqual(self.authorize()['state'],'authorized_new_daily_brief')
        for chat in ('oc_other','oc_chat'):
            if chat=='oc_chat':self.credential.write_text('{}')
            result=cli.run_brief(FakeCore(AssertionError('no RPC')),self.client(),self.store,chat,self.new_now)
            self.assertTrue(result.get('blocked'),result)
        self.assertEqual(self.requests,[]);self.assert_original()

    def test_revoked_changed_missing_authority_core_unavailable_and_clock_rollback_refuse(self):
        self.assertEqual(self.authorize()['state'],'authorized_new_daily_brief')
        result=cli.run_brief(FakeCore(CoreUnavailable('synthetic down')),self.client(),self.store,'oc_chat',self.new_now)
        self.assertTrue(result.get('blocked'),result);self.assertEqual(self.requests,[])
        saved=self.host.read_bytes()
        for change in ('revoke','changed','missing'):
            if change=='revoke':self.host_value['enabled']=False;self.write_host()
            elif change=='changed':self.host.write_bytes(saved+b'\n')
            else:self.host.unlink()
            result=cli.run_brief(FakeCore(AssertionError('no RPC')),self.client(),self.store,'oc_chat',self.new_now)
            self.assertTrue(result.get('blocked'),result)
            self.host.write_bytes(saved);self.host.chmod(0o600)
        good=cli.run_brief(FakeCore(self.response),self.client(),self.store,'oc_chat',self.new_now)
        self.assertEqual(good['brief'],'ok')
        result=cli.run_brief(FakeCore(AssertionError('no RPC')),self.client(),self.store,'oc_chat',self.new_now-timedelta(minutes=1))
        self.assertTrue(result.get('blocked'),result);self.assertEqual(len(self.requests),1);self.assert_original()

    def test_missing_corrupt_guard_and_removed_marker_refuse_without_effect(self):
        guard=self.target/'recovery-restore.json';raw=guard.read_bytes()
        for edit in ('missing','corrupt','marker'):
            if edit=='missing':guard.unlink()
            elif edit=='corrupt':guard.write_text('{}')
            else:
                with self.store.locked():
                    state=self.store.load();state.pop('_recovery_restore');self.store.save(state)
            result=cli.run_brief(FakeCore(AssertionError('no RPC')),self.client(),self.store,'oc_chat',self.new_now)
            self.assertTrue(result.get('blocked'),result);self.assertEqual(self.requests,[])
            guard.write_bytes(raw);guard.chmod(0o600)

    def test_ordinary_never_restored_legacy_consumer_remains_compatible(self):
        legacy=StateStore(self.base/'legacy/state.json')
        result=cli.run_brief(FakeCore(self.response),self.client(),legacy,'oc_chat',self.new_now)
        self.assertEqual(result['brief'],'ok',result);self.assertEqual(len(self.requests),1)

    def test_authority_revoked_during_core_read_and_wrong_client_no_effect(self):
        self.assertEqual(self.authorize()['state'],'authorized_new_daily_brief')
        wrong=LarkClient('wrong-app','wrong-secret',http=lambda *a: (_ for _ in ()).throw(AssertionError('no HTTP')))
        denied=cli.run_brief(FakeCore(AssertionError('no RPC')),wrong,self.store,'oc_chat',self.new_now)
        self.assertTrue(denied.get('blocked'),denied)
        test=self
        class RevokingCore:
            def tool(self,name,args=None):
                test.host_value['enabled']=False;test.write_host();return test.response
        denied=cli.run_brief(RevokingCore(),self.client(),self.store,'oc_chat',self.new_now)
        self.assertTrue(denied.get('blocked'),denied)
        self.assertEqual(self.requests,[]);self.assert_original()

    def test_failed_authority_cas_publication_preserves_quarantined_receipt(self):
        import os
        actual=os.replace;path=self.target/'recovery-restore.json';before=path.read_bytes()
        reached=[]
        def fail(src,dst,*args,**kwargs):
            if Path(dst)==path:
                reached.append(str(dst));raise OSError('synthetic receipt publication failure')
            return actual(src,dst,*args,**kwargs)
        with patch('os.replace',side_effect=fail):self.assertEqual(self.authorize()['state'],'failed')
        self.assertEqual(len(reached),1)
        self.assertEqual(path.read_bytes(),before)
        denied=cli.run_brief(FakeCore(AssertionError('no RPC')),self.client(),self.store,'oc_chat',self.new_now)
        self.assertTrue(denied.get('blocked'),denied);self.assertEqual(self.requests,[])

    def test_legacy_missing_body_timing_stays_unknown_new_daily_identity_allowed(self):
        from deploy.mimi_cli.install import install_fence
        from deploy.mimi_cli.recovery import backup_core_lark,restore_core_lark_isolated
        with self.old_store.locked():
            state=self.old_store.load();record=next(iter(state['briefs'].values()))
            for key in ('card','first_attempt_at','retry_deadline'):record.pop(key)
            self.old_store.save(state)
        snap=self.base/'legacy-snapshot';target=self.base/'legacy-target'
        with install_fence(self.root) as fence:
            self.assertEqual(backup_core_lark(self.root,snap,fence=fence,lark_state=self.old_store.path,
                lark_chat_id='oc_chat')['state'],'backed_up_core_lark')
        self.assertEqual(restore_core_lark_isolated(snap,target)['state'],'restored_offline_core_lark')
        self.target=target;self.store=StateStore(target/'lark/state.json');self.original=self.old_store.load()
        self.host_value['state_path']=str(self.store.path);self.write_host()
        self.assertEqual(self.authorize()['state'],'authorized_new_daily_brief')
        denied=cli.run_brief(FakeCore(AssertionError('no RPC')),self.client(),self.store,'oc_chat',self.old_now)
        self.assertTrue(denied.get('blocked'),denied)
        self.assertEqual(cli.run_brief(FakeCore(self.response),self.client(),self.store,'oc_chat',self.new_now)['brief'],'ok')
        self.assertEqual(len(self.requests),1);self.assert_original()

    def test_restored_future_source_time_refuses_authorization_without_ttl_repair(self):
        from deploy.mimi_cli.install import install_fence
        from deploy.mimi_cli.recovery import backup_core_lark,restore_core_lark_isolated
        with self.old_store.locked():
            state=self.old_store.load();record=next(iter(state['briefs'].values()))
            record['at']=(self.new_now+timedelta(days=5)).isoformat();self.old_store.save(state)
        snap=self.base/'future-snapshot';target=self.base/'future-target'
        with install_fence(self.root) as fence:
            self.assertEqual(backup_core_lark(self.root,snap,fence=fence,lark_state=self.old_store.path,
                lark_chat_id='oc_chat')['state'],'backed_up_core_lark')
        self.assertEqual(restore_core_lark_isolated(snap,target)['state'],'restored_offline_core_lark')
        self.target=target;self.store=StateStore(target/'lark/state.json')
        self.host_value['state_path']=str(self.store.path);self.write_host()
        before=self.store.path.read_bytes();denied=self.authorize()
        self.assertEqual(denied['reason'],'recovery_clock_rollback',denied)
        self.assertEqual(self.store.path.read_bytes(),before);self.assertEqual(self.requests,[])

    def test_actual_postrestore_install_state_core_contention_preserves_guard_no_rpc(self):
        import fcntl
        guard=self.target/'recovery-restore.json';before=guard.read_bytes()
        for path in (self.target/'.install.lock',Path(str(self.store.path)+'.lock'),self.target/'data/core.sqlite3.lock'):
            with path.open('a+b') as fd:
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                with patch('assisthub_core.core_protocol.CoreClient.tool',side_effect=AssertionError('no RPC')):
                    self.assertEqual(self.authorize()['state'],'failed')
                self.assertEqual(guard.read_bytes(),before)
        self.assertEqual(self.requests,[])

    def test_failed_authority_directory_sync_cannot_leave_active_new_permission(self):
        import os,stat
        actual=os.fsync
        def fail_directory(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):raise OSError('synthetic directory sync failure')
            return actual(fd)
        with patch('os.fsync',side_effect=fail_directory):
            result=self.authorize()
        self.assertEqual(result['state'],'failed',result)
        self.assertEqual(result['reason'],'recovery_receipt_invalidated',result)
        self.assertTrue(result['recovery_required']);self.assertFalse((self.target/'recovery-restore.json').exists())
        denied=cli.run_brief(FakeCore(AssertionError('failed publication must block before RPC')),
            self.client(),self.store,'oc_chat',self.new_now)
        self.assertTrue(denied.get('blocked'),denied);self.assertEqual(self.requests,[])

    def test_failed_publication_does_not_delete_concurrent_receipt_inode(self):
        import os,stat
        actual=os.fsync;path=self.target/'recovery-restore.json';replacement=self.base/'concurrent-receipt'
        captured=[]
        def replace_then_fail(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raw=path.read_bytes();replacement.write_bytes(raw);replacement.chmod(0o600)
                os.replace(replacement,path);captured.append(raw)
                raise OSError('synthetic concurrent receipt and directory failure')
            return actual(fd)
        with patch('os.fsync',side_effect=replace_then_fail):result=self.authorize()
        self.assertEqual(result['reason'],'recovery_receipt_publication_uncertain',result)
        self.assertTrue(result['recovery_required']);self.assertEqual(path.read_bytes(),captured[0])
        self.assertEqual(self.requests,[])

    def test_frozen_day_key_blocks_even_if_legacy_date_metadata_is_malformed(self):
        from deploy.mimi_cli.install import install_fence
        from deploy.mimi_cli.recovery import backup_core_lark,restore_core_lark_isolated
        with self.old_store.locked():
            state=self.old_store.load();old=next(iter(state['briefs'].values()))
            state['briefs'][self.new_now.date().isoformat()]=dict(old,date='legacy-unbound-date')
            self.old_store.save(state)
        snap=self.base/'mixed-snapshot';target=self.base/'mixed-target'
        with install_fence(self.root) as fence:
            self.assertEqual(backup_core_lark(self.root,snap,fence=fence,lark_state=self.old_store.path,
                lark_chat_id='oc_chat')['state'],'backed_up_core_lark')
        self.assertEqual(restore_core_lark_isolated(snap,target)['state'],'restored_offline_core_lark')
        self.target=target;self.store=StateStore(target/'lark/state.json')
        self.host_value['state_path']=str(self.store.path);self.write_host()
        self.assertEqual(self.authorize()['state'],'authorized_new_daily_brief')
        denied=cli.run_brief(FakeCore(AssertionError('no old identity RPC')),self.client(),self.store,'oc_chat',self.new_now)
        self.assertTrue(denied.get('blocked'),denied);self.assertEqual(self.requests,[])

    def test_restored_pruning_preserves_frozen_records_and_unknown_log_without_unbounded_successes(self):
        self.assertEqual(self.authorize()['state'],'authorized_new_daily_brief')
        with self.store.locked():
            state=self.store.load()
            for i in range(25):
                state['briefs']['2026-10-%02d'%(i+1)]={'outcome':'ok','synthetic_completed':True}
            # The protected original date stays exact, and a new completed history
            # uses existing MAX14 policy; only protected/unknown exceptions survive.
            state['briefs'].update(self.original['briefs'])
            protected=self.store.restore_receipt(state)[1]['protected']['briefs']
            cli._prune_briefs(state['briefs'],protected)
            state['deliveries']=[{'outcome':'unknown','uuid':'old'}]+[{'outcome':'ok'}]*60
            self.store.save(state)
        self.assertEqual(next(iter(self.original['briefs'].values())),self.store.load()['briefs'][next(iter(self.original['briefs']))])
        self.assertLessEqual(len(self.store.load()['briefs']),len(protected)+14)
        self.assertEqual(self.store.load()['deliveries'][0],{'outcome':'unknown','uuid':'old'})
        self.assertEqual(len(self.store.load()['deliveries']),51)


if __name__ == "__main__":
    unittest.main()
