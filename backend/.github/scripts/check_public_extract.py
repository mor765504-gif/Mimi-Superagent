"""Finite accepted payload extraction and opt-in, offline installed CLI evidence.

No publication, service activation, credential resolution or dependency provisioning.
The tool's own accepted payload declarations are authority; source files cannot
expand them. Cooperating host writers, not hostile same-UID isolation, are assumed.
"""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import stat
import subprocess
import tempfile

MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024


def _report(state='failed', *, scope='finite_payload_extract', **facts):
    return dict(state=state, scope=scope, full_ready=False, runtime_activated=False,
                activation_status='blocked', full_D08='UNACCEPTED', RC='UNACCEPTED',
                quarantine='UNACCEPTED', **facts)


def _reason(exc):
    value = str(exc)
    return value if isinstance(exc, ValueError) and re.fullmatch('[a-z][a-z0-9_]*', value) else type(exc).__name__


def _path(value):
    path = Path(value)
    if not path.is_absolute() or '..' in path.parts or any(ord(c) < 32 for c in str(path)):
        raise ValueError('absolute_safe_path_required')
    if os.sys.platform == 'darwin' and path.parts[:2] == ('/', 'tmp'):
        path = Path('/private/tmp').joinpath(*path.parts[2:])
    if path == Path(path.anchor) or any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('unsafe_path')
    return path


def _executable(value):
    # Explicit HOST prerequisite only: venv launchers may be symlinks. This
    # exception never applies to source, artifact, work or installed paths.
    path = Path(value)
    if not path.is_absolute() or '..' in path.parts or any(ord(c)<32 for c in str(path)):
        raise ValueError('executable_path_invalid')
    path = _path(path.resolve(strict=True))
    if not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError('executable_prerequisite_missing')
    return path


def _names(values):
    if not isinstance(values, (list, tuple)) or not values:
        raise ValueError('expected_paths_invalid')
    names = tuple(values)
    if any(not isinstance(n, str) or not n or '\\' in n or
           any(ord(c) < 32 for c in n) or PurePosixPath(n).is_absolute() or
           any(p in ('', '.', '..') for p in n.split('/')) for n in names):
        raise ValueError('expected_paths_invalid')
    if len(set(names)) != len(names):
        raise ValueError('expected_paths_duplicate')
    return names


