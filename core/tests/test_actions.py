"""Staged actions: idempotent staging, approval bound to the payload, execution receipts,
and the refusal to claim a send that has no implementation."""
import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from assisthub_core import actions
from assisthub_core import events
from assisthub_core import contracts as c
from assisthub_core import store as st
from assisthub_core.tasks import LOCAL_TZ, TaskInputError

NOW = datetime(2026, 9, 23, 1, 0, tzinfo=timezone.utc)
SCHEMA_DIR = Path(st.__file__).resolve().parent


def at(day, hhmm):
    hour, minute = (int(x) for x in hhmm.split(":"))
    return datetime(2026, 9, day, hour, minute, tzinfo=LOCAL_TZ).astimezone(timezone.utc).isoformat()


class ActionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = st.Store(self.tmp / "core.db", self.tmp / "blobs")

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp)

    def cmd(self, name, minutes=0, **args):
        return self.store.command(name, args, NOW + timedelta(minutes=minutes))

    def semi_fixed_event(self):
        return self.cmd("record_event", title="和导师碰头", kind="SEMI_FIXED",
                        starts_at=at(24, "14:00"), ends_at=at(24, "15:00"))["event"]

    def move_payload(self, event, hhmm="16:00", ends="17:00"):
        return {"event_id": event["event_id"], "new_starts_at": at(24, hhmm),
                "new_ends_at": at(24, ends), "reason": "和课冲突"}

    def test_move_needs_approval_of_that_exact_payload(self):
        event = self.semi_fixed_event()
        staged = self.cmd("stage_action", action_type="move_event", target="calendar",
                          payload=self.move_payload(event), subject_id=event["event_id"], summary="挪到 16:00")
        self.assertEqual(staged["action"]["state"], "staged")
        action_id = staged["action"]["id"]
        # staging the same proposal again is the same row
        self.assertEqual(self.cmd("stage_action", action_type="move_event", target="calendar",
                                  payload=self.move_payload(event))["reason"], "already_staged")
        self.assertEqual(self.cmd("execute_approved_action", id=action_id)["reason"], "not_approved")
        approved = self.cmd("approve_action", id=action_id)
        self.assertEqual(approved["action"]["approval"]["binding_hash"], staged["action"]["body_hash"])
        done = self.cmd("execute_approved_action", id=action_id)
        self.assertTrue(done["applied"])
        self.assertEqual(done["action"]["state"], "done")
        self.assertEqual(done["action"]["receipt"]["to"]["starts_at"], at(24, "16:00"))
        row = self.store.conn.execute("SELECT starts_at, version FROM events WHERE event_id = ?",
                                      (event["event_id"],)).fetchone()
        self.assertEqual((row[0], row[1]), (at(24, "16:00"), 2))
        self.assertEqual(self.cmd("execute_approved_action", id=action_id)["reason"], "already_done")

    def test_an_edited_proposal_needs_a_new_approval(self):
        event = self.semi_fixed_event()
        first = self.cmd("stage_action", action_type="move_event", target="calendar",
                         payload=self.move_payload(event))["action"]
        self.cmd("approve_action", id=first["id"])
        second = self.cmd("stage_action", action_type="move_event", target="calendar",
                          payload=self.move_payload(event, "17:00"))["action"]
        self.assertNotEqual(second["id"], first["id"])
        self.assertEqual(second["state"], "staged")
        self.assertEqual(self.cmd("execute_approved_action", id=second["id"])["reason"], "not_approved")

    def test_a_proposal_with_impossible_times_is_refused_not_crashed(self):
        event = self.semi_fixed_event()
        action = self.cmd("stage_action", action_type="move_event", target="calendar",
                          payload=self.move_payload(event, "17:00", "17:00"))["action"]
        self.cmd("approve_action", id=action["id"])
        refused = self.cmd("execute_approved_action", id=action["id"])
        self.assertEqual((refused["applied"], refused["reason"]), (False, "invalid_new_times"))
        self.assertEqual(refused["action"]["state"], "failed")

    def test_move_compares_instants_and_preserves_failed_receipt(self):
        event = self.semi_fixed_event()
        for start, end in [("2026-09-24T10:00:00+00:00", "2026-09-24T18:00:00+08:00"),
                           ("2026-09-24T10:00:00+00:00", "2026-09-24T17:00:00+08:00")]:
            with self.subTest(end=end):
                before = self.store.conn.execute("SELECT * FROM events WHERE event_id = ?", (event["event_id"],)).fetchone()
                action = self.cmd("stage_action", action_type="move_event", target="calendar", payload={
                    "event_id": event["event_id"], "new_starts_at": start, "new_ends_at": end})["action"]
                self.cmd("approve_action", id=action["id"])
                result = self.cmd("execute_approved_action", id=action["id"])
                self.assertEqual((result["applied"], result["reason"], result["action"]["state"]),
                                 (False, "invalid_new_times", "failed"))
                self.assertEqual(result["action"]["receipt"], {"reason": "invalid_new_times"})
                self.assertEqual(before, self.store.conn.execute("SELECT * FROM events WHERE event_id = ?", (event["event_id"],)).fetchone())
                self.assertEqual(self.cmd("execute_approved_action", id=action["id"])["action"]["receipt"], result["action"]["receipt"])

    def test_invalid_times_fail_stably_without_changing_event(self):
        event = self.semi_fixed_event()
        valid = "2026-09-24T11:00:00+00:00"
        cases = [({}, "missing"), ({"new_starts_at": None}, "null"),
                 ({"new_starts_at": ""}, "empty"), ({"new_starts_at": "bad"}, "malformed"),
                 ({"new_starts_at": "2026-09-24T10:00:00"}, "naive"),
                 ({"new_starts_at": [1, 2]}, "list"), ({"new_starts_at": 42}, "number"),
                 ({"new_starts_at": "0001-01-01T00:00:00+14:00"}, "underflow"),
                 ({"new_starts_at": valid, "new_ends_at": "9999-12-31T23:59:59-12:00"}, "overflow")]
        for values, label in cases:
            with self.subTest(label=label):
                payload = {"event_id": event["event_id"], "new_ends_at": valid, **values}
                before = self.store.conn.execute("SELECT * FROM events WHERE event_id = ?", (event["event_id"],)).fetchone()
                action = self.cmd("stage_action", action_type="move_event", target="calendar", payload=payload)["action"]
                self.cmd("approve_action", id=action["id"])
                result = self.cmd("execute_approved_action", id=action["id"])
                self.assertEqual((result["applied"], result["reason"], result["action"]["state"]), (False, "invalid_new_times", "failed"))
                self.assertEqual(result["action"]["receipt"], {"reason": "invalid_new_times"})
                replay = self.cmd("execute_approved_action", id=action["id"])
                self.assertEqual(replay["action"]["receipt"], result["action"]["receipt"])
                self.assertFalse(replay["applied"])
                self.assertEqual(before, self.store.conn.execute("SELECT * FROM events WHERE event_id = ?", (event["event_id"],)).fetchone())

    def test_move_accepts_positive_range_across_offsets(self):
        event = self.semi_fixed_event()
        action = self.cmd("stage_action", action_type="move_event", target="calendar", payload={
            "event_id": event["event_id"], "new_starts_at": "2026-09-25T18:00:00+08:00",
            "new_ends_at": "2026-09-25T11:00:00+00:00"})["action"]
        self.cmd("approve_action", id=action["id"])
        result = self.cmd("execute_approved_action", id=action["id"])
        self.assertTrue(result["applied"])
        expected = {"starts_at": "2026-09-25T10:00:00+00:00", "ends_at": "2026-09-25T11:00:00+00:00"}
        self.assertEqual(result["action"]["receipt"]["to"], expected)
        row = self.store.conn.execute("SELECT * FROM events WHERE event_id = ?", (event["event_id"],)).fetchone()
        self.assertEqual(tuple(self.store.conn.execute("SELECT starts_at, ends_at, version FROM events WHERE event_id = ?", (event["event_id"],)).fetchone()), (expected["starts_at"], expected["ends_at"], 2))
        old_window = events.get_schedule(self.store.conn, datetime(2026, 9, 24, 6, 30, tzinfo=timezone.utc), 1)
        new_window = events.get_schedule(self.store.conn, datetime(2026, 9, 25, 10, 30, tzinfo=timezone.utc), 1)
        self.assertNotIn(event["event_id"], [x["event_id"] for x in old_window["commitments"]])
        self.assertEqual([x["event_id"] for x in new_window["commitments"]], [event["event_id"]])
        self.assertEqual(new_window["commitments"][0]["starts_at"], expected["starts_at"])
        after = events.get_schedule(self.store.conn, datetime(2026, 9, 25, 11, 0, tzinfo=timezone.utc), 1)
        self.assertEqual(after["commitments"], [])
        replay = self.cmd("execute_approved_action", id=action["id"])
        self.assertEqual(replay["reason"], "already_done")
        self.assertEqual(replay["action"]["receipt"], result["action"]["receipt"])
        self.assertEqual(row, self.store.conn.execute("SELECT * FROM events WHERE event_id = ?", (event["event_id"],)).fetchone())

    def test_fixed_commitments_are_never_moved(self):
        fixed = self.cmd("record_event", title="上课", kind="FIXED",
                         starts_at=at(24, "09:00"), ends_at=at(24, "11:00"))["event"]
        action = self.cmd("stage_action", action_type="move_event", target="calendar",
                          payload=self.move_payload(fixed))["action"]
        self.cmd("approve_action", id=action["id"])
        refused = self.cmd("execute_approved_action", id=action["id"])
        self.assertEqual((refused["applied"], refused["reason"]), (False, "fixed_events_are_not_moved"))
        self.assertEqual(refused["action"]["state"], "failed")

    def test_followup_draft_is_never_reported_as_sent(self):
        action = self.cmd("stage_action", action_type="followup_draft", target="导师",
                          payload={"waiting_id": "w1", "channel": "email", "text": "想跟进一下选题"},
                          summary="催一下选题")["action"]
        self.assertEqual(action["level"], "P2")
        self.assertEqual(self.cmd("approve_action", id=action["id"], approval=None)["applied"], True)
        result = self.cmd("execute_approved_action", id=action["id"])
        self.assertEqual((result["applied"], result["reason"]), (False, "execution_not_implemented"))
        self.assertEqual(result["action"]["state"], "approved")  # still pending a real send path

    def test_expiry_and_bad_input(self):
        event = self.semi_fixed_event()
        action = self.cmd("stage_action", action_type="move_event", target="calendar",
                          payload=self.move_payload(event))["action"]
        late = int(actions.DEFAULT_TTL.total_seconds() // 60) + 60
        self.assertEqual(self.cmd("approve_action", late, id=action["id"])["reason"], "expired")
        with self.assertRaises(TaskInputError):
            self.cmd("stage_action", action_type="send_email", target="x", payload={"a": 1})
        with self.assertRaises(TaskInputError):
            self.cmd("stage_action", action_type="move_event", target="calendar", payload={})

    def test_get_actions_groups_and_ages(self):
        event = self.semi_fixed_event()
        staged = self.cmd("stage_action", action_type="move_event", target="calendar",
                          payload=self.move_payload(event))["action"]
        draft = self.cmd("stage_action", action_type="followup_draft", target="导师",
                         payload={"text": "催一下"})["action"]
        self.cmd("approve_action", id=draft["id"])
        groups = actions.get_actions(self.store.conn, NOW)
        self.assertEqual([a["id"] for a in groups["waiting_for_you"]], [staged["id"]])
        self.assertEqual([a["id"] for a in groups["approved"]], [draft["id"]])
        later = actions.get_actions(self.store.conn, NOW + actions.DEFAULT_TTL + timedelta(hours=1))
        self.assertEqual(later["waiting_for_you"], [])
        self.assertEqual(len(later["other"]), 2)


    def test_cancel_withdraws_before_it_runs_but_not_after(self):
        event = self.semi_fixed_event()
        action = self.cmd("stage_action", action_type="move_event", target="calendar",
                          payload=self.move_payload(event))["action"]
        cancelled = self.cmd("cancel_action", id=action["id"], reason="想想再说")
        self.assertEqual((cancelled["applied"], cancelled["action"]["state"]), (True, "expired"))
        self.assertEqual(self.cmd("approve_action", id=action["id"])["reason"], "not_staged")
        self.assertEqual(actions.get_actions(self.store.conn, NOW)["waiting_for_you"], [])

        second = self.cmd("stage_action", action_type="move_event", target="calendar",
                          payload=self.move_payload(event, "17:00", "18:00"))["action"]
        self.cmd("approve_action", id=second["id"])
        self.cmd("execute_approved_action", id=second["id"])
        self.assertEqual(self.cmd("cancel_action", id=second["id"])["reason"], "already_done")


class MigrationTest(unittest.TestCase):
    def test_v5_database_migrates_to_v6(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            db = tmp / "core.db"
            conn = sqlite3.connect(db)
            for version in (1, 2, 3, 4, 5):
                conn.executescript((SCHEMA_DIR / ("schema_v%d.sql" % version)).read_text())
            conn.execute("INSERT INTO schema_meta (key, value) VALUES ('schema_version', '5')")
            conn.execute("INSERT INTO action_requests (id, action_type, level, target, body_hash, state, "
                         "created_at, updated_at) VALUES ('a1', 'legacy', 'P2', 't', 'sha256:x', 'staged', ?, ?)",
                         (NOW.isoformat(), NOW.isoformat()))
            conn.commit()
            conn.close()
            s = st.Store(db, tmp / "blobs")
            try:
                self.assertEqual(s.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'")
                                 .fetchone()[0], str(c.SCHEMA_VERSION))
                kept = actions.get_actions(s.conn, NOW)["waiting_for_you"]
                self.assertEqual([(a["id"], a["payload"]) for a in kept], [("a1", {})])
            finally:
                s.close()
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
