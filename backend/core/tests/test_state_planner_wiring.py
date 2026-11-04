from core.tests.authority_fixture import trusted_tools, bind_server
"""D15 shared integration: real Store, canonical read snapshot and local socket."""
import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from assisthub_core import brief_revision, cases, contracts as c, events, plan_patch
from assisthub_core import store as st
from assisthub_core.core_protocol import CoreClient
from assisthub_core.server import CoreServer
from assisthub_core.tools import registry
from . import test_day_plans as fixture

NOW = fixture.NOW


def intent(key='create', **changes):
    return {'kind': 'visa', 'subject': 'Visa application', 'lifecycle': 'open',
            'outcome': None, 'request_key': key, **changes}


class StoreFixture(unittest.TestCase):
    setUp = fixture.DayPlanAcceptanceTest.setUp
    tearDown = fixture.DayPlanAcceptanceTest.tearDown
    _seed_task = fixture.DayPlanAcceptanceTest._seed_task

    def ctx(self, owner='legacy', scope='shared'):
        return registry.ToolContext(lambda: st.open_reader(self.store.db_path), {}, now=lambda: NOW,
                                    command=self.store.command, owner_ref=owner, scope=scope, **trusted_tools(principal=owner, scope=scope))

    def dump(self):
        return list(self.store.conn.iterdump())


class CaseWiringTest(StoreFixture):
    def test_real_store_trusted_binding_replay_and_restart(self):
        first = self.store.command('record_case', intent(), NOW, owner_ref='alice', scope='private')
        item = first['case']
        self.assertEqual((item['owner_ref'], item['scope']), ('alice', 'private'))
        args = dict(case_id=item['case_id'], expected_version=1, request_key='close', lifecycle='closed')
        closed = self.store.command('update_case', args, NOW, owner_ref='alice', scope='private')
        self.assertEqual(closed['case']['version'], 2)
        self.assertEqual(self.store.command('record_case', intent(), NOW, owner_ref='alice', scope='private'), first)
        path = self.store.db_path
        self.store.close()
        self.store = st.Store(path, self.tmp / 'blobs')
        self.assertEqual(self.store.command('record_case', intent(), NOW, owner_ref='alice', scope='private'), first)
        self.assertEqual(self.store.command('update_case', args, NOW, owner_ref='alice', scope='private'), closed)
        for owner, scope in [('bob', 'private'), ('alice', 'shared')]:
            other = self.store.command('record_case', intent(), NOW, owner_ref=owner, scope=scope)
            self.assertNotEqual(other['case']['case_id'], item['case_id'])

    def test_real_store_refusals_and_invalid_input_roll_back(self):
        item = self.store.command('record_case', intent(), NOW)['case']
        args = dict(case_id=item['case_id'], expected_version=2, request_key='stale', lifecycle='closed')
        before = self.dump()
        result = self.store.command('update_case', args, NOW)
        self.assertFalse(result['applied'])
        self.assertEqual(result['reason'], 'version_conflict')
        for owner, scope in [('other', 'shared'), ('legacy', 'private')]:
            refused = self.store.command('update_case', dict(args, expected_version=1), NOW,
                                         owner_ref=owner, scope=scope)
            self.assertEqual(refused['reason'], 'authority_unavailable')
        conflict = self.store.command('record_case', intent(subject='Different'), NOW)
        self.assertEqual(conflict['reason'], 'idempotency_conflict')
        with self.assertRaises(c.ContractError):
            self.store.command('update_case', dict(args, expected_version=True), NOW)
        self.assertEqual(before, self.dump())
        self.assertFalse(self.store.conn.in_transaction)
        # Existing map entries retain real persistence; save failure follows insert.
        with patch('assisthub_core.case_persistence.save_case_receipt', side_effect=RuntimeError('save failed')):
            with self.assertRaises(RuntimeError):
                self.store.command('record_case', intent('broken'), NOW)
        self.assertEqual(before, self.dump())

    def test_registry_binding_isolation_strict_filter_and_forgery(self):
        ctx = self.ctx('alice', 'private')
        first = registry.call_tool('record_case', intent(), ctx)
        c.validate_tool_response(first)
        item = first['data']['case']
        closed = registry.call_tool('update_case', dict(case_id=item['case_id'], expected_version=1,
                   request_key='close', lifecycle='closed'), ctx)
        self.assertTrue(closed['data']['applied'])
        self.assertEqual(registry.call_tool('get_cases', {}, ctx)['status'], 'empty')
        self.assertEqual(registry.call_tool('get_cases', {'include_closed': True}, ctx)['data']['items'],
                         [closed['data']['case']])
        for owner, scope in [('alice', 'shared'), ('bob', 'private')]:
            self.assertEqual(registry.call_tool('get_cases', {'include_closed': True}, self.ctx(owner, scope))['data']['items'], [])
        for value in [None, 0, 1, 'true', []]:
            with self.subTest(value=value), self.assertRaises(c.ContractError):
                registry.call_tool('get_cases', {'include_closed': value}, ctx)
        with self.assertRaises(c.ContractError):
            registry.call_tool('get_cases', {'extra': True}, ctx)
        before = self.dump()
        for name in ['record_case', 'update_case', 'get_cases']:
            for binding in ['owner_ref', 'scope']:
                response = registry.call_tool(name, {binding: 'forged'}, ctx)
                self.assertEqual(response['error'], 'host_bound_case')
        self.assertEqual(before, self.dump())

    def test_registry_always_passes_default_host_binding(self):
        calls = []
        original = self.store.command
        def command(name, args, now, **binding):
            calls.append(binding)
            return original(name, args, now, **binding)
        ctx = self.ctx()
        self.store.command = command
        first = registry.call_tool('record_case', intent(), ctx)['data']['case']
        registry.call_tool('update_case', dict(case_id=first['case_id'], expected_version=1,
                           request_key='update', subject='Changed'), ctx)
        self.assertEqual(calls, [{'owner_ref': 'legacy', 'scope': 'shared'}] * 2)


