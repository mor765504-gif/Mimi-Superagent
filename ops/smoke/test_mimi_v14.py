"""Offline tests: only temporary SQLite databases and a fake AF_UNIX Core."""
import contextlib
import errno
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TABLES = {
    9: ('subscription_assets', 'subscription_asset_versions', 'subscription_observations',
        'subscription_requests', 'subscription_reminders', 'subscription_notifications'),
    10: ('research_requests', 'research_results', 'research_attempt_usage'),
    11: ('resource_requests', 'resource_snapshots', 'resource_acquisitions',
         'resource_artifacts', 'resource_deliveries'),
    12: ('school_artifacts', 'school_units', 'school_authorizations', 'school_enrollments',
         'school_unit_jobs', 'school_records', 'school_attempts'),
    13: ('secretary_skill_candidates', 'secretary_skill_approvals', 'secretary_skill_releases',
         'secretary_skill_heads', 'secretary_skill_locks', 'secretary_skill_revoked_sources',
         'secretary_skill_receipts', 'secretary_skill_withdrawals', 'secretary_skill_reviews',
         'secretary_skill_proposals'),
    14: ('p7_requests', 'p7_candidates'),
}
TOOLS = ('get_source_health', 'get_system_overview', 'get_ai_cost', 'get_tasks',
         'get_waiting', 'get_schedule', 'get_actions', 'get_inbox', 'get_context',
         'get_subscriptions')


def fixture_db(path):
    with sqlite3.connect(path) as conn:
        for version in range(1, 15):
            conn.executescript((ROOT / 'core/assisthub_core' / f'schema_v{version}.sql').read_text())
        conn.execute("INSERT INTO schema_meta VALUES ('schema_version', '14')")


def tool_response(name, status='ok'):
    data = {'items': []}
    if name in ('get_source_health', 'get_system_overview'):
        data = {'sources': {key: {'color': 'green'} for key in ('attendance', 'moodle', 'whatsapp')}}
    if name == 'get_system_overview':
        data.update(parent_color='green', engineering={}, tools={key: True for key in TOOLS})
    if name == 'get_schedule':
        data = {'from': '2026-09-30T00:00:00+00:00', 'to': '2026-10-01T15:59:59+00:00',
                'commitments': [], 'day_plans': {}, 'unfinished_yesterday': [],
                'changed_locked_days': [], 'unplaced': [], 'last_plan_run': None}
    if name == 'get_subscriptions':
        data = {'assets': [], 'upcoming_renewals': []}
    return dict(tool=name, contract_version='1.0', status=status,
                as_of='2026-09-30T00:00:00+00:00', data=data, evidence=[],
                freshness_s=0, coverage_gaps=[], pending_count=0, error=None)


