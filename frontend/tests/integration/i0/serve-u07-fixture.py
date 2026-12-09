"""Disposable real U07/Core + real I0 assembly; external services are fixtures.

No U07/AssistHub checkout writes, no Git, no external network. Temporary state is isolated under /tmp; evidence output is explicit.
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
U07 = Path(os.environ.get('UI26_U07_ROOT', str(ROOT if (ROOT/'tests/features/connections/test_connections.py').is_file() else ROOT.parent/'U07'))).resolve()
OUT = Path(os.environ.get('UI26_EVIDENCE_DIR', '/tmp/u07-current-evidence')).resolve()
OUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT))
from server.app import App, create_server


def main():
    spec = importlib.util.spec_from_file_location(
        'u07_external_fixture_setup', U07 / 'tests/features/connections/test_connections.py')
    fixtures = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixtures)
    setup = fixtures.ConnectionTests()
    try:
        setup.setUp()
        with tempfile.TemporaryDirectory(prefix='u07-assembly-', dir='/tmp') as directory:
            root = Path(directory)
            shutil.copy2(ROOT / 'index.html', root / 'index.html')
            # This historical targeted assembly owns U07 only. Copy actual
            # shared shell/assets, then discover the actual U07 module below.
            # Full-feature composition is tested by the separate unified suite.
            shutil.copytree(ROOT/'web', root/'web', ignore=shutil.ignore_patterns('features'))
            shutil.copytree(U07 / 'web/features/connections', root / 'web/features/connections', dirs_exist_ok=True)
            shutil.copytree(U07 / 'server/features/connections', root / 'server/features/connections')
            (root / 'docs/worklines').mkdir(parents=True)
            # Real discovery index and real generator, never a hand-authored registry.
            shutil.copy2(ROOT / 'docs/worklines/index.json', root / 'docs/worklines/index.json')
            generated = subprocess.run(['node', '--input-type=module', '-e',
                'import {buildRegistry} from "./tools/build-feature-registry.mjs"; '
                'console.log(JSON.stringify(await buildRegistry(process.argv[1])))', str(root)],
                cwd=ROOT, check=True, capture_output=True, text=True)
            assert [row['id'] for row in json.loads(generated.stdout)] == ['connections'], generated.stdout
            print(generated.stdout, flush=True)
            app = App(root=root, fixture=True, services={
                'connections': setup.service, 'connections_auth': lambda request: fixtures.IDENTITY})
            app.register_features()
            assert 'connections' in app.features
            # Resolve current paired backend inputs independently of historical
            # .local/backend labels in the immutable pin file.
            backend = fixtures.BACKEND
            historical_path = U07/'tests/features/connections/source-evidence.json'
            evidence = json.loads(historical_path.read_text())
            logical = [
                'web/features/connections/feature.js', 'server/features/connections/feature.py',
                'server/features/connections/core_client.py',
                '.local/backend/adapters/ui26_connections.py',
                '.local/backend/deploy/mimi_cli/ui26_connections.py',
                '.local/backend/core/assisthub_core/ui26_schema_connections.sql',
                'tests/features/connections/test_connections.py']
            files = [backend/name.removeprefix('.local/backend/') if name.startswith('.local/backend/') else U07/name for name in logical]
            comparisons = {}
            for name, file in zip(logical[:6], files[:6]):
                actual = hashlib.sha256(file.read_bytes()).hexdigest()
                comparisons[name] = dict(path=str(file), historical_sha256=evidence[name], current_sha256=actual, matches=actual==evidence[name])
            # Historical reproduction can still require exact old pins. Current
            # candidate verification records drift, never relabels old commits.
            historical = os.environ.get('UI26_U07_HISTORICAL') == '1'
            if historical:
                assert all(row['matches'] for row in comparisons.values()), comparisons
            files += [ROOT/name for name in ['index.html','web/shell/main.js','web/shell/runtime.js',
                'web/shell/prototype.js','server/app.py','tools/build-feature-registry.mjs',
                'tests/integration/i0/serve-u07-fixture.py','tests/integration/i0/browser-u07-check.mjs']]
            # Identify the migration lifecycle actually executed, separately
            # from the old standalone schema pin (which is no longer applied).
            store_module = sys.modules[fixtures.Store.__module__]
            files += [Path(store_module.__file__), backend/'core/assisthub_core/contracts.py']
            files += [Path(migration) for _, migration in store_module.MIGRATIONS]
            hashes = {str(file): hashlib.sha256(file.read_bytes()).hexdigest() for file in files}
            hashes['assembled_feature.js'] = hashlib.sha256((root/'web/features/connections/feature.js').read_bytes()).hexdigest()
            assert hashes['assembled_feature.js'] == hashes[str(files[0])]
            (OUT/'u07-source-baseline.json').write_text(json.dumps({
                'assembly_scope': 'targeted_connections_only',
                'expected_browser_modules': ['connections'],
                'core_schema_version': setup.store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],
                'run_scope': 'historical_exact_pins' if historical else 'current_paired_candidate',
                'historical_supplied_refs': dict(i0='4c7491c74df4598eaaa2b5811c4dc60e4b61baf0',
                    u07_lab='6a543b05fcfe43e002c21b03859dfe3a12259d26',u07_backend='994d14cdfd7036cd0a1a878b164210cb78528442'),
                'historical_evidence_file': str(historical_path),
                'historical_evidence_sha256': hashlib.sha256(historical_path.read_bytes()).hexdigest(),
                'pin_comparison': comparisons,
                'provenance': 'Current actual input SHA256 identities; historical refs are not current candidate claims. No Git operations.',
                'sha256': hashes,
                'registry': (root/'web/shell/feature-registry.generated.js').read_text(),
                'scope': 'Real U07 feature/adapter/Core; controlled external service fixtures, temporary Core store only.',
            },indent=2))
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
