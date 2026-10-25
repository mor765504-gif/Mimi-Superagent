"""U06 regression only: actual U24 HTTP/Core, temp SQLite and saved RSS.
No writes to dependency checkouts, no provider calls, no Bilibili suite.
"""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[3]
U24 = ROOT.parent / 'U24'
sys.path.insert(0, str(U24 / 'tests/features/mimi_feed_state'))
from support import I0, make_host, create_server


def main():
    with tempfile.TemporaryDirectory(prefix='u06-read-state-') as directory:
        app, store, source = make_host(directory)
        original_auth = app.auth_provider
        controls = {'fail': False}
        app.auth_provider = lambda request: ({'authenticated': False}
            if controls['fail'] and request.path.endswith('/mimi_feed_state/get')
            else original_auth(request))

        @app.route('POST', '/api/features/mimi_feed_source/test-state-control')
        def control(request):
            controls['fail'] = request.json['fail']
            return {'test_only': True}

        @app.route('POST', '/api/features/mimi_feed_source/test-result')
        def result(request):
            output = Path(os.environ['UI26_FEED_BROWSER_RESULT'])
            output.write_text(json.dumps(request.json, ensure_ascii=False, indent=2))
            return {'recorded': True}

        server = create_server(app, 18369)
        base = server.RequestHandlerClass

        class Overlay(base):
            def serve(self):
                path = urlsplit(self.path).path
                if self.command not in ('GET', 'HEAD'):
                    return super().serve()
                if path == '/':
                    html = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<link rel="stylesheet" href="/web/styles/base.css"><title>U06 / U24 read-state regression</title>
<body><main style="max-width:720px;margin:40px auto;padding:24px;background:white">
<h1>Feed 已读状态</h1><div id="p-body"></div></main>
<script type="module" src="/web/read-state-check.mjs"></script></body></html>'''
                    return self.send_bytes(200, html.encode(), 'text/html; charset=utf-8')
                files = {
                    '/web/read-state-check.mjs': ROOT / 'tests/features/mimi_feed_source/read-state-check.mjs',
                    '/web/features/mimi_feed_source/feature.js': ROOT / 'web/features/mimi_feed_source/feature.js',
                    '/web/features/mimi_feed_state/feature.js': U24 / 'web/features/mimi_feed_state/feature.js',
                    '/web/shared/feed/content.js': ROOT / 'web/shared/feed/content.js',
                }
                if path in files:
                    return self.send_bytes(200, files[path].read_bytes(), 'text/javascript')
                return super().serve()
            do_GET = do_HEAD = serve

        server.RequestHandlerClass = Overlay
        print('Actual U06/U24 + I0 HTTP + U24 Core; temp DB; synthetic saved RSS; localhost only', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
            store.close()
            files = {}
            for module in list(sys.modules.values()):
                value = getattr(module, '__file__', None)
                if value:
                    p = Path(value).resolve()
                    if '/Documents/Codex/' in str(p) and p.is_file():
                        files[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest()
            Path(os.environ['UI26_FEED_BROWSER_RESULT']).with_name('python-dependencies.json').write_text(json.dumps(files, indent=2))


if __name__ == '__main__':
    main()
