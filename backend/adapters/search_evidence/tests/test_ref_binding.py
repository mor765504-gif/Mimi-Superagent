"""Unit & integration tests for W06 scoped ref binding, host_web & mcp_server."""
from __future__ import annotations

import asyncio
from dataclasses import replace
import os
from threading import Event
import unittest
from unittest.mock import patch

from adapters.capability_contracts import CapabilityResult, EvidenceItem, MaterialRef
from adapters.public_research.contracts import ExecutionRequest
from adapters.search_evidence import evidence, host_web, mcp_server
from adapters.search_evidence.ref_binding import (
    BINDING_SCHEMA_VERSION,
    REF_ID_RE,
    RefScope,
    ScopedRefRegistry,
    export_message_bindings,
    is_valid_ref_id,
    issue_refs,
    resolve_ref,
    restore_message_bindings,
)

STAMP = '2026-11-25T12:00:00+00:00'
HMAC_KEY = b'0123456789abcdef0123456789abcdef'


def _scope(owner='owner-a', profile='default', session='sess-1', run='run-1', message='msg-1'):
    return RefScope(
        owner_ref=owner,
        profile_id=profile,
        session_id=session,
        run_id=run,
        message_id=message,
    )


def _material(url='https://example.org/dorm', sha='a' * 64, blob='blob:persisted/1'):
    return MaterialRef(
        source_ref={'url': url, 'access': 'public'},
        revision='web:' + 'b' * 64,
        sha256=sha,
        mime='text/html',
        original_name='dorm.html',
        blob_ref=blob,
        fetched_at=STAMP,
        locators=({'kind': 'paragraph', 'paragraph': 1},),
        kind='web_snapshot',
    )


def _evidence_item(url='https://example.org/dorm', excerpt='Shaw College twin room is 16 sqm.', blob='blob:persisted/1'):
    mat = _material(url=url, blob=blob)
    return EvidenceItem(
        evidence_id='c' * 64,
        material_ref=mat,
        locator={'kind': 'paragraph', 'paragraph': 1},
        excerpt=excerpt,
        evidence_kind='web_snapshot',
        language='en',
        scope='dorm comparison',
        published_at='2026-10-01T00:00:00+00:00',
        effective_at=None,
        retrieved_at=STAMP,
        derivation_refs=(),
    )


class FakeImageProvider:
    def __init__(self, name='fake_images', candidates=None, status='ok', gaps=()):
        self.name = name
        self._candidates = candidates if candidates is not None else [
            {
                'kind': 'image',
                'image_url': 'https://cdn.example.org/dorm-exterior.jpg?utm_source=tracker',
                'source_url': 'https://example.org/housing/hall-a',
                'thumbnail_url': 'https://cdn.example.org/thumbs/dorm-exterior.jpg',
                'title': 'Hall A Exterior View',
                'caption': 'South entrance facade of Hall A',
                'alt': 'Hall A building exterior',
                'entity_hint': 'Hall A',
                'visual_category': 'exterior',
                'width': 1200,
                'height': 800,
                'license': 'CC BY 4.0',
                'provider': name,
                'engine': 'wikimedia',
                'provider_rank': 1,
                'query': 'Hall A exterior',
                'retrieved_at': STAMP,
                'occurrences': [
                    {
                        'provider': name,
                        'engine': 'wikimedia',
                        'query': 'Hall A exterior',
                        'source_url': 'https://example.org/housing/hall-a',
                        'provider_rank': 1,
                        'retrieved_at': STAMP,
                    }
                ],
                'byte_sha256': None,
                'phash': None,
                'visual_verified': False,
                'cluster_id': None,
                'is_representative': True,
            }
        ]
        self._status = status
        self._gaps = gaps
        self.calls = []

    async def search_images(self, query, *, scope, budget, cancel=None):
        self.calls.append({'query': query, 'scope': scope, 'budget': budget})
        if self._status not in ('ok', 'partial'):
            return CapabilityResult(self._status, None, (), tuple(self._gaps), (), None)
        return CapabilityResult(
            self._status,
            {'candidates': list(self._candidates), 'body_read': False, 'visual_verified': False},
            (),
            tuple(self._gaps),
            (),
            None,
        )


