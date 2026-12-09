"""reconcile_mail: the Core command around the pure reconciler."""
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from assisthub_core import contracts, store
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
            "address": "abroad@home.example.edu"}, "thread_id": "endorsement-thread"},
                    "2026-09-28T09:42:00+08:00")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _event(self, kind, key, payload, occurred_at):
        receipt = self.store.ingest(contracts.make_envelope(
            'gmail', key, kind, payload, occurred_at, occurred_at=occurred_at))
        self.assertIn(receipt['status'], ('accepted', 'duplicate', 'conflict'))
        return receipt

    def test_heuristic_reconcile_preserves_rows_events_and_candidates_on_replay(self):
        other = self.store.command('record_waiting', {
            'subject': 'Visa approval', 'counterparty': 'abroad@home.example.edu',
            'channel': 'email'}, datetime.fromisoformat(CREATED))['waiting']['waiting_id']

        def state():
            return {table: [tuple(row) for row in self.store.conn.execute(
                'SELECT * FROM ' + table + ' ORDER BY 1')]
                for table in ('tasks', 'waiting', 'task_events', 'waiting_events', 'source_events')}

        before = state()
        dry = self.store.command('reconcile_mail', {'dry_run': True}, NOW)
        result = self.store.command('reconcile_mail', {}, NOW)
        self.assertEqual((result['completed'], result['received'], result['skipped']), ([], [], []))
        self.assertEqual(state(), before)
        self.assertEqual(dry['maybe'], result['maybe'])
        self.assertEqual({r['waiting_id'] for r in result['maybe'] if 'waiting_id' in r},
                         {self.wait, other})
        self.assertEqual([r['task_id'] for r in result['maybe'] if 'task_id' in r], [self.task])
        self.assertEqual(self.store.command('reconcile_mail', {}, NOW), result)
        self.assertEqual(state(), before)
        self.store.close()
        self.store = store.Store(Path(self.tmp.name) / 'core.db', Path(self.tmp.name) / 'blobs')
        self.assertEqual(state(), before)
        self.assertEqual(self.store.command('reconcile_mail', {}, NOW), result)
        self.assertEqual(state(), before)

    def test_dry_run_writes_nothing(self):
        result = self.store.command("reconcile_mail", {"dry_run": True}, NOW)
        self.assertFalse(result["applied"])
        self.assertEqual((result['completed'], result['received']), ([], []))
        self.assertEqual([r['task_id'] for r in result['maybe'] if 'task_id' in r], [self.task])
        self.assertEqual([r['waiting_id'] for r in result['maybe'] if 'waiting_id' in r], [self.wait])
        status = self.store.conn.execute("SELECT status FROM tasks WHERE task_id=?", (self.task,)).fetchone()[0]
        self.assertEqual(status, "open")

    def test_user_confirmation_applies_with_evidence_and_reconcile_is_a_no_op(self):
        result = self.store.command("reconcile_mail", {}, NOW)
        done = next(r for r in result['maybe'] if 'task_id' in r)
        got = next(r for r in result['maybe'] if 'waiting_id' in r)
        self.assertIn('officer@partner.example.edu', done['evidence'])
        completed = self.store.command('complete_task', {
            'task_id': self.task, 'evidence': done['evidence'], 'expected_version': 1}, NOW)
        received = self.store.command('update_waiting', {
            'waiting_id': self.wait, 'status': 'received', 'expected_version': 1,
            'note': '已收到回信：' + got['evidence']}, NOW)
        self.assertTrue(completed['applied'])
        self.assertTrue(received['applied'])
        task = self.store.conn.execute("SELECT status FROM tasks WHERE task_id=?", (self.task,)).fetchone()[0]
        wait = self.store.conn.execute("SELECT status, notes FROM waiting WHERE waiting_id=?", (self.wait,)).fetchone()
        self.assertEqual(task, "done")
        self.assertEqual(wait[0], "received")
        self.assertIn("已收到回信", wait[1])
        again = self.store.command("reconcile_mail", {}, NOW)
        self.assertEqual((again["completed"], again["received"], again["skipped"]), ([], [], []))
        self.assertEqual(again['maybe'], [])

    def test_duplicate_ingest_and_new_versions_never_authorize_heuristic_writes(self):
        payload = {'subject': 'Application documents not submitted',
                   'snippet': 'The required attachment has not been delivered.',
                   'to': {'address': 'officer@partner.example.edu'}, 'last_from_me': True,
                   'last_at': '2026-09-29T19:00:00+08:00', 'messages': 2}
        at = payload['last_at']
        # Store records a changed payload at the same source key as a new
        # version with a conflict receipt; it is not a discarded observation.
        self.assertEqual(self._event('sent_thread', 't1', payload, at)['status'], 'conflict')
        self.assertEqual(self._event('sent_thread', 't1', payload, at)['status'], 'duplicate')
        self.assertEqual(self.store.conn.execute(
            "SELECT COUNT(*) FROM source_events WHERE source_event_id='t1'").fetchone()[0], 2)
        result = self.store.command('reconcile_mail', {}, NOW)
        self.assertEqual((result['completed'], result['received']), ([], []))
        self.assertEqual(len(result['maybe']), 2)
        task_candidate = next(r for r in result['maybe'] if 'task_id' in r)
        self.assertIn(payload['subject'], task_candidate['evidence'])
        self.assertEqual(self.store.conn.execute('SELECT status, version FROM tasks').fetchone()[:],
                         ('open', 1))
        self.assertEqual(self.store.conn.execute('SELECT status, version FROM waiting').fetchone()[:],
                         ('waiting', 1))
        self.assertEqual(self.store.conn.execute(
            'SELECT COUNT(*) FROM task_events WHERE command="complete_task"').fetchone()[0], 0)
        self.assertEqual(self.store.conn.execute(
            'SELECT COUNT(*) FROM waiting_events WHERE command="update_waiting"').fetchone()[0], 0)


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

class LegacyWriteBypassTest(unittest.TestCase):
    setUp = ReconcileCommandTest.setUp
    tearDown = ReconcileCommandTest.tearDown
    _event = ReconcileCommandTest._event
    def test_even_injected_legacy_strong_proposal_cannot_write_canonical_state(self):
        from unittest.mock import patch
        proposal={'complete_tasks':[{'task_id':self.task,'evidence':'Synthetic match'}],
                  'waiting_received':[{'waiting_id':self.wait,'evidence':'Synthetic reply'}],
                  'duplicate_groups':[], 'maybe':[]}
        with patch('assisthub_core.reconcile.reconcile',return_value=proposal):
            result=self.store.command('reconcile_mail',{},NOW)
        self.assertEqual((result['completed'],result['received']),([],[]))
        self.assertEqual(self.store.conn.execute('SELECT status FROM tasks WHERE task_id=?',(self.task,)).fetchone()[0],'open')
        self.assertEqual(self.store.conn.execute('SELECT status FROM waiting WHERE waiting_id=?',(self.wait,)).fetchone()[0],'waiting')
        self.assertEqual(len(result['maybe']),2)
