"""reconcile_mail: the Core command around the pure reconciler."""
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from assisthub_core import store
from assisthub_core.tools.brief import mail_section

NOW = datetime.fromisoformat("2026-09-29T22:00:00+08:00")
CREATED = "2026-09-20T10:00:00+08:00"


class ReconcileCommandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = store.Store(Path(self.tmp.name) / "core.db", Path(self.tmp.name) / "blobs")
        created = datetime.fromisoformat(CREATED)
        self.task = self.store.command("record_task", {
            "title": "Send application documents to officer@partner.example.edu",
            "due": "2026-10-02"}, created)["task"]["task_id"]
        self.wait = self.store.command("record_waiting", {
            "subject": "Endorsement of record sheet",
            "counterparty": "abroad@home.example.edu (Ewan)", "channel": "email"}, created)["waiting"]["waiting_id"]
        self._event("sent_thread", "t1", {"subject": "Exchange Application Documents", "to": {
            "address": "officer@partner.example.edu"}, "last_from_me": True,
            "last_at": "2026-09-29T18:19:00+08:00", "messages": 1}, "2026-09-29T18:19:00+08:00")
        self._event("email", "m1", {"subject": "Re: record sheet endorsement", "from": {
            "address": "abroad@home.example.edu"}}, "2026-09-28T09:42:00+08:00")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _event(self, kind, key, payload, occurred_at):
        self.store.conn.execute(
            "INSERT INTO source_events (source_event_id, source, kind, idempotency_key, version, payload_json, "
            "content_hash, occurred_at, observed_at, ingested_at) VALUES (?, 'gmail', ?, ?, 1, ?, ?, ?, ?, ?)",
            (key, kind, key, json.dumps(payload), "h-" + key, occurred_at, occurred_at, occurred_at))
        self.store.conn.commit()

    def test_dry_run_writes_nothing(self):
        result = self.store.command("reconcile_mail", {"dry_run": True}, NOW)
        self.assertFalse(result["applied"])
        self.assertEqual([r["task_id"] for r in result["completed"]], [self.task])
        self.assertEqual([r["waiting_id"] for r in result["received"]], [self.wait])
        status = self.store.conn.execute("SELECT status FROM tasks WHERE task_id=?", (self.task,)).fetchone()[0]
        self.assertEqual(status, "open")

    def test_applies_with_evidence_and_second_run_is_a_no_op(self):
        result = self.store.command("reconcile_mail", {}, NOW)
        self.assertEqual(len(result["completed"]), 1)
        self.assertIn("officer@partner.example.edu", result["completed"][0]["evidence"])
        task = self.store.conn.execute("SELECT status FROM tasks WHERE task_id=?", (self.task,)).fetchone()[0]
        wait = self.store.conn.execute("SELECT status, notes FROM waiting WHERE waiting_id=?", (self.wait,)).fetchone()
        self.assertEqual(task, "done")
        self.assertEqual(wait[0], "received")
        self.assertIn("已收到回信", wait[1])
        again = self.store.command("reconcile_mail", {}, NOW)
        self.assertEqual((again["completed"], again["received"], again["skipped"]), ([], [], []))


class BriefConfirmTest(unittest.TestCase):
    def test_unsure_items_are_listed_in_full_with_mail_id(self):
        now = datetime.fromisoformat("2026-09-30T08:00:00+08:00")
        items = [{"kind": "event", "title": "Pre-departure %d" % i, "for_user": "unsure",
                  "starts_at": "2026-10-%02dT10:00:00+10:00" % (i + 1), "evidence": "held at Clayton"}
                 for i in range(12)]
        items.append({"kind": "event", "title": "Past", "for_user": "unsure",
                      "starts_at": "2026-09-01T10:00:00+10:00", "evidence": "x"})
        items.append({"kind": "event", "title": "Mine", "for_user": "yes",
                      "starts_at": "2026-10-08T15:15:00+08:00", "evidence": "y"})
        rows = [({"subject": "Pre-departure", "items": items, "_mail_id": "gm-1", "pipeline": 2},
                 "2026-09-25T10:00:00+08:00"),
                ({"subject": "Legacy", "items": items, "_mail_id": "gm-old"}, "2026-09-01T10:00:00+08:00")]
        section = mail_section([], [], now, extract_rows=rows)
        self.assertEqual(len(section["confirm"]), 12)  # every future unsure item, none truncated
        self.assertTrue(all(n["mail_id"] == "gm-1" and n["kind"] == "confirm" for n in section["confirm"]))
        # legacy extractions (no pipeline marker) never raise confirm questions
        self.assertNotIn("Mine", [n["title"] for n in section["confirm"]])


if __name__ == "__main__":
    unittest.main()
