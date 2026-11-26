"""Cross-surface semantic plain-text parity tests (V17M-W06).

Verifies one single semantic projection across:
  1. Direct JS `frontend/web/shared/genui/plain-projector.js` (browser/Node/Bun)
  2. Server `GET /api/features/gu_actions/plain`
  3. Server `GET /api/features/gu_renderer/plain` & `GET /api/features/gu_renderer/blocks`
  4. CLI `HostSessionClient` (`get_plain`, `subscribe_run`, `submit_turn`),
     `StandaloneChatRuntime`, `run_cli`, and `project_cli_plain_text`
"""
from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

REPO_ROOT = Path(__file__).resolve().parents[3]
FRONTEND_ROOT = REPO_ROOT / 'frontend'
CORE_ROOT = REPO_ROOT / 'core'
for p in (str(CORE_ROOT), str(FRONTEND_ROOT), str(REPO_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from assisthub_core.chat_feedback import HermesMessageAuthorizer
from assisthub_core.store import Store
from deploy.mimi_cli import chat_cli
from server.app import App, Request, Response, create_server
from server.shared.transport import ApiError


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ui26_blocks = _load('w06_ui26_blocks', REPO_ROOT / 'deploy/hermes/ui26_blocks.py')
ui26_actions = _load('w06_ui26_actions', REPO_ROOT / 'deploy/hermes/ui26_actions.py')
gu_renderer_feature = _load('w06_gu_renderer_feature', FRONTEND_ROOT / 'server/features/gu_renderer/feature.py')
gu_actions_feature = _load('w06_gu_actions_feature', FRONTEND_ROOT / 'server/features/gu_actions/feature.py')


class _NativeHistory:
    def request(self, service, path):
        return {
            'session_id': 'sess-w06',
            'data': [{'id': 'msg-w06-1', 'session_id': 'sess-w06', 'role': 'assistant'}],
        }


class V17MW06CrossSurfacePlainParityTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='mimi-v17m-w06-', dir='/private/tmp')
        self.root = Path(self._tmp.name)
        self.root.chmod(0o700)
        self.store = Store(self.root / 'core.sqlite', self.root / 'blobs')
        self.validator = FRONTEND_ROOT / 'web/shared/genui/validate.mjs'
        self.projector = FRONTEND_ROOT / 'web/shared/genui/plain-projector.js'
        self.repo = ui26_blocks.CoreBlockRepository(
            self.store,
            ui26_blocks.NativeRenderer(self.validator),
            HermesMessageAuthorizer(_NativeHistory()),
        )
        self.action_service = ui26_actions.CoreActionService(self.store, self.repo, None)
        self.identity = {
            'authenticated': True,
            'principal': 'owner',
            'profile': 'default',
            'allowed_sessions': ['sess-w06'],
        }
        self.content = '\n'.join([
            '总结😀：请核对以下结构化内容 [cite:src:missing_cite]',
            '```mimi-ui',
            '<Card title="研究进展" sub="第1轮">',
            '  <Slider name="hours" label="学习时长" min="1" max="12" value="4" unit="h"/>',
            '  <Choice name="mode" label="模式" options="normal|study|brainstorm" value="study"/>',
            '  <Checklist name="todo"><Item done="true">通读材料</Item><Item>完成练习</Item></Checklist>',
            '  <Sources title="来源" refs="src:missing_cite"/>',
            '  <Artifact ref="art:doc1" name="notes.md" version="v2" status="ready"/>',
            '  <ToolCard template="audit" title="检查器" status="ok" data=\'{"passed":8,"api_key":"sk-live-secret1234567890abcdef","credential_ref":"cred:openai:1"}\'/>',
            '  <Actions><Button turn="确认 {hours}h {mode} 已完成 {todo.done}">提交</Button><Button copy="摘要 {hours}h {mode}">复制</Button></Actions>',
            '</Card>',
            '```',
            '结束',
        ])
        self.repo.observe(
            {'name': 'assistant.completed', 'payload': {'session_id': 'sess-w06', 'run_id': 'r1', 'message_id': 'wire-1', 'seq': 1, 'content': self.content}},
            self.identity,
        )
        self.repo.observe(
            {'name': 'run.completed', 'payload': {'session_id': 'sess-w06', 'run_id': 'r1', 'message_id': 'wire-1', 'seq': 2}},
            self.identity,
        )
        self.repo.observe(
            {
                'name': 'chat:identity',
                'payload': {
                    'session_id': 'sess-w06',
                    'origin_session_id': 'sess-w06',
                    'run_id': 'r1',
                    'stream_message_id': 'wire-1',
                    'message_id': 'msg-w06-1',
                    'role': 'assistant',
                    'native_identity': 'verified',
                },
            },
            self.identity,
        )
        self.app = App(
            root=FRONTEND_ROOT,
            services={
                'gu_renderer': self.repo,
                'gu_actions': self.action_service,
                'local_login': lambda pw: pw == 'w06_pw_123456',
            },
        )
        self.app.set_auth_provider(lambda _req: self.identity)
        gu_renderer_feature.register(self.app)
        gu_actions_feature.register(self.app)

    def tearDown(self):
        self.store.close()
        self._tmp.cleanup()

    def _project_via_browser_actions_js(self, record: dict) -> str:
        actions_path = FRONTEND_ROOT / 'web/features/gu_actions/actions.js'
        runner = (
            "import { pathToFileURL } from 'node:url';"
            "const mod = await import(pathToFileURL(process.argv[1]).href);"
            "let raw = ''; for await (const c of process.stdin) raw += c;"
            "process.stdout.write(mod.recordText(JSON.parse(raw)));"
        )
        proc = subprocess.run(
            ['node', '--input-type=module', '-e', runner, str(actions_path)],
            input=json.dumps(record, ensure_ascii=False),
            capture_output=True,
            text=True,
            check=True,
        )
        return proc.stdout

    def test_exact_parity_across_browser_actions_server_routes_and_control_updates(self):
        # 1. Materialize canonical record via GET /api/features/gu_renderer/blocks?include_plain=1
        status, blocks_resp = self.app.handle(Request(
            'GET',
            '/api/features/gu_renderer/blocks',
            {'session_id': ['sess-w06'], 'message_id': ['msg-w06-1'], 'include_plain': ['1']},
            {},
        ))
        self.assertEqual(status, 200)
        self.assertEqual(blocks_resp['projection_version'], 'v17m-plain/1')
        record = blocks_resp['record']
        self.assertEqual(record['plain_projection_version'], 'v17m-plain/1')

        # 2. Server gu_renderer/plain and gu_actions/plain must match browser actions.js recordText BYTE-FOR-BYTE.
        st_r, renderer_plain = self.app.handle(Request(
            'GET',
            '/api/features/gu_renderer/plain',
            {'session_id': ['sess-w06'], 'message_id': ['msg-w06-1']},
            {},
        ))
        self.assertEqual(st_r, 200)
        self.assertEqual(renderer_plain['projection_version'], 'v17m-plain/1')

        st_a, actions_plain = self.app.handle(Request(
            'GET',
            '/api/features/gu_actions/plain',
            {'session_id': ['sess-w06'], 'message_id': ['msg-w06-1']},
            {},
        ))
        self.assertEqual(st_a, 200)
        self.assertEqual(actions_plain['projection_version'], 'v17m-plain/1')

        browser_copy_text = self._project_via_browser_actions_js(record)
        self.assertEqual(renderer_plain['text'], browser_copy_text)
        self.assertEqual(actions_plain['text'], browser_copy_text)
        self.assertEqual(record['plain_text'], browser_copy_text)

        # Verify semantic guarantees on the shared projected output:
        self.assertIn('学习时长：4h', browser_copy_text)
        self.assertIn('模式：study', browser_copy_text)
        self.assertIn('- [x] 通读材料', browser_copy_text)
        self.assertIn('- [ ] 完成练习', browser_copy_text)
        self.assertIn('确认 4h study 已完成 1', browser_copy_text)
        self.assertIn('摘要 4h study', browser_copy_text)
        self.assertIn('src:missing_cite', browser_copy_text)
        self.assertIn('unverified', browser_copy_text)
        self.assertIn('[Artifact] notes.md', browser_copy_text)
        self.assertIn('- passed: 8', browser_copy_text)
        self.assertIn('- credential_ref: cred:openai:1', browser_copy_text)
        self.assertIn('- api_key: [REDACTED]', browser_copy_text)
        self.assertNotIn('sk-live-secret1234567890abcdef', browser_copy_text)
        self.assertNotIn('{"passed":8', browser_copy_text)
        self.assertTrue(browser_copy_text.startswith('总结😀'))
        self.assertTrue(browser_copy_text.endswith('结束'))

        # 3. Block-scoped plain readback
        st_b, block_plain = self.app.handle(Request(
            'GET',
            '/api/features/gu_renderer/plain',
            {'session_id': ['sess-w06'], 'message_id': ['msg-w06-1'], 'block_id': ['ui_0']},
            {},
        ))
        self.assertEqual(st_b, 200)
        self.assertEqual(block_plain['block_id'], 'ui_0')
        self.assertIn('学习时长：4h', block_plain['text'])

        # 4. Mutate confirmed control state -> all surfaces reflect new revision identically!
        st_put, put_resp = self.app.handle(Request(
            'PUT',
            '/api/features/gu_renderer/state',
            {},
            {},
            json={
                'session_id': 'sess-w06',
                'message_id': 'msg-w06-1',
                'block_id': 'ui_0',
                'name': 'hours',
                'value': 7,
                'expected_version': 0,
            },
        ))
        self.assertEqual(st_put, 200)
        updated_record = put_resp['record']

        _, renderer_after = self.app.handle(Request(
            'GET', '/api/features/gu_renderer/plain', {'session_id': ['sess-w06'], 'message_id': ['msg-w06-1']}, {},
        ))
        _, actions_after = self.app.handle(Request(
            'GET', '/api/features/gu_actions/plain', {'session_id': ['sess-w06'], 'message_id': ['msg-w06-1']}, {},
        ))
        browser_after = self._project_via_browser_actions_js(updated_record)
        self.assertEqual(renderer_after['text'], browser_after)
        self.assertEqual(actions_after['text'], browser_after)
        self.assertIn('学习时长：7h', browser_after)
        self.assertIn('确认 7h study 已完成 1', browser_after)

    def test_server_plain_routes_enforce_auth_and_404(self):
        with self.assertRaises(ApiError) as missing_blk:
            self.app.handle(Request(
                'GET',
                '/api/features/gu_renderer/plain',
                {'session_id': ['sess-w06'], 'message_id': ['msg-w06-1'], 'block_id': ['nope']},
                {},
            ))
        self.assertEqual(missing_blk.exception.status, 404)

        self.identity = {**self.identity, 'allowed_sessions': []}
        for route in ('/api/features/gu_renderer/plain', '/api/features/gu_actions/plain'):
            with self.assertRaises(ApiError) as denied:
                self.app.handle(Request('GET', route, {'session_id': ['sess-w06'], 'message_id': ['msg-w06-1']}, {}))
            self.assertEqual(denied.exception.status, 403)

    def test_cli_host_client_and_standalone_cli_match_canonical_projection(self):
        # Attach host HTTP server with real gu_renderer + gu_actions plain endpoints
        pw = 'w06_pw_123456'
        auth_dir = self.root / 'authority'
        auth_dir.mkdir(mode=0o700)
        pw_file = auth_dir / 'local-password'
        pw_file.write_text(pw + '\n', encoding='utf-8')
        pw_file.chmod(0o600)

        host_app = App(
            root=FRONTEND_ROOT,
            services={
                'gu_renderer': self.repo,
                'gu_actions': self.action_service,
                'local_login': lambda candidate: candidate == pw,
            },
        )
        host_app.set_auth_provider(lambda req: (
            self.identity if f'ui26_session={pw}' in req.headers.get('Cookie', '') else {'authenticated': False}
        ))
        gu_renderer_feature.register(host_app)
        gu_actions_feature.register(host_app)

        content = self.content

        @host_app.route('GET', '/api/features/target_role/sessions/<sid>/runs/<rid>/events')
        def _events(_req):
            frames = [
                ('run.started', {'session_id': 'sess-w06', 'run_id': 'r1', 'seq': 1, 'native_message_id': 'msg-w06-1'}),
                ('assistant.completed', {'session_id': 'sess-w06', 'run_id': 'r1', 'seq': 2, 'native_message_id': 'msg-w06-1', 'content': content}),
                ('run.completed', {'session_id': 'sess-w06', 'run_id': 'r1', 'seq': 3, 'native_message_id': 'msg-w06-1'}),
            ]
            return Response(
                (f'event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n'.encode('utf-8') for name, data in frames),
                'text/event-stream; charset=utf-8',
            )

        @host_app.route('GET', '/api/features/target_role/sessions/<sid>/runs/<rid>')
        def _run(_req):
            return {'run_id': 'r1', 'session_id': 'sess-w06', 'status': 'completed', 'output': content}

        @host_app.route('GET', '/api/features/target_role/sessions/<sid>/messages')
        def _msgs(_req):
            return {'session_id': 'sess-w06', 'data': [{'id': 'msg-w06-1', 'role': 'assistant', 'content': content}]}

        # Materialize record once before host attach
        self.repo.get('sess-w06', 'msg-w06-1', self.identity)
        _, server_plain = self.app.handle(Request(
            'GET', '/api/features/gu_actions/plain', {'session_id': ['sess-w06'], 'message_id': ['msg-w06-1']}, {},
        ))

        server = create_server(host_app, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            host_url = f'http://127.0.0.1:{server.server_port}'
            client = chat_cli.HostSessionClient(host_url=host_url, state_root=self.root)
            client.authenticate()

            # Direct HostSessionClient.get_plain matches server plain route identically.
            cli_get_plain = client.get_plain('sess-w06', 'msg-w06-1')
            self.assertEqual(cli_get_plain['projection_version'], 'v17m-plain/1')
            self.assertEqual(cli_get_plain['text'], server_plain['text'])

            # HostSessionClient.subscribe_run resolves canonical server plain_text!
            sub = client.subscribe_run('sess-w06', 'r1')
            self.assertEqual(sub['plain_text'], server_plain['text'])

            # run_cli --host-url --attach-run emits semantically projected text matching server!
            out = io.StringIO()
            rc = chat_cli.run_cli(
                state_root=self.root,
                host_url=host_url,
                session_id='sess-w06',
                attach_run='r1',
                output_stream=out,
            )
            self.assertEqual(rc, 0)
            attach_json = json.loads(out.getvalue())
            self.assertEqual(attach_json['projection_version'], 'v17m-plain/1')
            self.assertEqual(attach_json['text'], server_plain['text'])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_standalone_cli_projects_v17m_rich_content_and_fallback_handles_missing_projector(self):
        v17m_reply = '\n'.join([
            '已为你整理如下：',
            '```mimi-ui',
            '<Card title="V17M 诊断">',
            '  <Grid cols="2"><TextInput name="host" label="主机" value="local"/><NumberInput name="retry" label="重试次数" value="2" unit="次"/></Grid>',
            '  <Tabs name="t" label="视图" active="summary"><Tab id="summary" label="摘要"><Text>一切正常</Text></Tab></Tabs>',
            '  <Fold title="详细信息"><DataList items=\'[{"label":"延迟","value":"12ms","status":"ok"}]\'/></Fold>',
            '  <Chart type="line" title="吞吐" unit="rps" data=\'[{"label":"T1","value":120}]\'/>',
            '  <ToolCard template="probe" title="健康探针" status="unavailable" data=\'{"token":"sk-proj-leaktest1234567890abcd","reason":"offline"}\'/>',
            '  <Artifact ref="art:unverified_9" name="bundle.tar.gz"/>',
            '</Card>',
            '```',
        ])

        def caller(_payload, cfg):
            return {'model': cfg['model'], 'choices': [{'message': {'role': 'assistant', 'content': v17m_reply}}]}

        out = io.StringIO()
        rc = chat_cli.run_cli(
            state_root=self.root,
            session_id='cli-v17m-plain',
            env={'DEEPSEEK_API_KEY': 'ds-test-key'},
            prompt='show diagnostics',
            output_stream=out,
            model_caller=caller,
        )
        self.assertEqual(rc, 0)
        cli_output = out.getvalue()
        self.assertIn('**V17M 诊断**', cli_output)
        self.assertIn('主机：local', cli_output)
        self.assertIn('重试次数：2次', cli_output)
        self.assertIn('### 摘要 [当前]', cli_output)
        self.assertIn('- 延迟：12ms [ok]', cli_output)
        self.assertIn('[Chart:line] 吞吐', cli_output)
        self.assertIn('- T1：120rps', cli_output)
        self.assertIn('[Tool: 健康探针 (probe · unavailable)]', cli_output)
        self.assertIn('- reason: offline', cli_output)
        self.assertIn('[Artifact] bundle.tar.gz', cli_output)
        self.assertIn('unverified', cli_output)
        self.assertNotIn('sk-proj-leaktest1234567890abcd', cli_output)
        self.assertNotIn('```mimi-ui', cli_output)
        self.assertNotIn('{"token":', cli_output)

        # Fallback path when plain-projector.js / node is absent still redacts secrets & marks unverified/failed honestly.
        fb = chat_cli.project_cli_plain_text(
            'Ref [cite:src:ghost] secret sk-proj-fallbacksecret1234567890',
            status='failed',
            projector_path=self.root / 'nonexistent-projector.js',
        )
        self.assertIn('unverified', fb)
        self.assertIn('failed', fb)
        self.assertNotIn('sk-proj-fallbacksecret1234567890', fb)
        self.assertIn('[REDACTED]', fb)


if __name__ == '__main__':
    unittest.main()
