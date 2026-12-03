"""VNext18 W22 Remote HTTPS Access, TLS, Session Token Binding, Audit & Device Revocation Tests."""
import http.client
import json
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest

FRONTEND_ROOT = Path(__file__).resolve().parents[1]
if str(FRONTEND_ROOT) not in sys.path:
    sys.path.insert(0, str(FRONTEND_ROOT))

from server.app import App, RemoteAccessConfig, create_server  # noqa: E402


def _make_self_signed_cert(directory: Path):
    cert = directory / 'server.crt'
    key = directory / 'server.key'
    subprocess.run(
        [
            'openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
            '-keyout', str(key), '-out', str(cert),
            '-days', '2', '-subj', '/CN=localhost',
            '-addext', 'subjectAltName=DNS:localhost,IP:127.0.0.1',
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return cert, key


@unittest.skipUnless(shutil.which('openssl'), 'openssl required for TLS test')
class RemoteHttpsAccessTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmpdir.name)
        self.cert, self.key = _make_self_signed_cert(self.tmp)
        self.audit_log = self.tmp / 'remote_audit.jsonl'
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe_sock:
            probe_sock.bind(('127.0.0.1', 0))
            self.port = probe_sock.getsockname()[1]
        self.remote_cfg = RemoteAccessConfig(
            enabled=True,
            bind_host='127.0.0.1',
            allowed_hosts=('127.0.0.1', f'127.0.0.1:{self.port}', 'localhost', f'localhost:{self.port}'),
            tls_cert=str(self.cert),
            tls_key=str(self.key),
            audit_log_path=str(self.audit_log),
            allow_loopback=True,
        )
        self.app = App(
            root=FRONTEND_ROOT,
            services={
                'local_login': lambda pwd: pwd == 'correct-horse-99',
                'remote_principal': lambda _pwd: {
                    'authenticated': True,
                    'principal': 'alice-owner',
                    'profile': 'default',
                    'allowed_sessions': ['sess-1'],
                    'allowed_seats': ['mimi'],
                },
            },
            remote_config=self.remote_cfg,
        )

        @self.app.route('GET', '/api/features/remote_probe/ping')
        def ping(request):
            return {
                'principal': request.auth['principal'],
                'profile': request.auth['profile'],
                'allowed_sessions': request.auth['allowed_sessions'],
            }

        self.server = create_server(self.app, self.port, remote_config=self.remote_cfg)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.ssl_ctx = ssl.create_default_context(cafile=str(self.cert))

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.tmpdir.cleanup()

    def https_req(self, method, path, body=None, headers=None):
        conn = http.client.HTTPSConnection('127.0.0.1', self.port, context=self.ssl_ctx, timeout=5)
        payload = json.dumps(body).encode('utf-8') if body is not None else None
        hdrs = {'Content-Type': 'application/json', **(headers or {})}
        conn.request(method, path, body=payload, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        status = resp.status
        conn.close()
        return status, json.loads(data.decode('utf-8')) if data else None

    def test_remote_https_enforces_host_origin_issues_bound_token_audits_and_revokes(self):
        # 1. Spoofed Host or Origin rejected with 403
        st, _ = self.https_req('GET', '/api/context', headers={'Host': 'evil.invalid'})
        self.assertEqual(st, 403)
        st, _ = self.https_req(
            'POST',
            '/api/remote/session',
            {'password': 'correct-horse-99', 'device_id': 'ios-1'},
            headers={'Origin': 'https://evil.invalid'},
        )
        self.assertEqual(st, 403)

        # 2. Wrong password fails 401
        st, _ = self.https_req(
            'POST',
            '/api/remote/session',
            {'password': 'wrong', 'device_id': 'ios-1'},
            headers={'Origin': f'https://127.0.0.1:{self.port}'},
        )
        self.assertEqual(st, 401)

        # 3. Valid sign-in issues server-validated token bound to principal/profile/grants
        st, session = self.https_req(
            'POST',
            '/api/remote/session',
            {'password': 'correct-horse-99', 'device_id': 'ios-phone-1', 'device_name': 'iPhone 16'},
            headers={'Origin': f'https://127.0.0.1:{self.port}'},
        )
        self.assertEqual(st, 200)
        token = session['token']
        self.assertTrue(token.startswith('mimi_rt_'))
        self.assertEqual(session['principal'], 'alice-owner')
        self.assertEqual(session['profile'], 'default')

        # 4. Authenticated feature call over TLS carries bound grants (never client-spoofed)
        st, ping = self.https_req(
            'GET',
            '/api/features/remote_probe/ping',
            headers={'Authorization': f'Bearer {token}', 'X-Principal': 'spoofed'},
        )
        self.assertEqual(st, 200)
        self.assertEqual(ping['principal'], 'alice-owner')
        self.assertEqual(ping['allowed_sessions'], ['sess-1'])

        # 5. List devices & verify audit log never leaks raw token or password
        st, devices_res = self.https_req(
            'GET',
            '/api/remote/devices',
            headers={'Authorization': f'Bearer {token}'},
        )
        self.assertEqual(st, 200)
        self.assertEqual(len(devices_res['devices']), 1)
        self.assertFalse(devices_res['devices'][0]['revoked'])
        audit_text = self.audit_log.read_text(encoding='utf-8')
        self.assertNotIn(token, audit_text)
        self.assertNotIn('correct-horse-99', audit_text)
        self.assertIn('session_issued', audit_text)

        # 6. Revoking device immediately invalidates token
        st, rev = self.https_req(
            'POST',
            '/api/remote/devices/revoke',
            {'device_id': 'ios-phone-1'},
            headers={'Authorization': f'Bearer {token}', 'X-Mimi-CSRF': '1'},
        )
        self.assertEqual(st, 200)
        self.assertEqual(rev['revoked_token_ids'], [session['token_id']])

        st, denied = self.https_req(
            'GET',
            '/api/features/remote_probe/ping',
            headers={'Authorization': f'Bearer {token}'},
        )
        self.assertEqual(st, 401)
        self.assertEqual(denied['error']['code'], 'AUTH_RETIRED')


if __name__ == '__main__':
    unittest.main()
