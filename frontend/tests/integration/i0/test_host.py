import http.client
import json
from pathlib import Path
import sys
import shutil
import subprocess
import time
import tempfile
import threading
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from server.app import App, Request, Response, create_server
from server.shared.transport import ApiError, Transport


class HostTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix='ui26-host-')
        self.addCleanup(self.temp_dir.cleanup)
        self.app = App()
        @self.app.route('POST', '/api/features/test/items/<item_id>')
        def item(request):
            return {'id': request.params['item_id'], 'body': request.json, 'principal': request.auth['principal'], 'fixture': request.fixture}
        self.server = create_server(self.app, 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join()

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        data = response.read()
        status = response.status
        connection.close()
        return status, data

    def test_real_http_shell_context_missing_feature_and_static_boundary(self):
        status, data = self.request('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn(b'/web/shell/main.js', data)
        status, data = self.request('GET', '/api/context?fixture=1', headers={'X-Principal': 'spoofed', 'Authorization': 'Bearer browser-claim'})
        result = json.loads(data)
        self.assertFalse(result['fixture']); self.assertFalse(result['auth']['authenticated']); self.assertIsNone(result['auth']['principal'])
        self.assertEqual(self.request('POST', '/api/features/missing/do')[0], 503)
        for path in ['/server/app.py', '/.git', '/.local/test.json', '/web/../../AGENTS.md', '/web/%2e%2e/../AGENTS.md', '/docs/CONTROL.md']:
            self.assertEqual(self.request('GET', path)[0], 404, path)

    def test_auth_is_host_bound_and_denied_before_handler_mutation(self):
        body = json.dumps({'message': 'draft'})
        self.assertEqual(self.request('POST', '/api/features/test/items/42', body)[0], 401)
        self.app.set_auth_provider(lambda request: {'authenticated': True, 'principal': 'trusted-host', 'allowed_sessions': ['s-1'], 'allowed_seats': []})
        status, data = self.request('POST', '/api/features/test/items/42', body)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data), {'id': '42', 'body': {'message': 'draft'}, 'principal': 'trusted-host', 'fixture': False})

    def test_fixture_requires_host_flag_and_errors_remain_errors(self):
        self.app.fixture = True
        status, data = self.request('POST', '/api/features/test/items/local', '{}')
        self.assertEqual(status, 200); self.assertTrue(json.loads(data)['fixture'])
        @self.app.route('POST', '/api/features/test/failure')
        def failure(request):
            raise ApiError(503, 'BACKEND_UNAVAILABLE', 'Core unavailable')
        status, data = self.request('POST', '/api/features/test/failure', '{}')
        self.assertEqual(status, 503); self.assertEqual(json.loads(data)['error']['code'], 'BACKEND_UNAVAILABLE')
        self.assertEqual(self.request('POST', '/api/features/test/failure', '{invalid')[0], 400)
        self.assertEqual(self.request('GET', '/api/features/test/failure')[0], 405)

    def test_origin_and_host_restrictions(self):
        self.assertEqual(self.request('POST', '/api/features/test/items/42', '{}', {'Origin': 'https://external.invalid'})[0], 403)
        self.assertEqual(self.request('GET', '/', headers={'Host': 'external.invalid'})[0], 403)

    def test_transport_missing_backend_is_truthful(self):
        with self.assertRaises(ApiError) as raised:
            Transport().request('Core', '/items')
        self.assertEqual(raised.exception.code, 'BACKEND_UNAVAILABLE')

    def test_registration_and_dynamic_brace_path(self):
        @self.app.route('GET', '/api/features/test/things/{thing_id}')
        def get_thing(request):
            return {'id': request.params['thing_id']}
        self.app.fixture = True
        self.assertEqual(json.loads(self.request('GET', '/api/features/test/things/abc')[1]), {'id': 'abc'})
        with self.assertRaises(ValueError):
            self.app.route('GET', '/api/features/test/things/{thing_id}')(lambda req: {})
        with tempfile.TemporaryDirectory(dir=self.temp_dir.name) as directory:
            root = Path(directory)
            (root / 'docs/worklines').mkdir(parents=True)
            (root / 'server/features/test').mkdir(parents=True)
            (root / 'docs/worklines/index.json').write_text(json.dumps({'lines': [{'feature_id': 'test'}, {'feature_id': 'missing'}]}))
            (root / 'server/features/test/feature.py').write_text("def register(app):\n    @app.route('GET', '/api/features/test/value')\n    def value(request):\n        return {'registered': True}\n")
            app = App(root, fixture=True); app.register_features()
            self.assertEqual(app.features, ['test'])
            self.assertEqual(app.handle(Request('GET', '/api/features/test/value', {}, {})), (200, {'registered': True}))

    def test_raw_upload_preview_and_unbuffered_stream_registration(self):
        self.app.fixture = True
        closed = []
        @self.app.route('POST', '/api/features/test/upload')
        def upload(request):
            self.assertIsNone(request.json)
            self.assertEqual(request.headers.get('content-type'), 'application/octet-stream')
            return Response(request.body, 'application/octet-stream')
        status, data = self.request('POST', '/api/features/test/upload', b'\x00raw-material', {'Content-Type': 'application/octet-stream'})
        self.assertEqual(status, 200); self.assertEqual(data, b'\x00raw-material')
        @self.app.route('GET', '/api/features/test/stream')
        def stream(request):
            def frames():
                try:
                    yield b'event: fixture.delta\ndata: {"text":"a"}\n\n'
                    yield b'event: fixture.completed\ndata: {}\n\n'
                finally:
                    closed.append(True)
            return Response(frames(), 'text/event-stream')
        status, data = self.request('GET', '/api/features/test/stream')
        self.assertEqual(status, 200)
        self.assertEqual(data.count(b'event:'), 2); self.assertEqual(closed, [True])

    def test_public_web_symlink_cannot_expose_private_host_files(self):
        with tempfile.TemporaryDirectory(dir=self.temp_dir.name) as directory:
            root = Path(directory).resolve()
            (root / 'web').mkdir(); (root / 'server').mkdir()
            (root / 'server/secret.py').write_text('private')
            (root / 'web/leak.py').symlink_to(root / 'server/secret.py')
            self.app.root = root
            self.assertEqual(self.request('GET', '/web/leak.py')[0], 404)

    def test_json_transport_calls_explicit_local_upstream_and_preserves_error_status(self):
        self.app.fixture = True
        @self.app.route('GET', '/api/features/test/upstream')
        def upstream(request):
            return {'source': 'isolated-upstream-fixture'}
        @self.app.route('POST', '/api/features/test/conflict')
        def conflict(request):
            raise ApiError(409, 'VERSION_CONFLICT', 'Version changed')
        transport = Transport({'core': f'http://127.0.0.1:{self.port}'})
        self.assertEqual(transport.request('core', '/api/features/test/upstream'), {'source': 'isolated-upstream-fixture'})
        with self.assertRaises(ApiError) as raised:
            transport.request('core', '/api/features/test/conflict', method='POST', body={'version': 1})
        self.assertEqual(raised.exception.status, 409)
        with self.assertRaises(ApiError):
            transport.request('core', 'https://unconfigured.invalid/')

    def test_executable_registration_uses_shared_response_class(self):
        with tempfile.TemporaryDirectory(dir=self.temp_dir.name) as directory:
            root = Path(directory).resolve()
            for relative in ['server/app.py', 'server/auth/context.py', 'server/shared/transport.py']:
                destination = root / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(Path(relative), destination)
            (root / 'docs/worklines').mkdir(parents=True)
            (root / 'docs/worklines/index.json').write_text(json.dumps({'lines': [{'feature_id': 'probe'}]}))
            (root / 'server/features/probe').mkdir(parents=True)
            gate = root / 'release-terminal'
            waiting = root / 'waiting-for-terminal'
            terminal = root / 'terminal-produced'
            (root / 'server/features/probe/feature.py').write_text(
                "from server.app import Response\nfrom pathlib import Path\nimport time\n"
                "def register(app):\n"
                "    @app.route('GET','/api/features/probe/raw')\n"
                "    def raw(request):\n"
                "        return Response(b'executable-response','text/plain')\n"
                "    @app.route('GET','/api/features/probe/stream')\n"
                "    def stream(request):\n"
                "        def frames():\n"
                "            yield b'event: fixture.delta\\ndata: {\"text\":\"first\"}\\n\\n'\n"
                f"            Path({str(waiting)!r}).touch()\n"
                "            deadline = time.monotonic() + 5\n"
                f"            while not Path({str(gate)!r}).exists():\n"
                "                if time.monotonic() > deadline: raise TimeoutError('terminal gate')\n"
                "                time.sleep(.01)\n"
                f"            Path({str(terminal)!r}).touch()\n"
                "            yield b'event: fixture.completed\\ndata: {}\\n\\n'\n"
                "        return Response(frames(), 'text/event-stream')\n")
            port_file = root / 'listener-port'
            # Keep the real __main__ registration path, whose CLI reserves I0
            # ports, but bind the test listener atomically to an OS-chosen port.
            launcher = (
                "import http.server, runpy, sys\n"
                "from pathlib import Path\n"
                "port_path = Path(sys.argv[2])\n"
                "class EphemeralServer(http.server.ThreadingHTTPServer):\n"
                "    def __init__(self, address, handler):\n"
                "        super().__init__((address[0], 0), handler)\n"
                "        port_path.write_text(str(self.server_address[1]))\n"
                "http.server.ThreadingHTTPServer = EphemeralServer\n"
                "app_path = sys.argv[1]\n"
                "sys.argv = [app_path, '--fixture']\n"
                "runpy.run_path(app_path, run_name='__main__')\n"
            )
            process = subprocess.Popen([sys.executable, '-B', '-c', launcher, str(root / 'server/app.py'), str(port_file)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                for attempt in range(50):
                    try:
                        port = int(port_file.read_text())
                        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=1)
                        connection.request('GET', '/api/features/probe/raw')
                        response = connection.getresponse(); data = response.read(); status = response.status
                        connection.close()
                        break
                    except (OSError, ValueError):
                        if process.poll() is not None:
                            self.fail(process.communicate()[1].decode())
                        time.sleep(.05)
                else:
                    self.fail('isolated executable did not start')
                self.assertEqual((status, data), (200, b'executable-response'))
                connection = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
                started = time.monotonic()
                try:
                    connection.request('GET', '/api/features/probe/stream')
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.getheader('Content-Type'), 'text/event-stream')
                    first = b''.join(response.readline() for _ in range(3))
                    observed = time.monotonic()
                    self.assertEqual(first, b'event: fixture.delta\ndata: {"text":"first"}\n\n')
                    for _ in range(50):
                        if waiting.exists(): break
                        time.sleep(.01)
                    self.assertTrue(waiting.exists(), 'generator is waiting after yielding first frame')
                    self.assertFalse(gate.exists())
                    self.assertFalse(terminal.exists(), 'first frame observed before terminal is even produced')
                    time.sleep(.3)  # Deliberately delay terminal while the first frame is already readable.
                    gate.touch()
                    rest = response.read()
                    completed = time.monotonic()
                    self.assertEqual(rest, b'event: fixture.completed\ndata: {}\n\n')
                    self.assertTrue(terminal.exists())
                    self.assertGreaterEqual(completed - observed, .3)
                    print(json.dumps({'check': 'executable_sse_frames', 'status': 'PASS',
                        'first_frame_seconds': observed - started,
                        'terminal_seconds': completed - started,
                        'first_observed_before_terminal_release': True}))
                finally:
                    connection.close()
            finally:
                process.terminate(); process.communicate(timeout=5)


if __name__ == '__main__':
    unittest.main()