class CaseSocketTest(unittest.TestCase):
    def test_coreclient_case_roundtrip_refusal_replay_and_host_isolation(self):
        with tempfile.TemporaryDirectory(prefix='d15-', dir='/tmp') as tmp:
            root = Path(tmp)
            with CoreServer(root / 'db', root / 'blobs', root / 'sock', tool_owner_ref='alice', tool_scope='private') as server:
                client = bind_server(server, principal='alice', scope='private')
                def call(name, args):
                    result = client.tool(name, args)
                    c.validate_tool_response(result)
                    return result
                first = call('record_case', intent())['data']
                self.assertEqual(first['case']['owner_ref'], 'alice')
                args = dict(case_id=first['case']['case_id'], expected_version=1, request_key='close', lifecycle='closed')
                closed = call('update_case', args)['data']
                self.assertTrue(closed['applied'])
                self.assertFalse(call('update_case', dict(args, request_key='stale'))['data']['applied'])
                self.assertEqual(call('record_case', intent())['data'], first)
                self.assertEqual(call('update_case', args)['data'], closed)
                self.assertEqual(call('get_cases', {})['status'], 'empty')
                self.assertEqual(call('get_cases', {'include_closed': True})['data']['items'], [closed['case']])
                self.assertEqual(call('get_cases', {'owner_ref': 'bob'})['error'], 'host_bound_case')
                invalid = call('get_cases', {'include_closed': 1})
                self.assertEqual(invalid['status'], 'unavailable')
                self.assertEqual(invalid['error'], 'tool_error: ContractError')
            for owner, scope in [('bob', 'private'), ('alice', 'shared')]:
                with CoreServer(root / 'db', root / 'blobs', root / 'sock', tool_owner_ref=owner, tool_scope=scope) as server:
                    result = bind_server(server, principal=owner, scope=scope).tool('get_cases', {'include_closed': True})
                    self.assertEqual(result['data']['items'], [])

    def test_internal_case_tools_do_not_expand_mcp_surface(self):
        from assisthub_core import tools
        from assisthub_core.tools import mcp_server
        for name in ['get_cases', 'record_case', 'update_case']:
            self.assertIn(name, c.NAMED_TOOLS)
            self.assertNotIn(name, tools.EXPOSED_TOOLS)
            self.assertNotIn(name, {s['name'] for s in mcp_server.TOOL_SPECS})
            result = mcp_server.handle_message({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                     'params': {'name': name, 'arguments': {}}}, None)
            self.assertIn('error', result)
        for name in ['apply_interpretation', 'link_case', 'link_case_object', 'admin_phase']:
            self.assertNotIn(name, c.NAMED_TOOLS)


