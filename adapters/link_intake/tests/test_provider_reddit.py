"""Offline leaf checks using real SecureFetcher staging and bound locators."""
from datetime import datetime, timedelta, timezone
from dataclasses import replace
import io
import hashlib
import json
import os
from pathlib import Path
import tempfile
import traceback
import unittest
from unittest.mock import patch

from adapters.link_intake.contracts import LinkResolution
from adapters.link_intake.errors import ProviderResolutionError
from adapters.link_intake.fetch import FetchError, SecureFetcher
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.providers.reddit import RedditProvider, RedditResolutionError
from adapters.link_intake.retention import AuthorizationError, HostBinding, Retention
from adapters.link_intake.service import LinkIntakeService, ProviderRegistry


FIXTURES = Path(__file__).parent / 'fixtures' / 'reddit'
SCRATCH = Path('/private/tmp/ah-qle-resem9/tmp')
URL = 'https://www.reddit.com/r/synthetic/comments/abc123/a_title/'
COMMENT_URL = URL + 'def456/'
NOW = datetime(2026, 10, 7, tzinfo=timezone.utc)


class Response:
    def __init__(self, content=b'', status=200, headers=None):
        self.status = status
        self.headers = headers or {}
        self.body = io.BytesIO(content)
        self.closed = False
        self.read_sizes = []

    def read(self, size):
        self.read_sizes.append(size)
        return self.body.read(size)

    def close(self):
        self.closed = True


class Transport:
    def __init__(self):
        self.responses = []
        self.calls = []

    def open(self, url, addresses):
        self.calls.append((url, addresses))
        return self.responses.pop(0)


class RedditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=SCRATCH)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.now = NOW
        self.clock = lambda: self.now
        self.binding = HostBinding('synthetic-owner', 'leaf-test', 'current')
        self.vault = EphemeralLocators(self.binding, clock=self.clock)
        self.transport = Transport()
        self.dns_calls = []

        def dns(host, port):
            self.dns_calls.append((host, port))
            return ['93.184.216.34']

        self.fetcher = SecureFetcher(self.root, resolver=dns, transport=self.transport,
                                     clock=self.clock)
        self.provider = RedditProvider(fetcher=self.fetcher, locators=self.vault,
                                       clock=self.clock)

    def load(self, name):
        return json.loads((FIXTURES / name).read_text())

    def queue(self, payload):
        if not isinstance(payload, bytes):
            payload = json.dumps(payload).encode()
        response = Response(payload)
        self.transport.responses.append(response)
        return response

    def resolve_fixture(self, name, url=URL):
        self.queue((FIXTURES / name).read_bytes())
        return self.provider.resolve(url, {})

    def raw(self, candidate):
        return self.vault.resolve(candidate.locator, binding=self.binding)

    def post(self, name='text.json'):
        return self.load(name)[0]['data']['children'][0]['data']

    def test_supported_url_forms_and_lookalikes(self):
        urls = self.load('canonical_urls.json')
        for url in urls['supported']:
            with self.subTest(url=url):
                self.assertTrue(self.provider.can_handle(url))
        for url in urls['unsupported'] + [None, 12, 'not a URL']:
            with self.subTest(url=url):
                self.assertFalse(self.provider.can_handle(url))
        self.assertFalse(self.transport.calls)

    def test_aliases_normalize_to_payload_post_identity(self):
        for url in self.load('canonical_urls.json')['supported'][:5]:
            with self.subTest(url=url):
                result = self.resolve_fixture('text.json', url)
                self.assertEqual(result.source, 'reddit')
                self.assertEqual(result.source_id, 't3_abc123')
                self.assertEqual(result.canonical_url, 'https://www.reddit.com/r/synthetic/comments/abc123/')
                self.assertEqual(result.access, 'public')
        self.assertTrue(all('?utm' not in url for url, _ in self.transport.calls))

    def test_text_snapshot_is_real_listing_json_with_frozen_contract(self):
        response = self.queue((FIXTURES / 'text.json').read_bytes())
        result = self.provider.resolve(URL, {})
        self.assertIsInstance(result, LinkResolution)
        self.assertEqual(LinkResolution.from_dict(result.to_dict()), result)
        self.assertEqual(result.kind, 'text')
        self.assertEqual(result.title, 'A synthetic post')
        self.assertEqual(result.author, 'fixture_author')
        self.assertEqual(result.published_at, NOW.isoformat())
        self.assertEqual(len(result.candidates), 1)
        candidate = result.candidates[0]
        self.assertEqual((candidate.candidate_id, candidate.mime), ('source_json', 'application/json'))
        self.assertEqual(self.raw(candidate), 'https://www.reddit.com/r/synthetic/comments/abc123.json?raw_json=1&limit=100&depth=10')
        self.assertEqual(result.expires_at, (NOW + timedelta(hours=24)).isoformat())
        self.assertEqual(candidate.expires_at, (NOW + timedelta(hours=1)).isoformat())
        self.assertFalse({'sha256', 'blob_ref', 'material_ref'} & set(result.to_dict()))
        self.assertFalse(list(self.root.iterdir()))
        self.assertTrue(response.closed)
        self.assertTrue(all(0 < size <= 65536 for size in response.read_sizes))

    def test_parser_uses_payload_values_not_fixture_constants(self):
        data = self.load('text.json')
        post = data[0]['data']['children'][0]['data']
        post.update(id='fff111', name='t3_fff111', title='Another title', author='another',
                    permalink='/r/other/comments/fff111/another/', subreddit='other')
        self.queue(data)
        result = self.provider.resolve('https://redd.it/fff111', {})
        self.assertEqual((result.source_id, result.title, result.author), ('t3_fff111', 'Another title', 'another'))

    def test_comment_url_selects_nested_comment_and_uses_comment_identity(self):
        result = self.resolve_fixture('comment.json', COMMENT_URL)
        self.assertEqual(result.source_id, 't1_def456')
        self.assertEqual(result.canonical_url, 'https://www.reddit.com/r/synthetic/comments/abc123/_/def456/')
        self.assertEqual((result.kind, result.author), ('text', 'comment_author'))
        self.assertIn('/_/def456.json?', self.raw(result.candidates[0]))

    def test_documented_focal_comment_query_is_not_silently_treated_as_post(self):
        result = self.resolve_fixture('comment.json', URL + '?comment=def456&context=3')
        self.assertEqual(result.source_id, 't1_def456')
        self.assertEqual(result.author, 'comment_author')
        self.assertIn('/_/def456/', result.canonical_url)

    def test_conflicting_duplicate_or_invalid_focal_comment_query_refuses(self):
        for url in (URL + '?comment=', URL + '?comment=bad-id',
                    URL + '?comment=def456&comment=fff111',
                    COMMENT_URL + '?comment=fff111'):
            with self.subTest(url=url):
                self.assertFalse(self.provider.can_handle(url))

    def test_missing_deleted_or_wrong_parent_comment_does_not_return_post(self):
        for change, reason in [('missing', 'reddit_comment_unavailable'),
                               ('deleted', 'reddit_deleted_or_removed'),
                               ('parent', 'reddit_identity_mismatch')]:
            data = self.load('comment.json')
            comment = data[1]['data']['children'][0]['data']['replies']['data']['children'][0]['data']
            if change == 'missing':
                comment['id'] = 'other'
            elif change == 'deleted':
                comment['body'] = '[deleted]'
            else:
                comment['link_id'] = 't3_fff111'
            self.queue(data)
            with self.subTest(change=change):
                if change == 'deleted':
                    with self.assertRaises(ProviderResolutionError) as caught:
                        self.provider.resolve(COMMENT_URL, {})
                    self.assertEqual(caught.exception.reason, 'deleted')
                else:
                    with self.assertRaisesRegex(RedditResolutionError, reason):
                        self.provider.resolve(COMMENT_URL, {})

    def test_image_signed_url_is_vault_only_and_shorter_expiry_respected(self):
        result = self.resolve_fixture('image.json')
        self.assertEqual(result.kind, 'image')
        image = next(c for c in result.candidates if c.kind == 'image')
        self.assertEqual(image.mime, 'image/png')
        self.assertEqual(image.expires_at, (NOW + timedelta(minutes=15)).isoformat())
        self.assertIn('token=synthetic-only', self.raw(image))
        output = json.dumps(result.to_dict())
        self.assertNotIn('synthetic-only', output)
        self.assertNotIn('i.redd.it', output)
        self.now += timedelta(minutes=15)
        with self.assertRaises(AuthorizationError):
            self.raw(image)
        self.assertTrue(self.raw(result.candidates[0]))

    def test_provider_expired_or_invalid_signed_media_is_not_issued(self):
        for query in ('expires=1791331199', 'expires=unknown'):
            data = self.load('image.json')
            data[0]['data']['children'][0]['data']['url_overridden_by_dest'] = 'https://i.redd.it/image.png?' + query
            self.queue(data)
            result = self.provider.resolve(URL, {})
            self.assertEqual([c.candidate_id for c in result.candidates], ['source_json'])

    def test_duplicate_expiry_uses_earliest_and_aws_short_expiry(self):
        for query in ('expires=1791331500&expires=1791332100',
                      'X-Amz-Date=20261007T000000Z&X-Amz-Expires=300&X-Amz-Signature=synthetic-only'):
            data = self.load('image.json')
            data[0]['data']['children'][0]['data']['url_overridden_by_dest'] = 'https://i.redd.it/image.png?' + query
            self.queue(data)
            result = self.provider.resolve(URL, {})
            image = next(c for c in result.candidates if c.kind == 'image')
            self.assertEqual(image.expires_at, (NOW + timedelta(minutes=5)).isoformat())

    def test_preview_query_format_and_manifest_masquerading_as_fallback(self):
        data = self.load('image.json')
        data[0]['data']['children'][0]['data']['url_overridden_by_dest'] = 'https://preview.redd.it/image.jpg?format=webp&s=synthetic-only'
        self.queue(data)
        result = self.provider.resolve(URL, {})
        image = next(c for c in result.candidates if c.kind == 'image')
        self.assertEqual(image.mime, 'image/webp')
        data = self.load('video.json')
        data[0]['data']['children'][0]['data']['secure_media']['reddit_video']['fallback_url'] = 'https://v.redd.it/synthetic/HLSPlaylist.m3u8'
        self.queue(data)
        result = self.provider.resolve(URL, {})
        self.assertEqual([c.candidate_id for c in result.candidates], ['source_json'])

    def test_video_uses_only_explicit_direct_mp4_not_guessed_audio_or_manifests(self):
        result = self.resolve_fixture('video.json')
        self.assertEqual(result.kind, 'video')
        media = [c for c in result.candidates if c.candidate_id != 'source_json']
        self.assertEqual(len(media), 1)
        self.assertEqual(media[0].mime, 'video/mp4')
        self.assertEqual(self.raw(media[0]), 'https://v.redd.it/synthetic/DASH_720.mp4?source=fallback')
        self.assertEqual(len(self.transport.calls), 1)

    def test_gallery_order_gif_mp4_and_bad_item_not_fabricated(self):
        result = self.resolve_fixture('gallery.json')
        media = result.candidates[1:]
        self.assertEqual([c.mime for c in media], ['image/gif', 'video/mp4', 'image/jpeg'])
        self.assertEqual(self.raw(media[0]), 'https://i.redd.it/two.gif?a=1&b=2')
        self.assertEqual(self.raw(media[2]), 'https://i.redd.it/one.jpg')
        self.assertNotIn('bad.png', repr(result.to_dict()))
        self.assertEqual(len(set(c.candidate_id for c in media)), 3)

    def test_gallery_deduplicates_and_rejects_truncation(self):
        data = self.load('gallery.json')
        post = data[0]['data']['children'][0]['data']
        post['gallery_data']['items'].append({'media_id': 'one'})
        self.queue(data)
        result = self.provider.resolve(URL, {})
        self.assertEqual(len(result.candidates), 4)
        data = self.load('gallery.json')
        data[0]['data']['children'][0]['data']['gallery_data']['items'] *= 65
        self.queue(data)
        with self.assertRaisesRegex(RedditResolutionError, 'reddit_representation_limit'):
            self.provider.resolve(URL, {})

    def test_preview_representation_and_external_page_are_not_full_media(self):
        data = self.load('text.json')
        post = data[0]['data']['children'][0]['data']
        post.update(is_self=False, selftext='', url='https://example.org/story')
        post['preview'] = {'images': [{'source': {'url': 'https://preview.redd.it/preview.jpg?a=1&amp;b=2'}}]}
        self.queue(data)
        result = self.provider.resolve(URL, {})
        self.assertEqual(result.kind, 'web')
        preview = result.candidates[1]
        self.assertTrue(preview.candidate_id.startswith('preview_'))
        self.assertEqual(self.raw(preview), 'https://preview.redd.it/preview.jpg?a=1&b=2')
        self.assertEqual(len(self.transport.calls), 1)

    def test_private_payload_is_explicit_and_restricted_public_read_is_public(self):
        for name, expected in [('private.json', 'private'), ('restricted.json', 'public')]:
            result = self.resolve_fixture(name)
            self.assertEqual(result.access, expected)

    def test_unknown_access_fails_closed(self):
        data = self.load('text.json')
        data[0]['data']['children'][0]['data']['subreddit_type'] = 'unknown_future_kind'
        self.queue(data)
        with self.assertRaisesRegex(RedditResolutionError, 'reddit_access_unknown'):
            self.provider.resolve(URL, {})

    def test_deleted_private_rate_limit_and_not_found_fixtures(self):
        for name, reason in [('deleted.json', 'deleted'), ('removed.json', 'unavailable'),
                             ('private_error.json', 'private'), ('rate_limit.json', 'rate_limited'),
                             ('not_found.json', 'unavailable')]:
            self.queue((FIXTURES / name).read_bytes())
            with self.subTest(name=name), self.assertRaises(ProviderResolutionError) as caught:
                self.provider.resolve(URL, {})
            self.assertEqual(caught.exception.reason, reason)
            self.assertFalse(list(self.root.iterdir()))

    def test_non_200_statuses_preserve_typed_http_without_retry_or_body_read(self):
        for status in (100, 401, 403, 404, 410, 429, 503, 599):
            response = Response(b'private/raw?token=synthetic-only', status=status)
            self.transport.responses.append(response)
            count = len(self.transport.calls)
            with self.assertRaisesRegex(FetchError, '^http_failed$') as raised:
                self.provider.resolve(URL, {})
            self.assertEqual(raised.exception.http_status, status)
            self.assertEqual(vars(raised.exception), {'http_status': status})
            self.assertTrue(raised.exception.__suppress_context__)
            self.assertEqual(len(self.transport.calls), count + 1)
            self.assertTrue(response.closed)
            self.assertFalse(response.read_sizes)
            self.assertFalse(list(self.root.iterdir()))

    def test_html_metadata_snapshot_and_real_media(self):
        provider = RedditProvider(fetcher=self.fetcher, locators=self.vault,
                                  clock=self.clock, page_format='html')
        self.queue((FIXTURES / 'metadata.html').read_bytes())
        result = provider.resolve(URL, {})
        self.assertEqual((result.title, result.author), ('HTML synthetic post', 'html_author'))
        self.assertEqual(result.published_at, NOW.isoformat())
        self.assertEqual(result.candidates[0].mime, 'text/html')
        self.assertEqual([c.kind for c in result.candidates[1:]], ['video', 'image'])
        self.assertEqual(self.raw(result.candidates[0]), 'https://www.reddit.com/r/synthetic/comments/abc123/')
        self.assertNotIn('synthetic-only', json.dumps(result.to_dict()))

    def test_private_readable_html_uses_explicit_host_classification(self):
        provider = RedditProvider(fetcher=self.fetcher, locators=self.vault,
                                  clock=self.clock, page_format='html', html_access='private')
        self.queue((FIXTURES / 'metadata.html').read_bytes())
        result = provider.resolve(URL, {})
        self.assertEqual(result.access, 'private')

    def test_html_gates_and_unmatched_metadata_refuse(self):
        for name, reason in [('private.html', 'private'), ('rate_limit.html', 'rate_limited'),
                             ('deleted.html', 'deleted'), ('login.html', 'unavailable')]:
            self.queue((FIXTURES / name).read_bytes())
            with self.subTest(name=name), self.assertRaises(ProviderResolutionError) as caught:
                self.provider.resolve(URL, {})
            self.assertEqual(caught.exception.reason, reason)
        self.queue((FIXTURES / 'metadata.html').read_bytes().replace(b'abc123', b'fff111'))
        with self.assertRaisesRegex(RedditResolutionError, 'reddit_identity_mismatch'):
            self.provider.resolve(URL, {})

    def test_html_logo_untyped_embed_and_title_alone_are_not_post_acquisition(self):
        page = (FIXTURES / 'metadata.html').read_bytes()
        page = page.replace(b'https://i.redd.it/synthetic.png', b'https://www.redditstatic.com/icon.png')
        page = page.replace(b'content="video/mp4"', b'content="text/html"')
        self.queue(page)
        result = self.provider.resolve(URL, {})
        self.assertEqual([c.candidate_id for c in result.candidates], ['source_html'])
        self.queue(b'<html><head><title>Reddit</title></head><body>please wait</body></html>')
        with self.assertRaisesRegex(RedditResolutionError, 'reddit_html_metadata_unavailable'):
            self.provider.resolve(URL, {})

    def test_malformed_and_wrong_post_payloads_do_not_make_locators(self):
        for data in (b'not json', b'{broken', b'[]', b'{}', b'{"title":"fake"}'):
            self.queue(data)
            with self.subTest(data=data), self.assertRaises(RedditResolutionError):
                self.provider.resolve(URL, {})
        self.queue(self.load('text.json'))
        with self.assertRaisesRegex(RedditResolutionError, 'reddit_identity_mismatch'):
            self.provider.resolve('https://redd.it/fff111', {})
        self.assertFalse(self.vault._entries)

    def test_metadata_is_bounded_and_signed_query_cannot_leak_through_title(self):
        data = self.load('text.json')
        post = data[0]['data']['children'][0]['data']
        post.update(title='Look https://i.redd.it/a.png?token=synthetic-only\n' + 'x' * 6000,
                    author='[deleted]', created_utc='bad')
        self.queue(data)
        result = self.provider.resolve(URL, {})
        self.assertLessEqual(len(result.title), 4096)
        self.assertNotIn('synthetic-only', result.title)
        self.assertNotIn('\n', result.title)
        self.assertIsNone(result.author)
        self.assertIsNone(result.published_at)

    def test_uppercase_signed_url_in_metadata_is_also_redacted(self):
        data = self.load('text.json')
        data[0]['data']['children'][0]['data']['title'] = 'Look HTTPS://i.redd.it/a.png?cookie=synthetic-only'
        self.queue(data)
        result = self.provider.resolve(URL, {})
        self.assertNotIn('synthetic-only', json.dumps(result.to_dict()))

    def test_resolution_page_every_hop_is_checked_and_pinned(self):
        self.transport.responses = [Response(status=302, headers={'location': 'https://public.example/page'}),
                                    Response(status=307, headers={'location': 'http://169.254.169.254/latest'})]
        with self.assertRaisesRegex(RedditResolutionError, 'reddit_page_fetch_failed'):
            self.provider.resolve(URL, {})
        self.assertEqual(len(self.transport.calls), 2)
        self.assertEqual([h for h, _ in self.dns_calls], ['www.reddit.com', 'public.example'])
        self.assertTrue(all(addresses == ('93.184.216.34',) for _, addresses in self.transport.calls))
        self.assertFalse(list(self.root.iterdir()))

    def test_initial_private_or_mixed_dns_and_https_downgrade(self):
        for addresses in (['10.0.0.1'], ['93.184.216.34', '127.0.0.1']):
            self.fetcher.resolver = lambda h, p: addresses
            with self.assertRaisesRegex(RedditResolutionError, 'reddit_page_fetch_failed'):
                self.provider.resolve(URL, {})
            self.assertFalse(self.transport.calls)
        self.fetcher.resolver = lambda h, p: ['93.184.216.34']
        self.transport.responses = [Response(status=302, headers={'location': 'http://public.example/page'})]
        with self.assertRaisesRegex(RedditResolutionError, 'reddit_page_fetch_failed'):
            self.provider.resolve(URL, {})
        self.assertEqual(len(self.transport.calls), 1)

    def test_page_is_bounded_during_download_and_limit_does_not_mutate_host_fetcher(self):
        self.queue(b'x' * (2 * 1024 * 1024 + 1))
        with self.assertRaisesRegex(RedditResolutionError, 'reddit_page_fetch_failed'):
            self.provider.resolve(URL, {})
        self.assertEqual(self.fetcher.max_bytes, 100 * 1024 * 1024)
        self.assertFalse(list(self.root.iterdir()))

    def test_staging_root_swap_between_limit_clone_and_host_check_refuses(self):
        moved = self.root.parent / (self.root.name + '-moved')
        import shutil
        self.addCleanup(lambda: shutil.rmtree(moved, ignore_errors=True))
        original = self.fetcher._root_fd

        def swapped():
            fd = original()
            self.root.rename(moved)
            self.root.mkdir(mode=0o700)
            return fd

        with patch.object(self.fetcher, '_root_fd', side_effect=swapped):
            with self.assertRaisesRegex(RedditResolutionError, 'reddit_page_fetch_failed'):
                self.provider.resolve(URL, {})
        self.assertFalse(self.transport.calls)
        self.assertFalse(self.vault._entries)

    def test_naive_host_clock_refuses_before_network(self):
        provider = RedditProvider(fetcher=self.fetcher, locators=self.vault,
                                  clock=lambda: NOW.replace(tzinfo=None))
        with self.assertRaisesRegex(RedditResolutionError, 'reddit_host_clock_invalid'):
            provider.resolve(URL, {})
        self.assertFalse(self.transport.calls)

    def test_host_dependencies_must_be_real_bound_foundation_objects(self):
        provider = RedditProvider()
        with self.assertRaisesRegex(RedditResolutionError, 'reddit_host_dependencies_required'):
            provider.resolve(URL, {})
        with self.assertRaisesRegex(RedditResolutionError, 'reddit_host_dependencies_required'):
            provider.resolve(URL, {'fetcher': object(), 'locators': self.vault})
        self.queue(self.load('text.json'))
        result = provider.resolve(URL, {'fetcher': self.fetcher, 'locators': self.vault, 'clock': self.clock})
        self.assertEqual(result.source, 'reddit')

    def test_transport_exception_has_only_safe_error_text(self):
        with patch.object(self.transport, 'open', side_effect=OSError('https://private/?cookie=synthetic-only')):
            with self.assertRaises(RedditResolutionError) as raised:
                self.provider.resolve(URL, {})
        self.assertEqual(str(raised.exception), 'reddit_page_fetch_failed')
        self.assertTrue(raised.exception.__suppress_context__)
        self.assertFalse(list(self.root.iterdir()))

    def test_vault_binding_and_candidate_one_hour_expiry(self):
        result = self.resolve_fixture('text.json')
        candidate = result.candidates[0]
        with self.assertRaises(AuthorizationError):
            self.vault.resolve(candidate.locator, binding=HostBinding('other', 'leaf-test', 'current'))
        self.now += timedelta(hours=1)
        with self.assertRaises(AuthorizationError):
            self.raw(candidate)

    def test_service_registry_resolve_fetch_boundary_without_core_write(self):
        class AuthorityOnly:
            def authorize(inner, *args):
                return True

        class CoreForbidden:
            def service(inner, *args):
                raise AssertionError('leaf boundary never calls Core')

        service = LinkIntakeService(ProviderRegistry({'reddit': self.provider}), self.fetcher,
                                    CoreForbidden(), AuthorityOnly(), self.binding,
                                    self.vault, clock=self.clock)
        self.queue((FIXTURES / 'image.json').read_bytes())
        resolved = service.resolve(URL)
        self.assertEqual(resolved.status, 'ok')
        image = next(c for c in resolved.result.candidates if c.kind == 'image')
        content = b'\x89PNG\r\n\x1a\nsynthetic image bytes'
        self.queue(content)
        fetched = service.fetch(resolved.result, [image.candidate_id])[0]
        self.assertEqual(fetched.status, 'ok')
        self.assertIsNone(fetched.original)
        stage = service._staged[fetched.result]['stage']
        self.assertEqual((self.root / stage.name).read_bytes(), content)
        self.fetcher.discard(stage)

    def test_final_candidate_redirect_is_guarded_by_service_fetch(self):
        result = self.resolve_fixture('image.json')
        image = next(c for c in result.candidates if c.kind == 'image')
        self.transport.responses = [Response(status=302, headers={'location': 'http://127.0.0.1/secret'})]
        with self.assertRaises(FetchError):
            self.fetcher.fetch(image, self.raw(image))
        self.assertFalse(list(self.root.iterdir()))

    def test_no_dependency_or_shared_module_edits_required_for_registry_isolation(self):
        self.queue((FIXTURES / 'rate_limit.json').read_bytes())
        class Backup:
            def can_handle(inner, url):
                return True

            def resolve(inner, url, ctx):
                from adapters.link_intake.tests.test_contracts import resolution
                return resolution()

        result = ProviderRegistry({'reddit': self.provider, 'fixture': Backup()}).resolve(URL, {})
        self.assertEqual(result.source, 'fixture')


