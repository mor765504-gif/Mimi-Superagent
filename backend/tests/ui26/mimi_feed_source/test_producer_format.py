import importlib.util
from pathlib import Path
import tempfile
import unittest

from adapters.ai_daily.ui26_feed import configured_service
from producer_artifacts import (HERE, VERSION, producer_report, producer_sections, write_artifacts)

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location('bili_producer_format', ROOT / 'deploy/mimi-bili/ui26_feed.py')
bili = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bili)
AUTH = {'authenticated': True, 'principal': 'controlled-producer-test'}


class ProducerFormatTests(unittest.TestCase):
    def test_pinned_sections_metadata_matches_reader(self):
        text = (HERE / 'fixtures/digest.md').read_text(encoding='utf-8')
        expected = producer_sections(text)
        self.assertEqual(len(expected), 2)
        actual = bili.parse_markdown(text)
        self.assertEqual([{k: r.get(k) for k in ('title', 'author', 'url')} for r in actual], expected)
        self.assertEqual(actual[0]['summary'], '先固定输入，再比较实际输出。')
        self.assertEqual(actual[0]['points'], ['保留失败证据', '标注来源范围'])

    def test_cumulative_reports_native_identity_details_and_read_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report, digest, text = write_artifacts(root)
            config = {'UI26_BILI_REPORTS_FILE': str(report), 'UI26_BILI_RUNTIME_VERSION': VERSION,
                      'UI26_BILI_ARTIFACT_ROOT': str(root)}
            service = configured_service(config)
            first = service.snapshot(AUTH)
            self.assertEqual(len(first['items']), 2)
            item = next(i for i in first['items'] if i['native_key'] == 'BV1test123')
            self.assertEqual(item['title'], producer_sections(text)[0]['title'])
            self.assertEqual(item['author'], '研究者甲')
            self.assertEqual(item['points'], ['保留失败证据', '标注来源范围'])
            self.assertIsNone(item['published_at'])
            self.assertIsNone(item['fetched_at'])
            self.assertEqual(item['freshness'], 'unknown')
            self.assertEqual(item['provenance']['artifact'], 'digests/first.md')
            self.assertEqual(item['provenance']['report'], 'reports.md')
            self.assertEqual(item['provenance']['runtime_version'], VERSION)
            revised = (HERE / 'fixtures/digest-revised.md').read_text(encoding='utf-8')
            latest = root / 'digests/latest.md'
            latest.write_text(revised, encoding='utf-8')
            with report.open('a', encoding='utf-8') as stream:
                stream.write(producer_report(revised, latest, '2026-10-26 10:00:00'))
                stream.write('\n## 2026-10-26 11:00:00 空轮\n关键词: [研究]\n')
            before = {str(p): p.read_bytes() for p in root.rglob('*') if p.is_file()}
            second = service.snapshot(AUTH)
            self.assertEqual({i['content_id'] for i in first['items']}, {i['content_id'] for i in second['items']})
            detail = service.detail(AUTH, item['content_id'])
            self.assertEqual(detail['title'], '可复现研究方法（修订）')
            self.assertEqual(detail['summary'], '修订摘要：先固定输入，再比较实际输出。')
            self.assertEqual(detail['author'], item['author'])
            self.assertEqual(detail['url'], item['url'])
            self.assertEqual(detail['provenance']['native_key'], item['native_key'])
            self.assertEqual(detail['provenance']['artifact'], 'digests/latest.md')
            self.assertEqual(detail['provenance']['report'], 'reports.md')
            self.assertEqual(second, service.snapshot(AUTH) | {'as_of': second['as_of']})
            self.assertEqual(before, {str(p): p.read_bytes() for p in root.rglob('*') if p.is_file()})
            latest.unlink()
            stale = service.detail(AUTH, item['content_id'])
            self.assertEqual(stale['freshness'], 'stale')
            self.assertEqual(stale['as_of'], detail['as_of'])
            self.assertEqual(stale['summary'], detail['summary'])

    def test_reference_root_is_mandatory_and_escape_never_read(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'allowed'
            root.mkdir()
            report, digest, text = write_artifacts(root)
            with self.assertRaises(ValueError):
                bili.BiliArtifactProvider(report, runtime_version=VERSION).read()
            outside = Path(directory) / 'outside.md'
            outside.write_text(text, encoding='utf-8')
            (root / 'escape.md').symlink_to(outside)
            read_text = Path.read_text
            for target in (outside, root / '../outside.md', root / 'escape.md', 'https://evil.test/digest.md'):
                report.write_text(producer_report(text, target), encoding='utf-8')
                accessed = []
                def track(path, *args, **kwargs):
                    accessed.append(path.resolve())
                    return read_text(path, *args, **kwargs)
                with patch.object(Path, 'read_text', track):
                    with self.assertRaises(ValueError):
                        bili.BiliArtifactProvider(report, runtime_version=VERSION, artifact_root=root).read()
                self.assertNotIn(outside.resolve(), accessed)
            report.write_text(producer_report(text, 'digests/first.md'), encoding='utf-8')
            self.assertEqual(len(bili.BiliArtifactProvider(report, runtime_version=VERSION, artifact_root=root).read()['items']), 2)


if __name__ == '__main__':
    unittest.main()