class SmokeBase:
    def setUp(self):
        self.assertTrue((HERE / 'mimi_v14.py').is_file(), 'V14 smoke implementation missing')
        spec = importlib.util.spec_from_file_location('mimi_v14_under_test', HERE / 'mimi_v14.py')
        self.smoke = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = self.smoke
        spec.loader.exec_module(self.smoke)
        self.tmp = tempfile.TemporaryDirectory(prefix='v14-', dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / 'db ?#%name.sqlite'
        fixture_db(self.db)


class SmokeTest(SmokeBase, unittest.TestCase):
    def test_all_writes_network_and_unknown_calls_rejected_before_socket_creation(self):
        client = self.smoke.ReadOnlyClient('/unused')
        denied = [('ingest', {}), ('record_usage', {}), ('report_health', {}),
                  ('reconcile_mail', {}), ('move_day_plan', {}),
                  ('subscriptions', {'operation': 'lease'}),
                  ('research', {'operation': 'read_research_result', 'args': {}}),
                  ('resources', {'operation': 'read_ebook_request', 'args': {}}),
                  ('promotions', {'operation': 'read', 'args': {}}),
                  ('skills_release', {'operation': 'discovery_status', 'args': {}}),
                  ('travel', {'operation': 'read_comparison', 'args': {}}),
                  ('learning_host', {'operation': 'trusted_enrollment', 'args': {}}),
                  ('learning', {'operation': 'claim_unit', 'args': {}}), ('get_made_up', {})]
        denied += [('tool', {'name': name, 'args': {}}) for name in
                   ('record_subscription', 'manage_subscription_reminder', 'record_task',
                    'approve_action', 'execute_approved_action', 'reconcile_mail', 'move_day_plan',
                    'get_attendance', 'get_brief',
                    'get_email_thread', 'get_moodle_assignments', 'get_made_up')]
        denied += [('tool', {'name': 'get_tasks', 'args': {}, 'operation': 'write'}),
                   ('tool', {'name': 'get_tasks', 'args': {'unexpected': 'value'}}),
                   ('ping', {'unexpected': 'value'})]
        with patch.object(self.smoke.socket, 'socket', side_effect=AssertionError('socket created')):
            for op, args in denied:
                with self.subTest(op=op, args=args):
                    with self.assertRaises(self.smoke.ReadOnlyViolation):
                        client.call(op, args)

    def test_sqlite_full_v9_v14_checks_are_read_only_with_special_path(self):
        before = self.db.read_bytes()
        checks = self.smoke.database_checks(self.db)
        self.assertTrue(all(check.passed for check in checks), checks)
        for version, tables in TABLES.items():
            for table in tables:
                self.assertIn(f'sqlite/v{version}/{table}', [c.name for c in checks])
        self.assertEqual(before, self.db.read_bytes())
        with contextlib.closing(self.smoke.open_readonly(self.db)) as conn:
            for sql in ('DELETE FROM schema_meta', 'CREATE TABLE unwanted (value TEXT)',
                        'PRAGMA user_version=99', "ATTACH DATABASE ':memory:' AS other"):
                with self.subTest(sql=sql), self.assertRaises(sqlite3.DatabaseError):
                    conn.execute(sql)

    def test_missing_db_is_not_created(self):
        absent = self.db.with_name('absent.sqlite')
        checks = self.smoke.database_checks(absent)
        self.assertTrue(any(not c.passed for c in checks))
        self.assertFalse(absent.exists())

    def test_wrong_schema_and_missing_table_are_individual_failures(self):
        with sqlite3.connect(self.db) as conn:
            conn.execute("UPDATE schema_meta SET value='13'")
            conn.execute('DROP TABLE secretary_skill_reviews')
        checks = {c.name: c for c in self.smoke.database_checks(self.db)}
        self.assertFalse(checks['sqlite/schema_meta'].passed)
        self.assertFalse(checks['sqlite/v13/secretary_skill_reviews'].passed)
        self.assertTrue(checks['sqlite/v14/p7_candidates'].passed)

    def test_health_status_gaps_and_colors_must_not_be_greenwashed(self):
        bad = []
        for status in ('unknown', 'unavailable', 'partial', 'failed'):
            bad.append(('get_subscriptions', tool_response('get_subscriptions', status)))
        for color in ('red', 'yellow', 'grey'):
            response = tool_response('get_source_health')
            response['data']['sources']['moodle']['color'] = color
            bad.append(('get_source_health', response))
        response = tool_response('get_system_overview')
        response['data']['engineering']['core'] = {'color': 'red'}
        bad.append(('get_system_overview', response))
        response = tool_response('get_system_overview')
        response['data']['tools']['get_subscriptions'] = False
        bad.append(('get_system_overview', response))
        response = tool_response('get_subscriptions')
        response['data']['coverage_gaps'] = ['private fixture content']
        bad.append(('get_subscriptions', response))
        for name, response in bad:
            with self.subTest(name=name, response=response):
                check = self.smoke.check_tool(name, response)
                self.assertFalse(check.passed)
                self.assertNotIn('private fixture content', check.reason)
        self.assertTrue(self.smoke.check_tool('get_tasks', tool_response('get_tasks', 'empty')).passed)

    def test_malformed_tool_envelope_is_failure(self):
        for response in (None, {}, {'status': 'ok'}, tool_response('wrong_name')):
            self.assertFalse(self.smoke.check_tool('get_tasks', response).passed)

    def test_actual_registry_subscription_envelope_passes_without_nested_gaps(self):
        # Invoke the real local-only handler on an empty temp DB; never import Store/server.
        with patch.object(sys, 'path', [str(ROOT / 'core'), str(ROOT)] + sys.path):
            from assisthub_core.tools import registry

        def reader():
            conn = self.smoke.open_readonly(self.db)
            conn.row_factory = sqlite3.Row
            return conn

        result = registry.call_tool('get_subscriptions', {}, registry.ToolContext(reader, {}))
        self.assertNotIn('coverage_gaps', result['data'])
        self.assertTrue(self.smoke.check_tool('get_subscriptions', result).passed)

    def test_malformed_names_are_policy_rejections_not_internal_errors(self):
        for op, args in (([], {}), ('learning', {'scope': 'secretary-school',
                          'operation': [], 'args': {}})):
            with self.subTest(op=op), patch.object(self.smoke.socket, 'socket',
                                                side_effect=AssertionError('socket created')):
                try:
                    self.smoke.ReadOnlyClient('/unused').call(op, args)
                except Exception as exc:
                    self.assertIsInstance(exc, self.smoke.ReadOnlyViolation)
                else:
                    self.fail('malformed request accepted')


class FakeSocketTest(SmokeBase, unittest.TestCase):
    @contextlib.contextmanager
    def fake_core(self, responder):
        path = str(Path(self.tmp.name) / 'core.sock')
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            listener.bind(path)
        except OSError as exc:
            listener.close()
            if exc.errno in (errno.EPERM, errno.EACCES):
                self.skipTest(f'AF_UNIX bind: [Errno {exc.errno}] {os.strerror(exc.errno)}')
            raise
        listener.listen()
        listener.settimeout(0.1)
        stop, requests, errors = threading.Event(), [], []

        def serve():
            while not stop.is_set():
                try:
                    peer, _ = listener.accept()
                except socket.timeout:
                    continue
                except OSError:
                    return
                with peer:
                    peer.settimeout(2)
                    try:
                        with peer.makefile('rb') as stream:
                            request = json.loads(stream.readline())
                        requests.append(request)
                        response = responder(request)
                        payload = json.dumps(response).encode() + b'\n'
                        # Exercise incremental reads, not one recv == one frame.
                        peer.sendall(payload[:5])
                        peer.sendall(payload[5:])
                    except Exception as exc:
                        errors.append(exc)

        worker = threading.Thread(target=serve, daemon=True)
        worker.start()
        try:
            yield path, requests
        finally:
            stop.set()
            worker.join(3)
            listener.close()
            Path(path).unlink(missing_ok=True)
            self.assertFalse(worker.is_alive(), 'fake Core thread did not stop')
            self.assertEqual(errors, [])

    @staticmethod
    def healthy(request):
        op, args = request['op'], request['args']
        if op == 'ping':
            result = {'schema_version': 14, 'contract_version': '1.0', 'sqlite_version': 'fixture'}
        elif op == 'tool' and args.get('name') in TOOLS and args.get('args') == {}:
            result = tool_response(args['name'])
        elif op == 'learning' and args == {'scope': 'secretary-school',
                'operation': 'query_records', 'args': {'query': 'v14 smoke', 'limit': 1}}:
            result = {'records': [], 'retrieval': 'lexical'}
        else:
            raise AssertionError('non-read-only or malformed request')
        return dict(v='1', id=request['id'], ok=True, result=result, error=None)

    def test_cli_fake_socket_passes_and_no_unallowlisted_requests(self):
        output = io.StringIO()
        with self.fake_core(self.healthy) as (path, requests), contextlib.redirect_stdout(output):
            code = self.smoke.main(['--socket', path, '--db', str(self.db)])
        self.assertEqual(code, 0, output.getvalue())
        self.assertEqual(len(requests), 12)
        self.assertIn('PASS socket/ping', output.getvalue())
        self.assertIn('PASS socket/learning/query_records', output.getvalue())
        self.assertNotIn('FAIL', output.getvalue())

    def test_core_error_does_not_leak_message_and_sql_checks_continue(self):
        def refused(request):
            return dict(v='1', id=request['id'], ok=False, result=None,
                        error={'code': 'SERVICE_UNAVAILABLE', 'message': 'private fixture content'})
        output = io.StringIO()
        with self.fake_core(refused) as (path, _), contextlib.redirect_stdout(output):
            code = self.smoke.main(['--socket', path, '--db', str(self.db)])
        self.assertEqual(code, 1)
        self.assertNotIn('private fixture content', output.getvalue())
        self.assertIn('FAIL socket/ping', output.getvalue())
        self.assertIn('PASS sqlite/integrity_check', output.getvalue())

    def test_wrong_response_version_id_or_ok_type_is_rejected(self):
        for changed in ({'v': '2'}, {'id': 'wrong'}, {'ok': 'true'}, {'error': {'code': 'INTERNAL'}}):
            def broken(request):
                return dict(self.healthy(request), **changed)
            with self.fake_core(broken) as (path, _), self.subTest(changed=changed):
                with self.assertRaises(self.smoke.SmokeError):
                    self.smoke.ReadOnlyClient(path).call('ping')

    def test_unconfigured_school_is_skip_but_other_rejections_fail(self):
        for message, skip in (('service_scope_unconfigured', True), ('private unknown reason', False)):
            def response(request):
                if request['op'] == 'learning':
                    return dict(v='1', id=request['id'], ok=False, result=None,
                                error={'code': 'SERVICE_UNAVAILABLE', 'message': message})
                return self.healthy(request)
            with self.fake_core(response) as (path, _):
                checks = list(self.smoke.socket_checks(self.smoke.ReadOnlyClient(path)))
            self.assertEqual(checks[-1].skipped, skip)
            self.assertFalse(checks[-1].passed)

    def test_v15_v16_ping_and_schedule_over_real_socket(self):
        with sqlite3.connect(self.db) as conn:
            conn.executescript((ROOT / 'core/assisthub_core/schema_v15.sql').read_text())
        for version in (15, 16):
            with sqlite3.connect(self.db) as conn:
                conn.execute("UPDATE schema_meta SET value=?", (str(version),))
            before = self.db.read_bytes()
            def response(request):
                result = self.healthy(request)
                if request['op'] == 'ping':
                    result['result']['schema_version'] = version
                return result
            output = io.StringIO()
            with self.fake_core(response) as (path, requests), contextlib.redirect_stdout(output):
                code = self.smoke.main(['--socket', path, '--db', str(self.db)])
            self.assertEqual(code, 0, output.getvalue())
            self.assertIn(f'PASS socket/ping: schema_version={version}', output.getvalue())
            self.assertIn(f'PASS sqlite/schema_meta: schema_version={version}', output.getvalue())
            self.assertIn('PASS sqlite/v15/day_plans', output.getvalue())
            self.assertEqual(len(requests), 12)
            self.assertEqual(sum(line.startswith('PASS ') for line in output.getvalue().splitlines()), 49)
            self.assertEqual(before, self.db.read_bytes())

    def test_skip_cli_and_fixed_rejection_classifications(self):
        cases = [({'code': 'SERVICE_UNAVAILABLE', 'message': 'service_scope_unconfigured'},
                  None, True, 'school_scope_unconfigured'),
                 ({'code': 'SERVICE_REJECTED', 'message': 'service_scope_unconfigured'},
                  None, False, 'core_service_rejected'),
                 ({'code': 'SERVICE_UNAVAILABLE', 'message': 'private fixture content'},
                  None, False, 'core_service_unavailable'),
                 ({'code': 'INTERNAL', 'message': 'private fixture content'},
                  None, False, 'core_internal_error'),
                 ({'code': 'private fixture content', 'message': 'service_scope_unconfigured'},
                  None, False, 'core_rejected_request'),
                 ({'code': 'SERVICE_UNAVAILABLE', 'message': 'service_scope_unconfigured'},
                  {}, False, 'invalid_socket_envelope')]
        for error, result, skip, reason in cases:
            def response(request):
                if request['op'] == 'learning':
                    return dict(v='1', id=request['id'], ok=False, result=result, error=error)
                return self.healthy(request)
            output = io.StringIO()
            with self.subTest(error=error, result=result), self.fake_core(response) as (path, _), \
                    contextlib.redirect_stdout(output):
                code = self.smoke.main(['--socket', path, '--db', str(self.db)])
            self.assertEqual(code, 0 if skip else 1, output.getvalue())
            self.assertIn(('SKIP' if skip else 'FAIL') +
                          ' socket/learning/query_records: ' + reason, output.getvalue())
            self.assertNotIn('private fixture content', output.getvalue())


class UpgradeTest(SmokeBase, unittest.TestCase):
    def maintenance_overview(self, disk_used_pct=84):
        from datetime import datetime, timezone
        with patch.object(sys, 'path', [str(ROOT / 'core'), str(ROOT)] + sys.path):
            from assisthub_core.tools.system_overview import get_system_overview
            from assisthub_core.tools import EXPOSED_TOOLS
            from ops.assisthub_ops.checks import check_ra, check_host
        now = datetime(2026, 9, 30, tzinfo=timezone.utc)
        rows = [dict(component_id=key, source=key, health='healthy', reason_code='ok',
                     observed_at=now.isoformat()) for key in ('attendance', 'moodle')]
        rows.append(dict(component_id='whatsapp-collector', source='whatsapp',
                         health='not_applicable', reason_code='desired_disabled', observed_at=now.isoformat()))
        for observation in (check_ra('maintenance', {'total': 0, 'enabled': 0}, now),
                            check_host(disk_used_pct, 50)):
            rows.append(dict(component_id=observation.component_id, health=observation.health,
                             reason_code=observation.reason_code, observed_at=now.isoformat()))
        return get_system_overview(lambda: rows, set(EXPOSED_TOOLS) | set(TOOLS), now=now)

    def test_declared_ra_maintenance_passes_without_changing_actual_unknown_overview(self):
        result = self.maintenance_overview()
        before = json.dumps(result, sort_keys=True)
        check = self.smoke.check_tool('get_system_overview', result)
        self.assertTrue(check.passed, check)
        self.assertIn('desired_maintenance', check.reason)
        self.assertIn('overview_status=unknown', check.reason)
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(result['coverage_gaps'], ['whatsapp: grey (desired_disabled)'])
        self.assertEqual(result['data']['parent_color'], 'yellow')
        self.assertEqual(result['data']['engineering']['ra-monitor']['color'], 'grey')
        self.assertEqual(json.dumps(result, sort_keys=True), before)

    def test_ra_maintenance_allowance_does_not_hide_faults_or_accept_other_components(self):
        for component, color, reason in (('ra-monitor', 'grey', 'unknown'),
                                         ('ra-monitor', 'grey', 'no_probe_component'),
                                         ('ra-monitor', 'yellow', 'desired_maintenance'),
                                         ('ra-monitor', 'red', 'desired_maintenance'),
                                         ('core', 'grey', 'desired_maintenance')):
            result = self.maintenance_overview()
            result['data']['engineering'][component] = {'color': color, 'reason_code': reason}
            with self.subTest(component=component, color=color, reason=reason):
                self.assertFalse(self.smoke.check_tool('get_system_overview', result).passed)
        for change in ('unexpected_gap', 'missing_tool', 'false_ok', 'wrong_parent'):
            result = self.maintenance_overview()
            if change == 'unexpected_gap': result['coverage_gaps'].append('unexplained gap')
            elif change == 'missing_tool': result['data']['tools']['get_tasks'] = False
            elif change == 'false_ok': result['status'] = 'ok'
            else: result['data']['parent_color'] = 'green'
            with self.subTest(change=change):
                self.assertFalse(self.smoke.check_tool('get_system_overview', result).passed)

    def test_ra_maintenance_does_not_relax_host_disk_health(self):
        for percent, passed in ((84, True), (85, False), (95, False)):
            result = self.maintenance_overview(percent)
            with self.subTest(disk_used_pct=percent):
                self.assertEqual(self.smoke.check_tool('get_system_overview', result).passed, passed)

    def test_v15_and_v16_read_checks_and_missing_day_plans(self):
        with sqlite3.connect(self.db) as conn:
            conn.executescript((ROOT / 'core/assisthub_core/schema_v15.sql').read_text())
            conn.execute("UPDATE schema_meta SET value='15'")
        checks = self.smoke.database_checks(self.db)
        self.assertTrue(all(c.passed for c in checks), checks)
        self.assertIn('sqlite/v15/day_plans', [c.name for c in checks])
        with sqlite3.connect(self.db) as conn:
            conn.execute("UPDATE schema_meta SET value='16'")
        self.assertTrue(all(c.passed for c in self.smoke.database_checks(self.db)))
        result = tool_response('get_schedule')
        self.assertTrue(self.smoke.check_tool('get_schedule', result, 15).passed)
        del result['data']['day_plans']
        self.assertFalse(self.smoke.check_tool('get_schedule', result, 15).passed)
        with sqlite3.connect(self.db) as conn:
            conn.execute('DROP TABLE day_plans')
        checks = {c.name: c for c in self.smoke.database_checks(self.db)}
        self.assertFalse(checks['sqlite/v15/day_plans'].passed)

    def test_desired_disabled_is_only_allowed_health_gap(self):
        for name in ('get_source_health', 'get_system_overview'):
            result = tool_response(name, 'unknown')
            result['data']['sources']['whatsapp'] = {
                'color': 'grey', 'reason_code': 'desired_disabled',
                'components': [{'color': 'grey', 'reason_code': 'desired_disabled'}]}
            result['coverage_gaps'] = ['whatsapp: grey (desired_disabled)']
            if name == 'get_system_overview':
                result['data']['parent_color'] = 'yellow'
            self.assertTrue(self.smoke.check_tool(name, result).passed, result)
            result['coverage_gaps'].append('unrelated gap')
            self.assertFalse(self.smoke.check_tool(name, result).passed)
            result['coverage_gaps'].pop()
            result['data']['sources']['whatsapp']['components'].append(
                {'color': 'yellow', 'reason_code': 'stale'})
            self.assertFalse(self.smoke.check_tool(name, result).passed)

    def test_source_aggregate_cannot_hide_unexplained_components(self):
        for name in ('get_source_health', 'get_system_overview'):
            for color, reason in (('red', 'failed'), ('yellow', 'stale'),
                                  ('grey', 'no_probe_component')):
                result = tool_response(name)
                result['data']['sources']['attendance']['components'] = [
                    {'color': color, 'reason_code': reason}]
                with self.subTest(name=name, color=color):
                    self.assertFalse(self.smoke.check_tool(name, result).passed)
            result = tool_response(name, 'unknown')
            result['data']['sources']['whatsapp'] = {
                'color': 'grey', 'reason_code': 'desired_disabled',
                'components': [{'color': 'green', 'reason_code': 'healthy'}]}
            result['coverage_gaps'] = ['whatsapp: grey (desired_disabled)']
            if name == 'get_system_overview':
                result['data']['parent_color'] = 'yellow'
            self.assertFalse(self.smoke.check_tool(name, result).passed)

    def test_malformed_health_gaps_fail_without_internal_error(self):
        result = tool_response('get_source_health', 'unknown')
        result['coverage_gaps'] = ['private fixture content', {'private': 'fixture content'}]
        check = self.smoke.check_tool('get_source_health', result)
        self.assertFalse(check.passed)
        self.assertNotIn('private', check.reason)

    def test_v15_schedule_requires_related_read_fields(self):
        fields = ('from', 'to', 'commitments', 'day_plans', 'unfinished_yesterday',
                  'changed_locked_days', 'unplaced', 'last_plan_run')
        for field in fields:
            result = tool_response('get_schedule')
            del result['data'][field]
            with self.subTest(field=field):
                self.assertFalse(self.smoke.check_tool('get_schedule', result, 15).passed)
        result = tool_response('get_schedule')
        result['data']['day_plans'] = {'2026-09-30': None}
        self.assertFalse(self.smoke.check_tool('get_schedule', result, 16).passed)

    def test_disabled_health_requires_complete_evidence_and_correct_parent(self):
        for components in (None, [], [{'color': 'grey'}],
                           [{'color': 'red', 'reason_code': 'desired_disabled'}]):
            result = tool_response('get_system_overview', 'unknown')
            result['data']['sources']['whatsapp'] = {
                'color': 'grey', 'reason_code': 'desired_disabled', 'components': components}
            result['data']['parent_color'] = 'yellow'
            result['coverage_gaps'] = ['whatsapp: grey (desired_disabled)']
            with self.subTest(components=components):
                self.assertFalse(self.smoke.check_tool('get_system_overview', result).passed)
        result = tool_response('get_system_overview', 'unknown')
        result['data']['sources']['attendance'] = {
            'color': 'grey', 'reason_code': 'desired_disabled',
            'components': [{'color': 'grey', 'reason_code': 'desired_disabled'}, {'color': 'green'}]}
        result['coverage_gaps'] = ['attendance: grey (desired_disabled)']
        result['data']['parent_color'] = 'grey'
        self.assertTrue(self.smoke.check_tool('get_system_overview', result).passed)
        for parent in ('green', 'yellow', 'red', None):
            result['data']['parent_color'] = parent
            self.assertFalse(self.smoke.check_tool('get_system_overview', result).passed)
        result = tool_response('get_system_overview')
        result['data']['engineering']['optional'] = {'color': 'grey', 'reason_code': 'desired_disabled'}
        self.assertTrue(self.smoke.check_tool('get_system_overview', result).passed)
        result['data']['engineering']['optional']['reason_code'] = 'unknown'
        self.assertFalse(self.smoke.check_tool('get_system_overview', result).passed)
        for missing in ('attendance', 'moodle', 'whatsapp'):
            result = tool_response('get_source_health')
            del result['data']['sources'][missing]
            self.assertFalse(self.smoke.check_tool('get_source_health', result).passed)

    def test_real_health_builders_and_schedule_read_envelopes(self):
        from datetime import datetime, timezone
        with patch.object(sys, 'path', [str(ROOT / 'core'), str(ROOT)] + sys.path):
            from assisthub_core.tools.source_health import build_source_health
            from assisthub_core.tools.system_overview import get_system_overview
            from assisthub_core.tools import EXPOSED_TOOLS
            from assisthub_core.tools import registry
        now = datetime(2026, 9, 30, tzinfo=timezone.utc)
        rows = [dict(component_id=key, source=key, health='healthy', reason_code='ok',
                     observed_at=now.isoformat()) for key in ('attendance', 'moodle')]
        rows.append(dict(component_id='whatsapp-collector', source='whatsapp',
                         health='not_applicable', reason_code='desired_disabled',
                         observed_at=now.isoformat()))
        for result in (build_source_health(lambda: rows, now),
                       get_system_overview(lambda: rows, set(EXPOSED_TOOLS) | set(TOOLS), now=now)):
            self.assertTrue(self.smoke.check_tool(result['tool'], result).passed, result)
        rows[-1]['reason_code'] = 'private unknown reason'
        self.assertFalse(self.smoke.check_tool('get_source_health',
                         build_source_health(lambda: rows, now)).passed)
        with sqlite3.connect(self.db) as conn:
            conn.executescript((ROOT / 'core/assisthub_core/schema_v15.sql').read_text())
            conn.execute("UPDATE schema_meta SET value='15'")
        before = self.db.read_bytes()
        def reader():
            conn = self.smoke.open_readonly(self.db)
            conn.row_factory = sqlite3.Row
            return conn
        result = registry.call_tool('get_schedule', {}, registry.ToolContext(reader, {}))
        self.assertTrue(self.smoke.check_tool('get_schedule', result, 15).passed, result)
        self.assertEqual(before, self.db.read_bytes())


class MemoryPeer:
    """Transport double for framing coverage when the real bind is denied.

    This does not replace the real AF_UNIX tests above or claim OS acceptance.
    """
    def __init__(self, responder):
        self.responder = responder
        self.pending = b''

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def settimeout(self, timeout):
        pass

    def connect(self, path):
        pass

    def sendall(self, payload):
        request = json.loads(payload)
        if set(request) != {'v', 'id', 'op', 'args'} or request['v'] != '1':
            raise AssertionError('malformed outgoing protocol')
        response = self.responder(request)
        self.pending = response if isinstance(response, bytes) else json.dumps(response).encode() + b'\n'

    def recv(self, limit):
        chunk, self.pending = self.pending[:min(limit, 31)], self.pending[min(limit, 31):]
        return chunk


class FramingTest(SmokeBase, unittest.TestCase):
    def test_expired_connect_deadline_sends_no_request(self):
        peer = MemoryPeer(FakeSocketTest.healthy)
        with patch.object(self.smoke.socket, 'socket', return_value=peer), \
                patch.object(self.smoke.time, 'monotonic', side_effect=[0.0, 6.0]), \
                patch.object(peer, 'sendall', wraps=peer.sendall) as send:
            with self.assertRaisesRegex(self.smoke.SmokeError, 'socket_timeout'):
                self.smoke.ReadOnlyClient('/memory-peer', timeout=5.0).call('ping')
            send.assert_not_called()

    def test_full_cli_fragmented_transport_and_environment_configuration(self):
        output = io.StringIO()
        with patch.object(self.smoke.socket, 'socket',
                          side_effect=lambda *a: MemoryPeer(FakeSocketTest.healthy)), \
                patch.dict(os.environ, {'ASSISTHUB_CORE_SOCKET': '/memory-peer',
                                       'ASSISTHUB_DB_PATH': str(self.db)}), \
                contextlib.redirect_stdout(output):
            code = self.smoke.main([])
        self.assertEqual(code, 0, output.getvalue())
        self.assertEqual(sum(line.startswith('PASS ') for line in output.getvalue().splitlines()), 48)
        self.assertNotIn('FAIL', output.getvalue())

    def test_malformed_truncated_and_mismatched_responses_are_sanitized_failures(self):
        responders = [lambda r: b'{private fixture content}\n', lambda r: b'{',
                      lambda r: [], lambda r: dict(FakeSocketTest.healthy(r), id='wrong'),
                      lambda r: dict(FakeSocketTest.healthy(r), v='2'),
                      lambda r: dict(FakeSocketTest.healthy(r), ok='true'),
                      lambda r: dict(v='1', id=r['id'], ok=False, result=None,
                                     error={'code': 'INTERNAL', 'message': 'private fixture content'})]
        for responder in responders:
            with self.subTest(responder=responder), patch.object(self.smoke.socket, 'socket',
                    side_effect=lambda *a: MemoryPeer(responder)):
                with self.assertRaises(self.smoke.SmokeError) as caught:
                    self.smoke.ReadOnlyClient('/memory-peer').call('ping')
                self.assertNotIn('private fixture content', str(caught.exception))

    def test_cli_peer_failure_returns_nonzero_and_still_checks_sqlite(self):
        output = io.StringIO()
        with patch.object(self.smoke.socket, 'socket', side_effect=PermissionError('private fixture content')), \
                contextlib.redirect_stdout(output):
            code = self.smoke.main(['--socket', '/memory-peer', '--db', str(self.db)])
        self.assertEqual(code, 1)
        self.assertIn('FAIL socket/ping', output.getvalue())
        self.assertIn('PASS sqlite/integrity_check', output.getvalue())
        self.assertNotIn('private fixture content', output.getvalue())


if __name__ == '__main__':
    unittest.main()
