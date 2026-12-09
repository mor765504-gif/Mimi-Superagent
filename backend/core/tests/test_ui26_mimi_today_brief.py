from core.tests.authority_fixture import trusted_tools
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


class RetiredOriginTest(unittest.TestCase):
    def test_actual_moodle_producer_and_mixed_origins_across_all_task_buckets(self):
        import json
        import tempfile
        from datetime import datetime, timedelta, timezone
        from pathlib import Path
        from assisthub_core import store, tasks
        from assisthub_core.tools.registry import ToolContext, call_tool

        now = datetime(2026, 10, 25, 23, 30, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as directory:
            writer = store.Store(Path(directory) / 'core.db', Path(directory) / 'blobs')
            self.addCleanup(writer.close)
            due = {'overdue': '2026-10-25', 'today': '2026-10-26',
                   'upcoming': '2026-10-28', 'undated': None, 'snoozed': '2026-10-26'}
            # Use the real retired producer, not a synthetic `source` field that
            # open_tasks never emits. Its durable discriminator is origin=moodle.
            for bucket, date in due.items():
                key = 'moodle:repair2-' + bucket
                writer.conn.execute(
                    'INSERT INTO source_events (idempotency_key,version,source,source_event_id,kind,'
                    'content_hash,occurred_at,observed_at,ingested_at,payload_json) '
                    "VALUES (?,1,'moodle',?,'assignment',?,?,?,?,?)",
                    (key, key[7:], 'repair2-' + bucket,
                     date + 'T04:00:00+00:00' if date else None,
                     now.isoformat(), now.isoformat(), json.dumps({
                         'title': 'Retired ' + bucket, 'submission_status': 'No submissions',
                         'url': 'https://moodle.invalid/repair2'})))
            writer.conn.commit()
            self.assertEqual(writer.command('sync_source_tasks', {}, now)['created'], len(due))
            for task in tasks.open_tasks(writer.conn, now)['today']:
                if task['title'] == 'Retired snoozed':
                    writer.command('snooze', {'task_id': task['task_id'],
                                             'until': '2026-10-29'}, now)
            retained = {bucket: set() for bucket in due}
            for bucket, date in due.items():
                for origin in ('manual', 'gmail', 'hermes'):
                    task = writer.command('record_task', {
                        'title': origin + ' Moodle follow-up ' + bucket,
                        'due': date, 'origin': origin}, now)['task']
                    retained[bucket].add(task['task_id'])
                    if bucket == 'snoozed':
                        writer.command('snooze', {'task_id': task['task_id'],
                                                 'until': '2026-10-29'}, now)
            groups = tasks.open_tasks(writer.conn, now, include_snoozed=True)
            for bucket in due:
                self.assertEqual({t['origin'] for t in groups[bucket]},
                                 {'manual', 'gmail', 'hermes', 'moodle'}, bucket)
            before = list(writer.conn.iterdump())
            ctx = ToolContext(lambda: store.open_reader(writer.db_path), {}, now=lambda: now, **trusted_tools())
            response = call_tool('get_brief', {}, ctx)
            section = response['data']['tasks']
            for bucket in ('overdue', 'today'):
                with self.subTest(bucket=bucket):
                    self.assertEqual({t['task_id'] for t in section[bucket]}, retained[bucket])
            for bucket in ('upcoming', 'undated', 'snoozed'):
                with self.subTest(bucket=bucket):
                    self.assertEqual(section[bucket + '_count'], len(retained[bucket]))
            self.assertEqual(response['pending_count'],
                             len(retained['overdue']) + len(retained['today']) +
                             len(response['data']['interpretation']['pending']))
            # Projection only: no Core deletion, domain/event/source rewrite or
            # data cleanup is permitted as a side effect of reading the brief.
            self.assertEqual(before, list(writer.conn.iterdump()))
