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
        config = {'version': 1, 'model': '', 'provider': '', 'provider_key_file': '',
                  'workspace': '', 'ai_daily_feed': 'network', 'kernel_commit': COMMIT}
        _write_private(config_path, json.dumps(config, indent=2)+'\n'); config_created = True
        for name in ('kernel', 'native-tools', 'authority'):
            os.rename(stage/name, root/name)
            moved.append(root/name)
        _write_private(root/'mimi-setup.json', json.dumps({'version':1,'kernel_commit':COMMIT,'frontend_root':str(frontend)})+'\n')
    except BaseException:
        if config_created:
            config_path.unlink(missing_ok=True)
        for path in reversed(moved):
            shutil.rmtree(path)
        raise
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return {'setup':'complete', 'config':str(config_path), 'kernel_commit':COMMIT,
            'next':'Configure provider, model, workspace and provider_key_file; start integration pending'}


def status(state_root, frontend_root, config_path):
    root = Path(state_root).expanduser().resolve()
    result = {'setup': (root/'mimi-setup.json').is_file(), 'kernel': (root/'kernel'/'run_agent.py').is_file(),
              'native_tools': (root/'native-tools'/'native-prepared.json').is_file(),
              'frontend': (Path(frontend_root)/'server/app.py').is_file(), 'missing': []}
    path = Path(config_path).expanduser()
    if not path.is_file():
        result['missing'].append('config')
    else:
        data = json.loads(path.read_text())
        result['missing'] += [k for k in ('model','provider','provider_key_file','workspace') if not data.get(k)]
        if data.get('provider_key_file') and not Path(data['provider_key_file']).is_file():
            result['missing'].append('provider_key_file_not_found')
    result['runtime_ready'] = False
    result['missing'].append('mimi_owned_native_start_not_implemented')
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command', required=True)
    for name in ('setup','status','start'):
        sub=commands.add_parser(name)
        sub.add_argument('--state-root', required=True); sub.add_argument('--frontend-root', required=True); sub.add_argument('--config', required=True)
        if name=='setup': sub.add_argument('--kernel-source')
        if name=='start': sub.add_argument('--port', type=int, default=18260)
    args=parser.parse_args()
    try:
        if args.command=='setup':
            out=setup(args.state_root,args.frontend_root,args.config,args.kernel_source)
        else:
            out=status(args.state_root,args.frontend_root,args.config)
        print(json.dumps(out,ensure_ascii=False))
        if args.command=='start':
            return 1
        return 0
    except (ValueError, OSError) as error:
        print('Mimi setup error: ' + str(error), file=sys.stderr)
        return 1

if __name__=='__main__': sys.exit(main())
