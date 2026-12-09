"""U03 additive brief projection regression checks; no store/network."""
import unittest
from assisthub_core.tools.brief import tasks_section, waiting_section, schedule_section

class NativeIdentityTest(unittest.TestCase):
    def test_native_state_and_versions_survive_brief_projection(self):
        task={'task_id':'native-task','title':'task','due_at':'2026-10-26','due_kind':'date','status':'open','version':3}
        self.assertEqual(tasks_section({'today':[task]})['today'][0],task)
        waiting={'waiting_id':'native-wait','subject':'reply','counterparty':'test','expect_by':'2026-10-26',
                 'expect_kind':'date','last_event_at':'2026-10-26T00:00:00Z','status':'received','version':4}
        self.assertEqual(waiting_section({'received':[waiting]})['received'][0],waiting)
        self.assertEqual(tasks_section(None)['status'],'unavailable')
        self.assertEqual(waiting_section(None)['status'],'unavailable')

    def test_day_budget_remains_distinct_and_last_plan_run_is_retained(self):
        plan={'plan_id':'day-plan','plan_date':'2026-10-26','minutes':90,'status':'locked'}
        event={'event_id':'event','starts_at':'2026-10-26T01:00:00Z','ends_at':'2026-10-26T02:00:00Z','status':'confirmed'}
        last={'plan_run_id':'native-run','started_at':'2026-10-25T23:30:00Z'}
        result=schedule_section({'from':'2026-10-25T23:30:00+00:00','commitments':[event],
                                 'day_plans':{'2026-10-26':[plan],'2026-10-27':[{'plan_id':'future'}]},'last_plan_run':last})
        self.assertEqual(result['today_work'],[plan])
        self.assertEqual(result['today_commitments'],[event])
        self.assertEqual(result['last_plan_run'],last)
