"""VNext17 W03 Python tests for deploy/hermes/ui26_message_identity.py."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import sys
import types
import unittest

REPO_ROOT = Path(__file__).resolve().parents[4]
DEPLOY_HERMES = REPO_ROOT / 'deploy' / 'hermes'
HERMES_SOURCE = Path('/Users/jeonchoi/Dev/vnext15-runtime/hermes-c07501ec')

if str(DEPLOY_HERMES) not in sys.path:
    sys.path.insert(0, str(DEPLOY_HERMES))

import ui26_message_identity as identity


class FakeSessionDB:
    def __init__(self):
        self.conn = sqlite3.connect(':memory:')
        self.conn.row_factory = sqlite3.Row
        self.conn.execute(
            """
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT,
                display_metadata TEXT,
                display_kind TEXT DEFAULT '',
                active INTEGER NOT NULL DEFAULT 1,
                compacted INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        self.conn.commit()

    def insert(self, session_id, role, content, display_metadata=None, display_kind=''):
        raw = json.dumps(display_metadata) if display_metadata is not None else None
        cur = self.conn.execute(
            'INSERT INTO messages(session_id, role, content, display_metadata, display_kind, active) VALUES (?,?,?,?,?,1)',
            (session_id, role, content, raw, display_kind),
        )
        self.conn.commit()
        return cur.lastrowid

    def get(self, mid):
        row = self.conn.execute('SELECT * FROM messages WHERE id=?', (mid,)).fetchone()
        return dict(row) if row is not None else None

    def _execute_write(self, fn):
        res = fn(self.conn)
        self.conn.commit()
        return res

    def close(self):
        self.conn.close()


