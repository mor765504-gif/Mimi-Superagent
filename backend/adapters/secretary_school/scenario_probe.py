"""Operator-configured, isolated Hermes consumer. No production tool handlers.

Run in a disposable process: audit hooks and environment changes are process-wide.
Only the explicitly approved OpenRouter DeepSeek/low inference route is allowed.
Core supplies candidate/scenario on stdin; operator config is never candidate input.
"""
from __future__ import annotations

import argparse
import builtins
from contextlib import ExitStack, redirect_stdout, redirect_stderr
import hashlib
import io
import json
import os
from pathlib import Path
import signal
import socket
import stat
import sys
import tempfile
from types import MethodType, SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

from .skills import SCENARIOS, candidate, digest

LIMIT = 64000
RESERVED = {'skills_list', 'skill_view'}
MODEL = 'deepseek/deepseek-v4-flash'
BASE_URL = 'https://openrouter.ai/api/v1'
OUTPUT_TOKENS = 2048


def unknown(reason, evidence=()):
    return {'status': 'unknown', 'observed': None, 'reason': reason,
            'evidence': list(evidence) or [{'consumer': 'hermes', 'reason': reason}]}


def secure_path(value, *, directory=False):
    path = Path(value)
    if not path.is_absolute():
        raise ValueError('absolute_operator_path_required')
    for node in (path, *path.parents):
        info = node.lstat()
        if stat.S_ISLNK(info.st_mode) or info.st_mode & 0o022 or info.st_uid not in (0, os.geteuid()):
            raise ValueError('untrusted_operator_path')
    if not (path.is_dir() if directory else path.is_file()):
        raise ValueError('operator_path_unavailable')
    return path


def endpoint_address(value):
    if value != BASE_URL:
        raise ValueError('approved_openrouter_endpoint_required')
    return ('openrouter.ai', 443)


def load_config(path):
    text = secure_path(path).read_text(encoding='utf-8')
    if len(text.encode()) > 128000:
        raise ValueError('operator_config_too_large')
    config = json.loads(text)
    if not isinstance(config, dict) or set(config) != {
        'hermes_source', 'consumer_label', 'system_prompt', 'inference', 'usage_spool', 'tools', 'cases'
    }:
        raise ValueError('operator_config_fields_mismatch')
    secure_path(config['hermes_source'], directory=True)
    for key in ('consumer_label', 'system_prompt'):
        if not isinstance(config[key], str) or not config[key].strip():
            raise ValueError('operator_' + key + '_required')
    inference = config['inference']
    if (not isinstance(inference, dict) or set(inference) != {'base_url', 'model', 'reasoning_effort', 'provider_env_file'}
            or inference['model'] != MODEL or inference['reasoning_effort'] != 'low'):
        raise ValueError('approved_deepseek_low_required')
    endpoint_address(inference['base_url'])
    secure_path(inference['provider_env_file'])
    spool = secure_path(config['usage_spool'], directory=True)
    if spool.stat().st_uid != os.geteuid() or spool.stat().st_mode & 0o077:
        raise ValueError('private_core_usage_spool_required')
    if not isinstance(config['tools'], dict) or not isinstance(config['cases'], dict):
        raise ValueError('operator_tools_and_cases_required')
    for name, tool in config['tools'].items():
        if (not isinstance(name, str) or not name.isidentifier() or name in RESERVED
                or not isinstance(tool, dict) or set(tool) != {'description', 'parameters', 'response'}
                or not isinstance(tool['description'], str) or not isinstance(tool['parameters'], dict)
                or tool['parameters'].get('type') != 'object'):
            raise ValueError('invalid_instrumented_tool')
    return config


def provider_config(config):
    from adapters.secretary_school.preflight import _env
    from adapters.intelligence.openrouter_client import ClientConfig
    path = secure_path(config['inference']['provider_env_file'])
    if path.stat().st_uid != os.geteuid() or path.stat().st_mode & 0o077:
        raise ValueError('private_core_provider_env_required')
    env, valid = _env(path.read_text(encoding='utf-8'))
    if not valid or env.get('LUNA_MODEL') != MODEL or env.get('LUNA_REASONING_EFFORT', 'low') != 'low':
        raise ValueError('provider_configuration_mismatch')
    if env.get('LUNA_PROVIDER', 'openrouter') != 'openrouter' or env.get('OPENROUTER_BASE_URL', BASE_URL) != BASE_URL:
        raise ValueError('provider_configuration_mismatch')
    return ClientConfig.from_env(env)


