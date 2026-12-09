"""Inert AI sources on the existing dual-profile Core/daemon/download path."""
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from adapters.capability_contracts import MaterialRef
from adapters.link_intake.fetch import SecureFetcher
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding
from adapters.link_intake.providers import claude_artifact, gemini, claude
from adapters.link_intake.tests.test_provider_claude_artifact import SID, OTHER, URL, EMBED, page, flight
from adapters.link_intake.tests.test_provider_gemini_canvas import canvas_wire
from adapters.link_intake.tests.test_provider_gemini import SID as GEMINI_ID, wire
from adapters.link_intake.tests.test_provider_claude_snapshot import snapshot
from adapters.link_intake.providers.claude import snapshot_url
from adapters.link_intake.tests.test_provider_chatgpt import Transport, Response
from adapters.share_intake.link_host import LinkHost, provider_registry, supported_url, _InvocationAuthority
from adapters.share_intake.document_deriver import NativeDocumentDeriver
from adapters.tests.test_link12_social_host import _SocialIntakeHarness
from adapters.tests.share_authority_fakes import StoreShareAuthority, FakeReceipts


class RichSourceContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve(); self.root.chmod(0o700)
        self.binding = HostBinding('owner', 'task', 'selector')
    def test_actual_host_registry_routes_published_artifact_independently(self):
        transport = Transport(); transport.responses.append(Response(page()))
        fetcher = SecureFetcher(self.root, resolver=lambda *a: ('93.184.216.34',), transport=transport)
        self.addCleanup(fetcher.discard_captures)
        registry = provider_registry(fetcher, EphemeralLocators(self.binding))
        self.assertIn('claude_artifact', registry.providers)
        self.assertTrue(supported_url(EMBED))
        self.assertFalse(registry.providers['claude'].can_handle(URL))
        resolved = registry.resolve(URL, {'capture_original': True})
        self.assertEqual((resolved.source, resolved.kind), ('claude_artifact', 'document'))
        candidate = resolved.candidates[0]
        stage = fetcher.fetch(candidate, EMBED)
        self.assertIsNone(registry.validate_original(resolved, candidate, stage))
        self.assertEqual((self.root / stage.name).read_bytes(), page())
        self.assertEqual([call[0] for call in transport.calls], [EMBED])
        fetcher.discard(stage)
    def material(self, body, source='claude_artifact', source_id=SID, url=URL, mime='text/html'):
        digest = hashlib.sha256(body).hexdigest(); (self.root / digest).write_bytes(body)
        return MaterialRef(source_ref={'source': source, 'source_id': source_id, 'url': url, 'access': 'public'},
            revision=None, sha256=digest, mime=mime, original_name='original.html',
            blob_ref=digest, fetched_at='2026-10-13T00:00:00Z', locators=(), kind='original')
    def test_artifact_deriver_requires_verified_embed_and_keeps_exact_inert_source(self):
        source = 'const Example = () => "中文 `````";\r\n'
        body = page(flight(source)); material = self.material(body)
        deriver = NativeDocumentDeriver(self.root, self.binding, 'local-secretary',
            resolve_original_endpoint=lambda exact: EMBED if exact == material else None)
        out = deriver.derive(material, ('document',), opaque_ref='original:fixed', binding=self.binding, authorize=lambda: True)
        self.assertEqual(out.status, 'partial')
        self.assertEqual(out.data['text'].encode(), claude_artifact.to_markdown(
            claude_artifact.parse_published_artifact(body, SID, EMBED)).encode())
        self.assertEqual(out.data['canonical']['content'].encode(), source.encode())
        self.assertFalse(out.data['canonical']['rendered'])
        self.assertEqual(out.data['completeness']['requested_scope'], 'public_published_artifact')
        for endpoint in (URL, EMBED.replace(SID, OTHER), 'https://evil.example/embed', None):
            with self.subTest(endpoint=endpoint):
                invalid = NativeDocumentDeriver(self.root, self.binding, 'local-secretary',
                    resolve_original_endpoint=lambda exact: endpoint)
                denied = invalid.derive(material, ('document',), opaque_ref='original:fixed', binding=self.binding, authorize=lambda: True)
                self.assertNotIn(denied.status, ('ok', 'partial'))
        absent = NativeDocumentDeriver(self.root, self.binding, 'local-secretary')
        self.assertNotIn(absent.derive(material, ('document',), opaque_ref='original:fixed',
            binding=self.binding, authorize=lambda: True).status, ('ok', 'partial'))
    def test_same_uid_core_consumes_stage_without_losing_verified_endpoint(self):
        # Real Store adoption consumes its stage; the narrow FD adopter instead
        # preserves worker bytes. This pure port check covers the former path.
        from assisthub_core.store import Store
        from adapters.share_intake.cache import SnapshotStore
        from adapters.share_intake.service import ShareIntake
        from adapters.tests.test_link12_chatgpt import LocalSink
        stage = self.root / 'stage'; stage.mkdir(mode=0o700)
        store = Store(self.root / 'db', self.root / 'blobs'); self.addCleanup(store.close)
        class StorePort:
            def service(port, domain, operation, args):
                self.assertEqual((domain, operation), ('materials', 'adopt_original'))
                return store.adopt_original(stage, **args)
        core = StorePort(); transport = Transport(); transport.responses.append(Response(page()))
        snapshots = SnapshotStore(self.root / 'cache')
        host = LinkHost(SecureFetcher(stage, resolver=lambda *a: ('93.184.216.34',), transport=transport),
                        core, self.root / 'blobs', self.root / 'refs',
                        release_authority=StoreShareAuthority(snapshots), receipt_journal=FakeReceipts())
        share = ShareIntake(snapshots, b'x'*32, 'http://127.0.0.1',
            core, channels={'link': (LocalSink(), 'local-link')}, link_host=host)
        out = share.create(URL, 'link')
        markdown = next(file for file in out['files'] if file.get('representation') == 'derived_document')
        self.assertEqual(share.store.payload(markdown['snapshot_id'])[0],
                         claude_artifact.to_markdown(claude_artifact.parse_published_artifact(page(), SID, EMBED)).encode())
        self.assertEqual(out['status'], 'partial')
        self.assertEqual(out['completeness']['source_snapshot_sha256'], hashlib.sha256(page()).hexdigest())
        self.assertEqual(list(stage.iterdir()), [])
        self.assertEqual([call[0] for call in transport.calls], [EMBED])
        from adapters.share_intake.download_server import download_response
        for file in out['files']:
            parts = urlsplit(file['download_url'])
            status, headers, body = download_response(share.store, share.secret,
                parts.path + '?' + parts.query, datetime.now(timezone.utc))
            self.assertEqual(status, 200)
            self.assertEqual(headers['Content-Type'], file['mime'])
            self.assertTrue(headers['Content-Disposition'].startswith('attachment;'))
            if file.get('material_ref'):
                metadata = share.store.read_json(file['snapshot_id'], 'meta.json')
                self.assertEqual(metadata['representation'], 'original_source')
                self.assertFalse(metadata['rendered'])
                self.assertEqual(body, page())
    def test_changed_original_and_identity_cannot_produce_derived_source(self):
        material = self.material(page())
        deriver = NativeDocumentDeriver(self.root, self.binding, 'local-link', resolve_original_endpoint=lambda exact: EMBED)
        for wrong in (replace(material, source_ref={**dict(material.source_ref), 'source_id': OTHER}),
                      replace(material, source_ref={**dict(material.source_ref), 'url': 'https://evil.example/source'})):
            with self.subTest(source=dict(wrong.source_ref)):
                result = deriver.derive(wrong, ('document',), opaque_ref='original:fixed', binding=self.binding, authorize=lambda: True)
                self.assertNotIn(result.status, ('ok', 'partial'))
        (self.root / material.sha256).write_bytes(page(flight('changed')))
        result = deriver.derive(material, ('document',), opaque_ref='original:fixed', binding=self.binding, authorize=lambda: True)
        self.assertNotIn(result.status, ('ok', 'partial'))
    def test_authority_is_rechecked_after_inert_source_is_derived(self):
        material = self.material(page()); active = [True]
        deriver = NativeDocumentDeriver(self.root, self.binding, 'local-link', resolve_original_endpoint=lambda exact: EMBED)
        markdown = claude_artifact.to_markdown
        def revoked(parsed):
            text = markdown(parsed); active[0] = False; return text
        with patch.object(claude_artifact, 'to_markdown', revoked):
            result = deriver.derive(material, ('document',), opaque_ref='original:fixed', binding=self.binding, authorize=lambda: active[0])
        self.assertEqual(result.status, 'needs_authorization')
        self.assertIsNone(result.data)
    def test_canvas_deriver_preserves_complete_variant_records_without_execution(self):
        body = canvas_wire()
        material = self.material(body, source='gemini', source_id=GEMINI_ID,
                                 url='https://gemini.google.com/share/' + GEMINI_ID, mime='text/plain')
        deriver = NativeDocumentDeriver(self.root, self.binding, 'local-link')
        result = deriver.derive(material, ('document',), opaque_ref='original:fixed', binding=self.binding, authorize=lambda: True)
        parsed = gemini.parse_batchexecute(body, GEMINI_ID)
        self.assertEqual(result.status, 'partial')
        self.assertEqual(result.to_dict()['data']['canonical'], parsed)
        self.assertEqual(result.data['text'].encode(), gemini.to_markdown(parsed).encode())
        self.assertEqual(result.data['completeness']['media']['status'], 'unknown')
    def test_ordinary_conversation_derivers_remain_compatible_without_endpoint_callback(self):
        for source, body, source_id, url, parsed, markdown in (
            ('claude', snapshot(), SID, 'https://claude.ai/share/' + SID,
             claude.parse_snapshot(snapshot(), SID), claude.to_markdown),
            ('gemini', wire(), GEMINI_ID, 'https://gemini.google.com/share/' + GEMINI_ID,
             gemini.parse_batchexecute(wire(), GEMINI_ID), gemini.to_markdown)):
            with self.subTest(source=source):
                material = self.material(body, source=source, source_id=source_id, url=url, mime='application/json')
                deriver = NativeDocumentDeriver(self.root, self.binding, 'local-secretary')
                result = deriver.derive(material, ('document',), opaque_ref='original:fixed', binding=self.binding, authorize=lambda: True)
                self.assertEqual(result.to_dict()['data']['canonical'], parsed)
                self.assertEqual(result.data['text'].encode(), markdown(parsed).encode())
                self.assertEqual(result.data['completeness']['requested_scope'], 'public_shared_conversation')


