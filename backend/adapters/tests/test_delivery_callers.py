"""B08 consumers wired to frozen B13 ports; no real authority or external send."""
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit
import zipfile

from adapters.share_intake import __main__ as daemon, download_server, signer
from adapters.share_intake.cache import SnapshotStore
from adapters.share_intake.link_host import LinkHost
from adapters.share_intake.delivery_recovery import require_current
from adapters.tests.share_authority_fakes import (
    FakeShareAuthority, FakeReceipts, StoreShareAuthority, fake_download_context)

NOW = datetime(2026, 10, 19, tzinfo=timezone.utc)
SECRET = b'x'*32
SID = 'si_0123456789abcdef'


class DeliveryPlanTests(unittest.TestCase):
    def setUp(self):
        self.authority = FakeShareAuthority()
        self.journal = FakeReceipts()
        self.host = LinkHost.__new__(LinkHost)
        self.host.release_authority, self.host.receipt_journal = self.authority, self.journal
        self.events = self.journal.events
        self.share = SimpleNamespace(channels={'link': (object(), 'fixed-chat')},
                                     _send=Mock(side_effect=self.send))
        self.binding = self.authority.binding_for(SID, operation='deliver', destination='fixed-chat',
                                                  idempotency_key='original-request-uuid')

    def send(self, *args):
        self.events.append('send')
        return 'transport-receipt'

    def deliver(self):
        return self.host._deliver(self.share, 'link', {'card': 'fixture'}, SID, 'original-request-uuid')

    def test_ready_begin_reauthorize_send_confirm_in_order_and_preserve_uuid(self):
        authorize = self.authority.authorize
        def checked(binding):
            self.events.append('authorize')
            return authorize(binding)
        self.authority.authorize = checked
        plan = self.deliver()
        self.assertEqual(plan['action'], 'report_confirmed')
        self.assertTrue(plan['dispatched'])
        self.assertEqual(self.events, ['lookup', 'authorize', 'begin', 'authorize', 'send', 'confirm'])
        self.share._send.assert_called_once_with('link', {'card': 'fixture'}, 'original-request-uuid')
        row = self.journal.rows[self.journal._k(self.binding)]
        self.assertEqual(row['binding'], self.binding.to_dict())
        self.assertEqual(row['receipt_id'], 'transport-receipt')

    def test_report_confirmed_after_epoch_change_and_revocation_never_resends(self):
        self.journal.confirm(self.binding, 'already-confirmed')
        self.authority.epoch = 'e2'; self.authority.allowed = False
        self.events.clear()
        plan = self.deliver()
        self.assertEqual(plan['action'], 'report_confirmed')
        self.assertEqual(plan['receipt']['receipt_id'], 'already-confirmed')
        self.assertFalse(plan['dispatched'])
        self.assertEqual(self.events, ['lookup'])
        self.share._send.assert_not_called()

    def test_reconcile_is_only_lookup_for_every_uncertain_status(self):
        for status in ('unknown', 'pending', 'failed'):
            with self.subTest(status=status):
                self.journal.rows[self.journal._k(self.binding)] = dict(status=status, binding=self.binding.to_dict())
                self.events.clear()
                self.assertEqual(self.deliver()['action'], 'reconcile')
                self.assertEqual(self.events, ['lookup'])
                self.share._send.assert_not_called()

    def test_refused_denied_fake_has_zero_sends(self):
        self.authority.allowed = False
        self.assertEqual(self.deliver()['action'], 'refused')
        self.assertEqual(self.events, ['lookup'])
        self.share._send.assert_not_called()

    def test_send_boundary_denial_epoch_change_and_unavailable_mark_unknown(self):
        original_begin = self.journal.begin
        for transition in ('deny', 'epoch', 'unknown'):
            with self.subTest(transition=transition):
                self.journal.rows.clear(); self.events.clear(); self.authority.allowed = True
                self.authority.epoch = 'e1'
                def begin(binding):
                    original_begin(binding)
                    if transition == 'epoch': self.authority.epoch = 'e2'
                    elif transition == 'unknown': self.authority.allowed = None
                    else: self.authority.allowed = False
                self.journal.begin = begin
                self.assertEqual(self.deliver()['action'], 'reconcile')
                self.share._send.assert_not_called()
                self.assertEqual(self.events, ['lookup', 'begin', 'mark_unknown'])
                self.assertEqual(next(iter(self.journal.rows.values()))['status'], 'unknown')
                self.events.clear()
                self.assertEqual(self.deliver()['action'], 'reconcile')
                self.assertEqual(self.events, ['lookup'])

    def test_send_exception_or_missing_receipt_marks_unknown_without_retry(self):
        for effect in (OSError('transport failed'), None, '', False, {'id': 'not-a-receipt'}):
            with self.subTest(effect=effect):
                self.journal.rows.clear(); self.events.clear(); self.share._send.reset_mock()
                self.share._send.side_effect = effect if isinstance(effect, Exception) else None
                self.share._send.return_value = effect
                plan = self.deliver()
                self.assertEqual(plan['action'], 'reconcile')
                self.assertTrue(plan['dispatched'])
                self.share._send.assert_called_once()
                self.assertEqual(self.events, ['lookup', 'begin', 'mark_unknown'])
                self.assertEqual(self.deliver()['action'], 'reconcile')
                self.share._send.assert_called_once()

    def test_confirm_failure_keeps_send_unknown_and_never_returns_success(self):
        with patch.object(self.journal, 'confirm', side_effect=OSError):
            self.assertEqual(self.deliver()['action'], 'reconcile')
        self.assertEqual(self.deliver()['action'], 'reconcile')
        self.share._send.assert_called_once()
        self.assertEqual(self.journal.lookup(self.binding)['status'], 'unknown')

    def test_atomic_begin_race_never_sends_and_marks_unknown(self):
        with patch.object(self.journal, 'begin', side_effect=FileExistsError):
            self.assertEqual(self.deliver()['action'], 'reconcile')
        self.share._send.assert_not_called()
        self.assertIn('mark_unknown', self.events)

    def test_missing_authority_or_journal_never_sends(self):
        for field in ('release_authority', 'receipt_journal'):
            with self.subTest(field=field):
                with patch.object(self.host, field, None):
                    plan = self.deliver()
                self.assertIn(plan['action'], ('refused', 'reconcile'))
                self.share._send.assert_not_called()


class ExportAndDownloadCallerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.store = SnapshotStore(self.root)
        self.raw = json.dumps({'events': [{'tStartMs': 1000, 'dDurationMs': 2000,
                                          'segs': [{'utf8': 'B13 subtitle'}]}]}).encode()
        self.source = self.file(self.raw, 'application/json')
        self.asset = self.file(b'image bytes', 'image/png')
        self.authority = StoreShareAuthority(self.store)
        self.host = LinkHost.__new__(LinkHost)
        self.host.release_authority = self.authority
        self.host.receipt_journal = FakeReceipts()
        self.host.article_node = None
        self.provider = SimpleNamespace(fetcher=SimpleNamespace(deadline=None),
            validated_assets={'mapped-image': dict(sha256=self.asset['sha256'])})
        self.parsed = dict(source='fixture', source_snapshot_sha256=self.source['sha256'],
            assets=[dict(candidate_id='image1', asset_id='asset1', role='content', kind='image')])
        self.module = SimpleNamespace(render_offline=Mock(return_value=dict(
            html='<p>source</p><img src="assets/asset1.png">', missing_asset_ids=[])))
        self.complete = dict(required=['media'], missing_reasons=[], media=dict(expected=1))

    def file(self, raw, mime):
        digest = hashlib.sha256(raw).hexdigest()
        material = dict(kind='original', sha256=digest, source_ref={'access': 'public'})
        path = self.root / digest; path.write_bytes(raw)
        meta = self.store.create_file(path, dict(material_ref=material, content_type=mime), NOW)
        return dict(snapshot_id=meta['snapshot_id'], sha256=digest, size_bytes=len(raw),
                    mime=mime, material_ref=material)

    def subtitles(self):
        return self.host._export_subtitles(self.store, self.source, 'youtube')

    def offline(self):
        return self.host._assemble_offline(self.module, self.parsed, self.complete, self.provider,
            {'mapped-image': self.asset}, {'image1': 'mapped-image'}, self.store, self.source)

    def download(self):
        url, _ = signer.download_url('https://fixture.invalid', SECRET, self.source['snapshot_id'], NOW)
        path = urlsplit(url)
        handler = SimpleNamespace(snapshot_id=self.source['snapshot_id'])
        binding, authority = fake_download_context(self.authority)(handler)
        return download_server.download_response_guarded(self.store, SECRET, path.path+'?'+path.query,
                                                         NOW, binding=binding, authority=authority)

    def test_subtitles_positive_has_exact_source_binding(self):
        results = self.subtitles()
        self.assertEqual({r['format'] for r in results}, {'srt', 'vtt'})
        self.assertTrue(all('B13 subtitle' in r['text'] for r in results))
        binding = self.authority.bindings[-1]
        self.assertEqual((binding.operation, binding.snapshot_id, binding.content_sha256),
                         ('export', self.source['snapshot_id'], self.source['sha256']))
        self.assertGreaterEqual(len(self.authority.calls), 3)

    def test_offline_positive_binds_source_and_mapped_candidate_asset(self):
        html, bundle, complete = self.offline()
        self.assertIn(b'source', html)
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            self.assertEqual(archive.read('assets/asset1.png'), b'image bytes')
        self.assertEqual(complete['offline_resource_count'], 1)
        self.assertEqual({b.snapshot_id for b in self.authority.calls},
                         {self.source['snapshot_id'], self.asset['snapshot_id']})
        self.assertTrue(all(b.operation == 'export' for b in self.authority.calls))

    def test_download_positive(self):
        status, _, raw = self.download()
        self.assertEqual((status, raw), (200, self.raw))
        self.assertEqual(len(self.authority.calls), 2)

    def test_deny_unknown_revocation_stale_epoch_all_refuse_and_zero_send(self):
        share = SimpleNamespace(channels={'link': (object(), 'fixed')}, _send=Mock())
        for mode in ('deny', 'revocation_none', 'stale_epoch'):
            with self.subTest(mode=mode):
                self.authority.allowed = mode != 'deny'
                self.authority.revocation = None if mode == 'revocation_none' else False
                self.authority.epoch = 'e2' if mode == 'stale_epoch' else 'e1'
                self.authority.binding_epoch = 'e1'
                with self.assertRaises(PermissionError): self.subtitles()
                with self.assertRaises(PermissionError): self.offline()
                self.assertEqual(self.download()[0], 403)
                plan = self.host._deliver(share, 'link', {}, self.source['snapshot_id'], 'original-uuid')
                self.assertEqual(plan['action'], 'refused')
                share._send.assert_not_called()
                self.module.render_offline.assert_not_called()

    def test_fake_allowed_false_cannot_grant_export_or_download(self):
        denied = FakeShareAuthority(allowed=False)
        for operation in ('export', 'download'):
            binding = denied.binding_for(self.source['snapshot_id'], operation=operation)
            with self.assertRaises(PermissionError): require_current(denied, binding, operation=operation)

    def test_epoch_changes_during_subtitle_derivation_and_offline_render_are_rechecked(self):
        from adapters.link_intake import youtube_auxiliary
        derive = youtube_auxiliary.derive_subtitle
        def rotate(*args, **kwargs):
            result = derive(*args, **kwargs); self.authority.epoch = 'e2'
            return result
        with patch.object(youtube_auxiliary, 'derive_subtitle', side_effect=rotate):
            with self.assertRaises(PermissionError): self.subtitles()
        self.authority.epoch = 'e1'
        def render(*args, **kwargs):
            self.authority.epoch = 'e2'
            return dict(html='<p>source</p>', missing_asset_ids=[])
        self.module.render_offline.side_effect = render
        with self.assertRaises(PermissionError): self.offline()

    def test_asset_specific_denial_prevents_offline_export(self):
        authorize = self.authority.authorize
        self.authority.authorize = lambda binding: binding.snapshot_id != self.asset['snapshot_id'] and authorize(binding)
        with self.assertRaises(PermissionError): self.offline()
        self.module.render_offline.assert_not_called()

    def test_download_epoch_change_during_payload_returns_403(self):
        payload = self.store.payload
        def rotate(sid):
            result = payload(sid); self.authority.epoch = 'e2'
            return result
        with patch.object(self.store, 'payload', side_effect=rotate):
            self.assertEqual(self.download()[0], 403)

    def test_unwired_host_exports_fail_closed(self):
        self.host.release_authority = None
        with self.assertRaises(PermissionError): self.subtitles()
        with self.assertRaises(PermissionError): self.offline()

    def test_configured_handler_context_failure_is_403_without_legacy_fallback(self):
        url, _ = signer.download_url('https://fixture.invalid', SECRET, self.source['snapshot_id'], NOW)
        path = urlsplit(url)
        for context in (fake_download_context(self.authority), Mock(side_effect=OSError)):
            handler_type = download_server.make_http_handler(self.store, SECRET, now=lambda: NOW,
                                                              download_context=context)
            handler = handler_type.__new__(handler_type)
            handler.path, handler.snapshot_id = path.path+'?'+path.query, self.source['snapshot_id']
            handler.wfile = io.BytesIO()
            handler.send_response, handler.send_header, handler.end_headers = Mock(), Mock(), Mock()
            self.authority.allowed = False
            with patch.object(download_server, 'download_response', side_effect=AssertionError('legacy fallback')):
                handler._download()
            handler.send_response.assert_called_once_with(403)
            self.assertNotIn(self.raw, handler.wfile.getvalue())