class RedditHTTPStatusTests(unittest.TestCase):
    """Real leaf/fetch/registry/service; offline replies and no Core invocation."""

    load = RedditTests.load
    queue = RedditTests.queue

    def setUp(self):
        RedditTests.setUp(self)

    def service(self, providers=None, authority=None):
        class CurrentAuthority:
            def authorize(inner, selector, **kwargs):
                return True

        temp = tempfile.TemporaryDirectory(dir=SCRATCH)
        self.addCleanup(temp.cleanup)
        retention = Retention(Path(temp.name) / 'retained', authority or CurrentAuthority())
        self.core_calls = []

        class CoreForbidden:
            def service(inner, *args):
                self.core_calls.append(args)
                raise AssertionError('resolve must never call Core')

        return LinkIntakeService(ProviderRegistry(providers or {'reddit': self.provider}),
                                 self.fetcher, CoreForbidden(), retention, self.binding,
                                 self.vault, clock=self.clock)

    def http_response(self, code):
        response = Response(b'synthetic-secret body https://private.invalid/?token=synthetic-secret',
                            status=code, headers={'set-cookie': 'synthetic-secret',
                                                 'x-private-url': 'https://private.invalid/?token=synthetic-secret'})
        self.transport.responses.append(response)
        return response

    def fallback(self):
        calls = []

        class Fallback:
            def can_handle(inner, url):
                return True

            def resolve(inner, url, ctx):
                from adapters.link_intake.tests.test_contracts import resolution
                calls.append(url)
                return replace(resolution(), source='fallback')

        return Fallback(), calls

    def assert_failure(self, service, receipt, status, reason):
        self.assertEqual((receipt.phase, receipt.status, receipt.reason), ('resolve', status, reason))
        self.assertIsNone(receipt.result)
        self.assertIsNone(receipt.original)
        self.assertFalse(service._resolved)
        self.assertFalse(service._staged)
        self.assertFalse(self.vault._entries)
        self.assertFalse(list(self.root.iterdir()))
        self.assertFalse(self.core_calls)
        encoded = json.dumps(receipt.to_dict())
        self.assertFalse(any(marker in encoded for marker in
                             ('synthetic-secret', 'private.invalid', 'locator:', 'cookie', 'token=')))

    def test_actual_registry_service_maps_terminal_http_for_json_and_html_modes(self):
        expected = {401: ('needs_authorization', 'http_access_denied'),
                    403: ('needs_authorization', 'http_access_denied'),
                    404: ('unavailable', 'not_found'), 410: ('unavailable', 'not_found'),
                    429: ('unavailable', 'rate_limited'),
                    100: ('unavailable', 'http_unavailable'), 201: ('unavailable', 'http_unavailable'),
                    418: ('unavailable', 'http_unavailable'), 500: ('unavailable', 'http_unavailable'),
                    503: ('unavailable', 'http_unavailable'), 599: ('unavailable', 'http_unavailable')}
        for page_format in ('json', 'html'):
            self.provider.page_format = page_format
            for code, (status, reason) in expected.items():
                with self.subTest(page_format=page_format, code=code):
                    response = self.http_response(code)
                    service = self.service()
                    count = len(self.transport.calls)
                    self.assert_failure(service, service.resolve(URL), status, reason)
                    self.assertEqual(len(self.transport.calls), count + 1)
                    self.assertTrue(response.closed)
                    self.assertFalse(response.read_sizes)
                    self.assertEqual(self.transport.calls[-1][1], ('93.184.216.34',))

    def test_typed_error_is_sanitized_even_when_legacy_args_and_context_have_secrets(self):
        for code in (100, 401, 403, 404, 410, 429, 503, 599):
            error = FetchError('https://private.invalid/?cookie=synthetic-secret', http_status=code)
            with self.subTest(code=code), patch.object(SecureFetcher, 'fetch', side_effect=error):
                with self.assertRaises(FetchError) as caught:
                    self.provider.resolve(URL, {})
                self.assertEqual(caught.exception.args, ('http_failed',))
                self.assertEqual(vars(caught.exception), {'http_status': code})
                self.assertIsNone(caught.exception.__cause__)
                self.assertTrue(caught.exception.__suppress_context__)
                rendered = ''.join(traceback.format_exception(caught.exception))
                self.assertFalse('synthetic-secret' in rendered)
                self.assertFalse('private.invalid' in rendered)
                service = self.service()
                receipt = service.resolve(URL)
                self.assertFalse('synthetic-secret' in json.dumps(receipt.to_dict()))
            self.assertFalse(list(self.root.iterdir()))
            self.assertFalse(self.vault._entries)

    def test_mutated_missing_or_broken_http_metadata_is_not_coerced(self):
        class IntLike(int):
            pass

        class BrokenMetadata(FetchError):
            def __getattribute__(inner, name):
                if name == 'http_status':
                    raise RuntimeError('synthetic-secret')
                return super().__getattribute__(name)

        errors = []
        for value in (None, '403', 403.0, True, False, 99, 600, {'status': 403}, IntLike(403)):
            error = FetchError('untrusted status=403 synthetic-secret')
            error.http_status = value
            errors.append(error)
        missing = FetchError('untrusted status=403 synthetic-secret')
        del missing.http_status
        errors.extend((missing, BrokenMetadata('untrusted status=403 synthetic-secret')))
        for index, error in enumerate(errors):
            with self.subTest(index=index), patch.object(SecureFetcher, 'fetch', side_effect=error):
                with self.assertRaises(RedditResolutionError) as caught:
                    self.provider.resolve(URL, {})
                self.assertEqual(str(caught.exception), 'reddit_page_fetch_failed')
                self.assertFalse(isinstance(caught.exception, FetchError))
                service = self.service()
                self.assert_failure(service, service.resolve(URL), 'failed', 'resolution_failed')

    def test_malformed_terminal_response_status_has_no_http_classification(self):
        class IntLike(int):
            pass

        for code in ('401', 403.0, True, None, 99, 600, IntLike(429)):
            with self.subTest(type=type(code).__name__):
                response = self.http_response(code)
                service = self.service()
                self.assert_failure(service, service.resolve(URL), 'failed', 'resolution_failed')
                self.assertTrue(response.closed)
                self.assertFalse(response.read_sizes)

    def test_legacy_non_http_errors_keep_their_old_sanitized_reasons(self):
        for reason, legacy in (('http_failed', 'reddit_http_unavailable'),
                               ('unsafe_address', 'reddit_page_fetch_failed'),
                               ('size_limit', 'reddit_page_fetch_failed'),
                               ('candidate_expired', 'reddit_page_fetch_failed'),
                               ('download_failed', 'reddit_page_fetch_failed')):
            with self.subTest(reason=reason), patch.object(SecureFetcher, 'fetch', side_effect=FetchError(reason)):
                with self.assertRaises(RedditResolutionError) as caught:
                    self.provider.resolve(URL, {})
                self.assertEqual(str(caught.exception), legacy)
                self.assertFalse(isinstance(caught.exception, FetchError))
                service = self.service()
                self.assert_failure(service, service.resolve(URL), 'failed', 'resolution_failed')

    def test_untyped_metadata_strings_and_typed_causes_do_not_supply_http_status(self):
        untyped = RuntimeError('HTTP 401 synthetic-secret')
        untyped.http_status = 401
        labelled = RedditResolutionError('reddit_private_or_restricted')
        labelled.http_status = 403
        try:
            raise FetchError('synthetic-secret', http_status=403)
        except FetchError as cause:
            wrapped = ValueError('http_failed 403')
            wrapped.__cause__ = cause
        for error in (untyped, labelled, wrapped):
            with self.subTest(type=type(error).__name__), patch.object(SecureFetcher, 'fetch', side_effect=error):
                service = self.service()
                self.assert_failure(service, service.resolve(URL), 'failed', 'resolution_failed')

    def test_payload_private_deleted_rate_and_not_found_labels_never_fabricate_http(self):
        reasons = {'private_error.json': 'private', 'deleted.json': 'deleted',
                   'removed.json': 'unavailable', 'rate_limit.json': 'rate_limited',
                   'not_found.json': 'unavailable', 'private.html': 'private',
                   'rate_limit.html': 'rate_limited', 'deleted.html': 'deleted', 'login.html': 'unavailable'}
        for name, reason in reasons.items():
            with self.subTest(fixture=name):
                self.queue((FIXTURES / name).read_bytes())
                with self.assertRaises(ProviderResolutionError) as caught:
                    self.provider.resolve(URL, {})
                self.assertIs(type(caught.exception), ProviderResolutionError)
                self.assertEqual(caught.exception.reason, reason)
                self.assertFalse(isinstance(caught.exception, FetchError))
                self.assertIsNone(getattr(caught.exception, 'http_status', None))
                self.queue((FIXTURES / name).read_bytes())
                service = self.service()
                self.assert_failure(service, service.resolve(URL),
                                    'needs_authorization' if reason == 'private' else 'unavailable', reason)

    def test_matching_successful_fallback_wins_after_each_actual_reddit_http_failure(self):
        for code in (401, 403, 404, 410, 429, 503):
            with self.subTest(code=code):
                response = self.http_response(code)
                fallback, calls = self.fallback()
                service = self.service({'reddit': self.provider, 'fallback': fallback})
                receipt = service.resolve(URL)
                self.assertEqual((receipt.status, receipt.result.source), ('ok', 'fallback'))
                self.assertEqual(calls, [URL])
                self.assertEqual(service._resolved, {receipt.result})
                self.assertFalse(service._staged)
                self.assertFalse(self.core_calls)
                self.assertFalse(self.vault._entries)
                self.assertFalse(list(self.root.iterdir()))
                self.assertTrue(response.closed)
                self.assertFalse(response.read_sizes)

    def test_matching_failure_aggregation_keeps_observed_reddit_code(self):
        for reddit_code, other_code, expected in ((429, 404, ('unavailable', 'rate_limited')),
                                                   (404, 429, ('unavailable', 'rate_limited')),
                                                   (410, 503, ('unavailable', 'http_unavailable')),
                                                   (403, 429, ('needs_authorization', 'http_access_denied'))):
            class OtherHTTP:
                def can_handle(inner, url):
                    return True

                def resolve(inner, url, ctx):
                    raise FetchError('synthetic-secret', http_status=other_code)

            with self.subTest(reddit=reddit_code, other=other_code):
                self.http_response(reddit_code)
                service = self.service({'reddit': self.provider, 'other': OtherHTTP()})
                self.assert_failure(service, service.resolve(URL), *expected)

    def test_probe_failures_nonmatches_and_invalid_results_are_isolated(self):
        class BrokenProbe:
            def can_handle(inner, url):
                raise FetchError('synthetic-secret', http_status=403)

        class Nonmatching:
            def can_handle(inner, url):
                return False

            def resolve(inner, url, ctx):
                raise AssertionError('must not be called')

        class InvalidResult:
            def can_handle(inner, url):
                return True

            def resolve(inner, url, ctx):
                return {'http_status': 401, 'cookie': 'synthetic-secret'}

        response = self.http_response(404)
        service = self.service({'probe': BrokenProbe(), 'no': Nonmatching(),
                                'invalid': InvalidResult(), 'reddit': self.provider})
        self.assert_failure(service, service.resolve(URL), 'unavailable', 'not_found')
        self.assertTrue(response.closed)
        self.assertEqual(len(self.transport.calls), 1)
        service = self.service()
        self.assert_failure(service, service.resolve('https://example.org/unhandled'),
                            'failed', 'resolution_failed')
        self.assertEqual(len(self.transport.calls), 1)

    def test_current_authority_denial_precedes_reddit_and_fallback(self):
        for grant in (False, None, 1, {'allow': True}, 'raise'):
            class Authority:
                def authorize(inner, selector, **kwargs):
                    if grant == 'raise':
                        raise RuntimeError('synthetic-secret')
                    return grant

            fallback, calls = self.fallback()
            service = self.service({'reddit': self.provider, 'fallback': fallback}, authority=Authority())
            with self.subTest(grant=type(grant).__name__), patch.object(self.provider, 'resolve', wraps=self.provider.resolve) as resolve:
                self.assert_failure(service, service.resolve(URL), 'needs_authorization', 'current_authority_required')
                resolve.assert_not_called()
                self.assertFalse(calls)
                self.assertFalse(self.transport.calls)

    def test_final_current_authority_check_rejects_a_successful_fallback(self):
        class Authority:
            def __init__(inner):
                inner.calls = 0

            def authorize(inner, selector, **kwargs):
                inner.calls += 1
                return inner.calls == 1

        self.http_response(403)
        fallback, calls = self.fallback()
        authority = Authority()
        service = self.service({'reddit': self.provider, 'fallback': fallback}, authority=authority)
        self.assert_failure(service, service.resolve(URL), 'needs_authorization', 'current_authority_required')
        self.assertEqual(calls, [URL])
        self.assertEqual(authority.calls, 2)

    def test_redirect_terminal_http_survives_and_ssrf_redirect_is_not_http_evidence(self):
        self.transport.responses = [Response(status=302, headers={'location': 'https://public.example/page'}),
                                    Response(status=403)]
        responses = list(self.transport.responses)
        service = self.service()
        self.assert_failure(service, service.resolve(URL), 'needs_authorization', 'http_access_denied')
        self.assertEqual([host for host, _ in self.dns_calls], ['www.reddit.com', 'public.example'])
        self.assertTrue(all(r.closed and not r.read_sizes for r in responses))
        count = len(self.transport.calls)
        self.transport.responses = [Response(status=302, headers={'location': 'http://169.254.169.254/latest'})]
        service = self.service()
        self.assert_failure(service, service.resolve(URL), 'failed', 'resolution_failed')
        self.assertEqual(len(self.transport.calls), count + 1)

    def test_actual_successful_html_media_and_private_json_keep_their_original_contract(self):
        for fixture, fmt, access in (('metadata.html', 'html', 'public'), ('private.json', 'json', 'private')):
            with self.subTest(fixture=fixture):
                self.provider.page_format = fmt
                self.queue((FIXTURES / fixture).read_bytes())
                service = self.service()
                receipt = service.resolve(URL)
                self.assertEqual(receipt.status, 'ok')
                self.assertEqual(receipt.result.access, access)
                self.assertEqual(receipt.result.expires_at, (NOW + timedelta(hours=24)).isoformat())
                self.assertEqual(receipt.result.candidates[0].expires_at, (NOW + timedelta(hours=1)).isoformat())
                self.assertEqual(receipt.result.candidates[0].mime, 'text/html' if fmt == 'html' else 'application/json')
                if fmt == 'html':
                    self.assertEqual([c.mime for c in receipt.result.candidates], ['text/html', 'video/mp4', 'image/png'])
                self.assertFalse('synthetic-only' in json.dumps(receipt.to_dict()))
                self.assertFalse(list(self.root.iterdir()))
                self.assertFalse(service._staged)
                self.assertFalse(self.core_calls)


