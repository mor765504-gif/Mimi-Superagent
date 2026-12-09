"""F13/F14/F15, real consumers with synthetic inputs and local files only."""
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from adapters.ai_daily import cli as daily
from adapters.lark_status import brief, card, cli, views
from adapters.lark_status.lark import LarkClient
from adapters.lark_status.state import StateStore
from adapters.tests.test_ai_daily import MORNING, SAMPLE, FakeLark
from adapters.tests.test_lark_status import FakeCore, fixture
from assisthub_core.tools.brief import deadlines_section, schedule_section, system_section


class DeadlineContractTests(unittest.TestCase):
    def test_real_unknown_producer_does_not_assert_empty(self):
        section = deadlines_section([], MORNING)
        self.assertEqual(section['status'], 'unknown')
        text = brief._deadlines_md(section, MORNING)
        self.assertNotIn('7 天内没有未交的作业', text)
        self.assertIn('未知', text)
        self.assertIn(section['gaps'][0], text)

    def test_unknown_with_known_rows_keeps_rows_counts_and_gaps(self):
        section = deadlines_section([
            ({'title': 'Known overdue', 'submission_status': 'No submission'}, MORNING.isoformat()),
            ({'title': 'Undated'}, None)], MORNING, moodle_color='yellow')
        self.assertEqual(section['status'], 'unknown')
        text = brief._deadlines_md(section, MORNING)
        self.assertIn('Known overdue', text)
        self.assertIn('1 项没有截止时间', text)
        self.assertIn('未知', text)
        self.assertIn(section['gaps'][0], text)

    def test_empty_and_unavailable_real_contracts(self):
        empty = deadlines_section([({'submission_status': 'Submitted for grading'}, None)], MORNING)
        self.assertEqual(empty['status'], 'empty')
        self.assertIn('7 天内没有未交的作业', brief._deadlines_md(empty, MORNING))
        self.assertIn('读不到', brief._deadlines_md(deadlines_section(None, MORNING), MORNING))
        undated = brief._deadlines_md(deadlines_section([({'title': 'Unknown due'}, None)], MORNING), MORNING)
        self.assertNotIn('7 天内没有未交的作业', undated)
        self.assertIn('1 项没有截止时间', undated)

    def test_defensive_unknown_schedule_and_system_with_real_empty_controls(self):
        self.assertIn('未知', brief._schedule_md({'status': 'unknown'}))
        self.assertIn('未知', brief._system_md({'status': 'unknown'}))
        self.assertEqual(brief._system_md(system_section(fixture('all_ok'))), '各项正常')
        self.assertIn('今天没有安排', brief._schedule_md(schedule_section({'from': MORNING.isoformat()})))

    def test_brief_consumer_saves_and_sends_unknown_wording(self):
        response = json.loads(Path('adapters/lark_status/fixtures/brief_sample.json').read_text())
        response['data']['deadlines'] = deadlines_section([], MORNING)
        with tempfile.TemporaryDirectory() as directory:
            transport = FakeLark()
            cli.run_brief(FakeCore(response), transport, StateStore(Path(directory) / 'state'), 'fixture', MORNING, test=True)
            rendered = json.dumps(transport.calls[0][1], ensure_ascii=False)
            self.assertIn('作业数据未知', rendered)
            self.assertNotIn('7 天内没有未交的作业', rendered)


class CardBudgetTests(unittest.TestCase):
    def test_actual_send_and_patch_consumers_preserve_status_links(self):
        response = fixture('degraded')
        link = '[检查证据](https://example.test/evidence?id=17)'
        reason = ('长🙂\\"\n' * 12000) + link
        response['data']['sources']['moodle']['components'][0]['summary'] = reason
        snapshot = views.build_snapshot(response)
        snapshot['functional'][1]['reason'] = reason
        rendered = card.render_current(snapshot, MORNING)
        wire = json.dumps(rendered, ensure_ascii=False)
        self.assertLessEqual(len(wire.encode()), card.MAX_CARD_BYTES)
        self.assertIn('已截断', wire)
        self.assertIn(link, wire)
        self.assertIn('课程与作业', wire)
        self.assertIn('故障', wire)
        calls = []
        def http(method, url, headers, body, timeout):
            payload = json.loads(body)
            if '/auth/' in url:
                return 200, b'{"code":0,"tenant_access_token":"fixture","expire":3600}'
            self.assertLessEqual(len(payload['content'].encode()), card.MAX_CARD_BYTES)
            self.assertIn(link, payload['content'])
            calls.append(method)
            return 200, b'{"code":0,"data":{"message_id":"fixture"}}'
        client = LarkClient('fixture', 'fixture', http=http, clock=lambda: 0)
        self.assertEqual(client.send_card('fixture', rendered, 'fixture'), 'fixture')
        client.update_card('fixture', rendered)
        self.assertEqual(calls, ['POST', 'PATCH'])

    def test_long_functional_rows_notification_and_unavailable(self):
        snapshot = views.build_snapshot(fixture('degraded'))
        for row in snapshot['functional']:
            row['reason'] = '长' * 12000 + ' https://example.test/probe'
        current, notification, _, _ = cli.plan(snapshot, {'moodle': 'green'}, MORNING)
        for rendered in (current, notification):
            wire = json.dumps(rendered, ensure_ascii=False)
            self.assertLessEqual(len(wire.encode()), card.MAX_CARD_BYTES)
            self.assertIn('https://example.test/probe', wire)
            self.assertIn('已截断', wire)
        unavailable = views.build_snapshot(None, error='坏' * 50000, now=MORNING)
        wire = json.dumps(card.render_current(unavailable, MORNING), ensure_ascii=False)
        self.assertLessEqual(len(wire.encode()), card.MAX_CARD_BYTES)
        self.assertIn('无法读取系统状态', wire)


