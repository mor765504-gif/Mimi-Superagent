"""AP7-F07 regressions using only injected clocks, credentials and transport."""
from contextlib import contextmanager
from dataclasses import replace
import unittest

from .fakes import setup, approved, ACCESS, REFRESH


class SendBoundaryTests(unittest.TestCase):
    def setUp(self):
        (self.clock, self.transport, self.tokens, self.manager, self.client,
         self.approvals, self.jobs, self.usage, self.actions) = setup()
        self.request = approved(self.approvals)
        self.transport.replies['https://synthetic.invalid/send'] = {'message_id': 'boundary-message'}
        self.verifications = []
        verify = self.approvals.verify

        def recorded_verify(action_id, digest):
            self.verifications.append((action_id, digest))
            return verify(action_id, digest)

        self.approvals.verify = recorded_verify

    def send(self):
        return self.actions.send_message(self.request, '整理复制件',
            target='synthetic-assistant', workdir_ref='synthetic-test-dir')

    def change_during_final_credentials(self, change):
        exclusive = self.tokens.exclusive
        self.credential_entries = 0

        @contextmanager
        def waiting_store(ref):
            self.credential_entries += 1
            with exclusive(ref):
                if self.credential_entries == 3:
                    self.assertEqual(len(self.verifications), 2)
                    change()
                yield

        self.tokens.exclusive = waiting_store

    def assert_blocked_without_retry(self):
        result = self.send()
        self.assertEqual(self.transport.count('send'), 0)
        self.assertEqual(result.data['state'], 'unknown')
        self.assertIn('approval_invalid', result.gaps)
        attempt = self.jobs.get(result.job_ref)
        self.assertEqual(attempt.action_id, self.request['action_id'])
        self.assertIsNone(attempt.job.provider_job_id)
        self.clock.now = 1000.0
        self.approvals.rows[self.request['action_id']]['approved'] = True
        repeated = self.send()
        self.assertEqual(repeated.job_ref, result.job_ref)
        self.assertEqual(self.transport.count('send'), 0)
        self.assertEqual(self.usage.rows[result.job_ref]['status'], 'unknown')

    def test_expiry_while_waiting_for_final_token_lock(self):
        self.change_during_final_credentials(lambda: setattr(self.clock, 'now', self.request['expires_at']))
        self.assert_blocked_without_retry()

    def test_revocation_while_waiting_for_final_token_lock(self):
        self.change_during_final_credentials(
            lambda: self.approvals.rows[self.request['action_id']].update(approved=False))
        self.assert_blocked_without_retry()

    def test_expiry_during_final_fake_refresh(self):
        self.change_during_final_credentials(
            lambda: setattr(self.tokens, 'token', replace(self.tokens.token, expires_at=999)))
        self.transport.replies['https://synthetic.invalid/token'] = dict(
            access_token=ACCESS, refresh_token=REFRESH,
            scope='user.localassistant.invokable', expires_in=600)

        def fake_refresh(url, data):
            if url.endswith('/token'):
                self.assertEqual(len(self.verifications), 2)
                self.clock.now = self.request['expires_at']

        self.transport.hook = fake_refresh
        self.assert_blocked_without_retry()
        self.assertEqual(self.transport.count('token'), 1)

    def test_exact_receipt_rechecked_after_credentials(self):
        for update in ({'binding_hash': 'changed'}, {'expires_at': 3000.0}, {'kind': 'implicit'}):
            with self.subTest(update=update):
                self.setUp()
                self.change_during_final_credentials(
                    lambda: self.approvals.rows[self.request['action_id']].update(update))
                self.assert_blocked_without_retry()

    def test_valid_approval_checked_at_transport_boundary(self):
        def observe(url, data):
            if url.endswith('/send'):
                self.assertEqual(len(self.verifications), 3)
                self.assertEqual(self.verifications[-1],
                                 (self.request['action_id'], self.request['body_hash']))
                self.assertEqual(data, dict(text='整理复制件', target='synthetic-assistant',
                                           workdir_ref='synthetic-test-dir'))
                self.assertEqual(self.jobs.find_action(self.request['action_id']).phase, 'prepared')

        self.transport.hook = observe
        result = self.send()
        self.assertEqual(result.data['state'], 'accepted')
        self.assertEqual(self.transport.count('send'), 1)

    def set_encoder(self, encode):
        endpoints = dict(self.client.binding.endpoints)
        endpoints['send'] = replace(endpoints['send'], encode=encode)
        self.client.binding = replace(self.client.binding, endpoints=endpoints)

    def test_expiry_during_host_encoding(self):
        def encode(parameters):
            self.clock.now = self.request['expires_at']
            return dict(parameters)

        self.set_encoder(encode)
        self.assert_blocked_without_retry()

    def test_changed_payload_at_encoding_is_rejected(self):
        def encode(parameters):
            parameters['target'] = 'different-assistant'
            return dict(parameters)

        self.set_encoder(encode)
        result = self.send()
        self.assertEqual(self.transport.count('send'), 0)
        self.assertEqual(result.data['state'], 'unknown')
        self.assertIn('approval_binding_mismatch', result.gaps)

    def test_final_approval_service_failure_keeps_unknown_receipt(self):
        def unavailable():
            def fail(*args):
                raise RuntimeError('synthetic approval failure')
            self.approvals.verify = fail

        self.change_during_final_credentials(unavailable)
        result = self.send()
        self.assertEqual(self.transport.count('send'), 0)
        self.assertEqual(result.data['state'], 'unknown')
        self.assertIn('approval_unavailable', result.gaps)
        self.assertEqual(self.send().job_ref, result.job_ref)
        self.assertEqual(self.credential_entries, 3)

    def test_original_handle_retained_across_host_callback(self):
        original = dict(self.request)
        self.change_during_final_credentials(lambda: self.request.update(
            action_id='different-action', expires_at=3000.0, body_hash='different-hash'))
        result = self.send()
        self.assertEqual(result.data['state'], 'accepted')
        self.assertEqual(self.verifications[-1], (original['action_id'], original['body_hash']))
        self.assertEqual(self.jobs.get(result.job_ref).action_id, original['action_id'])

    def test_send_without_dispatch_verifier_is_rejected(self):
        result = self.client._call('send', dict(text='整理复制件',
            target='synthetic-assistant', workdir_ref='synthetic-test-dir'))
        self.assertEqual(result.status, 'needs_authorization')
        self.assertIn('approval_unavailable', result.gaps)
        self.assertEqual(self.transport.calls, [])

    def test_encoded_copy_with_changed_effect_is_rejected(self):
        self.set_encoder(lambda parameters: dict(parameters, text='UNAPPROVED CONTENT',
                                                target='unapproved-target'))
        result = self.send()
        self.assertEqual(self.transport.count('send'), 0)
        self.assertIn('approval_binding_mismatch', result.gaps)
        self.assertEqual(result.data['state'], 'unknown')
        self.assertEqual(self.send().job_ref, result.job_ref)

    def test_translated_serialized_codec_preserves_approved_meaning(self):
        import json
        for changed in (False, True):
            with self.subTest(changed=changed):
                self.setUp()

                def encode(parameters):
                    return json.dumps(dict(message=parameters['text'],
                        destination='unapproved-target' if changed else parameters['target'],
                        directory=parameters['workdir_ref'], host_metadata={'version': 7}))

                def effect(data):
                    wire = json.loads(data)
                    return dict(text=wire['message'], target=wire['destination'],
                                workdir_ref=wire['directory'])

                endpoints = dict(self.client.binding.endpoints)
                endpoints['send'] = replace(endpoints['send'], encode=encode, request_effect=effect)
                self.client.binding = replace(self.client.binding, endpoints=endpoints)
                result = self.send()
                self.assertEqual(self.transport.count('send'), 0 if changed else 1)
                self.assertEqual(result.data['state'], 'unknown' if changed else 'accepted')
                if not changed:
                    self.assertEqual(json.loads(self.transport.calls[-1][3])['host_metadata'], {'version': 7})

    def test_slow_effect_projection_is_before_final_expiry_check(self):
        endpoints = dict(self.client.binding.endpoints)

        def effect(data):
            self.clock.now = self.request['expires_at']
            return data

        endpoints['send'] = replace(endpoints['send'], request_effect=effect)
        self.client.binding = replace(self.client.binding, endpoints=endpoints)
        self.assert_blocked_without_retry()

    def legacy_client(self, error=None):
        from adapters.workbuddy.client import _result
        paired = self.client

        class LegacyClient:
            calls = 0

            def preflight(self, operation):
                return paired.preflight(operation)

            def _send_message(self, text, *, target, workdir_ref):
                self.calls += 1
                if error:
                    raise error
                return _result('ok', {'message_id': 'legacy-receipt'})

        return LegacyClient()

    def test_legacy_signature_sends_once_and_recovers_receipt(self):
        legacy = self.legacy_client()
        self.actions._client = legacy
        first = self.send()
        self.assertEqual(first.data['state'], 'accepted')
        self.assertEqual(self.send().job_ref, first.job_ref)
        self.assertEqual(legacy.calls, 1)
        self.assertEqual(len(self.verifications), 3)

    def test_legacy_internal_typeerror_is_unknown_and_never_retried(self):
        legacy = self.legacy_client(TypeError('synthetic internal failure after possible send'))
        self.actions._client = legacy
        first = self.send()
        self.assertEqual(first.data['state'], 'unknown')
        self.assertIn('provider_response_unknown', first.gaps)
        self.assertEqual(self.send().job_ref, first.job_ref)
        self.assertEqual(legacy.calls, 1)
        self.assertEqual(self.usage.rows[first.job_ref]['status'], 'unknown')

    def test_legacy_final_approval_denial_prevents_call(self):
        legacy = self.legacy_client()
        self.actions._client = legacy
        save = self.jobs.save

        def expire_on_prepare(attempt):
            save(attempt)
            self.clock.now = self.request['expires_at']

        self.jobs.save = expire_on_prepare
        result = self.send()
        self.assertEqual(result.data['state'], 'unknown')
        self.assertIn('approval_invalid', result.gaps)
        self.assertEqual(legacy.calls, 0)
