"""Disposable actual I0 assembly + U12/Core. Source/channel transports are fixtures."""
from pathlib import Path
import importlib.util
import json
import shutil
import subprocess
import sys
import signal
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
import tempfile
ROOT = Path(__file__).resolve().parents[3]
# Explicit separate-worktree selection wins; the paired checkout is the default.
_i0_override = os.environ.get('U12_I0_ROOT') or os.environ.get('UI26_I0_ROOT')
I0 = (Path(_i0_override).expanduser() if _i0_override else
      ROOT if (ROOT / 'index.html').is_file() and (ROOT / 'server/app.py').is_file()
      else ROOT.parent / 'I0').resolve()
if not (I0 / 'index.html').is_file() or not (I0 / 'server/app.py').is_file():
    raise FileNotFoundError(f'Fixture frontend root is incomplete: {I0}; set UI26_I0_ROOT explicitly')
sys.path[:0] = [str(ROOT), str(I0), str(ROOT/'.local/backend'), str(ROOT/'.local/backend/core')]
from server.app import App, create_server
from server.features.notifications.feature import register
from server.features.target_role.feature import register as register_chat
from server.features.target_role.hermes import HermesClient
spec = importlib.util.spec_from_file_location('u12_fixtures',ROOT/'.local/backend/core/tests/test_ui26_notifications.py')
fixtures = importlib.util.module_from_spec(spec); spec.loader.exec_module(fixtures)

def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    setup = fixtures.NotificationTests(); setup.setUp()
    # Native upstream is synthetic and loopback-only; both real adapters read
    # exactly this source. No chat/provider/send endpoint is implemented here.
    history = {'session_id': 'session-a', 'data': [
        {'id': 'message-a', 'session_id': 'session-a', 'role': 'assistant',
         'content': 'Real reader synthetic content'}]}
    class NativeHistory(BaseHTTPRequestHandler):
        def do_GET(self):
            path = urlsplit(self.path).path
            if path == '/api/sessions':
                value = {'data': [{'id': 'session-a', 'title': 'Authorized fixture history'}]}
            elif path == '/api/sessions/session-a/messages':
                value = history
            else:
                self.send_error(404)
                return
            raw = json.dumps(value).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        def log_message(self, *args):
            pass
    upstream = ThreadingHTTPServer(('127.0.0.1', 0), NativeHistory)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    client = HermesClient(f'http://127.0.0.1:{upstream.server_port}')
    setup.service.sources = fixtures.NotificationSources(
        lambda path: client.open('GET', path), fixtures.FeedFixture())
    chat_config = {'hermes': client,
                   'registry': lambda: {'version': 'fixture-v1', 'seats': []},
                   'roles': lambda: []}
    try:
        with tempfile.TemporaryDirectory(prefix='u12-assembly-') as directory:
            root = Path(directory)
            shutil.copy2(I0/'index.html', root/'index.html')
            shutil.copytree(I0/'web',root/'web',ignore=shutil.ignore_patterns('features'))
            for feature in ('notifications', 'target_role'):
                shutil.copytree(ROOT/'web/features'/feature,root/'web/features'/feature)
            (root/'docs/worklines').mkdir(parents=True)
            shutil.copy2(I0/'docs/worklines/index.json',root/'docs/worklines/index.json')
            subprocess.run(['node','--input-type=module','-e',
                'import {buildRegistry} from "./tools/build-feature-registry.mjs"; await buildRegistry(process.argv[1]);',str(root)], cwd=I0,check=True)
            app = App(root=root,fixture=True,services={'notifications':setup.service, 'target_role':chat_config})
            app.set_auth_provider(lambda request: setup.auth)
            register_chat(app)
            register(app); app.features.extend(['target_role', 'notifications'])
            @app.route('GET', '/api/features/notifications/test-evidence')
            def fixture_evidence(request):
                # Read actual Core reservations and on-disk native queue. This
                # fixture never starts a consumer or synthesizes a remote ACK.
                items = setup.service.list(setup.auth)['items']
                queue = [json.loads(p.read_text()) for p in
                         sorted((setup.notifier.spool_dir/'new').glob('*.json'))]
                rows = [setup.service.lookup_outbox(i['outbox_id']) for i in items]
                return {'history': history, 'items': items, 'queue': queue,
                        'reservations': rows}

            server = create_server(app,18420)
            print('U12 fixture assembly listening 18420; all data disposable; no remote send',flush=True)
            try: server.serve_forever()
            except KeyboardInterrupt: pass
            finally: server.server_close()
    finally:
        upstream.shutdown(); upstream.server_close()
        setup.doCleanups()

if __name__ == '__main__': main()