class StateDurabilityTests(unittest.TestCase):
    def test_real_fd_fsync_replace_directory_order_and_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'state'
            store = StateStore(path)
            events = []
            real_fsync, real_replace = os.fsync, os.replace
            def sync(fd):
                kind = 'directory' if stat.S_ISDIR(os.fstat(fd).st_mode) else 'file'
                events.append(kind)
                if kind == 'directory':
                    self.assertEqual(os.fstat(fd).st_ino, path.parent.stat().st_ino)
                    self.assertEqual(StateStore(path).load()['value'], 2)
                real_fsync(fd)
            def replace(source, target):
                events.append('replace')
                self.assertEqual(stat.S_IMODE(Path(source).stat().st_mode), 0o640)
                real_replace(source, target)
            with store.locked(), patch('os.fsync', side_effect=sync), patch('os.replace', side_effect=replace):
                store.save({'deliveries': [], 'value': 2})
            self.assertEqual(events, ['file', 'replace', 'directory'])
            self.assertEqual(StateStore(path).load()['value'], 2)
            self.assertEqual(list(path.parent.glob('state.tmp-*')), [])

    def test_checkpoint_failures_propagate_before_daily_send_and_preserve_intent(self):
        for failure in ('file', 'open_directory', 'replace', 'directory'):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'state'
                store = StateStore(path)
                store.save({'deliveries': [], 'sentinel': 'existing'})
                transport = FakeLark()
                real_fsync, real_open, real_replace = os.fsync, os.open, os.replace
                def sync(fd):
                    kind = 'directory' if stat.S_ISDIR(os.fstat(fd).st_mode) else 'file'
                    if kind == failure:
                        raise OSError('injected ' + failure)
                    real_fsync(fd)
                def opening(path, flags, *args, **kwargs):
                    if failure == 'open_directory' and flags & os.O_DIRECTORY:
                        raise OSError('injected open_directory')
                    return real_open(path, flags, *args, **kwargs)
                def replace(source, target):
                    if failure == 'replace':
                        raise OSError('injected replace')
                    real_replace(source, target)
                with patch('os.fsync', side_effect=sync), patch('os.open', side_effect=opening), patch('os.replace', side_effect=replace):
                    with self.assertRaisesRegex(OSError, 'injected'):
                        daily.run_daily(lambda: SAMPLE, transport, store, 'fixture', MORNING)
                self.assertEqual(transport.calls, [])
                persisted = StateStore(path).load()
                self.assertEqual(persisted['sentinel'], 'existing')
                self.assertEqual(list(path.parent.glob('state.tmp-*')), [])
                if failure == 'directory':
                    intent = persisted['issues']['2026-09-23']['targets']['fixture']
                    self.assertEqual(intent['outcome'], 'unknown')
                    daily.run_daily(lambda: SAMPLE, transport, StateStore(path), 'fixture', MORNING)
                    self.assertEqual(transport.calls[0][2], intent['uuid'])
                    self.assertEqual(StateStore(path).load()['issues']['2026-09-23']['outcome'], 'ok')
                else:
                    self.assertNotIn('issues', persisted)

    def test_directory_barrier_failure_prevents_brief_send(self):
        response = json.loads(Path('adapters/lark_status/fixtures/brief_sample.json').read_text())
        real_fsync = os.fsync
        def sync(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError('injected directory')
            real_fsync(fd)
        with tempfile.TemporaryDirectory() as directory:
            transport = FakeLark()
            store = StateStore(Path(directory) / 'state')
            with patch('os.fsync', side_effect=sync), self.assertRaisesRegex(OSError, 'injected directory'):
                cli.run_brief(FakeCore(response), transport, store, 'fixture', MORNING, test=True)
            self.assertEqual(transport.calls, [])
            self.assertTrue(store.load()['brief_tests'])

    def test_successful_daily_send_observes_completed_directory_barrier(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'state'
            store = StateStore(path)
            events = []
            directory_fds = []
            real_fsync = os.fsync
            def sync(fd):
                real_fsync(fd)
                kind = 'directory' if stat.S_ISDIR(os.fstat(fd).st_mode) else 'file'
                events.append(kind)
                if kind == 'directory':
                    directory_fds.append(fd)
            test = self
            class Transport(FakeLark):
                def send_card(self, chat_id, rendered, uuid):
                    test.assertEqual(events[-1], 'directory')
                    intent = StateStore(path).load()['issues']['2026-09-23']['targets'][chat_id]
                    test.assertEqual((intent['outcome'], intent['uuid']), ('unknown', uuid))
                    events.append('send')
                    return super().send_card(chat_id, rendered, uuid)
            transport = Transport()
            with patch('os.fsync', side_effect=sync):
                result = daily.run_daily(lambda: SAMPLE, transport, store, 'fixture', MORNING)
            self.assertEqual(result['issue'], 'ok')
            self.assertEqual(events[:3], ['file', 'directory', 'send'])
            self.assertEqual(len(transport.calls), 1)
            for fd in directory_fds:
                with self.assertRaises(OSError):
                    os.fstat(fd)
            daily.run_daily(lambda: SAMPLE, transport, store, 'fixture', MORNING)
            self.assertEqual(len(transport.calls), 1)
