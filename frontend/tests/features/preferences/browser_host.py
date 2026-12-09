"""Test-only I0 shell overlay. Copies shared assets unchanged to a temp root.

Fixture-labelled UI + real temporary Core persistence; no external service calls.
No shared worktree file, root registry, production DB or credentials are modified.
"""
import importlib.util
from pathlib import Path
import shutil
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
sys.path[:0] = [str(I0), str(ROOT / '.local/backend/core')]
from server.app import App, create_server
from assisthub_core.store import Store
from assisthub_core.preferences import PreferencesService


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    with tempfile.TemporaryDirectory(prefix='u08-browser-') as temp:
        stage = Path(temp)
        shutil.copyfile(I0 / 'index.html', stage / 'index.html')
        for directory in ('shell', 'shared', 'styles', 'assets'):
            shutil.copytree(I0 / 'web' / directory, stage / 'web' / directory)
        shutil.copytree(ROOT / 'web/features/preferences', stage / 'web/features/preferences')
        (stage / 'web/shell/feature-registry.generated.js').write_text(
            "export const featureEntries = [{id:'preferences', owner:'U08', "
            "load:()=>import('../features/preferences/feature.js')}];\n")
        store = Store(stage / 'core.db', stage / 'blobs')
        store.conn.executescript((ROOT / '.local/backend/core/assisthub_core/ui26_schema_preferences.sql').read_text())
        app = App(root=stage, fixture=True, services={'preferences': PreferencesService(store)})
        app.set_auth_provider(lambda request: {'authenticated': True, 'principal': 'u08-isolated-browser',
            'profile': {'timezone': 'Asia/Shanghai'}, 'allowed_sessions': [], 'allowed_seats': []})
        spec = importlib.util.spec_from_file_location('u08_browser_preferences', ROOT / 'server/features/preferences/feature.py')
        feature = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(feature)
        feature.register(app)
        server = create_server(app, 18380)
        print('U08 ISOLATED CORE + FIXTURE SHELL http://127.0.0.1:18380', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
            store.close()


if __name__ == '__main__':
    main()
