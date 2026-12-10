"""Mimi-owned local runtime setup and entry (kernel pin c07501e)."""
import argparse
import hashlib
import tarfile
import urllib.request
import json
import os
from pathlib import Path
import secrets
import shutil
import sys
import tempfile

from .native_prepare import COMMIT, source_root
from . import native_mcp_authority as native

ARCHIVE_URL = "https://codeload.github.com/NousResearch/hermes-agent/tar.gz/" + COMMIT
ARCHIVE_SHA256 = "400f709e740521c52f78c5af8e1360016319b0d74d633ff7c70fddc473831ba2"


def private_dir(path):
    path = Path(path).expanduser().resolve()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('state_root_must_be_private_and_owned')
    return path


def _write_private(path, data):
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as stream:
        stream.write(data)


def _ignore(directory, names):
    excluded = {'.git', '.env', '.venv', 'venv', '__pycache__', 'node_modules', '.pytest_cache',
                '.ui26-isolated-native', 'state.db', 'config.yaml', 'auth.json'}
    return [name for name in names if name in excluded or name.endswith(('.pyc', '.sqlite', '.db'))]


def setup(state_root, frontend_root, config_path, kernel_source):
    root = private_dir(state_root)
    frontend = None
    if frontend_root is not None:
        frontend = Path(frontend_root).resolve(strict=True)
        if not (frontend/'server/app.py').is_file():
            raise ValueError('frontend_root_missing_server_app')
    config_path = Path(config_path).expanduser().absolute()
    if config_path.exists() or (root/'kernel').exists() or (root/'authority').exists():
        raise ValueError('setup_destination_exists_use_status')
    source = source_root(kernel_source) if kernel_source else None
    from .ui26_host import prepare_native_sources
    stage = Path(tempfile.mkdtemp(prefix='.mimi-setup-', dir=root))
    config_created = False
    moved = []
    try:
        archive = stage/'kernel.tar.gz'
        with urllib.request.urlopen(ARCHIVE_URL, timeout=60) as response, archive.open('wb') as out:
            shutil.copyfileobj(response, out, 1024 * 1024)
        digest = hashlib.sha256()
        with archive.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
        if digest.hexdigest() != ARCHIVE_SHA256:
            raise ValueError('official_kernel_archive_digest_mismatch')
        kernel = stage/'kernel'; kernel.mkdir()
        with tarfile.open(archive, 'r:gz') as bundle:
            for member in bundle:
                parts = Path(member.name).parts
                if len(parts) < 2:
                    continue
                relative = Path(*parts[1:])
                if relative.is_absolute() or '..' in relative.parts or not (member.isdir() or member.isfile()):
                    raise ValueError('kernel_archive_entry_invalid')
                target = kernel/relative
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                data = bundle.extractfile(member).read()
                if source is not None:
                    original = source/relative
                    if not original.is_file() or original.is_symlink() or hashlib.sha256(original.read_bytes()).digest() != hashlib.sha256(data).digest():
                        raise ValueError('kernel_source_differs_from_official_archive: ' + str(relative))
                target.write_bytes(data)
                target.chmod(member.mode & 0o755)
        (kernel/'.ui26-isolated-native').write_text('mimi-owned\n')
        tools = stage/'native-tools'; tools.mkdir()
        for path in (kernel/'tools').rglob('*.py'):
            target=tools/path.relative_to(kernel); target.parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(path,target)
        (tools/'.mcp-authority-disposable').touch()
        native.patch_disposable(tools)
        files={str(p.relative_to(tools)):hashlib.sha256(p.read_bytes()).hexdigest() for p in tools.rglob('*.py')}
        (tools/'native-prepared.json').write_text(json.dumps({'commit':COMMIT,'files':files}))
        prepare_native_sources(kernel)
        authority = stage/'authority'; authority.mkdir(mode=0o700)
        for name in ('issuer.key', 'local-password', 'native-bearer'):
            _write_private(authority/name, secrets.token_urlsafe(48))
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config = {'version': 1, 'model': 'deepseek-flash', 'provider': 'deepseek', 'provider_key_file': '',
                  'provider_route': {'kind': 'official', 'profiles': ['default', 'ai-daily']},
                  'genui_flags': {'incremental_rendering': True, 'local_streaming_interaction': True, 'motion': True},
                  'workspace': '', 'ai_daily_feed': 'network', 'kernel_commit': COMMIT}
        _write_private(config_path, json.dumps(config, indent=2)+'\n'); config_created = True
        for name in ('kernel', 'native-tools', 'authority'):
            os.rename(stage/name, root/name)
            moved.append(root/name)
        _write_private(root/'mimi-setup.json', json.dumps({'version':1,'kernel_commit':COMMIT,'frontend_root':str(frontend) if frontend is not None else None})+'\n')
    except BaseException:
        if config_created:
            config_path.unlink(missing_ok=True)
        for path in reversed(moved):
            shutil.rmtree(path)
        raise
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return {'setup':'complete', 'config':str(config_path), 'kernel_commit':COMMIT,
            'next':'Run start and open the local setup page'}