class RedditPayloadAdaptationTests(unittest.TestCase):
    """HTTP200 fixtures through actual leaf/secure staging/registry/service."""
    setUp = RedditHTTPStatusTests.setUp
    load = RedditHTTPStatusTests.load
    queue = RedditHTTPStatusTests.queue
    service = RedditHTTPStatusTests.service
    assert_failure = RedditHTTPStatusTests.assert_failure

    def fixture(self, name):
        response = self.queue((FIXTURES / name).read_bytes())
        self.assertEqual(response.status, 200)
        return response

    def second_leaf(self):
        return RedditProvider(fetcher=self.fetcher, locators=self.vault, clock=self.clock)

    def test_existing_http200_fixtures_reach_exact_finite_api_and_actual_service(self):
        cases = {'private_error.json': 'private', 'private.html': 'private',
                 'deleted.json': 'deleted', 'deleted.html': 'deleted',
                 'rate_limit.json': 'rate_limited', 'rate_limit.html': 'rate_limited',
                 'removed.json': 'unavailable', 'not_found.json': 'unavailable',
                 'login.html': 'unavailable'}
        for name, reason in cases.items():
            with self.subTest(fixture=name):
                response = self.fixture(name)
                with self.assertRaises(ProviderResolutionError) as caught:
                    self.provider.resolve(URL, {})
                error = caught.exception
                self.assertIs(type(error), ProviderResolutionError)
                self.assertIs(type(error.reason), str)
                self.assertEqual(error.reason, reason)
                self.assertEqual(error.args, ('provider_resolution_failed',))
                self.assertEqual(str(error), 'provider_resolution_failed')
                self.assertFalse(isinstance(error, FetchError))
                self.assertFalse(hasattr(error, 'http_status'))
                self.assertEqual(vars(error), {})
                with self.assertRaises(AttributeError):
                    error.reason = 'private'
                self.assertTrue(response.closed and response.read_sizes)
                self.assertFalse(list(self.root.iterdir()))
                self.assertFalse(self.vault._entries)
                self.fixture(name)
                service = self.service()
                self.assert_failure(service, service.resolve(URL),
                                    'needs_authorization' if reason == 'private' else 'unavailable', reason)

    def test_ambiguous_platform_errors_never_claim_private_deleted_or_fake_http(self):
        for payload in ({'error': 401}, {'error': 403, 'message': 'Forbidden'},
                        {'error': 403, 'reason': 'restricted'}, {'error': 404}, {'error': 410},
                        {'error': 999, 'reason': 'private'}, {'error': '429'},
                        {'error': 429.0}, {'error': True, 'reason': 'private'}):
            with self.subTest(payload_type=type(payload['error']).__name__):
                self.queue(payload)
                service = self.service()
                self.assert_failure(service, service.resolve(URL), 'unavailable', 'unavailable')
        self.queue([{'kind': 'Listing', 'data': {'children': []}}])
        service = self.service()
        self.assert_failure(service, service.resolve(URL), 'unavailable', 'unavailable')

    def test_removed_content_is_unavailable_while_explicit_comment_deletion_is_deleted(self):
        for body, expected in (('[removed]', 'unavailable'), ('[deleted]', 'deleted')):
            data = self.load('comment.json')
            data[1]['data']['children'][0]['data']['replies']['data']['children'][0]['data']['body'] = body
            self.queue(data)
            service = self.service()
            self.assert_failure(service, service.resolve(COMMENT_URL), 'unavailable', expected)
        data = self.load('text.json')
        data[0]['data']['children'][0]['data'].update(removed=True, removed_by_category='moderator')
        self.queue(data)
        service = self.service()
        self.assert_failure(service, service.resolve(URL), 'unavailable', 'unavailable')

    def test_unknown_or_malformed_markers_remain_generic_failures(self):
        for payload in (b'{broken', b'{"message":"private deleted rate_limited"}',
                        b'<html><title>Private or deleted?</title><body>unknown challenge</body></html>'):
            self.queue(payload)
            service = self.service()
            self.assert_failure(service, service.resolve(URL), 'failed', 'resolution_failed')
        data = self.load('text.json')
        data[0]['data']['children'][0]['data']['subreddit_type'] = 'unknown_future_kind'
        self.queue(data)
        service = self.service()
        self.assert_failure(service, service.resolve(URL), 'failed', 'resolution_failed')

    def test_html_conflicting_gate_or_readable_metadata_is_not_specific_private_or_deleted(self):
        pages = [b'<html><body>This community is private. This post was deleted.</body></html>',
                 (FIXTURES / 'metadata.html').read_bytes().replace(
                     b'Synthetic readable post.', b'This community is private.'),
                 b'<html><body>This post was removed.</body></html>',
                 b"<html><body>You've been blocked by network security</body></html>"]
        for page in pages:
            self.queue(page)
            service = self.service()
            self.assert_failure(service, service.resolve(URL), 'unavailable', 'unavailable')

    def test_two_actual_leaf_payload_observations_agree_or_conflict_in_both_orders(self):
        for fixtures, expected in ((('private_error.json', 'private.html'), 'private'),
                                   (('deleted.json', 'deleted.html'), 'deleted'),
                                   (('rate_limit.json', 'rate_limit.html'), 'rate_limited'),
                                   (('private_error.json', 'deleted.json'), 'unavailable'),
                                   (('deleted.json', 'removed.json'), 'unavailable'),
                                   (('private_error.json', None), 'unavailable')):
            for ordered in (fixtures, tuple(reversed(fixtures))):
                with self.subTest(fixtures=ordered):
                    for name in ordered:
                        self.fixture(name) if name else self.queue(b'{broken')
                    service = self.service({'reddit': self.provider, 'second_reddit': self.second_leaf()})
                    count = len(self.transport.calls)
                    self.assert_failure(service, service.resolve(URL),
                                        'needs_authorization' if expected == 'private' else 'unavailable', expected)
                    self.assertEqual(len(self.transport.calls), count + 2)

    def test_actual_leaf_payload_and_observed_http_consensus_or_conflict(self):
        for fixture, code, status, reason in (
                ('private_error.json', 403, 'needs_authorization', 'http_access_denied'),
                ('deleted.json', 404, 'unavailable', 'not_found'),
                ('rate_limit.json', 429, 'unavailable', 'rate_limited'),
                ('private_error.json', 404, 'unavailable', 'unavailable'),
                ('deleted.json', 403, 'unavailable', 'unavailable')):
            for reverse in (False, True):
                with self.subTest(fixture=fixture, code=code, reverse=reverse):
                    if reverse:
                        self.transport.responses.append(Response(status=code))
                        self.fixture(fixture)
                    else:
                        self.fixture(fixture)
                        self.transport.responses.append(Response(status=code))
                    service = self.service({'reddit': self.provider, 'second_reddit': self.second_leaf()})
                    self.assert_failure(service, service.resolve(URL), status, reason)

    def test_successful_actual_reddit_leaf_fallback_wins_in_both_orders(self):
        for failure in ('private_error.json', 'deleted.json', 'rate_limit.json', 'removed.json'):
            for success_first in (False, True):
                with self.subTest(failure=failure, success_first=success_first):
                    failed_leaf = self.second_leaf()
                    successful_leaf = self.second_leaf()
                    if success_first:
                        self.fixture('metadata.html')
                        self.fixture(failure)
                        providers = {'reddit': successful_leaf, 'denied': failed_leaf}
                    else:
                        self.fixture(failure)
                        self.fixture('metadata.html')
                        providers = {'denied': failed_leaf, 'reddit': successful_leaf}
                    service = self.service(providers)
                    count = len(self.transport.calls)
                    receipt = service.resolve(URL)
                    self.assertEqual(receipt.status, 'ok')
                    self.assertEqual(receipt.result.source, 'reddit')
                    self.assertEqual([c.mime for c in receipt.result.candidates], ['text/html', 'video/mp4', 'image/png'])
                    self.assertEqual(len(self.transport.calls), count + (1 if success_first else 2))
                    self.assertFalse(service._staged or self.core_calls or list(self.root.iterdir()))
                    self.transport.responses.clear()

    def test_payload_errors_are_sanitized_even_when_received_page_contains_signed_urls(self):
        for name, reason in (('private_error.json', 'private'), ('deleted.json', 'deleted')):
            payload = self.load(name)
            if isinstance(payload, dict):
                payload['message'] = 'https://private.invalid/?cookie=synthetic-secret'
            else:
                payload[0]['data']['children'][0]['data']['title'] = 'https://private.invalid/?cookie=synthetic-secret'
            self.queue(payload)
            with self.assertRaises(ProviderResolutionError) as caught:
                self.provider.resolve(URL, {})
            self.assertEqual(caught.exception.reason, reason)
            rendered = ''.join(traceback.format_exception(caught.exception))
            self.assertFalse('synthetic-secret' in rendered or 'private.invalid' in rendered)
            self.queue(payload)
            service = self.service()
            self.assert_failure(service, service.resolve(URL),
                                'needs_authorization' if reason == 'private' else 'unavailable', reason)

    def test_actual_current_authority_gates_typed_payload_and_successful_fallback(self):
        class Denied:
            def authorize(inner, selector, **kwargs):
                return False

        response = self.fixture('private_error.json')
        service = self.service(authority=Denied())
        self.assert_failure(service, service.resolve(URL), 'needs_authorization', 'current_authority_required')
        self.assertFalse(response.read_sizes or self.transport.calls)
        self.transport.responses.clear()

        class Revoked:
            def __init__(inner):
                inner.calls = 0

            def authorize(inner, selector, **kwargs):
                inner.calls += 1
                return inner.calls == 1

        self.fixture('private_error.json')
        self.fixture('metadata.html')
        authority = Revoked()
        service = self.service({'denied': self.second_leaf(), 'reddit': self.second_leaf()}, authority=authority)
        receipt = service.resolve(URL)
        self.assertEqual((receipt.status, receipt.reason), ('needs_authorization', 'current_authority_required'))
        self.assertEqual(authority.calls, 2)
        self.assertIsNone(receipt.result)
        self.assertFalse(service._resolved or service._staged or self.core_calls or list(self.root.iterdir()))
        self.assertFalse('synthetic-only' in json.dumps(receipt.to_dict()))

    def test_readable_private_and_originals_survive_failed_optional_representations(self):
        payloads = [('private.json', self.load('private.json'), 'private'),
                    ('gallery.json', self.load('gallery.json'), 'public')]
        data = self.load('video.json')
        post = data[0]['data']['children'][0]['data']
        post['secure_media']['reddit_video'].pop('fallback_url')
        post['preview'] = {'images': [{'source': {'url': 'https://preview.redd.it/cover.jpg'}}]}
        payloads.append(('missing_video', data, 'public'))
        for name, payload, access in payloads:
            with self.subTest(name=name):
                self.queue(payload)
                service = self.service()
                receipt = service.resolve(URL)
                self.assertEqual(receipt.status, 'ok')
                self.assertEqual(receipt.result.access, access)
                self.assertEqual(receipt.result.candidates[0].mime, 'application/json')
                self.assertEqual(receipt.result.expires_at, (NOW + timedelta(hours=24)).isoformat())
                self.assertEqual(receipt.result.candidates[0].expires_at, (NOW + timedelta(hours=1)).isoformat())
                if name == 'gallery.json':
                    self.assertEqual([c.mime for c in receipt.result.candidates[1:]], ['image/gif', 'video/mp4', 'image/jpeg'])
                if name == 'missing_video':
                    self.assertEqual([c.mime for c in receipt.result.candidates], ['application/json', 'image/jpeg'])
                self.assertFalse(service._staged or self.core_calls or list(self.root.iterdir()))


