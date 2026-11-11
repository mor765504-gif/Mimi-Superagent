"""Local deterministic checks. Does not launch or own any browser/native window."""
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.request import Request, urlopen
from source_manifest import final_html, source_hashes, source_path, source_mapping

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent

class FinalFixture(unittest.TestCase):
    def test_original_entry_and_source_coverage(self):
        original = (ROOT / 'frontend/index.html').read_text()
        self.assertEqual(final_html(ROOT).replace('src="/frontend/tests/genui_d/shell-entry.mjs?final"', 'src="/web/shell/main.js"'), original)
        hashes = source_hashes(ROOT)
        for p in ['frontend/index.html', 'frontend/web/shell/prototype.js', 'frontend/web/shared/ui/thread-scroll.js', 'frontend/web/features/target_role/feature.js', 'frontend/web/shared/chat/send.js', 'frontend/web/shared/chat/session.js', 'frontend/web/shared/chat/stream.js', 'frontend/web/shared/genui/validate.mjs', 'deploy/hermes/ui26_blocks.py']:
            self.assertEqual(hashes[p], hashlib.sha256(source_path(ROOT, p).read_bytes()).hexdigest())

    def test_frozen_origin_and_actual_routes(self):
        with tempfile.TemporaryDirectory(prefix='genui-final-check-') as temp:
            frozen = Path(temp) / 'source'
            subprocess.run([sys.executable, str(HERE / 'freeze.py'), '--output', str(frozen)], check=True, capture_output=True)
            manifest = json.loads((frozen / 'manifest.json').read_text())
            self.assertNotIn('source_root', manifest)
            self.assertEqual(manifest['source_mapping'], source_mapping(ROOT))
            self.assertEqual(manifest['source_sha256'], source_hashes(ROOT))
            self.assertEqual(manifest['fixture_layout'], 'canonical flat test fixture')
            for logical, actual in manifest['source_mapping'].items():
                self.assertEqual(manifest['source_sha256'][logical],
                                 hashlib.sha256((ROOT / actual).read_bytes()).hexdigest())
                if logical not in manifest['derived_files']:
                    self.assertEqual(manifest['sha256'][logical], manifest['source_sha256'][logical])
            self.assertEqual(manifest['sha256'], source_hashes(frozen))
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
            proc = subprocess.Popen([sys.executable, str(frozen / 'frontend/tests/genui_d/integrated_server.py'), '--root', str(frozen), '--port', str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            base = f'http://127.0.0.1:{port}'
            def request(path, data=None):
                req = Request(base + path, data=None if data is None else json.dumps(data).encode(), headers={'Content-Type':'application/json'})
                with urlopen(req, timeout=20) as response:
                    return response.read()
            try:
                for _ in range(100):
                    if proc.poll() is not None:
                        self.fail(proc.stderr.read().decode())
                    try:
                        request('/d/counts')
                        break
                    except OSError:
                        time.sleep(.05)
                served = json.loads(request('/d/source'))
                self.assertEqual(served['sha256'], manifest['sha256'])
                self.assertEqual(served['source_mapping'], source_mapping(frozen))
                self.assertEqual(served['origins'], {'blocks': 'deploy/hermes/ui26_blocks.py',
                    'store': 'core/assisthub_core/store.py', 'app': 'frontend/server/app.py'})
                self.assertEqual(request('/d/final').decode(), final_html(frozen))
                self.assertEqual(request('/web/shell/prototype.js'), (frozen / 'frontend/web/shell/prototype.js').read_bytes())
                source = '```mimi-ui\n<Card title="fixture"><Slider name="hours" min="0" max="100" value="25"/></Card>\n```'
                for name, extra in [('assistant.completed', {'content':source}), ('run.completed', {}), ('chat:identity', {'stream_message_id':'wire', 'message_id':'native', 'role':'assistant', 'native_identity':'verified'})]:
                    request('/d/event', {'name':name,'payload':{'session_id':'s','origin_session_id':'s','run_id':'r','message_id':'wire',**extra}})
                body = json.loads(request('/api/features/gu_renderer/blocks?session_id=s&message_id=native'))
                self.assertTrue(body['record']['blocks'])
                self.assertEqual(body['record']['native_identity'], 'verified')
                self.assertEqual(body['record']['terminal'], 'completed')
                self.assertEqual(json.loads(request('/d/counts'))['turn'], 0)
            finally:
                proc.terminate()
                proc.communicate(timeout=10)

if __name__ == '__main__':
    unittest.main()