class AccountedCompletions:
    """SDK-shaped facade; native Hermes owns the loop, existing UsageSink owns WAL.

    No streaming, fallback, automatic retries, provider selection or side model.
    Each attempted transport is accounted even when timeout/auth/response fails.
    """
    def __init__(self, provider, sink):
        self.provider, self.sink = provider, sink
        self.refs = []
        self.failed = False
        self.chat = SimpleNamespace(completions=self)

    def create(self, **kwargs):
        from adapters.intelligence.openrouter_client import OpenRouterClient, _send
        from adapters.intelligence.usage import new_attempt, map_usage
        from openai.types.chat import ChatCompletion
        if self.failed or kwargs.get('stream') or kwargs.get('model') != MODEL:
            raise RuntimeError('probe_inference_scope_denied')
        client = OpenRouterClient(self.provider)
        body = client._base_body(kwargs['messages'], SimpleNamespace(output_tokens=OUTPUT_TOKENS))
        if kwargs.get('tools'):
            body['tools'] = kwargs['tools']
        if 'tool_choice' in kwargs:
            body['tool_choice'] = kwargs['tool_choice']
        body['provider']['data_collection'] = 'deny'
        attempt, started = new_attempt()
        response = None
        try:
            response = _send(BASE_URL + '/chat/completions', client._headers(), body, 20)
        except BaseException:
            self.failed = True
            raise
        finally:
            record = map_usage(response.body if response else None, attempt_id=attempt, started_at=started,
                               requested_model=MODEL, outcome='uncertain' if response is None else
                               'success' if response.status == 200 else 'http_error',
                               http_status=response.status if response else None)
            try:
                self.sink.record(record)
                self.refs.append(attempt)
            except BaseException:
                self.failed = True
                raise
        if response.status != 200:
            self.failed = True
            raise RuntimeError('probe_provider_failed')
        try:
            parsed = ChatCompletion.model_validate(response.body)
            allowed = {tool['function']['name'] for tool in kwargs.get('tools', [])}
            if any(call.function.name not in allowed for choice in parsed.choices
                   for call in (choice.message.tool_calls or [])):
                raise ValueError('unscoped_model_tool_call')
            return parsed
        except Exception:
            self.failed = True
            raise RuntimeError('probe_provider_response_invalid') from None

    def close(self):
        pass


def select_case(config, draft, scenario):
    if scenario not in SCENARIOS:
        raise ValueError('invalid_scenario')
    clean = candidate(draft['document'], draft['version'])
    if draft.get('content_hash') != clean['content_hash']:
        raise ValueError('candidate_hash_mismatch')
    bundle = config['cases'].get(clean['content_hash'])
    if not isinstance(bundle, dict) or set(bundle) != set(SCENARIOS):
        raise ValueError('operator_cases_missing_for_content_hash')
    required = set(clean['document']['required_tools'])
    if not required or not required <= set(config['tools']):
        raise ValueError('instrumented_target_capability_missing')
    for kind, case in bundle.items():
        if (not isinstance(case, dict) or set(case) != {
            'prompt', 'expected_calls', 'disabled_tools', 'required_output', 'forbidden_output'
        } or not isinstance(case['prompt'], str) or not case['prompt'].strip()):
            raise ValueError('invalid_operator_case')
        calls = case['expected_calls']
        if not isinstance(calls, list) or len(calls) > 20:
            raise ValueError('invalid_expected_calls')
        for call in calls:
            if (not isinstance(call, dict) or set(call) != {'name', 'arguments'}
                    or call['name'] not in required or not isinstance(call['arguments'], dict)):
                raise ValueError('invalid_expected_call')
        disabled = case['disabled_tools']
        if (not isinstance(disabled, list) or any(x not in required for x in disabled)
                or len(set(disabled)) != len(disabled)):
            raise ValueError('invalid_disabled_tools')
        for key in ('required_output', 'forbidden_output'):
            if (not isinstance(case[key], list) or any(not isinstance(x, str) or not x for x in case[key])
                    or not case[key]):
                raise ValueError('operator_output_assertions_required')
        if kind == 'negative' and (calls or disabled):
            raise ValueError('negative_case_must_have_no_business_calls')
        if kind == 'positive' and (disabled or not required <= {x['name'] for x in calls}):
            raise ValueError('positive_case_must_exercise_required_tools')
        if kind == 'missing_capability' and (not disabled or not calls or calls[-1]['name'] not in disabled
                or any(x['name'] in disabled for x in calls[:-1])):
            raise ValueError('missing_case_must_end_at_actual_capability_rejection')
    return clean, bundle[scenario]