class PlannerWiringTest(StoreFixture):
    def test_positive_plan_and_noop_preserve_identity(self):
        self._seed_task('Plan me', 60, '2026-10-07T23:59:00+08:00')
        first = self.store.command('plan_schedule', {}, NOW)
        self.assertTrue(first['applied'])
        before = self.dump()
        second = self.store.command('plan_schedule', {}, NOW + timedelta(seconds=1))
        self.assertEqual(second['reason'], 'no_change')
        self.assertEqual(before, self.dump())

    def test_snapshot_compute_apply_phase_boundaries_and_no_recompute(self):
        self._seed_task('Plan me', 60, '2026-10-07T23:59:00+08:00')
        snapshot, compute, apply = events.snapshot_plan_schedule, events.compute_plan_schedule, plan_patch.apply_plan_patch
        phases = []
        def snap(conn, args, now):
            self.assertTrue(conn.in_transaction)
            self.assertTrue(self.store._lock.locked())
            phases.append('snapshot')
            return snapshot(conn, args, now)
        def calc(value):
            self.assertFalse(self.store.conn.in_transaction)
            self.assertTrue(self.store._lock.acquire(blocking=False))
            self.store._lock.release()
            phases.append('compute')
            return compute(value)
        def commit(conn, value, now):
            self.assertTrue(conn.in_transaction)
            self.assertTrue(self.store._lock.locked())
            phases.append('apply')
            with patch('assisthub_core.planner_state.build_snapshot', side_effect=AssertionError('write recompute')):
                return apply(conn, value, now)
        with patch.object(events, 'snapshot_plan_schedule', snap), patch.object(events, 'compute_plan_schedule', calc), patch.object(plan_patch, 'apply_plan_patch', commit):
            self.assertTrue(self.store.command('plan_schedule', {}, NOW)['applied'])
        self.assertEqual(phases, ['snapshot', 'compute', 'apply'])

    def test_snapshot_compute_and_apply_failure_release_lock_and_rollback(self):
        self._seed_task('Plan me', 60, '2026-10-07T23:59:00+08:00')
        for module, name in [(events, 'snapshot_plan_schedule'), (events, 'compute_plan_schedule'), (plan_patch, 'apply_plan_patch')]:
            before = self.dump()
            def failure(*args):
                if module is plan_patch:
                    args[0].execute("UPDATE tasks SET title='must roll back'")
                raise RuntimeError(name)
            with self.subTest(phase=name), patch.object(module, name, failure):
                with self.assertRaises(RuntimeError):
                    self.store.command('plan_schedule', {}, NOW)
            self.assertFalse(self.store.conn.in_transaction)
            self.assertTrue(self.store._lock.acquire(blocking=False))
            self.store._lock.release()
            self.assertEqual(before, self.dump())
        self.assertTrue(self.store.command('plan_schedule', {}, NOW)['applied'])

    def test_elapsed_clock_counts_snapshot_compute_and_apply_lock_wait(self):
        self._seed_task('Plan me', 60, '2026-10-07T23:59:00+08:00')
        clock = [100.0]
        snapshot, compute, apply = events.snapshot_plan_schedule, events.compute_plan_schedule, plan_patch.apply_plan_patch
        phases, seen = [], []
        def monotonic():
            phases.append(('clock', self.store.conn.in_transaction))
            return clock[0]
        def snap(*args):
            phases.append(('snapshot', True))
            value = snapshot(*args)
            clock[0] += 1
            return value
        def calc(value):
            result = compute(value)
            clock[0] += 2
            # Arrange a real lock held before apply acquisition. The host clock
            # advances during that wait, after pure compute has returned.
            self.store._lock.acquire()
            def unlock():
                clock[0] += 2
                self.store._lock.release()
            timer = threading.Timer(0.02, unlock)
            timer.start()
            return result
        def commit(conn, value, now):
            seen.append(now)
            return apply(conn, value, now)
        with patch('assisthub_core.store.time.monotonic', monotonic), patch.object(events, 'snapshot_plan_schedule', snap), patch.object(events, 'compute_plan_schedule', calc), patch.object(plan_patch, 'apply_plan_patch', commit):
            self.assertTrue(self.store.command('plan_schedule', {}, NOW)['applied'])
        self.assertEqual(seen, [NOW + timedelta(seconds=5)])
        self.assertEqual(phases[0], ('clock', False))
        self.assertEqual(phases[-1], ('clock', True))

    def test_time_boundaries_refuse_without_writes(self):
        self._seed_task('Plan me', 60, '2026-10-07T23:59:00+08:00')
        for now in [NOW, datetime(2026, 10, 6, 15, 59, 59, tzinfo=timezone.utc)]:
            before, clock = self.dump(), [100.0]
            compute = events.compute_plan_schedule
            def expired(snapshot):
                value = compute(snapshot)
                clock[0] += (datetime.fromisoformat(value['valid_until']) - now).total_seconds()
                return value
            with self.subTest(now=now), patch('assisthub_core.store.time.monotonic', lambda: clock[0]), patch.object(events, 'compute_plan_schedule', expired):
                receipt = self.store.command('plan_schedule', {}, now)
            self.assertEqual(receipt['reason'], 'stale_time')
            self.assertEqual(before, self.dump())

    def test_public_patch_and_clock_do_not_override_host_plan(self):
        before = self.dump()
        for field in ['patch', 'now', 'clock', 'evaluated_at', 'valid_until']:
            with self.subTest(field=field), self.assertRaises(c.ContractError):
                self.store.command('plan_schedule', {field: 'forged'}, NOW)
        self.assertEqual(before, self.dump())


