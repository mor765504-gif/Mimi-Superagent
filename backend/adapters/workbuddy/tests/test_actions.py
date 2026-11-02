import asyncio
import concurrent.futures
from dataclasses import replace
import threading
import time
import unittest
from .fakes import setup, approved, binding


class ActionTests(unittest.TestCase):
    def setUp(self):
        (self.clock, self.transport, self.tokens, self.manager, self.client, self.approvals,
         self.jobs, self.usage, self.actions) = setup()
        self.request = approved(self.approvals)
        self.transport.replies['https://synthetic.invalid/send'] = dict(message_id='synthetic-message')
        self.transport.replies['https://synthetic.invalid/task'] = dict(state='running')
        self.transport.replies['https://synthetic.invalid/artifacts'] = dict(artifact_refs=['artifact:copy'])

    def send(self, request=None, **kwargs):
        return self.actions.send_message(request or self.request, kwargs.pop('text', '整理复制件'),
            target=kwargs.pop('target', 'synthetic-assistant'), workdir_ref=kwargs.pop('workdir_ref', 'synthetic-test-dir'), **kwargs)

    def test_approval_rejections_and_payload_binding(self):
        for case in ('unapproved', 'expired', 'binding', 'text', 'target', 'workdir', 'version', 'expiry', 'kind'):
            with self.subTest(case=case):
                self.setUp()
                args = {}
                request = dict(self.request)
                row = self.approvals.rows[request['action_id']]
                if case == 'unapproved': row['approved'] = False
                if case == 'expired': self.clock.now = 2001
                if case == 'binding': row['binding_hash'] = 'bad'
                if case == 'text': args['text'] = 'different'
                if case == 'target': args['target'] = 'different'
                if case == 'workdir': args['workdir_ref'] = 'different'
                if case == 'version':
                    from adapters.workbuddy.actions import message_body_hash
                    request['body_hash'] = message_body_hash('整理复制件', 'synthetic-assistant', 'synthetic-test-dir', 2000,
                                                            adapter_version='other-version')
                if case == 'expiry': request['expires_at'] = 3000
                if case == 'kind': row['kind'] = 'implicit'
                self.assertEqual(self.send(request, **args).status, 'needs_authorization')
                self.assertEqual(self.transport.calls, [])

    def test_prepared_persisted_before_send(self):
        def check(url, data):
            if url.endswith('/send'):
                row = self.jobs.find_action(self.request['action_id'])
                self.assertEqual(row.phase, 'prepared')
                self.assertIsNone(row.job.provider_job_id)
        self.transport.hook = check
        self.send()
        self.assertEqual(self.transport.count('send'), 1)

    def test_accepted_then_terminal_and_artifact_reconciliation(self):
        result = self.send()
        self.assertEqual(result.data['state'], 'accepted')
        self.assertNotEqual(result.status, 'ok')
        attempt_id = result.job_ref
        self.assertEqual(self.actions.poll(attempt_id).data['state'], 'running')
        self.transport.replies['https://synthetic.invalid/task'] = dict(state='succeeded')
        result = self.actions.poll(attempt_id)
        self.assertEqual(result.status, 'ok')
        self.assertEqual(result.data['state'], 'succeeded')
        self.assertEqual(result.data['isolation'], 'declared_only')

    def test_missing_expected_artifact_is_partial(self):
        result = self.send()
        self.transport.replies['https://synthetic.invalid/task'] = dict(state='succeeded')
        self.transport.replies['https://synthetic.invalid/artifacts'] = dict(artifact_refs=[])
        result = self.actions.poll(result.job_ref)
        self.assertEqual(result.status, 'partial')
        self.assertIn('artifact_missing', result.gaps)
        self.assertNotEqual(result.data['state'], 'succeeded')

    def test_timeout_lost_response_5xx_unknown_never_resends(self):
        from adapters.workbuddy.client import TransportResponse
        for reply in (TimeoutError('synthetic timeout'), {}, TransportResponse(503, {})):
            self.setUp()
            self.transport.replies['https://synthetic.invalid/send'] = reply
            first = self.send()
            self.assertEqual(first.data['state'], 'unknown')
            second = self.send()
            self.assertEqual(second.job_ref, first.job_ref)
            self.assertEqual(self.transport.count('send'), 1)

    def test_failed_same_action_no_resend_new_approval_required(self):
        result = self.send()
        self.transport.replies['https://synthetic.invalid/task'] = dict(state='failed')
        self.assertEqual(self.actions.poll(result.job_ref).data['state'], 'failed')
        self.assertEqual(self.send().data['state'], 'failed')
        self.assertEqual(self.transport.count('send'), 1)
        self.send(approved(self.approvals, action_id='new-approved-action'))
        self.assertEqual(self.transport.count('send'), 2)

    def test_restart_recovers_same_provider_job(self):
        from adapters.workbuddy.actions import WorkBuddyActions
        result = self.send()
        restarted = WorkBuddyActions(approval_port=self.approvals, job_store=self.jobs, client=self.client,
                                    clock=self.clock, usage_sink=self.usage)
        restarted.poll(result.job_ref)
        self.assertEqual(self.transport.calls[-1][3]['provider_job_id'], 'synthetic-message')
        self.assertEqual(self.transport.count('send'), 1)

    def test_permission_response_keeps_running_no_answer_api(self):
        from adapters.workbuddy import actions, client
        result = self.send()
        self.transport.replies['https://synthetic.invalid/task'] = dict(state='running', local_permission_required=True)
        result = self.actions.poll(result.job_ref)
        self.assertEqual(result.data['state'], 'running')
        self.assertIn('local_permission_required', result.gaps)
        self.assertEqual(result.data['message'], '请在本机确认')
        for module in (actions, client):
            self.assertFalse(any(('permission' in name and not name.startswith('_')) for name in dir(module)))
        self.assertFalse(any('permission' in call[1] for call in self.transport.calls))

    def test_unknown_query_not_found_or_unsupported_never_resends(self):
        for gap in ('task_not_found', 'query_unsupported'):
            self.setUp()
            result = self.send()
            self.transport.replies['https://synthetic.invalid/task'] = dict(gap=gap)
            result = self.actions.poll(result.job_ref)
            self.assertEqual(result.data['state'], 'unknown')
            self.assertIn(gap, result.gaps)
            self.send()
            self.assertEqual(self.transport.count('send'), 1)

    def test_cancel_intent_until_platform_terminal(self):
        result = self.send()
        cancel = self.actions.request_cancel(result.job_ref)
        self.assertNotEqual(cancel.data['state'], 'cancelled')
        self.assertEqual(self.jobs.get(result.job_ref).cancel_requested_at, self.clock.now)
        self.transport.replies['https://synthetic.invalid/task'] = dict(state='cancelled')
        self.assertEqual(self.actions.poll(result.job_ref).data['state'], 'cancelled')

    def test_poll_cancel_shared_lock_no_interleaving(self):
        result = self.send()
        entered, release = threading.Event(), threading.Event()
        def hook(url, data):
            if url.endswith('/task'):
                entered.set()
                self.assertTrue(release.wait(2))
        self.transport.hook = hook
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            poll = pool.submit(self.actions.poll, result.job_ref)
            self.assertTrue(entered.wait(2))
            cancel = pool.submit(self.actions.request_cancel, result.job_ref)
            time.sleep(0.03)
            self.assertEqual(self.transport.count('cancel'), 0)
            release.set()
            self.assertEqual(poll.result().data['state'], 'running')
            self.assertEqual(cancel.result().data['state'], 'running')
        self.assertEqual(self.transport.max_active, 1)
        self.assertIsNotNone(self.jobs.get(result.job_ref).cancel_requested_at)

    def test_cancelled_poll_coroutine_preserves_state(self):
        result = self.send()
        before = self.jobs.get(result.job_ref)
        self.transport.replies['https://synthetic.invalid/task'] = asyncio.CancelledError()
        async def run():
            self.actions.poll(result.job_ref)
        with self.assertRaises(asyncio.CancelledError):
            asyncio.run(run())
        self.assertEqual(self.jobs.get(result.job_ref), before)

    def test_reject_command_fields_and_model_host_bindings(self):
        for key in ('command', 'shell', 'exec', 'script', 'credential_ref', 'endpoints', 'client_id'):
            self.assertEqual(self.send(text={key: 'synthetic'}).status, 'failed')
            req = dict(self.request, **{key: 'synthetic'})
            self.assertEqual(self.send(req).status, 'failed')
        self.assertEqual(self.transport.calls, [])

    def test_unknown_usage_recorded_once_not_zero(self):
        result = self.send()
        self.actions.poll(result.job_ref)
        self.send()
        self.assertEqual(len(self.usage.rows), 1)
        record = next(iter(self.usage.rows.values()))
        self.assertEqual(record['status'], 'unknown')
        self.assertIsNone(record['usage'])

    def test_distinct_read_gaps_and_unconfigured_endpoint(self):
        from adapters.workbuddy.client import WorkBuddyClient
        from adapters.workbuddy.auth import TokenManager
        for gap in ('device_offline', 'query_unsupported', 'app_not_approved'):
            self.transport.replies['https://synthetic.invalid/status'] = dict(gap=gap)
            self.assertIn(gap, self.client.get_assistant_status().gaps)
        empty_binding = binding(endpoints={})
        manager = TokenManager(empty_binding, transport=self.transport, token_store=self.tokens,
                               secret_reader=lambda ref: 'synthetic-client-secret', clock=self.clock)
        empty = WorkBuddyClient(empty_binding, token_manager=manager, transport=self.transport)
        before = len(self.transport.calls)
        self.assertIn('endpoint_unconfigured', empty.get_assistant_status().gaps)
        self.assertEqual(len(self.transport.calls), before)

    def test_prepared_without_receipt_is_unknown_no_retry(self):
        from adapters.workbuddy.actions import Attempt
        from adapters.capability_contracts import ProviderJob
        job = ProviderJob('synthetic-action', 'prepared-attempt', None, 'workbuddy', None, 'unknown', (), ())
        self.jobs.save(Attempt('synthetic-action', job, phase='prepared'))
        result = self.send()
        self.assertEqual(result.data['state'], 'unknown')
        self.assertEqual(self.transport.calls, [])

    def test_concurrent_send_action_deduplicated(self):
        barrier = threading.Barrier(8)
        def send():
            barrier.wait()
            return self.send().job_ref
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            ids = list(pool.map(lambda _: send(), range(8)))
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(self.transport.count('send'), 1)

    def test_standing_approval_and_history_artifact_ports(self):
        self.send(approved(self.approvals, kind='standing'))
        self.assertEqual(self.transport.count('send'), 1)
        self.transport.replies['https://synthetic.invalid/history'] = dict(items=[], cursor='next')
        self.assertEqual(self.client.list_history('cursor').status, 'ok')
        self.assertEqual(self.transport.calls[-1][3]['cursor'], 'cursor')
        self.assertEqual(self.client.list_artifacts('synthetic-message').status, 'ok')

    def test_approval_expiring_during_preflight_does_not_send(self):
        from .fakes import ACCESS, REFRESH
        self.tokens.token = replace(self.tokens.token, expires_at=999)
        self.transport.replies['https://synthetic.invalid/token'] = dict(access_token=ACCESS,
            refresh_token=REFRESH, scope='user.localassistant.invokable', expires_in=600)
        self.transport.hook = lambda url, data: setattr(self.clock, 'now', 3000.0)
        result = self.send()
        self.assertEqual(result.status, 'needs_authorization')
        self.assertEqual(self.transport.count('send'), 0)

    def test_permission_gap_form_keeps_running(self):
        result = self.send()
        self.transport.replies['https://synthetic.invalid/task'] = dict(gap='local_permission_required')
        result = self.actions.poll(result.job_ref)
        self.assertEqual(result.data['state'], 'running')
        self.assertEqual(result.data['message'], '请在本机确认')

    def test_sink_failure_sanitized_and_receipt_survives(self):
        from .fakes import SECRET
        def fail(*args):
            raise RuntimeError(SECRET)
        self.usage.record_once = fail
        result = self.send()
        self.assertEqual(result.data['state'], 'accepted')
        self.assertIn('usage_recording_unavailable', result.gaps)
        self.assertNotIn(SECRET, str(result.to_dict()))
        self.assertEqual(self.send().job_ref, result.job_ref)
        self.assertEqual(self.transport.count('send'), 1)

    def test_artifact_query_error_is_not_succeeded(self):
        result = self.send()
        self.transport.replies['https://synthetic.invalid/task'] = dict(state='succeeded')
        self.transport.replies['https://synthetic.invalid/artifacts'] = dict(gap='device_offline')
        result = self.actions.poll(result.job_ref)
        self.assertEqual(result.data['state'], 'running')
        self.assertIn('device_offline', result.gaps)

    def test_body_hash_matches_core_canonical_format(self):
        from assisthub_core.contracts import content_hash
        from adapters.workbuddy.actions import message_body_hash, ADAPTER_VERSION
        payload = dict(text='整理复制件', target='synthetic-assistant', workdir_ref='synthetic-test-dir',
                       adapter_version=ADAPTER_VERSION, expires_at=2000.0)
        self.assertEqual(message_body_hash(payload['text'], payload['target'], payload['workdir_ref'], 2000.0),
                         content_hash(payload))

    def test_usage_failure_recovered_after_restart_with_known_usage(self):
        from .fakes import UsageSink
        from adapters.workbuddy.actions import WorkBuddyActions
        good_sink = UsageSink()
        self.transport.replies['https://synthetic.invalid/send'] = dict(message_id='synthetic-message', usage={'units': 3})
        self.usage.record_once = lambda *args: (_ for _ in ()).throw(RuntimeError('synthetic sink unavailable'))
        result = self.send()
        restarted = WorkBuddyActions(approval_port=self.approvals, job_store=self.jobs, client=self.client,
                                    clock=self.clock, usage_sink=good_sink)
        restarted.poll(result.job_ref)
        restarted.poll(result.job_ref)
        self.assertEqual(len(good_sink.rows), 1)
        self.assertEqual(good_sink.rows[result.job_ref]['usage'], {'units': 3})
        self.assertTrue(self.jobs.get(result.job_ref).usage_recorded)

    def test_repeat_after_approval_expiry_returns_existing_receipt(self):
        result = self.send()
        self.clock.now = 3000.0
        repeated = self.send()
        self.assertEqual(repeated.job_ref, result.job_ref)
        self.assertEqual(repeated.data['state'], 'accepted')
        self.assertEqual(self.transport.count('send'), 1)