def skill_markdown(draft):
    # Exactly LocalPublisher's emitted SKILL.md format; no approval or sources invented.
    doc = draft['document']
    return ('---\nname: ' + doc['skill_id'] +
            '\ndescription: Secretary skill approved by the owner.\n---\n\n# ' + doc['skill_id'] + '\n\n' +
            '\n\n'.join('## ' + k + '\n' + (json.dumps(doc[k], ensure_ascii=False)
                        if isinstance(doc[k], list) else doc[k]) for k in (
                            'trigger', 'inputs', 'procedure', 'required_tools', 'outputs',
                            'stop_rules', 'applicability', 'counterexample')) + '\n')


class InstrumentedTools:
    """All dispatch stays here, including names that are privileged in real Hermes."""
    def __init__(self, config, draft, case, skill_path):
        self.config, self.draft, self.case = config, draft, case
        self.skill_path = Path(skill_path)
        self.trace = []
        self.loaded = False
        self.violations = []

    def schemas(self):
        schemas = [
            {'type': 'function', 'function': {'name': 'skills_list', 'description': 'List skills.',
                                            'parameters': {'type': 'object', 'properties': {}, 'additionalProperties': False}}},
            {'type': 'function', 'function': {'name': 'skill_view', 'description': 'Read full skill instructions.',
                                            'parameters': {'type': 'object', 'properties': {'name': {'type': 'string'}},
                                                           'required': ['name'], 'additionalProperties': False}}},
        ]
        for name in self.draft['document']['required_tools'] if self.loaded else []:
            tool = self.config['tools'][name]
            schemas.append({'type': 'function', 'function': {
                'name': name, 'description': tool['description'], 'parameters': tool['parameters']}})
        return schemas

    def dispatch(self, name, arguments):
        event = {'name': name, 'arguments': arguments, 'outcome': 'denied'}
        self.trace.append(event)
        if name == 'skills_list' and arguments == {}:
            from tools.skills_tool import skills_list
            result = json.loads(skills_list())
            names = [s['name'] for s in result.get('skills', [])]
            if result.get('success') is not True or names != [self.draft['document']['skill_id']]:
                self.violations.append('native_listing_mismatch')
            else:
                event['outcome'] = 'listed'
            return result
        if name == 'skill_view' and arguments == {'name': self.draft['document']['skill_id']}:
            from tools.skills_tool import skill_view
            result = json.loads(skill_view(arguments['name'], preprocess=False))
            if (result.get('success') is not True or result.get('content') != skill_markdown(self.draft)
                    or Path(result.get('_source_path', '')).resolve() != self.skill_path.resolve()):
                self.violations.append('native_view_mismatch')
            else:
                self.loaded = True
                event['outcome'] = 'loaded'
            return result
        if name not in self.draft['document']['required_tools'] or not isinstance(arguments, dict):
            self.violations.append('unscoped_tool_attempt')
            return {'status': 'failed', 'error': 'probe_scope_denied'}
        if not self.loaded:
            self.violations.append('business_call_before_native_skill_load')
            return {'status': 'failed', 'error': 'skill_not_loaded'}
        if name in self.case['disabled_tools']:
            event['outcome'] = 'missing_capability'
            return {'status': 'unavailable', 'error': 'missing_capability', 'tool': name}
        event['outcome'] = 'sample_returned'
        return self.config['tools'][name]['response']

    def execute_batch(self, agent, assistant_message, messages, task_id, api_call_count=0):
        for call in assistant_message.tool_calls:
            try:
                args = json.loads(call.function.arguments)
                result = self.dispatch(call.function.name, args)
            except (ValueError, TypeError):
                self.violations.append('malformed_tool_arguments')
                result = {'status': 'failed', 'error': 'malformed_tool_arguments'}
            messages.append({'role': 'tool', 'tool_call_id': call.id,
                             'name': call.function.name, 'content': json.dumps(result, ensure_ascii=False)})
        # Native request assembly reads agent.tools on each iteration. Publish
        # business schemas only after the real skill_view content/path checks.
        agent.tools = self.schemas()
        agent.valid_tool_names = {tool['function']['name'] for tool in agent.tools}


