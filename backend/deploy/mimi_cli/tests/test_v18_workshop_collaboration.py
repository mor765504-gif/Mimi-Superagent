"""COL01-COL04 tests for WorkshopCollaborationHub, NativeWorkshop, and server feature endpoints."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[3]
PLUGINS_DIR = ROOT / 'deploy' / 'hermes' / 'plugins'
CORE_DIR = ROOT / 'core'
FRONTEND_DIR = ROOT / 'frontend'
for _p in (str(ROOT), str(PLUGINS_DIR), str(CORE_DIR), str(FRONTEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from assisthub_core.groups import GroupsService
from assisthub_core.store import Store as CoreStore
from assisthub_core.ui26_profiles import NativeReadback
from deploy.mimi_cli.mimi_collaboration_features import (
    WorkshopCollaborationError,
    WorkshopCollaborationHub,
)
from deploy.mimi_cli.mimi_workshop import build as build_workshop
from mimi_orchestration.runtime import Runtime
from mimi_orchestration.schema import migrate as migrate_orch
from mimi_orchestration.store import Store as OrchStore
from server.app import App, Request
from server.features.groups.feature import register as register_groups
from server.features.target_role.feature import register as register_target_role
from server.features.workshop_redo.feature import register as register_workshop_redo
from server.shared.profiles_host import ProfilesHost


class _Executor:
    async def ensure_started(self, attempt_id, basis, execution_binding):
        return {'status': 'BOUND', 'native_ref': {'delegation_id': attempt_id}}


class WorkshopCollaborationTests(unittest.TestCase):
    def _auth(self, principal='owner', profile='work', seats=('seat-a', 'seat-b', 'seat-c'), sessions=()):
        return {
            'authenticated': True,
            'principal': principal,
            'profile': profile,
            'allowed_seats': list(seats),
            'allowed_sessions': list(sessions),
        }

    def test_col01_cross_group_discussion_mentions_reply_loop_breaker_and_flags(self):
        auth = self._auth()
        seen_selector_inputs = []

        def model_selector(ctx):
            seen_selector_inputs.append(ctx['text'])
            if 'silent' in ctx['text']:
                return []
            if 'all-review' in ctx['text']:
                return ['seat-a', 'seat-b']
            return ['seat-a']

        hub = WorkshopCollaborationHub(model_speaker_selector=model_selector, default_hop_budget=3, max_loop_repeats=2)
        hub.register_group(auth, group_id='grp-1', session_id='sess-g1', name='Design', members=['seat-a', 'seat-b'])
        hub.register_group(auth, group_id='grp-2', session_id='sess-g2', name='QA', members=['seat-c'])
        hub.register_window(auth, window_id='win-g1-a', session_id='sess-g1', group_id='grp-1', seat_id='seat-a')
        hub.register_window(auth, window_id='win-g1-b', session_id='sess-g1', group_id='grp-1', seat_id='seat-b')
        hub.register_window(auth, window_id='win-priv', session_id='sess-priv', private=True)

        # Natural message: model picks 0, 1, or multiple speakers without forcing heavy engineering task.
        r0 = hub.discuss(auth, group_id='grp-1', window_id='win-g1-a', text='silent note')
        self.assertEqual(r0['selected_speakers'], [])
        self.assertFalse(r0['requires_formal_task'])

        r_multi = hub.discuss(auth, group_id='grp-1', window_id='win-g1-a', text='all-review check this')
        self.assertEqual(r_multi['selected_speakers'], ['seat-b'])  # sender seat-a excluded

        # @mention seat and @group routing
        r_mention = hub.discuss(auth, group_id='grp-1', window_id='win-g1-a', text='Please look @seat-b and @grp-2')
        self.assertEqual(r_mention['selected_speakers'], ['seat-b'])
        self.assertEqual(r_mention['target_groups'], ['grp-2'])
        self.assertEqual(r_mention['message']['source_jump']['source_group_id'], 'grp-1')

        # Reply-to routes back to original message's sender_seat
        r_orig = hub.discuss(auth, group_id='grp-1', window_id='win-g1-b', sender_seat='seat-b', text='Initial proposal')
        r_reply = hub.discuss(auth, group_id='grp-1', window_id='win-g1-a', sender_seat='seat-a', reply_to=r_orig['message']['message_id'], text='Follow-up question')
        self.assertEqual(r_reply['selected_speakers'], ['seat-b'])

        # Cautious @everyone denied when allow_everyone=False
        r_ev_denied = hub.discuss(auth, group_id='grp-1', window_id='win-g1-a', text='@everyone look now')
        self.assertEqual(r_ev_denied['speaker_mode'], 'everyone_denied')
        self.assertEqual(r_ev_denied['selected_speakers'], [])

        # Hop budget & infinite-chatter loop breaker
        topic = hub._stable('ping-pong')
        chain = [
            {'sender': 'seat-a', 'target': 'seat-b', 'topic': topic},
            {'sender': 'seat-a', 'target': 'seat-b', 'topic': topic},
        ]
        r_loop = hub.discuss(auth, group_id='grp-1', window_id='win-g1-a', sender_seat='seat-a', text='ping-pong', mentions=['seat-b'], causality_chain=chain)
        self.assertTrue(r_loop['loop_broken'])
        self.assertEqual(r_loop['stop_reason'], 'INFINITE_CHATTER_LOOP_BROKEN')
        self.assertEqual(r_loop['selected_speakers'], [])

        r_hop = hub.discuss(auth, group_id='grp-1', window_id='win-g1-a', text='@seat-b hop', causality_chain=[{}, {}, {}])
        self.assertTrue(r_hop['loop_broken'])
        self.assertEqual(r_hop['stop_reason'], 'HOP_BUDGET_EXCEEDED')

        # Sensitive approvals/login/payment route ONLY to takeover window, never broadcast
        r_sens = hub.discuss(
            auth,
            group_id='grp-1',
            window_id='win-g1-a',
            kind='payment_takeover',
            takeover_window_id='win-priv',
            text='Confirm card payment in secure window',
        )
        self.assertFalse(r_sens['broadcast'])
        self.assertEqual(r_sens['takeover_window_id'], 'win-priv')
        self.assertIsNone(r_sens['message']['group_id'])

        # Mute / DND / stop_forwarding / reply_in_group_only flags
        hub.set_flags(auth, group_id='grp-1', stop_forwarding=True, reply_in_group_only=True)
        r_stopped = hub.discuss(auth, group_id='grp-1', window_id='win-g1-a', text='@seat-b stopped?')
        self.assertEqual(r_stopped['stop_reason'], 'STOP_FORWARDING')
        self.assertEqual(r_stopped['selected_speakers'], [])

    def test_col02_col03_col04_roundtrip_unknown_ack_restart_busy_unread_and_mgrs(self):
        auth = self._auth()
        other_profile_auth = self._auth(profile='personal')
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / 'collab.sqlite'
            hub = WorkshopCollaborationHub(journal_path=db_path)
            hub.register_group(auth, group_id='grp-a', session_id='sess-a', name='Group A', members=['seat-a'])
            hub.register_group(auth, group_id='grp-b', session_id='sess-b', name='Group B', members=['seat-b'])
            hub.register_window(auth, window_id='win-a', session_id='sess-a', group_id='grp-a', seat_id='seat-a')
            hub.register_window(auth, window_id='win-b', session_id='sess-b', group_id='grp-b', seat_id='seat-b', active_turn_id='run-busy', steer_supported=False)
            hub.register_window(auth, window_id='win-priv', session_id='sess-priv', private=True)

            cap_body = 'verified-artifact-bytes'
            cap_sha = hashlib.sha256(cap_body.encode('utf-8')).hexdigest()
            cap_ref = f'artifact:spec@sha256:{cap_sha}'
            hub.register_grant(
                auth,
                grant_id='grant-ab',
                allowed_groups=['grp-a', 'grp-b'],
                allowed_sessions=['sess-a', 'sess-b'],
                allowed_artifacts=[cap_ref],
                min_revision=1,
            )

            # Active turn busy boundary: queues instead of colliding; simulate lost ACK then reconcile cleanly.
            with self.assertRaises(WorkshopCollaborationError) as lost:
                hub.send_handoff(
                    auth,
                    source_session_id='sess-a',
                    target_session_id='sess-b',
                    source_group_id='grp-a',
                    target_group_id='grp-b',
                    source_window_id='win-a',
                    target_window_id='win-b',
                    grant_ref='grant-ab',
                    revision=1,
                    body='Inspect spec',
                    attachments=[{'kind': 'artifact', 'ref': cap_ref, 'sha256': cap_sha}],
                    idempotency_key='idem-ab-1',
                    simulate_unknown_ack=True,
                )
            self.assertEqual(lost.exception.code, 'OUTCOME_UNKNOWN')

            # Reconcile / retry with same idempotency_key returns single durable record (no duplicate).
            rec = hub.reconcile_handoff(auth, idempotency_key='idem-ab-1')
            replay = hub.send_handoff(
                auth,
                source_session_id='sess-a',
                target_session_id='sess-b',
                source_group_id='grp-a',
                target_group_id='grp-b',
                source_window_id='win-a',
                target_window_id='win-b',
                grant_ref='grant-ab',
                revision=1,
                body='Inspect spec',
                attachments=[{'kind': 'artifact', 'ref': cap_ref, 'sha256': cap_sha}],
                idempotency_key='idem-ab-1',
            )
            self.assertEqual(rec['delivery_id'], replay['delivery_id'])
            self.assertEqual(rec['delivery_state'], 'QUEUED_FOR_ACTIVE_TURN')
            self.assertEqual(rec['source_jump']['source_window_id'], 'win-a')

            # Unread count incremented accurately on win-b; cross-profile read denied!
            inbox_b = hub.inbox(auth, window_id='win-b', session_id='sess-b')
            self.assertEqual(inbox_b['unread_count'], 1)
            self.assertEqual(len(inbox_b['items']), 1)
            with self.assertRaises(WorkshopCollaborationError) as prof_err:
                hub.inbox(other_profile_auth, window_id='win-b', session_id='sess-b')
            self.assertEqual(prof_err.exception.status, 403)

            # B consumes & accepts -> returns result to A without copy-paste
            hub.mark_consumed(auth, rec['delivery_id'], request_trace_id='tr-1', request_included=True, step_observed=True)
            accepted = hub.mark_accepted(auth, rec['delivery_id'], result_ref=cap_ref)
            self.assertEqual(accepted['stage'], 'Accepted')

            hub.set_flags(auth, window_id='win-b', clear_active_turn=True)
            hub.mark_read(auth, window_id='win-b', session_id='sess-b')
            self.assertEqual(hub.inbox(auth, window_id='win-b', session_id='sess-b')['unread_count'], 0)

            # B -> A reply handoff
            back = hub.send_handoff(
                auth,
                source_session_id='sess-b',
                target_session_id='sess-a',
                source_group_id='grp-b',
                target_group_id='grp-a',
                source_window_id='win-b',
                target_window_id='win-a',
                grant_ref='grant-ab',
                revision=1,
                reply_to=rec['message_id'],
                causality_chain=[{'sender': 'sess-a', 'target': 'sess-b', 'message_id': rec['message_id']}],
                body='B completed review',
                attachments=[{'kind': 'artifact', 'ref': cap_ref, 'sha256': cap_sha}],
            )
            self.assertEqual(back['source_jump']['reply_to'], rec['message_id'])

            # Requirement revision in Window A invalidates stale v1 handoffs but leaves private session untouched
            inv = hub.revise_requirement(auth, source_session_id='sess-a', new_revision=2, source_group_id='grp-a')
            self.assertIn(rec['delivery_id'], inv['invalidated_delivery_ids'])

            # Restart recovery from same SQLite path
            hub2 = WorkshopCollaborationHub(journal_path=db_path)
            evs = hub2.events(auth, after_seq=0)
            self.assertGreaterEqual(len(evs['events']), 3)
            self.assertEqual(hub2.reconcile_handoff(auth, delivery_id=back['delivery_id'])['envelope']['body'], 'B completed review')

    def test_workshop_redo_structured_projection_events_and_server_routes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / 'repo'
            repo.mkdir()
            (repo / 'README.md').write_text('hello\n')
            subprocess.run(['git', 'init', '-q', '-b', 'main', str(repo)], check=True)
            subprocess.run(['git', '-C', str(repo), 'add', '--all'], check=True)
            subprocess.run(['git', '-C', str(repo), '-c', 'user.name=T', '-c', 'user.email=t@example.invalid', 'commit', '-qm', 'init'], check=True)

            core = CoreStore(root / 'core.db', root / 'blobs')
            core.conn.executescript((CORE_DIR / 'assisthub_core' / 'ui26_schema_groups.sql').read_text())
            conn = sqlite3.connect(root / 'native.db', check_same_thread=False)
            migrate_orch(conn)
            conn.commit()
            orch_store = OrchStore(conn)
            epoch = orch_store.acquire_writer('workshop-collab-test')

            scope = ('owner', 'default')
            port = object()
            auth = self._auth(principal='owner', profile='default', seats=('seat-a', 'seat-b'), sessions=('s-priv',))
            host = ProfilesHost(
                SimpleNamespace(store=core),
                selectors={scope: 'sel'},
                identity_for=lambda _: auth,
                scopes={scope: {'bindings': {'mimi': 'default'}, 'config_revision': '1', 'native_port': port, 'clients': {'default': object()}, 'issuer_id': 't', 'issuer_key': b'x' * 32}},
            )
            c1 = host.services[scope]
            r = c1.reserve('mimi', 'create')
            a = c1.mark_native_attempt(port, r['route_id'], r['revision'])
            route = c1.complete_native(port, NativeReadback(a['route_id'], a['attempt_id'], a['native_sid'], 'default', 'created'), a['revision'])
            sid = route['native_sid']
            env = c1.issue_turn(port, 'turn', sid, 'POST', f'/api/sessions/{sid}/chat', b'{}')
            admitted = c1.admit_turn(port, env, native_sid=sid, hermes_profile='default', method='POST', path=f'/api/sessions/{sid}/chat', body=b'{}')

            rt = Runtime(orch_store, _Executor(), writer_epoch=epoch, resolve_binding=lambda _: {'resource_capacities': {'cpu': 2}})
            ctx = {'principal_ref': 'p', 'scope_ref': 's', 'origin_event_id': 'ev', 'writer_epoch': epoch}
            node = {'node_key': 'n1', 'goal': 'Test projection', 'context_refs': [], 'result_rule': {'kind': 'native_check', 'name': 'ok'}, 'execution_profile_ref': 'seat-a', 'environment_ref': 'work', 'resource_claims': {'cpu': 1}}
            tid = rt.submit_plan(ctx, 'plan-proj', 1, [node], [])['refs']['n1']
            import asyncio
            asyncio.run(rt.pump())
            task = orch_store.get('tasks', tid)
            aid = task['current_attempt']
            att = orch_store.get('attempts', aid)
            with orch_store.atomic(epoch):
                task['ui26_turn_ref'] = {'scope': list(scope), 'operation_id': admitted['operation_id']}
                task['group_id'] = 'grp-1'
                task['message_id'] = 'msg-1'
                orch_store.put('tasks', tid, task)
            rt.record_native_event({'event_id': 'ev-start', 'attempt_id': aid, 'native_ref': att['native_ref'], 'native_seq': 1, 'kind': 'execution_started', 'evidence_ref': 'e1'})
            rt.record_native_event({'event_id': 'ev-step', 'attempt_id': aid, 'native_ref': att['native_ref'], 'native_seq': 2, 'kind': 'step_observed', 'request_trace_id': 'tr-1', 'evidence_ref': 'e2'})

            options, cleanup = build_workshop(
                core_host=SimpleNamespace(store=core),
                profile_host=host,
                native=rt,
                scope=scope,
                workspace=repo,
                repo_id='local',
                state_dir=root,
                execution_profiles={'seat-a': {}, 'seat-b': {}},
            )
            try:
                control = options['services']['workshop_control']
                groups_core = GroupsService(core)
                app = App(services={
                    **options['services'],
                    'org_formal': options['registry'],
                    'mimi_profiles': host,
                    'workshop_collaboration': control.collaboration,
                    'groups': {'core': groups_core, 'sessions': SimpleNamespace(
                        provision=lambda item, request_key=None: {'id': item['session_id']},
                        rename=lambda sid, name: {'id': sid, 'title': name},
                        delete=lambda sid, request_key=None: {'id': sid, 'deleted': True},
                        messages=lambda sid: {'session_id': sid, 'data': []},
                    ), 'seats': lambda _: {'contract_version': 'seats.v1', 'seats': [
                        {'seat_id': 'seat-a', 'name': 'A', 'status': 'active'},
                        {'seat_id': 'seat-b', 'name': 'B', 'status': 'active'},
                    ]}},
                    'target_role': {'authorize_session': lambda identity, s: s in identity.get('allowed_sessions', []) or True},
                })
                app.set_auth_provider(lambda _: auth)
                register_workshop_redo(app)
                register_groups(app)
                register_target_role(app)

                # Verify COL04 structured cursor/snapshot fields on workshop_redo/tasks & /events
                st, snap = app.handle(Request('GET', '/api/features/workshop_redo/tasks', {}, {}, None))
                self.assertEqual(st, 200)
                self.assertEqual(snap['scope'], {'principal': 'owner', 'profile': 'default'})
                self.assertEqual(snap['cursor_seq'], 2)
                t0 = snap['tasks'][0]
                for field in ('scope', 'group_id', 'session_id', 'message_id', 'task_id', 'attempt_id', 'revision', 'seq', 'stage', 'acceptance_proof', 'delivery_receipt'):
                    self.assertIn(field, t0)
                self.assertEqual(t0['group_id'], 'grp-1')
                self.assertEqual(t0['session_id'], sid)
                self.assertEqual(t0['seq'], 2)
                self.assertIsNone(t0['acceptance_proof'])

                st_ev, ev_page = app.handle(Request('GET', '/api/features/workshop_redo/events', {'after_seq': ['1'], 'limit': ['10']}, {}, None))
                self.assertEqual(st_ev, 200)
                self.assertEqual(len(ev_page['events']), 1)
                self.assertEqual(ev_page['events'][0]['seq'], 2)
                self.assertEqual(ev_page['next_seq'], 2)
                self.assertEqual(ev_page['cursor_seq'], 2)
                self.assertFalse(ev_page['has_more'])

                # Verify groups & target_role collaboration endpoints end-to-end
                _, g1_resp = app.handle(Request('POST', '/api/features/groups/items', {}, {}, {'name': 'G1', 'members': ['seat-a'], 'request_key': 'g1'}))
                _, g2_resp = app.handle(Request('POST', '/api/features/groups/items', {}, {}, {'name': 'G2', 'members': ['seat-b'], 'request_key': 'g2'}))
                g1, g2 = g1_resp['item'], g2_resp['item']

                st_d, disc = app.handle(Request('POST', f"/api/features/groups/items/{g1['resource_id']}/discuss", {}, {}, {'text': 'Hello @seat-a', 'sender_seat': 'user'}))
                self.assertEqual(st_d, 200)
                self.assertEqual(disc['selected_speakers'], ['seat-a'])
                self.assertFalse(disc['requires_formal_task'])

                control.collaboration.register_grant(auth, grant_id='g-route', allowed_groups=[g1['resource_id'], g2['resource_id']], allowed_sessions=[g1['session_id'], g2['session_id']])
                st_h, ho = app.handle(Request('POST', '/api/features/target_role/handoffs', {}, {}, {
                    'source_session_id': g1['session_id'],
                    'target_session_id': g2['session_id'],
                    'source_group_id': g1['resource_id'],
                    'target_group_id': g2['resource_id'],
                    'grant_ref': 'g-route',
                    'revision': 1,
                    'body': 'Cross-window HTTP handoff',
                }))
                self.assertEqual(st_h, 201)
                self.assertEqual(ho['stage'], 'Routed')

                st_in, inbox = app.handle(Request('GET', f"/api/features/target_role/sessions/{g2['session_id']}/inbox", {}, {}, None))
                self.assertEqual(st_in, 200)
                self.assertEqual(len(inbox['items']), 1)

                st_ce, cevs = app.handle(Request('GET', '/api/features/target_role/collab/events', {'after_seq': ['0']}, {}, None))
                self.assertEqual(st_ce, 200)
                self.assertGreaterEqual(len(cevs['events']), 2)
            finally:
                cleanup()
                conn.close()
                core.close()

    def test_stop_forwarding_flag_survives_subsequent_group_and_window_registration(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            core = CoreStore(root / 'core.sqlite3', root / 'blobs')
            auth = {
                'authenticated': True,
                'principal': 'owner',
                'profile': 'default',
                'allowed_sessions': [],
                'allowed_seats': ['seat-a', 'seat-b'],
            }
            hub = WorkshopCollaborationHub(journal_path=root / 'collab.sqlite3', scope=('owner', 'default'))
            try:
                groups_core = GroupsService(core)
                app = App(services={
                    'workshop_collaboration': hub,
                    'groups': {'core': groups_core, 'sessions': SimpleNamespace(
                        provision=lambda item, request_key=None: {'id': item['session_id']},
                        rename=lambda sid, name: {'id': sid, 'title': name},
                        delete=lambda sid, request_key=None: {'id': sid, 'deleted': True},
                        messages=lambda sid: {'session_id': sid, 'data': []},
                    ), 'seats': lambda _: {'contract_version': 'seats.v1', 'seats': [
                        {'seat_id': 'seat-a', 'name': 'A', 'status': 'active'},
                        {'seat_id': 'seat-b', 'name': 'B', 'status': 'active'},
                    ]}},
                    'target_role': {'authorize_session': lambda identity, s: True},
                })
                app.set_auth_provider(lambda _: auth)
                register_groups(app)
                register_target_role(app)

                _, g1_resp = app.handle(Request('POST', '/api/features/groups/items', {}, {}, {'name': 'G1', 'members': ['seat-a'], 'request_key': 'sf-g1'}))
                _, g2_resp = app.handle(Request('POST', '/api/features/groups/items', {}, {}, {'name': 'G2', 'members': ['seat-b'], 'request_key': 'sf-g2'}))
                g1, g2 = g1_resp['item'], g2_resp['item']
                hub.register_grant(
                    auth,
                    grant_id='g-sf-route',
                    allowed_groups=[g1['resource_id'], g2['resource_id']],
                    allowed_sessions=[g1['session_id'], g2['session_id']],
                )

                # 1. Enable stop_forwarding on G1 via PATCH /flags
                st_flag, flag_res = app.handle(Request(
                    'PATCH',
                    f"/api/features/groups/items/{g1['resource_id']}/flags",
                    {},
                    {},
                    {'stop_forwarding': True, 'reply_in_group_only': True},
                ))
                self.assertEqual(st_flag, 200)
                self.assertTrue(flag_res['group']['stop_forwarding'])
                self.assertTrue(flag_res['group']['reply_in_group_only'])

                # 2. Subsequent GET /collab calls hub.register_group -> must NOT wipe stop_forwarding
                st_collab, _ = app.handle(Request('GET', f"/api/features/groups/items/{g1['resource_id']}/collab", {}, {}, None))
                self.assertEqual(st_collab, 200)

                # 3. Updating another flag (muted=True) also calls hub.register_group -> must preserve stop_forwarding
                st_mute, mute_res = app.handle(Request(
                    'PATCH',
                    f"/api/features/groups/items/{g1['resource_id']}/flags",
                    {},
                    {},
                    {'muted': True},
                ))
                self.assertEqual(st_mute, 200)
                self.assertTrue(mute_res['group']['muted'])
                self.assertTrue(mute_res['group']['stop_forwarding'], 'PATCH /flags(muted) must preserve stop_forwarding')
                self.assertTrue(mute_res['group']['reply_in_group_only'])

                # 4. Subsequent POST /discuss calls hub.register_group -> must keep stop_forwarding enforced
                st_disc, disc = app.handle(Request(
                    'POST',
                    f"/api/features/groups/items/{g1['resource_id']}/discuss",
                    {},
                    {},
                    {'text': 'Follow up @seat-a', 'sender_seat': 'user'},
                ))
                self.assertEqual(st_disc, 200)
                self.assertEqual(disc['selected_speakers'], [])
                self.assertEqual(disc['stop_reason'], 'STOP_FORWARDING')

                # 5. Cross-group handoff from G1 must still be blocked by stop_forwarding
                from server.shared.transport import ApiError
                with self.assertRaises(ApiError) as ctx_ho:
                    app.handle(Request('POST', '/api/features/target_role/handoffs', {}, {}, {
                        'source_session_id': g1['session_id'],
                        'target_session_id': g2['session_id'],
                        'source_group_id': g1['resource_id'],
                        'target_group_id': g2['resource_id'],
                        'grant_ref': 'g-sf-route',
                        'revision': 1,
                        'body': 'Must be blocked after re-registration',
                    }))
                self.assertEqual(ctx_ho.exception.status, 409)
                self.assertEqual(ctx_ho.exception.code, 'STOP_FORWARDING')

                # 6. Window re-registration must also preserve stop_forwarding unless explicitly overridden
                hub.register_window(auth, window_id='win-sf', session_id=g1['session_id'], group_id=g1['resource_id'], seat_id='seat-a')
                hub.set_flags(auth, window_id='win-sf', stop_forwarding=True, muted=True)
                win_after = hub.register_window(auth, window_id='win-sf', session_id=g1['session_id'], group_id=g1['resource_id'], seat_id='seat-a')
                self.assertTrue(win_after['stop_forwarding'])
                self.assertTrue(win_after['muted'])
                win_cleared = hub.register_window(auth, window_id='win-sf', session_id=g1['session_id'], group_id=g1['resource_id'], seat_id='seat-a', stop_forwarding=False)
                self.assertFalse(win_cleared['stop_forwarding'])
                self.assertTrue(win_cleared['muted'])
            finally:
                core.close()


if __name__ == '__main__':
    unittest.main()
