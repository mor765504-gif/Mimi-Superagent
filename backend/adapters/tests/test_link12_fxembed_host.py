"""Synthetic X sources through real local MCP, daemon, Core and signed HTTP.

These tests require native host sockets; environment errors must not be skipped.
Recording LocalSink proves only the fixed local delivery contract, never Lark.
"""
import hashlib
import fcntl
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
import zipfile
from dataclasses import replace
from unittest.mock import patch

from adapters.link_intake.fetch import SecureFetcher
from adapters.link_intake.providers.x import XProvider, _oembed_url
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding
from adapters.link_intake.tests.test_x_acquisition import ID, OTHER, FX, post, raw, embed
from adapters.link_intake.tests.test_x_content import tweet, encoded
from adapters.share_intake.link_host import LinkHost, build_link_host, _InvocationAuthority
from adapters.share_intake.cache import SnapshotStore
from adapters.tests.test_link12_social_host import _SocialIntakeHarness, Backend, decoder
from adapters.link_intake.media_backend import MediaBackend, MediaError
from adapters.link_intake.tests.test_provider_chatgpt import Transport, Response

URL = 'https://x.com/fixture/status/' + ID


def assert_stage_cleanup(case, stage, *, media_lock=False):
    """No acquisition bytes remain; media tasks retain their stable lock inode."""
    expected = ['.ytdlp.lock'] if media_lock else []
    case.assertEqual(sorted(path.name for path in stage.iterdir()), expected)
    if not media_lock:
        return
    lock = stage / '.ytdlp.lock'
    before = lock.lstat()
    case.assertTrue(stat.S_ISREG(before.st_mode), 'media lock must be regular, not a symlink')
    fd = os.open(lock, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        opened = os.fstat(fd)
        case.assertTrue(stat.S_ISREG(opened.st_mode))
        case.assertEqual((opened.st_dev, opened.st_ino), (before.st_dev, before.st_ino))
        # A retained file is expected, a retained lock is not. Never unlink it
        # or ignore a busy/error result: all backend task contexts have exited.
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        after = lock.lstat()
        case.assertTrue(stat.S_ISREG(after.st_mode))
        case.assertEqual((after.st_dev, after.st_ino), (opened.st_dev, opened.st_ino))
        case.assertEqual(sorted(path.name for path in stage.iterdir()), expected)
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


class StageCleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.stage = Path(self.temp.name).resolve()
        self.stage.chmod(0o700)
    def test_empty_nonmedia_stage_and_explicit_media_lock_scope(self):
        assert_stage_cleanup(self, self.stage)
        with self.assertRaises(AssertionError):
            assert_stage_cleanup(self, self.stage, media_lock=True)
        with MediaBackend(self.stage).task():
            pass
        assert_stage_cleanup(self, self.stage, media_lock=True)
        with self.assertRaises(AssertionError):
            assert_stage_cleanup(self, self.stage)
    def test_success_and_failure_remove_content_and_reuse_unlocked_lock_inode(self):
        backend = MediaBackend(self.stage)
        identity = None
        for failed in (False, True):
            with self.subTest(failed=failed):
                try:
                    with backend.task() as task:
                        (task / 'media.part').write_bytes(b'synthetic partial media')
                        info = (self.stage / '.ytdlp.lock').lstat()
                        current = (info.st_dev, info.st_ino)
                        if identity is None:
                            identity = current
                        self.assertEqual(current, identity)
                        if failed:
                            raise MediaError('unavailable')
                except MediaError as exc:
                    self.assertTrue(failed)
                    self.assertEqual(exc.reason, 'unavailable')
                self.assertFalse(task.exists())
                assert_stage_cleanup(self, self.stage, media_lock=True)
                info = (self.stage / '.ytdlp.lock').lstat()
                self.assertEqual((info.st_dev, info.st_ino), identity)
    def test_leftover_files_and_task_directories_are_not_ignored(self):
        with MediaBackend(self.stage).task():
            pass
        for name, directory in (('stage-leftover', False), ('ytdlp-leftover', True)):
            with self.subTest(name=name):
                path = self.stage / name
                if directory:
                    path.mkdir()
                else:
                    path.write_bytes(b'unadopted content')
                with self.assertRaises(AssertionError):
                    assert_stage_cleanup(self, self.stage, media_lock=True)
                path.rmdir() if directory else path.unlink()
    def test_symlink_nonregular_and_held_fixed_lock_are_rejected(self):
        lock = self.stage / '.ytdlp.lock'
        lock.symlink_to('missing-target')
        with self.assertRaises(AssertionError):
            assert_stage_cleanup(self, self.stage, media_lock=True)
        lock.unlink()
        lock.mkdir()
        with self.assertRaises(AssertionError):
            assert_stage_cleanup(self, self.stage, media_lock=True)
        lock.rmdir()
        os.mkfifo(lock)
        with self.assertRaises(AssertionError):
            assert_stage_cleanup(self, self.stage, media_lock=True)
        lock.unlink()
        fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                assert_stage_cleanup(self, self.stage, media_lock=True)
        finally:
            os.close(fd)
        assert_stage_cleanup(self, self.stage, media_lock=True)


class FxTransport(Transport):
    """No real network; fail loudly on a duplicate or unplanned source request."""
    def __init__(self, *responses):
        super().__init__()
        self.responses.extend(responses)
    def open(self, url, addresses):
        if not self.responses:
            raise AssertionError('unexpected source request')
        return super().open(url, addresses)


class TrustedHostConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.stage = self.root / 'stage'; self.stage.mkdir(mode=0o700)
        self.blobs = self.root / 'blobs'; self.blobs.mkdir(mode=0o700)
    def host(self, context=None):
        return LinkHost(SecureFetcher(self.stage), None, self.blobs,
                        self.root / 'refs', social_context=context)
    def test_trusted_default_selects_fxembed(self):
        self.assertEqual(self.host().social_context['x_content_source'], 'fxembed')
    def test_host_accepts_only_finite_sources_and_preserves_overrides(self):
        for source in ('fxembed', 'oembed', 'syndication'):
            with self.subTest(source=source):
                self.assertEqual(self.host({'x_content_source': source}).social_context['x_content_source'], source)
        for context in ({'x_content_source': 'https://evil.example'}, {'x_endpoint': FX},
                        {'capture_original': False}, {'x_content_source': None}):
            with self.subTest(context=context), self.assertRaisesRegex(ValueError, 'social_host_context_invalid'):
                self.host(context)
    def test_build_host_defaults_and_explicit_host_env_overrides(self):
        env = {'SHARE_INTAKE_ADOPTER_SOCKET': str(self.root / 'unused.sock'),
               'ASSISTHUB_BLOB_DIR': str(self.blobs), 'SHARE_INTAKE_STAGING_DIR': str(self.stage)}
        store = SnapshotStore(self.root / 'cache')
        with patch('adapters.link_intake.media_backend.MediaBackend.from_env', return_value=None):
            self.assertEqual(build_link_host(env, store).social_context['x_content_source'], 'fxembed')
            for source in ('oembed', 'syndication', 'fxembed'):
                with self.subTest(source=source):
                    self.assertEqual(build_link_host(dict(env, SHARE_INTAKE_X_CONTENT_SOURCE=source), store)
                                     .social_context['x_content_source'], source)
            with self.assertRaisesRegex(ValueError, 'social_host_context_invalid'):
                build_link_host(dict(env, SHARE_INTAKE_X_CONTENT_SOURCE='https://evil.example'), store)
    def test_generic_provider_keeps_its_public_oembed_default(self):
        transport = FxTransport(Response(embed(), headers={'content-type': 'application/json'}))
        fetcher = SecureFetcher(self.stage, resolver=lambda h, p: ('93.184.216.34',), transport=transport)
        self.addCleanup(fetcher.discard_captures)
        provider = XProvider(fetcher, EphemeralLocators(HostBinding('owner', 'task', 'selector')))
        resolution = provider.resolve(URL, {'capture_original': True})
        self.assertEqual(resolution.candidates[0].candidate_id, 'original_oembed')
        self.assertEqual([call[0] for call in transport.calls], [_oembed_url(ID)])


class FxembedHostTests(_SocialIntakeHarness):
    def exercise_fx(self, body, *, channel='link', transport=None, **options):
        return self.exercise_channel(body, channel=channel, url=URL,
                                     transport=transport or FxTransport(), **options)
    def assert_capture(self, result, payloads, transport, root, body, source='fxembed', calls=None, *, media_lock=False):
        expected = hashlib.sha256(body).hexdigest()
        originals = [file for file in result['files'] if file.get('material_ref')]
        source_file = next(file for file in originals if file['filename'].endswith('original_' + source + '.json'))
        self.assertEqual(self.payload_by_filename[source_file['filename']], body)
        self.assertEqual(source_file['material_ref']['sha256'], expected)
        self.assertEqual((root / 'blobs' / expected).read_bytes(), body)
        self.assertEqual(result['completeness']['source_snapshot_sha256'], expected)
        canonical_file = next(file for file in result['files'] if file.get('representation') == 'derived_canonical')
        canonical = json.loads(self.payload_by_filename[canonical_file['filename']])
        self.assertEqual(canonical['source_snapshot_sha256'], expected)
        self.assertEqual(canonical['status_id'], ID)
        for file in result['files']:
            if file.get('derived_from'):
                self.assertEqual(file['derived_from'], source_file['material_ref'])
        self.assertEqual([call[0] for call in transport.calls], calls or [FX])
        assert_stage_cleanup(self, root / 'stage', media_lock=media_lock)
        return source_file
    def test_default_single_capture_is_adopted_parsed_and_downloaded_in_both_windows(self):
        for channel in ('secretary', 'link'):
            with self.subTest(channel=channel):
                body = raw()
                out, payloads, transport, root = self.exercise_fx(body, channel=channel)
                self.assertEqual(out['status'], 'ok')
                self.assert_capture(out, payloads, transport, root, body)
                self.assertIn('NOTE_TAIL', payloads['text/markdown'].decode())
                self.assertEqual(out['completeness']['text'], {'status': 'complete', 'expected': 1, 'observed': 1})
                self.assertTrue(self.local_sends)
                self.assertEqual({chat for chat, key in self.local_sends}, {'local-' + channel})
                for file in out['files']:
                    self.assertEqual(self.share.store.read_json(file['snapshot_id'], 'meta.json')['channel'], channel)
                self.assertTrue(out['cards_delivered'])  # local contract only

    def test_full_note_tail_and_offline_bundle_use_the_adopted_capture(self):
        value = post(); value.update(text='EXCERPT', is_note_tweet=True,
                                    raw_text={'text': 'PARAGRAPH\n' * 1000 + 'FULL_NOTE_TAIL', 'facets': []})
        body = raw(value)
        for channel in ('secretary', 'link'):
            with self.subTest(channel=channel):
                out, payloads, transport, root = self.exercise_fx(body, channel=channel)
                self.assertEqual(out['status'], 'ok')
                self.assert_capture(out, payloads, transport, root, body)
                self.assertIn('FULL_NOTE_TAIL', payloads['text/markdown'].decode())
                with zipfile.ZipFile(io.BytesIO(payloads['application/zip'])) as archive:
                    self.assertIn('FULL_NOTE_TAIL', archive.read('index.html').decode())

    def test_missing_media_note_and_article_stay_partial_without_source_retry(self):
        media_missing = post(); del media_missing['media']
        note_missing = post(); note_missing.update(text='EXCERPT', is_note_tweet=True)
        article_missing = post(); article_missing['article'] = {'id': OTHER, 'title': 'Preview'}
        for channel in ('secretary', 'link'):
            for value, gap, axis in ((media_missing, 'media_schema_missing', 'media'),
                                     (note_missing, 'long_text_source_missing', 'text'),
                                     (article_missing, 'article_body_missing', 'text')):
                with self.subTest(channel=channel, gap=gap):
                    body = raw(value)
                    out, payloads, transport, root = self.exercise_fx(body, channel=channel)
                    self.assertEqual(out['status'], 'partial')
                    self.assert_capture(out, payloads, transport, root, body)
                    self.assertIn(gap, out['completeness']['missing_reasons'])
                    self.assertNotEqual(out['completeness'][axis]['status'], 'complete')
                    self.assertIsNone(out['completeness'][axis]['expected'])

    def test_explicit_oembed_and_syndication_overrides_keep_their_capture_contract(self):
        for channel in ('secretary', 'link'):
            for source, body, endpoint, text_status in (
                ('oembed', embed(), _oembed_url(ID), 'partial'),
                ('syndication', encoded(tweet(text='SYNDICATION_TAIL', mediaDetails=[])),
                 'https://cdn.syndication.twimg.com/tweet-result?id=' + ID + '&lang=en&token=0', 'complete')):
                with self.subTest(channel=channel, source=source):
                    out, payloads, transport, root = self.exercise_fx(body, channel=channel,
                        social_context={'x_content_source': source})
                    self.assert_capture(out, payloads, transport, root, body, source, [endpoint])
                    self.assertEqual(out['completeness']['text']['status'], text_status)
                    if source == 'syndication':
                        self.assertIn('SYNDICATION_TAIL', payloads['text/markdown'].decode())
                    else:
                        self.assertEqual(out['status'], 'partial')

    def test_only_400_and_404_allow_one_oembed_fallback(self):
        for channel in ('secretary', 'link'):
            for status in (400, 404):
                with self.subTest(channel=channel, status=status):
                    body = embed(); transport = FxTransport(Response(status=status))
                    out, payloads, transport, root = self.exercise_fx(body, channel=channel, transport=transport)
                    self.assertEqual(out['status'], 'partial')
                    self.assert_capture(out, payloads, transport, root, body, 'oembed', [FX, _oembed_url(ID)])
                    self.assertEqual(out['completeness']['text']['status'], 'partial')
                    self.assertIsNone(out['completeness']['text']['expected'])
                    self.assertIn('source_text_completeness_unverified', out['completeness']['missing_reasons'])

    def test_denial_rate_limit_and_invalid_success_never_retry(self):
        for channel in ('secretary', 'link'):
            for status, body in ((403, b'challenge'), (429, b''),
                                 (200, b'<html>challenge</html>'), (200, embed())):
                with self.subTest(channel=channel, status=status, body=body[:20]):
                    transport = FxTransport(Response(body, status=status))
                    out, payloads, transport, root = self.exercise_fx(b'unused', channel=channel, transport=transport)
                    self.assertNotEqual(out['status'], 'ok')
                    self.assertEqual(out['files'], [])
                    self.assertEqual(payloads, {})
                    self.assertEqual([call[0] for call in transport.calls], [FX])
                    self.assertEqual(list((root / 'blobs').iterdir()), [])

    def test_failed_fallback_terminates_without_a_third_source_call(self):
        for channel in ('secretary', 'link'):
            for response in (Response(status=404), Response(status=429), Response(raw())):
                with self.subTest(channel=channel, response_status=response.status):
                    # Each response is used once per channel, including its stream.
                    fresh = Response(response.body.getvalue(), status=response.status)
                    transport = FxTransport(Response(status=404), fresh)
                    out, payloads, transport, root = self.exercise_fx(b'unused', channel=channel, transport=transport)
                    self.assertNotEqual(out['status'], 'ok')
                    self.assertEqual(payloads, {})
                    self.assertEqual([call[0] for call in transport.calls], [FX, _oembed_url(ID)])

    def test_wrong_post_cannot_be_replaced_by_its_matching_quote(self):
        value = post(); value.update(id=OTHER, url='https://x.com/fixture/status/' + OTHER, quote=post())
        for channel in ('secretary', 'link'):
            with self.subTest(channel=channel):
                out, payloads, transport, root = self.exercise_fx(raw(value), channel=channel)
                self.assertNotEqual(out['status'], 'ok')
                self.assertEqual(payloads, {})
                self.assertEqual([call[0] for call in transport.calls], [FX])
                self.assertEqual(list((root / 'blobs').iterdir()), [])

    def test_conflicting_parent_quote_identity_never_releases_wrong_quote_body(self):
        value = post(); value['quoted_tweet_id_str'] = OTHER
        quoted = post(); quoted.update(id='1000000000000000003', text='WRONG_QUOTE',
                                       url='https://x.com/fixture/status/1000000000000000003')
        value['quote'] = quoted; body = raw(value)
        for channel in ('secretary', 'link'):
            with self.subTest(channel=channel):
                out, payloads, transport, root = self.exercise_fx(body, channel=channel)
                self.assertEqual(out['status'], 'partial')
                self.assert_capture(out, payloads, transport, root, body)
                self.assertEqual(out['completeness']['text']['status'], 'partial')
                self.assertNotIn('WRONG_QUOTE', payloads['text/markdown'].decode())
                with zipfile.ZipFile(io.BytesIO(payloads['application/zip'])) as archive:
                    self.assertNotIn('WRONG_QUOTE', archive.read('index.html').decode())

    def test_wrong_source_stage_and_endpoint_cannot_be_adopted(self):
        fetch = SecureFetcher.fetch
        resolve = XProvider.resolve
        for channel in ('secretary', 'link'):
            for defect in ('source', 'stage_hash', 'endpoint', 'endpoint_post'):
                def changed_fetch(fetcher, candidate, url):
                    stage = fetch(fetcher, candidate, url)
                    if candidate.candidate_id == 'original_fxembed':
                        if defect == 'stage_hash': return replace(stage, sha256='0' * 64)
                        if defect == 'endpoint': return replace(stage, effective_url='https://evil.example/status/' + ID)
                        if defect == 'endpoint_post': return replace(stage, effective_url=FX.replace(ID, OTHER))
                    return stage
                def changed_resolve(provider, url, context):
                    resolution = resolve(provider, url, context)
                    return replace(resolution, source='reddit') if defect == 'source' else resolution
                with self.subTest(channel=channel, defect=defect), \
                     patch.object(SecureFetcher, 'fetch', changed_fetch), patch.object(XProvider, 'resolve', changed_resolve):
                    out, payloads, transport, root = self.exercise_fx(raw(), channel=channel)
                    self.assertNotEqual(out['status'], 'ok')
                    self.assertEqual(payloads, {})
                    self.assertEqual([call[0] for call in transport.calls], [FX])
                    self.assertEqual(list((root / 'blobs').iterdir()), [])

    def test_revoked_authority_prevents_adoption_or_derived_release(self):
        authorize = _InvocationAuthority.authorize
        for channel in ('secretary', 'link'):
            for blocked in ('adopt', 'derive', 'export', 'derive_release'):
                def revoked(authority, selector, *, owner, task, resource, action):
                    if action == blocked: authority.active = False
                    return authorize(authority, selector, owner=owner, task=task, resource=resource, action=action)
                from adapters.link_intake.providers import x
                markdown = x.to_markdown
                def revoke_release(parsed, **kwargs):
                    text = markdown(parsed, **kwargs)
                    active[0].active = False
                    return text
                active = []
                initialize = _InvocationAuthority.__init__
                def remember(authority, *args):
                    initialize(authority, *args); active.append(authority)
                with self.subTest(channel=channel, blocked=blocked), \
                     patch.object(_InvocationAuthority, 'authorize', revoked), \
                     patch.object(_InvocationAuthority, '__init__', remember), \
                     patch.object(x, 'to_markdown', revoke_release if blocked == 'derive_release' else markdown):
                    out, payloads, transport, root = self.exercise_fx(raw(), channel=channel)
                    self.assertNotEqual(out['status'], 'ok')
                    self.assertNotIn('text/markdown', payloads)
                    self.assertFalse(any(file.get('derived') or file.get('derived_from') for file in out['files']))
                    self.assertEqual([call[0] for call in transport.calls], [FX])
                    if blocked == 'adopt':
                        self.assertEqual(payloads, {})
                        self.assertEqual(list((root / 'blobs').iterdir()), [])

    def test_model_source_endpoint_and_channel_arguments_cannot_override_host(self):
        for channel in ('secretary', 'link'):
            with self.subTest(channel=channel):
                body = raw()
                out, payloads, transport, root = self.exercise_fx(body, channel=channel,
                    model_arguments={'channel': 'link' if channel == 'secretary' else 'secretary',
                                     'x_content_source': 'oembed', 'x_endpoint': 'https://evil.example',
                                     'config': {'capture_original': False}})
                self.assertEqual(out['status'], 'ok')
                self.assert_capture(out, payloads, transport, root, body)
                self.assertEqual({chat for chat, key in self.local_sends}, {'local-' + channel})

    def test_fx_native_text_survives_source_first_video_supplementation(self):
        value = post(); value['media'] = {'photos': [], 'videos': [{'id': '643211948184596480'}]}
        body = raw(value)
        for channel in ('secretary', 'link'):
            with self.subTest(channel=channel), patch('adapters.link_intake.media_validate.validate_media', side_effect=decoder):
                Backend.calls = 0
                out, payloads, transport, root = self.exercise_fx(body, channel=channel, media_backend_factory=Backend)
                self.assert_capture(out, payloads, transport, root, body, media_lock=True)
                self.assertEqual(Backend.calls, 1)
                self.assertTrue(any(file['mime'] == 'video/mp4' for file in out['files']))
                self.assertIn('NOTE_TAIL', payloads['text/markdown'].decode())
                self.assertEqual(out['completeness']['text']['status'], 'complete')
                self.assertEqual(out['completeness']['media']['status'], 'complete')
                with zipfile.ZipFile(io.BytesIO(payloads['application/zip'])) as archive:
                    self.assertIn('NOTE_TAIL', archive.read('index.html').decode())
                    self.assertTrue(any(name.endswith('.mp4') for name in archive.namelist()))

    def test_failed_video_supplement_keeps_native_text_and_partial_media(self):
        value = post(); value['media'] = {'photos': [], 'videos': [{'id': '643211948184596480'}]}
        body = raw(value)
        for channel in ('secretary', 'link'):
            with self.subTest(channel=channel), patch.object(Backend, 'run', side_effect=MediaError('unavailable')):
                out, payloads, transport, root = self.exercise_fx(body, channel=channel, media_backend_factory=Backend)
                self.assert_capture(out, payloads, transport, root, body, media_lock=True)
                self.assertEqual(out['status'], 'partial')
                self.assertIn('NOTE_TAIL', payloads['text/markdown'].decode())
                self.assertNotEqual(out['completeness']['media']['status'], 'complete')


if __name__ == '__main__':
    unittest.main()