class AIRichHostTests(_SocialIntakeHarness):
    def invoke(self, body, url=URL, *, channel='link', transport=None):
        return self.exercise_channel(body, channel=channel, url=url, transport=transport or Transport())
    def assert_original(self, out, transport, root, body, channel, source, calls):
        expected = hashlib.sha256(body).hexdigest()
        originals = [file for file in out['files'] if file.get('material_ref')]
        self.assertEqual(len(originals), 1)
        original = originals[0]
        self.assertEqual(self.payload_by_filename[original['filename']], body)
        self.assertEqual((root / 'blobs' / expected).read_bytes(), body)
        self.assertEqual(original['material_ref']['sha256'], expected)
        self.assertEqual(original['material_ref']['source_ref']['source'], source)
        self.assertEqual(out['source'], source)
        self.assertEqual(out['completeness']['source_snapshot_sha256'], expected)
        for file in out['files']:
            if file.get('derived_from'):
                self.assertEqual(file['derived_from'], original['material_ref'])
            self.assertEqual(self.share.store.read_json(file['snapshot_id'], 'meta.json')['channel'], channel)
        self.assertEqual([call[0] for call in transport.calls], calls)
        self.assertEqual({chat for chat, key in self.local_sends}, {'local-' + channel})
        self.assertEqual(list((root / 'stage').iterdir()), [])
        self.assertEqual({file['mime'] for file in out['files'] if file.get('derived_from')},
                         {'text/markdown', 'application/json'})
        return original
    def test_published_flight_source_exact_inert_and_unknown_in_both_windows(self):
        source = 'const Example = () => "中文 ````` <script>inert()</script>";\r\n'
        stream = flight(source)
        chunks = [stream[:17], stream[17:37], stream[37:]]
        body = ('<html><body>' + ''.join('<script>self.__next_f.push('
            + json.dumps([1, chunk]).replace('<', r'\u003c') + ')</script>'
            for chunk in chunks) + '</body></html>').encode()
        parsed = claude_artifact.parse_published_artifact(body, SID, EMBED)
        for channel in ('secretary', 'link'):
            for url in (URL, EMBED):
                with self.subTest(channel=channel, url=url):
                    out, payloads, transport, root = self.invoke(body, url, channel=channel)
                    original = self.assert_original(out, transport, root, body, channel, 'claude_artifact', [EMBED])
                    self.assertEqual(original['representation'], 'original_source')
                    self.assertFalse(original['rendered'])
                    self.assertEqual(out['status'], 'partial')
                    self.assertEqual(out['completeness']['requested_scope'], 'public_published_artifact')
                    self.assertEqual(payloads['text/markdown'], claude_artifact.to_markdown(parsed).encode())
                    canonical = json.loads(payloads['application/json'])
                    self.assertEqual(canonical['content'].encode(), source.encode())
                    self.assertFalse(canonical['rendered'])
                    self.assertEqual(canonical['external_resources'], 'unknown')
                    for axis in ('media', 'attachments'):
                        self.assertEqual(out['completeness'][axis]['status'], 'unknown')
    def test_canvas_all_variants_whitespace_empty_and_unknown_semantics_survive_download(self):
        rows = json.loads(canvas_wire().decode()[5:]); payload = json.loads(rows[0][2])
        node = payload[0][1][0][3][0][0][30][0]
        node[4] = ''; node[8][0][0][3][0] = ' \r\n\t'; node[14][0] = ''
        node[8].append([node[8][0][0], node[8][0][0]])
        rows[0][2] = json.dumps(payload)
        body = (wire().decode()[:5] + json.dumps(rows)).encode()
        parsed = gemini.parse_batchexecute(body, GEMINI_ID)
        for channel in ('secretary', 'link'):
            with self.subTest(channel=channel):
                class PostTransport(Transport):
                    def open_post(self, url, addresses, **kwargs):
                        self.calls.append((url, addresses)); return Response(body, headers={'content-type': 'application/json'})
                out, payloads, transport, root = self.invoke(body, 'https://gemini.google.com/share/' + GEMINI_ID,
                    channel=channel, transport=PostTransport())
                self.assert_original(out, transport, root, body, channel, 'gemini', [transport.calls[0][0]])
                self.assertEqual(out['status'], 'partial')
                self.assertEqual(payloads['text/markdown'], gemini.to_markdown(parsed).encode())
                canonical = json.loads(payloads['application/json'])
                self.assertEqual(canonical['canvases'], parsed['canvases'])
                variants = canonical['canvases'][0]['variants']
                self.assertEqual([variant['text'] for variant in variants], ['', ' \r\n\t', ' \r\n\t', ' \r\n\t', ''])
                self.assertEqual(len({tuple(variant['source_path']) for variant in variants}), 5)
                self.assertEqual(canonical['canvases'][0]['variant_semantics'], 'unknown')
                self.assertIn('canvas_version_semantics_unverified', out['completeness']['missing_reasons'])
    def test_ordinary_shared_conversations_keep_the_existing_scope(self):
        for channel in ('secretary', 'link'):
            with self.subTest(channel=channel, source='claude'):
                body = snapshot()
                class SnapshotTransport(Transport):
                    def open(self, url, addresses):
                        self.calls.append((url, addresses)); return Response(body, headers={'content-type': 'application/json'})
                out, payloads, transport, root = self.invoke(body, 'https://claude.ai/share/' + SID,
                    channel=channel, transport=SnapshotTransport())
                self.assert_original(out, transport, root, body, channel, 'claude', [snapshot_url(SID)])
                self.assertEqual(payloads['text/markdown'], claude.to_markdown(claude.parse_snapshot(body, SID)).encode())
                self.assertEqual(out['completeness']['requested_scope'], 'public_shared_conversation')
            with self.subTest(channel=channel, source='gemini'):
                body = wire()
                class OrdinaryPost(Transport):
                    def open_post(self, url, addresses, **kwargs):
                        self.calls.append((url, addresses)); return Response(body, headers={'content-type': 'application/json'})
                out, payloads, transport, root = self.invoke(body, 'https://gemini.google.com/share/' + GEMINI_ID,
                    channel=channel, transport=OrdinaryPost())
                self.assert_original(out, transport, root, body, channel, 'gemini', [transport.calls[0][0]])
                self.assertEqual(payloads['text/markdown'], gemini.to_markdown(gemini.parse_batchexecute(body, GEMINI_ID)).encode())
                self.assertEqual(out['completeness']['requested_scope'], 'public_shared_conversation')
    def test_wrong_artifact_payload_or_final_endpoint_cannot_reach_core(self):
        fetch = SecureFetcher.fetch
        for channel in ('secretary', 'link'):
            for defect in ('payload_id', 'endpoint_id', 'endpoint_host', 'stage_hash'):
                def invalid(fetcher, candidate, url, **kwargs):
                    stage = fetch(fetcher, candidate, url, **kwargs)
                    if candidate.candidate_id == 'original_html':
                        if defect == 'endpoint_id': return replace(stage, effective_url=EMBED.replace(SID, OTHER))
                        if defect == 'endpoint_host': return replace(stage, effective_url='https://evil.example/embed')
                        if defect == 'stage_hash': return replace(stage, sha256='0' * 64)
                    return stage
                with self.subTest(channel=channel, defect=defect), patch.object(SecureFetcher, 'fetch', invalid):
                    body = page(flight(sid=OTHER)) if defect == 'payload_id' else page()
                    out, payloads, transport, root = self.invoke(body, channel=channel)
                    self.assertNotEqual(out['status'], 'ok')
                    self.assertEqual(payloads, {})
                    self.assertEqual(list((root / 'blobs').iterdir()), [])
                    self.assertEqual([call[0] for call in transport.calls], [EMBED])
    def test_current_authority_revocation_prevents_adoption_and_derived_release(self):
        authorize = _InvocationAuthority.authorize
        for channel in ('secretary', 'link'):
            for action in ('adopt', 'derive', 'export', 'derive_release'):
                active = []
                initialize = _InvocationAuthority.__init__
                markdown = claude_artifact.to_markdown
                def remember(authority, *args):
                    initialize(authority, *args); active.append(authority)
                def release_revoked(parsed):
                    text = markdown(parsed); active[0].active = False; return text
                def revoked(authority, selector, **kwargs):
                    if kwargs['action'] == action: authority.active = False
                    return authorize(authority, selector, **kwargs)
                with self.subTest(channel=channel, action=action), patch.object(_InvocationAuthority, 'authorize', revoked), \
                     patch.object(_InvocationAuthority, '__init__', remember), \
                     patch.object(claude_artifact, 'to_markdown', release_revoked if action == 'derive_release' else markdown):
                    out, payloads, transport, root = self.invoke(page(), channel=channel)
                    self.assertNotEqual(out['status'], 'ok')
                    self.assertNotIn('text/markdown', payloads)
                    self.assertFalse(any(file.get('derived_from') for file in out['files']))
                    if action == 'adopt': self.assertEqual(list((root / 'blobs').iterdir()), [])


if __name__ == '__main__':
    unittest.main()