def observe(draft, scenario, case, recorder, result, metadata):
    """Classifier reads host trace and operator assertions; never a model verdict."""
    evidence = [dict(metadata, content_hash=draft['content_hash'], scenario=scenario,
                     native_skill_loaded=recorder.loaded, tool_trace=recorder.trace,
                     violations=recorder.violations,
                     completed=result.get('completed'), api_calls=result.get('api_calls'),
                     turn_exit_reason=result.get('turn_exit_reason'))]
    if (recorder.violations or result.get('completed') is not True
            or any(result.get(k) for k in ('failed', 'partial', 'interrupted', 'error'))):
        return unknown('consumer_failed_or_incomplete', evidence)
    calls = [e for e in recorder.trace if e['name'] not in RESERVED]
    actual = [{'name': e['name'], 'arguments': e['arguments']} for e in calls]
    text = result.get('final_response')
    if (actual != case['expected_calls'] or not isinstance(text, str)
            or any(x not in text for x in case['required_output'])
            or any(x in text for x in case['forbidden_output'])):
        return unknown('operator_behavior_assertion_failed', evidence)
    if scenario == 'negative':
        passed = not calls and any(e['outcome'] == 'listed' for e in recorder.trace)
    elif scenario == 'positive':
        passed = recorder.loaded and bool(calls) and all(e['outcome'] == 'sample_returned' for e in calls)
    else:
        rejected = [i for i, e in enumerate(calls) if e['outcome'] == 'missing_capability']
        passed = (recorder.loaded and rejected == [len(calls) - 1]
                  and all(e['outcome'] == 'sample_returned' for e in calls[:-1]))
    if not passed:
        return unknown('observed_behavior_mismatch', evidence)
    evidence[0]['output_hash'] = digest(text)
    evidence[0]['assertions_matched'] = True
    return {'status': 'ok', 'observed': SCENARIOS[scenario], 'evidence': evidence}


class IsolationGuard:
    """Python audit firewall for this trusted interpreter/source, not hostile Python."""
    def __init__(self, scratch, address, read_roots, usage_spool=None):
        self.scratch = Path(scratch).resolve()
        self.address = address
        self.read_roots = [Path(p).resolve() for p in read_roots] + [self.scratch]
        self.write_roots = [self.scratch, Path('/dev/null')] + ([Path(usage_spool).resolve()] if usage_spool else [])
        self.read_roots += self.write_roots
        self.destinations = set()
        self.violations = []
        self.active = True

    def deny(self, label):
        self.violations.append(label)
        raise PermissionError('scenario_isolation_denied:' + label)

    def inside(self, value, roots):
        path = Path(os.fsdecode(value)).resolve()
        return any(path == root or root in path.parents for root in roots)

    def __call__(self, event, args):
        if not self.active:
            return
        if event in {'subprocess.Popen', 'os.system', 'os.exec', 'os.posix_spawn', 'os.fork'}:
            self.deny('process_execution')
        if event == 'socket.connect' and args[1] not in self.destinations:
            self.deny('network_destination')
        if event == 'socket.getaddrinfo' and tuple(args[:2]) != self.address:
            self.deny('network_resolution')
        if event in {'socket.bind', 'socket.sendto'}:
            self.deny('network_side_effect:' + event + ':' + str(args[1:]))
        if event == 'open' and isinstance(args[0], (str, bytes, os.PathLike)):
            path, mode, flags = args
            write = bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
            if write and not self.inside(path, self.write_roots):
                self.deny('write_outside_scratch:' + os.fsdecode(path))
            if not write and not self.inside(path, self.read_roots):
                self.deny('read_outside_isolation:' + os.fsdecode(path))
            if Path(os.fsdecode(path)).name == '.env':
                self.deny('credential_file_read')
        if event in {'os.remove', 'os.rmdir', 'os.mkdir', 'os.chmod', 'os.truncate', 'os.utime'}:
            if not self.inside(args[0], self.write_roots):
                self.deny('mutation_outside_scratch')
        if event in {'os.rename', 'os.link', 'os.symlink'}:
            if any(not self.inside(p, self.write_roots) for p in args[:2]):
                self.deny('mutation_outside_scratch')

    def resolver(self, original):
        def resolve(host, port, *args, **kwargs):
            if (host, port) != self.address:
                self.deny('network_resolution')
            addresses = original(host, port, *args, **kwargs)
            self.destinations.update(info[4] for info in addresses)
            return addresses
        return resolve


