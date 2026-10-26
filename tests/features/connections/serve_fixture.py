"""Isolated real I0 application, native UI + U07 + real Core; external services fixture.
Never production/live evidence. Run only on the assigned U07 loopback port.
"""
import importlib.util
from pathlib import Path
import shutil
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
from test_connections import ConnectionTests, IDENTITY
sys.path.insert(0, str(ROOT.parent / 'I0'))
from server.app import App, create_server


def main():
    setup = ConnectionTests()
    setup.setUp()
    try:
        with tempfile.TemporaryDirectory(prefix='browser-root-', dir=HERE) as directory:
            root = Path(directory)
            i0 = ROOT.parent / 'I0'
            shutil.copy2(i0 / 'index.html', root / 'index.html')
            shutil.copytree(i0 / 'web', root / 'web')
            shutil.copytree(ROOT / 'web/features/connections', root / 'web/features/connections', dirs_exist_ok=True)
            # Isolated assembly only: no production shell/registry mutation.
            (root / 'web/shell/feature-registry.generated.js').write_text(
                "export const featureEntries=[{id:'connections',owner:'U07',load:()=>import('../features/connections/feature.js')}];\n")
            app = App(root=root, fixture=True, services={
                'connections': setup.service, 'connections_auth': lambda request: IDENTITY})
            spec = importlib.util.spec_from_file_location('connections_feature', ROOT / 'server/features/connections/feature.py')
            feature = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(feature)
            feature.register(app)
            app.features = ['connections']
            server = create_server(app, 18370)
            print('FIXTURE real I0 shell/Core, external source fixtures http://127.0.0.1:18370', flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                print('fixture stopped', flush=True)
            finally:
                server.server_close()
    finally:
        setup.doCleanups()

if __name__ == '__main__':
    main()
