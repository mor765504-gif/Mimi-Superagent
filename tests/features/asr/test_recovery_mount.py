"""Actual U09/Core/native ASR recovery boundaries, synthetic provider/authority."""
import unittest
from test_mount import MountTests


class RecoveryChecks(unittest.TestCase):
    def setUp(self):
        self.env = MountTests('test_mount_full_upload_prepare_submit_resume_and_boundaries')
        self.env.setUp()
        self.addCleanup(self.env.doCleanups)

    def test_no_job_source_lookup_prepare_replay_stays_unpaid_and_bound(self):
        e = self.env
        self.assertEqual(e.request('GET', 'asr/jobs', query={'session_id':['s1']})[1]['jobs'], [])
        status, registered = e.request('GET', 'attachments/lookup', query={'session_id':['s1'],'request_key':['key1']})
        self.assertEqual(status, 200)
        self.assertEqual(registered['material_ref'], e.body['material_ref'])
        status, first = e.request('POST', 'asr/prepare', e.body)
        self.assertEqual(status, 200)
        status, replay = e.request('POST', 'asr/prepare', e.body)
        self.assertEqual(status, 200)
        self.assertEqual(first, replay)
        self.assertEqual(replay['state'], 'prepared')
        self.assertEqual(replay['draft_id'], 'draft1')
        self.assertEqual(replay['draft_revision'], 3)
        self.assertEqual(replay['options'], e.body['options'])
        self.assertEqual(e.provider.calls, 0)
        self.assertEqual(e.store.conn.execute('SELECT COUNT(*) FROM ui26_asr_jobs').fetchone()[0], 1)

    def test_persisted_response_loss_reprepare_preserves_claimed_unknown_no_provider_replay(self):
        e = self.env
        first = e.request('POST', 'asr/prepare', e.body)[1]
        e.provider.ambiguous = True
        args = {'session_id':'s1','request_key':'key1'}
        status, unknown = e.request('POST', 'asr/submit', args)
        self.assertEqual(status, 200)
        self.assertEqual(unknown['state'], 'unknown')
        self.assertEqual(e.provider.calls, 1)
        replay = e.request('POST', 'asr/prepare', e.body)[1]
        self.assertEqual(replay['attempt_id'], first['attempt_id'])
        self.assertEqual(replay['state'], 'unknown')
        for op in ('resume', 'resume'):
            result = e.request('POST', 'asr/'+op, args)[1]
            self.assertEqual(result['attempt_id'], first['attempt_id'])
            self.assertEqual(result['state'], 'unknown')
        self.assertEqual(e.provider.calls, 1)
        self.assertEqual(e.store.conn.execute('SELECT COUNT(*) FROM ui26_asr_jobs').fetchone()[0], 1)

    def test_no_registration_is_not_a_source_and_does_not_prepare(self):
        e = self.env
        status, missing = e.request('GET', 'attachments/lookup', query={'session_id':['s1'],'request_key':['never-uploaded']})
        self.assertEqual(status, 404)
        self.assertEqual(missing['error']['code'], 'upload_not_found')
        body = dict(e.body, request_key='never-uploaded', upload_request_key='never-uploaded')
        self.assertEqual(e.request('POST', 'asr/prepare', body)[0], 404)
        self.assertEqual(e.store.conn.execute('SELECT COUNT(*) FROM ui26_asr_jobs').fetchone()[0], 0)
        self.assertEqual(e.provider.calls, 0)


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(RecoveryChecks)
