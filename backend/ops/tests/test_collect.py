import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from assisthub_ops import collect  # noqa: E402
from assisthub_ops.localstate import LocalState  # noqa: E402

NOW = datetime(2026, 9, 14, 0, 0, tzinfo=timezone.utc)


class ParseShowTests(unittest.TestCase):
    def test_timer_and_service_properties(self):
        timer = collect.parse_show('ActiveState=active\nLastTriggerUSec=@1757807097\n')
        service = collect.parse_show('ActiveState=inactive\nResult=success\nExecMainStatus=0\n')
        state = collect.unit_state_from(timer, service)
        self.assertEqual((state.active_state, state.result, state.exit_status), ('active', 'success', 0))
        self.assertEqual(state.last_trigger, datetime.fromtimestamp(1757807097, tz=timezone.utc))

    def test_formatted_utc_timestamp_as_printed_by_systemd_255(self):
        state = collect.unit_state_from(collect.parse_show('ActiveState=active\nLastTriggerUSec=Mon 2026-09-14 07:57:37 UTC'), {})
        self.assertEqual(state.last_trigger, datetime(2026, 9, 14, 7, 57, 37, tzinfo=timezone.utc))

    def test_systemctl_is_called_with_utc_timezone(self):
        calls = []

        def fake_run(args, **kwargs):
            calls.append((args, kwargs))

            class R:
                stdout = 'ActiveState=active\nLastTriggerUSec=Mon 2026-09-14 07:57:37 UTC\n'
            return R()
        props = collect._systemctl_show('x.timer', run=fake_run)
        self.assertEqual(props['LastTriggerUSec'], 'Mon 2026-09-14 07:57:37 UTC')
        self.assertEqual(calls[0][1]['env']['TZ'], 'UTC')

    def test_never_triggered(self):
        for raw in ('LastTriggerUSec=n/a', 'LastTriggerUSec=', 'LastTriggerUSec=0'):
            self.assertIsNone(collect.unit_state_from(collect.parse_show('ActiveState=active\n' + raw), {}).last_trigger, raw)


class GatherIsolationTests(unittest.TestCase):
    def test_a_crashing_check_becomes_unknown_probe_error_without_leaking_details(self):
        def boom():
            raise RuntimeError('postgresql://user:secret@host/db exploded')
        h = collect.guarded('secretary-api', boom)
        self.assertEqual((h.health, h.reason_code), ('unknown', 'probe_error'))
        self.assertNotIn('secret', h.summary)
        self.assertEqual(h.detail['error_type'], 'RuntimeError')

    def test_local_gather_with_fake_system(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / 'wa.json').write_text(json.dumps({'status': 'ready', 'at': '2026-09-13T23:57:00Z'}))
        (tmp / 'moodle.json').write_text(json.dumps({'status': 'ready', 'at': '2026-09-13T23:50:00Z', 'courses': 9,
                                                      'attendance_watch': {'status': 'ok', 'last_success': '2026-09-13T23:59:00Z'}}))
        shows = {
            'assisthub-attendance-extract.timer': 'ActiveState=active\nLastTriggerUSec=@%d' % int(NOW.timestamp() - 30),
            'assisthub-attendance-extract.service': 'ActiveState=inactive\nResult=success\nExecMainStatus=0',
        }
        system = collect.System(
            show=lambda unit: collect.parse_show(shows.get(unit, 'ActiveState=active\nResult=success\nExecMainStatus=0\nLastTriggerUSec=@%d' % int(NOW.timestamp() - 30))),
            http_json=lambda url: ({'status': 'ok', 'database': 'ok', 'query_database': 'ok'}, None),
            usage=lambda: (41.0, 60.0),
        )
        cfg = collect.Config(wa_health=str(tmp / 'wa.json'), moodle_health=str(tmp / 'moodle.json'), api_url='http://127.0.0.1:8787/health')
        results = {h.component_id: h for h in collect.gather_local(system, cfg, NOW)}
        self.assertEqual(results['whatsapp-collector'].health, 'healthy')
        self.assertEqual(results['moodle-full-sync'].health, 'healthy')
        self.assertEqual(results['attendance-watcher'].health, 'healthy')
        self.assertEqual(results['attendance-extractor'].health, 'healthy')
        self.assertEqual(results['secretary-api'].health, 'healthy')
        self.assertEqual(results['host'].health, 'healthy')
        self.assertEqual(results['shadow-discovery'].health, 'healthy')
        self.assertNotIn('shadow-workers', results)  # needs the database queue


class LocalStateTests(unittest.TestCase):
    def test_neon_outage_alerts_after_three_failures_once_then_recovers(self):
        path = Path(tempfile.mkdtemp()) / 'state.json'
        state = LocalState(path)
        self.assertIsNone(state.record_db_failure())
        self.assertIsNone(LocalState(path).record_db_failure())
        self.assertEqual(LocalState(path).record_db_failure(), 'alert')
        self.assertIsNone(LocalState(path).record_db_failure())
        self.assertEqual(LocalState(path).record_db_success(), 'recovered')
        self.assertIsNone(LocalState(path).record_db_success())

    def test_corrupt_state_file_starts_fresh(self):
        path = Path(tempfile.mkdtemp()) / 'state.json'
        path.write_text('{not json')
        self.assertIsNone(LocalState(path).record_db_success())


if __name__ == '__main__':
    unittest.main()
