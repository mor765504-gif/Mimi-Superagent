"""B13 real persistent ports across daemon, HTTP, export, delivery and GC.

Only the transport/build boundary is substituted. No fake authority/journal,
public listener, Core write or external send is used.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import re
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit
import zipfile

from adapters.share_intake import __main__ as daemon, download_server, signer
from adapters.share_intake.cache import SNAPSHOT_TTL, SnapshotStore
from adapters.share_intake.delivery_recovery import recovery_plan, require_current
from adapters.share_intake.link_host import LinkHost
from adapters.share_intake.release_authority import (
    ShareAuthorityState, ShareReleaseAuthority, ShareReceiptJournal, make_download_context)
from adapters.share_intake.service import ShareIntake


SECRET = b'local-real-authority-fixture-only'
OWNER = 'configured-owner'
TARGET = 'fixed-chat'
REQUEST = 'original-request-uuid'


class RealAuthorityFixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        # macOS /var is a symlink: the real module deliberately uses O_NOFOLLOW.
        self.root = Path(temporary.name).resolve()
        self.now = datetime.now(timezone.utc)
        self.store = SnapshotStore(self.root)
        self.raw = json.dumps({'events': [{'tStartMs': 1000, 'dDurationMs': 2000,
                                          'segs': [{'utf8': 'Real B13 subtitle'}]}]}).encode()
        self.source = self.file(self.raw, 'application/json')
        self.sid = self.source['snapshot_id']
        self.state = ShareAuthorityState(self.root / 'authority', principal=OWNER)
        self.authority = ShareReleaseAuthority(self.state, store=self.store,
            channels={'link': TARGET}, clock=lambda: self.now.timestamp())
        self.journal = ShareReceiptJournal(self.root / 'receipts')
        self.host = LinkHost.__new__(LinkHost)
        self.host.release_authority = self.authority
        self.host.receipt_journal = self.journal
        self.host.article_node = None
        self.share = SimpleNamespace(channels={'link': (object(), TARGET)},
                                     _send=Mock(return_value='transport-receipt'))

    def file(self, raw, mime):
        digest = hashlib.sha256(raw).hexdigest()
        material = dict(kind='original', sha256=digest, source_ref={'access': 'public'})
        path = self.root / digest
        path.write_bytes(raw)
        meta = self.store.create_file(path, dict(material_ref=material, content_type=mime), self.now)
        return dict(snapshot_id=meta['snapshot_id'], sha256=digest, size_bytes=len(raw),
                    mime=mime, material_ref=material)

    def delivery_binding(self):
        return self.authority.binding_for(self.sid, operation='deliver',
            destination=TARGET, idempotency_key=REQUEST)

    def deliver(self):
        return self.host._deliver(self.share, 'link', {'card': 'fixture'}, self.sid, REQUEST)

    def issue_path(self):
        # Trusted issuance and signer share one clock instant. The request
        # callback may only consume this registry entry, never create a grant.
        self.download_binding = self.authority.binding_for(self.sid, operation='download')
        url, _ = signer.download_url('https://fixture.invalid', SECRET, self.sid, self.now)
        parts = urlsplit(url)
        return parts.path + '?' + parts.query

    def http(self, path, *, context=None):
        class Connection:
            def __init__(self):
                self.output = io.BytesIO()
                self.timeouts = []

            def settimeout(self, timeout):
                self.timeouts.append(timeout)

            def makefile(self, *args, **kwargs):
                return io.BytesIO(('GET ' + path + ' HTTP/1.0\r\n'
                                   'Host: fixture.invalid\r\n\r\n').encode())

            def sendall(self, data):
                self.output.write(data)

        connection = Connection()
        handler = download_server.make_http_handler(self.store, SECRET, now=lambda: self.now,
            download_context=context or make_download_context(self.store, self.authority))
        # Exercise actual request parsing, Handler.path and HTTP serialization,
        # without requiring sockets in the worker sandbox.
        with patch.object(download_server, 'download_response',
                          side_effect=AssertionError('legacy fallback')):
            handler(connection, ('127.0.0.1', 1234), object())
        self.assertEqual(connection.timeouts, [download_server.DOWNLOAD_WRITE_TIMEOUT_S])
        return connection.output.getvalue()

    def assert_http(self, path, status, *, context=None):
        response = self.http(path, context=context)
        self.assertEqual(int(response.split(b' ', 2)[1]), status, response)
        body = response.split(b'\r\n\r\n', 1)[1]
        if status == 200:
            self.assertEqual(body, self.raw)
        else:
            self.assertNotIn(self.raw, body)

    def corrupt_state(self):
        # A real on-disk read failure makes revocation() return None; do not
        # mock revocation or replace its tri-state semantics.
        (self.state.root / 'state.json').write_text('{unreadable-json', encoding='utf-8')
        self.assertIsNone(self.state.revocation(self.sid, self.source['material_ref']))


class RealMainAssemblyTests(RealAuthorityFixture):
    def run_main(self, principal=OWNER, command='serve'):
        core = Mock()
        svc = ShareIntake(self.store, SECRET, 'https://fixture.invalid', core,
                          channels=self.share.channels, now=lambda: self.now)
        svc.link_host = LinkHost.__new__(LinkHost)
        env = {'ASSISTHUB_CORE_SOCKET': str(self.root / 'core.sock'),
               'SHARE_INTAKE_SOCKET': str(self.root / 'share.sock')}
        if principal is not None:
            env['SHARE_INTAKE_PRINCIPAL'] = principal
        with patch.dict(daemon.os.environ, env, clear=True), \
                patch.object(daemon.service, 'build', return_value=svc), \
                patch.object(daemon, '_channels', return_value=self.share.channels), \
                patch.object(download_server, 'serve') as serve, \
                patch('sys.stderr', new_callable=io.StringIO) as stderr:
            result = daemon.main([command])
        return result, svc, serve, stderr.getvalue()

    def test_main_assembles_real_state_authority_journal_and_download_context(self):
        result, svc, serve, stderr = self.run_main()
        self.assertEqual((result, stderr), (0, ''))
        authority, journal = svc.link_host.release_authority, svc.link_host.receipt_journal
        self.assertIsInstance(authority, ShareReleaseAuthority)
        self.assertIsInstance(authority.state, ShareAuthorityState)
        self.assertIsInstance(journal, ShareReceiptJournal)
        self.assertEqual(authority.state.root, self.root / 'authority')
        self.assertEqual(journal.root, self.root / 'receipts')
        self.assertEqual(authority.state.principal, OWNER)
        self.assertEqual(authority.channels, {'link': TARGET})
        self.assertIs(authority.store, self.store)
        self.assertEqual(svc.revocation_query, authority.state.revocation)
        self.assertEqual(ShareAuthorityState(authority.state.root, principal=OWNER).current_epoch(),
                         authority.state.current_epoch())
        serve.assert_called_once()
        self.assertEqual(serve.call_args.args, (svc, str(self.root / 'share.sock'), 8791))
        authority.clock = lambda: self.now.timestamp()
        self.authority = authority
        self.assert_http(self.issue_path(), 200, context=serve.call_args.kwargs['download_context'])

    def test_missing_or_empty_principal_fails_closed_for_serve_and_gc(self):
        for command in ('serve', 'gc'):
            for principal in (None, '', ' '):
                with self.subTest(command=command, principal=principal):
                    result, svc, serve, stderr = self.run_main(principal, command)
                    self.assertEqual(result, 1)
                    self.assertIn('release_authority_unavailable', stderr)
                    serve.assert_not_called()
                    svc.core.report_health.assert_not_called()
                    self.share._send.assert_not_called()


class RealFactoryMainCompositionTests(RealAuthorityFixture):
    """Keep main, factory, service build and release configuration composed."""

    def run_composed(self, backend=None, *, principal=OWNER):
        from adapters.notify import factory, lark

        (self.root / 'blobs').mkdir(mode=0o700)
        env = {
            'ASSISTHUB_CORE_SOCKET': str(self.root / 'core.sock'),
            'SHARE_INTAKE_SOCKET': str(self.root / 'share.sock'),
            'SHARE_INTAKE_ROOT': str(self.root),
            'SHARE_INTAKE_SIGNING_SECRET': SECRET.hex(),
            'SHARE_INTAKE_PUBLIC_BASE': 'https://fixture.invalid',
            'SHARE_INTAKE_ADOPTER_SOCKET': str(self.root / 'adopter.sock'),
            'ASSISTHUB_BLOB_DIR': str(self.root / 'blobs'),
            'ASSISTHUB_WECOM_OUTBOX': str(self.root / 'outbox'),
        }
        if principal is not None:
            env['SHARE_INTAKE_PRINCIPAL'] = principal
        if backend is not None:
            env['ASSISTHUB_NOTIFY_BACKEND'] = backend
        if backend != 'wecom':
            env.update(FEISHU_APP_ID='fixture-secretary-app',
                       FEISHU_APP_SECRET='fixture-secretary-secret',
                       ASSISTHUB_LARK_STATUS_CHAT_ID='secretary-target',
                       SHARE_INTAKE_LINK_APP_ID='fixture-link-app',
                       SHARE_INTAKE_LINK_APP_SECRET='fixture-link-secret',
                       SHARE_INTAKE_LINK_CHAT_ID=TARGET)
        # Only the Lark transport constructor and listener are substituted.
        # Neither notifier selection nor service/release assembly is mocked.
        clients = [Mock(), Mock()]

        def ready(svc, *args, download_context):
            self.assertIs(svc.authority, svc.link_host.release_authority)
            self.assertIsInstance(svc.link_host.receipt_journal, ShareReceiptJournal)
            self.assertEqual(svc.revocation_query, svc.authority.state.revocation)
            self.assertTrue(callable(download_context))

        with patch.dict(daemon.os.environ, env, clear=True), \
                patch.object(lark, 'LarkClient', side_effect=clients) as transport, \
                patch.object(factory, 'get_notifier', wraps=factory.get_notifier) as factory_call, \
                patch.object(daemon.CoreClient, 'call', side_effect=AssertionError('Core I/O')), \
                patch.object(download_server, 'serve', side_effect=ready) as serve, \
                patch('sys.stderr', new_callable=io.StringIO) as stderr:
            result = daemon.main(['serve'])
        for client in clients:
            self.assertEqual(client.mock_calls, [])
        return result, serve, factory_call, transport, clients, stderr.getvalue()

    def assert_configured_download(self, serve):
        serve.assert_called_once()
        svc = serve.call_args.args[0]
        self.assertIsInstance(svc, ShareIntake)
        self.assertIsInstance(svc.link_host, LinkHost)
        self.assertIsInstance(svc.authority, ShareReleaseAuthority)
        self.assertIsInstance(svc.authority.state, ShareAuthorityState)
        self.assertEqual(svc.authority.channels,
                         {key: value[1] for key, value in svc.channels.items()})
        url, _ = svc._download_url(self.sid, self.now)
        parts = urlsplit(url)
        path = parts.path + '?' + parts.query
        context = serve.call_args.kwargs['download_context']
        self.assert_http(path, 200, context=context)
        svc.authority.state.revoke(self.sid, reason='configured caller test')
        self.assert_http(path, 403, context=context)
        return svc

    def test_default_lark_factory_routes_both_channels_with_real_configured_download(self):
        result, serve, factory_call, transport, clients, stderr = self.run_composed()
        self.assertEqual((result, stderr), (0, ''))
        self.assertEqual(factory_call.call_count, 2)
        self.assertEqual([call.kwargs['source'] for call in factory_call.call_args_list],
                         ['share_intake', 'share_intake'])
        self.assertEqual([call.args for call in transport.call_args_list], [
            ('fixture-secretary-app', 'fixture-secretary-secret', 'lark'),
            ('fixture-link-app', 'fixture-link-secret', 'lark')])
        svc = self.assert_configured_download(serve)
        self.assertEqual(svc.channels, {'secretary': (clients[0], 'secretary-target'),
                                        'link': (clients[1], TARGET)})

    def test_wecom_factory_without_lark_configuration_has_real_configured_download(self):
        from adapters.notify.outbox import WecomOutboxNotifier

        result, serve, factory_call, transport, _, stderr = self.run_composed('wecom')
        self.assertEqual((result, stderr), (0, ''))
        factory_call.assert_called_once()
        self.assertEqual(factory_call.call_args.kwargs['source'], 'share_intake')
        transport.assert_not_called()
        svc = self.assert_configured_download(serve)
        sender, target = svc.channels['link']
        self.assertIsInstance(sender, WecomOutboxNotifier)
        self.assertEqual((sender.source, target), ('share_intake', 'owner'))
        self.assertEqual(svc.channels['secretary'], (sender, target))
        self.assertEqual(sender.spool_dir, self.root / 'outbox')
        self.assertEqual(list((sender.spool_dir / 'new').iterdir()), [])

    def test_factory_composition_without_principal_never_serves_or_sends(self):
        result, serve, factory_call, _, _, stderr = self.run_composed(principal=None)
        self.assertEqual(result, 1)
        self.assertIn('release_authority_unavailable: KeyError', stderr)
        self.assertEqual(factory_call.call_count, 2)
        serve.assert_not_called()

    def test_unknown_backend_fails_before_service_build_or_listener(self):
        with patch.dict(daemon.os.environ, {'ASSISTHUB_CORE_SOCKET': 'unused',
                                          'ASSISTHUB_NOTIFY_BACKEND': 'unsupported'}, clear=True), \
                patch.object(daemon.service, 'build') as build, \
                patch.object(download_server, 'serve') as serve:
            with self.assertRaisesRegex(ValueError, 'unknown_notify_backend'):
                daemon.main(['serve'])
        build.assert_not_called()
        serve.assert_not_called()


class RealDownloadTests(RealAuthorityFixture):
    def test_authorized_snapshot_via_real_context_and_handler_is_200(self):
        self.assert_http(self.issue_path(), 200)

    def test_signed_but_unissued_locator_is_403(self):
        url, _ = signer.download_url('https://fixture.invalid', SECRET, self.sid, self.now)
        parts = urlsplit(url)
        self.assert_http(parts.path + '?' + parts.query, 403)

    def test_revoked_snapshot_is_403(self):
        path = self.issue_path()
        self.state.revoke(self.sid, reason='owner request')
        self.assertIs(self.state.revocation(self.sid, self.source['material_ref']), True)
        self.assert_http(path, 403)

    def test_unknown_real_revocation_is_403(self):
        path = self.issue_path()
        self.corrupt_state()
        self.assert_http(path, 403)

    def test_rotated_epoch_invalidates_old_locator_and_binding(self):
        path = self.issue_path()
        old = self.download_binding
        self.assertNotEqual(self.state.rotate_epoch(reason='restore'), old.epoch)
        self.assertFalse(self.authority.authorize(old))
        self.assert_http(path, 403)

    def test_wrong_principal_binding_is_403(self):
        path = self.issue_path()
        real_context = make_download_context(self.store, self.authority)

        def wrong_principal(handler):
            binding, authority = real_context(handler)
            return binding.with_changes(principal='other-owner'), authority

        self.assert_http(path, 403, context=wrong_principal)

    def test_unreadable_snapshot_payload_is_404(self):
        path = self.issue_path()
        (self.store.root / self.sid / 'original').unlink()
        self.assert_http(path, 404)

    def test_unreadable_snapshot_metadata_is_404(self):
        path = self.issue_path()
        (self.store.root / self.sid / 'meta.json').unlink()
        self.assert_http(path, 404)


class RealShareIntakeIssuanceTests(RealAuthorityFixture):
    def setUp(self):
        super().setUp()
        from adapters.tests import share_intake_fixtures as fixtures
        from adapters.tests.test_share_intake_analyzer import FIXTURE_REPLY, FakeChat

        self.url = 'https://chatgpt.com/share/68d1c492-1540-8006-aa29-ee2e0a831385'
        self.share = ShareIntake(self.store, SECRET, 'https://fixture.invalid', None,
            channels={'link': (object(), TARGET)}, now=lambda: self.now,
            chat=FakeChat(FIXTURE_REPLY), fetch=lambda *_: fixtures.share_html(fixtures.MIXED),
            authority=self.authority)
        self.share._send = Mock(return_value='transport-receipt')

    def prepare(self, reused):
        if reused:
            first = self.share.create(self.url, 'link')
            self.assertEqual(first['status'], 'ok', first)
            self.now += timedelta(seconds=1)
        self.share._send.reset_mock()

    def path(self, out):
        self.assertEqual(out['status'], 'ok', out)
        parts = urlsplit(out['snapshot']['download_url'])
        self.assertIn(out['snapshot']['download_url'],
                      json.dumps(self.share._send.call_args_list[0].args[1]))
        return parts.path + '?' + parts.query

    def check_download(self, reused):
        self.prepare(reused)
        out = self.share.create(self.url, 'link')
        self.assertIs(out['reused_earlier_snapshot'], reused)
        path = self.path(out)
        response = self.http(path)
        self.assertEqual(int(response.split(b' ', 2)[1]), 200, response)
        payload = self.store.markdown(out['snapshot']['snapshot_id'])[0]
        self.assertEqual(response.split(b'\r\n\r\n', 1)[1], payload)
        self.state.revoke(out['snapshot']['snapshot_id'], reason='owner request')
        self.assertEqual(int(self.http(path).split(b' ', 2)[1]), 403)

    def test_revoked_public_reuse_refuses_new_publication_with_zero_sends(self):
        first = self.share.create(self.url, 'link')
        sid = first['snapshot']['snapshot_id']
        self.state.revoke(sid, reason='bounded B13W revocation regression')
        binding = self.authority.binding_for(sid, operation='deliver',
            destination=TARGET, idempotency_key='revoked-regression')
        self.assertIs(self.authority.authorize(binding), False)
        self.assertEqual(recovery_plan(binding, receipts=self.journal,
                                      authority=self.authority)['action'], 'refused')
        self.share._send.reset_mock()
        with patch.object(signer, 'download_url', wraps=signer.download_url) as sign:
            second = self.share.create(self.url, 'link')
        self.share._send.assert_not_called()
        sign.assert_not_called()
        self.assertEqual(second['status'], 'refused', second)
        self.assertFalse(second['cards_delivered'])
        self.assertNotIn('download_url', json.dumps(second))

    def test_first_issuance_real_handler_200_then_same_url_revoked_403(self):
        self.check_download(False)

    def test_reused_issuance_real_handler_200_then_same_url_revoked_403(self):
        self.check_download(True)

    def check_refused(self, reused, *, missing=False):
        self.prepare(reused)
        if missing:
            self.share.authority = None
        else:
            self.corrupt_state()
        with patch.object(signer, 'download_url', wraps=signer.download_url) as sign:
            out = self.share.create(self.url, 'link')
        self.assertEqual(out['status'], 'refused', out)
        self.assertFalse(out['cards_delivered'])
        self.assertNotIn('download_url', json.dumps(out))
        sign.assert_not_called()
        self.share._send.assert_not_called()

    def test_first_without_authority_issues_zero_links_and_sends_nothing(self):
        self.check_refused(False, missing=True)

    def test_reused_without_authority_issues_zero_links_and_sends_nothing(self):
        self.check_refused(True, missing=True)

    def test_first_binding_error_issues_zero_links_and_sends_nothing(self):
        self.check_refused(False)

    def test_reused_binding_error_issues_zero_links_and_sends_nothing(self):
        self.check_refused(True)

    def check_clock_and_order(self, reused):
        self.prepare(reused)
        self.now = self.now.replace(microsecond=999999)
        self.share._now = Mock(side_effect=[self.now, self.now + timedelta(seconds=1)])
        original_clock = Mock(return_value=(self.now + timedelta(seconds=1)).timestamp())
        self.authority.clock = original_clock
        sign = signer.download_url

        def check_registered(*args):
            url, exp = sign(*args)
            parts = urlsplit(url)
            response = self.http(parts.path + '?' + parts.query)
            self.assertEqual(int(response.split(b' ', 2)[1]), 200, response)
            self.assertIs(self.authority.clock, original_clock)
            return url, exp

        with patch.object(signer, 'download_url', side_effect=check_registered) as signing:
            out = self.share.create(self.url, 'link')
        self.assertEqual(out['status'], 'ok', out)
        self.share._now.assert_called_once_with()
        signing.assert_called_once()
        self.assertIs(signing.call_args.args[-1], self.now)
        self.assertIs(self.authority.clock, original_clock)

    def test_first_issuance_one_instant_registers_before_signing(self):
        self.check_clock_and_order(False)

    def test_reused_issuance_one_instant_registers_before_signing(self):
        self.check_clock_and_order(True)


class RealSharePublicationTests(RealAuthorityFixture):
    """Actual persistent authority/journal; synthetic content and local senders."""

    def setUp(self):
        super().setUp()
        from adapters.tests import share_intake_fixtures as fixtures
        from adapters.tests.test_share_intake_analyzer import FIXTURE_REPLY, FakeChat
        self.url = 'https://chatgpt.com/share/68d1c492-1540-8006-aa29-ee2e0a831385'
        self.share = ShareIntake(self.store, SECRET, 'https://fixture.invalid', None,
            channels={'link': (object(), TARGET)}, now=lambda: self.now,
            chat=FakeChat(FIXTURE_REPLY), fetch=lambda *_: fixtures.share_html(fixtures.MIXED),
            authority=self.authority)
        self.share._send = Mock(return_value='transport-receipt')

    def ready(self):
        first = self.share.create(self.url, 'link')
        sid = first['snapshot']['snapshot_id']
        return self.store.read_json(sid, 'meta.json'), self.store.read_json(sid, 'proposals.json')

    def test_download_authorization_false_none_error_or_expired_never_signs(self):
        for outcome in (False, None, OSError('unreadable')):
            with self.subTest(outcome=outcome):
                kwargs = ({'side_effect': outcome} if isinstance(outcome, Exception)
                          else {'return_value': outcome})
                self.share._send.reset_mock()
                with patch.object(self.authority, 'authorize', **kwargs), \
                        patch.object(signer, 'download_url', wraps=signer.download_url) as sign:
                    out = self.share.create(self.url, 'link')
                self.assertEqual(out['status'], 'refused')
                sign.assert_not_called()
                self.share._send.assert_not_called()
        meta, _ = self.ready()
        self.now += SNAPSHOT_TTL
        self.share._send.reset_mock()
        with patch.object(signer, 'download_url', wraps=signer.download_url) as sign:
            with self.assertRaises(PermissionError):
                self.share._download_url(meta['snapshot_id'], self.now)
        sign.assert_not_called()
        self.share._send.assert_not_called()

    def test_download_rejects_wrong_snapshot_principal_epoch_and_foreign_store(self):
        original = self.authority.binding_for
        for field, value in (('snapshot_id', self.sid), ('principal', 'other-owner'), ('epoch', 'foreign')):
            with self.subTest(field=field):
                def wrong(*args, **kwargs):
                    return original(*args, **kwargs).with_changes(**{field: value})
                with patch.object(self.authority, 'binding_for', side_effect=wrong), \
                        patch.object(signer, 'download_url', wraps=signer.download_url) as sign:
                    out = self.share.create(self.url, 'link')
                self.assertEqual(out['status'], 'refused')
                sign.assert_not_called()
        other = SnapshotStore(self.root / 'other')
        self.share.authority = ShareReleaseAuthority(self.state, store=other,
            channels={'link': TARGET}, clock=lambda: self.now.timestamp())
        with patch.object(signer, 'download_url', wraps=signer.download_url) as sign:
            out = self.share.create(self.url, 'link')
        self.assertEqual(out['status'], 'refused')
        sign.assert_not_called()
        self.share._send.assert_not_called()

    def test_first_and_reused_publication_persist_exact_keys_destination_and_both_receipts(self):
        first = self.share.create(self.url, 'link')
        sid = first['snapshot']['snapshot_id']
        first_keys = ['si-dl-' + sid, 'si-pr-' + sid]
        self.assertTrue(first['cards_delivered'])
        self.assertEqual([c.args[2] for c in self.share._send.call_args_list], first_keys)
        self.share._send.reset_mock()
        self.now += timedelta(seconds=1)
        reused = self.share.create(self.url, 'link')
        self.assertTrue(reused['cards_delivered'])
        exp = int(datetime.fromisoformat(reused['snapshot']['download_expires_at']).timestamp())
        keys = ['si-dl-%s-%d' % (sid, exp), 'si-pr-%s-%d' % (sid, exp)]
        self.assertEqual([c.args[2] for c in self.share._send.call_args_list], keys)
        for key in first_keys + keys:
            binding = self.authority.binding_for(sid, operation='deliver',
                destination=TARGET, idempotency_key=key)
            row = ShareReceiptJournal(self.journal.root).lookup(binding)
            self.assertEqual(row['status'], 'confirmed')
            self.assertEqual(row['binding'], binding.to_dict())
        self.share._send.reset_mock()
        again = self.share.create(self.url, 'link')  # Same exp: same two intents.
        self.assertTrue(again['cards_delivered'])
        self.share._send.assert_not_called()

    def test_unknown_reused_intents_reconcile_without_resend_but_new_authorized_intents_work(self):
        self.ready()
        self.now += timedelta(seconds=1)
        self.share._send.reset_mock()
        self.share._send.return_value = None
        out = self.share.create(self.url, 'link')
        self.assertFalse(out['cards_delivered'])
        sid = out['snapshot']['snapshot_id']
        calls = self.share._send.call_args_list[:]
        self.assertEqual(len(calls), 2)
        self.share._send.reset_mock()
        self.share._send.return_value = 'later-transport-receipt'
        self.assertFalse(self.share.create(self.url, 'link')['cards_delivered'])
        self.share._send.assert_not_called()
        for call in calls:
            binding = self.authority.binding_for(sid, operation='deliver',
                destination=TARGET, idempotency_key=call.args[2])
            self.assertEqual(self.journal.lookup(binding)['status'], 'unknown')
        self.now += timedelta(seconds=1)  # Existing protocol's new exp-bound intents.
        self.assertTrue(self.share.create(self.url, 'link')['cards_delivered'])
        self.assertEqual(self.share._send.call_count, 2)

    def test_proposal_dispatch_rechecks_after_begin_and_refuses_destination_changes(self):
        meta, pset = self.ready()
        sid = meta['snapshot_id']
        self.share._send.reset_mock()
        begin = ShareReceiptJournal.begin
        for mode in ('revoke', 'destination'):
            with self.subTest(mode=mode):
                key = 'proposal-race-' + mode
                def change(journal, binding):
                    begin(journal, binding)
                    if mode == 'revoke':
                        self.state.revoke(sid, reason='between begin and proposal send')
                    else:
                        self.share.channels['link'] = (object(), 'wrong-chat')
                # Use a separate currently authorized snapshot for destination case.
                if mode == 'destination':
                    self.share.channels['link'] = (object(), TARGET)
                    sid = self.sid
                with patch.object(ShareReceiptJournal, 'begin', new=change):
                    receipt = self.share._publish('link', {}, sid, key, pset=pset)
                self.assertIsNone(receipt)
                binding = self.authority.binding_for(sid, operation='deliver',
                    destination=TARGET, idempotency_key=key)
                self.assertEqual(self.journal.lookup(binding)['status'], 'unknown')
        self.share._send.assert_not_called()

    def test_delivery_false_none_error_expired_and_wrong_intents_have_zero_sends(self):
        meta, pset = self.ready()
        sid = meta['snapshot_id']
        self.share._send.reset_mock()
        for outcome in (False, None, OSError('cannot read permission')):
            kwargs = ({'side_effect': outcome} if isinstance(outcome, Exception)
                      else {'return_value': outcome})
            with self.subTest(outcome=outcome), patch.object(self.authority, 'authorize', **kwargs):
                self.assertIsNone(self.share._publish('link', {}, sid, 'denied', pset=pset))
        original = self.authority.binding_for
        for field, value in (('destination', 'wrong-chat'), ('idempotency_key', 'wrong-key'),
                             ('snapshot_id', self.sid), ('principal', 'wrong-owner'), ('epoch', 'wrong-epoch')):
            with self.subTest(field=field):
                def wrong(*args, **kwargs):
                    return original(*args, **kwargs).with_changes(**{field: value})
                with patch.object(self.authority, 'binding_for', side_effect=wrong):
                    self.assertIsNone(self.share._publish('link', {}, sid, 'exact-intent', pset=pset))
        self.now += SNAPSHOT_TTL
        self.assertIsNone(self.share._publish('link', {}, sid, 'expired', pset=pset))
        self.share._send.assert_not_called()

    def test_confirmed_proposal_callback_lookup_survives_revoke_and_rotation(self):
        meta, pset = self.ready()
        sid = meta['snapshot_id']
        self.share._send.reset_mock()
        key = 'confirmed-proposal'
        self.assertEqual(self.share._publish('link', {}, sid, key, pset=pset), 'transport-receipt')
        self.state.rotate_epoch(reason='bounded recovery')
        self.state.revoke(sid, reason='revoked after confirmation')
        self.assertEqual(self.share._publish('link', {}, sid, key, pset=pset), 'transport-receipt')
        self.share._send.assert_called_once()

    def test_local_wecom_outbox_smoke_retains_companion_action_card_and_exact_journal(self):
        from adapters.notify import WecomOutboxNotifier
        from deploy.hermes.wecom_cards import parse_button_key
        # Real notifier and durable outbox, never a gateway/external sender.
        notifier = WecomOutboxNotifier(self.root / 'synthetic-outbox', source='b13w-local')
        self.share.channels = {'link': (notifier, 'owner')}
        self.authority.channels = {'link': 'owner'}
        del self.share._send  # Exercise real ShareIntake -> notifier -> local spool.
        out = self.share.create(self.url, 'link')
        self.assertFalse(out['cards_delivered'], out)
        sid = out['snapshot']['snapshot_id']
        rows = [json.loads(p.read_text()) for p in (notifier.spool_dir / 'new').glob('*.json')]
        self.assertEqual(len(rows), 3)
        by_key = {r['dedupe_key']: r for r in rows}
        companion = by_key['si-pr-' + sid + ':companion']
        card = by_key['si-pr-' + sid + ':card']
        self.assertEqual(companion['kind'], 'markdown')
        self.assertEqual(card['kind'], 'template_card')
        self.assertEqual(card['after'], companion['id'])
        self.assertTrue(companion['body']['content'])
        self.assertTrue(all(r['to'] == 'owner' for r in rows))
        buttons = card['body']['template_card']['button_list']
        self.assertEqual(parse_button_key(buttons[0]['key'])[2]['snapshot_id'], sid)
        binding = self.authority.binding_for(sid, operation='deliver', destination='owner',
                                             idempotency_key='si-pr-' + sid)
        row = self.journal.lookup(binding)
        self.assertEqual(row['status'], 'pending')
        self.assertNotIn('receipt_id', row)
        self.assertTrue(row['outbox_complete'])
        self.assertEqual(self.http(urlsplit(out['snapshot']['download_url']).path + '?' +
                                   urlsplit(out['snapshot']['download_url']).query).split(b' ')[1], b'200')
        self.now += timedelta(seconds=1)
        self.assertFalse(self.share.create(self.url, 'link')['cards_delivered'])
        self.assertEqual(len(list((notifier.spool_dir / 'new').glob('*.json'))), 3)
        self.state.revoke(sid, reason='local smoke completed')
        refused = self.share.create(self.url, 'link')
        self.assertEqual(refused['status'], 'refused')
        self.assertEqual(len(list((notifier.spool_dir / 'new').glob('*.json'))), 3)

    def test_partial_wecom_proposal_is_one_unknown_intent_and_never_blindly_retried(self):
        from adapters.notify import WecomOutboxNotifier
        meta, pset = self.ready()
        sid = meta['snapshot_id']
        notifier = WecomOutboxNotifier(self.root / 'partial-outbox', source='b13w-local')
        self.share.channels = {'link': (notifier, 'owner')}
        self.authority.channels = {'link': 'owner'}
        key = 'partial-proposal'
        with patch.object(notifier, 'send_card', side_effect=OSError('card result unknown')) as send:
            self.assertIsNone(self.share._publish('link', {}, sid, key, pset=pset))
            self.assertIsNone(self.share._publish('link', {}, sid, key, pset=pset))
        send.assert_called_once()
        rows = list((notifier.spool_dir / 'new').glob('*.json'))
        self.assertEqual(len(rows), 1)  # Companion is preserved; no second enqueue.
        binding = self.authority.binding_for(sid, operation='deliver', destination='owner', idempotency_key=key)
        self.assertEqual(self.journal.lookup(binding)['status'], 'unknown')
        self.assertIsNone(self.share._publish('link', {}, sid, key, pset=pset))
        self.assertEqual(len(list((notifier.spool_dir / 'new').glob('*.json'))), 1)

    def test_unreadable_journal_and_other_configured_channel_destination_fail_closed(self):
        meta, pset = self.ready()
        sid = meta['snapshot_id']
        self.share._send.reset_mock()
        for result in (None, OSError('journal unreadable')):
            kwargs = ({'side_effect': result} if isinstance(result, Exception)
                      else {'return_value': result})
            with self.subTest(result=result), patch.object(ShareReceiptJournal, 'lookup', **kwargs):
                self.assertIsNone(self.share._publish('link', {}, sid, 'journal-unknown', pset=pset))
        self.authority.channels['secretary'] = 'another-authorized-chat'
        self.share.channels['link'] = (object(), 'another-authorized-chat')
        self.assertIsNone(self.share._publish('link', {}, sid, 'wrong-configured-route', pset=pset))
        self.share._send.assert_not_called()

    def test_first_download_and_proposal_each_recheck_current_authority_at_dispatch(self):
        begin = ShareReceiptJournal.begin
        for kind in ('dl', 'pr'):
            with self.subTest(kind=kind):
                self.share._send.reset_mock()
                from adapters.tests.test_share_intake_analyzer import FIXTURE_REPLY, FakeChat
                self.share.chat = FakeChat(FIXTURE_REPLY)
                # New content yields a fresh snapshot and new legitimate intents.
                from adapters.tests import share_intake_fixtures as fixtures
                self.share._fetch = lambda *_: fixtures.share_html(dict(fixtures.MIXED, title=kind))
                def revoke(journal, binding):
                    begin(journal, binding)
                    if binding.idempotency_key.startswith('si-' + kind + '-'):
                        self.state.revoke(binding.snapshot_id, reason='fresh boundary check')
                with patch.object(ShareReceiptJournal, 'begin', new=revoke):
                    out = self.share.create(self.url, 'link')
                self.assertFalse(out['cards_delivered'])
                self.assertEqual(self.share._send.call_count, 0 if kind == 'dl' else 1)
                if kind == 'pr':
                    self.assertTrue(self.share._send.call_args.args[2].startswith('si-dl-'))

    def test_wecom_oversized_fallback_still_uses_canonical_logical_receipt(self):
        from adapters.notify import WecomOutboxNotifier
        meta, pset = self.ready()
        sid = meta['snapshot_id']
        notifier = WecomOutboxNotifier(self.root / 'fallback-outbox', source='b13w-local')
        self.share.channels = {'link': (notifier, 'owner')}
        self.authority.channels = {'link': 'owner'}
        key = 'oversized-proposal'
        with patch('deploy.hermes.wecom_cards.share_card', side_effect=ValueError('oversized')):
            receipt = self.share._publish('link', {}, sid, key, pset=pset)
            self.assertEqual(self.share._publish('link', {}, sid, key, pset=pset), receipt)
        rows = [json.loads(p.read_text()) for p in (notifier.spool_dir / 'new').glob('*.json')]
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]['kind'], rows[0]['dedupe_key']), ('markdown', key + ':text'))
        binding = self.authority.binding_for(sid, operation='deliver', destination='owner', idempotency_key=key)
        self.assertIsNone(receipt)
        self.assertEqual(self.journal.lookup(binding)['status'], 'pending')
        self.assertNotIn('receipt_id', self.journal.lookup(binding))

    def test_missing_companion_result_does_not_dispatch_action_card(self):
        from adapters.notify import WecomOutboxNotifier
        meta, pset = self.ready()
        notifier = WecomOutboxNotifier(self.root / 'missing-companion', source='b13w-local')
        self.share.channels = {'link': (notifier, 'owner')}
        self.authority.channels = {'link': 'owner'}
        with patch.object(notifier, 'send_markdown', return_value=None) as companion, \
                patch.object(notifier, 'send_card') as card:
            self.assertIsNone(self.share._publish('link', {}, meta['snapshot_id'], 'no-companion', pset=pset))
        companion.assert_called_once()
        card.assert_not_called()


class RealLinkHostIssuanceTests(RealAuthorityFixture):
    def create(self, *, media=False, missing_authority=False, delivery_mode=None):
        from assisthub_core.store import Store
        from adapters.link_intake.fetch import SecureFetcher
        from adapters.link_intake.media_backend import MediaBackend, clean_metadata
        from adapters.link_intake.tests.test_provider_chatgpt import Transport, Response
        from adapters.link_intake.tests.test_x_acquisition import raw, ID

        stage = self.root / 'stage'
        stage.mkdir(mode=0o700)
        core_store = Store(self.root / 'db', self.root / 'blobs')
        self.addCleanup(core_store.close)
        case = self

        class CorePort:
            def service(self, domain, operation, args):
                case.assertEqual((domain, operation), ('materials', 'adopt_original'))
                return core_store.adopt_original(stage, **args)

        class SubtitleBackend(MediaBackend):
            def run(self, url, source, task, *, deadline=None):
                (task / 'subtitle.json').write_bytes(case.raw)
                (task / 'metadata.json').write_text(json.dumps(clean_metadata(
                    {'id': 'jNQXAC9IVRw', 'title': 'Fixture'}, url)))
                return dict(phases=[], status='ok', representation='subtitles', captured_manifest=dict(
                    source_snapshot_sha256=None, expected={'text': 1, 'media': 0, 'attachments': None},
                    artifacts=[dict(axis='text', role='original', kind='text', mime='application/json',
                        filename='subtitle.json', bytes=len(case.raw), sha256=hashlib.sha256(case.raw).hexdigest(),
                        decode_status='ok', content_kind='native_subtitle', source='youtube',
                        source_id='jNQXAC9IVRw', language='en', origin='native', cue_count=1)]))

        transport = Transport()
        transport.responses.append(Response(raw(), headers={'content-type': 'application/json'}))
        self.host = LinkHost(SecureFetcher(stage, resolver=lambda *a: ('93.184.216.34',),
            transport=transport), CorePort(), self.root / 'blobs', self.root / 'refs',
            clock=lambda: self.now, release_authority=None if missing_authority else self.authority,
            receipt_journal=self.journal, media_backend=SubtitleBackend(stage) if media else None)
        self.share = ShareIntake(self.store, SECRET, 'https://fixture.invalid', None,
            channels={'link': (object(), TARGET)}, link_host=self.host, now=lambda: self.now)
        self.share._send = Mock(return_value='transport-receipt')
        if delivery_mode == 'failed':
            self.share._send.return_value = None
        elif delivery_mode == 'unknown':
            self.share._send.side_effect = OSError('transport outcome unknown')
        elif delivery_mode == 'queued':
            from adapters.notify import WecomOutboxNotifier
            self.share.channels = {'link':(WecomOutboxNotifier(self.root/'queued-host', source='share_intake'), 'owner')}
            self.authority.channels = {'link':'owner'}
            del self.share._send
        url = ('https://www.youtube.com/watch?v=jNQXAC9IVRw' if media
               else 'https://x.com/fixture/status/' + ID)
        return self.host.create(url, 'link', self.share)

    def assert_no_sent_claim(self, mode):
        out = self.create(delivery_mode=mode)
        self.assertTrue(out['files'], out)
        self.assertFalse(out['cards_delivered'], out)
        self.assertNotIn('已发送', out['message'])
        self.assertTrue(all(f.get('delivery_message_id') is None for f in out['files']))

    def test_failed_delivery_response_never_claims_sent(self):
        self.assert_no_sent_claim('failed')

    def test_unknown_delivery_response_never_claims_sent(self):
        self.assert_no_sent_claim('unknown')

    def test_real_queued_host_response_never_claims_sent(self):
        self.assert_no_sent_claim('queued')

    def sent_paths(self, out):
        self.assertTrue(out['cards_delivered'], out)
        self.assertEqual(self.share._send.call_count, len(out['files']))
        paths = {}
        for call in self.share._send.call_args_list:
            urls = re.findall(r'https://fixture\.invalid/share-intake/download/[^)\s"]+',
                              json.dumps(call.args[1]))
            self.assertEqual(len(urls), 1, call)
            parts = urlsplit(urls[0])
            paths[parts.path.rsplit('/', 1)[-1]] = parts.path + '?' + parts.query
        self.assertEqual(set(paths), {f['snapshot_id'] for f in out['files']})
        for file in out['files']:
            self.assertTrue(file['download_url'].endswith(paths[file['snapshot_id']]))
        return paths

    def assert_sent_downloads(self, paths, status):
        for sid, path in paths.items():
            with self.subTest(snapshot_id=sid):
                response = self.http(path)
                self.assertEqual(int(response.split(b' ', 2)[1]), status, response)
                body = response.split(b'\r\n\r\n', 1)[1]
                raw = self.store.payload(sid)[0]
                if status == 200:
                    self.assertEqual(body, raw)
                else:
                    self.assertNotIn(raw, body)

    def test_create_sent_original_document_canonical_and_offline_urls_download_200(self):
        out = self.create()
        self.assertTrue({'derived_document', 'derived_canonical', 'derived_offline', 'derived_bundle'}
                        <= {f.get('representation') for f in out['files']}, out)
        self.assert_sent_downloads(self.sent_paths(out), 200)

    def test_create_sent_subtitle_metadata_and_manifest_urls_download_200(self):
        out = self.create(media=True)
        self.assertTrue({'derived_subtitle', 'derived_metadata', 'derived_manifest'}
                        <= {f.get('representation') for f in out['files']}, out)
        self.assert_sent_downloads(self.sent_paths(out), 200)

    def test_create_sent_urls_are_403_after_revocation(self):
        paths = self.sent_paths(self.create())
        self.assert_sent_downloads(paths, 200)
        for sid in paths:
            self.state.revoke(sid, reason='owner request')
        self.assert_sent_downloads(paths, 403)

    def test_create_sent_urls_are_403_after_epoch_rotation(self):
        paths = self.sent_paths(self.create())
        self.assert_sent_downloads(paths, 200)
        self.state.rotate_epoch(reason='restore')
        self.assert_sent_downloads(paths, 403)

    def test_create_without_authority_issues_zero_links_and_sends_nothing(self):
        with patch.object(signer, 'download_url', wraps=signer.download_url) as sign:
            out = self.create(missing_authority=True)
        self.assertEqual(out['files'], [], out)
        self.assertFalse(out['cards_delivered'])
        sign.assert_not_called()
        self.share._send.assert_not_called()

    def test_registration_failure_issues_zero_links_and_sends_nothing(self):
        self.corrupt_state()
        with patch.object(signer, 'download_url', wraps=signer.download_url) as sign:
            out = self.create()
        self.assertEqual(out['files'], [], out)
        self.assertFalse(out['cards_delivered'])
        sign.assert_not_called()
        self.share._send.assert_not_called()

    def test_issuance_freezes_one_instant_and_registers_before_signing(self):
        self.now = self.now.replace(microsecond=999999)
        self.host.clock = Mock(side_effect=[self.now, self.now + timedelta(seconds=1)])
        original_clock = Mock(return_value=(self.now + timedelta(seconds=1)).timestamp())
        self.authority.clock = original_clock
        self.share.public_base, self.share.secret = 'https://fixture.invalid', SECRET
        sign = signer.download_url

        def check_registered(*args):
            # Real HTTP consumes the registration while signing has not run yet.
            url, exp = sign(*args)
            parts = urlsplit(url)
            self.assert_http(parts.path + '?' + parts.query, 200)
            self.assertIs(self.authority.clock, original_clock)
            return url, exp

        with patch.object(signer, 'download_url', side_effect=check_registered) as signing:
            self.host._download_url(self.share, self.sid)
        self.host.clock.assert_called_once_with()
        self.assertIs(signing.call_args.args[-1], self.now)
        self.assertIs(self.authority.clock, original_clock)


class RealExportTests(RealAuthorityFixture):
    def subtitles(self):
        return self.host._export_subtitles(self.store, self.source, 'youtube')

    def offline(self, asset):
        module = SimpleNamespace(render_offline=Mock(return_value=dict(
            html='<p>source</p><img src="assets/asset1.png">', missing_asset_ids=[])))
        parsed = dict(source='fixture', source_snapshot_sha256=self.source['sha256'],
            assets=[dict(candidate_id='image1', asset_id='asset1', role='content', kind='image')])
        provider = SimpleNamespace(fetcher=SimpleNamespace(deadline=None),
            validated_assets={'mapped-image': dict(sha256=asset['sha256'])})
        complete = dict(required=['media'], missing_reasons=[], media=dict(expected=1))
        return self.host._assemble_offline(module, parsed, complete, provider,
            {'mapped-image': asset}, {'image1': 'mapped-image'}, self.store, self.source)

    def test_real_binding_subtitles_guarded_success_then_revocation_refuses(self):
        results = self.subtitles()
        self.assertEqual({r['format'] for r in results}, {'srt', 'vtt'})
        self.assertTrue(all('Real B13 subtitle' in r['text'] for r in results))
        self.state.revoke(self.sid, reason='owner request')
        with self.assertRaises(PermissionError):
            self.subtitles()

    def test_real_source_and_asset_bindings_offline_guarded_success(self):
        asset = self.file(b'image fixture', 'image/png')
        html, bundle, complete = self.offline(asset)
        self.assertIn(b'<p>source</p>', html)
        self.assertEqual(complete['offline_resource_count'], 1)
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            self.assertEqual(archive.read('assets/asset1.png'), b'image fixture')
            self.assertEqual(archive.read('index.html'), html)

    def test_offline_source_revocation_refuses(self):
        asset = self.file(b'image fixture', 'image/png')
        self.state.revoke(self.sid, reason='source removed')
        with self.assertRaises(PermissionError):
            self.offline(asset)

    def test_offline_asset_revocation_refuses(self):
        asset = self.file(b'image fixture', 'image/png')
        self.state.revoke(asset['snapshot_id'], reason='asset removed')
        with self.assertRaises(PermissionError):
            self.offline(asset)


class RealDeliveryTests(RealAuthorityFixture):
    def test_real_ready_begin_require_send_confirm_in_order(self):
        binding = self.delivery_binding()
        self.assertEqual(recovery_plan(binding, receipts=self.journal,
                                      authority=self.authority)['action'], 'ready')
        self.assertEqual(self.journal.lookup(binding)['status'], 'absent')
        events = []
        begin, confirm = self.journal.begin, self.journal.confirm

        def observe_begin(bound):
            begin(bound)
            self.assertEqual(self.journal.lookup(bound)['status'], 'pending')
            events.append('begin')

        def observe_require(authority, bound, **kwargs):
            self.assertEqual(events, ['begin'])
            require_current(authority, bound, **kwargs)
            events.append('require_current')

        def send(*args):
            self.assertEqual(events, ['begin', 'require_current'])
            events.append('send')
            return 'transport-receipt'

        def observe_confirm(bound, receipt_id):
            self.assertEqual(events, ['begin', 'require_current', 'send'])
            confirm(bound, receipt_id)
            events.append('confirm')

        self.share._send.side_effect = send
        with patch.object(self.journal, 'begin', side_effect=observe_begin), \
                patch('adapters.share_intake.link_host.require_current', side_effect=observe_require), \
                patch.object(self.journal, 'confirm', side_effect=observe_confirm):
            plan = self.deliver()
        self.assertEqual(events, ['begin', 'require_current', 'send', 'confirm'])
        self.assertEqual((plan['action'], plan['dispatched']), ('report_confirmed', True))
        self.share._send.assert_called_once_with('link', {'card': 'fixture'}, REQUEST)
        # Re-open the canonical journal to prove the receipt is persisted.
        row = ShareReceiptJournal(self.journal.root).lookup(binding)
        self.assertEqual(row, dict(status='confirmed', binding=binding.to_dict(),
                                   receipt_id='transport-receipt'))

    def test_same_key_confirmed_replay_never_resends_even_after_rotation_and_revoke(self):
        self.assertEqual(self.deliver()['action'], 'report_confirmed')
        original = self.journal.lookup(self.delivery_binding())
        for rotate in (False, True):
            if rotate:
                self.state.rotate_epoch(reason='restore')
                self.state.revoke(self.sid, reason='owner request')
            plan = self.deliver()
            self.assertEqual((plan['action'], plan['dispatched']), ('report_confirmed', False))
            self.assertEqual(plan['receipt'], original)
        self.share._send.assert_called_once()

    def test_send_exception_persists_unknown_and_replay_only_reconciles(self):
        self.share._send.side_effect = OSError('transport outcome uncertain')
        binding = self.delivery_binding()
        plan = self.deliver()
        self.assertEqual((plan['action'], plan['dispatched']), ('reconcile', True))
        row = ShareReceiptJournal(self.journal.root).lookup(binding)
        self.assertEqual(row['status'], 'unknown')
        self.assertEqual(row['binding'], binding.to_dict())
        self.state.rotate_epoch(reason='restart')
        plan = self.deliver()
        self.assertEqual((plan['action'], plan['dispatched']), ('reconcile', False))
        self.share._send.assert_called_once()

    def test_epoch_rotation_after_begin_persists_unknown_with_zero_sends(self):
        binding = self.delivery_binding()
        begin = self.journal.begin

        def rotate_after_begin(bound):
            begin(bound)
            self.assertEqual(self.journal.lookup(bound)['status'], 'pending')
            self.state.rotate_epoch(reason='restore during delivery')

        with patch.object(self.journal, 'begin', side_effect=rotate_after_begin):
            plan = self.deliver()
        self.assertEqual((plan['action'], plan['dispatched']), ('reconcile', False))
        row = ShareReceiptJournal(self.journal.root).lookup(binding)
        self.assertEqual((row['status'], row['reason']), ('unknown', 'PermissionError'))
        self.assertEqual(row['binding'], binding.to_dict())
        self.assertEqual(self.deliver()['action'], 'reconcile')
        self.share._send.assert_not_called()


class RealWecomDeliveryTests(RealAuthorityFixture):
    def setUp(self):
        super().setUp()
        import os
        from assisthub_core.store import Store
        from assisthub_core.notification_delivery import NotificationFence
        core = Store(self.root/'core.db', self.root/'blobs')
        with NotificationFence(str(core.db_path)+'.notification-fence').hold():
            pass
        core.close()
        env = {k:v for k,v in os.environ.items() if k != 'ASSISTHUB_CORE_HOST_SOCKET'}
        env['ASSISTHUB_DB_PATH'] = str(self.root/'core.db')
        configured = patch.dict(os.environ, env, clear=True)
        configured.start(); self.addCleanup(configured.stop)
        from adapters.notify import WecomOutboxNotifier
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        from deploy.hermes.plugins.wecom_outbox.tests.test_consumer import FakeAdapter
        self.notifier = WecomOutboxNotifier(self.root/'outbox', source='share_intake')
        self.authority.channels = {'link':'owner'}
        self.share = ShareIntake(self.store, SECRET, 'https://fixture.invalid', None,
            channels={'link':(self.notifier, 'owner')}, link_host=self.host, authority=self.authority)
        self.adapter = FakeAdapter()
        self.consumer = OutboxConsumer(self.notifier.spool_dir, lambda:self.adapter,
            release_authority=self.authority, receipt_journal=self.journal)
        self.binding = self.authority.binding_for(self.sid, operation='deliver',
            destination='owner', idempotency_key=REQUEST)

    def publish(self):
        return self.share._publish('link', {'elements':[{'tag':'markdown', 'content':'file ready'}]},
                                   self.sid, REQUEST)

    def consume(self):
        import asyncio
        with patch.dict('os.environ', {'ASSISTHUB_WECOM_OWNER_USERID':'local-owner'}):
            asyncio.run(self.consumer.process_once())

    def test_enqueue_is_pending_and_only_terminal_ack_confirms(self):
        self.assertIsNone(self.publish())
        self.assertIsNone(self.publish())
        row = self.journal.lookup(self.binding)
        self.assertEqual(row['status'], 'pending')
        self.assertNotIn('receipt_id', row)
        self.assertEqual(len(row['outbox']), 1)
        self.consume()
        self.assertEqual(self.journal.lookup(self.binding)['status'], 'pending')
        self.assertEqual(self.publish(), 'remote-id')
        confirmed = ShareReceiptJournal(self.journal.root).lookup(self.binding)
        self.assertEqual(confirmed['status'], 'confirmed')
        self.assertEqual(confirmed['receipt_id'], 'remote-id')
        self.assertEqual(self.publish(), 'remote-id')
        self.assertEqual(len(self.adapter.calls), 1)

    def test_revocation_after_queue_blocks_actual_consumer_including_restart(self):
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        self.publish()
        self.state.revoke(self.sid, reason='revoked while queued')
        # Default production constructor reads host config, never envelope paths.
        self.consumer = OutboxConsumer(self.notifier.spool_dir, lambda:self.adapter)
        with patch.dict('os.environ', {'SHARE_INTAKE_ROOT':str(self.root),
                                      'SHARE_INTAKE_PRINCIPAL':OWNER}):
            self.consume()
            self.consume()
        self.assertEqual(self.adapter.calls, [])
        self.assertIsNone(self.publish())
        self.assertNotEqual(self.journal.lookup(self.binding)['status'], 'confirmed')
        rows = list((self.notifier.spool_dir/'failed').glob('*.receipt.json'))
        self.assertEqual(json.loads(rows[0].read_text())['status'], 'rejected')

    def test_default_host_configuration_consumes_current_authorized_intent(self):
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        self.publish()
        self.consumer = OutboxConsumer(self.notifier.spool_dir, lambda:self.adapter)
        with patch.dict('os.environ', {'SHARE_INTAKE_ROOT':str(self.root),
                                      'SHARE_INTAKE_PRINCIPAL':OWNER}):
            self.consume()
        self.assertEqual(self.publish(), 'remote-id')
        self.assertEqual(len(self.adapter.calls), 1)

    def test_revocation_blocks_companion_and_card_without_unguarded_alert(self):
        self.journal.begin(self.binding)
        writer = self.notifier.with_release(self.binding, self.journal)
        first = writer.send_markdown('companion', dedupe_key=REQUEST+':companion')
        last = writer.send_card({'card_type':'text_notice'}, after=first, dedupe_key=REQUEST+':card')
        self.journal.seal_outbox(self.binding, last)
        self.state.revoke(self.sid, reason='revoke whole logical proposal')
        self.consume(); self.consume()
        self.assertEqual(self.adapter.calls, [])
        self.assertEqual(list((self.notifier.spool_dir/'new').glob('*.json')), [])
        self.assertEqual(len(list((self.notifier.spool_dir/'failed').glob('*.receipt.json'))), 2)
        self.assertIsNone(self.publish())

    def test_revocation_after_consumer_journal_before_io_is_rechecked(self):
        self.publish()
        begin = self.consumer._begin_send
        def revoke(receipt):
            begin(receipt)
            self.state.revoke(self.sid, reason='at actual send boundary')
        with patch.object(self.consumer, '_begin_send', side_effect=revoke):
            self.consume()
        self.assertEqual(self.adapter.calls, [])
        self.assertIsNone(self.publish())

    def test_tampered_queued_payload_cannot_reuse_exact_intent(self):
        self.publish()
        path = next((self.notifier.spool_dir/'new').glob('*.json'))
        message = json.loads(path.read_text())
        message['body']['content'] = 'different content'
        path.write_text(json.dumps(message))
        self.consume()
        self.assertEqual(self.adapter.calls, [])
        self.assertIsNone(self.publish())

    def test_legacy_queue_uuid_confirmation_is_not_a_platform_ack_or_replayed(self):
        self.journal.begin(self.binding)
        mid = self.notifier.send_markdown('legacy queue', dedupe_key=REQUEST)
        self.journal.confirm(self.binding, mid)  # prior product behavior
        self.assertIsNone(self.publish())
        self.assertEqual(len(list((self.notifier.spool_dir/'new').glob('*.json'))), 1)
        self.assertEqual(self.adapter.calls, [])

    def test_real_process_death_after_io_unknown_recovery_only_reads_no_resend(self):
        import os, subprocess, sys
        self.publish()
        code = '''
import asyncio, os, sys
from pathlib import Path
from types import SimpleNamespace
from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
root = Path(sys.argv[1])
class Adapter:
    is_connected = True
    _ws = SimpleNamespace(closed=False)
    async def _send_proactive_markdown(self, *args):
        with (root/'attempts').open('a') as stream:
            stream.write('send\\n'); stream.flush(); os.fsync(stream.fileno())
        os._exit(23)
asyncio.run(OutboxConsumer(root/'outbox', lambda:Adapter()).process_once())
'''
        env = dict(os.environ, SHARE_INTAKE_ROOT=str(self.root), SHARE_INTAKE_PRINCIPAL=OWNER,
                   ASSISTHUB_WECOM_OWNER_USERID='local-owner')
        first = subprocess.run([sys.executable, '-B', '-c', code, str(self.root)],
            env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
        self.assertEqual(first.returncode, 23, first.stdout+first.stderr)
        self.journal.mark_unknown(self.binding, reason='transport_process_died')
        # A completely new process recovers the FULL-synchronous sending row.
        for _ in range(2):
            recovered = subprocess.run([sys.executable, '-B', '-c', code, str(self.root)],
                env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
            self.assertEqual(recovered.returncode, 0, recovered.stdout+recovered.stderr)
            self.assertIsNone(self.publish())
        self.assertEqual((self.root/'attempts').read_text(), 'send\n')
        row = self.journal.lookup(self.binding)
        self.assertEqual(row['status'], 'unknown')
        self.assertNotIn('receipt_id', row)
        self.assertEqual(len(row['outbox']), 1)
        receipt = next((self.notifier.spool_dir/'failed').glob('*.receipt.json'))
        self.assertEqual(json.loads(receipt.read_text())['status'], 'delivery_unknown')


class RealRevocationGCTests(RealAuthorityFixture):
    def test_configure_release_first_service_link_downloads_200_and_gc_is_wired(self):
        from adapters.tests import share_intake_fixtures as fixtures

        svc = ShareIntake(self.store, SECRET, 'https://fixture.invalid', Mock(),
                          fetch=lambda *args: fixtures.share_html(fixtures.MIXED),
                          now=lambda: self.now)
        self.assertIsNone(svc.authority)
        context = daemon._configure_release(svc, {'SHARE_INTAKE_PRINCIPAL': OWNER})
        result = svc.create('https://chatgpt.com/share/68d1c492-1540-8006-aa29-ee2e0a831385')
        self.assertEqual(result['status'], 'ok', result)
        parts = urlsplit(result['snapshot']['download_url'])
        response = self.http(parts.path + '?' + parts.query, context=context)
        self.assertEqual(int(response.split(b' ', 2)[1]), 200, response)
        markdown, _ = self.store.markdown(result['snapshot']['snapshot_id'])
        self.assertEqual(response.split(b'\r\n\r\n', 1)[1], markdown)
        svc.gc()
        health = svc.core.report_health.call_args.args[0][0]
        self.assertEqual((health['health'], health['reason_code']), ('healthy', 'ok'))

    def test_real_revocation_deletes_snapshot_and_preserves_state_and_receipts(self):
        binding = self.delivery_binding()
        self.journal.begin(binding)
        self.state.revoke(self.sid, reason='owner request')
        self.assertIs(self.state.revocation(self.sid, binding.material_ref), True)
        self.assertEqual(self.store.gc(self.now, revocation_query=self.state.revocation), (1, []))
        self.assertFalse(self.store.exists(self.sid))
        self.assertIs(self.state.revocation(self.sid), True)
        self.assertEqual(self.journal.lookup(binding)['status'], 'pending')
        self.assertEqual(self.deliver()['action'], 'refused')
        self.share._send.assert_not_called()

    def test_real_unknown_revocation_deletes_expired_retains_unexpired_but_cannot_send(self):
        path = self.issue_path()
        old = self.store.create(b'expired fixture', {}, self.now - SNAPSHOT_TTL)
        self.corrupt_state()
        result = self.store.gc(self.now, revocation_query=self.state.revocation)
        self.assertEqual(result, (1, []))
        self.assertEqual(result.coverage_gaps, [self.sid + ': revocation_unknown'])
        self.assertTrue(self.store.exists(self.sid))
        self.assertFalse(self.store.exists(old['snapshot_id']))
        self.assertEqual(self.store.payload(self.sid)[0], self.raw)
        self.assert_http(path, 403)
        self.assertEqual(self.deliver()['action'], 'refused')
        self.share._send.assert_not_called()

    def test_revocation_exception_deletes_expired_retains_unexpired_but_cannot_send(self):
        path = self.issue_path()
        old = self.store.create(b'expired fixture', {}, self.now - SNAPSHOT_TTL)
        self.corrupt_state()
        with patch.object(self.state, 'revocation', side_effect=OSError('authority unreadable')) as query:
            result = self.store.gc(self.now, revocation_query=self.state.revocation)
        self.assertEqual(result, (1, []))
        self.assertEqual(result.coverage_gaps, [self.sid + ': revocation_query_OSError'])
        query.assert_called_once_with(self.sid, self.source['material_ref'])
        self.assertTrue(self.store.exists(self.sid))
        self.assertFalse(self.store.exists(old['snapshot_id']))
        self.assert_http(path, 403)
        self.assertEqual(self.deliver()['action'], 'refused')
        self.share._send.assert_not_called()


if __name__ == '__main__':
    unittest.main()