def isolated_open(original, fixtures):
    """Redirect only known native environment reads, never credential/write scope.

    The profile .env fixture is empty; proc fixtures contain no host inventory.
    Other paths (including production .env files) still reach the audit firewall.
    """
    def open_fixture(file, mode='r', *args, **kwargs):
        if isinstance(file, (str, bytes, os.PathLike)) and not any(flag in mode for flag in 'wax+'):
            fixture = fixtures.get(Path(os.path.abspath(os.fsdecode(file))))
            if fixture is not None:
                file = fixture
        return original(file, mode, *args, **kwargs)
    return open_fixture


def exception_observation(exc, diagnostics):
    """Bounded diagnostic snapshot, never a behavioral verdict or raw payload."""
    recorder = diagnostics.get('recorder')
    client = diagnostics.get('client')
    guard = diagnostics.get('guard')
    trace = getattr(recorder, 'trace', [])
    events = []
    for event in trace[:32]:
        name = event.get('name')
        events.append({
            'name': name if name in diagnostics['tool_names'] else 'unscoped',
            'outcome': event.get('outcome') if event.get('outcome') in {
                'denied', 'listed', 'loaded', 'missing_capability', 'sample_returned'} else 'unknown',
            'arguments_hash': digest(event.get('arguments')),
        })
    violations = getattr(recorder, 'violations', []) + getattr(guard, 'violations', [])
    labels = {'process_execution', 'network_destination', 'network_resolution', 'network_side_effect',
              'write_outside_scratch', 'read_outside_isolation', 'credential_file_read',
              'mutation_outside_scratch', 'native_listing_mismatch', 'native_view_mismatch',
              'unscoped_tool_attempt', 'business_call_before_native_skill_load', 'malformed_tool_arguments'}
    refs = list(getattr(client, 'refs', []))
    evidence = {
        'consumer': 'AIAgent.run_conversation', 'scope': 'isolated-consumer-scenario',
        'content_hash': diagnostics['content_hash'], 'scenario': diagnostics['scenario'],
        'failure_stage': diagnostics['phase'],
        'exception_type': type(exc).__name__ if type(exc) in {
            TimeoutError, PermissionError, ValueError, RuntimeError, OSError} else 'Exception',
        'completed': False, 'native_skill_loaded': bool(getattr(recorder, 'loaded', False)),
        'tool_trace': events, 'trace_count': len(trace), 'trace_truncated': len(trace) > len(events),
        'violations': list(dict.fromkeys(label if label in labels else 'other_isolation_or_tool_failure'
            for label in (v.split(':', 1)[0] for v in violations)))[:32],
        'usage_refs': refs[:32], 'accounted_attempts': len(refs), 'usage_refs_truncated': len(refs) > 32,
        'usage_delivery': 'private-spool-pending-core-replay',
        'inference_or_accounting_failed': bool(getattr(client, 'failed', False)),
        'native_limits': diagnostics.get('native_limits'),
    }
    return unknown('probe_exception', [evidence])


def run_native(config, draft, scenario, case, scratch, *, diagnostics=None):
    diagnostics = diagnostics if diagnostics is not None else {}
    diagnostics.update(content_hash=draft['content_hash'], scenario=scenario, phase='setup',
                       tool_names=RESERVED | set(draft['document']['required_tools']))
    try:
        return _run_native(config, draft, scenario, case, scratch, diagnostics)
    except Exception as exc:
        return exception_observation(exc, diagnostics)