class MainAssemblyTests(unittest.TestCase):
    def setUp(self):
        self.svc = SimpleNamespace(store=SimpleNamespace(root=Path('/fixture/share/snapshots')),
            channels={'link': (object(), 'fixed-chat')}, link_host=SimpleNamespace(), gc=Mock())
        self.env = {'ASSISTHUB_CORE_SOCKET': '/fixture/core.sock', 'SHARE_INTAKE_SOCKET': '/fixture/share.sock',
                    'SHARE_INTAKE_PRINCIPAL': 'configured-owner'}
        self.module = ModuleType('adapters.share_intake.release_authority')
        self.state = SimpleNamespace(revocation=Mock(return_value=False))
        self.authority = FakeShareAuthority()
        self.journal = FakeReceipts()
        self.context = Mock()
        self.module.ShareAuthorityState = Mock(return_value=self.state)
        self.module.ShareReleaseAuthority = Mock(return_value=self.authority)
        self.module.ShareReceiptJournal = Mock(return_value=self.journal)
        self.module.make_download_context = Mock(return_value=self.context)

    def run_main(self, command='serve', module=True):
        entry = self.module if module else None
        with patch.dict(sys.modules, {'adapters.share_intake.release_authority': entry}), \
                patch.dict(daemon.os.environ, self.env, clear=True), \
                patch.object(daemon.service, 'build', return_value=self.svc), \
                patch.object(daemon, '_channels', return_value={}), \
                patch.object(download_server, 'serve') as serve, \
                patch('sys.stderr', new_callable=io.StringIO):
            result = daemon.main([command])
        return result, serve

    def test_constructs_frozen_ports_fixed_channels_gc_and_download_context(self):
        result, serve = self.run_main()
        self.assertEqual(result, 0)
        self.module.ShareAuthorityState.assert_called_once_with(Path('/fixture/share/authority'),
                                                                principal='configured-owner')
        self.module.ShareReleaseAuthority.assert_called_once_with(self.state, store=self.svc.store,
                                                                   channels={'link': 'fixed-chat'})
        self.module.ShareReceiptJournal.assert_called_once_with(Path('/fixture/share/receipts'))
        self.module.make_download_context.assert_called_once_with(self.svc.store, self.authority)
        self.assertIs(self.svc.revocation_query, self.state.revocation)
        self.assertIs(self.svc.link_host.release_authority, self.authority)
        self.assertIs(self.svc.link_host.receipt_journal, self.journal)
        serve.assert_called_once_with(self.svc, '/fixture/share.sock', 8791, download_context=self.context)

    def test_missing_real_module_never_starts_legacy_serve_or_gc(self):
        for command in ('serve', 'gc'):
            result, serve = self.run_main(command, module=False)
            self.assertEqual(result, 1)
            serve.assert_not_called(); self.svc.gc.assert_not_called()

    def test_missing_configured_owner_or_download_context_never_starts(self):
        self.env.pop('SHARE_INTAKE_PRINCIPAL')
        result, serve = self.run_main()
        self.assertEqual(result, 1); serve.assert_not_called()
        self.env['SHARE_INTAKE_PRINCIPAL'] = 'configured-owner'
        self.module.make_download_context.return_value = None
        result, serve = self.run_main()
        self.assertEqual(result, 1); serve.assert_not_called()


