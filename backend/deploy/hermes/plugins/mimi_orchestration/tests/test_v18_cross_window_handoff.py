"""COL02-COL04 tests for cross-window async handoff, InputAdapter 4-stage consumption, and MGRS G05/G07 enforcement."""
from __future__ import annotations

import asyncio
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import unittest

ROOT = Path(__file__).resolve().parents[5]
PLUGINS_DIR = ROOT / 'deploy' / 'hermes' / 'plugins'
for _p in (str(ROOT), str(PLUGINS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from mimi_orchestration.contracts import (
    ContractError,
    build_handoff_envelope,
    stable_id,
    validate_handoff_envelope,
    verify_handoff_grant,
)
from mimi_orchestration.input_adapter import InputAdapter
from mimi_orchestration.runtime import Runtime
from mimi_orchestration.schema import migrate
from mimi_orchestration.store import Store


class _FakeAdapter:
    def __init__(self, input_adapter=None):
        self.input_adapter = input_adapter
        self.started = []

    async def ensure_started(self, attempt_id, basis, execution_binding):
        self.started.append(attempt_id)
        return {'status': 'BOUND', 'native_ref': {'delegation_id': attempt_id, 'instance_id': 'host'}}

    async def observe(self, attempt_id):
        return {'status': 'BOUND', 'evidence_ref': 'obs:' + attempt_id, 'events': []}

    async def recovery_snapshot(self, attempt_id):
        return {'events': []}

    async def deliver(self, delivery_id, native_ref, inp, basis):
        if self.input_adapter is not None:
            return await self.input_adapter.deliver(delivery_id, native_ref, inp, basis)
        return {'status': 'QUEUED'}

    async def request_stop(self, attempt_id, native_ref, stop_id):
        return {'status': 'STOP_REQUESTED'}


def _capsule(ref='artifact:cap-1', body='{"answer":42}'):
    sha = hashlib.sha256(body.encode('utf-8')).hexdigest()
    return {'result_ref': f'{ref}@sha256:{sha}', 'body': body, 'sha256': sha, 'task_id': 't-src', 'result_id': 'r-src'}


class CrossWindowHandoffTests(unittest.TestCase):
    def _make_runtime(self, db_path=':memory:'):
        conn = sqlite3.connect(str(db_path), check_same_thread=False)
        migrate(conn)
        conn.commit()
        store = Store(conn)
        epoch = store.acquire_writer('test-owner')
        adapter = _FakeAdapter()
        rt = Runtime(
            store,
            adapter,
            writer_epoch=epoch,
            resolve_binding=lambda _: {'resource_capacities': {'cpu': 4}},
            verifiers={'ok': lambda t, e: True},
            interval=0.01,
        )
        ctx = {'principal_ref': 'owner', 'scope_ref': 'scope-a', 'origin_event_id': 'ev-0', 'writer_epoch': epoch}
        return conn, store, epoch, adapter, rt, ctx

    def test_mgrs_g05_g07_enforcement_rejects_wrong_group_profile_stale_revision_and_unauthorized_attachment(self):
        conn, store, epoch, _, rt, ctx = self._make_runtime()
        self.addCleanup(conn.close)
        rt.register_collab_grant(
            ctx,
            'grant-1',
            grant_id='g-ab',
            profile='work',
            allowed_groups=['grp-a', 'grp-b'],
            allowed_sessions=['win-a', 'win-b'],
            allowed_artifacts=['artifact:allowed@sha256:' + 'a' * 64],
            min_revision=2,
        )
        rt.propagate_requirement_revision(ctx, 'rev-2', source_session_id='win-a', new_revision=2)

        cap_sha = 'a' * 64
        valid_env = build_handoff_envelope(
            message_id='m-valid',
            source_session_id='win-a',
            target_session_id='win-b',
            source_group_id='grp-a',
            target_group_id='grp-b',
            grant_ref='g-ab',
            revision=2,
            scope_ref='scope-a',
            principal_ref='owner',
            profile='work',
            body='Deliver design spec',
            attachments=[{'kind': 'artifact', 'ref': f'artifact:allowed@sha256:{cap_sha}', 'sha256': cap_sha, 'profile': 'work'}],
        )
        res = rt.submit_handoff(ctx, 'ho-ok', valid_env)
        self.assertEqual(res['outcome'], 'ACCEPTED')
        self.assertEqual(res['refs']['stage'], 'Durable')

        # 1. Stale revision rejected
        stale_env = build_handoff_envelope(
            message_id='m-stale',
            source_session_id='win-a',
            target_session_id='win-b',
            source_group_id='grp-a',
            target_group_id='grp-b',
            grant_ref='g-ab',
            revision=1,
            scope_ref='scope-a',
            principal_ref='owner',
            profile='work',
            body='Old revision',
        )
        stale_res = rt.submit_handoff(ctx, 'ho-stale', stale_env)
        self.assertEqual(stale_res['outcome'], 'REJECTED')
        self.assertEqual(stale_res['waiting_reason'], 'STALE_REVISION')

        # 2. Wrong group rejected
        wrong_grp = build_handoff_envelope(
            message_id='m-grp',
            source_session_id='win-a',
            target_session_id='win-b',
            source_group_id='grp-a',
            target_group_id='grp-rogue',
            grant_ref='g-ab',
            revision=2,
            scope_ref='scope-a',
            principal_ref='owner',
            profile='work',
            body='Wrong group',
        )
        grp_res = rt.submit_handoff(ctx, 'ho-grp', wrong_grp)
        self.assertEqual(grp_res['outcome'], 'REJECTED')
        self.assertEqual(grp_res['waiting_reason'], 'WRONG_GROUP')

        # 3. Wrong profile rejected
        wrong_prof = build_handoff_envelope(
            message_id='m-prof',
            source_session_id='win-a',
            target_session_id='win-b',
            source_group_id='grp-a',
            target_group_id='grp-b',
            grant_ref='g-ab',
            revision=2,
            scope_ref='scope-a',
            principal_ref='owner',
            profile='personal',
            body='Cross profile',
        )
        prof_res = rt.submit_handoff(ctx, 'ho-prof', wrong_prof)
        self.assertEqual(prof_res['outcome'], 'REJECTED')
        self.assertEqual(prof_res['waiting_reason'], 'CROSS_PROFILE_FORBIDDEN')

        # 4. Unauthorized attachment rejected
        bad_att = build_handoff_envelope(
            message_id='m-att',
            source_session_id='win-a',
            target_session_id='win-b',
            source_group_id='grp-a',
            target_group_id='grp-b',
            grant_ref='g-ab',
            revision=2,
            scope_ref='scope-a',
            principal_ref='owner',
            profile='work',
            body='Unauthorized file',
            attachments=[{'kind': 'file', 'ref': 'artifact:secret', 'sha256': 'b' * 64}],
        )
        att_res = rt.submit_handoff(ctx, 'ho-att', bad_att)
        self.assertEqual(att_res['outcome'], 'REJECTED')
        self.assertEqual(att_res['waiting_reason'], 'UNAUTHORIZED_ATTACHMENT')

        # 5. Idempotency replay vs conflict
        replay = rt.submit_handoff(ctx, 'ho-ok', valid_env)
        self.assertEqual(replay['outcome'], 'REPLAYED')
        conflict_env = dict(valid_env, body='Mutated payload')
        conflict_env['envelope_sha256'] = stable_id({k: v for k, v in conflict_env.items() if k != 'envelope_sha256'})
        conflict = rt.submit_handoff(ctx, 'ho-conflict', conflict_env)
        self.assertEqual(conflict['outcome'], 'CONFLICT')

    def test_four_stage_consumption_progression_and_input_adapter_live_gating(self):
        async def _run():
            conn, store, epoch, fake_adapter, rt, ctx = self._make_runtime()
            try:
                cap = _capsule()
                rt.register_collab_grant(
                    ctx,
                    'g1',
                    grant_id='g-live',
                    profile='work',
                    allowed_groups=['grp-a', 'grp-b'],
                    allowed_sessions=['win-a', 'win-b'],
                    allowed_artifacts=[cap['result_ref']],
                    min_revision=1,
                )
                node = {
                    'node_key': 'b-task',
                    'goal': 'Consume handoff from Window A',
                    'context_refs': [],
                    'result_rule': {'kind': 'native_check', 'name': 'ok'},
                    'execution_profile_ref': 'seat-b',
                    'environment_ref': 'work',
                    'resource_claims': {'cpu': 1},
                }
                tid = rt.submit_plan(ctx, 'plan-1', 1, [node], [])['refs']['b-task']
                await rt.pump()
                task = store.get('tasks', tid)
                aid = task['current_attempt']
                attempt = store.get('attempts', aid)
                native_ref = attempt['native_ref']

                env = build_handoff_envelope(
                    message_id='msg-ho-1',
                    source_session_id='win-a',
                    target_session_id='win-b',
                    source_group_id='grp-a',
                    target_group_id='grp-b',
                    task_id=tid,
                    attempt_id=aid,
                    grant_ref='g-live',
                    revision=1,
                    scope_ref='scope-a',
                    principal_ref='owner',
                    profile='work',
                    body='Use verified capsule from A',
                    capsule_refs=[cap],
                )
                sub = rt.submit_handoff(ctx, 'sub-ho-1', env)
                self.assertEqual(sub['outcome'], 'ACCEPTED')
                did = sub['refs']['delivery_id']
                self.assertEqual(rt.get_handoff(did)['stage'], 'Durable')

                # Wire InputAdapter with host event emitters onto Runtime store
                seq = [0]

                def emit_ev(attempt_id, kind, evidence, fact_id=None):
                    seq[0] += 1
                    ev = dict(
                        event_id=f'{attempt_id}:{fact_id or kind}:{seq[0]}',
                        attempt_id=attempt_id,
                        native_ref=deepcopy(native_ref),
                        native_seq=seq[0],
                        kind=kind,
                        evidence_ref='ev:' + str(seq[0]),
                        **evidence,
                    )
                    rt.record_native_event(ev)
                    return ev

                def read_ev(attempt_id):
                    return [e for e in store.all('events') if e.get('attempt_id') == attempt_id]

                ia = InputAdapter(asyncio.get_running_loop(), rt, emit_ev, read_ev)
                fake_adapter.input_adapter = ia
                child = type('Child', (), {'session_id': 'win-b'})()
                ia.bind_child(child, aid, native_ref, rt.current_basis(aid))

                # Stage 2: Routed (input_queued / deliver) — NOT Consumed yet!
                await rt.pump()
                rt.route_handoff(ctx, 'route-1', did, target_session_id='win-b', target_group_id='grp-b', attempt_id=aid)
                stage_routed = ia.consumption_stage(aid, 'msg-ho-1')
                self.assertEqual(stage_routed['stage'], 'Routed')
                self.assertTrue(stage_routed['durable'])
                self.assertTrue(stage_routed['routed'])
                self.assertFalse(stage_routed['consumed'])
                self.assertFalse(stage_routed['accepted'])

                # Assemble request (request_included ONLY, no step_observed yet) -> still NOT Consumed!
                msgs = []
                ia.prepare_request(child, msgs)
                self.assertEqual(len(msgs), 1)
                self.assertIn('{"answer":42}', msgs[0]['content'])
                trace = ia.final_request(child, {'messages': msgs})
                stage_included = ia.consumption_stage(aid, 'msg-ho-1')
                self.assertFalse(stage_included['consumed'])
                self.assertTrue(stage_included['request_included'])
                self.assertFalse(stage_included['step_observed'])
                # Runtime must reject accept_handoff before step_observed!
                self.assertEqual(rt.accept_handoff(ctx, 'early-accept', did, result_ref='r:early')['outcome'], 'REJECTED')

                # Stage 3: Observe response -> BOTH request_included + step_observed -> Consumed!
                ia.observe_response(child, trace, {'ok': True})
                self.assertTrue(ia.tool_allowed(child))
                stage_consumed = ia.consumption_stage(aid, 'msg-ho-1')
                self.assertEqual(stage_consumed['stage'], 'Consumed')
                self.assertTrue(stage_consumed['consumed'])
                self.assertFalse(stage_consumed['accepted'])

                rt.record_handoff_consumption(ctx, 'consume-1', did, request_trace_id=trace, request_included=True, step_observed=True)
                self.assertEqual(rt.get_handoff(did)['stage'], 'Consumed')

                # Stage 4: Accepted with capsule & result proof
                acc = rt.accept_handoff(ctx, 'accept-1', did, result_ref=cap['result_ref'], capsule=cap)
                self.assertEqual(acc['outcome'], 'ACCEPTED')
                self.assertEqual(rt.get_handoff(did)['stage'], 'Accepted')
                self.assertEqual(rt.get_handoff(did)['acceptance_proof']['capsule_sha256'], cap['sha256'])

                # Mid-turn grant revocation immediately disables tool_allowed!
                rt.revoke_collab_grant(ctx, 'rev-g', grant_id='g-live', reason='user_revoked')
                self.assertFalse(ia.tool_allowed(child))
            finally:
                conn.close()

        asyncio.run(_run())

    def test_revision_invalidation_and_restart_reconciliation_leave_private_sessions_untouched(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / 'orch.db'
            conn, store, epoch, _, rt, ctx = self._make_runtime(db_path)
            rt.register_collab_grant(
                ctx,
                'g-ab',
                grant_id='g-ab',
                profile='work',
                allowed_groups=['grp-a', 'grp-b'],
                allowed_sessions=['win-a', 'win-b'],
            )
            rt.register_collab_grant(
                ctx,
                'g-priv',
                grant_id='g-priv',
                profile='work',
                allowed_groups=['grp-priv'],
                allowed_sessions=['priv-x', 'priv-y'],
            )
            env_downstream = build_handoff_envelope(
                message_id='m-ab',
                source_session_id='win-a',
                target_session_id='win-b',
                source_group_id='grp-a',
                target_group_id='grp-b',
                grant_ref='g-ab',
                revision=1,
                scope_ref='scope-a',
                principal_ref='owner',
                profile='work',
                body='Draft v1',
            )
            env_private = build_handoff_envelope(
                message_id='m-priv',
                source_session_id='priv-x',
                target_session_id='priv-y',
                source_group_id='grp-priv',
                target_group_id='grp-priv',
                grant_ref='g-priv',
                revision=1,
                scope_ref='scope-a',
                principal_ref='owner',
                profile='work',
                body='Private independent session',
            )
            did_ab = rt.submit_handoff(ctx, 'sub-ab', env_downstream)['refs']['delivery_id']
            did_priv = rt.submit_handoff(ctx, 'sub-priv', env_private)['refs']['delivery_id']

            # User edits requirement in Window A -> invalidates A->B handoff, leaves private session untouched!
            prop = rt.propagate_requirement_revision(ctx, 'rev-up', source_session_id='win-a', new_revision=2, reason='user_edited_in_A')
            self.assertEqual(prop['refs']['invalidated_delivery_ids'], [did_ab])
            self.assertTrue(rt.get_handoff(did_ab)['invalidated'])
            self.assertEqual(rt.get_handoff(did_ab)['invalidated_reason'], 'STALE_REVISION')
            self.assertFalse(rt.get_handoff(did_priv)['invalidated'])
            conn.close()

            # Simulate restart/reopen with new writer epoch & reconcile durable state + incremental events
            conn2 = sqlite3.connect(str(db_path), check_same_thread=False)
            migrate(conn2)
            conn2.commit()
            store2 = Store(conn2)
            epoch2 = store2.acquire_writer('restarted-owner')
            rt2 = Runtime(store2, _FakeAdapter(), writer_epoch=epoch2, resolve_binding=lambda _: {'resource_capacities': {'cpu': 4}})
            reconciled = rt2.reconcile_handoff(idempotency_key=env_downstream['idempotency_key'])
            self.assertEqual(reconciled['delivery_id'], did_ab)
            self.assertTrue(reconciled['invalidated'])
            evs = rt2.collab_events(after_seq=0, scope_ref='scope-a')
            self.assertTrue(any(e['kind'] == 'revision_invalidated' and e['delivery_id'] == did_ab for e in evs))
            self.assertEqual(rt2.collab_events(after_seq=evs[-1]['seq'], scope_ref='scope-a'), [])
            conn2.close()


if __name__ == '__main__':
    unittest.main()
