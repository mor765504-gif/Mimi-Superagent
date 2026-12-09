import json
import unittest
from deploy.mimi_cli.tests.test_mimi_enterprise_ownership import C1JournalTests
from deploy.mimi_cli.mimi_asr_features import C1ASRActionJournal


class ActionTests(C1JournalTests):
    def test_current_c1_action_and_revocation(self):
        journal = C1ASRActionJournal(self.owner)
        journal.install(self.identity)
        row = dict(principal='owner', profile='default', session_id=self.sid, request_key='transcribe',
                   attempt_id='attempt', upload_request_key='upload', material_ref=json.dumps(self.ref))
        ref = json.loads(row['material_ref']); ref['mime'] = 'audio/wav'
        row['material_ref'] = json.dumps(ref)
        action = journal.record(self.identity, row, 'submit')
        self.assertEqual(action['generation'], self.owner.generation(self.identity, self.sid))
        self.assertTrue(journal.verify(self.identity, action))
        with self.assertRaises(PermissionError): journal.verify(self.identity, dict(action, source_sha256='b'*64))
        stored = self.db._read_all('SELECT action,source_sha256 FROM ui26_asr_actions')
        self.assertEqual((stored[0]['action'], stored[0]['source_sha256']), ('submit', 'a'*64))
        with self.assertRaises(Exception): journal.record(dict(self.identity, principal='other'), row, 'submit')
        wrong = dict(row, session_id='wrong')
        with self.assertRaises(Exception): journal.record(self.identity, wrong, 'submit')
        self.host.services[('owner','default')].revoke(self.port,self.route['route_id'],self.route['revision'])
        with self.assertRaises(Exception): journal.record(self.identity, row, 'submit')
        with self.assertRaises(Exception): journal.verify(self.identity, action)
        self.assertEqual(len(self.db._read_all('SELECT action FROM ui26_asr_actions')), 1)

if __name__ == '__main__': unittest.main()