class RedditSemanticTests(unittest.TestCase):
    """Real leaf, HTTP200 final bytes and actual synthetic Core boundaries."""
    def setUp(self):
        from assisthub_core.server import CoreServer
        from assisthub_core.core_protocol import CoreClient
        from adapters.link_intake.tests.test_service import Authority, NoDomainRecords
        self.temp = tempfile.TemporaryDirectory(dir=SCRATCH)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.stage_root = self.root / 'stage'
        self.stage_root.mkdir(mode=0o700)
        env = patch.dict(os.environ, {'ASSISTHUB_MATERIAL_STAGING_DIR': str(self.stage_root)})
        env.start()
        self.addCleanup(env.stop)
        self.server = CoreServer(self.root / 'db', self.root / 'blobs', self.root / 'public.sock',
                                 host_socket_path=self.root / 'host.sock', service_scopes={})
        self.server.start()
        self.addCleanup(self.server.stop)
        self.client = CoreClient(self.root / 'host.sock')
        self.authority = Authority()
        self.binding = HostBinding('synthetic-owner', 'reddit-semantic', 'current-source')
        self.clock = lambda: NOW
        self.retention = Retention(self.root / 'retained', self.authority, existing_records=NoDomainRecords())
        self.transport = Transport()
        self.dns_calls = []

        def dns(host, port):
            self.dns_calls.append((host, port))
            return ['93.184.216.34']

        self.fetcher = SecureFetcher(self.stage_root, resolver=dns, transport=self.transport, clock=self.clock)
        self.vault = EphemeralLocators(self.binding, clock=self.clock)
        self.provider = RedditProvider(fetcher=self.fetcher, locators=self.vault, clock=self.clock, page_format='html')
        self.registry = ProviderRegistry({'reddit': self.provider})
        self.service = LinkIntakeService(self.registry, self.fetcher, self.client, self.retention,
                                         self.binding, self.vault, clock=self.clock)
        self.html = (FIXTURES / 'metadata.html').read_bytes()

    def queue(self, body, mime='text/html', length=None):
        headers = {'content-type': mime, 'content-length': str(len(body) if length is None else length)}
        response = Response(body, status=200, headers=headers)
        self.transport.responses.append(response)
        return response

    def resolution(self):
        self.queue(self.html)
        receipt = self.service.resolve(URL)
        self.assertEqual(receipt.status, 'ok')
        self.assertEqual(receipt.result.candidates[0].candidate_id, 'source_html')
        return receipt.result

    def inject(self, resolution, body):
        # Owned host staging exercises pre-adopt independently of fetch semantics.
        candidate = resolution.candidates[0]
        self.queue(body)
        stage = self.fetcher.fetch(candidate, self.vault.resolve(candidate.locator, binding=self.binding))
        self.fetcher.verify_representation(stage, candidate.mime)
        token = 'stage:reddit-semantic-injected'
        self.service._staged[token] = {'resolution': resolution, 'candidate': candidate, 'stage': stage,
                                      'state': 'fetched', 'material': None, 'receipt': None}
        return token, stage

    def denied(self, receipt, reason='unavailable'):
        self.assertEqual((receipt.status, receipt.reason),
                         ('needs_authorization' if reason == 'private' else 'unavailable', reason))
        self.assertIsNone(receipt.result)
        self.assertIsNone(receipt.original)
        self.assertFalse(self.service._staged)
        self.assertFalse(list(self.stage_root.iterdir()))
        self.assertFalse(list((self.root / 'blobs').iterdir()))
        self.assertFalse(list((self.root / 'retained').iterdir()))
        self.assertNotIn('synthetic-only', str(receipt.to_dict()))

    def test_supported_html_actual_core_adoption_readback_and_both_validations(self):
        self.assertIn('validate_original', RedditProvider.__dict__)
        resolution = self.resolution()
        validator = RedditProvider.validate_original
        with patch.object(RedditProvider, 'validate_original', autospec=True, side_effect=validator) as validate, \
                patch.object(self.client, 'service', wraps=self.client.service) as rpc:
            self.queue(self.html)
            fetched = self.service.fetch(resolution, ['source_html'])[0]
            self.assertEqual(fetched.status, 'ok')
            adopted = self.service.adopt(fetched.result)
            self.assertEqual(adopted.status, 'ok')
            self.assertEqual(validate.call_count, 2)
            self.assertEqual(rpc.call_count, 1)
            self.assertEqual(self.service.adopt(fetched.result), adopted)
            self.assertEqual(rpc.call_count, 1)
        self.assertEqual(adopted.original.mime, 'text/html')
        self.assertEqual(adopted.original.sha256, hashlib.sha256(self.html).hexdigest())
        self.assertEqual(adopted.original.source_ref['source_id'], 't3_abc123')
        self.assertEqual(self.service.read(adopted.result, lambda ref: (self.root / 'blobs' / ref.blob_ref).read_bytes()), self.html)
        self.assertEqual(len(self.transport.calls), 2)  # inspection + original only
        self.assertFalse(list(self.stage_root.iterdir()))

    def test_private_readable_html_and_updated_readable_bytes_are_supported(self):
        self.provider.html_access = 'private'
        resolution = self.resolution()
        final = self.html.replace(b'Synthetic readable post.', b'Synthetic updated readable post.')
        self.queue(final)
        fetched = self.service.fetch(resolution, ['source_html'])[0]
        self.assertEqual(fetched.status, 'ok')
        adopted = self.service.adopt(fetched.result)
        self.assertEqual(adopted.status, 'ok')
        self.assertEqual(adopted.original.source_ref['access'], 'private')
        self.assertEqual(self.service.read(adopted.result, lambda ref: (self.root / 'blobs' / ref.blob_ref).read_bytes()), final)

    def test_wrong_identity_login_empty_shell_malformed_truncated_at_both_boundaries(self):
        negatives = [self.html.replace(b'abc123', b'fff111'), (FIXTURES / 'login.html').read_bytes(),
                     b'<html><head></head><body></body></html>',
                     self.html.replace(b'<article>Synthetic readable post.</article>', b'<script>bootApp()</script>'),
                     self.html.replace(b'<article>Synthetic readable post.</article>', b''),
                     self.html.replace(b'</article>', b'</section>'),
                     self.html.split(b'</article>')[0],
                     b'<html><head><meta property="og:title" content="incomplete"',
                     self.html.replace(b'Synthetic readable post.', b'Log in to continue')]
        for body in negatives:
            for phase in ('fetch', 'adopt'):
                with self.subTest(phase=phase, bytes=len(body)):
                    resolution = self.resolution()
                    with patch.object(self.client, 'service', wraps=self.client.service) as rpc:
                        if phase == 'fetch':
                            self.queue(body)
                            receipt = self.service.fetch(resolution, ['source_html'])[0]
                        else:
                            token, _ = self.inject(resolution, body)
                            receipt = self.service.adopt(token)
                        self.denied(receipt)
                        rpc.assert_not_called()

    def test_known_final_gate_reasons_only_from_existing_parser_evidence(self):
        for fixture, reason in (('private.html', 'private'), ('deleted.html', 'deleted'),
                                ('rate_limit.html', 'rate_limited')):
            for phase in ('fetch', 'adopt'):
                with self.subTest(fixture=fixture, phase=phase):
                    resolution = self.resolution()
                    body = (FIXTURES / fixture).read_bytes()
                    with patch.object(self.client, 'service', wraps=self.client.service) as rpc:
                        if phase == 'fetch':
                            self.queue(body)
                            receipt = self.service.fetch(resolution, ['source_html'])[0]
                        else:
                            token, _ = self.inject(resolution, body)
                            receipt = self.service.adopt(token)
                        self.denied(receipt, reason)
                        rpc.assert_not_called()

    def test_validator_reads_stage_without_network_writes_or_descriptor_mutation(self):
        resolution = self.resolution()
        token, stage = self.inject(resolution, self.html)
        path = self.stage_root / stage.name
        before = (stage, path.read_bytes(), path.stat().st_mtime_ns, dict(self.vault._entries))
        with patch.object(self.transport, 'open', side_effect=AssertionError('no network')), \
                patch.object(self.fetcher, 'fetch', side_effect=AssertionError('no refetch')), \
                patch.object(self.fetcher, 'discard', side_effect=AssertionError('no delete')):
            self.assertIs(self.provider.validate_original(resolution, resolution.candidates[0], stage), None)
            self.assertIs(self.registry.validate_original(resolution, resolution.candidates[0], stage), None)
        self.assertEqual(before, (stage, path.read_bytes(), path.stat().st_mtime_ns, dict(self.vault._entries)))
        self.assertEqual(len(self.transport.calls), 2)

    def test_validator_trusted_identity_and_candidate_shape_refuse_unknowns(self):
        resolution = self.resolution()
        _, stage = self.inject(resolution, self.html)
        candidate = resolution.candidates[0]
        for changed, c in ((replace(resolution, source='other'), candidate),
                           (replace(resolution, source_id='t3_fff111'), candidate),
                           (replace(resolution, canonical_url=COMMENT_URL), candidate),
                           (resolution, replace(candidate, candidate_id='not_original')),
                           (resolution, replace(candidate, mime='application/json'))):
            with self.subTest(source=changed.source, source_id=changed.source_id), self.assertRaises(ProviderResolutionError) as caught:
                self.provider.validate_original(changed, c, stage)
            self.assertIs(type(caught.exception), ProviderResolutionError)
            self.assertEqual(caught.exception.reason, 'unavailable')
            self.assertEqual(str(caught.exception), 'provider_resolution_failed')
        self.assertEqual(len(self.transport.calls), 2)

    def test_actual_empty_wire_length_mismatch_and_utf8_refuse_earlier_host_gates(self):
        for body, length in ((b'', 0), (self.html, len(self.html) + 1), (b'<html>\xff</html>', None)):
            resolution = self.resolution()
            self.queue(body, length=length)
            with patch.object(self.client, 'service', wraps=self.client.service) as rpc:
                receipt = self.service.fetch(resolution, ['source_html'])[0]
                self.assertEqual(receipt.status, 'failed')
                self.assertIsNone(receipt.result)
                self.assertFalse(self.service._staged or list(self.stage_root.iterdir()))
                rpc.assert_not_called()

    def test_optional_binary_adopts_despite_html_semantic_refusal(self):
        resolution = self.resolution()
        self.queue((FIXTURES / 'login.html').read_bytes())
        png = b'\x89PNG\r\n\x1a\n' + b'synthetic-png'
        self.queue(png, 'image/png')
        receipts = self.service.fetch(resolution, ['source_html', 'image_1'])
        self.assertEqual((receipts[0].status, receipts[0].reason), ('unavailable', 'unavailable'))
        self.assertEqual(receipts[1].status, 'ok')
        adopted = self.service.adopt(receipts[1].result)
        self.assertEqual(adopted.status, 'ok')
        self.assertEqual(adopted.original.mime, 'image/png')
        self.assertEqual(self.service.read(adopted.result, lambda ref: (self.root / 'blobs' / ref.blob_ref).read_bytes()), png)

    def test_true_json_actual_core_adoption_without_relabeling(self):
        self.provider.page_format = 'json'
        body = (FIXTURES / 'text.json').read_bytes()
        self.queue(body, 'application/json')
        resolution = self.service.resolve(URL).result
        self.assertEqual(resolution.candidates[0].mime, 'application/json')
        self.queue(body, 'application/json')
        with patch.object(self.client, 'service', wraps=self.client.service) as rpc:
            receipt = self.service.fetch(resolution, ['source_json'])[0]
            self.assertEqual(receipt.status, 'ok')
            adopted = self.service.adopt(receipt.result)
            self.assertEqual(adopted.status, 'ok', adopted)
            self.assertEqual(adopted.original.mime, 'application/json')
            self.assertEqual(rpc.call_count, 1)
            self.assertEqual(rpc.call_args.args[2]['declared_mime'], 'application/json')
            self.assertEqual(self.service.read(adopted.result,
                lambda ref: (self.root / 'blobs' / ref.blob_ref).read_bytes()), body)
            self.assertFalse(list(self.stage_root.iterdir()))

    def test_json_revalidates_identity_access_and_error_at_both_boundaries(self):
        self.provider.page_format = 'json'
        body = (FIXTURES / 'text.json').read_bytes()
        wrong = json.loads(body)
        wrong[0]['data']['children'][0]['data']['id'] = 'fff111'
        private = json.loads(body)
        private[0]['data']['children'][0]['data']['subreddit_type'] = 'private'
        negatives = [(json.dumps(wrong).encode(), 'unavailable'),
                     (json.dumps(private).encode(), 'private'),
                     ((FIXTURES / 'deleted.json').read_bytes(), 'deleted'),
                     ((FIXTURES / 'private_error.json').read_bytes(), 'private'),
                     ((FIXTURES / 'rate_limit.json').read_bytes(), 'rate_limited'),
                     (b'{broken', 'unavailable')]
        for final, reason in negatives:
            for phase in ('fetch', 'adopt'):
                with self.subTest(phase=phase, reason=reason):
                    self.queue(body, 'application/json')
                    resolution = self.service.resolve(URL).result
                    with patch.object(self.client, 'service', wraps=self.client.service) as rpc:
                        if phase == 'fetch':
                            self.queue(final, 'application/json')
                            receipt = self.service.fetch(resolution, ['source_json'])[0]
                        else:
                            token, _ = self.inject(resolution, final)
                            receipt = self.service.adopt(token)
                        self.denied(receipt, reason)
                        rpc.assert_not_called()

    def test_comment_json_actual_core_adoption_and_readback(self):
        self.provider.page_format = 'json'
        body = (FIXTURES / 'comment.json').read_bytes()
        self.queue(body, 'application/json')
        resolution = self.service.resolve(COMMENT_URL).result
        self.queue(body, 'application/json')
        receipt = self.service.fetch(resolution, ['source_json'])[0]
        self.assertEqual(receipt.status, 'ok')
        adopted = self.service.adopt(receipt.result)
        self.assertEqual(adopted.status, 'ok')
        self.assertEqual(adopted.original.source_ref['source_id'], 't1_def456')
        self.assertEqual(self.service.read(adopted.result,
            lambda ref: (self.root / 'blobs' / ref.blob_ref).read_bytes()), body)

    def test_host_context_dependencies_support_actual_html_adoption(self):
        self.provider = RedditProvider(page_format='html')
        self.registry = ProviderRegistry({'reddit': self.provider})
        self.service = LinkIntakeService(self.registry, self.fetcher, self.client, self.retention,
                                         self.binding, self.vault, clock=self.clock,
                                         provider_context={'fetcher': self.fetcher, 'locators': self.vault, 'clock': self.clock})
        resolution = self.resolution()
        self.queue(self.html)
        fetched = self.service.fetch(resolution, ['source_html'])[0]
        self.assertEqual(fetched.status, 'ok')
        self.assertEqual(self.service.adopt(fetched.result).status, 'ok')

    def test_current_authority_remains_required_after_semantic_success(self):
        resolution = self.resolution()
        self.queue(self.html)
        self.authority.allowed = False
        count = len(self.transport.calls)
        receipt = self.service.fetch(resolution, ['source_html'])[0]
        self.assertEqual((receipt.status, receipt.reason), ('needs_authorization', 'current_authority_required'))
        self.assertEqual(len(self.transport.calls), count)
        self.authority.allowed = True
        fetched = self.service.fetch(resolution, ['source_html'])[0]
        self.assertEqual(fetched.status, 'ok')
        self.authority.allowed = False
        with patch.object(self.client, 'service', wraps=self.client.service) as rpc:
            receipt = self.service.adopt(fetched.result)
            self.assertEqual((receipt.status, receipt.reason), ('needs_authorization', 'current_authority_required'))
            rpc.assert_not_called()
        self.authority.allowed = True
        self.assertEqual(self.service.adopt(fetched.result).status, 'ok')


if __name__ == '__main__':
    unittest.main()
