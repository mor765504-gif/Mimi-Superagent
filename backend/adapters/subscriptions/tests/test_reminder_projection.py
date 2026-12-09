"""Real Core jobs, receipts, task commands and read paths; no external sends."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from assisthub_core.store import Store, open_reader
from assisthub_core.subscriptions.worker import ReminderService
from assisthub_core.tools.registry import ToolContext, call_tool
from core.tests.authority_fixture import trusted_tools, bind_server
from adapters.subscriptions.reminder import project_due_reminders

NOW = datetime(2026, 9, 30, 8, tzinfo=timezone.utc)


class ReminderProjection(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="p8-projection-", dir="/tmp")
        self.root = Path(self.temp.name)
        self.store = Store(self.root / "db", self.root / "blobs")
        self.asset = self.store.command("record_subscription", {
            "service_name": "Example API", "status": "active",
            "renewal_at": "2026-10-03T08:00:00Z",
            "source_ref": "manual:confirmed", "request_key": "asset",
        }, NOW)["asset"]
        self.reminder = self.store.command("manage_subscription_reminder", {
            "action": "create", "asset_id": self.asset["asset_id"],
            "reminder_type": "renewal", "lead_days": 3, "request_key": "reminder",
        }, NOW)["reminder"]
        self.service = ReminderService(self.store, clock=lambda: NOW)
        self.auth = trusted_tools()
        self.ctx = ToolContext(lambda: open_reader(self.root / "db"), {},
                               now=lambda: NOW, command=self.store.command, **self.auth)
        self.port = SimpleNamespace(subscriptions=self.service.call,
                                    tool=lambda name, args=None: call_tool(name, args or {}, self.ctx))

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def project(self, port=None):
        with patch("assisthub_core.jobs._now", return_value=self.service.clock()):
            try:
                return project_due_reminders(port or self.port)
            except TypeError as exc:
                self.fail("tick entry must accept Core port alone: %s" % exc)

    def count_tasks(self):
        return self.store.conn.execute("SELECT count(*) FROM tasks").fetchone()[0]

    def test_projects_through_core_receipts_once_and_is_visible_to_brief(self):
        first = self.project()
        self.assertEqual(first["status"], "projected")
        self.assertEqual(self.project()["status"], "idle")
        self.assertEqual(self.count_tasks(), 1)
        task = self.port.tool("get_tasks")["data"]["today"][0]
        self.assertIn("Example API", task["title"])
        self.assertEqual(task["due_at"], NOW.isoformat())
        self.assertIn("2026-10-03", task["notes"])
        self.assertIn("不会自动", task["notes"])
        self.assertEqual(task["origin"], "subscription_reminder")
        brief = self.port.tool("get_brief")["data"]["tasks"]
        self.assertIn(task["title"], str(brief))
        row = self.store.conn.execute("SELECT * FROM subscription_notifications").fetchone()
        self.assertEqual(row["status"], "sent")
        self.assertEqual(row["message_id"], "core-task:" + task["task_id"])
        self.assertEqual(first["message_id"], row["message_id"])
        key = self.store.conn.execute("SELECT request_key FROM tasks").fetchone()[0]
        self.assertEqual(key, row["event_key"])
        self.assertEqual(self.store.conn.execute("SELECT renewal_at FROM subscription_assets").fetchone()[0],
                         "2026-10-03T08:00:00+00:00")

    def test_reminder_is_visible_but_never_becomes_planned_work_or_overload(self):
        # This legacy semantic test already fixes historical NOW. Its elapsed
        # host clock is fixed here; separate D13 tests cover actual elapsed time.
        clock = patch('assisthub_core.store.time.monotonic', return_value=100.0)
        clock.start()
        self.addCleanup(clock.stop)
        self.assertEqual(self.project()["status"], "projected")
        plan = self.port.tool("plan_schedule")["data"]
        self.assertEqual(plan["unplaced"], [])
        self.assertEqual(plan["blocks_made"], 0)
        task = self.port.tool("get_tasks")["data"]["today"][0]
        self.assertEqual(task["kind"], "FIXED")
        self.assertEqual(self.port.tool("get_brief")["data"]["tasks"]["today"][0]["task_id"], task["task_id"])

    def test_request_key_collision_never_modifies_another_origin_task(self):
        key = "subscription:%s:1:1" % self.reminder["reminder_id"]
        prior = self.store.command("record_task", {
            "title": "Unrelated user task", "origin": "hermes", "request_key": key}, NOW)["task"]
        self.assertEqual(self.project()["status"], "unknown")
        task = self.store.conn.execute("SELECT * FROM tasks WHERE task_id=?", (prior["task_id"],)).fetchone()
        self.assertEqual(task["origin"], "hermes")
        self.assertEqual(task["kind"], "MOVABLE")
        self.assertEqual(task["version"], 1)

    def test_unconfirmed_fixed_update_cannot_finish_as_projected(self):
        def fail_update(name, args):
            if name == "update_task":
                return {"status": "unavailable", "error": "core_busy"}
            return self.port.tool(name, args)
        port = SimpleNamespace(subscriptions=self.service.call, tool=fail_update)
        self.assertEqual(self.project(port)["status"], "unknown")
        self.assertEqual(self.count_tasks(), 1)
        row = self.store.conn.execute("SELECT * FROM subscription_notifications").fetchone()
        self.assertEqual(row["status"], "unknown")
        self.assertIsNone(row["message_id"])

    def test_fresh_host_balance_projects_task_content_and_receipt(self):
        from assisthub_core.subscriptions.host import ObservationService
        self.store.command("manage_subscription_reminder", {
            "action": "pause", "reminder_id": self.reminder["reminder_id"],
            "expected_version": 1, "request_key": "pause-renewal"}, NOW)
        ObservationService(self.store, clock=lambda: NOW).record_provider_balance({
            "asset_id": self.asset["asset_id"], "source_ref": "api:fixture",
            "raw_locator": "fixture:balance-1", "observed_at": NOW.isoformat(),
            "request_key": "fresh-provider-balance",
            "response": {"status": "ok", "kind": "balance", "value": "4.25", "currency": "USD"},
        }, privileged=True)
        self.store.command("manage_subscription_reminder", {
            "action": "create", "asset_id": self.asset["asset_id"], "reminder_type": "balance",
            "threshold_value": "10.00", "currency": "USD", "request_key": "balance-policy"}, NOW)
        self.assertEqual(self.project()["status"], "skipped")  # fenced renewal
        self.assertEqual(self.project()["status"], "projected")
        task = self.port.tool("get_tasks")["data"]["today"][0]
        self.assertIn("余额", task["title"])
        self.assertIn("4.25 USD", task["notes"])
        self.assertIn("10.00 USD", task["notes"])
        self.assertEqual(task["due_at"], NOW.isoformat())
        receipt = self.store.conn.execute("SELECT * FROM subscription_notifications").fetchone()
        self.assertEqual(receipt["message_id"], "core-task:" + task["task_id"])
        self.assertEqual(receipt["status"], "sent")
        self.assertEqual(self.project()["status"], "idle")
        self.assertEqual(self.count_tasks(), 1)

    def test_real_server_worker_and_tool_dispatch_project_task(self):
        from assisthub_core.server import _RequestHandler
        handler = object.__new__(_RequestHandler)
        handler.server = SimpleNamespace(store=self.store,
            owner_server=SimpleNamespace(subscription_service=self.service,
                                         tool_authority=self.auth['authority']))
        port = SimpleNamespace(
            subscriptions=lambda op, args: handler._call_op("subscriptions", {"operation": op, "args": args}),
            tool=lambda name, args: handler._call_op("tool", {
                "name": name, "args": args, "binding_ref": self.auth['binding_ref']}))
        result = self.project(port)
        self.assertEqual(result["status"], "projected")
        self.assertEqual(self.count_tasks(), 1)
        task = self.store.conn.execute("SELECT * FROM tasks").fetchone()
        self.assertEqual(task["origin"], "subscription_reminder")
        self.assertEqual(task["due_at"], NOW.isoformat())
        self.assertEqual(result["message_id"], "core-task:" + task["task_id"])

    def test_missing_task_port_does_not_consume_due_job(self):
        result = self.project(SimpleNamespace(subscriptions=self.service.call))
        self.assertEqual(result, {"status": "unavailable", "reason": "task_port_required"})
        self.assertEqual(self.store.conn.execute("SELECT state FROM jobs").fetchone()[0], "queued")
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM subscription_notifications").fetchone()[0], 0)

    def test_missing_revoked_and_removed_permissions_cannot_mutate_tasks(self):
        # Exercise the same command port used by the projection, independently
        # of lease/prepare/finish (which intentionally persist worker receipts).
        prior = self.store.command("record_task", {
            "title": "Retained reminder", "origin": "subscription_reminder",
            "request_key": "retained"}, NOW)["task"]
        for denied in ("missing", "revoked", "permission_removed"):
            with self.subTest(denied=denied):
                allowed = {"record_task", "update_task"}
                auth = trusted_tools(allowed)
                if denied == "missing":
                    auth["binding_ref"] = None
                elif denied == "revoked":
                    auth["authority"].revoke(auth["binding_ref"])
                else:
                    # Remove permission after binding while identity stays current.
                    authority = auth["authority"]
                    identity = authority.identity(auth["binding_ref"])
                    auth["binding_ref"] = authority.register(
                        current=lambda: identity, permits=lambda i, d, o: o in allowed)
                    allowed.clear()
                ctx = ToolContext(lambda: self.fail("denied reader"), {},
                                  now=lambda: NOW, command=self.store.command, **auth)
                before = self.store.conn.total_changes
                for name, args in (
                    ("record_task", {"title": "Denied", "request_key": "denied-" + denied}),
                    ("update_task", {"task_id": prior["task_id"],
                                     "expected_version": prior["version"], "kind": "FIXED"}),
                ):
                    response = call_tool(name, args, ctx)
                    self.assertEqual(response["status"], "unavailable")
                    self.assertEqual(response["error"], "current_host_authority_required")
                self.assertEqual(self.store.conn.total_changes, before)
                self.assertEqual(self.count_tasks(), 1)

    def test_actual_socket_worker_projects_with_private_current_binding(self):
        from assisthub_core.server import CoreServer
        from assisthub_core.core_protocol import CoreClient, CoreError
        with CoreServer(self.root / "socket-db", self.root / "socket-blobs",
                        self.root / "sock", service_scopes={},
                        memory_authority_path=self.root / "memory") as server:
            client = bind_server(server)
            asset = server.store.command("record_subscription", {
                "service_name": "Socket subscription", "status": "active",
                "renewal_at": "2026-10-03T08:00:00Z",
                "source_ref": "manual:confirmed", "request_key": "socket-asset"}, NOW)["asset"]
            server.store.command("manage_subscription_reminder", {
                "action": "create", "asset_id": asset["asset_id"],
                "reminder_type": "renewal", "lead_days": 3,
                "request_key": "socket-reminder"}, NOW)
            server.subscription_service.clock = lambda: NOW
            with patch("assisthub_core.jobs._now", return_value=NOW):
                result = project_due_reminders(client)
                self.assertEqual(result["status"], "projected")
                self.assertEqual(project_due_reminders(client)["status"], "idle")
            with server.store._lock:
                task = dict(server.store.conn.execute("SELECT * FROM tasks").fetchone())
                receipt = dict(server.store.conn.execute("SELECT * FROM subscription_notifications").fetchone())
            self.assertEqual(task["origin"], "subscription_reminder")
            self.assertEqual(task["kind"], "FIXED")
            self.assertEqual(task["due_at"], NOW.isoformat())
            self.assertEqual(task["request_key"], receipt["event_key"])
            self.assertEqual(result["message_id"], "core-task:" + task["task_id"])
            self.assertEqual(receipt["message_id"], result["message_id"])
            self.assertEqual(receipt["status"], "sent")
            # Missing, revoked and live-but-denied refs reach the actual server
            # admission fence; neither command may reach the single writer.
            denied = bind_server(server)
            server.tool_authority.revoke(denied.binding_ref)
            from assisthub_core.tools.authority import bind_local_client, HostIdentity
            identity = HostIdentity("legacy", "default", "fixture-account", "shared", 1)
            no_permission = bind_local_client(server, current=lambda: identity,
                                              permits=lambda *_: False)
            missing = CoreClient(server.socket_path, binding_ref="")
            missing.binding_ref = None  # Do not inherit a host environment ref.
            for caller in (missing, denied, no_permission):
                with server.store._lock:
                    before = server.store.conn.total_changes
                for name, args in (
                    ("record_task", {"title": "Denied socket task", "request_key": "socket-denied"}),
                    ("update_task", {"task_id": task["task_id"],
                                     "expected_version": task["version"], "kind": "MOVABLE"}),
                ):
                    with self.assertRaises(CoreError) as raised:
                        caller.tool(name, args)
                    self.assertEqual(raised.exception.code, "SERVICE_REJECTED")
                with server.store._lock:
                    self.assertEqual(server.store.conn.total_changes, before)

    def test_revoke_between_record_and_fixed_update_stays_unknown(self):
        def revoke_after_record(name, args):
            response = self.port.tool(name, args)
            if name == "record_task":
                self.auth["authority"].revoke(self.auth["binding_ref"])
            return response
        result = self.project(SimpleNamespace(subscriptions=self.service.call,
                                              tool=revoke_after_record))
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(self.count_tasks(), 1)
        task = self.store.conn.execute("SELECT * FROM tasks").fetchone()
        self.assertEqual(task["kind"], "MOVABLE")
        self.assertEqual(task["version"], 1)
        receipt = self.store.conn.execute("SELECT * FROM subscription_notifications").fetchone()
        self.assertEqual(receipt["status"], "unknown")
        self.assertIsNone(receipt["message_id"])
        self.assertEqual(self.project()["status"], "idle")

    def test_core_failure_is_reported_without_raising_into_tick(self):
        def fail(*args):
            raise OSError("private transport detail")
        self.assertEqual(self.project(SimpleNamespace(subscriptions=fail, tool=self.port.tool)),
                         {"status": "error", "error": "OSError"})

    def test_not_due_pause_cancel_and_reschedule_do_not_create_tasks(self):
        for action in ("pause", "cancel", "update"):
            with self.subTest(action=action):
                # A separate policy per branch of this negative test.
                rem = self.store.command("manage_subscription_reminder", {
                    "action": "create", "asset_id": self.asset["asset_id"],
                    "lead_days": 3, "request_key": "policy-" + action}, NOW)["reminder"]
                args = {"action": action, "reminder_id": rem["reminder_id"],
                        "expected_version": 1, "request_key": "change-" + action}
                if action == "update":
                    args["lead_days"] = 0
                self.store.command("manage_subscription_reminder", args, NOW)
        self.store.command("manage_subscription_reminder", {
            "action": "pause", "reminder_id": self.reminder["reminder_id"],
            "expected_version": 1, "request_key": "pause-initial"}, NOW)
        for _ in range(5):
            self.project()
        self.assertEqual(self.count_tasks(), 0)

    def test_new_renewal_cycle_can_project_a_new_task(self):
        self.assertEqual(self.project()["status"], "projected")
        self.store.command("record_subscription", {
            "asset_id": self.asset["asset_id"], "expected_version": 1,
            "renewal_at": "2026-11-03T08:00:00Z", "source_ref": "manual:new-cycle",
            "request_key": "new-cycle"}, NOW)
        self.assertEqual(self.project()["status"], "idle")
        later = NOW + timedelta(days=31)
        self.service.clock = lambda: later
        self.ctx.now = lambda: later
        self.assertEqual(self.project()["status"], "projected")
        self.assertEqual(self.count_tasks(), 2)
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM subscription_notifications WHERE status='sent'").fetchone()[0], 2)

    def test_existing_task_request_key_replays_without_duplicate(self):
        key = "subscription:%s:1:1" % self.reminder["reminder_id"]
        prior = self.store.command("record_task", {
            "title": "Already projected", "origin": "subscription_reminder", "request_key": key}, NOW)["task"]
        result = self.project()
        self.assertEqual(result, {"status": "projected", "message_id": "core-task:" + prior["task_id"]})
        self.assertEqual(self.count_tasks(), 1)

    def test_unavailable_or_malformed_task_result_is_unknown_not_success(self):
        for response in ({"status": "unavailable", "error": "tool_error"},
                         {"status": "ok", "data": {"applied": True, "task": {}}}):
            # Finish one policy, explicitly resume to start another authorized attempt.
            port = SimpleNamespace(subscriptions=self.service.call, tool=lambda *a: response)
            self.assertEqual(self.project(port)["status"], "unknown")
            self.assertEqual(self.count_tasks(), 0)
            self.assertEqual(self.project()["status"], "idle")
            rem = self.store.command("manage_subscription_reminder", {"action": "list"}, NOW)["reminders"][0]
            self.assertIsNone(rem["last_notification"])
            self.store.command("manage_subscription_reminder", {
                "action": "resume", "reminder_id": rem["reminder_id"],
                "expected_version": rem["version"], "request_key": "resume-" + str(rem["version"])}, NOW)

    def test_task_commit_then_lost_response_is_unknown_and_never_reprojected(self):
        def lost(name, args):
            self.port.tool(name, args)
            raise TimeoutError("private detail")
        port = SimpleNamespace(subscriptions=self.service.call, tool=lost)
        self.assertEqual(self.project(port)["status"], "unknown")
        self.assertEqual(self.count_tasks(), 1)
        self.assertEqual(self.project()["status"], "idle")
        self.assertEqual(self.count_tasks(), 1)

    def test_finish_response_loss_is_isolated_and_receipt_survives(self):
        def lost(operation, args):
            result = self.service.call(operation, args)
            if operation == "finish":
                raise TimeoutError("private detail")
            return result
        self.assertEqual(self.project(SimpleNamespace(subscriptions=lost, tool=self.port.tool)),
                         {"status": "error", "error": "TimeoutError"})
        self.assertEqual(self.project()["status"], "idle")
        self.assertEqual(self.count_tasks(), 1)
        self.assertEqual(self.store.conn.execute("SELECT status FROM subscription_notifications").fetchone()[0], "sent")

    def test_crash_after_prepare_does_not_resend_after_lease_expiry(self):
        with patch("assisthub_core.jobs._now", return_value=NOW):
            job = self.service.call("lease")
        self.service.call("prepare", {"job_id": job["id"], "attempt_id": job["attempt_id"]})
        later = NOW + timedelta(seconds=61)
        self.service.clock = lambda: later
        self.assertEqual(self.project()["status"], "skipped")
        self.assertEqual(self.count_tasks(), 0)
        self.assertEqual(self.store.conn.execute("SELECT status FROM subscription_notifications").fetchone()[0], "unknown")


if __name__ == "__main__":
    unittest.main()
