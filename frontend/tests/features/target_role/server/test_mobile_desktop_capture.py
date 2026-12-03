"""Isolated receipt/history regressions; these never capture a host window."""
import base64
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from deploy.hermes.plugins.mimi_desktop_gui import _format_tool_response
from deploy.mimi_cli.native_gui_runtime import EnvironmentIdentity, GuiTargetBinding, NativeGuiRuntime
from deploy.mimi_cli.tests import test_mobile_desktop_target as desktop_tests
from server.app import Request
from server.features.target_role.desktop_capture import project_desktop_captures
from server.features.target_role.feature import ChatService
from server.features.target_role.hermes import HermesClient
from server.shared.transport import ApiError


class MobileDesktopCaptureTests(unittest.TestCase):
    call = desktop_tests.DesktopTargetTests.call
    select = desktop_tests.DesktopTargetTests.select

    def setUp(self):
        desktop_tests.DesktopTargetTests.setUp(self)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.runtime = NativeGuiRuntime(screenshot_dir=temporary.name)
        self.runtime.doctor = lambda **kwargs: {'ready': True}
        self.service.runtime = self.runtime
        self.select()
        self.request = Request('GET', '/', {}, {}, None, auth=deepcopy(self.auth))
        # A small explicit PNG test fixture, never a real screenshot claim.
        self.png = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a5V0AAAAASUVORK5CYII=')
        self.env_object = EnvironmentIdentity.from_mapping(self.env)
        self.capture = self.persist()
        self.native = {'session_id': 's', 'data': [
            {'id': 'u', 'role': 'user', 'content': 'Capture the authorized window'},
            {'id': 'a', 'role': 'assistant', 'content': None, 'tool_calls': [
                {'id': 'tool-1', 'type': 'function', 'function': {'name': 'desktop_gui', 'arguments': '{"action":"capture"}'}}]},
            {'id': 't', 'role': 'tool', 'tool_call_id': 'tool-1', 'content': _format_tool_response(self.capture)},
            {'id': 'answer', 'role': 'assistant', 'content': 'Done'},
        ]}

    def persist(self, sid='s', environment=None):
        env = environment or self.env_object
        binding = GuiTargetBinding(environment_id=env.environment_id, node_id=env.node_id,
            session_id=sid, pid=12, window_id=34, app='TextEdit')
        path, digest, size, width, height = self.runtime._persist_screenshot(
            png_b64=base64.b64encode(self.png).decode(), mime_type='image/png', binding=binding, env=env)
        return dict(ok=True, action='capture', artifact_id='guishot:' + digest[:16],
            screenshot_sha256=digest, screenshot_path=path, binding=binding.to_dict(),
            png_b64=base64.b64encode(self.png).decode(), image_mime_type='image/png')

    def project(self):
        return project_desktop_captures(self.app, self.request, 's', self.native)

    def assert_image(self, result):
        block = result['data'][2]['content'][1]
        self.assertEqual(block['type'], 'image_url')
        prefix, data = block['image_url']['url'].split(',', 1)
        self.assertEqual(prefix, 'data:image/png;base64')
        self.assertEqual(base64.b64decode(data, validate=True), self.png)
        self.assertNotIn('screenshot_path', json.dumps(result['data'][2]))
        self.assertEqual(result['data'][2]['tool_call_id'], 'tool-1')
        self.assertEqual(result['data'][-1], self.native['data'][-1])

    def assert_unavailable(self, result=None):
        result = result or self.project()
        content = result['data'][2]['content']
        self.assertEqual(len(content), 1)
        self.assertIn('unavailable', content[0]['text'])
        self.assertNotIn('data:image', json.dumps(content))
        self.assertNotIn('screenshot_path', json.dumps(content))

    def test_actual_tool_envelope_and_serialized_and_block_histories(self):
        original = deepcopy(self.native)
        for content in (_format_tool_response(self.capture), json.dumps(_format_tool_response(self.capture)),
                        _format_tool_response(self.capture)['content'],
                        json.dumps({k: v for k, v in self.capture.items() if k != 'png_b64'})):
            with self.subTest(shape=type(content).__name__):
                self.native['data'][2]['content'] = content
                self.assert_image(self.project())
        self.assertEqual(original['data'][2]['content'], _format_tool_response(self.capture))

    def test_persisted_native_screenshot_marker(self):
        summary = {k: v for k, v in self.capture.items() if k != 'png_b64'}
        self.native['data'][2]['content'] = json.dumps(summary) + '\n[screenshot]'
        self.assert_image(self.project())

    def test_single_native_tool_bridge_preserves_the_screenshot(self):
        call = self.native['data'][1]['tool_calls'][0]
        call['function'] = {'name': 'tool_call', 'arguments': json.dumps({'calls': [
            {'name': 'desktop_gui', 'arguments': {'action': 'capture'}}]})}
        self.native['data'][2]['tool_name'] = 'desktop_gui'
        self.assert_image(self.project())

    def test_history_entry_uses_real_hermes_client_and_preserves_identity(self):
        client = HermesClient('http://native.invalid')
        class Opener:
            def open(inner, request, timeout):
                self.assertEqual(request.full_url, 'http://native.invalid/api/sessions/s/messages')
                return io.BytesIO(json.dumps(self.native).encode())
        client.opener = Opener()
        service = ChatService({'hermes': client, 'authorize_session': lambda auth, sid: sid in self.auth['allowed_sessions']}, self.app)
        self.assert_image(service.history(self.request, 's'))
        self.auth['allowed_sessions'] = []
        with self.assertRaises(ApiError): service.history(self.request, 's')

    def test_current_owner_session_selection_policy_route_and_login_revocation(self):
        for change in ('owner', 'session', 'selection', 'policy', 'route', 'login'):
            with self.subTest(change=change):
                saved_auth, saved_policy, saved_route = deepcopy(self.auth), deepcopy(self.policy), deepcopy(self.route)
                if change == 'owner': self.request.auth['principal'] = 'another'
                if change == 'session': self.auth['allowed_sessions'] = []
                if change == 'selection': self.select(target=None)
                if change == 'policy': self.policy['gui'] = False
                if change == 'route': self.route['revision'] += 1
                if change == 'login': self.app.auth_provider = lambda req: None
                self.assert_unavailable()
                self.auth, self.policy, self.route = saved_auth, saved_policy, saved_route
                self.request.auth = deepcopy(self.auth)
                self.app.auth_provider = lambda req: deepcopy(self.auth)
                self.select()

    def test_receipt_session_and_environment_cannot_be_forged_by_message(self):
        self.persist(sid='another')
        self.assert_unavailable()
        self.persist(environment=EnvironmentIdentity.from_mapping(dict(self.env, environment_id='env:other')))
        self.assert_unavailable()
        self.persist()
        self.native['session_id'] = 'rotated-session'
        self.assert_unavailable()

    def test_model_path_url_and_inline_bytes_are_not_authority(self):
        self.native['data'][2]['content']['meta']['screenshot_path'] = '/private/never-read'
        self.native['data'][2]['content']['content'][1]['image_url']['url'] = 'https://never-fetch.invalid/image'
        self.assert_image(self.project())
        with patch.object(self.runtime, 'get_screenshot_artifact', return_value=None), patch('os.open') as opened:
            self.assert_unavailable()
            opened.assert_not_called()

    def test_requesting_remote_login_revoked_independently_of_selection(self):
        token, _ = self.app.remote_sessions.issue(principal='owner', profile='default', allowed_sessions=['s'], device_id='reader')
        headers = {'Authorization': 'Bearer ' + token}
        if self.app._extract_remote_token(headers) != token:
            headers = {'Cookie': 'ui26_remote_session=' + token}
        self.request.headers = headers
        self.assert_image(self.project())
        self.app.remote_sessions.revoke(principal='owner', device_id='reader')
        self.assert_unavailable()

    def test_narrow_grant_requires_exact_receipt_window(self):
        self.policy['window_grant'] = {'pid': 12, 'window_id': 34}
        self.select()
        self.assert_image(self.project())
        self.runtime._artifacts[self.capture['artifact_id']]['binding']['window_id'] = 35
        self.assert_unavailable()

    def test_mismatched_sha_missing_file_and_retired_runtime_denied(self):
        self.native['data'][2]['content']['meta']['screenshot_sha256'] = '0' * 64
        self.assert_unavailable()
        self.native['data'][2]['content'] = _format_tool_response(self.capture)
        Path(self.capture['screenshot_path']).unlink()
        self.assert_unavailable()
        self.persist()
        original_reader = self.runtime.get_screenshot_artifact
        def retire(artifact_id):
            result = original_reader(artifact_id)
            self.app.services.pop('desktop_target')
            return result
        with patch.object(self.runtime, 'get_screenshot_artifact', side_effect=retire):
            self.assert_unavailable()

    def test_corruption_symlink_oversize_and_revocation_during_read(self):
        path = Path(self.capture['screenshot_path'])
        path.write_bytes(b'corrupt')
        self.assert_unavailable()
        self.persist()
        copy = path.with_suffix('.other')
        copy.write_bytes(self.png)
        path.unlink()
        path.symlink_to(copy)
        self.assert_unavailable()
        path.unlink()
        self.persist()
        receipt = self.runtime._artifacts[self.capture['artifact_id']]
        receipt['bytes_len'] = 3 * 1024 * 1024
        with patch('os.open') as opened:
            self.assert_unavailable()
            opened.assert_not_called()
        receipt['bytes_len'] = len(self.png)
        original_reader = self.runtime.get_screenshot_artifact
        def revoke(artifact_id):
            result = original_reader(artifact_id)
            self.auth['allowed_sessions'] = []
            return result
        with patch.object(self.runtime, 'get_screenshot_artifact', side_effect=revoke):
            self.assert_unavailable()

    def test_other_tools_and_plain_messages_unchanged_and_total_bounded(self):
        self.native['data'][1]['tool_calls'][0]['function']['name'] = 'read_file'
        self.assertEqual(self.project(), self.native)
        self.native['data'][1]['tool_calls'][0]['function']['name'] = 'desktop_gui'
        with patch('server.features.target_role.desktop_capture.MAX_HISTORY_BYTES', 1):
            self.assert_unavailable()


if __name__ == '__main__':
    unittest.main()