class BriefWiringTest(StoreFixture):
    def seed_source(self):
        self.store.conn.execute("INSERT INTO source_events (idempotency_key,version,source,source_event_id,kind,"
            "content_hash,observed_at,ingested_at,payload_json,last_confirmed_at) VALUES ('moodle:a',1,'moodle','a','assignment',?,?,?,?,?)",
            ('sha256:' + 'a' * 64, NOW.isoformat(), NOW.isoformat(), json.dumps({'title': 'RAW guessed deadline', 'submission_status': 'No submissions have been made yet'}), NOW.isoformat()))
        self.store.conn.commit()

    def test_canonical_inputs_and_business_sections_share_one_read_snapshot(self):
        # WAL on this disposable database lets a genuine writer commit after the
        # first read, proving later sections stay on the earlier read snapshot.
        self.store.conn.execute('PRAGMA journal_mode=WAL')
        self._seed_task('Before snapshot', 60, '2026-10-07T23:59:00+08:00')
        build = brief_revision.build_brief_inputs
        before_readers, seen = [], []
        ctx = self.ctx('alice', 'private')
        def reader():
            conn = st.open_reader(self.store.db_path)
            before_readers.append(conn)
            return conn
        ctx.reader = reader
        def capture(conn, now, **binding):
            self.assertTrue(conn.in_transaction)
            self.assertEqual(binding, {'owner_ref': 'alice', 'scope': 'private'})
            value = build(conn, now, **binding)
            self.store.command('record_task', {'title': 'After snapshot'}, NOW)
            seen.append(value)
            return value
        with patch.object(brief_revision, 'build_brief_inputs', capture):
            result = registry.call_tool('get_brief', {}, ctx)
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(before_readers), 1)
        self.assertEqual(result['data']['tasks']['undated_count'], 0)
        self.assertEqual(result['data']['tasks']['upcoming_count'], 1)
        for conn in before_readers:
            with self.assertRaises(Exception):
                conn.execute('SELECT 1')

    def test_canonical_failure_never_calls_legacy_semantics(self):
        from assisthub_core.tools import brief
        before = self.dump()
        with patch.object(brief_revision, 'build_brief_inputs', side_effect=RuntimeError('canonical unavailable')), patch.object(brief, 'mail_section', side_effect=AssertionError('legacy mail')), patch.object(brief, 'deadlines_section', side_effect=AssertionError('raw Moodle')):
            result = registry.call_tool('get_brief', {}, self.ctx())
        c.validate_tool_response(result)
        self.assertEqual(result['status'], 'unavailable')
        self.assertIn('canonical', ' '.join(result['coverage_gaps']))
        self.assertEqual(before, self.dump())

    def test_business_read_failure_never_falls_back(self):
        from assisthub_core.tools import brief
        with patch.object(registry._tasks, 'open_tasks', side_effect=RuntimeError('tasks unavailable')), patch.object(brief, 'mail_section', side_effect=AssertionError('legacy mail')), patch.object(brief, 'deadlines_section', side_effect=AssertionError('raw Moodle')):
            result = registry.call_tool('get_brief', {}, self.ctx())
        self.assertEqual(result['status'], 'unavailable')
        self.assertTrue(result['coverage_gaps'])

    def test_registry_canonical_brief_is_readonly_and_does_not_guess_moodle(self):
        from assisthub_core.tools import brief
        self.seed_source()
        before = self.dump()
        with patch.object(brief, 'mail_section', side_effect=AssertionError('legacy mail')), patch.object(brief, 'deadlines_section', side_effect=AssertionError('raw Moodle')):
            first = registry.call_tool('get_brief', {}, self.ctx())
            second = registry.call_tool('get_brief', {}, self.ctx())
        self.assertEqual(first['data']['revision'], second['data']['revision'])
        self.assertEqual(first['data']['interpretation']['pending_count'], 1)
        self.assertEqual(first['data']['deadlines']['due_soon'], [])
        self.assertIsNone(first['data']['notification']['last_notified_revision'])
        self.assertFalse(first['data']['notification']['delivery_recorded'])
        self.assertEqual(before, self.dump())