def _read(path):
    path = _path(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as handle:
        before = os.fstat(handle.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_FILE_BYTES:
            raise ValueError('payload_file_unsafe_or_oversized')
        data = handle.read(MAX_FILE_BYTES+1)
        after = os.fstat(handle.fileno())
    stamp = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)
    if len(data) > MAX_FILE_BYTES or stamp(before) != stamp(after) or stamp(after) != stamp(path.stat()):
        raise ValueError('payload_source_revision_conflict')
    return data


def _allowlist():
    # Parse only literal tuple declarations in this tool's trusted distribution.
    # Neither source_root nor an artifact supplies an ownership manifest.
    compiler = _path(Path(__file__).absolute().parents[2]/'deploy/mimi_cli/payload.py')
    tree = ast.parse(_read(compiler), filename='payload.py')
    wanted = {'INVOCATION_FILES', 'CLI_FILES', 'PLUGIN_FILES', 'STUDENT_FILES', 'FOUNDATION_CORE_FILES', 'REGISTERED_CORE_FILES',
              'LARK_STATUS_FILES', 'NOTIFY_FILES', 'WECOM_CARD_FILES', 'DISTRIBUTION_FILES'}
    values = {}
    def literal(node):
        if isinstance(node, ast.Name) and node.id in values:
            return values[node.id]
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return literal(node.left)+literal(node.right)
        value = ast.literal_eval(node)
        if not isinstance(value, tuple) or not all(isinstance(n, str) for n in value):
            raise ValueError('payload_declaration_unsupported')
        return value
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name in wanted:
                if name in values:
                    raise ValueError('payload_declaration_unsupported')
                values[name] = literal(node.value)
    if set(values) != wanted:
        raise ValueError('payload_declaration_missing')
    return _names(values['DISTRIBUTION_FILES'] + tuple('deploy/mimi_cli/'+n for n in values['CLI_FILES']) +
                  tuple('deploy/hermes/plugins/mimi_memory/'+n for n in values['PLUGIN_FILES']))


def _sibling_source_root(root):
    root = _path(root)
    if (root.name == 'backend' and not _path(root/'frontend').exists()
            and _path(root.parent/'frontend').is_dir()):
        return _path(root.parent)
    return root


def _resolve_source(root, name, sibling_root=None):
    base = sibling_root if (sibling_root is not None and name.startswith(('frontend/', 'mac/', 'tools/'))) else root
    return _path(base/name)


def _preflight(root, names, *, allow_paired_siblings=False):
    root = _path(root)
    if not root.is_dir():
        raise ValueError('payload_root_missing')
    sibling_root = _sibling_source_root(root) if allow_paired_siblings else root
    for name in names:
        path = _resolve_source(root, name, sibling_root)
        if not path.is_file() or not stat.S_ISREG(path.stat().st_mode):
            raise ValueError('payload_source_missing')
    return root, sibling_root


_PRIVATE_PARTS = frozenset(('.env', '.ssh', '.hermes', 'persona', 'vps', 'secrets',
                            'credentials.json', 'session.json', 'production-evidence'))
_PUBLIC_PERSONA_BUILDER = 'deploy/hermes/persona/build.py'
_PUBLIC_PERSONA_DIRECTORY = 'deploy/hermes/persona'
_CONTENT_RULES = (
    ('private_key', re.compile(rb'-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----')),
    ('credential_token', re.compile(rb'\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{50,}|AKIA[A-Z0-9]{16}|xox[baprs]-[A-Za-z0-9-]{20,})\b')),
    ('developer_home', re.compile(rb'/Users/[A-Za-z0-9_.-]+/')),
    ('literal_secret', re.compile(rb'''(?i)(?:api_key|app_secret|client_secret|access_token|refresh_token|password)\s*[=:]\s*["'][A-Za-z0-9+/=_-]{24,}["']''')),
)


def scan_extracted(root, expected_relative_paths):
    """Exact artifact membership and bounded content scan; never scan source trees."""
    try:
        names = _names(expected_relative_paths)
        root, _ = _preflight(root, names)
        allowed_directories = {str(p) for n in names for p in PurePosixPath(n).parents if str(p) != '.'}
        found = set()
        pending = [root]
        while pending:
            directory = pending.pop()
            for child in directory.iterdir():
                child = _path(child)
                name = child.relative_to(root).as_posix()
                info = child.stat()
                public_builder_path = ((stat.S_ISDIR(info.st_mode) and name == _PUBLIC_PERSONA_DIRECTORY) or
                                       (stat.S_ISREG(info.st_mode) and name == _PUBLIC_PERSONA_BUILDER))
                if any(p.lower() in _PRIVATE_PARTS for p in child.relative_to(root).parts) and not public_builder_path:
                    raise ValueError('private_overlay_path')
                if stat.S_ISDIR(info.st_mode):
                    if name not in allowed_directories:
                        raise ValueError('artifact_unexpected_path')
                    pending.append(child)
                elif stat.S_ISREG(info.st_mode) and name in names:
                    found.add(name)
                else:
                    raise ValueError('artifact_unexpected_path')
        if found != set(names):
            raise ValueError('artifact_payload_set_mismatch')
        total, hashes, findings = 0, {}, []
        for name in names:
            data = _read(root/name)
            total += len(data)
            if total > MAX_TOTAL_BYTES:
                raise ValueError('artifact_size_limit')
            hashes[name] = hashlib.sha256(data).hexdigest()
            for reason, rule in _CONTENT_RULES:
                if rule.search(data):
                    findings.append(dict(path=name, reason=reason))
        if findings:
            return _report(reason='artifact_content_refused', findings=findings)
        return _report('scanned', file_count=len(names), bytes=total, hashes=hashes)
    except (OSError, ValueError, TypeError) as exc:
        return _report(reason=_reason(exc))


def extract_payload(source_root, destination, *, profile):
    stage = None
    try:
        if not isinstance(profile, str) or not re.fullmatch('[a-z][a-z0-9_-]{0,63}', profile):
            raise ValueError('profile_invalid')
        source, destination = _path(source_root), _path(destination)
        if source == destination or destination.is_relative_to(source) or source.is_relative_to(destination):
            raise ValueError('source_destination_overlap')
        if destination.exists():
            raise ValueError('destination_exists')
        if not destination.parent.is_dir():
            raise ValueError('destination_parent_missing')
        names = _allowlist()
        source, sibling_root = _preflight(source, names, allow_paired_siblings=True)  # All ancestors/leaves checked before any payload byte read.
        stage = Path(tempfile.mkdtemp(prefix='.public-extract-', dir=destination.parent))
        originals = {}
        for name in names:
            data = _read(_resolve_source(source, name, sibling_root))
            originals[name] = hashlib.sha256(data).hexdigest()
            target = stage/name
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with target.open('xb') as handle:
                os.fchmod(handle.fileno(), 0o600)
                handle.write(data)
        scanned = scan_extracted(stage, names)
        if scanned['state'] != 'scanned':
            return scanned
        # No success from a mixed source revision or mutated staged payload.
        if scanned['hashes'] != originals or any(hashlib.sha256(_read(_resolve_source(source, n, sibling_root))).hexdigest()!=h for n,h in originals.items()):
            raise ValueError('payload_source_revision_conflict')
        _path(destination)
        if destination.exists():
            raise ValueError('destination_exists')
        os.rename(stage, destination)
        stage = None
        return _report('extracted', source=str(source), destination=str(destination), profile=profile,
                       relative_paths=list(names), file_count=len(names), bytes=scanned['bytes'], hashes=originals)
    except (OSError, ValueError, TypeError, SyntaxError) as exc:
        return _report(reason=_reason(exc))
    finally:
        if stage is not None:
            # Only our exclusively-created, unpublished staging directory.
            shutil.rmtree(stage)


def run_cli_gate(extracted_root, work_root, *, python_executable, node_bin=None):
    """Actual finite CLI subprocesses. No service, native provider or replay starts."""
    steps = []
    try:
        extracted, work = _path(extracted_root), _path(work_root)
        _executable(python_executable)
        # Keep the explicitly supplied venv launcher for its declared packages.
        python = Path(python_executable)
        if node_bin is not None:
            node_bin = _executable(node_bin)
        if work.exists() or work.is_relative_to(extracted) or extracted.is_relative_to(work):
            raise ValueError('gate_work_root_not_exclusive')
        scanned = scan_extracted(extracted, _allowlist())
        if scanned['state'] != 'scanned':
            raise ValueError('gate_artifact_refused')
        work.mkdir(mode=0o700)
        home, logs = work/'home', work/'logs'
        home.mkdir(mode=0o700); logs.mkdir(mode=0o700)
        root, snapshot, target = work/'installed', work/'snapshot', work/'restored'
        env = dict(PATH='/usr/bin:/bin', HOME=str(home), HERMES_HOME=str(home), TMPDIR=str(work),
                   PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1', HERMES_ENABLE_PROJECT_PLUGINS='0')
        if node_bin is not None:
            env['PATH'] = str(node_bin.parent)+os.pathsep+env['PATH']
        def run(label, args, *, installed=True, exits=(0,)):
            distribution = root/'app' if installed else extracted
            child_env = dict(env, PYTHONPATH=os.pathsep.join((str(distribution/'core'), str(distribution))),
                             GATE_ROOT=str(root), GATE_SNAPSHOT=str(snapshot), GATE_TARGET=str(target))
            command = [str(python), *args]
            result = subprocess.run(command, cwd=home, env=child_env, stdin=subprocess.DEVNULL,
                                    capture_output=True, text=True, timeout=45)
            (logs/(label+'.log')).write_text('command='+json.dumps(command)+'\nPYTHONPATH='+child_env['PYTHONPATH']+
                '\n'+result.stdout+result.stderr+'\nactual_exit_code='+str(result.returncode)+'\n')
            steps.append(dict(probe=label, actual_exit_code=result.returncode))
            if result.returncode not in exits:
                raise ValueError('gate_'+label+'_exit_failed')
            try:
                return json.loads(result.stdout)
            except ValueError as exc:
                raise ValueError('gate_'+label+'_output_invalid') from exc
        origin_code = '''
import importlib, json, os
from pathlib import Path
distribution = Path(os.environ['PYTHONPATH'].split(os.pathsep)[1])
names = ('deploy.mimi_cli.__main__', 'deploy.mimi_cli.recovery', 'assisthub_core.backup',
         'adapters.secretary_school.runtime', 'adapters.moodle_gateway.runtime')
origins = {n:str(Path(importlib.import_module(n).__file__).resolve()) for n in names}
for n,p in origins.items():
    assert Path(p).is_relative_to(distribution), origins
print(json.dumps(origins, sort_keys=True))
'''
        extracted_origins = run('extracted_origins', ['-c', origin_code], installed=False)
        desired = dict(version=1, profile='synthetic', timezone='UTC',
            model=dict(provider='synthetic', model='synthetic',
                       credential_ref=dict(file=str(work/'absent-provider.json'), key='api_key')),
            lark=dict(enabled=False), google_accounts=[], memory=dict(owner_ref='synthetic-owner',
                owner_user_id='synthetic-user', bindings={
                    'z-work':dict(scope='work:synthetic', read=True, write=True),
                    'a-preferences':dict(scope='shared:preferences', read=True, write=False)}),
            search_backend='disabled', packs=[])
        config = work/'desired.json'; config.write_text(json.dumps(desired))
        cli = ['-m', 'deploy.mimi_cli']
        installed = run('install', [*cli, 'install', '--root', str(root), '--config', str(config)], installed=False)
        if installed['state'] != 'prepared':
            raise ValueError('gate_install_not_prepared')
        receipt = _path(installed['ownership_inventory'])
        receipt_bytes = _read(receipt)
        installed_origins = run('installed_origins', ['-c', origin_code])
        doctor = run('doctor', [*cli, 'doctor', '--root', str(root)], exits=(1,))
        status_report = run('status', [*cli, 'status', '--root', str(root)], exits=(1,))
        for observation in (doctor, status_report):
            checks = observation['checks']
            if (observation['state'] != 'degraded' or checks['provider']['state'] != 'missing' or
                checks['socket']['state'] != 'missing' or checks['public_socket']['state'] != 'missing' or
                checks['database']['state'] != 'missing' or checks['native_profile']['state'] != 'unverified'):
                raise ValueError('gate_observation_false_health')
        seeded = run('seed', ['-c', '''
import json, os
from pathlib import Path
from assisthub_core.store import Store
root = Path(os.environ['GATE_ROOT'])
store = Store(root/'data/core.sqlite3', root/'data/blobs')
try:
    sha = store.put_blob(b'offline extracted gate blob', 'text/plain')['sha256']
    store.conn.execute('CREATE TABLE public_extract_probe(value TEXT)')
    store.conn.execute("INSERT INTO public_extract_probe VALUES ('offline retained row')")
finally:
    store.close()
print(json.dumps(dict(sha256=sha)))
'''])
        def scoped(report, state):
            if not (report.get('state')==state and report.get('scope')=='core_only' and
                    report.get('full_ready') is False and report.get('runtime_activated') is False and
                    report.get('activation_status')=='blocked'):
                raise ValueError('gate_recovery_false_success')
            return report
        before = {n:hashlib.sha256(_read(root/'app'/n)).hexdigest() for n in _allowlist()}
        backup = scoped(run('backup', [*cli,'backup','--core-only','--root',str(root),
                                     '--destination',str(snapshot)]), 'backed_up_core')
        verify = scoped(run('verify', ['-c', '''
import json, os
from deploy.mimi_cli.recovery import verify_core_snapshot
r = verify_core_snapshot(os.environ['GATE_SNAPSHOT'])
print(json.dumps(r)); raise SystemExit(0 if r['state']=='verified_core_snapshot' else 1)
''']), 'verified_core_snapshot')
        restore = scoped(run('restore', [*cli,'restore','--core-only','--offline','--snapshot',str(snapshot),
                                       '--target',str(target)]), 'restored_offline_core')
        with sqlite3.connect((target/'data/core.sqlite3').as_uri()+'?mode=ro&immutable=1', uri=True) as db:
            if db.execute('SELECT value FROM public_extract_probe').fetchall() != [('offline retained row',)]:
                raise ValueError('gate_restore_readback_failed')
        blob = 'data/blobs/'+seeded['sha256']
        if _read(target/blob) != b'offline extracted gate blob' or {p.name for p in target.iterdir()} != {'data'}:
            raise ValueError('gate_restore_readback_failed')
        protected = run('existing_target', [*cli,'restore','--core-only','--offline','--snapshot',str(snapshot),
                                          '--target',str(target)], exits=(1,))
        if protected['state'] != 'failed' or _read(target/blob) != b'offline extracted gate blob':
            raise ValueError('gate_existing_target_not_protected')
        if _read(receipt)!=receipt_bytes or before != {n:hashlib.sha256(_read(root/'app'/n)).hexdigest() for n in _allowlist()}:
            raise ValueError('gate_owned_source_changed')
        preserve = {root/'data/core.sqlite3':_read(root/'data/core.sqlite3'), root/blob:_read(root/blob)}
        for name in ('materials/fixture', 'receipts/fixture', 'spool/fixture',
                     'app/attendance/moodle/node_modules/test-host/fixture'):
            leaf = root/name; leaf.parent.mkdir(parents=True, exist_ok=True)
            leaf.write_bytes(b'unowned synthetic host/data fixture'); preserve[leaf] = leaf.read_bytes()
        projection = root/'config/hermes-projection.json'
        projected = json.loads(_read(projection)); projected['runtime_fixture'] = 'retained'
        projection.write_text(json.dumps(projected))
        removed = run('uninstall', [*cli,'uninstall','--root',str(root),'--inventory',str(receipt)])
        if (removed['state'] != 'uninstalled' or removed['data_preserved'] is not True or
            removed['runtime_stop'] != 'not_executed' or any(_read(p)!=b for p,b in preserve.items()) or
            json.loads(_read(projection)) != {'runtime_fixture':'retained'} or
            any((root/'app'/n).exists() for n in _allowlist()) or list(home.iterdir())):
            raise ValueError('gate_uninstall_preservation_failed')
        if scan_extracted(extracted, _allowlist())['hashes'] != scanned['hashes']:
            raise ValueError('gate_extracted_source_changed')
        return _report('passed_offline_cli', scope='finite_payload_offline_cli', steps=steps,
            extracted_origins=extracted_origins, installed_origins=installed_origins,
            doctor=doctor, status=status_report, backup=backup, verify=verify, restore=restore,
            uninstall=removed, data_preserved=True, receipt_unchanged_before_uninstall=True,
            source_unchanged=True, readback=dict(row='offline retained row', blob_sha256=seeded['sha256']),
            prerequisites=dict(python=str(python), node=str(node_bin) if node_bin else 'not_needed_offline'))
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, subprocess.SubprocessError) as exc:
        return _report(scope='finite_payload_offline_cli', reason=_reason(exc), steps=steps)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True)
    parser.add_argument('--destination', required=True)
    parser.add_argument('--profile', required=True)
    parser.add_argument('--cli-gate', action='store_true')
    parser.add_argument('--work-root')
    parser.add_argument('--python', dest='python_executable')
    parser.add_argument('--node-bin')
    args = parser.parse_args(argv)
    if args.cli_gate and (not args.work_root or not args.python_executable):
        parser.error('--cli-gate requires explicit --work-root and --python')
    if not args.cli_gate and (args.work_root or args.python_executable or args.node_bin):
        parser.error('runtime inputs require --cli-gate')
    report = extract_payload(args.source, args.destination, profile=args.profile)
    if report['state']=='extracted' and args.cli_gate:
        gate = run_cli_gate(args.destination, args.work_root, python_executable=args.python_executable,
                            node_bin=args.node_bin)
        report = dict(report, state=gate['state'], scope=gate['scope'], gate=gate)
    print(json.dumps(report, sort_keys=True))
    return 0 if report['state'] in ('extracted','passed_offline_cli') else 1


if __name__ == '__main__':
    raise SystemExit(main())
