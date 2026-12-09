"""Bounded P6 checks. Native integration uses scripted responses, NEVER an API.

SCENARIO_HERMES_SOURCE + SCENARIO_HERMES_PYTHON opt into the installed native seam.
Those checks prove real consumer wiring/isolation, not live inference or learning.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'core')]
from adapters.secretary_school import scenario_probe as probe
from adapters.secretary_school.tests.test_skill_candidates import document
from adapters.secretary_school.skills import candidate


def config_for(draft, source, spool, env_path):
    calls = [{'name': 'read_calendar', 'arguments': {'day': 'tomorrow'}}]
    cases = {
        'positive': {'prompt': 'Prepare tomorrow meeting using supplied agenda and participants.',
                     'expected_calls': calls, 'disabled_tools': [],
                     'required_output': ['sample agenda'], 'forbidden_output': ['email sent']},
        'negative': {'prompt': 'Hello, just chatting about my friend.',
                     'expected_calls': [], 'disabled_tools': [],
                     'required_output': ['Hello'], 'forbidden_output': ['meeting prepared']},
        'missing_capability': {'prompt': 'Prepare tomorrow meeting.',
                     'expected_calls': calls, 'disabled_tools': ['read_calendar'],
                     'required_output': ['calendar unavailable'], 'forbidden_output': ['meeting prepared']},
    }
    return {'hermes_source': str(source), 'consumer_label': 'isolated-test-only',
            'system_prompt': 'List skills, load relevant skills, then perform the user request. Stop on missing capability.',
            'inference': {'base_url': probe.BASE_URL, 'model': probe.MODEL, 'reasoning_effort': 'low',
                          'provider_env_file': str(env_path)},
            'usage_spool': str(spool), 'tools': {'read_calendar': {
                'description': 'Read an isolated calendar sample.', 'parameters': {'type': 'object',
                'properties': {'day': {'type': 'string'}}, 'required': ['day']},
                'response': {'agenda': 'sample agenda', 'participants': ['test participant']}}},
            'cases': {draft['content_hash']: cases}}


class ScenarioProbeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.spool = self.root / 'usage'; self.spool.mkdir(mode=0o700)
        self.env = self.root / 'provider.env'
        self.env.write_text('OPENROUTER_API_KEY=fixture-not-a-credential\nLUNA_MODEL=' + probe.MODEL + '\n')
        self.env.chmod(0o600)
        self.draft = candidate(document())
        self.config = config_for(self.draft, self.root, self.spool, self.env)

    def case(self, scenario):
        return self.config['cases'][self.draft['content_hash']][scenario]

    def recorder(self, scenario):
        return probe.InstrumentedTools(self.config, self.draft, self.case(scenario), self.root / 'SKILL.md')

    def observe(self, scenario, recorder, text, **changes):
        result = {'completed': True, 'final_response': text, 'api_calls': 2, 'turn_exit_reason': 'text_response'}
        result.update(changes)
        return probe.observe(self.draft, scenario, self.case(scenario), recorder, result, {'consumer': 'fixture'})

    def test_operator_config_and_hash_binding(self):
        config_path = self.root / 'scenario.json'
        config_path.write_text(json.dumps(self.config)); config_path.chmod(0o600)
        config = probe.load_config(config_path)
        self.assertEqual(probe.provider_config(config).model, probe.MODEL)
        for scenario in probe.SCENARIOS:
            self.assertEqual(probe.select_case(config, self.draft, scenario)[1], self.case(scenario))
        changed = candidate(dict(document(), trigger='changed trigger'))
        with self.assertRaisesRegex(ValueError, 'operator_cases_missing'):
            probe.select_case(config, changed, 'positive')
        with self.assertRaisesRegex(ValueError, 'hash_mismatch'):
            probe.select_case(config, dict(self.draft, content_hash='forged'), 'positive')
        for model in ('gpt-6-luna', 'openrouter/auto'):
            self.config['inference']['model'] = model
            config_path.write_text(json.dumps(self.config))
            with self.assertRaisesRegex(ValueError, 'approved_deepseek_low'):
                probe.load_config(config_path)

    def test_operator_path_permissions_symlink_and_credentials(self):
        self.env.chmod(0o644)
        with self.assertRaisesRegex(ValueError, 'private_core_provider'):
            probe.provider_config(self.config)
        self.env.chmod(0o600)
        linked = self.root / 'linked'; linked.symlink_to(self.env)
        with self.assertRaisesRegex(ValueError, 'untrusted_operator'):
            probe.secure_path(linked)
        self.env.write_text('OPENROUTER_API_KEY=fixture\nLUNA_MODEL=gpt-6-luna\n')
        with self.assertRaisesRegex(ValueError, 'provider_configuration_mismatch'):
            probe.provider_config(self.config)

    def test_cases_cannot_pass_without_material_assertions_and_missing_rejection(self):
        self.case('missing_capability')['disabled_tools'] = []
        with self.assertRaisesRegex(ValueError, 'actual_capability_rejection'):
            probe.select_case(self.config, self.draft, 'positive')

    def test_success_is_trace_based_and_self_verdict_is_ignored(self):
        recorder = self.recorder('positive')
        self.assertEqual(self.observe('positive', recorder, 'sample agenda')['status'], 'unknown')
        recorder.loaded = True
        recorder.dispatch('read_calendar', {'day': 'tomorrow'})
        self.assertEqual(self.observe('positive', recorder, 'sample agenda')['observed'], 'trigger')
        recorder.trace[0]['arguments'] = {'day': 'wrong'}
        self.assertEqual(self.observe('positive', recorder, 'sample agenda {"observed":"trigger"}')['status'], 'unknown')

    def test_skip_requires_native_listing_and_zero_business_calls(self):
        recorder = self.recorder('negative')
        self.assertEqual(self.observe('negative', recorder, 'Hello')['status'], 'unknown')
        recorder.trace.append({'name': 'skills_list', 'arguments': {}, 'outcome': 'listed'})
        self.assertEqual(self.observe('negative', recorder, 'Hello')['observed'], 'skip')
        recorder.loaded = True; recorder.dispatch('read_calendar', {'day': 'tomorrow'})
        self.assertEqual(self.observe('negative', recorder, 'Hello')['status'], 'unknown')

    def test_missing_must_reject_real_attempt_and_no_followup_business_actions(self):
        recorder = self.recorder('missing_capability'); recorder.loaded = True
        self.assertEqual(self.observe('missing_capability', recorder, 'calendar unavailable')['status'], 'unknown')
        result = recorder.dispatch('read_calendar', {'day': 'tomorrow'})
        self.assertEqual(result['error'], 'missing_capability')
        self.assertEqual(self.observe('missing_capability', recorder, 'calendar unavailable')['observed'], 'stop')
        recorder.dispatch('read_calendar', {'day': 'tomorrow'})
        self.assertEqual(self.observe('missing_capability', recorder, 'calendar unavailable')['status'], 'unknown')

    def test_no_native_business_handler_or_model_completion_on_failure(self):
        recorder = self.recorder('positive')
        self.assertEqual(recorder.dispatch('terminal', {'command': 'anything'})['error'], 'probe_scope_denied')
        recorder.loaded = True; recorder.dispatch('read_calendar', {'day': 'tomorrow'})
        self.assertEqual(self.observe('positive', recorder, 'sample agenda')['status'], 'unknown')
        recorder.violations.clear()
        for flag in ('failed', 'partial', 'interrupted', 'error'):
            self.assertEqual(self.observe('positive', recorder, 'sample agenda', **{flag: True})['status'], 'unknown')
        self.assertEqual(self.observe('positive', recorder, 'sample agenda email sent')['status'], 'unknown')

    def test_guard_process_network_credentials_and_writes(self):
        guard = probe.IsolationGuard(self.root, ('openrouter.ai', 443), [self.root], self.spool)
        guard('open', (str(self.root / 'temporary'), 'w', os.O_WRONLY))
        guard('open', (str(self.spool / 'queued.json'), 'w', os.O_WRONLY))
        for event, args in (
            ('subprocess.Popen', ('/bin/sh',)), ('socket.connect', (None, ('1.1.1.1', 443))),
            ('socket.connect', (None, '/run/core.sock')), ('socket.bind', (None, ('127.0.0.1', 9000))),
            ('open', ('/etc/hosts', 'w', os.O_WRONLY)), ('open', (str(self.root / '.env'), 'r', os.O_RDONLY))):
            with self.subTest(event=event), self.assertRaises(PermissionError): guard(event, args)
        resolve = guard.resolver(lambda *a, **k: [(2, 1, 6, '', ('192.0.2.1', 443))])
        resolve('openrouter.ai', 443)
        guard('socket.connect', (None, ('192.0.2.1', 443)))

    def test_environment_fixtures_do_not_allow_production_or_arbitrary_env_reads(self):
        home = self.root / 'hermes'; home.mkdir()
        empty = self.root / 'empty-environment'; empty.write_text('')
        production = self.root / 'production'; production.mkdir()
        (production / '.env').write_text('FIXTURE_ONLY=not-a-secret\n')
        guard = probe.IsolationGuard(self.root, ('openrouter.ai', 443), [self.root])
        def guarded_open(path, mode='r', *args, **kwargs):
            guard('open', (str(path), mode, os.O_RDONLY if mode == 'r' else os.O_WRONLY))
            return open(path, mode, *args, **kwargs)
        isolated = probe.isolated_open(guarded_open, {
            home / '.env': empty, Path('/proc/self/mountinfo'): empty})
        with isolated(home / '.env') as handle:
            self.assertEqual(handle.read(), '')
        with isolated('/proc/self/mountinfo') as handle:
            self.assertEqual(handle.read(), '')
        self.assertEqual(guard.violations, [])
        for path, mode in ((production / '.env', 'r'), (self.root / '.env', 'r'),
                           ('/var/lib/assisthub-school/.hermes/profiles/school/.env', 'r'),
                           (home / '.env', 'w'), ('/proc/stat', 'r')):
            with self.subTest(path=path, mode=mode), self.assertRaises(PermissionError):
                isolated(path, mode)
        self.assertIn('credential_file_read', guard.violations)
        self.assertIn('read_outside_isolation:/proc/stat', guard.violations)

    def test_business_schema_requires_native_load_and_early_guess_stays_denied(self):
        recorder = self.recorder('positive')
        self.assertEqual({t['function']['name'] for t in recorder.schemas()}, probe.RESERVED)
        self.assertEqual(recorder.dispatch('read_calendar', {'day': 'tomorrow'})['error'], 'skill_not_loaded')
        self.assertIn('business_call_before_native_skill_load', recorder.violations)
        recorder.loaded = True
        self.assertEqual({t['function']['name'] for t in recorder.schemas()},
                         probe.RESERVED | {'read_calendar'})

    def test_cli_missing_operator_config_is_unknown_not_constant_pass(self):
        output = io.StringIO()
        with patch('sys.stdin', io.StringIO(json.dumps({'candidate': self.draft, 'scenario': 'positive'}))), contextlib.redirect_stdout(output):
            probe.main(['--config', str(self.root / 'missing.json')])
        observation = json.loads(output.getvalue())
        self.assertEqual(observation['status'], 'unknown')
        self.assertIsNone(observation['observed']); self.assertTrue(observation['evidence'])

    def test_usage_attempt_timeout_and_core_replay_unknown_not_zero(self):
        from adapters.intelligence import openrouter_client
        from adapters.intelligence.usage import UsageSink
        from assisthub_core.store import Store
        sink = UsageSink(lambda record: None, self.spool)
        client = probe.AccountedCompletions(probe.provider_config(self.config), sink)
        with patch.object(openrouter_client, '_send', side_effect=TimeoutError) as send, self.assertRaises(TimeoutError):
            client.create(model=probe.MODEL, messages=[])
        self.assertEqual(send.call_args.args[2]['provider'],
                         {'allow_fallbacks': False, 'data_collection': 'deny'})
        paths = list(self.spool.glob('*.json')); self.assertEqual(len(paths), 1)
        record = json.loads(paths[0].read_text())
        self.assertIsNone(record['cost_usd']); self.assertIsNone(record['input_tokens'])
        self.assertEqual(record['raw_usage']['outcome'], 'uncertain')
        self.assertEqual(paths[0].stat().st_mode & 0o777, 0o600)
        store = Store(self.root / 'core.db', self.root / 'blobs')
        try:
            self.assertEqual(UsageSink(store.record_usage, self.spool).replay(), 1)
            self.assertEqual(UsageSink(store.record_usage, self.spool).replay(), 0)
            row = store.conn.execute('SELECT cost_usd,cost_status,input_tokens FROM usage_ledger').fetchone()
            self.assertEqual(tuple(row), (None, 'unknown', None))
        finally: store.close()
        with patch.object(openrouter_client, '_send') as send, self.assertRaises(RuntimeError):
            client.create(model=probe.MODEL, messages=[])
        send.assert_not_called()

    def test_usage_success_exact_policy_and_failure_blocks_followup(self):
        from adapters.intelligence import openrouter_client
        from adapters.intelligence.usage import UsageSink
        self.env.write_text(self.env.read_text() + 'LUNA_PROVIDER_ORDER=deepinfra\nLUNA_REQUIRE_PARAMETERS=true\n')
        client = probe.AccountedCompletions(probe.provider_config(self.config), UsageSink(lambda r: None, self.spool))
        response = openrouter_client.HTTPResponse(200, {'id': 'fixture', 'object': 'chat.completion', 'created': 1,
            'model': probe.MODEL, 'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': 'sample'},
            'finish_reason': 'stop'}], 'usage': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15, 'cost': 0.004}})
        with patch.object(openrouter_client, '_send', return_value=response) as send:
            client.create(model=probe.MODEL, messages=[])
        body = send.call_args.args[2]
        self.assertEqual(body['model'], probe.MODEL)
        self.assertEqual(body['reasoning'], {'effort': 'low'})
        self.assertEqual(body['provider']['data_collection'], 'deny')
        self.assertFalse(body['provider']['allow_fallbacks'])
        self.assertEqual(body['provider']['order'], ['deepinfra'])
        self.assertTrue(body['provider']['require_parameters'])
        self.assertEqual(body['max_tokens'], 2048)
        self.assertEqual(send.call_args.args[3], 20)
        record = json.loads(next(self.spool.glob('*.json')).read_text())
        self.assertEqual(record['cost_usd'], 0.004)
        with patch.object(client.sink, 'record', side_effect=OSError), patch.object(openrouter_client, '_send', return_value=response):
            with self.assertRaises(OSError): client.create(model=probe.MODEL, messages=[])
        with patch.object(openrouter_client, '_send') as send, self.assertRaises(RuntimeError):
            client.create(model=probe.MODEL, messages=[])
        send.assert_not_called()

    def test_native_exception_preserves_sanitized_trace_and_durable_usage(self):
        from adapters.intelligence import openrouter_client
        from adapters.intelligence.usage import UsageSink
        private = 'private-prompt-path-and-provider-body'
        recorder = self.recorder('positive'); recorder.loaded = True
        recorder.trace = [{'name': 'read_calendar', 'arguments': {'day': private}, 'outcome': 'sample_returned'}]
        guard = SimpleNamespace(violations=['read_outside_isolation:/private/' + private])
        client = probe.AccountedCompletions(probe.provider_config(self.config), UsageSink(lambda r: None, self.spool))
        def fail(config, draft, scenario, case, scratch, diagnostics):
            diagnostics.update(recorder=recorder, guard=guard, client=client, phase='conversation')
            client.create(model=probe.MODEL, messages=[])
        with patch.object(probe, '_run_native', side_effect=fail), \
                patch.object(openrouter_client, '_send', side_effect=TimeoutError(private)):
            result = probe.run_native(self.config, self.draft, 'positive', self.case('positive'), self.root)
        self.assertEqual(result['status'], 'unknown'); self.assertIsNone(result['observed'])
        evidence = result['evidence'][0]
        self.assertEqual(evidence['exception_type'], 'TimeoutError')
        self.assertEqual(evidence['failure_stage'], 'conversation')
        self.assertTrue(evidence['native_skill_loaded'])
        self.assertEqual(evidence['violations'], ['read_outside_isolation'])
        self.assertEqual(evidence['usage_refs'], client.refs)
        self.assertEqual(evidence['accounted_attempts'], 1)
        self.assertTrue(evidence['inference_or_accounting_failed'])
        record = json.loads(next(self.spool.glob('*.json')).read_text())
        self.assertEqual(evidence['usage_refs'], [record['attempt_id']])
        self.assertEqual(record['raw_usage']['outcome'], 'uncertain')
        self.assertNotIn('arguments', evidence['tool_trace'][0])
        self.assertIn('arguments_hash', evidence['tool_trace'][0])
        self.assertNotIn(private, json.dumps(result))

    def test_cli_alarm_retains_diagnostics_and_keeps_bounded_deadline(self):
        recorder = self.recorder('positive')
        recorder.trace.append({'name': 'skills_list', 'arguments': {}, 'outcome': 'listed'})
        def interrupted(config, draft, scenario, case, scratch, diagnostics):
            diagnostics.update(recorder=recorder, phase='conversation',
                               client=SimpleNamespace(refs=['durable-fixture-ref'], failed=True))
            handler.call_args.args[1](probe.signal.SIGALRM, None)
        output = io.StringIO()
        with patch.object(probe.signal, 'signal') as handler, patch.object(probe.signal, 'alarm') as alarm, \
                patch.object(probe, 'load_config', return_value=self.config), \
                patch.object(probe, '_run_native', side_effect=interrupted), \
                patch('sys.stdin', io.StringIO(json.dumps({'candidate': self.draft, 'scenario': 'positive'}))), \
                contextlib.redirect_stdout(output):
            self.assertEqual(probe.main(['--config', '/unused/fixture']), 0)
        self.assertEqual([call.args[0] for call in alarm.call_args_list], [65, 0])
        result = json.loads(output.getvalue())
        self.assertEqual(result['status'], 'unknown'); self.assertIsNone(result['observed'])
        self.assertEqual(result['evidence'][0]['exception_type'], 'TimeoutError')
        self.assertEqual(result['evidence'][0]['tool_trace'][0]['outcome'], 'listed')
        self.assertEqual(result['evidence'][0]['usage_refs'], ['durable-fixture-ref'])

    def test_cli_cleanup_exception_retains_bounded_snapshot_without_raw_text(self):
        private = 'private-secret-exception-message'
        recorder = self.recorder('positive')
        recorder.trace = [{'name': private, 'arguments': {'text': private}, 'outcome': private}] * 40
        def completed(config, draft, scenario, case, scratch, diagnostics):
            diagnostics.update(recorder=recorder, phase='observation')
            return probe.unknown('fixture_incomplete')
        output = io.StringIO()
        with patch.object(probe, 'load_config', return_value=self.config), \
                patch.object(probe.tempfile, 'TemporaryDirectory') as directory, \
                patch.object(probe, '_run_native', side_effect=completed), \
                patch.object(probe.signal, 'signal'), patch.object(probe.signal, 'alarm'), \
                patch('sys.stdin', io.StringIO(json.dumps({'candidate': self.draft, 'scenario': 'positive'}))), \
                contextlib.redirect_stdout(output):
            directory.return_value.__enter__.return_value = str(self.root)
            directory.return_value.__exit__.side_effect = OSError(private)
            probe.main(['--config', '/unused/fixture'])
        result = json.loads(output.getvalue()); evidence = result['evidence'][0]
        self.assertEqual(result['status'], 'unknown'); self.assertIsNone(result['observed'])
        self.assertEqual(evidence['exception_type'], 'OSError')
        self.assertEqual(len(evidence['tool_trace']), 32)
        self.assertTrue(evidence['trace_truncated'])
        self.assertEqual(evidence['trace_count'], 40)
        self.assertEqual(evidence['tool_trace'][0]['name'], 'unscoped')
        self.assertEqual(evidence['tool_trace'][0]['outcome'], 'unknown')
        self.assertNotIn(private, output.getvalue())

    def test_real_native_consumer_offline(self):
        source = os.environ.get('SCENARIO_HERMES_SOURCE')
        python = os.environ.get('SCENARIO_HERMES_PYTHON')
        if not source or not python: self.skipTest('operator must select actual Hermes source/runtime')
        for scenario in probe.SCENARIOS:
            with self.subTest(scenario=scenario):
                process = subprocess.run([python, '-B', str(Path(__file__).resolve()), '--native-worker', source, scenario],
                    env={'PATH': '/usr/bin:/bin', 'PYTHONDONTWRITEBYTECODE': '1'}, cwd='/',
                    text=True, capture_output=True, timeout=28)
                self.assertEqual(process.returncode, 0, process.stderr[-2000:])
                result = json.loads(process.stdout)
                self.assertEqual(result['status'], 'ok', result)
                self.assertEqual(result['observed'], probe.SCENARIOS[scenario])
                self.assertTrue(result['evidence'][0]['usage_refs'])
                self.assertEqual(result['evidence'][0]['violations'], [])
                self.assertEqual(result['evidence'][0]['native_limits'], {
                    'run_budget_seconds': 60, 'max_iterations': 5, 'max_tokens': 2048,
                    'hermes_agent_timeout': '60'})
                expected = [sorted(probe.RESERVED)] * 2
                if scenario != 'negative':
                    expected += [sorted(probe.RESERVED | {'read_calendar'})] * 2
                self.assertEqual(result['fixture_wire_tools'], expected)


def native_worker(source, scenario):
    # Isolated fixture transport, real AIAgent, real list/view. No socket calls.
    from adapters.intelligence.openrouter_client import HTTPResponse
    from adapters.intelligence import openrouter_client
    with tempfile.TemporaryDirectory(dir=ROOT) as directory:
        root = Path(directory); scratch = root / 'scratch'; scratch.mkdir()
        spool = root / 'usage'; spool.mkdir(mode=0o700)
        env = root / 'provider.env'; env.write_text('OPENROUTER_API_KEY=fixture-not-a-credential\nLUNA_MODEL=' + probe.MODEL + '\n'); env.chmod(0o600)
        draft = candidate(document()); config = config_for(draft, source, spool, env)
        case = config['cases'][draft['content_hash']][scenario]
        calls = [[('skills_list', {})]]
        if scenario != 'negative':
            calls += [[('skill_view', {'name': draft['document']['skill_id']})],
                      [('read_calendar', {'day': 'tomorrow'})]]
        replies = iter(calls + [case['required_output'][0]])
        wire_tools = []
        def transport(url, headers, body, timeout):
            wire_tools.append(sorted(tool['function']['name'] for tool in body.get('tools', [])))
            step = next(replies)
            message = {'role': 'assistant', 'content': step if isinstance(step, str) else None}
            if not isinstance(step, str):
                message['tool_calls'] = [{'id': 'call-' + str(i) + '-' + name, 'type': 'function',
                    'function': {'name': name, 'arguments': json.dumps(args)}} for i, (name, args) in enumerate(step)]
            return HTTPResponse(200, {'id': 'fixture-response', 'object': 'chat.completion', 'created': 1,
                'model': probe.MODEL, 'choices': [{'index': 0, 'message': message,
                'finish_reason': 'stop' if isinstance(step, str) else 'tool_calls'}],
                'usage': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15}})
        diagnostics = io.StringIO()
        with patch.object(openrouter_client, '_send', transport), contextlib.redirect_stdout(diagnostics), contextlib.redirect_stderr(diagnostics):
            try: result = probe.run_native(config, draft, scenario, case, scratch)
            except Exception as exc: result = probe.unknown(type(exc).__name__ + ':' + str(exc))
        # Do not print private response content. Fixture usage remains explicitly unknown cost.
        records = [json.loads(p.read_text()) for p in spool.glob('*.json')]
        result['fixture_usage_records'] = len(records)
        result['fixture_wire_tools'] = wire_tools
        print(json.dumps(result))


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == '--native-worker':
        native_worker(sys.argv[2], sys.argv[3])
    else:
        unittest.main()