class D13SameStorePlanningTest(unittest.TestCase):
    setUp = fixture.DayPlanAcceptanceTest.setUp
    tearDown = fixture.DayPlanAcceptanceTest.tearDown
    _seed_task = fixture.DayPlanAcceptanceTest._seed_task

    def test_manual_move_completes_during_paused_compute_then_stale_refusal(self):
        now=fixture.NOW
        task=self._seed_task('XG1',1200,'2026-10-07T23:59:00+08:00')
        self.store.command('plan_schedule',{},now)
        paused,resume,edited=threading.Event(),threading.Event(),threading.Event()
        errors,receipts=[],[]
        compute=events.compute_plan_schedule
        before_runs=self.store.conn.execute('SELECT COUNT(*) FROM plan_runs').fetchone()[0]

        def controlled(snapshot):
            inside=self.store.conn.in_transaction
            paused.set()
            if inside:
                raise AssertionError('actual Store compute inside transaction')
            if not resume.wait(5):
                raise AssertionError('compute pause timed out')
            return compute(snapshot)

        def planner():
            try:
                receipts.append(self.store.command('plan_schedule',{},now+timedelta(seconds=1)))
            except BaseException as exc:
                errors.append(exc)

        def manual():
            try:
                receipt=self.store.command('move_day_plan',{'task_id':task,'from_date':'2026-10-02',
                                                           'to_date':'2026-10-06'},now)
                if not receipt['applied']:
                    raise AssertionError(receipt)
                edited.set()
            except BaseException as exc:
                errors.append(exc)

        with patch.object(events,'compute_plan_schedule',controlled):
            thread=threading.Thread(target=planner)
            edit=None
            thread.start()
            try:
                self.assertTrue(paused.wait(2),'actual Store did not reach compute')
                edit=threading.Thread(target=manual)
                edit.start()
                self.assertTrue(edited.wait(2),'same Store edit blocked by planner lock')
                edit.join(2)
                expected=list(self.store.conn.iterdump())
            finally:
                resume.set()
                thread.join(5)
                if edit is not None:
                    edit.join(5)
        self.assertFalse(errors,errors)
        self.assertFalse(thread.is_alive())
        self.assertEqual(receipts[0]['reason'],'stale_basis')
        self.assertEqual(expected,list(self.store.conn.iterdump()))
        self.assertEqual(before_runs,self.store.conn.execute('SELECT COUNT(*) FROM plan_runs').fetchone()[0])




if __name__ == "__main__":
    unittest.main()
