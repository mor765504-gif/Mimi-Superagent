"""Server & HTTP route tests for `/api/features/site_icons/resolve` and `/cache/site-icons/<filename>`."""
from __future__ import annotations

from io import BytesIO
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request as UrlRequest, urlopen

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = REPO_ROOT / 'frontend'
for p in (str(REPO_ROOT), str(REPO_ROOT / 'core'), str(FRONTEND_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from adapters.search_evidence.ref_binding import RefScope, ScopedRefRegistry
from adapters.search_evidence.site_icons import POSITIVE_TTL_SECONDS, PublicSiteIconResolver
from server.app import App, Request, create_server
from server.features.site_icons.feature import register
from server.shared.transport import ApiError


def _png_bytes(size=(96, 96), color=(18, 128, 220, 255)) -> bytes:
    im = Image.new('RGBA', size, color)
    buf = BytesIO()
    im.save(buf, format='PNG')
    return buf.getvalue()


class SiteIconsServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.cache_dir = self.root / 'cache' / 'site-icons'
        self.staging_root = self.root / 'staging' / 'site-icons'
        self.registry = ScopedRefRegistry(hmac_key=b's' * 32)
        self.allowed_origins = {'https://docs.python.org'}
        self.raw_png = _png_bytes()
        self.fetch_calls = []
        self.now = 100.0

        self.resolver = PublicSiteIconResolver(
            registry=self.registry,
            staging_root=self.staging_root,
            current_public_authority=lambda scope, origin: origin in self.allowed_origins,
            cache_dir=self.cache_dir,
            cache_url_prefix='/cache/site-icons',
            wall_clock=lambda: self.now,
        )

        def fake_fetch(url, origin, *, deadline, maximum, cancel_event):
            self.fetch_calls.append(url)
            if url == origin + '/':
                return b'<html><head><link rel="icon" href="/favicon.png"></head></html>', origin + '/'
            if url == origin + '/favicon.png':
                return self.raw_png, url
            return None, None

        self.resolver._fetch = fake_fetch
        self.authed = {'value': True}
        self.app = App(
            root=FRONTEND_DIR,
            fixture=False,
            services={
                'site_icons': self.resolver,
            },
        )
        self.app.set_auth_provider(
            lambda req: (
                {'authenticated': True, 'principal': 'owner-1', 'profile': 'p1'}
                if self.authed['value']
                else {'authenticated': False}
            )
        )
        # Exercise the real transport and favicon routes with an isolated feature mount.
        register(self.app)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_unauthenticated_requests_rejected(self):
        self.authed['value'] = False
        digest = hashlib.sha256(b'docs.python.org').hexdigest()
        with self.assertRaises(ApiError) as e1:
            self.app.handle(Request('GET', f'/cache/site-icons/{digest}.png', {}, {}))
        self.assertEqual(e1.exception.status, 401)
        with self.assertRaises(ApiError) as e2:
            self.app.handle(Request('POST', '/api/features/site_icons/resolve', {}, {}, json={'items': []}))
        self.assertEqual(e2.exception.status, 401)

    def test_batch_limits_ssrf_and_traversal_guards(self):
        # >16 items rejected
        with self.assertRaises(ApiError) as e_many:
            self.app.handle(
                Request(
                    'POST',
                    '/api/features/site_icons/resolve',
                    {},
                    {},
                    json={'items': [{'source_url': f'https://s{i}.org/'} for i in range(17)]},
                )
            )
        self.assertEqual(e_many.exception.status, 400)
        self.assertEqual(e_many.exception.code, 'TOO_MANY_ITEMS')

        # Mixed valid, SSRF/loopback, and denied-authority items
        status, body = self.app.handle(
            Request(
                'POST',
                '/api/features/site_icons/resolve',
                {},
                {},
                json={
                    'items': [
                        {'source_url': 'https://docs.python.org/3/library/pathlib.html'},
                        {'source_url': 'http://127.0.0.1:8080/admin'},
                        {'source_url': 'https://169.254.169.254/latest/meta-data/'},
                        {'source_url': 'https://unauthorized-site.org/'},
                    ]
                },
            )
        )
        self.assertEqual(status, 200)
        items = body['items']
        self.assertEqual(len(items), 4)
        digest = hashlib.sha256(b'docs.python.org').hexdigest()
        expected_url = f'/cache/site-icons/{digest}.png'
        self.assertEqual(items[0]['source'], 'cached_favicon')
        self.assertEqual(items[0]['favicon_host'], 'docs.python.org')
        self.assertEqual(items[0]['cached_favicon_url'], expected_url)

        # Denied/SSRF items return uniform fallback without acting as SSRF oracle
        for denied in items[1:]:
            self.assertEqual(denied['source'], 'system_fallback')
            self.assertIsNone(denied['cached_favicon_url'])
            self.assertIsNone(denied['favicon_host'])
        self.assertEqual(len(self.fetch_calls), 2)  # Only docs.python.org HTML + icon fetched

        # Bad/traversal filenames rejected
        for bad_name in ('bad.svg', 'nothex.png', f'{digest[:63]}.png', '..%2Fsecret.png'):
            with self.assertRaises(ApiError) as e_bad:
                self.app.handle(Request('GET', f'/cache/site-icons/{bad_name}', {}, {}))
            self.assertEqual(e_bad.exception.status, 400)

    def test_real_http_loopback_end_to_end(self):
        server = create_server(self.app, port=0)
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f'http://127.0.0.1:{port}'
            req = UrlRequest(
                base + '/api/features/site_icons/resolve',
                method='POST',
                data=json.dumps({'items': [{'source_url': 'https://docs.python.org/3/'}]}).encode('utf-8'),
                headers={
                    'Content-Type': 'application/json',
                    'Origin': base,
                },
            )
            with urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                payload = json.loads(resp.read().decode('utf-8'))
            icon_path = payload['items'][0]['cached_favicon_url']
            self.assertRegex(icon_path, r'^/cache/site-icons/[a-f0-9]{64}\.png$')

            with urlopen(base + icon_path, timeout=5) as img_resp:
                self.assertEqual(img_resp.status, 200)
                self.assertEqual(img_resp.headers.get('Content-Type'), 'image/png')
                self.assertEqual(img_resp.headers.get('X-Content-Type-Options'), 'nosniff')
                self.assertEqual(img_resp.headers.get('Cache-Control'), 'private, no-cache')
                img_bytes = img_resp.read()
            with Image.open(BytesIO(img_bytes)) as im:
                self.assertEqual(im.format, 'PNG')
                self.assertEqual(im.size, (64, 64))

            # Unauthenticated HTTP GET /cache/site-icons/<hash>.png -> 401
            self.authed['value'] = False
            with self.assertRaises(HTTPError) as err:
                urlopen(base + icon_path, timeout=5)
            self.assertEqual(err.exception.code, 401)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_svg_and_stale_or_invalid_cached_files_are_never_served(self):
        def resolve():
            status, body = self.app.handle(Request(
                'POST', '/api/features/site_icons/resolve', {}, {},
                json={'items': [{'source_url': 'https://docs.python.org/3/'}]},
            ))
            self.assertEqual(status, 200)
            return body['items'][0]

        def assert_absent(path):
            with self.assertRaises(ApiError) as err:
                self.app.handle(Request('GET', path, {}, {}))
            self.assertEqual(err.exception.status, 404)

        digest = hashlib.sha256(b'docs.python.org').hexdigest()
        path = f'/cache/site-icons/{digest}.png'
        file = self.cache_dir / f'{digest}.png'
        result = resolve()
        self.assertEqual(result['cached_favicon_url'], path)
        self.assertEqual(resolve(), result)
        self.assertEqual(len(self.fetch_calls), 2)

        svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        file.write_bytes(svg)
        assert_absent(path)
        file.unlink()
        other = self.cache_dir / 'other.png'
        other.write_bytes(_png_bytes((64, 64)))
        file.symlink_to(other)
        assert_absent(path)
        self.assertEqual(resolve(), result)
        self.assertFalse(file.is_symlink())
        self.assertEqual(len(self.fetch_calls), 4)

        self.now += POSITIVE_TTL_SECONDS
        assert_absent(path)
        self.raw_png = svg
        self.assertEqual(resolve()['source'], 'system_fallback')
        self.assertFalse(file.exists())
        assert_absent(path)
        self.assertEqual(resolve()['source'], 'system_fallback')
        self.assertEqual(len(self.fetch_calls), 7)
        self.assertTrue(other.exists())


if __name__ == '__main__':
    unittest.main()
