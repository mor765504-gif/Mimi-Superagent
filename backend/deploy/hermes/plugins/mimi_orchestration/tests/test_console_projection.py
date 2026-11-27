import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path

from mimi_orchestration.schema import migrate
from mimi_orchestration.store import Store
from mimi_orchestration.runtime import Runtime
from mimi_orchestration.gateway import GatewayService


class _FakeAdapter:
    def __init__(self):
        self.started = []
        self.stopped = []

    async def ensure_started(self, attempt_id, basis, execution_binding):
        self.started.append(attempt_id)
        return {'status': 'BOUND', 'native_ref': {'delegation_id': 'mimi-' + attempt_id[:32].ljust(32, '0')}}

    async def request_stop(self, attempt_id, native_ref, stop_id):
        self.stopped.append(attempt_id)
        return {'status': 'STOP_REQUESTED', 'native_ref': native_ref}

    async def observe(self, attempt_id):
        return {'status': 'RUNNING'}

    async def recovery_snapshot(self, attempt_id):
        return {'events': []}

    async def deliver(self, delivery_id, native_ref, input, basis):
        return {'status': 'QUEUED'}


class ConsoleProjectionTests(unittest.TestCase):
    def _make_runtime(self, adapter=None, capacities=None):
        conn = sqlite3.connect(':memory:')
        migrate(conn)
        conn.commit()
        store = Store(conn)
        epoch = store.acquire_writer('w11-test')
        caps = capacities if capacities is not None else {'cpu': 4}
        rt = Runtime(
            store,
            adapter or _FakeAdapter(),
            writer_epoch=epoch,
            resolve_binding=lambda task: {
                'resource_capacities': dict(caps),
                **({k: task[k] for k in ('environment_id', 'node_id', 'window_id') if task.get(k)}),
            },
        )
        ctx = dict(principal_ref='p1', scope_ref='s1', origin_event_id='ev1', writer_epoch=epoch)
        return conn, store, rt, ctx

    def test_wait_hold_persists_before_admission_and_survives_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / 'native.db'
            conn = sqlite3.connect(db_path)
            migrate(conn)
            conn.commit()
            store = Store(conn)
            epoch = store.acquire_writer('one')
            adapter = _FakeAdapter()
            rt = Runtime(store, adapter, writer_epoch=epoch, resolve_binding=lambda _: {'resource_capacities': {'cpu': 2}})
            ctx = dict(principal_ref='p', scope_ref='s', origin_event_id='o', writer_epoch=epoch)
            node = dict(
                node_key='n1', goal='held task', context_refs=[],
                result_rule={'kind': 'native_check', 'name': 'check'},
                execution_profile_ref='inherit', environment_ref='work', resource_claims={'cpu': 1},
            )
            tid = rt.submit_plan(ctx, 'sub', 1, [node], [])['refs']['n1']
            self.assertEqual(rt.set_hold(ctx, 'h1', tid, 1, 0, True, 'manual pause')['outcome'], 'ACCEPTED')
            asyncio.run(rt.pump())
            self.assertIsNone(store.get('tasks', tid)['current_attempt'])
            self.assertEqual(store.get('tasks', tid)['waiting_reason'], 'WAIT_HOLD')
            conn.close()

            conn = sqlite3.connect(db_path)
            store = Store(conn)
            epoch = store.acquire_writer('two')
            rt = Runtime(store, adapter, writer_epoch=epoch, resolve_binding=lambda _: {'resource_capacities': {'cpu': 2}})
            ctx['writer_epoch'] = epoch
            asyncio.run(rt.pump())
            self.assertIsNone(store.get('tasks', tid)['current_attempt'])
            self.assertEqual(store.get('tasks', tid)['waiting_reason'], 'WAIT_HOLD')
            console = rt.console_snapshot(ctx, repo_id='repo')
            self.assertEqual(len(console['queues']), 1)
            self.assertTrue(console['queues'][0]['admission_held'])
            conn.close()

    def test_parent_child_tree_env_node_window_and_missing_stay_none(self):
        conn, store, rt, ctx = self._make_runtime()
        try:
            parent_node = dict(
                node_key='parent', goal='Parent task', context_refs=[],
                result_rule={'kind': 'native_check', 'name': 'check'},
                execution_profile_ref='seat-a', environment_ref='work',
                environment_id='env:vm:ubuntu-1', node_id='node:mini-1', window_id='win:browser:42',
                resource_claims={'cpu': 1},
            )
            child_node = dict(
                node_key='child', goal='Child task', context_refs=[],
                parent_task_id='parent',
                result_rule={'kind': 'native_check', 'name': 'check'},
                execution_profile_ref='seat-b', environment_ref='work',
                resource_claims={'cpu': 1},
            )
            out = rt.submit_plan(ctx, 'plan-tree', 1, [parent_node, child_node], [])
            self.assertEqual(out['outcome'], 'ACCEPTED')
            parent_id, child_id = out['refs']['parent'], out['refs']['child']

            async def pump_n():
                for _ in range(3):
                    await rt.pump()
            asyncio.run(pump_n())

            p_task = store.get('tasks', parent_id)
            p_att = store.get('attempts', p_task['current_attempt'])
            rt.record_native_event(dict(
                event_id='ev-start', attempt_id=p_att['attempt_id'], native_ref=p_att['native_ref'],
                native_seq=1, kind='execution_started', evidence_ref='log:parent-start',
                summary='Booting VM browser task',
            ))

            console = rt.console_snapshot(ctx, repo_id='repo')
            by_id = {n['task_id']: n for n in console['task_tree']}
            self.assertIsNone(by_id[parent_id]['parent_task_id'])
            self.assertEqual(by_id[parent_id]['child_task_ids'], [child_id])
            self.assertEqual(by_id[parent_id]['environment_id'], 'env:vm:ubuntu-1')
            self.assertEqual(by_id[parent_id]['node_id'], 'node:mini-1')
            self.assertEqual(by_id[parent_id]['window_id'], 'win:browser:42')
            self.assertEqual(by_id[parent_id]['log_refs'], ['log:parent-start'])
            self.assertEqual(by_id[parent_id]['activity']['summary'], 'Booting VM browser task')

            # Child omitted node_id/window_id -> must stay None (never demo fallback)
            self.assertEqual(by_id[child_id]['parent_task_id'], parent_id)
            self.assertEqual(by_id[child_id]['environment_id'], 'work')
            self.assertIsNone(by_id[child_id]['node_id'])
            self.assertIsNone(by_id[child_id]['window_id'])

            # Real seat occupancy reflects active attempts & observed capacities
            self.assertEqual(console['seat_occupancy']['occupied'], 2)
            self.assertEqual(console['seat_occupancy']['capacity'], 4)
            self.assertEqual(len(console['locks']), 2)
            self.assertEqual(console['disconnect_policy'], 'client_disconnect_preserves_workers')

            # status() also projects the enriched fields
            status_rows = {r['task_id']: r for r in rt.status(ctx, [parent_id, child_id])}
            self.assertEqual(status_rows[parent_id]['child_task_ids'], [child_id])
            self.assertEqual(status_rows[child_id]['parent_task_id'], parent_id)
            self.assertIsNone(status_rows[child_id]['node_id'])
        finally:
            conn.close()

    def test_waiting_takeover_projects_and_clears_on_resume(self):
        conn, store, rt, ctx = self._make_runtime()
        try:
            node = dict(
                node_key='gui', goal='Login flow', context_refs=[],
                result_rule={'kind': 'native_check', 'name': 'check'},
                execution_profile_ref='seat-gui', environment_ref='work',
                environment_id='env:vm:mac-1', node_id='node:local',
                resource_claims={'cpu': 1},
            )
            tid = rt.submit_plan(ctx, 'sub-gui', 1, [node], [])['refs']['gui']

            async def pump_n():
                for _ in range(3):
                    await rt.pump()
            asyncio.run(pump_n())
            task = store.get('tasks', tid)
            att = store.get('attempts', task['current_attempt'])
            rt.record_native_event(dict(
                event_id='ev-to', attempt_id=att['attempt_id'], native_ref=att['native_ref'],
                native_seq=1, kind='waiting_takeover', evidence_ref='log:takeover-1',
                reason='2FA verification required', prompt='Complete login in EgoLite',
                window_id='win:ego:7',
            ))
            console = rt.console_snapshot(ctx, repo_id='repo')
            self.assertEqual(len(console['waiting_takeover']), 1)
            to = console['waiting_takeover'][0]
            self.assertEqual(to['task_id'], tid)
            self.assertEqual(to['kind'], 'waiting_takeover')
            self.assertEqual(to['prompt'], 'Complete login in EgoLite')
            self.assertEqual(to['window_id'], 'win:ego:7')

            # Resuming clears takeover wait
            res = rt.resume_task(ctx, 'res-1', tid, 1)
            self.assertEqual(res['outcome'], 'ACCEPTED')
            console2 = rt.console_snapshot(ctx, repo_id='repo')
            self.assertEqual(console2['waiting_takeover'], [])
        finally:
            conn.close()

    def test_targeted_stop_and_gateway_close_preserve_unrelated_workers(self):
        adapter = _FakeAdapter()
        conn, store, rt, ctx = self._make_runtime(adapter=adapter)
        try:
            nodes = [
                dict(node_key='a', goal='Worker A', context_refs=[], result_rule={'kind': 'native_check', 'name': 'check'},
                     execution_profile_ref='seat-a', environment_ref='work', resource_claims={'cpu': 1}),
                dict(node_key='b', goal='Worker B', context_refs=[], result_rule={'kind': 'native_check', 'name': 'check'},
                     execution_profile_ref='seat-b', environment_ref='work', resource_claims={'cpu': 1}),
            ]
            refs = rt.submit_plan(ctx, 'sub-ab', 1, nodes, [])['refs']
            tid_a, tid_b = refs['a'], refs['b']

            async def pump_n():
                for _ in range(4):
                    await rt.pump()
            asyncio.run(pump_n())
            att_a = store.get('attempts', store.get('tasks', tid_a)['current_attempt'])
            att_b = store.get('attempts', store.get('tasks', tid_b)['current_attempt'])
            rt.record_native_event(dict(event_id='sa', attempt_id=att_a['attempt_id'], native_ref=att_a['native_ref'], native_seq=1, kind='execution_started', evidence_ref='ev:a'))
            rt.record_native_event(dict(event_id='sb', attempt_id=att_b['attempt_id'], native_ref=att_b['native_ref'], native_seq=1, kind='execution_started', evidence_ref='ev:b'))

            # Stop ONLY worker A
            stop_res = rt.stop_task(ctx, 'stop-a', tid_a, 1, 'stop only A')
            self.assertEqual(stop_res['outcome'], 'ACCEPTED')
            asyncio.run(rt.pump())

            self.assertEqual(adapter.stopped, [att_a['attempt_id']])
            self.assertTrue(store.get('tasks', tid_a)['stop_requested'])
            self.assertFalse(store.get('tasks', tid_b)['stop_requested'])
            self.assertEqual(store.get('attempts', att_b['attempt_id'])['phase'], 'RUNNING')

            # Closing gateway / client connection must NOT stop Worker B
            svc = GatewayService(rt, object(), None)
            asyncio.run(svc.close())
            self.assertEqual(adapter.stopped, [att_a['attempt_id']])
            self.assertFalse(store.get('tasks', tid_b)['stop_requested'])
            self.assertEqual(store.get('attempts', att_b['attempt_id'])['phase'], 'RUNNING')
        finally:
            conn.close()


if __name__ == '__main__':
    unittest.main()
