"""Patched isolated Hermes source, real socket/provider and captured SDK boundary."""
from contextlib import ExitStack
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

from test_socket import SocketTests, AUTH, GRANT, feature, MimiMemoryProvider, MemoryManager, CoreServer
import os

ROOT = Path(__file__).resolve().parents[3]
HERMES = Path('/Users/run176504/.hermes/hermes-agent')
PATCH = ROOT/'.local/backend/deploy/hermes/patch_hermes_memory_prompt.py'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class FullRequestTests(SocketTests):
    def test_session_b_complete_next_api_call_after_a_withdraws(self):
        if Path('/Users/run176504/.control-plane/failover/STOP_REQUESTED').exists():
            self.fail('STOP_REQUESTED: no major verification started')
        root = Path(self.temp.name).resolve()
        isolated_env = patch.dict(os.environ, HOME=str(root), HERMES_HOME=str(root))
        isolated_env.start();self.addCleanup(isolated_env.stop)
        runtime = root/'hermes-source'
        (runtime/'agent').mkdir(parents=True)
        names = ('turn_context.py', 'turn_request_assembly.py')
        installed = {name:digest(HERMES/'agent'/name) for name in names}
        for name in names:
            shutil.copyfile(HERMES/'agent'/name, runtime/'agent'/name)
        outputs = []
        for _ in range(2):
            result = subprocess.run([sys.executable, str(PATCH), str(runtime)], text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            outputs.append(result.stdout.strip())
        self.assertEqual(outputs, ['patched: agent/turn_context.py', 'already patched: agent/turn_context.py'])
        turn = load('u05_isolated_turn_context', runtime/'agent/turn_context.py')
        assembly = load('u05_isolated_request_assembly', runtime/'agent/turn_request_assembly.py')
        # Bind the complete patched source module, rather than extracting a function.
        assembly.build_api_messages = turn.build_api_messages
        from agent.transports.chat_completions import ChatCompletionsTransport
        import agent.system_prompt as prompt
        socket = root/'host'
        server = CoreServer(root/'socket-db',root/'socket-blobs',root/'public',host_socket_path=socket,
            service_scopes={},memory_bindings={'trusted':{k:GRANT[k] for k in ('owner_ref','scope','read','write')}})
        server.start();self.addCleanup(server.stop)
        self.host.services['mimi_memory'] = feature.MemoryBackend.socket(str(socket),[GRANT])
        created = self.remember(summary='FULL_REQUEST_FORGOTTEN_SENTINEL')
        self.assertTrue(created['receipt']['applied'])
        home = root/'home';home.mkdir()
        (home/'mimi_memory.json').write_text(json.dumps(dict(owner_ref='owner',owner_user_id='user',profile='default',
            home=str(home),read_scopes=[GRANT['scope']],write_scopes=[GRANT['scope']])))
        (home/'mimi_memory_transport.json').write_text(json.dumps(dict(socket_path=str(socket),
            selectors={GRANT['scope']:dict(selector='trusted',read=True,write=True)})))
        providers = []
        for session in ('A','B'):
            with patch.dict(os.environ,HERMES_HOME=str(home)):
                provider = MimiMemoryProvider()
                provider.initialize(session,hermes_home=str(home),user_id='user',agent_identity='default')
            self.assertEqual(provider.unavailable_reason(),'');providers.append(provider)
        a,b = providers
        manager = MemoryManager();manager.add_provider(b)
        captured = []
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
            create=Mock(side_effect=lambda **kwargs: captured.append(kwargs)))))
        agent = SimpleNamespace(_memory_manager=manager,_memory_store=None,
            enabled_toolsets=['memory'],valid_tool_names={'memory'},
            _current_turn_timestamp=10000.0,ephemeral_system_prompt='EPHEMERAL_POLICY',
            _copy_reasoning_content_for_api=lambda *_:None,_should_sanitize_tool_calls=lambda:False,
            prefill_messages=[],api_mode='chat_completions',tools=[],_use_prompt_caching=False,
            provider='synthetic',model='synthetic-capture',client=client,context_compressor=None,
            _sanitize_api_messages=lambda messages:messages,
            _drop_thinking_only_and_merge_users=lambda messages,**_:messages,
            _emit_diagnostic_status=lambda _:None,_mimi_memory_system_message='CALLER_POLICY')
        # Only unrelated policy/clock/environment inputs are controlled. The real
        # system-prompt builder, memory projection and complete request path run.
        helpers = dict(_identity_parts=(['STATIC_POLICY'],False), _guidance_parts=[], _skills_prompt='',
            _alibaba_identity_part=[],_auto_load_parts=[],_coding_parts=([],[],[]),_post_workspace_parts=[],
            _context_files_part=[],_frozen_plugin_prompt_sections=[],_timestamp_line='TEST_TIME')
        with ExitStack() as stack:
            for name,value in helpers.items():stack.enter_context(patch.object(prompt,name,return_value=value))
            stack.enter_context(patch.object(prompt._pb,'build_environment_hints',return_value=''))
            agent._build_system_prompt = lambda override=None:prompt.build_system_prompt(agent,override)
            agent._cached_system_prompt = agent._build_system_prompt('CALLER_POLICY')
            cached = agent._cached_system_prompt
            self.assertIn('FULL_REQUEST_FORGOTTEN_SENTINEL',cached)
            def send(use_patch=True):
                if not use_patch:
                    import agent.turn_context as unpatched
                    assembly.build_api_messages = unpatched.build_api_messages
                else:assembly.build_api_messages = turn.build_api_messages
                request = assembly.assemble_api_request(agent,messages=[{'role':'user','content':'next complete request'}],
                    current_turn_user_idx=0,_ext_prefetch_cache='',_plugin_user_context='',moa_config=None,
                    active_system_prompt=cached,original_user_message='next complete request',
                    pending_moa_prepared_request=None,request_logger=None)
                kwargs = ChatCompletionsTransport().build_kwargs(agent.model,request.api_messages,request.tools_for_api)
                client.chat.completions.create(**kwargs)
                return json.dumps(captured[-1],ensure_ascii=False)
            self.assertIn('FULL_REQUEST_FORGOTTEN_SENTINEL',send())
            forgotten = json.loads(a.handle_tool_call('mimi_memory_forget',dict(scope=GRANT['scope'],
                subject_key='style',expected_revision=created['snapshot']['scope_revision'])))
            self.assertTrue(forgotten['applied'],forgotten)
            # Prove the unmodified installed assembly still sends the stale cache.
            self.assertIn('FULL_REQUEST_FORGOTTEN_SENTINEL',send(use_patch=False))
            # No B recall/turn-start hook between withdrawal and the next request.
            after = send()
            self.assertNotIn('FULL_REQUEST_FORGOTTEN_SENTINEL',after)
            for policy in ('STATIC_POLICY','CALLER_POLICY','EPHEMERAL_POLICY','next complete request'):
                self.assertIn(policy,after)
            with patch.object(b,'_snapshot',side_effect=OSError('authority unavailable')):
                unavailable = send()
            self.assertNotIn('FULL_REQUEST_FORGOTTEN_SENTINEL',unavailable)
        self.assertEqual(client.chat.completions.create.call_count,4)
        self.assertEqual(self.host.services['mimi_memory'].snapshot(AUTH,GRANT['scope'])['facts'],[])
        self.assertEqual(installed,{name:digest(HERMES/'agent'/name) for name in names})
        evidence=dict(layer='isolated real Core socket / actual Hermes assembly / controlled SDK capture; no network',
            installed_source=str(HERMES),installed_sha256=installed,
            isolated_sha256={name:digest(runtime/'agent'/name) for name in names},patch_sha256=digest(PATCH),
            patch_outputs=outputs,requests=captured,withdrawal=forgotten)
        (Path(__file__).parent/'attempt2-full-request-capture.json').write_text(json.dumps(evidence,indent=2)+'\n')


def load_tests(loader,tests,pattern):
    import unittest
    return unittest.TestSuite([FullRequestTests('test_session_b_complete_next_api_call_after_a_withdraws')])
