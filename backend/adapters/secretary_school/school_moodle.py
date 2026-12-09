"""C0 deployment helpers for the signed P0 school broker; no external sends."""
import copy
import json
import os
from pathlib import Path
import pwd
import stat
import subprocess
import sys
import tempfile
from uuid import uuid4

from .mcp_server import MOODLE_TOOLS, TOOLS
from .preflight import school_mcp_allowlist

LEARNING_TOOLS = tuple(name for name in TOOLS if name not in MOODLE_TOOLS)


def candidate_config(config):
    result = copy.deepcopy(config)
    entry = result['mcp_servers']['secretary-school']
    include = entry['tools']['include']
    if (not isinstance(include, list) or len(include) != len(set(include)) or
            set(include) not in (set(LEARNING_TOOLS), set(TOOLS)) or entry['tools'].get('exclude')):
        raise ValueError('unexpected_school_tools')
    if (entry.get('args') != ['-m', 'adapters.secretary_school.mcp_runtime'] or
            entry.get('command') != '/opt/assisthub-school/venv/bin/python'):
        raise ValueError('signed_mcp_required')
    env = entry['env']
    if (set(env) != {'PYTHONPATH','PYTHONDONTWRITEBYTECODE','SCHOOL_OWNER_ID',
                    'SCHOOL_CHAT_ID','SCHOOL_BROKER_SOCKET','SCHOOL_TURN_KEY_FILE'} or
            env['PYTHONDONTWRITEBYTECODE'] != '1'):
        raise ValueError('signed_mcp_environment_required')
    entry['tools']['include'] = list(LEARNING_TOOLS) + list(MOODLE_TOOLS)
    if not school_mcp_allowlist(result):
        raise ValueError('school_allowlist')
    return result


def regular(path):
    path = Path(path)
    info = path.lstat()
    if not path.is_absolute() or path.resolve() != path or not stat.S_ISREG(info.st_mode):
        raise ValueError('unsafe_path')
    return info


def read_config(path):
    regular(path)
    raw = Path(path).read_text()
    try:
        return json.loads(raw), True
    except ValueError:
        import yaml
        return yaml.safe_load(raw), False


def serialize(config, is_json):
    if is_json:
        return json.dumps(config, ensure_ascii=False, indent=2) + '\n'
    import yaml
    return yaml.safe_dump(config, allow_unicode=True, sort_keys=False)


