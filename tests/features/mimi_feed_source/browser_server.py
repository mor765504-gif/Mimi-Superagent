"""Isolated I0 host + U06 overlay. Test-only source controls; no external traffic.

Run: python3 tests/features/mimi_feed_source/browser_server.py
Open http://127.0.0.1:18369/ ; automated checks leave a stale detail visible.
The RSS and producer-shaped Bilibili digests are controlled fixtures, not live
news. Pure sections/report-format AST snippets verify the latter against the
C0-materialized pinned source; no job, login or commenting code is run.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[3]
I0 = ROOT.parent / 'I0'
sys.path[:0] = [str(ROOT), str(I0), str(ROOT / '.local/backend')]
from server.app import App, create_server
from server.features.mimi_feed_source.feature import register
from adapters.ai_daily.ui26_feed import configured_service
sys.path.insert(0, str(ROOT / '.local/backend/tests/ui26/mimi_feed_source'))
from producer_artifacts import HERE, VERSION, producer_report, write_artifacts


def main():
    with tempfile.TemporaryDirectory(prefix='u06-browser-') as directory:
        source = Path(directory) / 'feed.xml'
        raw = (ROOT / '.local/backend/adapters/ai_daily/fixtures/feed_sample.xml').read_bytes()
        source.write_bytes(raw)
        artifact_root = Path(directory) / 'bili'
        artifact_root.mkdir()
        report, digest, digest_text = write_artifacts(artifact_root)
        initial_report = report.read_text(encoding='utf-8')
        latest = artifact_root / 'digests/latest.md'
        service = configured_service({'UI26_AI_DAILY_FEED_FILE': str(source),
            'UI26_BILI_REPORTS_FILE': str(report), 'UI26_BILI_RUNTIME_VERSION': VERSION,
            'UI26_BILI_ARTIFACT_ROOT': str(artifact_root)})
        app = App(root=I0, services={'mimi_feed_source': service})
        app.set_auth_provider(lambda request: {'authenticated': True, 'principal': 'isolated-browser-fixture',
                                             'allowed_sessions': [], 'allowed_seats': []})
        register(app)
        app.features = ['mimi_feed_source']

        @app.route('POST', '/api/features/mimi_feed_source/test-source')
        def control(request):
            if request.json['mode'] == 'unavailable':
                source.unlink(missing_ok=True)
                latest.unlink(missing_ok=True)
            else:
                source.write_bytes(raw.replace('示例公司'.encode(), '修订公司名称'.encode()))
                revised = (HERE / 'fixtures/digest-revised.md').read_text(encoding='utf-8')
                latest.write_text(revised, encoding='utf-8')
                report.write_text(initial_report + producer_report(revised, latest, '2026-10-26 10:00:00'), encoding='utf-8')
            return {'test_only': True}

        @app.route('POST', '/api/features/mimi_feed_source/test-result')
        def result(request):
            output = Path(os.environ.get('UI26_FEED_BROWSER_RESULT',
                str(ROOT / 'tests/features/mimi_feed_source/evidence/attempt2/browser.json')))
            output.write_text(json.dumps(request.json, ensure_ascii=False, indent=2))
            return {'recorded': True}

        server = create_server(app, 18369)
        base_handler = server.RequestHandlerClass

        class Overlay(base_handler):
            def serve(self):
                path = urlsplit(self.path).path
                if self.command not in ('GET', 'HEAD'):
                    return super().serve()
                if path == '/':
                    # Each browser run starts from the same source artifact;
                    # the previous run deliberately deleted it to test failure.
                    source.write_bytes(raw)
                    digest.write_text(digest_text, encoding='utf-8')
                    report.write_text(initial_report, encoding='utf-8')
                    latest.unlink(missing_ok=True)
                    html = (I0 / 'index.html').read_text()
                    html = html.replace('</body>', '<script type="module" src="/web/u06-browser-check.mjs"></script></body>')
                    return self.send_bytes(200, html.encode(), 'text/html; charset=utf-8')
                if path == '/web/shell/feature-registry.generated.js':
                    return self.send_bytes(200, b"export const featureEntries=[{id:'mimi_feed_source',owner:'U06',load:()=>import('../features/mimi_feed_source/feature.js')}];", 'text/javascript')
                files = {
                    '/web/u06-browser-check.mjs': ROOT / 'tests/features/mimi_feed_source/browser-check.mjs',
                    '/web/features/mimi_feed_source/feature.js': ROOT / 'web/features/mimi_feed_source/feature.js',
                    '/web/shared/feed/content.js': ROOT / 'web/shared/feed/content.js',
                }
                if path in files:
                    return self.send_bytes(200, files[path].read_bytes(), 'text/javascript')
                return super().serve()
            do_GET = do_HEAD = serve

        server.RequestHandlerClass = Overlay
        print('U06 ISOLATED SOURCE FIXTURE http://127.0.0.1:18369/ (no U01/Hermes)', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()


if __name__ == '__main__':
    main()
