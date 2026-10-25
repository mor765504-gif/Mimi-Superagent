"""Atomicity and compatibility of U17's engineering-only hold companion."""
from pathlib import Path
import sqlite3
import tempfile
import unittest
import uuid
from unittest.mock import patch

from engineering.parallel_control.authority import Authority, PrincipalBinding, RepoBinding
from engineering.parallel_control.contracts import TaskSpec, RegisterTask, Transition, ControlRequest
from engineering.parallel_control.ui26_workshop_hold import WorkshopStore, RESUME_RULE


class HoldTransactionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='u17-core-', dir='/tmp')
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name).resolve()
        repo = root / 'repo'; repo.mkdir()
        self.auth = Authority(repos=(RepoBinding(repo_id='r', root=repo),),
                              principals=(PrincipalBinding(principal_ref='c0', role='C0', repo_id='r'),))
        self.auth.bootstrap('c0')
        self.store = WorkshopStore(root / 'state', self.auth)
        self.addCleanup(self.store.close)
        self.ctx = self.auth.issue_context('c0')
        self.request('register_task', RegisterTask(task=TaskSpec(task_id='t', repo_id='r', goal='hold',
                     acceptance_refs=('gate',), base_sha='test')))
        self.request('transition', Transition(entity_kind='task', entity_id='t', state='READY'))

    def request(self, action, payload):
        return self.store.dispatch(ControlRequest(request_id=uuid.uuid4().hex,
            expected_revision=self.store.snapshot('r').revision, action=action, payload=payload), self.ctx)

    def hold(self, **extra):
        return self.store.hold(repo_id='r', task_id='t', reason='等待证据', resume_rule=RESUME_RULE,
            request_key=extra.pop('request_key', 'hold'), expected_revision=extra.pop('expected_revision', self.store.snapshot('r').revision),
            ctx=self.ctx, **extra)

    def test_transaction_failure_rolls_back_block_and_metadata_together(self):
        revision = self.store.snapshot('r').revision
        with patch.object(self.store, '_append_event', side_effect=sqlite3.OperationalError('injected disk fault')):
            self.assertEqual(self.hold().status, 'failed')
        self.assertEqual(self.store.snapshot('r').revision, revision)
        self.assertEqual(self.store.snapshot('r').tasks[0].state, 'READY')
        self.assertEqual(self.store.holds('r'), [])
        self.assertEqual(self.hold().status, 'ok')
        self.assertEqual(self.store.snapshot('r').tasks[0].state, 'BLOCKED')

    def test_stale_request_cannot_save_reason_or_mutate_state(self):
        result = self.hold(expected_revision=0)
        self.assertEqual(result.status, 'stale')
        self.assertEqual(self.store.holds('r'), [])
        self.assertEqual(self.store.snapshot('r').tasks[0].state, 'READY')

    def test_native_nonhold_block_and_ready_still_work(self):
        self.assertEqual(self.request('transition', Transition(entity_kind='task', entity_id='t', state='BLOCKED')).status, 'ok')
        self.assertEqual(self.request('transition', Transition(entity_kind='task', entity_id='t', state='READY')).status, 'ok')
        self.assertEqual(self.store.holds('r'), [])
        self.assertEqual(self.store._db.execute('PRAGMA user_version').fetchone()[0], 2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
