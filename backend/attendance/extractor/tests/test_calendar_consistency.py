"""One synthetic G0 snapshot shared with Node and the read-only R3 port."""
import copy
import json
import subprocess
import sys
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'attendance/extractor'))
FIXTURE = ROOT / 'attendance/moodle/fixtures/calendar/s2_2026_synthetic.json'
DATA = json.loads(FIXTURE.read_text())


class CalendarConsistencyTests(unittest.TestCase):
    def test_fixture_passes_g0_validator(self):
        from adapters.moodle_gateway.contract import validate_teaching_calendar
        self.assertEqual(validate_teaching_calendar(DATA['calendar']), DATA['calendar'])

    def test_provider_inclusive_intervals_breaks_and_unknown(self):
        from attendance.calendar_provider import weekFor
        for case in DATA['cases']:
            with self.subTest(date=case['date']):
                self.assertEqual(weekFor(case['date'], DATA['calendar']), {
                    'week':case['week'], 'reason':case['reason'],
                    'calendar_revision':DATA['calendar']['revision']})

    def test_node_and_python_have_identical_results_and_revisions(self):
        from attendance.calendar_provider import weekFor, calendarRevision, loadTeachingCalendar
        script = """
import fs from 'node:fs';
import {weekFor, calendarRevision, loadTeachingCalendar} from './attendance/moodle/calendar.mjs';
const f=JSON.parse(fs.readFileSync('./attendance/moodle/fixtures/calendar/s2_2026_synthetic.json'));
console.log(JSON.stringify({results:f.cases.map(c=>weekFor(c.date,f.calendar)),
revision:calendarRevision(f.calendar),loaded:await loadTeachingCalendar(f.calendar.period,{query:async()=>f.query_result})}));
"""
        node = json.loads(subprocess.run(['node','--input-type=module','-e',script],cwd=ROOT,
                                        text=True,capture_output=True,check=True).stdout)
        self.assertEqual(node['results'], [weekFor(c['date'], DATA['calendar']) for c in DATA['cases']])
        self.assertEqual(node['revision'], DATA['calendar']['revision'])
        self.assertEqual(node['revision'], calendarRevision(DATA['calendar']))
        self.assertEqual(node['loaded'], loadTeachingCalendar('S2 2026', {'query':lambda sql,params:DATA['query_result']}))

    def test_r3_node_and_provider_share_d003_shape(self):
        from adapters.grounding.calendar_port import week_for
        from attendance.calendar_provider import weekFor
        # Do not adapt start_date/end_date to legacy start/end: R3 owns that fix.
        for case in DATA['cases']:
            self.assertEqual(week_for(case['date'], DATA['calendar']), weekFor(case['date'], DATA['calendar']))

    def test_timezone_boundary_and_date_objects(self):
        from attendance.calendar_provider import weekFor
        self.assertEqual(weekFor(datetime(2026,9,20,15,59,59,tzinfo=timezone.utc),DATA['calendar'])['week'],8)
        self.assertEqual(weekFor('2026-09-20T16:00:00Z',DATA['calendar'])['reason'],'break')
        self.assertEqual(weekFor(date(2026,10,3),DATA['calendar'])['week'],9)
        self.assertEqual(weekFor('2026-09-27T16:00:00+00:00',DATA['calendar'])['week'],9)

    def test_bad_dates_and_intervals_are_rejected(self):
        from attendance.calendar_provider import weekFor, calendarRevision
        for bad in ('2026-02-30','2026-10-03T12:00:00','not-a-date',datetime(2026,10,3)):
            with self.assertRaises(ValueError):
                weekFor(bad,DATA['calendar'])
        bad = copy.deepcopy(DATA['calendar']); bad['explicit_breaks'][0]['evidence_refs']=[]
        with self.assertRaises(ValueError):
            calendarRevision(bad)
        bad = copy.deepcopy(DATA['calendar']); bad['weeks'][1]['start_date']='2026-09-20'
        with self.assertRaises(ValueError):
            calendarRevision(bad)

    def test_revision_binds_evidence_and_ignores_order_and_previous_revision(self):
        from attendance.calendar_provider import calendarRevision
        changed = copy.deepcopy(DATA['calendar']); changed['weeks'].reverse(); changed['revision']='stale'
        self.assertEqual(calendarRevision(changed), DATA['calendar']['revision'])
        changed['explicit_breaks'][0]['evidence_refs'][0]['sha256']='b'*64
        self.assertNotEqual(calendarRevision(changed),DATA['calendar']['revision'])

    def test_loader_binds_pg_sources_and_normalizes_date_rows(self):
        from attendance.calendar_provider import loadTeachingCalendar
        from adapters.moodle_gateway.contract import validate_teaching_calendar
        calls=[]
        def query(sql,params):
            calls.append((sql,params))
            return copy.deepcopy(DATA['query_result'])
        loaded=loadTeachingCalendar('S2 2026', {'query':query})
        validate_teaching_calendar(loaded)
        self.assertEqual(loaded['revision'],DATA['loaded_revision'])
        self.assertEqual(calls[0][1], ('S2 2026',))
        self.assertRegex(calls[0][0],r'^SELECT .* FROM teaching_weeks WHERE teaching_period=%s ORDER BY week$')
        changed=copy.deepcopy(DATA['query_result']); changed['rows'].reverse()
        for row in changed['rows']:
            row['starts_on']=date.fromisoformat(row['starts_on']); row['ends_on']=date.fromisoformat(row['ends_on'])
        self.assertEqual(loadTeachingCalendar('S2 2026', {'query':lambda *args:changed})['revision'],loaded['revision'])
        changed['rows'][0]['source']='synthetic_corrected'
        self.assertNotEqual(loadTeachingCalendar('S2 2026', {'query':lambda *args:changed})['revision'],loaded['revision'])

    def test_pg_gap_without_evidence_is_unknown(self):
        from attendance.calendar_provider import loadTeachingCalendar, weekFor
        loaded=loadTeachingCalendar('S2 2026', {'query':lambda *args:DATA['query_result']['rows']})
        self.assertEqual(weekFor('2026-09-24',loaded)['reason'],'unknown')
        self.assertEqual(weekFor('2026-10-03',loaded)['week'],9)
        loaded=loadTeachingCalendar('S2 2026', {'query':lambda *args:[]})
        self.assertEqual(weekFor('2026-10-03',loaded)['reason'],'unknown')
        with self.assertRaises(ValueError):
            loadTeachingCalendar('S2 2026', {})
        wrong={**DATA['query_result']['rows'][0], 'teaching_period':'S1 2026'}
        with self.assertRaises(ValueError):
            loadTeachingCalendar('S2 2026', {'query':lambda *args:[wrong]})