class ScopedRefRegistryTests(unittest.TestCase):
    def test_ref_formats_idempotency_and_scope_isolation(self):
        reg = ScopedRefRegistry(hmac_key=HMAC_KEY)
        sc_a = _scope(owner='alice', profile='default', session='s1')
        sc_b = _scope(owner='bob', profile='default', session='s1')
        sc_other_profile = _scope(owner='alice', profile='ai-daily', session='s1')
        sc_other_session = _scope(owner='alice', profile='default', session='s2')

        src1 = reg.issue_source_ref(
            {'url': 'https://example.org/page?utm_medium=social&id=42', 'title': 'Guide', 'snippet': 'Brief summary'},
            scope=sc_a,
        )
        src1_dup = reg.issue_source_ref(
            {'url': 'https://example.org/page?id=42', 'body_read': True},
            scope=sc_a,
            read_depth='extracted',
        )
        self.assertRegex(src1['ref'], REF_ID_RE)
        self.assertTrue(src1['ref'].startswith('src:'))
        self.assertEqual(src1['ref'], src1_dup['ref'])
        # Canonical URL strips utm_* but keeps content query params (`id=42`).
        self.assertEqual(src1['source_url'], 'https://example.org/page?id=42')
        # read_depth upgrades monotonically: snippet -> extracted.
        self.assertEqual(src1['read_depth'], 'snippet')
        self.assertEqual(src1_dup['read_depth'], 'extracted')
        self.assertFalse(src1_dup['is_candidate'])

        # Same URL in another account/profile/session mints a distinct ref ID.
        src_b = reg.issue_source_ref({'url': 'https://example.org/page?id=42'}, scope=sc_b)
        self.assertNotEqual(src1['ref'], src_b['ref'])

        # Cross-account, cross-profile, cross-session, unknown, and fabricated refs NEVER resolve.
        for bad_scope in (sc_b, sc_other_profile, sc_other_session):
            self.assertIsNone(reg.resolve_ref(src1['ref'], scope=bad_scope))
            unv = reg.resolve_ref(src1['ref'], scope=bad_scope, return_unverified=True)
            self.assertEqual(unv['status'], 'unverified')
            self.assertFalse(unv['verified'])
            self.assertTrue(unv['unverified'])
            self.assertTrue(unv['scope_mismatch'])

        for fabricated in ('img:deadbeef1234', 'src:000000000000', 'evd:1234567890ab', 'src:nothex!', '', 'https://x.com'):
            self.assertIsNone(reg.resolve_ref(fabricated, scope=sc_a))
            unv = reg.resolve_ref(fabricated, scope=sc_a, return_unverified=True)
            self.assertFalse(unv['verified'])
            self.assertEqual(unv['status'], 'unverified')

        # Caller mutation cannot corrupt registry state.
        resolved = reg.resolve_ref(src1['ref'], scope=sc_a)
        resolved['source_url'] = 'https://evil.example/'
        self.assertEqual(reg.resolve_ref(src1['ref'], scope=sc_a)['source_url'], 'https://example.org/page?id=42')

    def test_image_provenance_read_depth_and_claim_citation_strict_separation(self):
        reg = ScopedRefRegistry(hmac_key=HMAC_KEY)
        sc = _scope()

        # Model/candidate claiming visual_verified=True without host grant & bytes stays False and non-verified depth.
        img = reg.issue_image_ref(
            {
                'image_url': 'https://cdn.example.org/room.jpg',
                'source_url': 'https://example.org/dorm-a',
                'title': 'Dorm A Room',
                'caption': 'Twin room with desk',
                'provider': 'searxng_images',
                'engine': 'google',
                'visual_verified': True,
                'read_depth': 'verified',
            },
            scope=sc,
        )
        self.assertTrue(img['ref'].startswith('img:'))
        self.assertTrue(img['source_ref'].startswith('src:'))
        self.assertFalse(img['visual_verified'])
        self.assertEqual(img['read_depth'], 'discovered')
        self.assertTrue(img['is_candidate'])

        # Separate hosting source ref exists and is independently resolvable.
        hosting = reg.resolve_ref(img['source_ref'], scope=sc)
        self.assertIsNotNone(hosting)
        self.assertEqual(hosting['source_url'], 'https://example.org/dorm-a')
        self.assertEqual(hosting['read_depth'], 'discovered')

        # Verified EvidenceItem issues `evd:<12hex>` separately.
        evd = reg.issue_evidence_ref(_evidence_item(), scope=sc, read_depth='verified')
        self.assertTrue(evd['ref'].startswith('evd:'))
        self.assertEqual(evd['read_depth'], 'verified')
        self.assertFalse(evd['is_candidate'])

        # bind_message_selection refuses img: as claim citation and refuses evd: as media_ref.
        sel = reg.bind_message_selection(
            sc,
            claim_citations=[evd['ref'], img['ref'], 'src:ffffffffffff'],
            media_refs=[img['ref'], evd['ref']],
            candidate_refs=[hosting['ref']],
        )
        self.assertEqual(sel['claim_citations'], [evd['ref']])
        self.assertEqual(sel['media_refs'], [img['ref']])
        self.assertEqual(sel['candidate_refs'], [hosting['ref']])
        rejected_refs = {r['ref'] for r in sel['rejected_refs']}
        self.assertIn(img['ref'], rejected_refs)
        self.assertIn(evd['ref'], rejected_refs)
        self.assertIn('src:ffffffffffff', rejected_refs)

    def test_material_ref_reused_only_when_actual_bytes_persisted(self):
        persisted_blobs = {'blob:persisted/1'}
        reg = ScopedRefRegistry(
            hmac_key=HMAC_KEY,
            material_exists=lambda mat: mat.blob_ref in persisted_blobs,
        )
        sc = _scope()

        # Persisted blob -> material_ref retained.
        src_ok = reg.issue_source_ref(
            {'url': 'https://example.org/a', 'body_read': True, 'material_ref': _material(blob='blob:persisted/1')},
            scope=sc,
            read_depth='verified',
        )
        self.assertIsNotNone(src_ok['material_ref'])
        self.assertEqual(src_ok['material_ref']['blob_ref'], 'blob:persisted/1')

        # Missing blob -> material_ref dropped (not fabricated).
        src_missing = reg.issue_source_ref(
            {'url': 'https://example.org/b', 'body_read': True, 'material_ref': _material(url='https://example.org/b', blob='blob:missing/9')},
            scope=sc,
        )
        self.assertIsNone(src_missing['material_ref'])

        # Evidence ref strictly requires persisted MaterialRef.
        with self.assertRaises(ValueError):
            reg.issue_evidence_ref(_evidence_item(blob='blob:missing/9'), scope=sc)

    def test_export_restore_zero_research_and_remote_unavailable_preservation(self):
        reg1 = ScopedRefRegistry(hmac_key=HMAC_KEY)
        sc = _scope(owner='alice', profile='default', session='sess-hist', run='run-1', message='msg-10')

        img = reg1.issue_image_ref(
            {
                'image_url': 'https://cdn.example.org/hall-exterior.jpg',
                'source_url': 'https://example.org/hall',
                'thumbnail_url': 'https://cdn.example.org/hall-thumb.jpg',
                'title': 'Hall Exterior',
                'caption': 'Original campus photo',
                'provider': 'searxng_images',
                'engine': 'bing',
            },
            scope=sc,
        )
        evd = reg1.issue_evidence_ref(_evidence_item(url='https://example.org/hall'), scope=sc)

        # Remote image breaks later: preserve original URL/source/caption/cached thumb, NEVER swap image_url.
        broken = reg1.mark_remote_unavailable(
            img['ref'],
            scope=sc,
            reason='upstream_404',
            cached_thumbnail_url='/api/materials/thumb/abc123',
        )
        self.assertEqual(broken['status'], 'remote_unavailable')
        self.assertEqual(broken['image_url'], 'https://cdn.example.org/hall-exterior.jpg')
        self.assertEqual(broken['source_url'], 'https://example.org/hall')
        self.assertEqual(broken['caption'], 'Original campus photo')
        self.assertEqual(broken['cached_thumbnail_url'], '/api/materials/thumb/abc123')

        reg1.bind_message_selection(sc, claim_citations=[evd['ref']], media_refs=[img['ref']])
        exported = reg1.export_message_bindings(sc)
        self.assertEqual(exported['schema'], BINDING_SCHEMA_VERSION)
        self.assertIn(img['ref'], exported['bindings'])
        self.assertIn(img['source_ref'], exported['bindings'])
        self.assertIn(evd['ref'], exported['bindings'])

        # Simulate restart into a fresh registry (zero search calls!).
        reg2 = ScopedRefRegistry(hmac_key=HMAC_KEY)
        # Cross-account / cross-session restore MUST fail closed.
        cross_res = reg2.restore_message_bindings(exported, scope=_scope(owner='bob', session='sess-hist'))
        self.assertFalse(cross_res['ok'])
        self.assertEqual(cross_res['reason'], 'scope_mismatch')
        self.assertEqual(cross_res['restored_refs'], [])

        # Tampered payload MUST fail integrity check.
        tampered = dict(exported)
        tampered['claim_citations'] = []
        tamper_res = reg2.restore_message_bindings(tampered, scope=sc)
        self.assertFalse(tamper_res['ok'])
        self.assertEqual(tamper_res['reason'], 'integrity_mismatch')

        # Valid same-session follow-up turn restores cleanly.
        followup_scope = _scope(owner='alice', profile='default', session='sess-hist', run='run-2', message='msg-11')
        restored = reg2.restore_message_bindings(exported, scope=followup_scope)
        self.assertTrue(restored['ok'])
        self.assertIn(img['ref'], restored['restored_refs'])
        self.assertIn(evd['ref'], restored['restored_refs'])

        resolved_img = reg2.resolve_ref(img['ref'], scope=followup_scope)
        self.assertEqual(resolved_img['status'], 'remote_unavailable')
        self.assertEqual(resolved_img['image_url'], 'https://cdn.example.org/hall-exterior.jpg')
        self.assertEqual(resolved_img['cached_thumbnail_url'], '/api/materials/thumb/abc123')
        self.assertEqual(resolved_img['source_url'], 'https://example.org/hall')

    def test_authority_revocation_fences_resolution(self):
        active = {'ok': True}
        reg = ScopedRefRegistry(hmac_key=HMAC_KEY, current_authority=lambda _sc: active['ok'])
        sc = _scope()
        src = reg.issue_source_ref({'url': 'https://example.org/doc'}, scope=sc)
        self.assertIsNotNone(reg.resolve_ref(src['ref'], scope=sc))

        active['ok'] = False
        self.assertIsNone(reg.resolve_ref(src['ref'], scope=sc))
        unv = reg.resolve_ref(src['ref'], scope=sc, return_unverified=True)
        self.assertEqual(unv['reason'], 'authority_unavailable')

        active['ok'] = True
        reg.revoke_scope(owner_ref=sc.owner_ref, profile_id=sc.profile_id, session_id=sc.session_id)
        self.assertIsNone(reg.resolve_ref(src['ref'], scope=sc))

    def test_bind_evidence_pack_refs_keeps_unread_gaps_out_of_evidence(self):
        from adapters.capability_contracts import EvidencePack
        reg = ScopedRefRegistry(hmac_key=HMAC_KEY)
        sc = _scope()
        ev_item = _evidence_item()
        pack = EvidencePack(
            task_ref='task-1',
            items=(ev_item,),
            conflicts=(),
            missing_items=({'code': 'body_unread', 'source_ref': {'url': 'https://example.org/unread'}},),
            coverage={'status': 'partial', 'scope': 'dorm comparison'},
            as_of=STAMP,
        )
        bound = evidence.bind_evidence_pack_refs(pack, scope=sc, registry=reg)
        self.assertEqual(len(bound['evidence_refs']), 1)
        self.assertEqual(bound['evidence_refs'][0]['read_depth'], 'verified')
        self.assertEqual(bound['evidence_refs'][0]['claim_support'], 'verified_partial')
        self.assertEqual(len(bound['candidate_refs']), 1)
        self.assertTrue(bound['candidate_refs'][0]['ref'].startswith('src:'))
        self.assertEqual(bound['candidate_refs'][0]['read_depth'], 'discovered')

    def test_functional_module_helpers(self):
        reg = ScopedRefRegistry(hmac_key=HMAC_KEY)
        sc = _scope(session='sess-fn')
        issued = issue_refs([{'url': 'https://example.org/fn', 'snippet': 'abc'}], scope=sc, registry=reg)
        self.assertEqual(len(issued), 1)
        self.assertTrue(is_valid_ref_id(issued[0]['ref']))
        self.assertIsNotNone(resolve_ref(issued[0]['ref'], scope=sc, registry=reg))
        exp = export_message_bindings(sc, selected_refs=[issued[0]['ref']], registry=reg)
        reg2 = ScopedRefRegistry(hmac_key=HMAC_KEY)
        self.assertTrue(restore_message_bindings(exp, scope=sc, registry=reg2)['ok'])

    def test_store_record_updates_mutable_revision_fields_and_preserves_prior_revisions(self):
        reg = ScopedRefRegistry(hmac_key=HMAC_KEY)
        sc = _scope(session='sess-rev')
        mat_v1 = replace(_material(url='https://example.org/policy', sha='1' * 64, blob='blob:v1'), revision='web:' + '1' * 64, fetched_at='2026-11-25T12:00:00+00:00')
        mat_v2 = replace(_material(url='https://example.org/policy', sha='2' * 64, blob='blob:v2'), revision='web:' + '2' * 64, fetched_at='2026-11-25T12:05:00+00:00')

        r1 = reg.issue_source_ref(
            {
                'url': 'https://example.org/policy',
                'body_read': True,
                'snippet': 'Limit is 1000 USD',
                'content_fingerprint': 'a' * 64,
                'revision': mat_v1.revision,
                'material_ref': mat_v1,
                'retrieved_at': '2026-11-25T12:00:00+00:00',
            },
            scope=sc,
            read_depth='extracted',
        )
        r2 = reg.issue_source_ref(
            {
                'url': 'https://example.org/policy',
                'body_read': True,
                'snippet': 'Limit is 2500 USD',
                'content_fingerprint': 'b' * 64,
                'revision': mat_v2.revision,
                'material_ref': mat_v2,
                'retrieved_at': '2026-11-25T12:05:00+00:00',
            },
            scope=sc,
            read_depth='extracted',
        )
        self.assertEqual(r1['ref'], r2['ref'])
        self.assertEqual(r2['revision'], mat_v2.revision)
        self.assertEqual(r2['content_fingerprint'], 'b' * 64)
        self.assertEqual(r2['material_ref']['blob_ref'], 'blob:v2')
        self.assertEqual(r2['snippet'], 'Limit is 2500 USD')
        self.assertEqual(r2['retrieved_at'], '2026-11-25T12:05:00+00:00')
        self.assertEqual(len(r2['prior_revisions']), 1)
        self.assertEqual(r2['prior_revisions'][0]['revision'], mat_v1.revision)

        # An older timestamp read must NOT regress the newer stored revision.
        r_old = reg.issue_source_ref(
            {
                'url': 'https://example.org/policy',
                'body_read': True,
                'snippet': 'Stale v0',
                'content_fingerprint': 'c' * 64,
                'revision': 'web:' + '0' * 64,
                'retrieved_at': '2026-11-25T11:00:00+00:00',
            },
            scope=sc,
            read_depth='extracted',
        )
        self.assertEqual(r_old['revision'], mat_v2.revision)
        self.assertEqual(r_old['snippet'], 'Limit is 2500 USD')
        self.assertEqual(len(r_old['prior_revisions']), 2)

        # Export & restore preserves updated revision and prior_revisions.
        exported = reg.export_message_bindings(sc, claim_citations=[r2['ref']])
        reg2 = ScopedRefRegistry(hmac_key=HMAC_KEY)
        restored = reg2.restore_message_bindings(exported, scope=sc)
        self.assertTrue(restored['ok'])
        resolved = reg2.resolve_ref(r2['ref'], scope=sc)
        self.assertEqual(resolved['revision'], mat_v2.revision)
        self.assertEqual(len(resolved['prior_revisions']), 2)

    def test_bind_evidence_pack_refs_marks_superseded_and_retracted_claim_support(self):
        from adapters.capability_contracts import EvidencePack
        reg = ScopedRefRegistry(hmac_key=HMAC_KEY)
        sc = _scope(session='sess-ev-val')
        sup_item = replace(
            _evidence_item(excerpt='Old superseded claim.'),
            derivation_refs=({'kind': 'superseded_by', 'revision': 'web:' + '9' * 64, 'canonical_url': 'https://example.org/dorm'},),
        )
        ret_item = replace(
            _evidence_item(url='https://example.org/old', excerpt='Retracted claim.'),
            evidence_id='d' * 64,
            derivation_refs=({'kind': 'retracted_by', 'code': 'source_retracted', 'canonical_url': 'https://example.org/old'},),
        )
        pack = EvidencePack(
            task_ref='task-1',
            items=(sup_item, ret_item),
            conflicts=(),
            missing_items=(),
            coverage={'status': 'complete', 'scope': 'dorm comparison'},
            as_of=STAMP,
        )
        bound = evidence.bind_evidence_pack_refs(pack, scope=sc, registry=reg)
        by_excerpt = {r['excerpt']: r for r in bound['evidence_refs']}
        self.assertEqual(by_excerpt['Old superseded claim.']['claim_support'], 'superseded')
        self.assertEqual(by_excerpt['Retracted claim.']['claim_support'], 'retracted')