def replace_preserving(path, text, metadata):
    """Atomic replacement retaining the original mode, ownership and ACLs."""
    path = Path(path)
    if path.exists() or path.is_symlink(): regular(path)
    info = regular(metadata)
    fd, temporary = tempfile.mkstemp(prefix='.school-moodle-', dir=path.parent)
    try:
        subprocess.run(['cp','-p',str(metadata),temporary], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with os.fdopen(fd, 'w') as stream:
            fd = None
            os.fchmod(stream.fileno(), stat.S_IMODE(info.st_mode))
            if os.geteuid() == 0: os.fchown(stream.fileno(), info.st_uid, info.st_gid)
            stream.seek(0); stream.truncate()
            stream.write(text); stream.flush(); os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try: os.fsync(directory)
        finally: os.close(directory)
    finally:
        if fd is not None: os.close(fd)
        if os.path.exists(temporary): os.unlink(temporary)


def school_candidate(source, target, user):
    info = regular(source)
    if info.st_uid != pwd.getpwnam(user).pw_uid or stat.S_IMODE(info.st_mode) != 0o600:
        raise ValueError('private_school_config_required')
    config, is_json = read_config(source)
    replace_preserving(target, serialize(candidate_config(config), is_json), source)


def runtime_candidate(source, target, release):
    config, is_json = read_config(source)
    gateway = config['moodle_gateway']
    if (gateway['owner_ref'] != config['owner'] or gateway['chat_ref'] != config['chat']):
        raise ValueError('school_moodle_binding')
    config['source_root'] = release
    replace_preserving(target, serialize(config, is_json), source)


def preflight_school(path, user, release):
    info = regular(path)
    if info.st_uid != pwd.getpwnam(user).pw_uid or stat.S_IMODE(info.st_mode) != 0o600:
        raise ValueError('private_school_config_required')
    config, _ = read_config(path)
    if candidate_config(config) != config:
        raise ValueError('school_include_not_patched')
    env = config['mcp_servers']['secretary-school']['env']
    if env['PYTHONPATH'] != release+'/core:'+release:
        raise ValueError('school_release_path')


def preflight_core(path):
    from adapters.moodle_gateway.deployment import preflight_config
    from .core_port import MoodleCorePort
    from .runtime import SchoolBroker
    from assisthub_core.tools.moodle_gateway import TOOL_SPECS
    # Existing gateway preflight checks real auth/staging readability as Core,
    # without starting a writer or contacting any external provider.
    preflight_config(path)
    assert set(TOOLS) == set(LEARNING_TOOLS) | set(MOODLE_TOOLS)
    assert len(MOODLE_TOOLS) == 4 and 'export_moodle_materials' not in TOOLS
    assert all(TOOLS[s['name']] == s['inputSchema'] for s in TOOL_SPECS if s['name'] in MOODLE_TOOLS)
    assert callable(MoodleCorePort.call) and 'moodle' in __import__('inspect').signature(SchoolBroker).parameters


def check_binding(runtime_path, school_path, user):
    runtime, _ = read_config(runtime_path)
    school, _ = read_config(school_path)
    env = school['mcp_servers']['secretary-school']['env']
    if (runtime['school_user'] != user or runtime['owner'] != env['SCHOOL_OWNER_ID'] or
            runtime['chat'] != env['SCHOOL_CHAT_ID'] or runtime['broker_socket'] != env['SCHOOL_BROKER_SOCKET']):
        raise ValueError('school_runtime_binding')


def verify_search(config, *, query):
    from .broker import BrokerClient
    from .runtime import AuthenticatedBridge
    from .turn_auth import TurnSigner, TurnVerifier, load_key
    from adapters.moodle_gateway.deployment import _unchecked_gap
    import asyncio
    env = config['mcp_servers']['secretary-school']['env']
    key = load_key(env['SCHOOL_TURN_KEY_FILE'])
    binding = dict(owner=env['SCHOOL_OWNER_ID'], chat=env['SCHOOL_CHAT_ID'])
    signer = TurnSigner(key, **binding)
    event = dict(sender=binding['owner'], chat=binding['chat'], profile='secretary-school',
                 event_id='deployment-read-'+uuid4().hex, text='Deployment read-only Moodle check')
    args = {'query':query,'freshness':'current'}
    credential = signer.issue(event, 'search_moodle', args)
    bridge = AuthenticatedBridge(TurnVerifier(key, **binding), BrokerClient(env['SCHOOL_BROKER_SOCKET']))
    result = asyncio.run(bridge.call_tool('search_moodle', dict(args, _school_turn=credential)))
    if result.get('status') not in ('ok','unknown') or result.get('error'):
        raise ValueError('school_search_unconfirmed')
    catalog = (result.get('data') or {}).get('catalog')
    gaps = result.get('coverage_gaps')
    if (not isinstance(catalog,list) or not catalog or not isinstance(gaps,list) or
            not all(_unchecked_gap(gap) for gap in gaps)):
        raise ValueError('school_search_unconfirmed')
    print(f"status={result['status']} count={len(catalog)}")


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    try:
        operation, *params = args
        if operation == 'school-candidate': school_candidate(*params)
        elif operation == 'runtime-candidate': runtime_candidate(*params)
        elif operation == 'preflight-school': preflight_school(*params)
        elif operation == 'preflight-core': preflight_core(*params)
        elif operation == 'check-binding': check_binding(*params)
        elif operation == 'check-baseline':
            target, baseline = params
            regular(target); regular(baseline)
            if Path(target).read_bytes() != Path(baseline).read_bytes(): raise ValueError('config_drift')
        elif operation == 'verify-search': verify_search(read_config(params[0])[0], query=params[1])
        elif operation == 'apply':
            source, target, baseline = params
            regular(target)
            if Path(target).read_bytes() != Path(baseline).read_bytes(): raise ValueError('config_drift')
            replace_preserving(target, Path(source).read_text(), target)
        elif operation == 'restore':
            source, target = params
            replace_preserving(target, Path(source).read_text(), source)
        elif operation == 'core-socket':
            config, _ = read_config(params[0]); print(config['core']['socket'])
        else: raise ValueError('unknown_operation')
        return 0
    except Exception:
        sys.stderr.write('School Moodle check failed; private diagnostics suppressed\n')
        return 1


if __name__ == '__main__': raise SystemExit(main())
