"""Cross-session memory on a prepared Hermes pin. Uses in-process Core transport."""
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest

from core.tests import test_ui26_mimi_memory as core_fixture


@unittest.skipUnless(os.environ.get('C3_NATIVE_ROOT'), 'requires the prepared native Hermes source')
class NativeMemorySourceFlow(unittest.TestCase):
    def open_fixture(self):
        from assisthub_core.ui26_profiles import ProfilesService
        from hermes_state import SessionDB
        import ui26_message_identity

        self.assertEqual(Path(ui26_message_identity.__file__).parent.resolve(),
                         Path(os.environ['C3_NATIVE_ROOT']).resolve())
        # Same production Store, MemoryService and HOME binding as the Core U05 suite.
        self.core = core_fixture.CoreProviderTests()
        self.core.setUp()
        self.addCleanup(self.core.doCleanups)
        self.native = SessionDB(self.core.root / 'native.db')
        self.addCleanup(self.native.close)
        self.port = object()
        self.profiles = ProfilesService(self.core.store, principal='user', core_profile='default',
            bindings={'mimi': 'default'}, config_revision='v1', native_port=self.port,
            issuer_id='core', issuer_key=b'x' * 32)

    def validate(self, scope, operation, *, operation_id):
        self.assertEqual((tuple(scope), operation), (('user', 'default'), 'validate'))
        return self.profiles.validate_operation(self.port, operation_id)

    def turn(self, key, text):
        from agent.memory_manager import MemoryManager
        from agent.transcript_repair import sync_flushed_message_markers
        from agent.turn_context import _stage_turn_user_message
        from assisthub_core.ui26_profiles import NativeReadback
        from ui26_message_identity import bind_turn, user_text_digest
        from ui26_native_turn import NativeBinding

        route = self.profiles.reserve('mimi', key)
        attempt = self.profiles.mark_native_attempt(self.port, route['route_id'], route['revision'])
        route = self.profiles.complete_native(self.port, NativeReadback(attempt['route_id'],
            attempt['attempt_id'], attempt['native_sid'], 'default', 'created'), attempt['revision'])
        sid = route['native_sid']
        path = '/api/sessions/' + sid + '/chat'
        payload = {'message': text}
        body = json.dumps(payload).encode()
        envelope = self.profiles.issue_turn(self.port, key, sid, 'POST', path, body)
        descriptor = self.profiles.admit_turn(self.port, envelope, sid, 'default', 'POST', path, body)
        binding = NativeBinding(SimpleNamespace(call=self.validate), ('user', 'default'),
            descriptor['operation_id'], 'user', SimpleNamespace(), user_text_digest=user_text_digest(payload))
        self.native.create_session(session_id=sid, source='api_server')
        provider = self.core.provider(sid)
        manager = MemoryManager()
        manager.add_provider(provider)
        agent = SimpleNamespace(session_id=sid, _session_db=self.native, _memory_manager=manager,
                                _context_engine_tool_names=set(), _should_emit_quiet_tool_messages=lambda: False)
        bind_turn(agent, origin_session_id=sid, run_id='run_' + key, stream_message_id='msg_' + key)
        message, _ = _stage_turn_user_message(agent, text, None, None, None, None, None)
        rows = [dict(message)]
        self.assertEqual(self.native.append_messages_batch(sid, rows), 1)
        sync_flushed_message_markers([message], rows)
        return SimpleNamespace(binding=binding, agent=agent, provider=provider, route=route)

    @staticmethod
    def call(turn, action, *, sequential=False, **args):
        from agent.inline_tool_executors import resolve_invoke_tool_executor
        from agent.tool_executor import _resolve_sequential_dispatch
        from ui26_native_turn import conversation

        name = 'mimi_memory_' + action
        with conversation(turn.binding, None, turn.agent):
            if sequential:
                ref = SimpleNamespace(name=name, args=args, task_id='test', call_id='call', trace=None)
                return json.loads(_resolve_sequential_dispatch(turn.agent, ref, []).execute(args))
            execute = resolve_invoke_tool_executor(turn.agent, name)
            return json.loads(execute(turn.agent, args, None))

    def test_original_correction_source_revocation_and_forget(self):
        # Other Hermes suites load source-only and frozen variants under the same
        # module names. Run against the actual prepared tree in a fresh interpreter.
        if __name__ != '__main__':
            backend = Path(__file__).resolve().parents[2]
            paths = [os.environ['C3_NATIVE_ROOT'], str(backend), str(backend / 'core'),
                     str(backend / 'deploy/hermes/plugins'), os.environ.get('PYTHONPATH', '')]
            subprocess.run([sys.executable, '-m', 'deploy.hermes.test_ui26_memory_source_flow'],
                           cwd=backend, env={**os.environ, 'PYTHONPATH': os.pathsep.join(paths)}, check=True)
            return
        self.open_fixture()
        scope = self.core.grant['scope']
        write = dict(scope=scope, subject_key='review')
        read = dict(scope=scope, evidence_subject='review')
        original = '记住，周五交报告要以财务先批预算为条件。'
        first = self.turn('first', original)
        created = self.call(first, 'remember', **write, summary='交报告须等财务批准预算。',
                            source_quote='以财务先批预算为条件')
        self.assertTrue(created['applied'])
        second = self.turn('second', '你从哪里记得这个条件？')
        found = self.call(second, 'recall', **read)
        self.assertEqual((found['version'], found['evidence']['excerpt']), (1, original))
        self.assertNotIn(original, second.provider.system_prompt_block())

        corrected = '更正一下，这次提交只要负责人签字即可。'
        third = self.turn('third', corrected)
        update = self.call(third, 'remember', sequential=True, **write,
                           expected_revision=created['revision'], summary='本次提交以负责人签字为准。',
                           source_quote='只要负责人签字即可')
        self.assertTrue(update['applied'])
        after = self.call(second, 'recall', sequential=True, **read)
        self.assertEqual((after['version'], after['evidence']['excerpt']), (2, corrected))
        self.assertIn('负责人签字', second.provider.system_prompt_block())
        self.assertNotIn('财务批准', second.provider.system_prompt_block())

        self.profiles.revoke(self.port, third.route['route_id'], third.route['revision'])
        self.assertEqual(self.call(second, 'recall', **read)['evidence'], {'status': 'unavailable'})
        self.assertTrue(self.call(second, 'forget', **write, expected_revision=update['revision'])['applied'])
        self.assertNotIn('负责人签字', second.provider.system_prompt_block())
        self.assertEqual(self.call(second, 'recall', **read)['evidence'], {'status': 'unavailable'})


if __name__ == '__main__':
    unittest.main()
