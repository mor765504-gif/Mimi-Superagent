import importlib
import importlib.util
import json
import unittest
from dataclasses import replace
import httpx
from .bailian_fakes import (FakeHTTP, FakeUsage, SYNTHETIC_KEY, binding_values,
                            secret_reader, task, reply, accepted)


class BailianTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('adapters.multimodal.providers.bailian'),
                             'M2 Bailian client is not implemented')
        self.api = importlib.import_module('adapters.multimodal.providers.bailian')
        self.binding = self.api.BailianBinding(**binding_values())
        self.usage = FakeUsage()
        self.http = FakeHTTP(reply({'choices': [], 'usage': {'input_tokens': 7}}))
        self.reader_calls = []
        def reader(ref):
            self.reader_calls.append(ref)
            return secret_reader(ref)
        self.client = self.api.BailianClient(self.binding, self.http.transport, reader, self.usage)
        self.addCleanup(self.client.close)

    def assert_blocked(self, binding=None, value=None, gap=None):
        with self.assertRaises(self.api.BailianError) as caught:
            self.client.request(value or task(), binding or self.binding)
        if gap:
            self.assertEqual(caught.exception.gap, gap)
        self.assertEqual(len(self.http.requests), 0)
        self.assertNotIn(SYNTHETIC_KEY, repr(caught.exception))

    def test_region_host_mismatch_blocks_before_secrets_and_send(self):
        binding = self.api.BailianBinding(**binding_values(
            openai_base_url='https://dashscope.aliyuncs.com/compatible-mode/v1'))
        client = self.api.BailianClient(binding, self.http.transport, secret_reader, self.usage)
        self.addCleanup(client.close)
        with self.assertRaises(self.api.BailianError) as caught:
            client.request(task(), binding)
        self.assertEqual(caught.exception.gap, 'region_endpoint_mismatch')
        self.assertEqual(len(self.http.requests), 0)
        self.assertEqual(self.usage.reservations, {})

    def test_dashscope_mismatch_blocks_even_sync_request(self):
        binding = self.api.BailianBinding(**binding_values(dashscope_base_url='https://dashscope.aliyuncs.com'))
        client = self.api.BailianClient(binding, self.http.transport, secret_reader, self.usage)
        self.addCleanup(client.close)
        with self.assertRaises(self.api.BailianError):
            client.request(task(), binding)
        self.assertEqual(len(self.http.requests), 0)

    def test_region_key_workspace_mismatch_never_sends(self):
        for field, bad in [('region', 'cn-beijing'), ('workspace_id', 'other'), ('provider', 'other')]:
            with self.subTest(field=field):
                credential = {**secret_reader('synthetic-credential'), field: bad}
                client = self.api.BailianClient(self.binding, self.http.transport, lambda ref: credential, self.usage)
                self.addCleanup(client.close)
                with self.assertRaises(self.api.BailianError) as caught:
                    client.request(task(), self.binding)
                self.assertEqual(caught.exception.gap, 'credential_binding_mismatch')
                self.assertEqual(len(self.http.requests), 0)

    def test_unscoped_key_is_not_assumed_to_match_region(self):
        client = self.api.BailianClient(self.binding, self.http.transport, lambda ref: SYNTHETIC_KEY, self.usage)
        self.addCleanup(client.close)
        with self.assertRaises(self.api.BailianError):
            client.request(task(), self.binding)
        self.assertEqual(len(self.http.requests), 0)

    def test_unknown_model_is_capability_gap_without_fallback(self):
        self.assert_blocked(value=task('unavailable-model'), gap='model_not_allowed')
        self.assertEqual(self.reader_calls, [])

    def test_data_denial_and_budget_denial_do_not_send(self):
        self.assert_blocked(value=task(data_category='private_audio'), gap='data_policy_denied')
        self.usage.allowed = False
        self.assert_blocked(gap='budget_unavailable')
        self.assertEqual(self.reader_calls, [])

    def test_binding_and_model_supplied_host_fields_rejected(self):
        self.assert_blocked(binding=replace(self.binding, budget_ref='other'), gap='host_binding_mismatch')
        for key in ('credential_ref', 'region', 'workspace_id', 'budget_ref', 'owner_ref'):
            self.assert_blocked(value=task(payload={'messages': [{'content': 'synthetic', key: 'injected'}]}),
                                gap='host_binding_in_payload')

    def test_sync_uses_fixed_endpoint_workspace_header_and_no_binding_payload(self):
        value = self.client.request(task(), self.binding)
        request = self.http.requests[0]
        self.assertEqual(str(request.url), self.binding.openai_base_url + '/chat/completions')
        self.assertEqual(request.headers['X-DashScope-WorkSpace'], self.binding.workspace_id)
        self.assertEqual(request.headers['Authorization'], 'Bearer ' + SYNTHETIC_KEY)
        payload = json.loads(request.content)
        self.assertEqual(payload['model'], 'qwen3-asr-flash')
        self.assertNotIn('budget_ref', payload)
        self.assertEqual(value['usage']['input_tokens'], 7)
        self.assertNotIn(SYNTHETIC_KEY, repr(self.client))
        self.assertNotIn(SYNTHETIC_KEY, repr(self.binding))

    def test_default_workspace_sync_omits_header_for_asr_and_vl(self):
        binding = replace(self.binding, workspace_id=None, region='cn-beijing',
            openai_base_url='https://dashscope.aliyuncs.com/compatible-mode/v1',
            dashscope_base_url='https://dashscope.aliyuncs.com')
        credential = {**secret_reader('synthetic-credential'),
                      'region': 'cn-beijing', 'workspace_id': None}
        client = self.api.BailianClient(binding, self.http.transport, lambda ref: credential, self.usage)
        self.addCleanup(client.close)
        for model in ('qwen3-asr-flash', 'qwen3-vl-flash'):
            with self.subTest(model=model):
                self.http.steps = [reply({'choices': [], 'usage': {'input_tokens': 7}})]
                value = client.request(task(model, attempt_id='attempt:' + model), binding)
                request = self.http.requests[-1]
                self.assertNotIn('X-DashScope-WorkSpace', request.headers)
                self.assertEqual(request.headers['Authorization'], 'Bearer ' + SYNTHETIC_KEY)
                self.assertEqual(str(request.url), binding.openai_base_url + '/chat/completions')
                payload = json.loads(request.content)
                self.assertEqual(payload['model'], model)
                self.assertNotIn('workspace_id', payload)
                self.assertEqual(value['usage']['input_tokens'], 7)
        self.assertEqual(len(self.http.requests), 2)
        self.assertEqual(len(self.usage.reservations), 2)

    def test_async_submit_and_poll_preserve_optional_workspace_header(self):
        for workspace in (None, 'synthetic-workspace'):
            with self.subTest(workspace=workspace):
                binding = replace(self.binding, workspace_id=workspace)
                credential = {**secret_reader('synthetic-credential'), 'workspace_id': workspace}
                http = FakeHTTP(accepted(), reply({'output': {'task_status': 'RUNNING'}}))
                usage = FakeUsage()
                client = self.api.BailianClient(binding, http.transport, lambda ref: credential, usage)
                self.addCleanup(client.close)
                value = client.submit(task('qwen3-asr-flash-filetrans',
                    payload={'input': {'file_urls': ['https://audio.example.org/synthetic.wav']}}), binding)
                client.poll(value['output']['task_id'], binding)
                self.assertEqual(len(http.requests), 2)
                submitted, polled = http.requests
                self.assertEqual(submitted.headers['X-DashScope-Async'], 'enable')
                self.assertNotIn('X-DashScope-Async', polled.headers)
                self.assertEqual(submitted.url.path, '/api/v1/services/audio/asr/transcription')
                self.assertEqual(polled.url.path, '/api/v1/tasks/synthetic-job')
                for request in http.requests:
                    self.assertEqual(request.headers['Authorization'], 'Bearer ' + SYNTHETIC_KEY)
                    if workspace is None:
                        self.assertNotIn('X-DashScope-WorkSpace', request.headers)
                    else:
                        self.assertEqual(request.headers['X-DashScope-WorkSpace'], workspace)
                self.assertEqual(len(usage.reservations), 1)

    def test_default_and_explicit_workspace_credentials_never_match(self):
        for workspace, credential_workspace in ((None, 'synthetic-workspace'),
                                                 ('synthetic-workspace', None)):
            with self.subTest(workspace=workspace):
                binding = replace(self.binding, workspace_id=workspace)
                credential = {**secret_reader('synthetic-credential'), 'workspace_id': credential_workspace}
                client = self.api.BailianClient(binding, self.http.transport, lambda ref: credential, self.usage)
                self.addCleanup(client.close)
                with self.assertRaises(self.api.BailianError) as caught:
                    client.request(task(), binding)
                self.assertEqual(caught.exception.gap, 'credential_binding_mismatch')
                self.assertEqual(caught.exception.status, 'needs_authorization')
                self.assertEqual(self.http.requests, [])

    def test_default_workspace_requires_explicit_none_in_scoped_credential(self):
        binding = replace(self.binding, workspace_id=None)
        credential = secret_reader('synthetic-credential')
        del credential['workspace_id']
        client = self.api.BailianClient(binding, self.http.transport, lambda ref: credential, self.usage)
        self.addCleanup(client.close)
        with self.assertRaises(self.api.BailianError) as caught:
            client.request(task(), binding)
        self.assertEqual(caught.exception.gap, 'credential_binding_mismatch')
        self.assertEqual(self.http.requests, [])

    def test_invalid_non_none_workspace_still_blocks_before_secret_or_budget(self):
        for workspace in ('', '   ', 0, False, []):
            with self.subTest(workspace=workspace):
                binding = replace(self.binding, workspace_id=workspace)
                client = self.api.BailianClient(binding, self.http.transport, self.client.secret_reader, self.usage)
                self.addCleanup(client.close)
                with self.assertRaises(self.api.BailianError) as caught:
                    client.request(task(), binding)
                self.assertEqual(caught.exception.gap, 'incomplete_host_binding')
                self.assertEqual(self.reader_calls, [])
                self.assertEqual(self.usage.reservations, {})
                self.assertEqual(self.http.requests, [])

    def test_filetrans_only_uses_dashscope_async(self):
        self.http.steps = [accepted()]
        value = self.client.submit(task('qwen3-asr-flash-filetrans',
            payload={'input': {'file_urls': ['https://audio.example.org/synthetic.wav']}}), self.binding)
        request = self.http.requests[0]
        self.assertEqual(request.url.path, '/api/v1/services/audio/asr/transcription')
        self.assertEqual(request.headers['X-DashScope-Async'], 'enable')
        self.assertEqual(value['output']['task_id'], 'synthetic-job')
        with self.assertRaises(self.api.BailianError):
            self.client.request(task('qwen3-asr-flash-filetrans'), self.binding)
        self.assertEqual(len(self.http.requests), 1)

    def test_poll_validates_host_and_task_id_no_model_charge_reservation(self):
        self.http.steps = [reply({'output': {'task_status': 'RUNNING'}})]
        self.client.poll('synthetic-job', self.binding)
        self.assertEqual(self.http.requests[0].url.path, '/api/v1/tasks/synthetic-job')
        self.assertEqual(self.usage.reservations, {})
        with self.assertRaises(self.api.BailianError):
            self.client.poll('../other', self.binding)
        self.assertEqual(len(self.http.requests), 1)

    def test_http_model_permission_gap_does_not_fallback(self):
        self.http.steps = [reply({'message': SYNTHETIC_KEY}, 403)]
        with self.assertRaises(self.api.BailianError) as caught:
            self.client.request(task(), self.binding)
        self.assertEqual(caught.exception.status, 'unavailable')
        self.assertEqual(caught.exception.gap, 'model_permission_denied')
        self.assertNotIn(SYNTHETIC_KEY, str(caught.exception))
        self.assertEqual(len(self.http.requests), 1)

    def test_response_and_transport_errors_do_not_leak_key(self):
        self.http.steps = [reply({'echo': SYNTHETIC_KEY, 'nested': {'value': 'Bearer ' + SYNTHETIC_KEY}})]
        value = self.client.request(task(), self.binding)
        self.assertNotIn(SYNTHETIC_KEY, str(value))
        self.http.steps = [httpx.ReadTimeout(SYNTHETIC_KEY)]
        with self.assertRaises(self.api.BailianError) as caught:
            self.client.request(task(), self.binding)
        self.assertNotIn(SYNTHETIC_KEY, repr(caught.exception))
        self.assertIsNone(caught.exception.__cause__)
        self.assertIsNone(caught.exception.__context__)

    def test_download_never_sends_key_and_validates_size_mime_and_json(self):
        self.http.steps = [reply({'transcripts': [{'text': 'synthetic'}]})]
        content = self.client.fetch_result('https://results.example.org/result.json', self.binding)
        self.assertIsInstance(content, bytes)
        self.assertNotIn('Authorization', self.http.requests[0].headers)
        self.assertEqual(self.reader_calls, [])
        for response, gap in [((200, b'x' * 8, {'content-type': 'application/json'}), 'result_too_large'),
                              ((200, b'<html>login</html>', {'content-type': 'text/html'}), 'result_mime_mismatch'),
                              ((200, b'bad json', {'content-type': 'application/json'}), 'result_content_invalid')]:
            self.http.steps = [response]
            with self.assertRaises(self.api.BailianError) as caught:
                self.client.fetch_result('https://results.example.org/result.json', self.binding, max_bytes=7 if gap == 'result_too_large' else 1000)
            self.assertEqual(caught.exception.gap, gap)

    def test_result_redirect_expiry_private_url_rejected_without_credentials(self):
        for status in (302, 403, 404, 410):
            self.http.steps = [(status, b'', {'location': 'http://127.0.0.1/private'})]
            with self.assertRaises(self.api.BailianError):
                self.client.fetch_result('https://results.example.org/result.json', self.binding)
        count = len(self.http.requests)
        with self.assertRaises(self.api.BailianError):
            self.client.fetch_result('http://127.0.0.1/private', self.binding)
        self.assertEqual(len(self.http.requests), count)
        self.assertTrue(all('Authorization' not in request.headers for request in self.http.requests))

    def test_host_binding_comparison_rejects_injected_nested_identity_fields(self):
        for key in ('owner', 'account_ref', 'region', 'credential_ref', 'DASHSCOPE_API_KEY'):
            self.assert_blocked(value=task(payload={'messages': [{'role': 'user', 'content': {key: 'synthetic'}}]}),
                                gap='host_binding_in_payload')

    def test_json_nonfinite_provider_data_is_unknown_and_results_not_archived(self):
        self.http.steps = [(200, b'{"usage":{"audio_seconds":NaN}}', {'content-type': 'application/json'})]
        with self.assertRaises(self.api.BailianError) as caught:
            self.client.request(task(), self.binding)
        self.assertEqual(caught.exception.status, 'unknown')
        self.http.steps = [(200, b'{"transcripts":[{"text":"synthetic","x":Infinity}]}', {'content-type': 'application/json'})]
        with self.assertRaises(self.api.BailianError) as caught:
            self.client.fetch_result('https://results.example.org/synthetic.json', self.binding)
        self.assertEqual(caught.exception.gap, 'result_content_invalid')

    def test_http_status_200_model_denial_error_body_is_not_success(self):
        self.http.steps = [reply({'code': 'ModelNotFound', 'message': 'synthetic unavailable model'})]
        with self.assertRaises(self.api.BailianError) as caught:
            self.client.submit(task('qwen3-asr-flash-filetrans', payload={'input': {'file_urls': ['https://audio.example.org/synthetic.wav']}}), self.binding)
        self.assertEqual(caught.exception.status, 'unavailable')
        self.assertEqual(caught.exception.gap, 'model_permission_denied')
        self.assertEqual(len(self.http.requests), 1)

    def test_signed_result_url_is_not_emitted_by_httpx_request_logging(self):
        import logging
        records = []
        class Capture(logging.Handler):
            def emit(self, record):
                records.append(record.getMessage())
        logger = logging.getLogger('httpx')
        previous = logger.level
        handler = Capture()
        logger.setLevel(logging.INFO)
        logger.addHandler(handler)
        self.addCleanup(logger.setLevel, previous)
        self.addCleanup(logger.removeHandler, handler)
        self.http.steps = [reply({'transcripts': [{'text': 'synthetic'}]})]
        self.client.fetch_result('https://results.example.org/result.json?synthetic-signature=private', self.binding)
        self.assertFalse(any('synthetic-signature' in record for record in records), records)
