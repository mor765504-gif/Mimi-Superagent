"""Deployment gate regression tests; synthetic Core responses, no live services."""
import contextlib
import copy
import io
import json
import unittest
from unittest.mock import Mock, patch

from adapters.moodle_gateway.deployment import main, verify_core


class VerifyCoreTests(unittest.TestCase):
    def setUp(self):
        self.config = {'core': {'socket': 'synthetic'}}
        self.search = {'status': 'ok', 'error': None, 'coverage_gaps': [],
                       'data': {'catalog': [{'private': 'SYNTHETIC_PRIVATE_CONTENT'}]}}
        self.health = {'status': 'ok', 'error': None, 'data': {'sources': {
            'moodle': {'components': [{'component_id': 'moodle-full-sync',
                                     'color': 'green', 'freshness_s': 99}]}}}}
        self.client = Mock()
        self.client.ping.return_value = {'schema_version': 18}
        self.tools = {'result': {'tools': [{'name': name} for name in (
            'search_moodle', 'read_moodle', 'get_moodle_assignment_bundle',
            'get_moodle_changes')]}}
        self.list_tools = Mock(return_value=self.tools)
        self.out, self.err = io.StringIO(), io.StringIO()
        for cm in (patch('assisthub_core.core_protocol.CoreClient', return_value=self.client),
                   patch('assisthub_core.tools.mcp_server.handle_message', self.list_tools),
                   contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.err)):
            self.enterContext(cm)

    def check(self):
        self.client.tool.side_effect = [self.search, self.health]
        verify_core(self.config, query='Synthetic')

    def cli(self):
        # Runtime configuration is synthetic and never read from disk.
        with patch('adapters.moodle_gateway.deployment.Path.read_text',
                   return_value=json.dumps(self.config)):
            return main(['verify_core', 'synthetic-config', 'Synthetic'])

    def assert_failed(self, stage='live_search'):
        with self.assertRaisesRegex(ValueError, '^' + stage + '$'):
            self.check()
        self.assertEqual(self.out.getvalue(), '')

    def test_ok_passes_with_exact_summary_and_current_query(self):
        self.check()
        self.assertEqual(self.out.getvalue(), 'status=ok count=1 gaps=0\n')
        self.assertEqual(self.err.getvalue(), '')
        self.assertEqual(self.client.tool.call_args_list[0].args,
                         ('search_moodle', {'query': 'Synthetic', 'freshness': 'current'}))

    def test_unknown_unchecked_and_handoff_pass_with_exact_summary(self):
        self.search.update(status='unknown', coverage_gaps=[
            'module:41:73:not_checked', 'cm:41:74:section_not_listed:not_checked',
            'module:41:75:external_handoff'])
        self.search['data']['catalog'] *= 119
        self.check()
        self.assertEqual(self.out.getvalue(), 'status=unknown count=119 gaps=3\n')
        self.assertEqual(self.err.getvalue(), '')

    def test_external_url_gap_keeps_handoff_semantics_without_printing_url(self):
        self.search.update(status='unknown', coverage_gaps=[
            'https://external.example.test/synthetic:external_handoff'])
        self.check()
        self.assertEqual(self.out.getvalue(), 'status=unknown count=1 gaps=1\n')
        self.assertEqual(self.err.getvalue(), '')

    def test_unknown_auth_gap_fails(self):
        self.search.update(status='unknown', coverage_gaps=['module:41:auth_failed'])
        self.assert_failed()
        self.assertEqual(self.client.tool.call_count, 1)

    def test_auth_session_transport_gaps_cannot_hide_behind_allowed_suffix(self):
        for code in ('login_required', 'session_expired', 'auth_scope', 'transport_failed',
                     'network_error', 'connection_failed', 'permission_denied', 'denied',
                     'forbidden', 'unauthorized', 'invalidsesskey', 'timeout', 'AUTH_FAILED'):
            for suffix in ('not_checked', 'external_handoff'):
                with self.subTest(code=code, suffix=suffix):
                    self.search.update(status='unknown', coverage_gaps=[
                        'module:41:' + code + ':' + suffix])
                    self.assert_failed()

    def test_other_gap_codes_fail_closed(self):
        for code in ('login_required', 'session_expired', 'auth_failed', 'transport_failed',
                     'inaccessible', 'budget_exceeded', 'parse_failed', 'invented_unchecked',
                     'invented_handoff', 'not_checked_extra', 'fetched', 'explicitly_absent'):
            with self.subTest(code=code):
                self.search.update(status='unknown', coverage_gaps=['module:41:' + code])
                self.assert_failed()

    def test_existing_transport_errors_cannot_hide_behind_unchecked_status(self):
        for code in ('http_unauthorized', 'http_forbidden', 'request_timeout',
                     'server_failure', 'http_failure', 'account_mismatch',
                     'identity_unresolved', 'rate_limited', 'retry_budget_exceeded'):
            with self.subTest(code=code):
                self.search.update(status='unknown', coverage_gaps=[
                    'catalog:' + code + ':not_checked'])
                self.assert_failed()

    def test_ok_does_not_bypass_gap_checks(self):
        self.search['coverage_gaps'] = ['module:41:login_required']
        self.assert_failed()

    def test_empty_catalog_fails(self):
        self.search['data']['catalog'] = []
        self.assert_failed()

    def test_error_fails_even_with_catalog(self):
        self.search['error'] = {'code': 'auth_failed', 'message': 'SYNTHETIC_PRIVATE_CONTENT'}
        self.assert_failed()

    def test_other_statuses_fail(self):
        for status in ('empty', 'unavailable', 'partial', 'running', 'unknown-private'):
            with self.subTest(status=status):
                self.search['status'] = status
                self.assert_failed()

    def test_malformed_search_fails_at_live_search(self):
        original = copy.deepcopy(self.search)
        for field in ('status', 'error', 'data', 'coverage_gaps'):
            with self.subTest(missing=field):
                self.search = copy.deepcopy(original)
                del self.search[field]
                self.assert_failed()
        self.search = original
        for catalog in (None, 'private', {'private': 'content'}):
            with self.subTest(catalog=catalog):
                self.search['data']['catalog'] = catalog
                self.assert_failed()

    def test_malformed_gaps_fail_at_live_search(self):
        for gaps in (None, 'not_checked', [None], [{}], [1]):
            with self.subTest(gaps=gaps):
                self.search['coverage_gaps'] = gaps
                self.assert_failed()

    def test_bad_schema_stage(self):
        self.client.ping.return_value = {'schema_version': 17}
        self.assert_failed('schema')
        self.list_tools.assert_not_called()
        self.client.tool.assert_not_called()

    def test_missing_tools_stage(self):
        self.tools['result']['tools'].pop()
        self.assert_failed('tools')
        self.client.tool.assert_not_called()

    def test_unhealthy_sync_stage(self):
        component = self.health['data']['sources']['moodle']['components'][0]
        original = copy.deepcopy(component)
        for change in ({'color': 'red'}, {'freshness_s': None}, {'freshness_s': -1},
                       {'freshness_s': 1201}, {'component_id': 'other'}):
            with self.subTest(change=change):
                component.update(original)
                component.update(change)
                self.assert_failed('collector_sync_health')

    def test_cli_reports_each_fixed_stage_without_private_diagnostics(self):
        for stage in ('schema', 'tools', 'live_search', 'collector_sync_health'):
            with self.subTest(stage=stage):
                self.out.seek(0); self.out.truncate()
                self.err.seek(0); self.err.truncate()
                self.client.ping.side_effect = None
                self.list_tools.side_effect = None
                self.client.tool.side_effect = [self.search, self.health]
                failure = RuntimeError('SYNTHETIC_PRIVATE_CONTENT')
                if stage == 'schema':
                    self.client.ping.side_effect = failure
                elif stage == 'tools':
                    self.list_tools.side_effect = failure
                elif stage == 'live_search':
                    self.client.tool.side_effect = failure
                else:
                    self.client.tool.side_effect = [self.search, failure]
                self.assertEqual(self.cli(), 1)
                self.assertEqual(self.out.getvalue(), '')
                self.assertEqual(self.err.getvalue(),
                                 'Moodle wiring check failed: ' + stage + '\n')

    def test_cli_predicate_failure_has_live_search_stage(self):
        self.search['data']['catalog'] = []
        self.client.tool.side_effect = [self.search, self.health]
        self.assertEqual(self.cli(), 1)
        self.assertEqual(self.out.getvalue(), '')
        self.assertEqual(self.err.getvalue(), 'Moodle wiring check failed: live_search\n')

    def test_cli_malformed_config_has_schema_stage(self):
        with patch('adapters.moodle_gateway.deployment.Path.read_text', return_value='{'):
            self.assertEqual(main(['verify_core', 'synthetic-config', 'Synthetic']), 1)
        self.assertEqual(self.out.getvalue(), '')
        self.assertEqual(self.err.getvalue(), 'Moodle wiring check failed: schema\n')

    def test_cli_success_only_prints_summary(self):
        self.client.tool.side_effect = [self.search, self.health]
        self.assertEqual(self.cli(), 0)
        self.assertEqual(self.out.getvalue(), 'status=ok count=1 gaps=0\n')
        self.assertEqual(self.err.getvalue(), '')
