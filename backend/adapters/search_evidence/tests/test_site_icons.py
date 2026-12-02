from io import BytesIO
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image
from PIL.PngImagePlugin import PngInfo

from adapters.link_intake.fetch import FetchError, SecureFetcher
from adapters.search_evidence.ref_binding import RefScope, ScopedRefRegistry
from adapters.search_evidence.site_icons import (
    NEGATIVE_TTL_SECONDS,
    POSITIVE_TTL_SECONDS,
    PublicSiteIconResolver,
    https_origin,
    icon_candidates,
    normalized_png,
)
from deploy.hermes.plugins.mimi_media_evidence.projector import MediaEvidenceProjector


def _make_png_bytes(size=(128, 128), color=(37, 84, 255, 255)) -> bytes:
    im = Image.new('RGBA', size, color)
    buf = BytesIO()
    im.save(buf, format='PNG')
    return buf.getvalue()


class SiteIconTests(unittest.TestCase):
    def test_origin_and_exact_host(self):
        self.assertEqual(https_origin('https://www.example.org/a?secret=x'), 'https://www.example.org')
        for value in ('http://127.0.0.1/a', 'https://[::1]/', 'https://localhost/',
                      'https://foo.local/', 'https://example.org:8443/',
                      'https://example.org@other.org/', 'javascript:alert(1)'):
            self.assertIsNone(https_origin(value))

    def test_html_links_and_fallback(self):
        origin = 'https://example.org'
        html = b"""<html><head><base href="https://evil.org/">
        <link rel="shortcut icon" href="/a.png"><link rel="icon" href="//evil.org/b.png">
        <link rel="icon" href="https://example.org.evil.org/f.png">
        <link rel="icon" href="/v.png?token=secret">
        <link rel="apple-touch-icon" href="/c.png"></head>
        <body><link rel="icon" href="/body.png"></body></html>"""
        self.assertEqual(icon_candidates(html, origin+'/', origin),
                         [origin+'/a.png', origin+'/c.png', origin+'/favicon.ico'])

    def test_scope_and_negative_cache(self):
        class Registry:
            def resolve_ref(self, ref, *, scope, return_unverified):
                return {'kind':'source','verified':True,'status':'active','source_url':'https://example.org/p'}
        calls=[]
        allowed=[True]
        service=PublicSiteIconResolver(registry=Registry(), staging_root='/unused',
                   current_public_authority=lambda scope, origin: allowed[0])
        service._retrieve=lambda *args, **kwargs: calls.append(args) or None
        scope=RefScope('owner','profile','session')
        self.assertIsNone(service.resolve('src:fixture', scope=scope))
        self.assertIsNone(service.resolve('src:fixture', scope=scope))
        self.assertEqual(len(calls),1)
        allowed[0]=False
        self.assertIsNone(service.resolve('src:fixture', scope=scope))
        self.assertEqual(len(calls),1)

    def test_persistent_disk_cache_ttl_eviction_and_resolve_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache_dir = root / 'cache'
            staging_root = root / 'staging'
            now_mono = [100.0]
            now_wall = [1700000000.0]
            fetch_calls = []
            allowed = [True]
            raw_png = _make_png_bytes((128, 128))

            def fake_fetch(url, origin, *, deadline, maximum, cancel_event):
                fetch_calls.append(url)
                if url == origin + '/':
                    return b'<html><head><link rel="icon" href="/assets/logo.png"></head></html>', origin + '/'
                if url == origin + '/assets/logo.png':
                    return raw_png, url
                return None, None

            resolver = PublicSiteIconResolver(
                registry=ScopedRefRegistry(hmac_key=b'0' * 32),
                staging_root=staging_root,
                current_public_authority=lambda scope, origin: allowed[0],
                capacity=2,
                clock=lambda: now_mono[0],
                wall_clock=lambda: now_wall[0],
                cache_dir=cache_dir,
                cache_url_prefix='/cache/site-icons',
            )
            resolver._fetch = fake_fetch

            scope = RefScope('owner', 'profile', 'sess-1')
            # SSRF / loopback / non-public URLs are rejected before any fetch
            for bad_url in ('http://127.0.0.1/a', 'https://10.0.0.5/x', 'https://localhost/',
                            'https://internal.local/a', 'https://user:pw@custom.org/a'):
                self.assertIsNone(resolver.resolve_url(bad_url, scope=scope))
            self.assertEqual(len(fetch_calls), 0)

            res1 = resolver.resolve_url('https://custom-site.org/article?q=1', scope=scope)
            self.assertIsNotNone(res1)
            self.assertEqual(res1['favicon_host'], 'custom-site.org')
            self.assertRegex(res1['cached_favicon_url'], r'^/cache/site-icons/[a-f0-9]{64}\.png$')

            digest = hashlib.sha256(b'custom-site.org').hexdigest()
            png_file = cache_dir / f'{digest}.png'
            self.assertTrue(png_file.is_file())
            self.assertEqual(stat.S_IMODE(png_file.stat().st_mode), 0o600)
            with Image.open(png_file) as im:
                self.assertEqual(im.format, 'PNG')
                self.assertEqual(im.size, (64, 64))

            index_data = json.loads((cache_dir / 'index.json').read_text(encoding='utf-8'))
            entry = index_data['entries'][digest]
            self.assertEqual(entry['status'], 'ok')
            self.assertEqual(entry['expires_at'] - entry['updated_at'], POSITIVE_TTL_SECONDS)

            # Second resolver sharing cache_dir reuses disk cache without calling _fetch
            resolver2 = PublicSiteIconResolver(
                registry=ScopedRefRegistry(hmac_key=b'0' * 32),
                staging_root=staging_root,
                current_public_authority=lambda scope, origin: allowed[0],
                capacity=2,
                clock=lambda: now_mono[0],
                wall_clock=lambda: now_wall[0],
                cache_dir=cache_dir,
                cache_url_prefix='/cache/site-icons',
            )
            resolver2._fetch = lambda *a, **kw: self.fail('disk cache should avoid refetch')
            res2 = resolver2.resolve_url('https://custom-site.org/other', scope=scope)
            self.assertEqual(res2, res1)

            # Revoking authority blocks even warm disk/memory cache hits
            allowed[0] = False
            self.assertIsNone(resolver2.resolve_url('https://custom-site.org/other', scope=scope))
            allowed[0] = True

            # Negative cache TTL = 15m (900s)
            now_wall[0] += 10
            now_mono[0] += 10
            miss_calls = []
            resolver._fetch = lambda url, origin, **kw: miss_calls.append(url) or (None, None)
            self.assertIsNone(resolver.resolve_url('https://missing-icon.org/', scope=scope))
            self.assertIsNone(resolver.resolve_url('https://missing-icon.org/', scope=scope))
            self.assertEqual(len(miss_calls), 2)  # 1 HTML + 1 /favicon.ico on first attempt only
            miss_digest = hashlib.sha256(b'missing-icon.org').hexdigest()
            index_data = json.loads((cache_dir / 'index.json').read_text(encoding='utf-8'))
            self.assertEqual(index_data['entries'][miss_digest]['status'], 'miss')
            self.assertEqual(
                index_data['entries'][miss_digest]['expires_at'] - index_data['entries'][miss_digest]['updated_at'],
                NEGATIVE_TTL_SECONDS,
            )

            # Capacity=2 eviction removes oldest entry + its PNG file
            now_wall[0] += 10
            now_mono[0] += 10
            resolver._fetch = fake_fetch
            res3 = resolver.resolve_url('https://third-site.org/', scope=scope)
            self.assertIsNotNone(res3)
            self.assertFalse(png_file.exists(), 'evicted host PNG must be removed')
            self.assertIsNone(resolver.read_cached_png(digest))
            self.assertEqual(resolver.resolve_url('https://custom-site.org/', scope=scope), res1)
            self.assertTrue(png_file.exists(), 'the original scope must refill an evicted PNG')

    def test_persistent_hits_keep_original_expiry(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = [100.0]
            resolver = PublicSiteIconResolver(
                registry=None,
                staging_root=Path(tmp) / 'staging',
                current_public_authority=lambda scope, origin: True,
                clock=lambda: now[0],
                wall_clock=lambda: now[0],
                cache_dir=Path(tmp) / 'cache',
                cache_url_prefix='/cache/site-icons',
            )
            url = 'https://public-docs.org/'
            scope = RefScope('owner', 'profile', 'first')
            second_scope = RefScope('owner', 'profile', 'second')
            digest = hashlib.sha256(b'public-docs.org').hexdigest()
            resolver._fetch = Mock(side_effect=[(None, None), (_make_png_bytes(), url + 'favicon.ico')])
            result = resolver.resolve_url(url, scope=scope)
            self.assertIsNotNone(result)
            now[0] += POSITIVE_TTL_SECONDS - 1
            self.assertEqual(resolver.resolve_url(url, scope=second_scope), result)
            self.assertEqual(resolver._fetch.call_count, 2)

            now[0] += 1
            self.assertIsNone(resolver.read_cached_png(digest))
            resolver._fetch = Mock(return_value=(None, None))
            self.assertIsNone(resolver.resolve_url(url, scope=second_scope))
            self.assertEqual(resolver._fetch.call_count, 2)
            now[0] += NEGATIVE_TTL_SECONDS - 1
            self.assertIsNone(resolver.resolve_url(url, scope=scope))
            self.assertEqual(resolver._fetch.call_count, 2)
            now[0] += 1
            self.assertIsNone(resolver.resolve_url(url, scope=scope))
            self.assertEqual(resolver._fetch.call_count, 4)

    def test_network_fetcher_rejects_nonpublic_dns_before_transport(self):
        url = 'https://public-docs.org/'
        for addresses in (
            ('127.0.0.1',), ('10.1.2.3',), ('169.254.169.254',),
            ('fd00::1',), ('93.184.216.34', '127.0.0.1'),
        ):
            with self.subTest(addresses=addresses), tempfile.TemporaryDirectory() as tmp:
                dns = Mock(spec=lambda host, port: None, return_value=addresses)
                transport = Mock(spec=['open'])
                resolver = PublicSiteIconResolver(
                    registry=None, staging_root=tmp, current_public_authority=lambda scope, origin: True,
                )
                with patch('adapters.search_evidence.site_icons.SecureFetcher',
                           side_effect=lambda root, **kwargs: SecureFetcher(
                               root, resolver=dns, transport=transport, **kwargs)):
                    self.assertIsNone(resolver.resolve_url(url, scope=RefScope('owner', 'profile', 'session')))
                self.assertEqual(dns.call_count, 2)
                transport.open.assert_not_called()

    def test_network_fetcher_checks_redirect_host_and_dns_before_transport(self):
        origin = 'https://public-docs.org'
        for location, dns_answers, dns_count in (
            ('https://other-docs.org/icon.png', [('93.184.216.34',)], 1),
            ('/icon.png', [('93.184.216.34',), ('127.0.0.1',)], 2),
        ):
            with self.subTest(location=location), tempfile.TemporaryDirectory() as tmp:
                dns = Mock(spec=lambda host, port: None, side_effect=dns_answers)
                transport = Mock(spec=['open'])
                transport.open.return_value.status = 302
                transport.open.return_value.headers = {'location': location}
                resolver = PublicSiteIconResolver(
                    registry=None, staging_root=tmp, current_public_authority=lambda scope, origin: True,
                )
                with patch('adapters.search_evidence.site_icons.SecureFetcher',
                           side_effect=lambda root, **kwargs: SecureFetcher(
                               root, resolver=dns, transport=transport, **kwargs)):
                    with self.assertRaises(FetchError):
                        resolver._fetch(origin + '/', origin, deadline=None, maximum=1024, cancel_event=None)
                self.assertEqual(dns.call_count, dns_count)
                transport.open.assert_called_once_with(origin + '/', ('93.184.216.34',))

    def test_normalization_preserves_aspect_ratio_and_strips_metadata(self):
        image = Image.new('RGBA', (128, 64), (37, 84, 255, 255))
        metadata = PngInfo()
        metadata.add_text('Comment', 'remote metadata')
        original = BytesIO()
        image.save(original, format='PNG', pnginfo=metadata)
        with Image.open(BytesIO(normalized_png(original.getvalue()))) as png:
            self.assertEqual(png.size, (64, 64))
            self.assertEqual(png.format, 'PNG')
            self.assertEqual(png.getbbox(), (0, 16, 64, 48))
            self.assertEqual(png.info, {})

    def test_remote_svg_rejected_by_normalized_png(self):
        svg_bytes = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        self.assertIsNone(normalized_png(svg_bytes))

    def test_projector_enriches_presentation_only_not_model_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reg = ScopedRefRegistry(hmac_key=b'k' * 32)
            raw_png = _make_png_bytes((32, 32))
            resolver = PublicSiteIconResolver(
                registry=reg,
                staging_root=root / 'staging',
                current_public_authority=lambda scope, origin: True,
                cache_dir=root / 'cache',
                cache_url_prefix='/cache/site-icons',
            )
            resolver._fetch = lambda url, origin, **kw: (
                (b'<html><head><link rel="icon" href="/f.png"></head></html>', origin + '/')
                if url == origin + '/'
                else (raw_png, url)
            )
            projector = MediaEvidenceProjector(reg, site_icon_resolver=resolver)
            scope = RefScope('owner', 'profile', 'sess-p', message_id='msg-1')
            out = projector.bind_tool_result(
                'web_search',
                {'results': [{'url': 'https://custom-docs.org/guide', 'title': 'Guide', 'snippet': 'hello'}]},
                scope=scope,
            )
            self.assertTrue(out['handled'])
            # Model payload must NOT receive favicon data
            model_json = json.dumps(out['result'])
            self.assertNotIn('cached_favicon_url', model_json)
            self.assertNotIn('favicon_host', model_json)
            # Presentation event DOES carry host-bound cached_favicon_url
            src_evt = out['event']['sources'][0]
            self.assertEqual(src_evt['favicon_host'], 'custom-docs.org')
            self.assertRegex(src_evt['cached_favicon_url'], r'^/cache/site-icons/[a-f0-9]{64}\.png$')
            # Followup context never includes favicon image/url
            followup = projector.build_followup_context(scope) or ''
            self.assertNotIn('/cache/site-icons/', followup)
            self.assertNotIn('cached_favicon_url', followup)


if __name__ == '__main__':
    unittest.main()