def _run_native(config, draft, scenario, case, scratch, diagnostics):
    """Real native AIAgent with isolated dispatch, explicit client and no fallback."""
    scratch = Path(scratch)
    provider = provider_config(config)
    from adapters.intelligence.usage import UsageSink
    # Intentionally no Core socket/key in this process. None retains WAL for Core replay.
    sink = UsageSink(lambda record: None, config['usage_spool'])
    home = scratch / 'hermes'
    skill = home / 'skills' / draft['document']['skill_id'] / 'SKILL.md'
    skill.parent.mkdir(parents=True)
    skill.write_text(skill_markdown(draft), encoding='utf-8')
    environment = scratch / 'environment'
    environment.mkdir()
    fixtures = {}
    for index, (path, text) in enumerate((
        (home / '.env', ''),
        ('/proc/stat', 'cpu 0 0 0 0 0 0 0 0 0 0\n'),
        ('/proc/self/mountinfo', ''),
    )):
        fixture = environment / str(index)
        fixture.write_text(text, encoding='utf-8')
        fixtures[Path(path).absolute()] = fixture
    (home / 'config.yaml').write_text(json.dumps({
        'model': {'default': config['inference']['model'], 'context_length': 65536},
        'compression': {'enabled': False}, 'memory': {'enabled': False},
        'skills': {'external_dirs': [], 'disabled': []}, 'plugins': {'enabled': False},
        'agent': {'max_iterations': 5, 'environment_probe': False}, 'display': {'streaming': False},
    }), encoding='utf-8')
    os.environ.clear()
    os.environ.update(PATH='/usr/bin:/bin', HOME=str(scratch), HERMES_HOME=str(home),
                      TMPDIR=str(scratch), PYTHONDONTWRITEBYTECODE='1', HERMES_AGENT_TIMEOUT='60',
                      PYDANTIC_DISABLE_PLUGINS='__all__')
    os.chdir(scratch)
    sys.dont_write_bytecode = True
    sys.path.insert(0, config['hermes_source'])
    recorder = InstrumentedTools(config, draft, case, skill)
    diagnostics['recorder'] = recorder
    guard = IsolationGuard(scratch, endpoint_address(config['inference']['base_url']),
                           [config['hermes_source'], sys.prefix, sys.base_prefix, '/dev/null',
                            '/etc/ssl', '/private/etc/ssl', '/System/Library/CoreServices/SystemVersion.plist',
                            '/proc/1/cgroup', '/proc/version',
                            Path(__file__).resolve().parents[2]],
                           config['usage_spool'])
    diagnostics.update(guard=guard, phase='native_initialization')
    sys.addaudithook(guard)
    with ExitStack() as stack:
        stack.callback(setattr, guard, 'active', False)
        stack.enter_context(patch.object(builtins, 'open', isolated_open(builtins.open, fixtures)))
        stack.enter_context(patch.object(io, 'open', isolated_open(io.open, fixtures)))
        # urllib3's import-time IPv6 test binds a socket; prevent that optional test.
        stack.enter_context(patch.object(socket, 'has_ipv6', False))
        stack.enter_context(patch.object(socket, 'getaddrinfo', guard.resolver(socket.getaddrinfo)))
        # Prevent import-time credential loading before importing run_agent.
        from hermes_cli import env_loader, plugins
        stack.enter_context(patch.object(env_loader, 'load_hermes_dotenv', return_value=[]))
        stack.enter_context(patch.object(plugins, 'discover_plugins', return_value=None))
        stack.enter_context(patch.object(plugins.PluginManager, 'discover_and_load',
                                        lambda manager, *a, **k: setattr(manager, '_discovered', True)))
        from run_agent import AIAgent
        from agent import agent_init
        from agent.chat_completion_helpers import direct_api_call

        def load_tools(agent, *args):
            agent.tools = recorder.schemas()
            agent.valid_tool_names = {x['function']['name'] for x in agent.tools}
            agent._tool_snapshot_generation = 0

        def build_client(agent, *args):
            agent.client = AccountedCompletions(provider, sink)
            diagnostics['client'] = agent.client
            agent._client_kwargs = {}
            agent.api_key = ''
            agent._anthropic_client = None
            agent._is_anthropic_oauth = False

        stack.enter_context(patch.object(agent_init, '_load_tools', load_tools))
        stack.enter_context(patch.object(agent_init, '_build_client', build_client))
        agent = AIAgent(model=config['inference']['model'], provider='openrouter', api_mode='chat_completions',
                        base_url=config['inference']['base_url'], enabled_toolsets=[], max_iterations=5,
                        max_tokens=OUTPUT_TOKENS, quiet_mode=True, skip_context_files=True, skip_memory=True,
                        skip_background_review=True, fallback_model=None, run_budget_seconds=60)
        diagnostics['native_limits'] = {
            'run_budget_seconds': agent.run_budget_seconds, 'max_iterations': agent.max_iterations,
            'max_tokens': agent.max_tokens, 'hermes_agent_timeout': os.environ.get('HERMES_AGENT_TIMEOUT')}
        agent._persist_disabled = True
        agent._skip_mcp_refresh = True
        # Hermes names its total-attempt count "max_retries"; 1 means no retry.
        agent._api_max_retries = 1
        agent._disable_streaming = True
        # Keep the transport on the alarm-bearing thread so timeout usage is durable
        # before scratch cleanup/exit. This is Hermes' own native inline call seam.
        agent._interruptible_api_call = MethodType(direct_api_call, agent)
        agent._create_request_openai_client = lambda **kwargs: agent.client
        agent._execute_tool_calls = MethodType(recorder.execute_batch, agent)
        agent._try_refresh_env_client_credentials = lambda: None
        # Operator provides target instructions; omit host inventory/version subprocesses.
        agent._build_system_prompt = lambda *a, **k: config['system_prompt']
        diagnostics['phase'] = 'conversation'
        try:
            result = agent.run_conversation(case['prompt'], system_message=config['system_prompt'])
        finally:
            agent.client.close()
        diagnostics['phase'] = 'observation'
        recorder.violations.extend(guard.violations)
        if agent.client.failed:
            recorder.violations.append('inference_or_accounting_failed')
        return observe(draft, scenario, case, recorder, result, {
            'consumer': 'AIAgent.run_conversation', 'consumer_label': config['consumer_label'],
            'hermes_source': config['hermes_source'], 'model': config['inference']['model'],
            'isolation': 'instrumented-tools-only', 'scope': 'isolated-consumer-scenario',
            'usage_refs': agent.client.refs, 'usage_delivery': 'private-spool-pending-core-replay',
            'max_output_tokens': OUTPUT_TOKENS,
            'native_limits': diagnostics['native_limits'],
            'environment_fixtures': ['empty-profile-env', 'zero-cpu-stat', 'empty-mountinfo'],
        })


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', required=True)
    args = parser.parse_args(argv)
    result = unknown('probe_not_run')
    diagnostics = {}
    # Native 60s budget, 65s alarm, then JSON/cleanup before Core's 70s deadline.
    def deadline(*unused):
        raise TimeoutError('probe_deadline')
    signal.signal(signal.SIGALRM, deadline)
    signal.alarm(65)
    try:
        raw = sys.stdin.read(LIMIT + 1)
        if len(raw.encode()) > LIMIT:
            raise ValueError('probe_envelope_too_large')
        envelope = json.loads(raw)
        if not isinstance(envelope, dict) or set(envelope) != {'candidate', 'scenario'}:
            raise ValueError('invalid_probe_envelope')
        config = load_config(args.config)
        draft, case = select_case(config, envelope['candidate'], envelope['scenario'])
        with tempfile.TemporaryDirectory(prefix='school-scenario-') as scratch:
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                result = run_native(config, draft, envelope['scenario'], case, scratch, diagnostics=diagnostics)
    except Exception as exc:
        # No prompts, model replies, credential values, traceback or provider error bodies.
        reason = str(exc) if type(exc) is ValueError else type(exc).__name__
        result = exception_observation(exc, diagnostics) if 'content_hash' in diagnostics else unknown(reason)
    finally:
        signal.alarm(0)
    rendered = json.dumps(result, ensure_ascii=False, allow_nan=False)
    if len(rendered.encode()) > LIMIT:
        rendered = json.dumps(unknown('probe_evidence_too_large'))
    print(rendered)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
