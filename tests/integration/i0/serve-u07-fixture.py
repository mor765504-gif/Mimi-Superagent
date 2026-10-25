"""Disposable real U07/Core + real I0 assembly; external services are fixtures.

No U07/AssistHub checkout writes, no Git, no external network. All data is .local/.
The supplied commit refs are provenance inputs; SHA256 records the exact files used.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
U07 = Path(os.environ.get('UI26_U07_ROOT', str(ROOT.parent / 'U07'))).resolve()
OUT = ROOT / '.local/i0-attempt2'
OUT.mkdir(parents=True, exist_ok=True)
tempfile.tempdir = str(OUT)
sys.path.insert(0, str(ROOT))
from server.app import App, create_server


def main():
    spec = importlib.util.spec_from_file_location(
        'u07_external_fixture_setup', U07 / 'tests/features/connections/test_connections.py')
    fixtures = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixtures)
    setup = fixtures.ConnectionTests()
    setup.setUp()
    try:
        with tempfile.TemporaryDirectory(prefix='u07-assembly-', dir=OUT) as directory:
            root = Path(directory)
            shutil.copy2(ROOT / 'index.html', root / 'index.html')
            shutil.copytree(ROOT / 'web', root / 'web')
            shutil.copytree(U07 / 'web/features/connections', root / 'web/features/connections', dirs_exist_ok=True)
            shutil.copytree(U07 / 'server/features/connections', root / 'server/features/connections')
            (root / 'docs/worklines').mkdir(parents=True)
            # Real discovery index and real generator, never a hand-authored registry.
            shutil.copy2(ROOT / 'docs/worklines/index.json', root / 'docs/worklines/index.json')
            subprocess.run(['node', '--input-type=module', '-e',
                'import {buildRegistry} from "./tools/build-feature-registry.mjs"; '
                'console.log(JSON.stringify(await buildRegistry(process.argv[1])))', str(root)],
                cwd=ROOT, check=True)
            app = App(root=root, fixture=True, services={
                'connections': setup.service, 'connections_auth': lambda request: fixtures.IDENTITY})
            app.register_features()
            assert 'connections' in app.features
            files = [U07 / name for name in [
                'web/features/connections/feature.js', 'server/features/connections/feature.py',
                'server/features/connections/core_client.py',
                '.local/backend/adapters/ui26_connections.py',
                '.local/backend/deploy/mimi_cli/ui26_connections.py',
                '.local/backend/core/assisthub_core/ui26_schema_connections.sql',
                'tests/features/connections/test_connections.py']]
            files += [ROOT / name for name in ['index.html', 'web/shell/main.js',
                'web/shell/runtime.js', 'web/shell/prototype.js', 'server/app.py',
                'tools/build-feature-registry.mjs']]
            evidence = json.loads((U07 / 'tests/features/connections/source-evidence.json').read_text())
            for file in files[:6]:
                assert hashlib.sha256(file.read_bytes()).hexdigest() == evidence[str(file.relative_to(U07))], file
            hashes = {str(file): hashlib.sha256(file.read_bytes()).hexdigest() for file in files}
            hashes['assembled_feature.js'] = hashlib.sha256((root / 'web/features/connections/feature.js').read_bytes()).hexdigest()
            assert hashes['assembled_feature.js'] == hashes[str(files[0])]
            (OUT / 'u07-source-baseline.json').write_text(json.dumps({
                'i0_base_supplied': '4c7491c74df4598eaaa2b5811c4dc60e4b61baf0',
                'u07_lab_supplied': '6a543b05fcfe43e002c21b03859dfe3a12259d26',
                'u07_backend_supplied': '994d14cdfd7036cd0a1a878b164210cb78528442',
                'provenance': 'Supplied commit refs; no Git operations. Six U07 source hashes match existing source-evidence.json.',
                'sha256': hashes,
                'registry': (root / 'web/shell/feature-registry.generated.js').read_text(),
                'scope': 'Real U07 feature/adapter/Core; controlled external service fixtures, temporary Core store only.',
            }, indent=2))
            server = create_server(app, 18267)
            print('FIXTURE real I0 loader + U07/Core http://127.0.0.1:18267', flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                server.server_close()
    finally:
        setup.doCleanups()


if __name__ == '__main__':
    main()
