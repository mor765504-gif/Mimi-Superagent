"""End-to-end Hermes plugin & native metadata recovery tests for W06."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import sys
import unittest

# Mirror ProductRuntime's plugin import path without mutating global runtime files.
_PLUGINS_DIR = str(Path(__file__).resolve().parent / 'plugins')
if _PLUGINS_DIR not in sys.path:
    sys.path.insert(0, _PLUGINS_DIR)

import mimi_media_evidence as plugin
from mimi_media_evidence.projector import META_KEY, MediaEvidenceProjector, UI_CONTRACT
from adapters.capability_contracts import CapabilityResult, EvidenceItem, EvidencePack, MaterialRef
from adapters.search_evidence import mcp_server as search_mcp
from adapters.search_evidence.ref_binding import RefScope

STAMP = '2026-11-25T12:00:00+00:00'
HMAC_KEY = b'fedcba9876543210fedcba9876543210'


class FakePluginContext:
    def __init__(self):
        self.tools = {}
        self.hooks = {}

    def register_tool(self, *, name, toolset, schema, handler):
        self.tools[name] = {'toolset': toolset, 'schema': schema, 'handler': handler}

    def register_hook(self, hook_name, callback):
        self.hooks[hook_name] = callback


class FakeSessionDB:
    """In-memory SQLite matching native Hermes SessionDB `messages` contract."""

    def __init__(self):
        self._conn = sqlite3.connect(':memory:')
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(
            """
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT,
                display_metadata TEXT,
                display_kind TEXT DEFAULT '',
                active INTEGER NOT NULL DEFAULT 1
            )
            """
        )
        self._conn.commit()

    def append_message(self, session_id, role, content, display_metadata=None, display_kind=''):
        raw = json.dumps(display_metadata, ensure_ascii=False) if display_metadata is not None else None
        cur = self._conn.execute(
            "INSERT INTO messages(session_id, role, content, display_metadata, display_kind, active) VALUES (?,?,?,?,?,1)",
            (session_id, role, content, raw, display_kind),
        )
        self._conn.commit()
        return cur.lastrowid

    def _execute_write(self, fn):
        result = fn(self._conn)
        self._conn.commit()
        return result

    def _read_all(self, sql, params=()):
        return self._conn.execute(sql, params).fetchall()

    def _read_one(self, sql, params=()):
        return self._conn.execute(sql, params).fetchone()

    def close(self):
        self._conn.close()


class FakeImageProvider:
    name = 'searxng_images'

    async def search_images(self, query, *, scope, budget, cancel=None):
        return CapabilityResult(
            'ok',
            {
                'candidates': [
                    {
                        'kind': 'image',
                        'image_url': 'https://cdn.example.edu/shaw-exterior.jpg',
                        'source_url': 'https://www.cuhk.edu.hk/shaw/hostels',
                        'thumbnail_url': 'https://cdn.example.edu/shaw-exterior-thumb.jpg',
                        'title': 'Shaw College Kuo Mou Hall Exterior',
                        'caption': 'Front facade of Kuo Mou Hall at Shaw College',
                        'alt': 'Kuo Mou Hall exterior',
                        'entity_hint': 'Shaw College',
                        'visual_category': 'exterior',
                        'width': 1600,
                        'height': 1067,
                        'license': None,
                        'provider': 'searxng_images',
                        'engine': 'google',
                        'provider_rank': 1,
                        'query': query,
                        'retrieved_at': STAMP,
                        'occurrences': [
                            {
                                'provider': 'searxng_images',
                                'engine': 'google',
                                'query': query,
                                'source_url': 'https://www.cuhk.edu.hk/shaw/hostels',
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
                ],
                'body_read': False,
                'visual_verified': False,
            },
            (),
            (),
            (),
            None,
        )


class UI26MediaEvidenceTests(unittest.TestCase):
    def test_plugin_registration_and_schema_parity(self):
        ctx = FakePluginContext()
        plugin.register(ctx)
        self.assertEqual(set(ctx.tools), {'image_search', 'resolve_media_ref'})
        self.assertEqual(set(ctx.hooks), {'transform_tool_result', 'pre_llm_call'})

        mcp_specs = {s['name']: s for s in search_mcp.media_tools_list()}
        for name, spec in mcp_specs.items():
            self.assertEqual(ctx.tools[name]['schema']['parameters'], spec['inputSchema'])
            self.assertEqual(ctx.tools[name]['toolset'], 'mimi_media_evidence')

    def test_unbound_calls_fail_closed_and_nested_none_masks_outer_scope(self):
        raw = json.loads(plugin.handle_image_search({'query': 'Shaw College'}))
        self.assertEqual(raw['status'], 'unavailable')
        self.assertEqual(raw['error']['code'], 'media_evidence_scope_unbound')

        raw_resolve = json.loads(plugin.handle_resolve_media_ref({'ref': 'img:1234567890ab'}))
        self.assertEqual(raw_resolve['status'], 'unavailable')

        proj = MediaEvidenceProjector(hmac_key=HMAC_KEY)
        sc = RefScope('owner', 'default', 'sess-mask', 'run-1', 'msg-1')
        with plugin.bind_turn_scope(sc, projector=proj):
            self.assertIsNotNone(plugin.current_turn_context())
            with plugin.bind_turn_scope(None):
                self.assertIsNone(plugin.current_turn_context())
                nested = json.loads(plugin.handle_image_search({'query': 'Shaw College'}))
                self.assertEqual(nested['status'], 'unavailable')
            self.assertIsNotNone(plugin.current_turn_context())

    def test_full_hermes_tool_loop_projection_mimi_ui_and_recovery(self):
        proj = MediaEvidenceProjector(hmac_key=HMAC_KEY)
        sc_turn1 = RefScope('owner', 'default', 'sess-dorm', 'run-1', '1')
        events = []
        host_ctx = {
            'scope': {'access': 'public', 'allowed_domains': []},
            'budget': {'provider_requests': 4, 'timeout_s': 5, 'max_bytes': 200000, 'max_results': 10},
            'image_providers': [FakeImageProvider()],
        }

        with plugin.bind_turn_scope(sc_turn1, projector=proj, host_ctx=host_ctx, event_sink=events.append):
            # 1. Native web_search result -> src:<12hex> at read_depth='snippet'.
            ws_out = plugin.transform_tool_result(
                tool_name='web_search',
                args={'query': 'CUHK Shaw College hostel rooms'},
                result=json.dumps({
                    'results': [
                        {
                            'url': 'https://www.cuhk.edu.hk/shaw/hostels',
                            'title': 'Shaw College Student Hostels',
                            'snippet': 'Kuo Mou Hall offers twin rooms and shared pantries.',
                        },
                        {
                            'url': 'https://example.org/unused-blog',
                            'title': 'Unused Blog Candidate',
                            'snippet': 'Unverified commentary.',
                        },
                    ]
                }),
            )
            ws_parsed = json.loads(ws_out)
            self.assertEqual(len(ws_parsed['mimi_refs']['sources']), 2)
            shaw_src_ref = ws_parsed['mimi_refs']['sources'][0]['ref']
            unused_src_ref = ws_parsed['mimi_refs']['sources'][1]['ref']
            self.assertEqual(ws_parsed['mimi_refs']['sources'][0]['read_depth'], 'snippet')

            # 2. Native web_extract with page HTML gallery -> upgrades shaw_src_ref to `extracted`
            #    AND binds in-page image BEFORE any image_search!
            page_html = '''
            <html><head><title>Shaw College Hostels</title></head><body>
              <figure>
                <img src="https://cdn.example.edu/shaw-twin-room.jpg" alt="Shaw twin bedroom" width="1200" height="800" />
                <figcaption>Typical twin bedroom inside Kuo Mou Hall</figcaption>
              </figure>
            </body></html>
            '''
            we_out = plugin.transform_tool_result(
                tool_name='web_extract',
                args={'urls': ['https://www.cuhk.edu.hk/shaw/hostels']},
                result={
                    'results': [
                        {
                            'url': 'https://www.cuhk.edu.hk/shaw/hostels',
                            'title': 'Shaw College Student Hostels',
                            'text': 'Kuo Mou Hall provides twin rooms, study rooms, and floor pantries.',
                            'html': page_html,
                        }
                    ]
                },
            )
            self.assertEqual(we_out['mimi_refs']['sources'][0]['ref'], shaw_src_ref)
            self.assertEqual(we_out['mimi_refs']['sources'][0]['read_depth'], 'extracted')
            self.assertEqual(len(we_out['mimi_refs']['images']), 1)
            page_img_ref = we_out['mimi_refs']['images'][0]['ref']
            self.assertEqual(we_out['mimi_refs']['images'][0]['source_ref'], shaw_src_ref)

            # 3. Native image_search tool fills exterior visual gap.
            img_tool_out = json.loads(plugin.handle_image_search({'query': 'Shaw College Kuo Mou Hall exterior', 'limit': 3}))
            self.assertEqual(img_tool_out['status'], 'ok')
            ext_img_ref = img_tool_out['mimi_refs']['images'][0]['ref']
            self.assertNotEqual(ext_img_ref, page_img_ref)

            # 4. Verified EvidencePack via build_evidence -> evd:<12hex>.
            mat = MaterialRef(
                source_ref={'url': 'https://www.cuhk.edu.hk/shaw/hostels', 'access': 'public'},
                revision='web:' + 'd' * 64,
                sha256='e' * 64,
                mime='text/html',
                original_name='hostels.html',
                blob_ref='blob:hostels/1',
                fetched_at=STAMP,
                locators=({'kind': 'paragraph', 'paragraph': 1},),
                kind='web_snapshot',
            )
            pack = EvidencePack(
                task_ref='run-1',
                items=(
                    EvidenceItem(
                        evidence_id='f' * 64,
                        material_ref=mat,
                        locator={'kind': 'paragraph', 'paragraph': 1},
                        excerpt='Kuo Mou Hall provides twin rooms, study rooms, and floor pantries.',
                        evidence_kind='web_snapshot',
                        language='en',
                        scope='shaw hostels',
                        published_at=None,
                        effective_at=None,
                        retrieved_at=STAMP,
                        derivation_refs=(),
                    ),
                ),
                conflicts=(),
                missing_items=(),
                coverage={'status': 'complete', 'scope': 'shaw hostels'},
                as_of=STAMP,
            )
            ev_out = plugin.transform_tool_result(
                tool_name='build_evidence',
                result={'status': 'ok', 'data': {'capability_result': {'data': pack.to_dict()}}},
            )
            evd_ref = ev_out['mimi_refs']['evidence'][0]['ref']
            self.assertTrue(evd_ref.startswith('evd:'))

            # Check emitted mimi-ui/1 tool.status events.
            self.assertGreaterEqual(len(events), 4)
            self.assertTrue(all(e['contract'] == UI_CONTRACT and e['type'] == 'tool.status' for e in events))

            # 5. Model outputs mixed Markdown + mimi-ui block, including one fabricated ref!
            assistant_text = (
                f"Shaw College Kuo Mou Hall offers twin rooms and floor pantries [cite:{evd_ref}].\n\n"
                f"```mimi-ui\n"
                f"<Gallery layout=\"grid\" cols=\"2\">\n"
                f"  <MediaItem ref=\"{ext_img_ref}\" source_ref=\"{shaw_src_ref}\" title=\"Exterior\" />\n"
                f"  <MediaItem ref=\"{page_img_ref}\" source_ref=\"{shaw_src_ref}\" title=\"Interior\" />\n"
                f"  <MediaItem ref=\"img:deadbeef0000\" title=\"Fabricated\" />\n"
                f"</Gallery>\n"
                f"<Sources refs=\"{evd_ref},{shaw_src_ref}\" />\n"
                f"```"
            )
            finalized = proj.finalize_message_evidence(assistant_text, scope=sc_turn1)
            self.assertEqual(set(finalized['claim_citations']), {evd_ref, shaw_src_ref})
            self.assertEqual(set(finalized['media_refs']), {ext_img_ref, page_img_ref})
            # Unused search hit stays strictly a process candidate, not a conclusion citation.
            self.assertIn(unused_src_ref, finalized['candidate_refs'])
            # Fabricated ref is captured in unverified_refs and NEVER in bindings/media_refs.
            self.assertEqual([u['ref'] for u in finalized['unverified_refs']], ['img:deadbeef0000'])
            self.assertNotIn('img:deadbeef0000', finalized['metadata']['bindings'])
            self.assertEqual(finalized['event']['contract'], UI_CONTRACT)
            self.assertEqual(finalized['event']['type'], 'genui.state')

            # 6. Persist onto existing native SessionDB row, preserving existing ui26_chat_identity_v1!
            db = FakeSessionDB()
            try:
                mid = db.append_message(
                    'sess-dorm',
                    'assistant',
                    assistant_text,
                    display_metadata={'ui26_chat_identity_v1': {'native_identity': 'verified', 'role': 'assistant'}},
                )
                ok = proj.persist_to_session_db(
                    db,
                    session_id='sess-dorm',
                    message_id=mid,
                    metadata_payload=finalized['metadata'],
                )
                self.assertTrue(ok)
                saved = json.loads(db._read_one('SELECT display_metadata FROM messages WHERE id=?', (mid,))['display_metadata'])
                self.assertEqual(saved['ui26_chat_identity_v1']['native_identity'], 'verified')
                self.assertIn(META_KEY, saved)

                # Simulate remote image failing later (mark unavailable, persist updated metadata).
                proj.registry.mark_remote_unavailable(
                    ext_img_ref,
                    scope=sc_turn1,
                    reason='remote_404',
                    cached_thumbnail_url='/api/materials/thumb/shaw-ext',
                )
                updated_final = proj.finalize_message_evidence(assistant_text, scope=sc_turn1)
                proj.persist_to_session_db(
                    db,
                    session_id='sess-dorm',
                    message_id=mid,
                    metadata_payload=updated_final['metadata'],
                )

                # 7. Simulate process restart -> fresh projector loads from SessionDB with ZERO re-search!
                restarted = MediaEvidenceProjector(hmac_key=HMAC_KEY)
                sc_turn2 = RefScope('owner', 'default', 'sess-dorm', 'run-2', '2')
                loaded = restarted.load_from_session_db(db, session_id='sess-dorm', scope=sc_turn2)
                self.assertTrue(loaded['ok'])
                self.assertEqual(loaded['messages'], 1)
                self.assertIn(ext_img_ref, loaded['restored_refs'])
                self.assertIn(evd_ref, loaded['restored_refs'])

                # Frontend W07/W08/W11 resolveRef callback works for valid refs and fences cross-session!
                resolve_cb = restarted.build_resolve_ref_callback(sc_turn2)
                resolved_ext = resolve_cb(ext_img_ref, {'session_id': 'sess-dorm', 'owner_ref': 'owner'})
                self.assertTrue(resolved_ext['verified'])
                self.assertEqual(resolved_ext['status'], 'remote_unavailable')
                self.assertEqual(resolved_ext['image_url'], 'https://cdn.example.edu/shaw-exterior.jpg')
                self.assertEqual(resolved_ext['cached_thumbnail_url'], '/api/materials/thumb/shaw-ext')

                cross_cb = resolve_cb(ext_img_ref, {'session_id': 'sess-other-user'})
                self.assertFalse(cross_cb['verified'])
                self.assertTrue(cross_cb['scope_mismatch'])

                # Follow-up turn pre_llm_call surfaces bound refs (pure local read-only, zero search!).
                with plugin.bind_turn_scope(sc_turn2, projector=restarted):
                    hook_ctx = plugin.pre_llm_call(user_message='Tell me more about Kuo Mou Hall pantries')
                    self.assertIsNotNone(hook_ctx)
                    self.assertIn(evd_ref, hook_ctx['context'])
                    self.assertIn(ext_img_ref, hook_ctx['context'])
                    self.assertIn('remote_unavailable', hook_ctx['context'])
            finally:
                db.close()

    def test_cross_account_restore_tampered_metadata_and_disabled_flag(self):
        import os
        from unittest.mock import patch

        proj = MediaEvidenceProjector(hmac_key=HMAC_KEY)
        sc_alice = RefScope('alice', 'default', 'sess-sec', 'run-1', '1')
        with plugin.bind_turn_scope(sc_alice, projector=proj):
            # Disabled env flag cleanly bypasses hooks without throwing.
            with patch.dict(os.environ, {'MIMI_MEDIA_EVIDENCE_DISABLED': '1'}):
                self.assertIsNone(plugin.transform_tool_result(
                    tool_name='web_search',
                    result={'results': [{'url': 'https://example.org/a', 'title': 'A'}]},
                ))
                self.assertIsNone(plugin.pre_llm_call(user_message='hi'))

            # MCP-prefixed search_sources works identically to native tool names.
            out = plugin.transform_tool_result(
                tool_name='mcp__search-evidence__search_sources',
                args={'query': 'test'},
                result={'status': 'ok', 'data': {'capability_result': {'data': {
                    'candidates': [{'url': 'https://example.org/mcp-doc', 'title': 'MCP Doc', 'snippet': 'S'}]
                }}}},
            )
            ref_id = out['mimi_refs']['sources'][0]['ref']
            self.assertTrue(ref_id.startswith('src:'))

            finalized = proj.finalize_message_evidence(f'See [cite:{ref_id}].', scope=sc_alice)

        # Cross-account restore fails closed and inserts zero bindings.
        restarted = MediaEvidenceProjector(hmac_key=HMAC_KEY)
        cross = restarted.restore_from_message_metadata(
            {META_KEY: finalized['metadata']},
            scope=RefScope('bob', 'default', 'sess-sec', 'run-2', '2'),
        )
        self.assertFalse(cross['ok'])
        self.assertEqual(cross['reason'], 'scope_mismatch')
        self.assertIsNone(restarted.registry.resolve_ref(ref_id, scope=RefScope('bob', 'default', 'sess-sec')))

        # Tampered metadata fails integrity digest check.
        tampered = json.loads(json.dumps(finalized['metadata']))
        tampered['bindings'][ref_id]['source_url'] = 'https://evil.example/'
        bad = restarted.restore_from_message_metadata({META_KEY: tampered}, scope=sc_alice)
        self.assertFalse(bad['ok'])
        self.assertEqual(bad['reason'], 'integrity_mismatch')

    def test_projector_updates_revised_source_and_marks_410_404_error_remote_unavailable(self):
        proj = MediaEvidenceProjector(hmac_key=HMAC_KEY)
        sc = RefScope('owner', 'default', 'sess-rev-proj', 'run-1', '1')
        policy_url = 'https://example.org/policy'
        other_url = 'https://example.org/gone-via-gap'

        mat_v1 = MaterialRef(
            source_ref={'url': policy_url, 'access': 'public'},
            revision='web:' + '1' * 64,
            sha256='1' * 64,
            mime='text/html',
            original_name=None,
            blob_ref='blob:v1',
            fetched_at='2026-11-27T12:00:00+00:00',
            locators=({'kind': 'paragraph', 'paragraph': 1},),
            kind='web_snapshot',
        )
        mat_v2 = MaterialRef(
            source_ref={'url': policy_url, 'access': 'public'},
            revision='web:' + '2' * 64,
            sha256='2' * 64,
            mime='text/html',
            original_name=None,
            blob_ref='blob:v2',
            fetched_at='2026-11-27T12:05:00+00:00',
            locators=({'kind': 'paragraph', 'paragraph': 1},),
            kind='web_snapshot',
        )

        out1 = proj.bind_tool_result(
            'read_source',
            {'status': 'ok', 'data': {
                'url': policy_url, 'body_read': True, 'text': 'Limit is 1000 USD',
                'content_fingerprint': 'a' * 64, 'material_ref': mat_v1.to_dict(),
            }},
            scope=sc,
        )
        src_ref = out1['source_refs'][0]['ref']

        proj.bind_tool_result(
            'read_source',
            {'status': 'ok', 'data': {
                'url': policy_url, 'body_read': True, 'text': 'Limit is 2500 USD',
                'content_fingerprint': 'b' * 64, 'material_ref': mat_v2.to_dict(),
            }},
            scope=sc,
        )
        after_v2 = proj.registry.resolve_ref(src_ref, scope=sc)
        self.assertEqual(after_v2['revision'], mat_v2.revision)
        self.assertEqual(after_v2['content_fingerprint'], 'b' * 64)
        self.assertEqual(after_v2['material_ref']['blob_ref'], 'blob:v2')
        self.assertEqual(after_v2['snippet'], 'Limit is 2500 USD')
        self.assertEqual(after_v2['retrieved_at'], '2026-11-27T12:05:00+00:00')
        self.assertEqual(after_v2['prior_revisions'][0]['revision'], mat_v1.revision)

        # Subsequent web_extract HTTP 410 marks bound src: ref remote_unavailable without dropping provenance.
        out_410 = proj.bind_tool_result(
            'web_extract',
            {'results': [{'url': policy_url, 'title': '', 'content': '', 'error': 'HTTP 410 Gone'}]},
            scope=sc,
        )
        after_410 = proj.registry.resolve_ref(src_ref, scope=sc)
        self.assertEqual(after_410['status'], 'remote_unavailable')
        self.assertEqual(after_410['unavailable_reason'], 'source_retracted')
        self.assertEqual(after_410['revision'], mat_v2.revision)
        self.assertEqual(out_410['source_refs'][0]['status'], 'remote_unavailable')

        # Gap-only read_source 410/404 envelope also marks bound src: ref remote_unavailable.
        out_other = proj.bind_tool_result(
            'web_extract',
            {'results': [{'url': other_url, 'title': 'Other', 'content': 'Original text'}]},
            scope=sc,
        )
        other_ref = out_other['source_refs'][0]['ref']
        proj.bind_tool_result(
            'read_source',
            {
                'status': 'unavailable',
                'data': None,
                'coverage_gaps': [{
                    'code': 'source_not_found',
                    'source_ref': {'url': other_url, 'access': 'public'},
                    'status_code': 404,
                    'retrieved_at': '2026-11-27T12:10:00+00:00',
                }],
            },
            scope=sc,
        )
        resolved_other = proj.registry.resolve_ref(other_ref, scope=sc)
        self.assertEqual(resolved_other['status'], 'remote_unavailable')
        self.assertEqual(resolved_other['unavailable_reason'], 'source_not_found')


if __name__ == '__main__':
    unittest.main()
