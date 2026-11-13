from core.tests.authority_fixture import trusted_tools
import sqlite3
from types import SimpleNamespace
from assisthub_core.tools.authority import GuardedWriter
from assisthub_core.memory_service import _writer_fence
import threading
import unittest
from datetime import datetime, timezone
from assisthub_core import events, day_plans
from assisthub_core.tasks import TaskInputError
from assisthub_core.tools import registry
from assisthub_core import contracts

NOW = datetime(2026, 10, 29, tzinfo=timezone.utc)

class VersionSafety(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.execute('create table events (event_id,title,starts_at,ends_at,kind,status,task_id,plan_run_id,source,notes,version,created_at,updated_at)')
        self.db.execute("insert into events values ('e','t','s','e','SEMI_FIXED','confirmed',null,null,'x',null,2,'x','x')")
        self.db.execute('create table tasks (task_id,status)')
        self.db.execute("insert into tasks values ('t','open')")
        self.db.execute('create table day_plans (plan_id,task_id,plan_date,minutes,status,plan_run_id,created_at,updated_at)')
        self.db.execute("insert into day_plans values ('p','t','2026-10-29',30,'planned','r','a','b')")

    def test_cancel_stale_then_refresh_and_replay(self):
        stale = events.cancel_event(self.db, {'event_id':'e','expected_version':1}, NOW)
        self.assertEqual((stale['reason'], stale['event']['status'], stale['event']['version']), ('version_conflict','confirmed',2))
        ok = events.cancel_event(self.db, {'event_id':'e','expected_version':2}, NOW)
        self.assertTrue(ok['applied'])
        self.assertEqual(events.cancel_event(self.db, {'event_id':'e','expected_version':2}, NOW)['reason'], 'version_conflict')

    def test_move_snapshot_rejects_changed_fragment_and_replay(self):
        args = {'task_id':'t','from_date':'2026-10-29','to_date':'2026-10-30', 'expected_plans':[{'plan_id':'p','minutes':30,'plan_run_id':'r','status':'planned','updated_at':'b'}]}
        self.db.execute("update day_plans set minutes=45 where plan_id='p'")
        conflict = day_plans.move_day_plan(self.db, args, NOW)
        self.assertEqual(conflict['reason'], 'version_conflict')
        self.assertEqual(self.db.execute('select count(*) from day_plans').fetchone()[0], 1)
        args['expected_plans'] = conflict['current_plans']
        self.assertTrue(day_plans.move_day_plan(self.db, args, NOW)['applied'])
        self.assertEqual(day_plans.move_day_plan(self.db, args, NOW)['reason'], 'version_conflict')

    def test_legacy_cancel(self):
        self.assertTrue(events.cancel_event(self.db, {'event_id':'e'}, NOW)['applied'])

    def test_invalid_event_versions_are_rejected_without_writes(self):
        for operation in (events.cancel_event, events.confirm_event):
            for value in (True, False, 1.9, 2.0, '2', 0, -1, [], {}):
                with self.subTest(operation=operation.__name__, value=value):
                    before = self.db.execute('select * from events').fetchall()
                    with self.assertRaises(TaskInputError):
                        operation(self.db, {'event_id': 'e', 'expected_version': value}, NOW)
                    self.assertEqual(self.db.execute('select * from events').fetchall(), before)

    def test_registry_envelopes_preserve_conflict_and_invalid_input(self):
        auth=trusted_tools()
        fixture=SimpleNamespace(_lock=threading.Lock(),command=lambda name,args,now:events.COMMANDS[name](self.db,args,now))
        context = registry.ToolContext(lambda: None, {}, now=lambda: NOW,
            command=GuardedWriter(fixture,auth['authority'],auth['binding_ref']), **auth)
        for value, status in ((1, 'ok'), (1.9, 'unavailable')):
            with self.subTest(value=value):
                before = self.db.execute('select * from events').fetchall()
                response = registry.call_tool('cancel_event', {'event_id':'e','expected_version':value}, context)
                contracts.validate_tool_response(response)
                self.assertEqual(response['status'], status)
                if status == 'ok':
                    self.assertEqual((response['data']['applied'], response['data']['reason']), (False, 'version_conflict'))
                else:
                    self.assertIn('bad_request', response['error'])
                self.assertEqual(self.db.execute('select * from events').fetchall(), before)

    def test_registry_plan_conflict_envelope_keeps_rows_unchanged(self):
        auth=trusted_tools()
        fixture=SimpleNamespace(_lock=threading.Lock(),command=lambda name,args,now:events.COMMANDS[name](self.db,args,now))
        context = registry.ToolContext(lambda: None, {}, now=lambda: NOW,
            command=GuardedWriter(fixture,auth['authority'],auth['binding_ref']), **auth)
        args = {'task_id': 't', 'from_date': '2026-10-29', 'to_date': '2026-10-30',
                'expected_plans': [{'plan_id': 'p', 'minutes': 20, 'plan_run_id': 'r',
                                    'status': 'planned', 'updated_at': 'b'}]}
        before = self.db.execute('select * from day_plans').fetchall()
        response = registry.call_tool('move_day_plan', args, context)
        contracts.validate_tool_response(response)
        self.assertEqual(response['status'], 'ok')
        self.assertEqual((response['data']['applied'], response['data']['reason']), (False, 'version_conflict'))
        self.assertEqual(response['data']['current_plans'][0]['minutes'], 30)
        self.assertEqual(self.db.execute('select * from day_plans').fetchall(), before)

    def test_malformed_plan_baselines_do_not_match_or_mutate(self):
        snapshot = {'plan_id': 'p', 'minutes': 30, 'plan_run_id': 'r', 'status': 'planned', 'updated_at': 'b'}
        for bad in ({**snapshot, 'minutes': True}, {**snapshot, 'minutes': 30.0},
                    {**snapshot, 'extra': 1}, {'plan_id': 'p'}):
            with self.subTest(snapshot=bad):
                before = self.db.execute('select * from day_plans').fetchall()
                with self.assertRaises(TaskInputError):
                    day_plans.move_day_plan(self.db, {'task_id': 't', 'from_date': '2026-10-29',
                                                     'to_date': '2026-10-30', 'expected_plans': [bad]}, NOW)
                self.assertEqual(self.db.execute('select * from day_plans').fetchall(), before)
