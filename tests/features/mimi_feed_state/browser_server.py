"""Actual I0 + U06/U24 UI/HTTP + Core temp DB. Synthetic saved RSS only.

Run from U24: python3 tests/features/mimi_feed_state/browser_server.py
Visit http://127.0.0.1:18549/ . No external source or Hermes calls.
"""
import json
from pathlib import Path
import tempfile
from urllib.parse import urlsplit
from support import ROOT, I0, U06, make_host, create_server


def main():
    with tempfile.TemporaryDirectory(prefix='u24-browser-') as directory:
        app, store, source = make_host(directory)
        records = []

        @app.route('POST', '/api/features/mimi_feed_state/test-control')
        def control(request):
            if request.json['mode'] == 'fail-write':
                store.conn.execute("CREATE TRIGGER u24_test_fail BEFORE INSERT ON feed_states BEGIN SELECT RAISE(ABORT,'isolated storage failure'); END")
            else:
                store.conn.execute('DROP TRIGGER IF EXISTS u24_test_fail')
            return {'test_only': True}

        @app.route('POST', '/api/features/mimi_feed_state/test-result')
        def result(request):
            records.append(request.json)
            (ROOT/'tests/features/mimi_feed_state/evidence/browser.json').write_text(json.dumps(records, ensure_ascii=False, indent=2))
            return {'recorded': True}

        server = create_server(app, 18549)
        base_handler = server.RequestHandlerClass

        class Overlay(base_handler):
            def serve(self):
                path = urlsplit(self.path).path
                if self.command not in ('GET', 'HEAD'): return super().serve()
                if path == '/':
                    html = (I0/'index.html').read_text().replace('</body>', '<script type="module" src="/web/u24-browser-check.mjs"></script></body>')
                    return self.send_bytes(200, html.encode(), 'text/html; charset=utf-8')
                if path == '/web/shell/feature-registry.generated.js':
                    js = "export const featureEntries=[{id:'mimi_feed_source',owner:'U06',load:()=>import('../features/mimi_feed_source/feature.js')},{id:'mimi_feed_state',owner:'U24',load:()=>import('../features/mimi_feed_state/feature.js')}];"
                    return self.send_bytes(200, js.encode(), 'text/javascript')
                files = {
                    '/web/u24-browser-check.mjs': ROOT/'tests/features/mimi_feed_state/browser-check.mjs',
                    '/web/features/mimi_feed_state/feature.js': ROOT/'web/features/mimi_feed_state/feature.js',
                    '/web/features/mimi_feed_source/feature.js': U06/'web/features/mimi_feed_source/feature.js',
                    '/web/shared/feed/content.js': U06/'web/shared/feed/content.js',
                }
                if path in files: return self.send_bytes(200, files[path].read_bytes(), 'text/javascript')
                return super().serve()
            do_GET = do_HEAD = serve
        server.RequestHandlerClass = Overlay
        print('U24 isolated actual I0/U06/Core host at http://127.0.0.1:18549/ ; saved synthetic RSS, temp DB, no live sends', flush=True)
        try: server.serve_forever()
        except KeyboardInterrupt: pass
        finally: server.server_close(); store.close()


if __name__ == '__main__': main()
