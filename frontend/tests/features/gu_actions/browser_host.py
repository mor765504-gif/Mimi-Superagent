"""Disposable composed I0 shell + U13 + U14; native Hermes is an explicit fixture."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

LAB = Path(__file__).resolve().parents[3]
U13 = Path(os.environ['UI26_U13_ROOT'])
I0 = Path(os.environ['UI26_I0_ROOT'])
sys.path[:0] = [str(I0), str(LAB / '.local/backend/core')]
from server.app import App, create_server
from server.shared.transport import Transport
from assisthub_core.store import Store


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


with tempfile.TemporaryDirectory(prefix='u14-browser-') as temp:
    root = Path(temp)
    shutil.copytree(I0 / 'web', root / 'web')
    shutil.copy2(I0 / 'index.html', root / 'index.html')
    for relative in ('web/features/gu_renderer', 'web/shared/genui'):
        shutil.copytree(U13 / relative, root / relative, dirs_exist_ok=True)
    shutil.copy2(U13 / 'web/shared/genui-state.js', root / 'web/shared/genui-state.js')
    shutil.copytree(LAB / 'web/features/gu_actions', root / 'web/features/gu_actions')
    (root / 'web/shell/feature-registry.generated.js').write_text("export const featureEntries=[{id:'gu_renderer',owner:'U13',load:()=>import('../features/gu_renderer/feature.js')},{id:'gu_actions',owner:'U14',load:()=>import('../features/gu_actions/feature.js')}];")
    store = Store(root / 'core.sqlite', root / 'blobs')
    store.conn.executescript((U13 / '.local/backend/core/assisthub_core/ui26_schema_gu_renderer.sql').read_text())
    store.conn.executescript((LAB / '.local/backend/core/assisthub_core/ui26_schema_gu_actions.sql').read_text())
    blocks_mod = load('u14_browser_blocks', U13 / '.local/backend/deploy/hermes/ui26_blocks.py')
    actions_mod = load('u14_browser_actions', LAB / '.local/backend/deploy/hermes/ui26_actions.py')
    blocks = blocks_mod.CoreBlockRepository(store, blocks_mod.NativeRenderer(U13 / 'web/shared/genui/validate.mjs'))
    identity = {'authenticated': True, 'principal': 'u14-fixture', 'profile': {'id': 'test'}, 'allowed_sessions': ['s14'], 'allowed_seats': []}
    content = '''U14 隔离组合验证\n```mimi-ui\n<Card title="阅读计划"><Slider name="hours" label="小时" min="1" max="8" value="2"/><Choice name="mode" options="轻松|深入"/><Checklist name="todo"><Item>读论文</Item><Item>写笔记</Item></Checklist><Actions><Button turn="按 {hours} 小时 / {mode} / {todo.done} 项安排">制定计划</Button><Button copy="复制 {hours} 小时">复制计划</Button></Actions><App height="120"><button id="local" onclick="this.textContent=Number(this.textContent)+1">0</button><script>window.ticks=0;setInterval(()=>window.ticks++,50);parent.postMessage({tool:'execute',value:'MUST_NOT_RUN'},'*');</script></App></Card>\n```'''
    for name, data in [('assistant.completed', {'content': content}), ('run.completed', {})]:
        blocks.observe({'name': name, 'payload': {'session_id': 's14', 'message_id': 'm14', 'run_id': 'r14', **data}}, identity)
    sends = []
    class FixtureApp(App):
        def handle(self, request):
            if request.path == '/api/sessions/s14/chat' and request.method == 'POST':
                sends.append(request.json)
                return 200, {'object': 'hermes.session.chat.completion', 'session_id': 's14', 'message': {'role': 'assistant', 'content': 'EXPLICIT NATIVE PROTOCOL FIXTURE'}}
            if request.path == '/api/sessions/s14/messages':
                return 200, {'messages': sends}
            return super().handle(request)
    transport = Transport({'fixture_hermes': 'http://127.0.0.1:18440'})
    def native_request(method, path, body, identity):
        return transport.request('fixture_hermes', path, method, body)
    actions = actions_mod.CoreActionService(store, blocks, actions_mod.NativeSessionSender(native_request))
    app = FixtureApp(root=root, fixture=True, services={'gu_renderer': blocks, 'gu_actions': actions})
    app.set_auth_provider(lambda request: identity)
    load('u14_browser_feature', LAB / 'server/features/gu_actions/feature.py').register(app)
    load('u14_browser_renderer', U13 / 'server/features/gu_renderer/feature.py').register(app)
    @app.route('GET', '/api/features/gu_actions/test/state')
    def state(request):
        return {'record': blocks.get('s14', 'm14', identity), 'sends': sends}
    server = create_server(app, 18440)
    try:
        print('U14_BROWSER_FIXTURE_READY', flush=True)
        server.serve_forever()
    finally:
        server.server_close()
        store.close()
