#!/usr/bin/env python3
"""Run an isolated UI26 candidate with explicit Python and trusted bindings.

This command owns only its separate staging directory and one temporary Core
writer. Production hosts should call create_application with their existing
CoreServiceHost instead. No native gateway/consumer/LLM worker is started here.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--python', default=os.environ.get('UI26_PYTHON'))
    parser.add_argument('--backend', type=Path, required=True)
    parser.add_argument('--state-root', type=Path, required=True)
    parser.add_argument('--factory', type=Path, required=True, help='Trusted binding module exporting build(core_host, root, state_root)')
    parser.add_argument('--port', type=int, default=18260)
    parser.add_argument('--test-config', action='store_true', help='Explicit external protocol fixtures; never live acceptance')
    parser.add_argument('--_child', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not 18260 <= args.port <= 18269:
        parser.error('I0 loopback ports are 18260-18269')
    if not args._child:
        runtime = args.python or shutil.which('python3.11')
        if not runtime:
            parser.error('Set UI26_PYTHON to an installed Python 3.11+ interpreter')
        state = args.state_root.resolve()
        # A whitelist deliberately excludes inherited credentials, proxy settings,
        # production profiles, scheduler variables and user site packages.
        env = {key: os.environ[key] for key in ('PATH','LANG','LC_ALL','TZ','TMPDIR') if key in os.environ}
        env.update(HOME=str(state/'home'), HERMES_HOME=str(state/'hermes'),
                   PYTHONNOUSERSITE='1', PYTHONDONTWRITEBYTECODE='1', UI26_ISOLATED='1')
        probe = subprocess.run([runtime, '-s', '-c', 'import sys; raise SystemExit(sys.version_info < (3,11))'], env=env)
        if probe.returncode:
            parser.error('UI26_PYTHON must support Python 3.11+')
        dependencies = subprocess.run([runtime, '-s', '-c', 'import httpx, yaml'], capture_output=True, env=env)
        if dependencies.returncode:
            parser.error('Selected runtime needs requirements.txt; use an isolated venv via UI26_PYTHON')
        command = [runtime, '-s', str(Path(__file__).resolve()), '--_child',
            '--backend', str(args.backend.resolve()), '--state-root', str(state),
            '--factory', str(args.factory.resolve()), '--port', str(args.port)]
        if args.test_config:
            command.append('--test-config')
        os.execvpe(runtime, command, env)
    if sys.version_info < (3,11):
        parser.error('Python 3.11+ required')
    state = args.state_root.resolve()
    marker = state/'.ui26-isolated.json'
    expected = dict(kind='UI26_ISOLATED_SYNTHETIC_STATE', root=str(state))
    if state.exists() and any(state.iterdir()):
        if not marker.is_file() or json.loads(marker.read_text()) != expected:
            parser.error('State root is not this UI26 isolated staging directory')
    else:
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        marker.write_text(json.dumps(expected)+'\n')
    for name in ('home','hermes','staging','blobs'):
        (state/name).mkdir(mode=0o700, exist_ok=True)
    for path in (ROOT, args.backend.resolve(), args.backend.resolve()/'core'):
        sys.path.insert(0, str(path))
    from assisthub_core.store import Store
    from assisthub_core.service_host import CoreServiceHost
    from assisthub_core.memory_service import preflight_host_memory, bind_host_memory
    from server.app import create_server
    sys.path.insert(0, str(args.factory.resolve().parent))
    spec = importlib.util.spec_from_file_location('ui26_trusted_binding_factory', args.factory.resolve())
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    if bool(getattr(module, 'TEST_CONFIGURATION', False)) != args.test_config:
        parser.error('Fixture factory requires --test-config; normal factory must be host-owned')
    provision = preflight_host_memory(state/'core.db', state/'blobs')
    store = Store(state/'core.db', state/'blobs')
    guard = bind_host_memory(store, provision=provision)
    host = CoreServiceHost(store, scopes={}, memory_bindings={}, mail_bindings={}, memory_guard=guard)
    host.material_staging_dir = str(state/'staging')
    cleanup = None
    server = None
    try:
        app, cleanup = module.build(host, ROOT, state)
        server = create_server(app, args.port)
        print(json.dumps(dict(url='http://127.0.0.1:'+str(args.port),
            mode='EXTERNAL_PROTOCOL_FIXTURES' if args.test_config else 'EXPLICIT_HOST_BINDINGS',
            python=sys.executable,
            schema_version=int(store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0]),
            features=app.features)), flush=True)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if server is not None:
            server.server_close()
        if cleanup:
            cleanup()
        guard.retire()
        host.material_authority.close()
        store.close()


if __name__ == '__main__':
    main()
