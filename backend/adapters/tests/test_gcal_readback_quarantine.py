"""Durable regressions promoted from the original adapter triage evidence."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from adapters.tests.test_gcal_projection import FakeGoogle, bound_state, reconcile_bound, NOW, schedule, commitment
from adapters.gcal_projection import projection

class Regressions(unittest.TestCase):

    def test_F07_update_mismatch_retains_mapping(self):
        client = FakeGoogle()
        state = bound_state()
        original = projection.desired_events(schedule([commitment()]))
        reconcile_bound(state, original, client, NOW)
        record = copy.deepcopy(state['events'])
        wanted = projection.desired_events(schedule([commitment(title='changed')]))
        update = client.update

        def lossy(gid, body, etag=None):
            got = update(gid, body, etag)
            got['summary'] = 'different'
            client.events[gid] = copy.deepcopy(got)
            return got
        client.update = lossy
        result = reconcile_bound(state, wanted, client, NOW)
        self.assertEqual(result['updated'], 0)
        self.assertEqual(state['events'], record)
        self.assertEqual(state['unknown']['event:e1']['op'], 'update')
        before = len(client.calls)
        reconcile_bound(state, wanted, client, NOW)
        self.assertTrue(all((c[0] == 'get' for c in client.calls[before:])))

    def test_F07_mismatch_not_accepted(self):

        class Changed(FakeGoogle):

            def insert(self, body):
                got = super().insert(body)
                got['summary'] = 'different'
                self.events[body['id']] = copy.deepcopy(got)
                return got
        client = Changed()
        state = bound_state()
        wanted = projection.desired_events(schedule([commitment()]))
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'state.json'

            def persist(s):
                path.write_text(json.dumps(s))
            result = reconcile_bound(state, wanted, client, NOW, persist=persist)
            self.assertTrue(result['readback_mismatch'])
            self.assertEqual(result['created'], 0)
            self.assertEqual(state['events'], {})
            loaded = json.loads(path.read_text())
            self.assertTrue(loaded['unknown'])
            before = len(client.calls)
            second = reconcile_bound(loaded, wanted, client, NOW)
            self.assertTrue(second['recovery']['quarantined'])
            self.assertEqual(second['created'], 0)
            self.assertTrue(all((c[0] == 'get' for c in client.calls[before:])))

    def test_collision_update_mismatch_keeps_original_intent_after_restart(self):
        from datetime import timedelta
        from adapters.gcal_projection.cli import save_state
        wanted = projection.desired_events(schedule([commitment()]))
        client = FakeGoogle()
        body = wanted['event:e1']
        client.insert(dict(body, summary='previous title'))
        original_etag = client.events[body['id']]['etag']
        update = client.update

        def lossy(gid, payload, etag=None):
            result = update(gid, payload, etag)
            result['summary'] = 'different'
            client.events[gid] = copy.deepcopy(result)
            return result
        client.update = lossy
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'calendar.json'
            state = bound_state()
            result = reconcile_bound(state, wanted, client, NOW, persist=lambda current: save_state(path, current))
            self.assertEqual(result['created'], 0)
            loaded = json.loads(path.read_text())
            intent = loaded['unknown']['event:e1']
            self.assertEqual(intent['op'], 'update')
            self.assertEqual(intent['etag'], original_etag)
            self.assertEqual(intent['hash'], projection.content_hash(body))
            self.assertEqual(intent['at'], NOW.isoformat())
            self.assertEqual(loaded['events'], {})
            self.assertEqual(loaded.get('pending', {}), {})
            client.calls.clear()
            changed = projection.desired_events(schedule([commitment(title='new desired title')]))
            result = reconcile_bound(loaded, changed, client, NOW + timedelta(minutes=1), adopt=['event:e1'], persist=lambda current: save_state(path, current))
            self.assertEqual(result['recovery']['status'], 'quarantined')
            self.assertEqual(loaded['unknown']['event:e1'], intent)
            self.assertTrue(client.calls)
            self.assertTrue(all((call[0] == 'get' for call in client.calls)))
