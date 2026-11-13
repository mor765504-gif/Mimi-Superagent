"""Bounded callable regressions for F08–F11 using synthetic transport seams."""
import io
import os
import subprocess
import unittest
import urllib.error
from types import SimpleNamespace
from unittest.mock import patch

from adapters.github_invite import contracts, inviter


def response(status, body):
    result = unittest.mock.MagicMock()
    result.__enter__.return_value = result
    result.status = status
    result.length = len(body)
    result.read.return_value = body
    return result


def cli_response(status, body='{}', returncode=0):
    return SimpleNamespace(
        stdout=f'HTTP/2.0 {status} Result\r\nContent-Type: application/json\r\n\r\n{body}',
        stderr='', returncode=returncode,
    )


class TransportContract(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {'GITHUB_TOKEN': 'cli-fixture'}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.http = patch.object(inviter.urllib.request, 'urlopen').start()
        self.cli = patch.object(inviter.subprocess, 'run').start()
        self.addCleanup(patch.stopall)

    def test_F08_tokenless_selects_existing_cli_before_lookup(self):
        self.cli.side_effect = [cli_response(200, '{"id": 7}'), cli_response(201)]
        receipt = inviter.invite_github_user('alice')
        self.assertEqual(receipt.status, 'INVITED')
        self.http.assert_not_called()
        self.assertEqual(self.cli.call_count, 2)
        lookup, send = self.cli.call_args_list
        self.assertEqual(lookup.args[0], [
            'gh', 'api', 'users/alice', '--hostname', 'github.com', '--include', '-X', 'GET',
        ])
        self.assertEqual(send.kwargs['input'], '{"invitee_id": 7, "role": "direct_member"}')
        self.assertIn('--input', send.args[0])
        self.assertEqual(send.kwargs['env']['GH_PROMPT_DISABLED'], '1')

    def test_explicit_token_has_priority_and_never_switches(self):
        os.environ.update(GITHUB_ORG_TOKEN='org-fixture', GH_TOKEN='gh-fixture')
        self.http.side_effect = [response(200, b'{"id":7}'), TimeoutError('applied then lost')]
        receipt = inviter.invite_github_user('alice', token='explicit-fixture')
        self.assertEqual(receipt.status, 'UNKNOWN')
        self.assertEqual(self.http.call_count, 2)
        for call in self.http.call_args_list:
            self.assertEqual(call.args[0].get_header('Authorization'), 'Bearer explicit-fixture')
        self.cli.assert_not_called()

    def test_empty_explicit_token_cannot_select_another_account(self):
        os.environ['GH_TOKEN'] = 'env-fixture'
        receipt = inviter.invite_github_user('alice', token='')
        self.assertEqual(receipt.status, 'FAILED')
        self.http.assert_not_called()
        self.cli.assert_not_called()

    def test_environment_token_precedence_is_preserved(self):
        for env, expected in [
            ({'GITHUB_ORG_TOKEN': 'org-fixture', 'GH_TOKEN': 'gh-fixture'}, 'org-fixture'),
            ({'GH_TOKEN': 'gh-fixture'}, 'gh-fixture'),
        ]:
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True):
                self.http.return_value = response(200, b'{"id":7}')
                inviter._call_github_api('users/alice')
                self.assertEqual(self.http.call_args.args[0].get_header('Authorization'), f'Bearer {expected}')
        self.cli.assert_not_called()

    def test_http_selection_pins_environment_token_through_post(self):
        os.environ['GITHUB_ORG_TOKEN'] = 'original-fixture'

        def http_call(request, **kwargs):
            self.assertEqual(request.get_header('Authorization'), 'Bearer original-fixture')
            os.environ['GITHUB_ORG_TOKEN'] = 'changed-fixture'
            return response(200, b'{"id":7}')

        self.http.side_effect = http_call
        self.assertEqual(inviter.invite_github_user('alice').status, 'INVITED')
        self.cli.assert_not_called()

    def test_github_token_pins_actual_auth_through_environment_changes(self):
        os.environ.update(GITHUB_TOKEN='initial-fixture', GH_HOST='enterprise.invalid')

        def cli_call(command, **kwargs):
            self.assertTrue(kwargs['env'].get('GH_TOKEN') == 'initial-fixture')
            self.assertNotIn('GH_HOST', kwargs['env'])
            self.assertEqual(command[1], 'api')
            os.environ.update(GH_TOKEN='appeared-fixture', GITHUB_TOKEN='changed-fixture')
            return cli_response(200, '{"id":7}')

        self.cli.side_effect = cli_call
        self.assertEqual(inviter.invite_github_user('alice').status, 'INVITED')
        self.assertEqual(self.cli.call_count, 2)
        self.http.assert_not_called()

    def test_stored_cli_credential_resolved_once_and_pinned(self):
        os.environ.clear()
        auth_reads = []
        api_auth = []

        def cli_call(command, **kwargs):
            if command[1:3] == ['auth', 'token']:
                auth_reads.append(command)
                return SimpleNamespace(returncode=0, stdout='stored-fixture\n', stderr='')
            api_auth.append(kwargs['env'].get('GH_TOKEN'))
            os.environ.update(GH_TOKEN='changed-fixture', GH_CONFIG_DIR='/different-fixture')
            return cli_response(200, '{"id":7}')

        self.cli.side_effect = cli_call
        self.assertEqual(inviter.invite_github_user('alice').status, 'INVITED')
        self.assertEqual(auth_reads, [['gh', 'auth', 'token', '--hostname', 'github.com']])
        self.assertTrue(api_auth == ['stored-fixture', 'stored-fixture'])
        self.assertEqual(self.cli.call_count, 3)
        self.http.assert_not_called()

    def test_unresolved_stored_auth_stops_before_api_without_fallback(self):
        for result in (
            SimpleNamespace(returncode=1, stdout='', stderr='no credentials'),
            SimpleNamespace(returncode=0, stdout='', stderr=''),
            subprocess.TimeoutExpired('gh', 10), FileNotFoundError('missing fixture'),
        ):
            with self.subTest(kind=type(result).__name__):
                os.environ.clear()
                self.cli.reset_mock()
                self.cli.side_effect = [result]
                self.assertEqual(inviter.invite_github_user('alice').status, 'FAILED')
                self.assertEqual(self.cli.call_count, 1)
                self.assertEqual(self.cli.call_args.args[0][1:3], ['auth', 'token'])
                self.http.assert_not_called()

    def test_applicable_auth_precedence_uses_same_credential_for_both_calls(self):
        for env, explicit, expected, transport in (
            ({'GITHUB_ORG_TOKEN':'org', 'GH_TOKEN':'gh', 'GITHUB_TOKEN':'github'}, 'arg', 'arg', 'http'),
            ({'GITHUB_ORG_TOKEN':'org', 'GH_TOKEN':'gh', 'GITHUB_TOKEN':'github'}, None, 'org', 'http'),
            ({'GH_TOKEN':'gh', 'GITHUB_TOKEN':'github'}, None, 'gh', 'http'),
            ({'GH_TOKEN':'', 'GITHUB_TOKEN':'github'}, None, 'github', 'gh'),
        ):
            with self.subTest(transport=transport), patch.dict(os.environ, env, clear=True):
                self.cli.reset_mock()
                self.http.reset_mock()
                self.http.side_effect = [response(200, b'{"id":7}'), response(201, b'{}')]
                self.cli.side_effect = [cli_response(200, '{"id":7}'), cli_response(201)]
                self.assertEqual(inviter.invite_github_user('alice', token=explicit).status, 'INVITED')
                if transport == 'http':
                    self.cli.assert_not_called()
                    self.assertEqual(self.http.call_count, 2)
                    for call in self.http.call_args_list:
                        self.assertTrue(call.args[0].get_header('Authorization') == 'Bearer ' + expected)
                else:
                    self.http.assert_not_called()
                    self.assertEqual(self.cli.call_count, 2)
                    for call in self.cli.call_args_list:
                        self.assertTrue(call.kwargs['env'].get('GH_TOKEN') == expected)

    def test_credential_not_echoed_in_receipts_or_output(self):
        import contextlib
        import json
        secret = 'private-synthetic-fixture'
        output = io.StringIO()
        for transport in ('http', 'gh'):
            for kind in ('exception', 'rejection', 'server_error'):
                with self.subTest(transport=transport, kind=kind), contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                    os.environ['GITHUB_TOKEN'] = secret
                    body = json.dumps({'message':secret, 'errors':[{'message':secret}]})
                    if transport == 'http':
                        result = {
                            'exception': TimeoutError(secret),
                            'rejection': urllib.error.HTTPError('fixture', 422, 'reject', {}, io.BytesIO(body.encode())),
                            'server_error': response(503, body.encode()),
                        }[kind]
                        self.http.side_effect = [response(200, b'{"id":7}'), result]
                    else:
                        result = {
                            'exception': RuntimeError(secret),
                            'rejection': cli_response(422, body, 1),
                            'server_error': cli_response(503, body, 1),
                        }[kind]
                        self.cli.side_effect = [cli_response(200, '{"id":7}'), result]
                    receipt = inviter.invite_github_user('alice', token=secret if transport == 'http' else None)
                    self.assertTrue(secret not in repr(receipt))
                    self.assertTrue(secret not in receipt.to_lark_markdown())
        self.assertTrue(secret not in output.getvalue())

    def test_F09_http_unknown_send_is_not_failed_or_retried(self):
        for lost_response in (
            TimeoutError('applied then timeout'), OSError('connection lost'),
        ):
            with self.subTest(error=type(lost_response).__name__):
                self.http.reset_mock()
                self.http.side_effect = [response(200, b'{"id":7}'), lost_response]
                receipt = inviter.invite_github_user('alice', token='fixture')
                self.assertEqual(receipt.status, 'UNKNOWN')
                self.assertEqual(self.http.call_count, 2)
                self.cli.assert_not_called()
                markdown = receipt.to_lark_markdown()
                self.assertIn('结果待核实', markdown)
                self.assertNotIn('邀请失败', markdown)

    def test_http_unreadable_success_and_server_error_are_unknown(self):
        for result in (
            response(201, b'not-json'), response(201, b'[]'),
            response(202, b'{}'), response(204, b''), response(302, b'{}'),
            urllib.error.HTTPError('https://api.github.com/test', 408, 'timeout', {}, io.BytesIO(b'{}')),
            urllib.error.HTTPError('https://api.github.com/test', 503, 'unavailable', {}, io.BytesIO(b'{}')),
        ):
            with self.subTest(result=type(result).__name__):
                self.http.side_effect = [response(200, b'{"id":7}'), result]
                self.assertEqual(inviter.invite_github_user('alice', token='fixture').status, 'UNKNOWN')
                self.cli.assert_not_called()

    def test_cli_unknown_send_is_not_failed_or_retried(self):
        for result in (
            subprocess.TimeoutExpired('gh', 10),
            SimpleNamespace(stdout='', stderr='connection reset', returncode=1),
            cli_response(201, 'not-json'), cli_response(503, '{}', 1),
            cli_response(202), cli_response(408, '{}', 1),
        ):
            with self.subTest(result=type(result).__name__):
                self.cli.reset_mock()
                self.cli.side_effect = [cli_response(200, '{"id":7}'), result]
                self.assertEqual(inviter.invite_github_user('alice').status, 'UNKNOWN')
                self.assertEqual(self.cli.call_count, 2)
                self.http.assert_not_called()

    def test_lookup_error_does_not_send(self):
        self.cli.side_effect = subprocess.TimeoutExpired('gh', 10)
        self.assertEqual(inviter.invite_github_user('alice').status, 'FAILED')
        self.assertEqual(self.cli.call_count, 1)
        self.http.assert_not_called()

    def test_cli_unavailable_does_not_use_http(self):
        self.cli.side_effect = FileNotFoundError('synthetic gh missing')
        self.assertEqual(inviter.invite_github_user('alice').status, 'FAILED')
        self.http.assert_not_called()

    def test_http_definite_rejections_preserve_public_status(self):
        for code, expected in ((401, 'SCOPE_REQUIRED'), (403, 'SCOPE_REQUIRED'), (422, 'FAILED'), (404, 'FAILED')):
            with self.subTest(code=code):
                error = urllib.error.HTTPError('https://api.github.com/test', code, 'rejected', {}, io.BytesIO(b'{"message":"rejected"}'))
                self.http.side_effect = [response(200, b'{"id":7}'), error]
                self.assertEqual(inviter.invite_github_user('alice', token='fixture').status, expected)
                self.cli.assert_not_called()

    def test_cli_definite_rejections_preserve_public_status(self):
        for code, body, expected in (
            (401, '{}', 'SCOPE_REQUIRED'), (403, '{}', 'SCOPE_REQUIRED'),
            (422, '{"message":"already invited"}', 'ALREADY_MEMBER'),
            (422, '{"message":"rejected"}', 'FAILED'),
        ):
            with self.subTest(code=code, body=body):
                self.cli.side_effect = [cli_response(200, '{"id":7}'), cli_response(code, body, 1)]
                self.assertEqual(inviter.invite_github_user('alice').status, expected)
                self.http.assert_not_called()

    def test_F11_every_custom_org_receipt_matches_selected_endpoint(self):
        for status, data in (
            (201, {}), (422, {'message': 'already invited'}), (403, {}),
            (422, {'message': 'invalid'}), (500, {'outcome': 'unknown'}),
        ):
            with self.subTest(status=status, data=data), patch.object(
                inviter, '_call_github_api', side_effect=[(200, {'id':7}), (status, data)],
            ) as api:
                receipt = inviter.invite_github_user('alice', org='chosen', token='fixture')
                self.assertEqual(receipt.org, 'chosen')
                self.assertEqual(receipt.accept_url, 'https://github.com/orgs/chosen/invitation')
                self.assertEqual(api.call_args.args[0], 'orgs/chosen/invitations')
        with patch.object(inviter, '_call_github_api', return_value=(404, {})):
            self.assertEqual(inviter.invite_github_user('alice', org='chosen').accept_url,
                             'https://github.com/orgs/chosen/invitation')