class MediaMCPAndHostWebTests(unittest.IsolatedAsyncioTestCase):
    def test_mcp_preserves_legacy_tools_and_exposes_media_tools(self):
        legacy = {t['name'] for t in mcp_server.tools_list()}
        self.assertEqual(legacy, {'search_sources', 'read_source', 'build_evidence'})

        with patch.dict(os.environ, {'ASSISTHUB_SEARCH_MEDIA_TOOLS': '1'}):
            all_names = {t['name'] for t in mcp_server.tools_list()}
            self.assertEqual(
                all_names,
                {'search_sources', 'read_source', 'build_evidence', 'image_search', 'resolve_media_ref'},
            )

        for spec in mcp_server.media_tools_list():
            self.assertFalse(spec['inputSchema']['additionalProperties'])
            for forbidden in ('budget', 'owner_ref', 'searxng_url', 'endpoint', 'host_ctx'):
                self.assertNotIn(forbidden, spec['inputSchema']['properties'])

    def test_mcp_image_search_and_resolve_media_ref_end_to_end(self):
        reg = ScopedRefRegistry(hmac_key=HMAC_KEY)
        sc = _scope(owner='owner-a', profile='default', session='sess-mcp')
        provider = FakeImageProvider()
        ctx = {
            'owner_ref': 'owner-a',
            'task_ref': 'task-1',
            'scope': {'access': 'public', 'allowed_domains': []},
            'budget': {'provider_requests': 4, 'timeout_s': 5, 'max_bytes': 200000, 'max_results': 10},
            'image_providers': [provider],
            'ref_registry': reg,
            'ref_scope': sc,
        }

        res = mcp_server.call_tool('image_search', {'query': 'Hall A exterior', 'limit': 5}, host_ctx=ctx)
        self.assertEqual(res['status'], 'ok')
        data = res['data']['capability_result']['data']
        self.assertFalse(data['body_read'])
        self.assertFalse(data['visual_verified'])
        self.assertEqual(len(data['candidates']), 1)
        cand = data['candidates'][0]
        self.assertTrue(cand['ref'].startswith('img:'))
        self.assertTrue(cand['source_ref'].startswith('src:'))
        self.assertEqual(cand['image_url'], 'https://cdn.example.org/dorm-exterior.jpg')

        # Resolve bound image ref via resolve_media_ref.
        resolved = mcp_server.call_tool('resolve_media_ref', {'ref': cand['ref']}, host_ctx=ctx)
        self.assertEqual(resolved['status'], 'ok')
        r_data = resolved['data']['capability_result']['data']
        self.assertTrue(r_data['verified'])
        self.assertEqual(r_data['binding']['source_ref'], cand['source_ref'])

        # Model-fabricated ref NEVER resolves as verified.
        fake = mcp_server.call_tool('resolve_media_ref', {'ref': 'img:1234567890ab'}, host_ctx=ctx)
        f_data = fake['data']['capability_result']['data']
        self.assertFalse(f_data['verified'])
        self.assertTrue(f_data['unverified'])
        self.assertEqual(f_data['status'], 'unverified')

        # Cross-session resolve fails closed.
        other_ctx = dict(ctx, ref_scope=_scope(owner='owner-a', profile='default', session='sess-other'))
        cross = mcp_server.call_tool('resolve_media_ref', {'ref': cand['ref']}, host_ctx=other_ctx)
        self.assertFalse(cross['data']['capability_result']['data']['verified'])

        # Reject model-supplied bindings & invalid limit.
        for bad_args in (
            {'query': 'x', 'budget': {'provider_requests': 1}},
            {'query': 'x', 'searxng_url': 'http://127.0.0.1:8080'},
            {'query': 'x', 'limit': 0},
            {'query': 'x', 'limit': 51},
            {'query': 'x', 'limit': 2.5},
            {'query': 'x', 'limit': True},
        ):
            with self.assertRaises(ValueError):
                mcp_server.call_tool('image_search', bad_args, host_ctx=ctx)

    def test_mcp_image_search_unconfigured_searxng_graceful_and_page_snapshots_work(self):
        html = '''
        <html><head><title>Hall B Gallery</title></head><body>
          <figure>
            <img src="https://cdn.example.org/hall-b-lounge.jpg" alt="Hall B Lounge" width="800" height="600" />
            <figcaption>Shared common room in Hall B</figcaption>
          </figure>
        </body></html>
        '''
        reg = ScopedRefRegistry(hmac_key=HMAC_KEY)
        sc = _scope(session='sess-page')
        ctx = {
            'owner_ref': 'owner-a',
            'task_ref': 'task-1',
            'scope': {'access': 'public', 'allowed_domains': []},
            'budget': {'provider_requests': 4, 'timeout_s': 5, 'max_bytes': 200000, 'max_results': 10},
            'page_snapshots': [{'url': 'https://example.org/hall-b', 'html': html}],
            'ref_registry': reg,
            'ref_scope': sc,
        }
        # Even with SEARXNG_BASE_URL unset, PageImageProvider succeeds cleanly with partial outcome!
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('SEARXNG_BASE_URL', None)
            res = mcp_server.call_tool('image_search', {'query': 'Hall B common room'}, host_ctx=ctx)
        self.assertEqual(res['capability_outcome'], 'partial')
        cands = res['data']['capability_result']['data']['candidates']
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]['provider'], 'page_extract')
        self.assertTrue(cands[0]['ref'].startswith('img:'))
        self.assertTrue(any(g.get('provider') == 'searxng_images' for g in res['coverage_gaps']))

    async def test_lazy_fallback_works_even_if_w04_w05_modules_absent(self):
        provider = FakeImageProvider()
        ctx = {
            'owner_ref': 'owner-a',
            'task_ref': 'task-1',
            'scope': {'access': 'public', 'allowed_domains': []},
            'budget': {'provider_requests': 2, 'timeout_s': 5, 'max_bytes': 200000, 'max_results': 5},
        }
        with patch.object(host_web, '_load_image_discovery', return_value={}), \
             patch.object(host_web, '_load_image_ranking', return_value=None):
            res = await host_web.run_image_search('Hall A', host_ctx=ctx, providers=[provider], limit=5)
        self.assertEqual(res.status, 'ok')
        self.assertEqual(len(res.data['candidates']), 1)

    async def test_native_port_search_images_enforces_authority_budget_and_domains(self):
        cancel = Event()
        authorized = {'ok': True}
        req = ExecutionRequest(
            'exec-img-1', 'exec-img-1', 'public_research', 'public_research',
            {'allowed_domains': ['example.org']}, budget={'web_calls': 2},
        )
        reg = ScopedRefRegistry(hmac_key=HMAC_KEY)
        sc = _scope(owner='owner', session='sess-port')
        provider = FakeImageProvider()
        port = host_web.NativeSearchPublicPort(
            req,
            owner_ref='owner',
            task_ref='task-1',
            cancel=cancel,
            current_authority=lambda: authorized['ok'],
            image_providers=[provider],
        )

        # Allowed domain succeeds and meters shared budget.
        out = await port.search_images('Hall A', ref_registry=reg, ref_scope=sc)
        self.assertEqual(out['status'], 'partial')
        self.assertEqual(out['sources'], [])
        self.assertEqual(out['discovery']['schema'], 'image-discovery-export/v1')
        self.assertEqual(out['discovery']['native_calls'], {'used': 1, 'limit': 2})
        self.assertEqual(len(out['discovery']['capability_result']['data']['candidates']), 1)

        # Disjoint domain fails before invoking provider.
        disjoint = await port.search_images('Hall A', allowed_domains=('other.invalid',))
        self.assertEqual(disjoint['status'], 'unknown')
        self.assertEqual(len(provider.calls), 1)

        # Revoked authority blocks subsequent search.
        authorized['ok'] = False
        revoked = await port.search_images('Hall A')
        self.assertEqual(revoked['status'], 'unknown')
        self.assertEqual(len(provider.calls), 1)


if __name__ == '__main__':
    unittest.main()
