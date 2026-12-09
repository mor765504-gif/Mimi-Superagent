"""Synthetic U5 sender acceptance; every external operation uses a fake."""
import copy
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

if importlib.util.find_spec('deploy.hermes.u5_evidence_samples'):
    from deploy.hermes import u5_evidence_samples as samples
else:
    samples = None
from adapters.capability_contracts import CapabilityResult, EvidencePack


CHAT = 'oc_synthetic_acceptance_private_identifier'
ENV = {'FEISHU_APP_ID': 'synthetic-app', 'FEISHU_APP_SECRET': 'synthetic-secret',
       'FEISHU_DOMAIN': 'lark'}


class FakeLark:
    def __init__(self):
        self.calls = []
        self.group = {'name': '秘秘 UI 验收', 'chat_type': 'private', 'chat_mode': 'group',
                      'user_count': '1', 'bot_count': '1'}
        self.messages = {}
        self.readback = 'delivered'
        self.send_error = False
        self.group_error = False
        self.upload = None

    def request(self, method, path, *, token=None, json_body=None, file=None):
        self.calls.append((method, path, copy.deepcopy(json_body), file))
        if path == '/auth/v3/tenant_access_token/internal':
            return {'code': 0, 'tenant_access_token': 'synthetic-token'}
        if path.startswith('/im/v1/chats/'):
            if self.group_error:
                raise RuntimeError(CHAT + ENV['FEISHU_APP_SECRET'])
            return {'code': 0, 'data': self.group}
        if method == 'POST' and path == '/im/v1/files':
            self.upload = file
            return {'code': 0, 'data': {'file_key': 'synthetic-file-key'}}
        if method == 'POST' and path.startswith('/im/v1/messages'):
            mid = 'om_synthetic_message_%06d' % (len(self.messages) + 1)
            self.messages[mid] = dict(message_id=mid, chat_id=json_body['receive_id'],
                msg_type=json_body['msg_type'], body={'content': json_body['content']})
            if self.send_error:
                raise TimeoutError(CHAT + ENV['FEISHU_APP_SECRET'])
            return {'code': 0, 'data': {'message_id': mid}}
        if method == 'GET' and '/resources/' in path:
            return b'wrong-file' if self.readback == 'wrong_bytes' else self.upload[0]
        if method == 'GET' and path.startswith('/im/v1/messages/'):
            if self.readback == 'error':
                raise OSError(CHAT + ENV['FEISHU_APP_SECRET'])
            if self.readback == 'unknown':
                return {'code': 0, 'data': {'items': []}}
            item = copy.deepcopy(self.messages[path.rsplit('/', 1)[1]])
            if self.readback == 'wrong_chat': item['chat_id'] = 'other-chat'
            if self.readback == 'wrong_mid': item['message_id'] = 'other-message'
            if self.readback == 'wrong_type': item['msg_type'] = 'text'
            if self.readback == 'deleted': item['deleted'] = True
            if self.readback == 'empty_body': item['body'] = {'content': ''}
            if self.readback == 'api_error': return {'code': 999, 'data': {'items': [item]}}
            if self.readback in ('rewritten_file_key', 'wrong_bytes'):
                item['body']['content'] = json.dumps({'file_key': 'readback-file-key'})
            # Lark GET projects interactive content; it need not equal input JSON.
            if item['msg_type'] == 'interactive' and self.readback != 'empty_body':
                item['body']['content'] = json.dumps({'title': '合成证据', 'elements': []})
            return {'code': 0, 'data': {'items': [item]}}
        raise AssertionError('unexpected fake endpoint')

    def sends(self):
        return [call for call in self.calls if call[0] == 'POST' and
                call[1].startswith('/im/v1/messages')]


class SenderTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(samples, 'U5 sender implementation missing')
        self.tmp = tempfile.TemporaryDirectory(dir='/private/tmp')
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name)
        self.fake = FakeLark()

    def run_cli(self, names=(), *, dry=False, chat=CHAT, env=None, argv=None):
        out, err = io.StringIO(), io.StringIO()
        args = ['--chat-id-stdin'] + (['--dry-run'] if dry else [])
        if names: args += ['--only', *names]
        code = samples.main(args if argv is None else argv, stdin=io.StringIO(chat + '\n'),
            stdout=out, stderr=err, environ=ENV if env is None else env,
            transport=self.fake, state_dir=self.state)
        text = out.getvalue() + err.getvalue()
        self.assertNotIn(CHAT, text)
        self.assertNotIn(ENV['FEISHU_APP_SECRET'], text)
        self.assertNotIn(ENV['FEISHU_APP_ID'], text)
        for line in out.getvalue().splitlines(): self.assertEqual(len(line.split()), 3)
        return code, out.getvalue(), err.getvalue()

    def test_chat_id_stdin_only_and_output_suffix_only(self):
        code, out, _ = self.run_cli(['evidence_ok'])
        self.assertEqual(code, 0)
        self.assertEqual(out, 'evidence_ok delivered 000001\n')
        self.assertEqual(self.fake.sends()[0][2]['receive_id'], CHAT)
        self.assertNotIn('om_synthetic_message_', out)
        group = next(i for i, c in enumerate(self.fake.calls) if '/chats/' in c[1])
        send = next(i for i, c in enumerate(self.fake.calls) if c in self.fake.sends())
        self.assertLess(group, send)

    def test_chat_id_in_argv_rejected_without_echo(self):
        code, _, _ = self.run_cli(argv=['--chat-id-stdin', CHAT])
        self.assertNotEqual(code, 0)
        self.assertEqual(self.fake.calls, [])

    def test_invalid_sample_in_argv_rejected_without_echo(self):
        code, _, _ = self.run_cli(argv=['--chat-id-stdin', '--only', CHAT])
        self.assertNotEqual(code, 0)
        self.assertEqual(self.fake.calls, [])

    def test_missing_stdin_flag_rejected(self):
        self.assertNotEqual(self.run_cli(argv=[])[0], 0)
        self.assertEqual(self.fake.calls, [])

    def test_invalid_stdin_rejected_before_api(self):
        for chat in ('', ' ', 'bad\x00chat', 'a' * 513):
            with self.subTest(chat_length=len(chat)):
                self.assertNotEqual(self.run_cli(chat=chat)[0], 0)
                self.assertEqual(self.fake.calls, [])

    def test_stdin_reads_one_line_without_waiting_for_eof(self):
        class SingleLine(io.StringIO):
            def read(self, *args):
                raise AssertionError('must not wait for a second line or EOF')
        self.assertEqual(samples.read_chat_id(SingleLine(CHAT + '\n')), CHAT)

    def test_group_mismatch_never_sends_or_uploads(self):
        for field, value in (('name', 'other'), ('chat_mode', 'p2p'),
                             ('user_count', '2'), ('bot_count', '0'),
                             ('user_count', None), ('bot_count', True)):
            with self.subTest(field=field, value=value):
                self.fake = FakeLark(); self.fake.group[field] = value
                self.assertNotEqual(self.run_cli()[0], 0)
                self.assertEqual(self.fake.sends(), [])
                self.assertIsNone(self.fake.upload)

    def test_private_and_public_group_modes_pass_preflight(self):
        for chat_type in ('private', 'public'):
            for count in ('1', 1):
                with self.subTest(chat_type=chat_type, count=count):
                    self.fake = FakeLark()
                    self.fake.group.update(chat_type=chat_type, user_count=count, bot_count=count)
                    sender = samples.SampleSender(chat=CHAT, environ=ENV,
                        transport=self.fake, state_dir=self.state)
                    sender.check_group()
                    self.assertTrue(sender.checked)
                    self.assertEqual(self.fake.sends(), [])
                    self.assertIsNone(self.fake.upload)

    def test_non_group_or_missing_mode_aborts_without_sending_or_uploading(self):
        for mode in ('p2p', 'topic', 'other', '', None):
            for chat_type in ('private', 'public', 'group'):
                with self.subTest(mode=mode, chat_type=chat_type):
                    self.fake = FakeLark()
                    self.fake.group['chat_type'] = chat_type
                    if mode is None:
                        self.fake.group.pop('chat_mode')
                    else:
                        self.fake.group['chat_mode'] = mode
                    code, out, _ = self.run_cli()
                    self.assertEqual(code, 1)
                    self.assertEqual(out, 'preflight failed -\n')
                    self.assertEqual(self.fake.sends(), [])
                    self.assertIsNone(self.fake.upload)
                    self.assertEqual(list(self.state.iterdir()), [])

    def test_group_error_is_redacted_and_never_sends(self):
        self.fake.group_error = True
        self.assertNotEqual(self.run_cli()[0], 0)
        self.assertEqual(self.fake.sends(), [])

    def test_domain_and_credentials_required_before_api(self):
        for field in ENV:
            with self.subTest(field=field):
                env = dict(ENV); env.pop(field)
                self.assertNotEqual(self.run_cli(env=env)[0], 0)
                self.assertEqual(self.fake.calls, [])
        self.assertNotEqual(self.run_cli(env=dict(ENV, FEISHU_DOMAIN='feishu'))[0], 0)

    def test_dry_run_all_samples_no_auth_api_or_state(self):
        with patch.object(samples, 'LarkTransport', side_effect=AssertionError('network')):
            code, out, _ = self.run_cli(dry=True, env={})
        self.assertEqual(code, 0)
        self.assertEqual([line.split()[0] for line in out.splitlines()], list(samples.SAMPLE_NAMES))
        self.assertTrue(all(line.endswith('validated -') for line in out.splitlines()))
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(list(self.state.iterdir()), [])

    def test_only_multiple_samples_preserves_requested_order_without_duplicates(self):
        code, out, _ = self.run_cli(['evidence_partial', 'evidence_ok', 'evidence_ok'])
        self.assertEqual(code, 0)
        self.assertEqual([line.split()[0] for line in out.splitlines()],
                         ['evidence_partial', 'evidence_ok'])
        self.assertEqual(len(self.fake.sends()), 2)

    def test_all_samples_send_and_readback(self):
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0)
        self.assertEqual(len(self.fake.sends()), 6) # The large table also sends one CSV file.
        self.assertTrue(all(' delivered ' in line for line in out.splitlines()))
        self.assertEqual(sum(c[0] == 'GET' and '/messages/' in c[1] for c in self.fake.calls), 6)

    def test_readback_unknown_stops_first_failure_no_resend(self):
        self.fake.readback = 'unknown'
        code, out, _ = self.run_cli()
        self.assertNotEqual(code, 0)
        self.assertEqual(out, 'evidence_ok unknown 000001\n')
        self.assertEqual(len(self.fake.sends()), 1)
        self.run_cli()
        self.assertEqual(len(self.fake.sends()), 1)

    def test_card_readback_requires_identity_type_body_and_live_message(self):
        for mode in ('error', 'wrong_chat', 'wrong_mid', 'wrong_type', 'deleted',
                     'empty_body', 'api_error'):
            with self.subTest(mode=mode):
                self.fake = FakeLark(); self.fake.readback = mode
                # Independent synthetic journal for each case.
                self.state = Path(self.tmp.name) / mode
                code, out, _ = self.run_cli(['evidence_ok', 'evidence_partial'])
                self.assertNotEqual(code, 0)
                self.assertEqual(out, 'evidence_ok unknown 000001\n')
                self.assertEqual(len(self.fake.sends()), 1)

    def test_ambiguous_card_send_no_blind_resend_even_after_restart(self):
        self.fake.send_error = True
        code, out, _ = self.run_cli()
        self.assertNotEqual(code, 0)
        self.assertEqual(out, 'evidence_ok unknown -\n')
        self.run_cli()
        self.assertEqual(len(self.fake.sends()), 1)

    def test_unknown_card_can_recover_by_readback_without_resend(self):
        self.fake.readback = 'unknown'; self.run_cli(['evidence_ok'])
        self.fake.readback = 'delivered'
        self.assertEqual(self.run_cli(['evidence_ok'])[1], 'evidence_ok delivered 000001\n')
        self.assertEqual(len(self.fake.sends()), 1)

    def test_previously_delivered_card_revalidated_not_resent(self):
        self.run_cli(['evidence_ok'])
        self.fake.readback = 'unknown'
        code, out, _ = self.run_cli(['evidence_ok'])
        self.assertNotEqual(code, 0)
        self.assertEqual(out, 'evidence_ok unknown 000001\n')
        self.assertEqual(len(self.fake.sends()), 1)

    def test_changed_card_cannot_reuse_prior_delivery_claim(self):
        self.run_cli(['evidence_ok'])
        card = samples.render_sample('evidence_ok')
        card['config']['summary']['content'] = '合成修订版'
        with patch.object(samples, 'render_sample', return_value=card):
            code, out, _ = self.run_cli(['evidence_ok'])
        self.assertNotEqual(code, 0)
        self.assertIn(' unknown ', out)
        self.assertEqual(len(self.fake.sends()), 1)

    def test_sender_cannot_bypass_group_preflight(self):
        sender = samples.SampleSender(chat=CHAT, environ=ENV,
            transport=self.fake, state_dir=self.state)
        with self.assertRaises(ValueError):
            sender.send_card('evidence_ok', samples.render_sample('evidence_ok'))
        with self.assertRaises(ValueError): sender.send_original(samples.synthetic_pdf())
        self.assertEqual(self.fake.calls, [])

    def test_auth_failure_and_malformed_group_fail_closed(self):
        for reply in ({'code': 999}, {'code': 0, 'tenant_access_token': ''}, None):
            with self.subTest(reply=reply):
                with patch.object(self.fake, 'request', return_value=reply):
                    self.assertNotEqual(self.run_cli()[0], 0)
                self.assertEqual(self.fake.sends(), [])
        self.fake.group = None
        self.assertNotEqual(self.run_cli()[0], 0)
        self.assertEqual(self.fake.sends(), [])

    def test_original_pdf_uses_existing_moodle_upload_and_file_send(self):
        from adapters.moodle_gateway.ports import MoodleLarkFiles
        upload = MoodleLarkFiles.upload_file
        calls = []
        def tracked(obj, *args):
            calls.append(args)
            return upload(obj, *args)
        with patch.object(MoodleLarkFiles, 'upload_file', tracked):
            code, out, _ = self.run_cli(['original_file'])
        self.assertEqual(code, 0)
        self.assertEqual(out, 'original_file delivered 000001\n')
        self.assertEqual(len(calls), 1)
        content, mime, name = self.fake.upload
        self.assertTrue(content.startswith(b'%PDF-1.4'))
        self.assertTrue(content.endswith(b'%%EOF\n'))
        self.assertIn(b'Synthetic U5', content)
        self.assertEqual((mime, name), ('application/pdf', 'u5-synthetic-original.pdf'))
        self.assertEqual(self.fake.sends()[0][2]['msg_type'], 'file')

    def test_pdf_xref_offsets_and_stream_lengths_are_correct(self):
        pdf = samples.synthetic_pdf()
        offset = int(pdf.split(b'startxref\n')[1].splitlines()[0])
        self.assertTrue(pdf[offset:].startswith(b'xref\n'))
        rows = pdf[offset:].split(b'trailer')[0].splitlines()[3:]
        for index, row in enumerate(rows, 1):
            self.assertTrue(pdf[int(row[:10]):].startswith(('%d 0 obj' % index).encode()))
        stream = pdf.split(b'\nstream\n', 1)[1].split(b'endstream', 1)[0]
        length = int(pdf.split(b'/Length ')[1].split(b' ')[0])
        self.assertEqual(len(stream), length)

    def test_original_readback_unknown_or_wrong_target_never_delivered(self):
        for mode in ('unknown', 'error', 'wrong_chat', 'wrong_mid', 'wrong_type', 'wrong_bytes', 'deleted'):
            with self.subTest(mode=mode):
                self.fake = FakeLark(); self.fake.readback = mode
                self.state = Path(self.tmp.name) / mode
                code, out, _ = self.run_cli(['original_file', 'evidence_ok'])
                self.assertNotEqual(code, 0)
                self.assertEqual(out, 'original_file unknown 000001\n')
                self.assertEqual(len(self.fake.sends()), 1)
                self.assertEqual(sum(c[0] == 'GET' and '/messages/' in c[1] and
                                     '/resources/' not in c[1] for c in self.fake.calls), 1)

    def test_original_rewritten_file_key_verifies_bytes(self):
        self.fake.readback = 'rewritten_file_key'
        self.assertEqual(self.run_cli(['original_file'])[0], 0)
        self.assertTrue(any('/resources/' in c[1] for c in self.fake.calls))

    def test_original_ambiguous_send_not_resent_on_rerun(self):
        self.fake.send_error = True
        self.assertNotEqual(self.run_cli(['original_file'])[0], 0)
        self.run_cli(['original_file'])
        self.assertEqual(len(self.fake.sends()), 1)

    def test_original_delivered_revalidated_not_resent(self):
        self.run_cli(['original_file'])
        self.fake.readback = 'unknown'
        self.assertNotEqual(self.run_cli(['original_file'])[0], 0)
        self.assertEqual(len(self.fake.sends()), 1)

    def test_original_unknown_recovers_by_readback_without_resend(self):
        self.fake.readback = 'unknown'; self.run_cli(['original_file'])
        self.fake.readback = 'delivered'
        self.assertEqual(self.run_cli(['original_file'])[1], 'original_file delivered 000001\n')
        self.assertEqual(len(self.fake.sends()), 1)

    def test_group_failure_blocks_previously_delivered_samples_too(self):
        self.run_cli(['evidence_ok'])
        self.fake.group['user_count'] = '2'
        self.assertNotEqual(self.run_cli(['evidence_ok'])[0], 0)
        self.assertEqual(len(self.fake.sends()), 1)

    def test_invalid_render_aborts_before_any_api(self):
        with patch.object(samples, 'render_sample', side_effect=ValueError(CHAT)):
            self.assertNotEqual(self.run_cli()[0], 0)
        self.assertEqual(self.fake.calls, [])

    def test_cli_direct_script_dry_run_from_repository_root(self):
        # Run original code in place, with synthetic stdin and a minimal env.
        import os
        env = {k: v for k, v in os.environ.items() if k in ('PATH', 'LANG')}
        env.update(PYTHONDONTWRITEBYTECODE='1', PYTHONPATH='core:.')
        result = subprocess.run([sys.executable, 'deploy/hermes/u5_evidence_samples.py',
            '--chat-id-stdin', '--dry-run'], input=CHAT + '\n', text=True,
            capture_output=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(result.stdout.splitlines()), 5)
        self.assertNotIn(CHAT, result.stdout + result.stderr)


class RenderingTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(samples, 'U5 sender implementation missing')

    def test_samples_use_contract_types_and_existing_evidence_renderer(self):
        for name in samples.SAMPLE_NAMES[:-1]:
            with self.subTest(name=name):
                result, pack = samples.build_sample(name)
                self.assertIsInstance(result, CapabilityResult)
                self.assertIsInstance(pack, EvidencePack)
                with patch.object(samples, 'build_evidence_view', wraps=samples.build_evidence_view) as build:
                    card = samples.render_sample(name)
                build.assert_called_once()
                self.assertEqual(card['schema'], '2.0')
                samples.validate_card(card)
                self.assertLessEqual(len(json.dumps(card, ensure_ascii=False).encode()), samples.CARD_MAX_BYTES)

    def test_ok_has_two_sources_retrieval_time_and_no_gaps(self):
        result, pack = samples.build_sample('evidence_ok')
        self.assertEqual(result.status, 'ok')
        self.assertEqual(pack.coverage['status'], 'complete')
        self.assertEqual(len({i.material_ref.source_ref['source_id'] for i in pack.items}), 2)
        self.assertTrue(all(i.retrieved_at for i in pack.items))
        self.assertFalse(pack.missing_items or result.gaps)
        text = json.dumps(samples.render_sample('evidence_ok'), ensure_ascii=False)
        self.assertIn('检索时间', text); self.assertIn('来源', text)

    def test_unknown_visibly_keeps_incomplete_and_not_checked(self):
        result, pack = samples.build_sample('evidence_unknown')
        self.assertEqual((result.status, pack.coverage['status']), ('unknown', 'unknown'))
        text = json.dumps(samples.render_sample('evidence_unknown'), ensure_ascii=False)
        self.assertIn('结果未知', text); self.assertIn('not_checked', text)
        self.assertIn('缺口', text); self.assertNotIn('已齐', text)

    def test_partial_visibly_keeps_external_handoff(self):
        text = json.dumps(samples.render_sample('evidence_partial'), ensure_ascii=False)
        self.assertIn('部分取得', text); self.assertIn('external_handoff', text)

    def test_large_table_100_rows_bounded_unconfirmed_file_note(self):
        _, pack = samples.build_sample('evidence_large')
        self.assertEqual(len(pack.items), 100)
        self.assertTrue(all(i.locator['kind'] == 'table_cell' for i in pack.items))
        text = json.dumps(samples.render_sample('evidence_large'), ensure_ascii=False)
        self.assertIn('100', text); self.assertIn('摘要', text)
        self.assertIn('全表交付状态未知', text)
        self.assertIn('evidence-full-table.csv；100 行', text)
        self.assertNotIn('全表已作为文件发送', text)
        self.assertNotIn('合成表格行 100', text)
        self.assertLess(len(text), 15000)

    def test_no_emoji_in_any_card(self):
        for name in samples.SAMPLE_NAMES[:-1]: samples.validate_card(samples.render_sample(name))
        for emoji in ('\U0001f600', '\u2705', '\u00a9', '1\ufe0f\u20e3', '\U0001f1f2\U0001f1fe'):
            with self.subTest(emoji=repr(emoji)):
                card = samples.render_sample('evidence_ok')
                card['config']['summary']['content'] += emoji
                with self.assertRaises(ValueError): samples.validate_card(card)

    def test_card_size_limit_enforced(self):
        card = samples.render_sample('evidence_ok')
        card['config']['summary']['content'] = 'a' * (samples.CARD_MAX_BYTES + 1)
        with self.assertRaises(ValueError): samples.validate_card(card)


