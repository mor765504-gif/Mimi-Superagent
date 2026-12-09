"""Disposable I0 shell + U25 real adapters/Core, controlled native-history fixture.
Never uses private data, production DBs, credentials or external services.
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import signal
import os
import tempfile

ROOT = Path(__file__).resolve().parents[3]
# Explicit separate-worktree selection wins; the paired checkout is the default.
_i0_override = os.environ.get('UI26_I0_ROOT')
I0 = (Path(_i0_override).expanduser() if _i0_override else
      ROOT if (ROOT / 'index.html').is_file() and (ROOT / 'server/app.py').is_file()
      else ROOT.parent / 'I0').resolve()
if not (I0 / 'index.html').is_file() or not (I0 / 'server/app.py').is_file():
    raise FileNotFoundError(f'Fixture frontend root is incomplete: {I0}; set UI26_I0_ROOT explicitly')
OUT = ROOT / 'tests/features/chat_feedback/evidence'
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / '.local/backend/core'))
sys.path.insert(0, str(I0))
from server.app import App, create_server
from assisthub_core.store import Store
spec = importlib.util.spec_from_file_location('u25_fixture_feature', ROOT / 'server/features/chat_feedback/feature.py')
feature = importlib.util.module_from_spec(spec)
spec.loader.exec_module(feature)


class NativeHistoryFixture:
    def request(self, service, path):
        # Actual fixed Hermes response schema, native IDs. No model or live history.
        assert service == 'hermes'
        sid = 's-b' if '/s-b/' in path else 's-a'
        return {'session_id': sid, 'data': [dict(id=mid, session_id=sid, role='assistant')
                for mid in ([81] if sid == 's-b' else [71,73])]}


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    with tempfile.TemporaryDirectory(prefix='u25-assembly-') as directory:
        assembled = Path(directory)
        (assembled / 'web').mkdir()
        shutil.copy2(I0 / 'index.html', assembled / 'index.html')
        for name in ['shell','shared','styles','assets']:
            shutil.copytree(I0 / 'web' / name, assembled / 'web' / name)
        shutil.copytree(ROOT / 'web/features/chat_feedback', assembled / 'web/features/chat_feedback')
        shutil.copytree(ROOT / 'server/features/chat_feedback', assembled / 'server/features/chat_feedback')
        (assembled / 'docs/worklines').mkdir(parents=True)
        shutil.copy2(I0 / 'docs/worklines/index.json', assembled / 'docs/worklines/index.json')
        subprocess.run(['node','--input-type=module','-e',
                        'import {buildRegistry} from "./tools/build-feature-registry.mjs"; await buildRegistry(process.argv[1]);',str(assembled)], cwd=I0,check=True)
        with Store(assembled / 'core.db', assembled / 'blobs') as store:
            schema = ROOT / '.local/backend/core/assisthub_core/ui26_schema_chat_feedback.sql'
            store.conn.executescript(schema.read_text())
            app = App(root=assembled,fixture=True,services={'chat_feedback':feature.bind_core(store,NativeHistoryFixture())})
            app.set_auth_provider(lambda request:dict(authenticated=True,principal='alice',profile='default',allowed_sessions=['s-a','s-b'],allowed_seats=[]))
            # Real I0 discovery/import, not a hand-authored feature table.
            sys.path.insert(0,str(assembled))
            app.register_features()
            assert app.features == ['chat_feedback'],app.features
            files = [ROOT / f for f in ['web/features/chat_feedback/feature.js','server/features/chat_feedback/feature.py',
                     '.local/backend/core/assisthub_core/chat_feedback.py','.local/backend/core/assisthub_core/ui26_schema_chat_feedback.sql']]
            files += [I0 / f for f in ['index.html','web/shell/main.js','web/shell/runtime.js','web/shell/prototype.js','server/app.py','tools/build-feature-registry.mjs']]
            (OUT / 'browser-sources.json').write_text(json.dumps({'scope':'real shell + U25 + Core; fixture Hermes history/identity; no live acceptance',
              'supplied_lab_head':'e572f160a18501b69c6aaa5c66abc76928da3d4f','supplied_backend_base':'6c09ec925395ead87fd97c95198a6c34b3db872d',
              'candidate':'uncommitted scoped files; hashes below identify tested content',
              'sha256':{str(f):hashlib.sha256(f.read_bytes()).hexdigest() for f in files}},indent=2))
            host = create_server(app,18550)
            print('U25 isolated fixture http://127.0.0.1:18550',flush=True)
            try: host.serve_forever()
            except KeyboardInterrupt: pass
            finally: host.server_close()


if __name__ == '__main__': main()
