"""Correction must preserve an unresolved intent and gate only its incident."""
from pathlib import Path
import concurrent.futures
import sys
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'core/tests'))
import test_ui26_workshop_flags as fixture


class UnresolvedHistoryTests(fixture.IsolatedFlagsCase):
    def test_unknown_correction_blocks_new_redo_but_original_ref_recovers(self):
        self.redo.timeout = True
        first = self.decide('redo')
        ref = first['decision']['decision_ref']
        self.assertEqual(first['effects'][ref]['status'], 'unknown')
        corrected = self.correct(first['decision'])
        revision = self.store.snapshot('r').revision
        self.assertError('REDO_UNRESOLVED', lambda: self.decide('redo', key='fresh', version=2))
        self.assertEqual(self.store.snapshot('r').revision, revision)
        self.assertEqual(self.writer.call('read_ui_decisions', {'incident_id':'incident-1'}, self.ctx),
                         {k:v for k,v in corrected.items() if k != 'decision'})
        self.store.close()
        self.store = fixture.Store(self.root / 'state', self.authority)
        self.writer = fixture.WorkshopFlagsWriter(self.store, self.redo)
        self.assertError('REDO_UNRESOLVED', lambda: self.decide('redo', key='after-reopen', version=2))
        receipt = self.writer.call('resume_ui_redo', {'decision_ref':ref}, self.ctx)
        self.assertEqual(receipt['status'], 'accepted')
        self.assertEqual(receipt['decision_ref'], ref)
        self.assertEqual(len(self.redo.submissions), 1)
        # Historical request replay ignores the now-newer version, but changing
        # its binding does not. The rejected new key was never reserved.
        self.assertEqual(self.decide('redo')['decision'], first['decision'])
        self.assertError('IDEMPOTENCY_CONFLICT', lambda: self.decide('ok'))
        self.assertError('VERSION_CONFLICT', lambda: self.decide('redo', key='fresh', version=1))
        next_redo = self.decide('redo', key='fresh', version=2)
        self.assertNotEqual(next_redo['decision']['decision_ref'], ref)
        self.assertEqual(len(self.redo.submissions), 2)

    def test_pending_correction_does_not_silently_cancel_original_intent(self):
        self.writer.redo = None
        first = self.decide('redo')
        ref = first['decision']['decision_ref']
        self.correct(first['decision'])
        self.writer.redo = self.redo
        receipt = self.writer.call('resume_ui_redo', {'decision_ref':ref}, self.ctx)
        self.assertEqual(receipt['status'], 'accepted')
        self.assertEqual([d['decision_ref'] for d in self.redo.submissions], [ref])

    def test_unresolved_redo_does_not_gate_another_incidents_redo(self):
        self.redo.timeout = True
        first = self.decide('redo')
        self.correct(first['decision'])
        other = self.decide('redo', key='unrelated-redo', incident='incident-2')
        ref = other['decision']['decision_ref']
        self.assertEqual(other['effects'][ref]['status'], 'unknown')
        self.assertEqual(len(self.redo.submissions), 2)
        self.assertNotEqual(ref, first['decision']['decision_ref'])

    def test_gate_covers_pending_and_dispatching_without_blocking_corrections_or_other_incidents(self):
        self.writer.redo = None
        first = self.decide('redo')
        ref = first['decision']['decision_ref']
        self.correct(first['decision'])
        self.assertError('REDO_UNRESOLVED', lambda: self.decide('redo', key='pending-new', version=2))
        entered, release = threading.Event(), threading.Event()
        port = self.redo
        class HeldRedo:
            def submit(inner, decision, ctx):
                entered.set()
                if not release.wait(5):
                    raise TimeoutError('test did not release dispatch')
                return port.submit(decision, ctx)
            def lookup(inner, key, ctx):
                return port.lookup(key, ctx)
        self.writer.redo = HeldRedo()
        try:
            self.writer.call('resume_ui_redo', {'decision_ref':ref}, self.ctx)
            self.assertTrue(entered.wait(2))
            view = self.writer.call('read_ui_decisions', {'incident_id':'incident-1'}, self.ctx)
            self.assertEqual(view['effects'][ref]['status'], 'dispatching')
            self.assertError('REDO_UNRESOLVED', lambda: self.decide('redo', key='dispatching-new', version=2))
            # The gate scans all history even after more ok/correct records.
            ok = self.decide('ok', key='ok-after-correction', version=2)
            latest = self.correct(ok['decision'], key='undo-ok')
            self.assertEqual(latest['version'], 4)
            self.assertError('REDO_UNRESOLVED', lambda: self.decide('redo', key='deep-history', version=4))
            unrelated = self.decide('ok', key='other-incident', incident='incident-2')
            self.assertEqual(unrelated['decision']['action'], 'ok')
            self.assertEqual(self.decide('redo')['decision'], first['decision'])
            # A simultaneous blocked write and historical recovery cannot
            # append another decision or another submission.
            def blocked(n):
                self.assertError('REDO_UNRESOLVED', lambda: self.decide('redo', key='race-'+str(n), version=4))
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(blocked, range(2)))
            self.assertEqual(len(self.writer.call('read_ui_decisions', {'incident_id':'incident-1'}, self.ctx)['history']), 4)
        finally:
            release.set()
            # Wait for the genuine continuation before fixture teardown.
            import time
            deadline = time.monotonic() + 3
            while ref in self.writer._scheduled_effects and time.monotonic() < deadline:
                time.sleep(.01)
        receipt = self.writer.call('resume_ui_redo', {'decision_ref':ref}, self.ctx)
        self.assertEqual(receipt['status'], 'accepted')
        self.assertEqual(len(port.submissions), 1)


if __name__ == '__main__':
    unittest.main()