class TransportTests(unittest.TestCase):
    def test_chat_info_uses_fixed_tls_origin_and_never_redirects_or_retries(self):
        response = MagicMock()
        response.status = 200
        response.getheader.return_value = 'identity'
        response.read.return_value = json.dumps({'code': 0, 'data': {}}).encode()
        connection = MagicMock()
        connection.getresponse.return_value = response
        with patch.object(samples.http.client, 'HTTPSConnection', return_value=connection) as tls:
            transport = samples.LarkTransport()
            result = transport.request('GET', '/im/v1/chats/' + CHAT, token='synthetic-token')
            tls.assert_called_once_with('open.larksuite.com', timeout=30)
            self.assertEqual(result['code'], 0)
            self.assertEqual(connection.request.call_args.args,
                             ('GET', '/open-apis/im/v1/chats/' + CHAT))
            connection.close.assert_called_once()
            for status in (302, 403, 429, 500):
                response.status = status
                connection.reset_mock()
                with self.assertRaises(ValueError):
                    transport.request('GET', '/im/v1/chats/' + CHAT, token='synthetic-token')
                self.assertEqual(connection.request.call_count, 1)
                connection.close.assert_called_once()

    def test_message_file_and_auth_routes_delegate_to_existing_transport(self):
        transport = samples.LarkTransport()
        with patch.object(transport.messages, 'request', return_value={'code': 0}) as shared:
            for method, path in (('POST', '/im/v1/files'), ('POST', '/auth/v3/tenant_access_token/internal'),
                                 ('POST', '/im/v1/messages?receive_id_type=chat_id'),
                                 ('GET', '/im/v1/messages/synthetic-id')):
                transport.request(method, path, token='synthetic-token')
                self.assertEqual(shared.call_args.args, (method, path))


if __name__ == '__main__':
    unittest.main()
