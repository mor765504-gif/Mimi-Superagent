from core.tests.authority_fixture import trusted_tools
"""Tool envelopes, brief formatting and the pending MCP integration seam."""
import unittest
from unittest.mock import patch

from assisthub_core import contracts, events, store as st
from assisthub_core.tools import registry, mcp_server
from assisthub_core.tools.brief import schedule_section
from . import test_day_plans as fixture
NOW = fixture.NOW


class DayPlanToolsTest(unittest.TestCase):
    setUp = fixture.DayPlanAcceptanceTest.setUp
    tearDown = fixture.DayPlanAcceptanceTest.tearDown
    _seed_task = fixture.DayPlanAcceptanceTest._seed_task

    def context(self, now=NOW):
        return registry.ToolContext(lambda: st.open_reader(self.store.db_path), {},
                                    now=lambda: now, command=self.store.command, **trusted_tools())

    def test_schedule_and_brief_contain_day_minutes_and_no_clock_blocks(self):
        task_id = self._seed_task('Synthetic work', 60, '2026-10-05T20:55:00+08:00')
        self.store.command('record_event', {'title': 'Synthetic meeting', 'starts_at': '2026-09-30T14:00:00+08:00',
                                          'ends_at': '2026-09-30T15:00:00+08:00'}, NOW)
        self.store.command('plan_schedule', {}, NOW)
        response = registry.call_tool('get_schedule', {}, self.context())
        contracts.validate_tool_response(response)
        self.assertEqual(response['status'], 'ok')
        data = response['data']
        self.assertNotIn('work_blocks', data)
        work = data['day_plans']['2026-09-30'][0]
        self.assertEqual((work['task_id'], work['title'], work['minutes'], work['due_at'],work['status']),
                         (task_id,'Synthetic work',60,'2026-10-05T20:55:00+08:00','locked'))
        section = schedule_section(data)
        self.assertEqual(section['today_work'], [work])
        self.assertEqual(section['today_commitments'], data['commitments'])
        self.assertEqual(section['unfinished_yesterday'], [])
        brief = registry.call_tool('get_brief', {}, self.context())
        contracts.validate_tool_response(brief)
        self.assertEqual(brief['data']['schedule']['today_work'], [work])

    def test_pending_move_tool_contract_integration(self):
        # The dispatch forbids editing contracts.py and tools/__init__.py. This
        # temporary registration exercises the coordinator's integration change.
        task_id = self._seed_task('Synthetic move',60,'2026-10-05T20:55:00+08:00')
        self.store.command('plan_schedule', {}, NOW)
        with patch.dict(contracts.NAMED_TOOLS, {'move_day_plan':'P0'}):
            response = registry.call_tool('move_day_plan', {'task_id':task_id,'from_date':'2026-09-30',
                                                          'to_date':'2026-10-02'},self.context())
            contracts.validate_tool_response(response)
            self.assertTrue(response['data']['applied'])
            bad = registry.call_tool('move_day_plan', {'task_id':task_id,'from_date':'bad','to_date':'2026-10-02'},self.context())
            self.assertEqual(bad['status'],'unavailable')
            self.assertIn('bad_request',bad['error'])
        self.assertEqual(mcp_server.DAY_PLAN_TOOL_SPEC['name'], 'move_day_plan')
        self.assertEqual(mcp_server.DAY_PLAN_TOOL_SPEC['inputSchema']['required'], ['task_id','from_date','to_date'])

    def test_unfinished_work_keeps_schedule_and_brief_nonempty(self):
        from datetime import timedelta
        self._seed_task('Synthetic unfinished',60,'2026-10-05T20:55:00+08:00')
        self.store.command('plan_schedule', {}, NOW)
        later = NOW + timedelta(days=2)
        response = registry.call_tool('get_schedule',{},self.context(later))
        self.assertEqual(response['status'],'ok')
        section = schedule_section(response['data'])
        self.assertEqual(section['status'],'ok')
        self.assertEqual(section['today_work'],[])
        self.assertEqual(section['unfinished_yesterday'][0]['minutes'],60)

    def test_move_day_plan_is_exposed_and_moves_the_rows(self):
        task_id = self._seed_task('Synthetic moved work',60,'2026-10-05T20:55:00+08:00')
        self.store.command('plan_schedule', {}, NOW)
        from_date = self.store.conn.execute('SELECT plan_date FROM day_plans WHERE task_id=?',(task_id,)).fetchone()[0]
        response = registry.call_tool('move_day_plan',{'task_id':task_id,'from_date':from_date,
                                                      'to_date':'2026-10-02'},self.context())
        self.assertEqual(response['status'],'ok')
        rows = dict(self.store.conn.execute('SELECT plan_date,status FROM day_plans WHERE task_id=?',(task_id,)).fetchall())
        self.assertEqual(rows[from_date],'moved')
        self.assertEqual(rows['2026-10-02'],'locked')

    def test_pre_migration_reads_work_but_planner_refuses_writes(self):
        from assisthub_core.tasks import TaskInputError
        self.store.conn.execute('DROP TABLE day_plans')
        self.store.conn.commit()
        self.assertEqual(events.get_schedule(self.store.conn,NOW)['day_plans'],{})
        with self.assertRaisesRegex(TaskInputError,'migration'):
            self.store.command('plan_schedule',{},NOW)
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM plan_runs').fetchone()[0],0)

class StablePlannerRedTest(unittest.TestCase):
    setUp = fixture.DayPlanAcceptanceTest.setUp
    tearDown = fixture.DayPlanAcceptanceTest.tearDown
    _seed_task = fixture.DayPlanAcceptanceTest._seed_task

    def test_replanning_future_is_a_zero_write_noop(self):
        from datetime import timedelta
        self._seed_task('Future stability',1200,'2026-10-07T23:59:00+08:00')
        self.store.command('plan_schedule',{},NOW)
        before=self.store.conn.total_changes
        result=self.store.command('plan_schedule',{},NOW+timedelta(seconds=1))
        self.assertFalse(result['applied'])
        self.assertEqual(before,self.store.conn.total_changes)