def status(state_root, frontend_root, config_path):
    from .mimi_onboarding import Onboarding
    root = Path(state_root).expanduser().resolve()
    result = {'setup': (root/'mimi-setup.json').is_file(), 'kernel': (root/'kernel'/'run_agent.py').is_file(),
              'native_tools': (root/'native-tools'/'native-prepared.json').is_file(),
              'frontend': (Path(frontend_root)/'server/app.py').is_file() if frontend_root else False, 'missing': []}
    try:
        configured = Onboarding(root, config_path).status()['configured']
    except (ValueError, OSError):
        configured = False
    if not configured:
        result['missing'].append('provider_configuration')
    result['configured'] = configured
    # Readiness is established only when runtime.start succeeds, not by status.
    result['runtime_ready'] = False
    return result


def start(state_root, frontend_root, config_path, port, *, remote_config=None):
    import signal
    if frontend_root is None:
        raise ValueError('frontend_root_required_for_web_server')
    if remote_config is not None:
        remote_config.validate()
    root = private_dir(state_root)
    frontend = Path(frontend_root).expanduser().resolve(strict=True)
    config = Path(config_path).expanduser().absolute()
    # Standard Mac homes share the launch lock and instance record with the UI.
    if root.name == 'state' and config.parent.resolve() == root.parent and port == 18260:
        import fcntl
        from .mimi_maintenance import home_dir, identity, stamp
        home = home_dir(root.parent)
        lock = os.open(str(home/'.host-launch.lock'), os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            existing = identity(home)
            if existing is not None and existing != os.getpid():
                raise ValueError('owned_instance_already_running')
            started = stamp(os.getpid())
            if not started: raise ValueError('cannot_record_instance_identity')
            tmp = home / ('.host-identity-' + secrets.token_hex(12))
            try:
                _write_private(tmp, json.dumps({'pid': os.getpid(), 'started': started}))
                os.replace(tmp, home/'host-identity.json')
            finally:
                tmp.unlink(missing_ok=True)
        finally:
            os.close(lock)
    if str(frontend) not in sys.path:
        sys.path.insert(0, str(frontend))
    repo_candidate = Path(__file__).resolve().parents[2]
    for path_item in (repo_candidate, repo_candidate / 'backend'):
        if path_item.is_dir() and str(path_item) not in sys.path:
            sys.path.insert(0, str(path_item))
    from .mimi_onboarding import Onboarding, resolve_harness_backend
    cfg_data = {}
    if config.is_file():
        try:
            loaded_cfg = json.loads(config.read_text(encoding='utf-8'))
            if isinstance(loaded_cfg, dict):
                cfg_data = loaded_cfg
        except (OSError, ValueError):
            cfg_data = {}
    harness_backend = resolve_harness_backend(cfg_data)
    configured = False
    if harness_backend != 'unified':
        configured = Onboarding(root, config).status()['configured']
        if remote_config is not None and remote_config.enabled and not configured:
            raise ValueError('remote_https_requires_configured_product_runtime')
    runtime = None
    unified_cleanup = None
    server = None
    old_handler = signal.getsignal(signal.SIGTERM)
    def stop(signum, frame):
        raise KeyboardInterrupt
    try:
        signal.signal(signal.SIGTERM, stop)
        if harness_backend == 'unified':
            from server.app import create_server
            from server.unified_factory import build_unified_application
            pw_path = root / 'authority' / 'local-password'
            pw_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not pw_path.is_file():
                _write_private(pw_path, secrets.token_urlsafe(48))
            local_password = pw_path.read_text(encoding='utf-8').strip()
            app, unified_cleanup = build_unified_application(
                frontend,
                root,
                config_path=config,
                remote_config=remote_config,
                auth_cookie_token=local_password,
                include_enterprise=False,
            )
            if remote_config is not None and remote_config.enabled:
                if not all(callable(app.services.get(name)) for name in ('local_login', 'remote_principal', 'remote_identity_for')):
                    raise ValueError('remote_https_requires_trusted_owner_services')
                server = create_server(app, port, remote_config=remote_config)
                host = remote_config.bind_host
                authority = '[' + host + ']' if ':' in host else host
                print('Mimi runtime: https://' + authority + ':' + str(server.server_port), flush=True)
            else:
                server = create_server(app, port)
                print('Mimi runtime: http://127.0.0.1:' + str(server.server_port), flush=True)
        elif configured:
            from .mimi_product_runtime import ProductRuntime
            from server.app import create_server
            runtime = ProductRuntime(state_root=root, frontend_root=frontend, config_path=config)
            app = runtime.start()
            if remote_config is not None and remote_config.enabled:
                if not all(callable(app.services.get(name)) for name in ('local_login', 'remote_principal', 'remote_identity_for')):
                    raise ValueError('remote_https_requires_trusted_owner_services')
                server = create_server(app, port, remote_config=remote_config)
                host = remote_config.bind_host
                authority = '[' + host + ']' if ':' in host else host
                print('Mimi runtime: https://' + authority + ':' + str(server.server_port), flush=True)
            else:
                server = create_server(app, port)
                print('Mimi runtime: http://127.0.0.1:' + str(server.server_port), flush=True)
        else:
            from .mimi_setup_web import create_setup_server
            server = create_setup_server(root, config, port)
            print('Mimi setup: http://127.0.0.1:' + str(server.server_port), flush=True)
            print('Local password file: ' + str(root/'authority'/'local-password'), flush=True)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if server is not None:
            server.server_close()
        if unified_cleanup is not None:
            unified_cleanup()
        if runtime is not None:
            runtime.close()
        signal.signal(signal.SIGTERM, old_handler)
    return 0

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command', required=True)
    for name in ('setup','status','start'):
        sub=commands.add_parser(name)
        sub.add_argument('--state-root', required=True); sub.add_argument('--frontend-root', required=False, default=None); sub.add_argument('--config', required=True)
        if name=='setup': sub.add_argument('--kernel-source')
        if name=='start':
            sub.add_argument('--port', type=int, default=18260)
            sub.add_argument('--bind', default=None, help='Explicit narrow interface/hostname for opt-in HTTPS')
            sub.add_argument('--remote-host', action='append', default=[], help='Exact allowed HTTPS host (repeatable)')
            sub.add_argument('--tls-cert')
            sub.add_argument('--tls-key')
    chat = commands.add_parser('chat', help='Standalone natural-language CLI without requiring frontend.')
    chat.add_argument('chat_args', nargs=argparse.REMAINDER)
    migration = commands.add_parser('migrate-official')
    migration.add_argument('--state-root', required=True)
    migration.add_argument('--config', required=True)
    migration.add_argument('--credential-file', required=True)
    migration.add_argument('--expected-provider', required=True)
    migration.add_argument('--expected-model', required=True)
    migration.add_argument('--profiles', nargs='+', required=True, choices=['default', 'ai-daily'])
    args=parser.parse_args()
    try:
        if args.command=='chat':
            from .chat_cli import main as chat_main
            return chat_main(args.chat_args)
        if args.command=='migrate-official':
            from .mimi_onboarding import Onboarding
            service = Onboarding(args.state_root, args.config)
            out=service.migrate_official(args.credential_file, args.expected_provider, args.expected_model, args.profiles)
            # The same projection used by start applies the selected profiles now.
            # A preflight failure leaves durable intent and private recovery files
            # for explicit rollback, and returns failure rather than success.
            data = service._read()
            if (data.get('provider'), data.get('model')) != ('deepseek', 'deepseek-flash') or data.get('provider_route', {}).get('profiles') != args.profiles:
                raise ValueError('provider_configuration_changed_retry')
            from .mimi_product_runtime import ProductRuntime
            runtime = ProductRuntime(service.root, service.root, service.path)
            key = runtime._private(Path(data['provider_key_file']))
            bearer = runtime._private(service.root/'authority/native-bearer')
            service.project_provider(data, key, bearer)
            out['projected_profiles'] = data['provider_route']['profiles']
        elif args.command=='setup':
            out=setup(args.state_root,args.frontend_root,args.config,args.kernel_source)
        elif args.command=='start':
            remote = None
            if args.bind is not None or args.remote_host or args.tls_cert or args.tls_key:
                if not (args.bind and args.remote_host and args.tls_cert and args.tls_key):
                    raise ValueError('remote_https_requires_explicit_bind_remote_host_tls_cert_tls_key')
                if args.frontend_root:
                    sys.path.insert(0, str(Path(args.frontend_root).expanduser().resolve(strict=True)))
                from server.app import RemoteAccessConfig
                remote = RemoteAccessConfig(enabled=True, bind_host=args.bind,
                    allowed_hosts=tuple(args.remote_host), tls_cert=args.tls_cert,
                    tls_key=args.tls_key, allow_loopback=False)
            if remote is not None:
                return start(args.state_root,args.frontend_root,args.config,args.port,remote_config=remote)
            return start(args.state_root,args.frontend_root,args.config,args.port)
        else:
            out=status(args.state_root,args.frontend_root,args.config)
        print(json.dumps(out,ensure_ascii=False))
        return 0
    except (ValueError, OSError, ImportError) as error:
        print('Mimi setup error: ' + str(error), file=sys.stderr)
        return 1

if __name__=='__main__': sys.exit(main())