class UI26MessageIdentityV17Tests(unittest.TestCase):
    def setUp(self):
        self.db = FakeSessionDB()
        # Provide lightweight agent.context_compressor marker if Hermes runtime isn't on sys.path
        self._orig_agent = sys.modules.get('agent')
        self._orig_comp = sys.modules.get('agent.context_compressor')
        if 'agent.context_compressor' not in sys.modules:
            pkg = types.ModuleType('agent')
            comp = types.ModuleType('agent.context_compressor')
            comp._DB_PERSISTED_MARKER = '_db_persisted'
            sys.modules['agent'] = pkg
            sys.modules['agent.context_compressor'] = comp

    def tearDown(self):
        self.db.close()
        if self._orig_comp is None:
            sys.modules.pop('agent.context_compressor', None)
        else:
            sys.modules['agent.context_compressor'] = self._orig_comp
        if self._orig_agent is None:
            sys.modules.pop('agent', None)
        else:
            sys.modules['agent'] = self._orig_agent

    def _marker(self):
        from agent.context_compressor import _DB_PERSISTED_MARKER
        return _DB_PERSISTED_MARKER

    def test_saved_identity_commits_tree_lineage_and_preserves_media_evidence_without_overwriting_history(self):
        marker = self._marker()
        media_payload = {
            'schema': 'mimi_media_evidence_v1',
            'scope': {'session_id': 'sess-1'},
            'bindings': {'img:1234567890ab': {'ref': 'img:1234567890ab', 'session_id': 'sess-1'}},
        }
        user_id = self.db.insert('sess-1', 'user', 'edited prompt')
        asst_id = self.db.insert('sess-1', 'assistant', 'edited reply', display_metadata={identity.MEDIA_META: media_payload})

        agent = types.SimpleNamespace(_session_db=self.db, session_id='sess-1')
        identity.bind_turn(
            agent,
            origin_session_id='sess-origin',
            run_id='run-edit-1',
            stream_message_id='wire-edit-1',
            parent_message_id='40',
            branch_id='edit-1',
            edited_from_id='41',
        )
        identity.select_user_message(agent, {'role': 'user', marker: True, '_row_id': user_id})
        identity.select_final_message(agent, {'role': 'assistant', marker: True, '_row_id': asst_id})

        evidence = identity.saved_identity(agent, run_status='completed')
        self.assertIn('user', evidence)
        self.assertIn('assistant', evidence)
        self.assertEqual(evidence['assistant']['message_id'], asst_id)
        self.assertEqual(evidence['assistant']['run_status'], 'completed')

        # Re-read native SQLite rows and project via project_identity
        user_row = self.db.get(user_id)
        asst_row = self.db.get(asst_id)
        user_proj = identity.project_identity(user_row)
        asst_proj = identity.project_identity(asst_row)

        self.assertEqual(user_proj['branch_id'], 'edit-1')
        self.assertEqual(user_proj['parent_message_id'], '40')
        self.assertEqual(user_proj['edited_from_id'], '41')
        self.assertEqual(user_proj['native_message_identity']['message_id'], user_id)

        # Assistant row inherits persisted user row as parent_message_id and preserves V16 mimi_media_evidence_v1
        self.assertEqual(asst_proj['branch_id'], 'edit-1')
        self.assertEqual(asst_proj['parent_message_id'], str(user_id))
        self.assertEqual(asst_proj['display_metadata'][identity.MEDIA_META], media_payload)

        # Attempting to bind a different turn/branch onto the already-bound row MUST NOT overwrite it
        identity.bind_turn(
            agent,
            origin_session_id='sess-origin',
            run_id='run-stale',
            stream_message_id='wire-stale',
            parent_message_id='999',
            branch_id='rogue-branch',
        )
        identity.select_final_message(agent, {'role': 'assistant', marker: True, '_row_id': asst_id})
        self.assertEqual(identity.saved_identity(agent, run_status='failed'), {})
        after_proj = identity.project_identity(self.db.get(asst_id))
        self.assertEqual(after_proj['native_message_identity']['run_id'], 'run-edit-1')
        self.assertEqual(after_proj['branch_id'], 'edit-1')

    def test_project_identity_rejects_cross_session_media_and_preserves_legacy_shape_when_optional_absent(self):
        legacy_row = {
            'id': 7,
            'session_id': 's1',
            'role': 'assistant',
            'display_kind': '',
            'display_metadata': {
                identity.META: {
                    'origin_session_id': 's0',
                    'session_id': 's1',
                    'run_id': 'r1',
                    'stream_message_id': 'w1',
                    'message_id': 7,
                    'native_identity': 'verified',
                    'role': 'assistant',
                }
            },
        }
        proj = identity.project_identity(legacy_row)
        self.assertEqual(set(proj.keys()), {'native_message_identity'})

        tampered = {
            **legacy_row,
            'display_metadata': {
                **legacy_row['display_metadata'],
                identity.MEDIA_META: {'scope': {'session_id': 'other-session'}, 'bindings': {'img:1': {}}},
            },
        }
        tampered_proj = identity.project_identity(tampered)
        self.assertNotIn('display_metadata', tampered_proj)

        hidden = {**legacy_row, 'display_kind': 'hidden'}
        self.assertEqual(identity.project_identity(hidden), {})

    def test_validate_frame_identity_checks_tuple_and_monotonic_seq(self):
        ok, code = identity.validate_frame_identity(
            {'session_id': 's1', 'origin_session_id': 's0', 'run_id': 'r1', 'seq': 3},
            expected_origin_session_id='s0',
            expected_session_id='s1',
            expected_run_id='r1',
            last_seq=2,
        )
        self.assertTrue(ok)
        self.assertEqual(code, 'OK')

        for bad_frame, kwargs, expected_code in [
            ({'session_id': 's1', 'origin_session_id': 'wrong', 'run_id': 'r1', 'seq': 3},
             {'expected_origin_session_id': 's0', 'expected_run_id': 'r1', 'last_seq': 2}, 'ORIGIN_SESSION_MISMATCH'),
            ({'session_id': 's1', 'origin_session_id': 's0', 'run_id': 'r2', 'seq': 3},
             {'expected_origin_session_id': 's0', 'expected_run_id': 'r1', 'last_seq': 2}, 'RUN_MISMATCH'),
            ({'session_id': 's1', 'origin_session_id': 's0', 'run_id': 'r1', 'seq': 2},
             {'expected_origin_session_id': 's0', 'expected_run_id': 'r1', 'last_seq': 2}, 'STALE_OR_DUPLICATE_SEQ'),
            ({'session_id': 's1', 'origin_session_id': 's0', 'run_id': 'r1', 'seq': -1},
             {'expected_origin_session_id': 's0', 'expected_run_id': 'r1', 'last_seq': 0}, 'INVALID_SEQ'),
        ]:
            ok, code = identity.validate_frame_identity(bad_frame, **kwargs)
            self.assertFalse(ok)
            self.assertEqual(code, expected_code)

    @unittest.skipUnless(HERMES_SOURCE.is_dir(), 'pinned Hermes source tree required')
    def test_patched_sources_against_pinned_hermes_stamps_origin_session_id_and_commutes(self):
        paths = ('gateway/platforms/api_server.py', 'agent/turn_finalizer.py', 'agent/turn_context.py')
        sources = {p: (HERMES_SOURCE / p).read_text() for p in paths}
        patched = identity.patched_sources(sources)
        self.assertEqual(identity.patched_sources(patched), patched)
        self.assertIn('payload.setdefault("origin_session_id", self.session_id)', patched['gateway/platforms/api_server.py'])

        # Verify commutativity with patch_hermes_memory_prompt.py
        import patch_hermes_memory_prompt as mem_patch
        mem_patched = mem_patch.patched_source(sources['agent/turn_context.py'])
        both_a = identity.patched_sources({**sources, 'agent/turn_context.py': mem_patched})
        both_b = {**patched, 'agent/turn_context.py': mem_patch.patched_source(patched['agent/turn_context.py'])}
        self.assertEqual(both_a, both_b)


if __name__ == '__main__':
    unittest.main()
