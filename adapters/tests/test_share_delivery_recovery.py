"""Local authority/receipt fixtures: never evidence of a real send or Core grant."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import io
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
import zipfile

from adapters.share_intake import content_export, download_server, signer
from adapters.share_intake.cache import SnapshotStore

NOW = datetime(2026, 10, 18, tzinfo=timezone.utc)
SECRET = b'fixture-only-key-not-a-real-credential'
RAW = b'original bytes'
SHA = hashlib.sha256(RAW).hexdigest()
MATERIAL = dict(kind='original', sha256=SHA, revision='r1',
                source_ref={'surface': 'fixture', 'access': 'private'})


class UnwiredReleaseTests(unittest.TestCase):
    def test_old_signature_and_restored_cache_do_not_grant_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SnapshotStore(Path(tmp).resolve())
            meta = store.create(RAW, {}, NOW)
            url, _ = signer.download_url('https://fixture.invalid', SECRET, meta['snapshot_id'], NOW)
            parts = urlsplit(url)
            status, _, body = download_server.download_response_guarded(
                SnapshotStore(tmp), SECRET, parts.path + '?' + parts.query, NOW, binding=None, authority=None)
            self.assertEqual(status, 403)
            self.assertNotIn(RAW, body)

    def test_old_adopted_object_does_not_grant_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SnapshotStore(Path(tmp).resolve())
            source = Path(tmp) / 'source'; source.write_bytes(RAW)
            meta = store.create_file(source, {'material_ref': MATERIAL}, NOW)
            file = dict(snapshot_id=meta['snapshot_id'], material_ref=MATERIAL,
                        sha256=SHA, size_bytes=len(RAW))
            with self.assertRaises(PermissionError):
                content_export.read_adopted_snapshot_guarded(store, file, binding=None, authority=None)


class FixtureAuthority:
    """Explicit exact decision fixture, never a production authority substitute."""
    def __init__(self, binding):
        self.binding = binding
        self.allowed = True
        self.calls = []

    def authorize(self, binding):
        self.calls.append(binding)
        return self.allowed and binding == self.binding


class FixtureReceipts:
    """Canonical synthetic port, kept outside the cache being rolled back."""
    def __init__(self, row):
        self.row = deepcopy(row)
        self.lookups = []

    def lookup(self, binding):
        self.lookups.append(binding)
        return deepcopy(self.row)


class FixtureSender:
    """Counts a synthetic transport call whose outcome is deliberately unknown."""
    def __init__(self, receipts):
        self.receipts = receipts
        self.calls = []

    def send(self, binding, payload):
        self.calls.append((binding, payload))
        self.receipts.row = dict(status='unknown', binding=binding.to_dict())
        return None


class FixtureDeliveryConsumer:
    """Proposed host wiring, NOT the current link_host or an atomic dispatcher.

    A late result re-enters the B13 receipt/authority ports; an earlier ready
    plan is never reusable permission. No real transport or receipt is used.
    """
    def __init__(self, binding, authority, receipts, sender):
        self.binding, self.authority = binding, authority
        self.receipts, self.sender = receipts, sender

    def complete(self, payload):
        from adapters.share_intake.delivery_recovery import recovery_plan, require_current
        plan = recovery_plan(self.binding, receipts=self.receipts, authority=self.authority)
        if plan['action'] != 'ready':
            return plan
        # ready is only a decision; the host must check again at dispatch.
        try:
            require_current(self.authority, self.binding, operation=self.binding.operation)
        except PermissionError:
            return dict(action='refused', dispatched=False, receipt=None)
        self.sender.send(self.binding, payload)
        return recovery_plan(self.binding, receipts=self.receipts, authority=self.authority)


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        from adapters.share_intake.delivery_recovery import ReleaseBinding
        self.Binding = ReleaseBinding
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.store = SnapshotStore(Path(self.tmp.name).resolve())
        source = Path(self.tmp.name) / 'source'; source.write_bytes(RAW)
        self.meta = self.store.create_file(source, dict(material_ref=deepcopy(MATERIAL),
            display_filename='source.txt', content_type='text/plain'), NOW)
        self.file = dict(snapshot_id=self.meta['snapshot_id'], material_ref=deepcopy(MATERIAL),
                         sha256=SHA, size_bytes=len(RAW))
        self.download = self.binding('download')
        self.export = self.binding('export')
        self.authority = FixtureAuthority(self.download)
        url, _ = signer.download_url('https://fixture.invalid', SECRET, self.meta['snapshot_id'], NOW)
        parts = urlsplit(url); self.path = parts.path + '?' + parts.query

    def binding(self, operation, **fields):
        return self.Binding(material_ref=deepcopy(MATERIAL), principal='owner', operation=operation,
            epoch='e1', snapshot_id=self.meta['snapshot_id'], content_sha256=SHA, **fields)

    def get(self, binding=None, authority=None, path=None):
        return download_server.download_response_guarded(self.store, SECRET, path or self.path, NOW,
            binding=binding or self.download, authority=authority or self.authority)

    def read(self, binding=None, authority=None):
        return content_export.read_adopted_snapshot_guarded(self.store, self.file,
            binding=binding or self.export, authority=authority or FixtureAuthority(self.export))

    def test_current_download_and_export_preserve_bytes_type_and_attachment(self):
        status, headers, body = self.get()
        self.assertEqual((status, headers['Content-Type'], body), (200, 'text/plain', RAW))
        self.assertIn('attachment;', headers['Content-Disposition'])
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertEqual(len(self.authority.calls), 2)
        self.assertEqual(self.read(), RAW)

    def test_guarded_entrypoints_require_explicit_binding_and_authority_before_payload(self):
        parsed = dict(assets=[], source='fixture', source_snapshot_sha256=SHA)
        complete = dict(required=['text'], missing_reasons=[], media=dict(expected=0))
        provider = SimpleNamespace(fetcher=SimpleNamespace(deadline=None), validated_assets={})
        module = SimpleNamespace(render_offline=lambda *a, **k: dict(html='body', missing_asset_ids=[]))
        calls = [
            (download_server.download_response_guarded, (self.store, SECRET, self.path, NOW), self.download),
            (content_export.read_adopted_snapshot_guarded, (self.store, self.file), self.export),
            (content_export.adopted_subtitles_guarded, (self.store, self.file, 'youtube'), self.export),
            (content_export.assemble_offline_guarded,
                (module, parsed, complete, provider, {}, {}, self.store), self.export),
        ]
        with patch.object(self.store, 'payload') as payload, patch.object(content_export.os, 'read') as read:
            for function, args, binding in calls:
                with self.subTest(entrypoint=function.__name__):
                    for context in ({}, {'binding': binding}, {'authority': FixtureAuthority(binding)}):
                        with self.assertRaises(TypeError): function(*args, **context)
                    for context in (dict(binding=None, authority=FixtureAuthority(binding)),
                                    dict(binding=binding, authority=None)):
                        if function is download_server.download_response_guarded:
                            status, _, body = function(*args, **context)
                            self.assertEqual(status, 403)
                            self.assertNotIn(RAW, body)
                        else:
                            with self.assertRaises(PermissionError): function(*args, **context)
            payload.assert_not_called()
            read.assert_not_called()

    def test_binding_is_immutable_and_detached_from_material_input(self):
        material = deepcopy(MATERIAL)
        binding = self.Binding(material_ref=material, principal='owner', operation='export',
            epoch='e1', snapshot_id=self.meta['snapshot_id'], content_sha256=SHA)
        material['revision'] = 'edited'
        binding.material_ref['source_ref']['access'] = 'public'
        self.assertEqual(binding.material_ref, MATERIAL)
        with self.assertRaises(AttributeError): binding.epoch = 'e2'

    def test_exact_material_json_types_and_invalid_contexts_are_not_coerced(self):
        from adapters.share_intake.delivery_recovery import require_current
        material = dict(MATERIAL, selected=True)
        binding = self.export.with_changes(material_ref=material)
        with self.assertRaises(PermissionError):
            require_current(FixtureAuthority(binding), binding, operation='export',
                material_ref=dict(MATERIAL, selected=1))
        for fields in (dict(epoch=''), dict(principal=''), dict(snapshot_id='../x'),
                       dict(content_sha256='bad'), dict(material_ref={1: 'not-a-json-key'}),
                       dict(material_ref={'value': float('nan')})):
            with self.subTest(fields=fields):
                with self.assertRaises(ValueError): self.export.with_changes(**fields)

    def test_wrong_principal_material_operation_epoch_snapshot_digest_rejected(self):
        changes = [dict(principal='other'), dict(material_ref=dict(MATERIAL, revision='r2')),
            dict(operation='export'), dict(epoch='e2'), dict(snapshot_id='si_'+'0'*16),
            dict(content_sha256='0'*64)]
        for fields in changes:
            with self.subTest(fields=fields):
                changed = self.download.with_changes(**fields)
                self.assertEqual(self.get(binding=changed)[0], 403)
        # Even an authority saying True cannot cross a byte boundary with the wrong intent.
        always = SimpleNamespace(authorize=lambda binding: True)
        for fields in changes[1:3] + changes[4:]:
            with self.subTest(always=fields):
                self.assertEqual(self.get(binding=self.download.with_changes(**fields), authority=always)[0], 403)

    def test_revocation_and_epoch_change_are_fresh_and_scoped(self):
        self.assertEqual(self.get()[0], 200)
        self.authority.allowed = False
        self.assertEqual(self.get()[0], 403)
        fresh = self.download.with_changes(epoch='e2')
        self.authority = FixtureAuthority(fresh)
        self.assertEqual(self.get()[0], 403)
        self.assertEqual(self.get(binding=fresh)[0], 200)
        self.assertEqual(self.read(), RAW)  # unrelated current export context remains valid

    def test_real_cache_directory_restore_cannot_revive_download_export_or_delivery(self):
        from adapters.share_intake.delivery_recovery import recovery_plan
        delivery = self.binding('deliver', destination='fixed-current-chat',
                                idempotency_key='same-original-request')
        export_authority = FixtureAuthority(self.export)
        delivery_authority = FixtureAuthority(delivery)
        receipts = FixtureReceipts(dict(status='absent', binding=delivery.to_dict()))
        absent = deepcopy(receipts.row)
        # Include a cached old intent/absence row, not just metadata fabricated
        # after revocation. Canonical authority and receipts remain external.
        self.store.write_json(self.meta['snapshot_id'], 'delivery-fixture.json', receipts.row)
        self.assertEqual(self.get()[0], 200)
        self.assertEqual(self.read(authority=export_authority), RAW)
        self.assertEqual(recovery_plan(delivery, receipts=receipts,
            authority=delivery_authority)['action'], 'ready')
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = Path(tmp) / 'whole-cache'
            shutil.copytree(self.store.root, snapshot)
            original_files = {p.relative_to(snapshot): p.read_bytes()
                              for p in snapshot.rglob('*') if p.is_file()}
            for transition in ('revoked', 'epoch_advanced'):
                # Independent external ports for each rollback scenario.
                receipts = FixtureReceipts(absent)
                sender = FixtureSender(receipts)
                for authority, binding in ((self.authority, self.download),
                        (export_authority, self.export), (delivery_authority, delivery)):
                    authority.allowed = transition != 'revoked'
                    authority.binding = binding.with_changes(epoch='e2') if transition == 'epoch_advanced' else binding
                # A whole-directory replacement really rolls local state back.
                self.store.write_json(self.meta['snapshot_id'], 'post-revocation.json', {'revoked': True})
                shutil.rmtree(self.store.root)
                shutil.copytree(snapshot, self.store.root)
                self.store = SnapshotStore(Path(self.tmp.name).resolve())
                restored_files = {p.relative_to(self.store.root): p.read_bytes()
                                  for p in self.store.root.rglob('*') if p.is_file()}
                self.assertEqual(restored_files, original_files)
                self.assertEqual(self.store.payload(self.meta['snapshot_id'])[0], RAW)
                cached = self.store.read_json(self.meta['snapshot_id'], 'delivery-fixture.json')
                self.assertEqual(cached, receipts.row)
                with self.subTest(transition=transition, release='download'):
                    self.assertEqual(self.get()[0], 403)
                with self.subTest(transition=transition, release='export'):
                    with self.assertRaises(PermissionError):
                        self.read(authority=export_authority)
                with self.subTest(transition=transition, release='delivery'):
                    consumer = FixtureDeliveryConsumer(delivery, delivery_authority, receipts, sender)
                    result = consumer.complete(RAW)
                    self.assertEqual(len(sender.calls), 0)
                    self.assertEqual(result['action'], 'refused')
                    self.assertEqual(receipts.row, absent)

    def test_authority_errors_truthy_values_and_missing_port_fail_closed(self):
        def unavailable(binding): raise OSError('fixture disconnected')
        for value in (1, 'yes', {'allowed': True}, None):
            authority = SimpleNamespace(authorize=lambda binding, value=value: value)
            self.assertEqual(self.get(authority=authority)[0], 403)
        self.assertEqual(self.get(authority=SimpleNamespace(authorize=unavailable))[0], 403)
        with self.assertRaises(PermissionError):
            self.read(authority=SimpleNamespace(authorize=unavailable))
        with self.assertRaises(PermissionError):
            content_export.read_adopted_snapshot_guarded(self.store, self.file, binding=self.export, authority=None)

    def test_revocation_during_payload_read_blocks_download_and_export(self):
        original = self.store.payload
        def revoke(sid):
            result = original(sid); self.authority.allowed = False; return result
        with patch.object(self.store, 'payload', side_effect=revoke):
            self.assertEqual(self.get()[0], 403)
        export_authority = FixtureAuthority(self.export)
        real_read = content_export.os.read
        def revoke_export(fd, size):
            result = real_read(fd, size); export_authority.allowed = False; return result
        with patch.object(content_export.os, 'read', side_effect=revoke_export):
            with self.assertRaises(PermissionError): self.read(authority=export_authority)

    def test_metadata_or_bytes_change_during_download_is_not_released(self):
        original = self.store.payload
        def replace_meta(sid):
            data, meta = original(sid)
            meta['material_ref'] = dict(MATERIAL, revision='different')
            return data, meta
        with patch.object(self.store, 'payload', side_effect=replace_meta):
            self.assertEqual(self.get()[0], 403)
        (self.store.root / self.meta['snapshot_id'] / 'original').write_bytes(b'tampered')
        with self.assertRaises(ValueError): self.read()

    def test_export_does_not_accept_download_permission_or_forged_file_identity(self):
        with self.assertRaises(PermissionError): self.read(binding=self.download, authority=self.authority)
        self.file['material_ref']['revision'] = 'other'
        with self.assertRaises(PermissionError): self.read()

    def test_current_export_keeps_nofollow_digest_and_deadline_guards(self):
        import time
        with self.assertRaisesRegex(ValueError, 'request_deadline'):
            content_export.read_adopted_snapshot_guarded(self.store, self.file, binding=self.export,
                authority=FixtureAuthority(self.export), deadline=time.monotonic()-1)
        path = self.store.root / self.meta['snapshot_id'] / 'original'
        path.unlink(); path.symlink_to(Path(self.tmp.name) / 'source')
        with self.assertRaises(OSError): self.read()
        path.unlink(); path.write_bytes(b'changed bytes!')
        with self.assertRaises(ValueError): self.read()

    def test_manual_selected_download_is_explicitly_non_official(self):
        material = deepcopy(MATERIAL); material['source_ref']['provenance'] = 'manual_selected'
        self.store.update_meta(self.meta['snapshot_id'], material_ref=material)
        binding = self.download.with_changes(material_ref=material)
        status, headers, body = self.get(binding=binding, authority=FixtureAuthority(binding))
        self.assertEqual((status, body), (200, RAW))
        self.assertEqual(headers['X-Content-Provenance'], 'manual_selected')
        self.assertEqual(headers['X-Content-Official'], 'false')
        self.assertIn('manual-selected-', headers['Content-Disposition'])

    def test_offline_text_only_bundle_needs_source_export_and_labels_manual_content(self):
        parsed = dict(assets=[], source='fixture', source_snapshot_sha256=SHA)
        complete = dict(required=['text'], missing_reasons=[], media=dict(expected=0))
        provider = SimpleNamespace(fetcher=SimpleNamespace(deadline=None), validated_assets={})
        module = SimpleNamespace(render_offline=lambda *a, **k: dict(html='<p>body</p>', missing_asset_ids=[]))
        args = (module, parsed, complete, provider, {}, {}, self.store)
        with self.assertRaises(PermissionError): content_export.assemble_offline_guarded(*args, binding=None, authority=None)
        material = deepcopy(MATERIAL); material['source_ref']['provenance'] = 'manual_selected'
        binding = self.export.with_changes(material_ref=material)
        html, bundle, result = content_export.assemble_offline_guarded(*args,
            binding=binding, authority=FixtureAuthority(binding))
        self.assertIn(b'not an official source', html)
        self.assertEqual(result['provenance'], 'manual_selected')
        self.assertIs(result['official'], False)
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            self.assertEqual(archive.read('index.html'), html)

    def test_bundle_keeps_asset_file_manual_provenance_when_bindings_are_unmarked(self):
        asset = dict(candidate_id='c1', asset_id='image1', role='content', kind='image')
        parsed = dict(assets=[asset], source='fixture', source_snapshot_sha256=SHA)
        complete = dict(required=['media'], missing_reasons=[], media=dict(expected=1))
        provider = SimpleNamespace(fetcher=SimpleNamespace(deadline=None),
            validated_assets={'c1': dict(sha256=SHA)})
        module = SimpleNamespace(render_offline=lambda *a, **k:
            dict(html='<img src="assets/image1.png">', missing_asset_ids=[]))
        material = dict(deepcopy(MATERIAL), provenance='manual_selected')
        file = dict(self.file, mime='image/png', material_ref=material)
        # Isolate label aggregation from the separately tested exact-identity reader.
        # Neither the source nor the asset binding carries the file's marker.
        authority = FixtureAuthority(self.export)
        with patch.object(content_export, 'read_adopted_snapshot_guarded', return_value=RAW) as reader:
            html, bundle, result = content_export.assemble_offline_guarded(
                module, parsed, complete, provider, {'c1': file}, {}, self.store,
                binding=self.export, authority=authority,
                asset_bindings={'c1': self.export})
        reader.assert_called_once_with(self.store, file, deadline=None,
            binding=self.export, authority=authority)
        self.assertEqual(result.get('provenance'), 'manual_selected')
        self.assertIs(result.get('official'), False)
        self.assertIn(b'not an official source', html)
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            self.assertEqual(archive.read('index.html'), html)
            self.assertEqual(archive.read('assets/image1.png'), RAW)

    def test_bundle_checks_source_and_each_asset_again_at_final_release(self):
        asset = dict(candidate_id='c1', asset_id='image1', role='content', kind='image')
        parsed = dict(assets=[asset], source='fixture', source_snapshot_sha256=SHA)
        complete = dict(required=['media'], missing_reasons=[], media=dict(expected=1))
        provider = SimpleNamespace(fetcher=SimpleNamespace(deadline=None),
            validated_assets={'c1': dict(sha256=SHA)})
        module = SimpleNamespace(render_offline=lambda *a, **k:
            dict(html='<img src="assets/image1.png">', missing_asset_ids=[]))
        file = dict(self.file, mime='image/png')
        args = (module, parsed, complete, provider, {'c1': file}, {}, self.store)
        authority = FixtureAuthority(self.export)
        with self.assertRaises(PermissionError):
            content_export.assemble_offline_guarded(*args, binding=self.export, authority=authority)
        html, bundle, result = content_export.assemble_offline_guarded(*args, binding=self.export,
            authority=authority, asset_bindings={'c1': self.export})
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            self.assertEqual(archive.read('assets/image1.png'), RAW)
        self.assertEqual(result['media']['status'], 'complete')
        parsed['source_snapshot_sha256'] = '0'*64
        with self.assertRaises(PermissionError):
            content_export.assemble_offline_guarded(*args, binding=self.export,
                authority=authority, asset_bindings={'c1': self.export})
        parsed['source_snapshot_sha256'] = SHA
        def revoke_after_render(*a, **k):
            authority.allowed = False
            return dict(html='body', missing_asset_ids=[])
        module.render_offline = revoke_after_render
        with self.assertRaises(PermissionError):
            content_export.assemble_offline_guarded(*args, binding=self.export,
                authority=authority, asset_bindings={'c1': self.export})

    def test_subtitle_export_checks_original_and_permission_after_derivation(self):
        import json
        raw = json.dumps({'events': [{'tStartMs': 0, 'dDurationMs': 1000,
                                     'segs': [{'utf8': 'native subtitle'}]}]}).encode()
        sha = hashlib.sha256(raw).hexdigest()
        material = dict(MATERIAL, sha256=sha)
        src = Path(self.tmp.name) / 'subtitle'; src.write_bytes(raw)
        meta = self.store.create_file(src, {'material_ref': material}, NOW)
        file = dict(snapshot_id=meta['snapshot_id'], material_ref=material,
                    sha256=sha, size_bytes=len(raw))
        binding = self.export.with_changes(material_ref=material, snapshot_id=meta['snapshot_id'], content_sha256=sha)
        authority = FixtureAuthority(binding)
        out = content_export.adopted_subtitles_guarded(self.store, file, 'youtube', binding=binding, authority=authority)
        self.assertEqual([row['format'] for row in out], ['srt', 'vtt'])
        self.assertIn('native subtitle', out[0]['text'])
        self.assertEqual(out[0]['source_sha256'], sha)
        from adapters.link_intake.youtube_auxiliary import derive_subtitle
        def revoke(*a, **k):
            result = derive_subtitle(*a, **k); authority.allowed = False; return result
        with patch('adapters.link_intake.youtube_auxiliary.derive_subtitle', side_effect=revoke):
            with self.assertRaises(PermissionError):
                content_export.adopted_subtitles_guarded(self.store, file, 'youtube', binding=binding, authority=authority)

    def test_current_legacy_and_derived_snapshot_formats_keep_their_legal_behavior(self):
        from adapters.share_intake.delivery_recovery import snapshot_material
        for mime, representation in (('application/json', 'derived_manifest'),
                ('text/html', 'derived_offline'), ('application/zip', 'derived_bundle'),
                ('text/plain', 'derived_document'), ('text/markdown', 'derived_markdown')):
            meta = self.store.create(RAW, dict(content_type=mime, representation=representation,
                display_filename='file', derived_from=deepcopy(MATERIAL)), NOW)
            binding = self.download.with_changes(snapshot_id=meta['snapshot_id'],
                material_ref=snapshot_material(meta))
            url, _ = signer.download_url('https://fixture.invalid', SECRET, meta['snapshot_id'], NOW)
            parts = urlsplit(url)
            status, headers, data = self.get(binding=binding, authority=FixtureAuthority(binding),
                path=parts.path+'?'+parts.query)
            self.assertEqual((status, headers['Content-Type'], data), (200, mime, RAW))


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        from adapters.share_intake.delivery_recovery import ReleaseBinding, recovery_plan
        self.plan = recovery_plan
        self.binding = ReleaseBinding(material_ref=deepcopy(MATERIAL), principal='owner', operation='deliver',
            epoch='e1', snapshot_id='si_'+'a'*16, content_sha256=SHA,
            destination='fixed-current-chat', idempotency_key='same-original-request')
        self.authority = FixtureAuthority(self.binding)

    def receipts(self, row): return SimpleNamespace(lookup=lambda binding: deepcopy(row))

    def confirmed(self):
        return dict(status='confirmed', binding=self.binding.to_dict(), receipt_id='transport-old-receipt',
                    message_id='original-message', confirmed_at=NOW.isoformat())

    def test_late_result_after_revocation_or_epoch_advance_has_zero_send_calls(self):
        for transition in ('revoked', 'epoch_advanced'):
            with self.subTest(transition=transition):
                authority = FixtureAuthority(self.binding)
                receipts = FixtureReceipts(dict(status='absent', binding=self.binding.to_dict()))
                sender = FixtureSender(receipts)
                consumer = FixtureDeliveryConsumer(self.binding, authority, receipts, sender)
                # Work was admitted while authorized; its result arrives later.
                self.assertEqual(self.plan(self.binding, receipts=receipts,
                    authority=authority)['action'], 'ready')
                if transition == 'revoked':
                    authority.allowed = False
                else:
                    authority.binding = self.binding.with_changes(epoch='e2')
                result = consumer.complete(RAW)
                self.assertEqual(len(sender.calls), 0)
                self.assertEqual(result['action'], 'refused')
                self.assertIsNone(result['receipt'])
                self.assertEqual(len(receipts.lookups), 2)

    def test_unknown_recovery_only_increments_lookup_and_never_resends(self):
        receipts = FixtureReceipts(dict(status='absent', binding=self.binding.to_dict()))
        sender = FixtureSender(receipts)
        consumer = FixtureDeliveryConsumer(self.binding, self.authority, receipts, sender)
        consumer.complete(RAW)
        self.assertEqual(receipts.row['status'], 'unknown')
        self.assertEqual(len(sender.calls), 1)
        self.assertEqual(len(receipts.lookups), 2)
        authority_calls = len(self.authority.calls)
        unknown = deepcopy(receipts.row)
        for attempt in range(1, 5):
            # A new consumer simulates reopening, preserving the canonical row.
            reopened = FixtureDeliveryConsumer(self.binding, self.authority, receipts, sender)
            result = reopened.complete(RAW)
            self.assertEqual(len(sender.calls), 1)
            self.assertEqual(len(receipts.lookups), 2 + attempt)
            self.assertEqual(result['action'], 'reconcile')
            self.assertFalse(result['dispatched'])
            self.assertIsNone(result['receipt'])
        self.assertEqual(receipts.row, unknown)
        self.assertEqual(len(self.authority.calls), authority_calls)

    def test_confirmed_requires_nonempty_text_receipt_id(self):
        for value in (None, '', ' ', '\t', '\n', True, 1, {}, []):
            with self.subTest(receipt_id=value):
                row = dict(self.confirmed(), receipt_id=value)
                result = self.plan(self.binding, receipts=self.receipts(row), authority=self.authority)
                self.assertEqual(result['action'], 'reconcile')
                self.assertIsNone(result['receipt'])
        row = self.confirmed(); del row['receipt_id']
        self.assertEqual(self.plan(self.binding, receipts=self.receipts(row))['action'], 'reconcile')

    def test_receipt_id_without_confirmed_status_is_not_delivery(self):
        for status in ('unknown', 'accepted', 'pending', 'failed', 'sent', 'absent', None):
            with self.subTest(status=status):
                row = dict(self.confirmed(), status=status)
                result = self.plan(self.binding, receipts=self.receipts(row), authority=self.authority)
                self.assertEqual(result['action'], 'reconcile')
                self.assertIsNone(result['receipt'])

    def test_forged_or_mismatched_confirmed_binding_is_not_delivery(self):
        exact = self.binding.to_dict()
        forged = [(self.binding, value) for value in
                  (None, {}, dict(exact, permission=True), dict(exact, epoch=''),
                   dict(exact, material_ref={}), dict(exact, principal='attacker'))]
        # JSON bool and number are different material identities.
        selected = self.binding.with_changes(material_ref=dict(MATERIAL, selected=True))
        forged.append((selected, dict(selected.to_dict(), material_ref=dict(MATERIAL, selected=1))))
        for requested, binding in forged:
            with self.subTest(recorded_binding=binding):
                row = dict(self.confirmed(), binding=binding)
                result = self.plan(requested,
                    receipts=self.receipts(row), authority=self.authority)
                self.assertEqual(result['action'], 'reconcile')
                self.assertIsNone(result['receipt'])
        row = self.confirmed(); del row['binding']
        self.assertEqual(self.plan(self.binding, receipts=self.receipts(row))['action'], 'reconcile')

    def test_confirmed_receipt_survives_recovery_epoch_revocation_without_new_send(self):
        row = self.confirmed(); before = deepcopy(row)
        fresh = self.binding.with_changes(epoch='restored-e2')
        self.authority.allowed = False
        for _ in range(2):
            result = self.plan(fresh, receipts=self.receipts(row), authority=self.authority)
            self.assertEqual(result['action'], 'report_confirmed')
            self.assertEqual(result['receipt'], row)
            self.assertFalse(result['dispatched'])
            result['receipt']['message_id'] = 'caller-edit'
        self.assertEqual(row, before)
        self.assertEqual(self.authority.calls, [])

    def test_unknown_accepted_pending_errors_and_missing_lookup_never_ready(self):
        for status in ('unknown', 'accepted', 'pending', 'failed', 'sent', None):
            result = self.plan(self.binding,
                receipts=self.receipts(dict(status=status, binding=self.binding.to_dict())), authority=self.authority)
            self.assertEqual(result['action'], 'reconcile')
            self.assertFalse(result['dispatched'])
        for row in (None, {}, True, {'status': 'confirmed'}, {'status': 'absent'}):
            self.assertEqual(self.plan(self.binding, receipts=self.receipts(row), authority=self.authority)['action'], 'reconcile')
        self.assertEqual(self.plan(self.binding, authority=self.authority)['action'], 'reconcile')
        def unavailable(binding): raise OSError('receipt store disconnected')
        self.assertEqual(self.plan(self.binding, receipts=SimpleNamespace(lookup=unavailable),
                                   authority=self.authority)['action'], 'reconcile')
        self.assertEqual(self.authority.calls, [])

    def test_absence_cannot_hide_existing_transport_evidence(self):
        row = dict(status='absent', binding=self.binding.to_dict(), receipt_id='old-confirmed-send')
        self.assertEqual(self.plan(self.binding, receipts=self.receipts(row), authority=self.authority)['action'], 'reconcile')

    def test_only_exact_authoritative_absence_and_current_external_permission_is_ready(self):
        row = dict(status='absent', binding=self.binding.to_dict())
        port = self.receipts(row)
        result = self.plan(self.binding, receipts=port, authority=self.authority)
        self.assertEqual(result['action'], 'ready')
        self.assertFalse(result['dispatched'])
        self.authority.allowed = False
        self.assertEqual(self.plan(self.binding, receipts=port, authority=self.authority)['action'], 'refused')
        self.assertEqual(self.plan(self.binding.with_changes(epoch='e2'), receipts=port,
                                  authority=FixtureAuthority(self.binding.with_changes(epoch='e2')))['action'], 'reconcile')

    def test_publish_needs_its_own_fresh_permission_and_keeps_confirmed_identity(self):
        binding = self.binding.with_changes(operation='publish')
        absent = dict(status='absent', binding=binding.to_dict())
        self.assertEqual(self.plan(binding, receipts=self.receipts(absent), authority=self.authority)['action'], 'refused')
        self.assertEqual(self.plan(binding, receipts=self.receipts(absent),
            authority=FixtureAuthority(binding))['action'], 'ready')
        confirmed = dict(self.confirmed(), binding=binding.to_dict())
        result = self.plan(binding.with_changes(epoch='new'), receipts=self.receipts(confirmed))
        self.assertEqual(result['action'], 'report_confirmed')
        self.assertEqual(result['receipt']['receipt_id'], 'transport-old-receipt')

    def test_absence_does_not_cache_permission_and_has_no_dispatch_side_effect(self):
        port = self.receipts(dict(status='absent', binding=self.binding.to_dict()))
        self.assertEqual(self.plan(self.binding, receipts=port, authority=self.authority)['action'], 'ready')
        self.authority.allowed = False
        self.assertEqual(self.plan(self.binding, receipts=port, authority=self.authority)['action'], 'refused')
        self.assertEqual(len(self.authority.calls), 2)

    def test_confirmed_binding_mismatch_is_not_erased_or_claimed(self):
        row = self.confirmed(); before = deepcopy(row)
        for fields in (dict(principal='other'), dict(material_ref=dict(MATERIAL, revision='other')),
                dict(operation='publish'), dict(destination='other-chat'), dict(idempotency_key='new-request'),
                dict(content_sha256='0'*64), dict(snapshot_id='si_'+'b'*16)):
            result = self.plan(self.binding.with_changes(**fields), receipts=self.receipts(row), authority=self.authority)
            self.assertEqual(result['action'], 'reconcile')
            self.assertIsNone(result['receipt'])
        self.assertEqual(row, before)

    def test_read_or_export_never_becomes_external_delivery(self):
        for operation in ('read', 'download', 'export'):
            if operation == 'read':
                with self.assertRaises(ValueError): self.binding.with_changes(operation=operation)
                continue
            binding = self.binding.with_changes(operation=operation, destination=None, idempotency_key=None)
            row = dict(status='absent', binding=binding.to_dict())
            self.assertEqual(self.plan(binding, receipts=self.receipts(row),
                                      authority=FixtureAuthority(binding))['action'], 'refused')


if __name__ == '__main__':
    unittest.main()
