"""Disposable real Core + real I0 shell + U23 feature. No live chat or secrets.

Copies only shell and its direct assets into a temporary static root. This does
not edit I0 or product root/package/registry. Every restart reopens --data-dir.
C0 can run this on ports 18530 or 18539 for browser acceptance.
"""
import argparse
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[3]
I0 = ROOT.parent / 'I0'
sys.path[:0] = [str(ROOT), str(I0), str(ROOT / '.local/backend/core')]
from server.app import App, create_server
from server.features.mimi_goals.feature import register
from assisthub_core.goals import GoalsService
from assisthub_core.store import Store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, choices=[18530, 18539], default=18530)
    parser.add_argument('--data-dir', type=Path, required=True)
    args = parser.parse_args()
    args.data_dir.mkdir(parents=True, exist_ok=True)
    store = Store(args.data_dir / 'core.db', args.data_dir / 'blobs')
    # Only the isolated test host applies the pending fragment, never lab startup.
    store.conn.executescript((ROOT / '.local/backend/core/assisthub_core/ui26_schema_mimi_goals.sql').read_text())
    with TemporaryDirectory(prefix='ui26-u23-') as temporary:
        stage = Path(temporary)
        shutil.copy2(I0 / 'index.html', stage / 'index.html')
        shutil.copytree(I0 / 'web/shell', stage / 'web/shell')
        (stage / 'web/styles').mkdir(parents=True)
        shutil.copy2(I0 / 'web/styles/base.css', stage / 'web/styles/base.css')
        (stage / 'web/shared/ui').mkdir(parents=True)
        for relative in ('web/shared/http.js', 'web/shared/ui/events.js'):
            shutil.copy2(I0 / relative, stage / relative)
        shutil.copytree(ROOT / 'web/features/mimi_goals', stage / 'web/features/mimi_goals')
        (stage / 'web/shell/feature-registry.generated.js').write_text(
            "export const featureEntries = [{id:'mimi_goals',owner:'U23',load:()=>import('../features/mimi_goals/feature.js')}];\n")
        index = stage / 'index.html'
        index.write_text(index.read_text().replace('<title>工坊</title>', '<title>U23 · 隔离 Core · 无 live 聊天</title>'))
        app = App(root=stage, services={'mimi_goals': GoalsService(store)})
        app.set_auth_provider(lambda request: {'authenticated': True, 'principal': 'isolated-u23', 'profile': 'private',
                                               'allowed_sessions': ['isolated-native-fixture'], 'allowed_seats': []})
        register(app)
        app.features.append('mimi_goals')
        server = create_server(app, args.port)
        print(f'ISOLATED_REAL_CORE http://127.0.0.1:{args.port}; NO_LIVE_CHAT', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
            store.close()


if __name__ == '__main__':
    main()