class LocalHostConsumerTests(unittest.TestCase):
    """Real fetch/adopt/derive/create pipeline without sandbox-blocked sockets."""
    def exercise(self, mode='allow', *, backend=None):
        from assisthub_core.store import Store
        from adapters.link_intake.fetch import SecureFetcher
        from adapters.link_intake.tests.test_provider_chatgpt import Transport, Response
        from adapters.link_intake.tests.test_x_acquisition import raw, ID
        from adapters.share_intake.service import ShareIntake
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        stage = root / 'stage'; stage.mkdir(mode=0o700)
        core_store = Store(root / 'db', root / 'blobs'); self.addCleanup(core_store.close)
        case = self
        class CorePort:
            def service(self, domain, operation, args):
                case.assertEqual((domain, operation), ('materials', 'adopt_original'))
                return core_store.adopt_original(stage, **args)
        snapshots = SnapshotStore(root / 'cache')
        authority = StoreShareAuthority(snapshots, allowed=mode != 'deny')
        if mode == 'revocation_none': authority.revocation = None
        if mode == 'stale_epoch': authority.epoch, authority.binding_epoch = 'e2', 'e1'
        journal = FakeReceipts()
        transport = Transport(); transport.responses.append(Response(raw(), headers={'content-type': 'application/json'}))
        host = LinkHost(SecureFetcher(stage, resolver=lambda *a: ('93.184.216.34',), transport=transport),
            CorePort(), root / 'blobs', root / 'refs', release_authority=authority, receipt_journal=journal,
            media_backend=backend(stage) if backend else None)
        sink = SimpleNamespace(send_card=Mock(side_effect=lambda chat, card, key: 'local:' + key))
        share = ShareIntake(snapshots, SECRET, 'https://fixture.invalid', None,
            channels={'link': (sink, 'fixed-chat')}, link_host=host)
        url = 'https://www.youtube.com/watch?v=jNQXAC9IVRw' if backend else 'https://x.com/fixture/status/' + ID
        out = host.create(url, 'link', share)
        return out, share, authority, journal, sink

    def test_actual_host_wires_original_document_canonical_and_offline_outputs(self):
        out, share, authority, journal, sink = self.exercise()
        self.assertEqual(out['status'], 'ok', out)
        self.assertTrue(out['cards_delivered'])
        representations = {f.get('representation') for f in out['files']}
        self.assertTrue({'derived_document', 'derived_canonical', 'derived_offline', 'derived_bundle'} <= representations)
        self.assertEqual(sink.send_card.call_count, len(out['files']))
        for file in out['files']:
            binding = next(b for b in authority.bindings if b.snapshot_id == file['snapshot_id'] and b.operation == 'deliver')
            self.assertEqual(binding.content_sha256, file['sha256'])
            self.assertEqual(binding.idempotency_key, 'si-dl-' + file['snapshot_id'])
            self.assertEqual(binding.destination, 'fixed-chat')
            row = journal.lookup(binding)
            self.assertEqual(row['status'], 'confirmed')
            if file.get('representation') in ('derived_offline', 'derived_bundle'):
                meta = share.store.read_json(file['snapshot_id'], 'meta.json')
                self.assertEqual(binding.material_ref, meta['derived_from'])
        self.assertTrue(any(b.operation == 'export' for b in authority.calls))

    def test_actual_host_denials_produce_zero_sends_and_download_403(self):
        for mode in ('deny', 'revocation_none', 'stale_epoch'):
            with self.subTest(mode=mode):
                out, share, authority, journal, sink = self.exercise(mode)
                self.assertTrue(out['files'])
                self.assertFalse(out['cards_delivered'])
                sink.send_card.assert_not_called()
                self.assertFalse(journal.rows)
                self.assertNotIn('derived_bundle', {f.get('representation') for f in out['files']})
                for file in out['files']:
                    parts = urlsplit(file['download_url'])
                    b = authority.binding_for(file['snapshot_id'], operation='download')
                    self.assertEqual(download_server.download_response_guarded(share.store, share.secret,
                        parts.path+'?'+parts.query, datetime.now(timezone.utc), binding=b, authority=authority)[0], 403)

    def test_media_generated_records_and_native_subtitles_share_the_delivery_gate(self):
        from adapters.link_intake.media_backend import MediaBackend, clean_metadata
        class SubtitleBackend(MediaBackend):
            def run(self, url, source, task, *, deadline=None):
                raw = json.dumps({'events': [{'tStartMs': 1000, 'dDurationMs': 2000,
                                              'segs': [{'utf8': 'MEDIA_SUBTITLE'}]}]}).encode()
                (task / 'subtitle.json').write_bytes(raw)
                (task / 'metadata.json').write_text(json.dumps(clean_metadata(
                    {'id': 'jNQXAC9IVRw', 'title': 'Fixture'}, url)))
                return dict(phases=[], status='ok', representation='subtitles', captured_manifest=dict(
                    source_snapshot_sha256=None, expected={'text': 1, 'media': 0, 'attachments': None},
                    artifacts=[dict(axis='text', role='original', kind='text', mime='application/json',
                        filename='subtitle.json', bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest(),
                        decode_status='ok', content_kind='native_subtitle', source='youtube',
                        source_id='jNQXAC9IVRw', language='en', origin='native', cue_count=1)]))
        for mode in ('allow', 'deny', 'revocation_none', 'stale_epoch'):
            with self.subTest(mode=mode):
                out, share, authority, journal, sink = self.exercise(mode, backend=SubtitleBackend)
                representations = {f.get('representation') for f in out['files']}
                self.assertTrue({'derived_metadata', 'derived_manifest'} <= representations, out)
                if mode == 'allow':
                    self.assertIn('derived_subtitle', representations)
                    self.assertEqual(sink.send_card.call_count, 5)
                    self.assertEqual(len(journal.rows), 5)
                    for file in out['files']:
                        b = next(b for b in authority.bindings if b.operation == 'deliver'
                                 and b.snapshot_id == file['snapshot_id'])
                        self.assertEqual(b.content_sha256, file['sha256'])
                        self.assertEqual(journal.lookup(b)['status'], 'confirmed')
                else:
                    sink.send_card.assert_not_called()
                    self.assertFalse(out['cards_delivered'])
                    self.assertFalse(journal.rows)
