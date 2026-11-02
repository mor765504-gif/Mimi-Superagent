import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

from adapters.ai_daily.feed import FeedUnavailable, parse_feed
from adapters.ai_daily.mcp_server import Source, CACHE_S
from adapters.ai_daily.ui26_feed import (AiDailyProvider, FeedService, configured_service,
                                        content_id, project_issues, safe_url)

ROOT = Path(__file__).resolve().parents[3]
SAMPLE = ROOT / 'adapters/ai_daily/fixtures/feed_sample.xml'
spec = importlib.util.spec_from_file_location('bili_feed_test', ROOT / 'deploy/mimi-bili/ui26_feed.py')
bili = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bili)
AUTH = {'authenticated': True, 'principal': 'test-alice'}
NOW = '2026-10-26T01:00:00+00:00'


class FeedTests(unittest.TestCase):
    def test_actual_rss_parser_stable_identity_across_title_order_and_repeat(self):
        issues = parse_feed(SAMPLE.read_bytes())
        original = project_issues(issues)
        issues[0]['sections'].reverse()
        issues[0]['sections'][1]['items'].reverse()
        for section in issues[0]['sections']:
            for story in section['items']:
                story['title'] = 'revised title'
                story['n'] = 999
        revised = project_issues(issues)
        self.assertEqual({i['content_id'] for i in original}, {i['content_id'] for i in revised})
        self.assertNotEqual(original[0]['content_id'], content_id('bilibili', original[0]['native_key']))
        self.assertEqual(original, project_issues(parse_feed(SAMPLE.read_bytes())))
        self.assertIsNone(original[0]['author'])
        self.assertIsNone(original[0]['published_at'])
        self.assertEqual(original[0]['provenance']['issue_date'], '2026-09-23')
        self.assertEqual(original[0]['points'], [])
        issues[0]['sections'][0]['items'][0]['url'] = 'https://example.com/tool#original-section'
        anchored = next(i for i in project_issues(issues) if i['native_key'] == 'https://example.com/tool')
        self.assertEqual(anchored['url'], 'https://example.com/tool#original-section')

    def test_source_cache_failure_keeps_timestamp_and_marks_stale(self):
        elapsed, failing = [0], [False]
        def fetch():
            if failing[0]:
                raise FeedUnavailable('synthetic offline')
            return SAMPLE.read_bytes()
        provider = AiDailyProvider(Source(fetch, clock=lambda: elapsed[0]), clock=lambda: NOW)
        service = FeedService({'ai_daily': provider}, clock=lambda: NOW)
        first = service.snapshot(AUTH)
        self.assertEqual(first['items'][0]['freshness'], 'fresh')
        elapsed[0], failing[0] = CACHE_S + 1, True
        failed = service.snapshot(AUTH)
        self.assertEqual(failed['items'][0]['content_id'], first['items'][0]['content_id'])
        self.assertEqual(failed['items'][0]['fetched_at'], NOW)
        self.assertEqual(failed['items'][0]['freshness'], 'stale')
        self.assertEqual(failed['sources'][0]['status'], 'unavailable')
        self.assertEqual(service.snapshot({'authenticated': True, 'principal': 'bob'})['items'], [])

    def test_saved_artifact_is_unknown_not_newly_fetched(self):
        service = FeedService({'ai_daily': AiDailyProvider.from_file(SAMPLE)}, clock=lambda: NOW)
        result = service.snapshot(AUTH)
        self.assertTrue(result['items'])
        self.assertEqual(result['items'][0]['freshness'], 'unknown')
        self.assertIsNone(result['items'][0]['fetched_at'])
        self.assertTrue(result['items'][0]['as_of'])
        # The actual fixture has Model-X in a title AND another story summary.
        self.assertEqual({i['url'] for i in service.snapshot(AUTH, query='Model-X')['items']},
                         {'https://example.com/x', 'https://example.com/tool'})

    def test_saved_rss_resync_reads_revised_source_and_failure_is_stale(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'feed.xml'
            path.write_bytes(SAMPLE.read_bytes())
            service = configured_service({'UI26_AI_DAILY_FEED_FILE': str(path)})
            before = service.snapshot(AUTH)['items']
            path.write_bytes(SAMPLE.read_bytes().replace('示例公司'.encode(), '修订公司名称'.encode()))
            after = service.snapshot(AUTH)['items']
            self.assertEqual(before[0]['content_id'], after[0]['content_id'])
            self.assertNotEqual(before[0]['title'], after[0]['title'])
            path.unlink()
            self.assertEqual(service.snapshot(AUTH)['items'][0]['freshness'], 'stale')

    def test_auth_and_per_principal_binding(self):
        provider = AiDailyProvider.from_file(SAMPLE)
        service = FeedService(lambda principal: {'ai_daily': provider} if principal == AUTH['principal'] else {})
        alice = service.snapshot(AUTH)
        self.assertTrue(alice['items'])
        self.assertEqual(service.snapshot({'authenticated': True, 'principal': 'bob'})['items'], [])
        self.assertIsNone(service.detail({'authenticated': True, 'principal': 'bob'}, alice['items'][0]['content_id']))
        for auth in ({}, {'authenticated': True}, {'authenticated': False, 'principal': 'spoof'}):
            with self.assertRaises(PermissionError):
                service.snapshot(auth)

    def test_revoked_source_binding_does_not_expose_last_good_cache(self):
        providers = {'ai_daily': AiDailyProvider.from_file(SAMPLE)}
        service = FeedService(lambda principal: providers)
        self.assertTrue(service.snapshot(AUTH)['items'])
        providers.clear()
        self.assertEqual(service.snapshot(AUTH)['items'], [])

    def test_bili_actual_artifact_reader_is_repeatable_and_read_only(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'reports.md'
            path.write_text('## [原始视频](https://www.bilibili.com/video/BV1test123?p=1)\n摘要\n- 原要点\n')
            reader = bili.BiliArtifactProvider(path, runtime_version='explicit-test-export-v1')
            item = reader.read()['items'][0]
            path.write_text('## [修订标题](https://www.bilibili.com/video/BV1test123?tracking=new)\n修订摘要\n')
            revised = reader.read()['items'][0]
            self.assertEqual(item['content_id'], revised['content_id'])
            self.assertEqual(item['content_id'], 'feed:bilibili:BV1test123')
            self.assertEqual(item['points'], ['原要点'])
            self.assertEqual(item['url'], 'https://www.bilibili.com/video/BV1test123?p=1')
            self.assertIsNone(item['author'])
            self.assertIsNone(item['published_at'])
            self.assertIsNone(item['fetched_at'])
            self.assertEqual(revised['url'], 'https://www.bilibili.com/video/BV1test123?tracking=new')
            self.assertEqual(revised['provenance']['runtime_version'], 'explicit-test-export-v1')
            # Merely constructing the binding performs no reads and starts no job.
            self.assertEqual(configured_service({'UI26_BILI_REPORTS_FILE': str(path)}).snapshot(AUTH)['items'], [])
            concrete = configured_service({'UI26_BILI_REPORTS_FILE': str(path), 'UI26_BILI_RUNTIME_VERSION': 'chosen-v1'})
            self.assertEqual(concrete.snapshot(AUTH)['items'][0]['content_id'], item['content_id'])
            path.unlink()
            self.assertEqual(concrete.snapshot(AUTH)['items'][0]['freshness'], 'stale')

    def test_bili_rejects_unproven_identity_and_non_source_urls(self):
        for url in ('javascript:alert(1)', 'https://evil.test/video/BV1test', 'https://b23.tv/short'):
            with self.assertRaises(ValueError):
                bili.project_records([{'url': url}], runtime_version='v1')
        with self.assertRaises(ValueError):
            bili.project_records([{'url': 'https://www.bilibili.com/video/BV1test', 'bvid': 'BVother'}], runtime_version='v1')
        for url in ('https://user:secret@example.com/', 'https://example.com/\nscript', 'file:///private/test'):
            with self.assertRaises(ValueError):
                safe_url(url)
        self.assertEqual(safe_url('HTTPS://EXAMPLE.COM:443/x#frag'), 'https://example.com/x')

    def test_missing_source_is_unavailable_and_no_sample_fallback(self):
        service = configured_service({})
        result = service.snapshot(AUTH)
        self.assertEqual(result['items'], [])
        self.assertTrue(all(s['freshness'] == 'unavailable' for s in result['sources']))


if __name__ == '__main__':
    unittest.main()