class ProfileContract(unittest.TestCase):
    def test_F10_exact_host_and_whole_token(self):
        for text in (
            'https://evilgithub.com/alice', 'https://github.com.evil.example/alice',
            'https://evil.example/github.com/alice', 'https://github.com@evil.example/alice',
            'https://evil.example/?x=github.com/alice', 'alice@github.com/bob',
            'https://evil.example/?x=https://github.com/alice', 'evilgithub.com/alice',
            'https://user@github.com/alice', 'https://github.com:broken/alice',
            'https://github.com/alice/repo', 'https://github.com/alice--bob',
            'https://github.com/' + 'a' * 40,
        ):
            with self.subTest(text=text):
                self.assertIsNone(contracts.extract_github_username(text))

    def test_accepted_profiles_and_reserved_paths(self):
        for text in (
            '主页：https://github.com/alice', '<https://github.com/alice>',
            'github.com/alice', 'https://www.github.com/alice/',
            'http://GITHUB.COM/alice?tab=repositories', '链接 (https://github.com/alice).',
            'https://evilgithub.com/bob https://github.com/alice',
        ):
            with self.subTest(text=text):
                self.assertEqual(contracts.extract_github_username(text), 'alice')
        for value in (None, 42, '', 'https://github.com/settings', 'https://github.com/PRICING'):
            self.assertIsNone(contracts.extract_github_username(value))
