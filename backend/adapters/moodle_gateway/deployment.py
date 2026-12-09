"""Bounded script helpers. No credentials/provider loading or external sends."""
import copy
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
from urllib.parse import urlsplit


def atomic_json(path,value):
    path=Path(path);fd,tmp=tempfile.mkstemp(dir=path.parent,prefix='.moodle-config-')
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(value,f);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)


def initial_delivery_binding(p34_env=None, lark_env=None):
    """Read only named recipient settings; no credentials are parsed/output."""
    def chat(path, name):
        if path is None or not Path(path).exists(): return None
        p = Path(path)
        if not stat.S_ISREG(p.lstat().st_mode): raise ValueError('binding_file_required')
        found = []
        with p.open() as f:
            for line in f:
                key, sep, value = line.partition('=')
                if sep and key.strip() == name:
                    value = value.strip()
                    if len(value) >= 2 and value[0] in ('"', "'") and value[-1] == value[0]: value = value[1:-1]
                    if not value or any(c.isspace() or c in ('"', "'", '\\') for c in value):
                        raise ValueError('chat_binding_required')
                    found.append(value)
        if len(found) > 1: raise ValueError('chat_binding_required')
        return found[0] if found else None
    recipient = chat(p34_env, 'DEFAULT_CHAT_ID')
    status = chat(lark_env, 'ASSISTHUB_LARK_STATUS_CHAT_ID')
    if recipient is None and status is None: return {'chat_ref':''}
    if recipient is None or recipient != status: raise ValueError('chat_binding_mismatch')
    return {'chat_ref':recipient}


def verify_delivery_binding(before, after, p34_env=None, lark_env=None):
    """Compare bindings only; never output identities. Initial setup is explicit."""
    previous = json.loads(Path(before).read_text()).get('moodle_gateway', {})
    current = json.loads(Path(after).read_text())['moodle_gateway']
    expected = (previous['delivery_binding'] if 'delivery_binding' in previous else
                initial_delivery_binding(p34_env, lark_env))
    if 'delivery_binding' not in current or current['delivery_binding'] != expected:
        raise ValueError('delivery_binding_changed')


def patch_runtime(source,target,release_root,base_url,auth_ref,staging,p34_env=None,lark_env=None):
    config=json.loads(Path(source).read_text());state=json.loads(Path(auth_ref).read_text())
    url=urlsplit(base_url);origin=url.scheme+'://'+url.netloc
    if url.scheme!='https' or url.username or url.password or url.path not in ('','/') or url.query or url.fragment:raise ValueError('base_url')
    if state['origin']!=origin or type(state['userid']) is not int or state['userid']<=0:raise ValueError('auth_scope')
    previous = config.get('moodle_gateway', {})
    binding = (copy.deepcopy(previous['delivery_binding']) if 'delivery_binding' in previous else
               initial_delivery_binding(p34_env, lark_env))
    config['source_root']=release_root
    config['moodle_gateway']={'owner_ref':config['owner'],'chat_ref':config['chat'],
        'account_ref':str(state['userid']),'site_ref':origin,
        'core_socket':config['core']['socket'],'core_host_socket':config['core']['host_socket'],
        'delivery_binding':binding,'staging_dir':staging,
        'spool_dir':str(Path(staging).parent/'moodle-spool'),
        'limits':{'max_file_bytes':100*1024*1024,'max_bundle_bytes':512*1024*1024,
                  'max_cache_age_s':900,'gateway_timeout_s':120,'bundle_sync_timeout_s':120}}
    atomic_json(target,config)


def check_schema(db):
    with sqlite3.connect(Path(db).resolve().as_uri()+'?mode=ro',uri=True) as conn:
        if conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0]!='18':raise ValueError('schema_18_required')
        if conn.execute('PRAGMA integrity_check').fetchall()!=[('ok',)]:raise ValueError('integrity')


def snapshot(db,target):
    check_schema(db)
    with sqlite3.connect(Path(db).resolve().as_uri()+'?mode=ro',uri=True) as src,sqlite3.connect(target) as dest:src.backup(dest)
    check_schema(target)


def preflight_config(config_path):
    from .runtime import runtime_factory
    config=json.loads(Path(config_path).read_text());moodle=config['moodle_gateway']
    runtime_factory(moodle)
    for path in (os.environ['MOODLE_GATEWAY_AUTH_STATE_REF'],):
        info=Path(path).lstat()
        if info.st_uid!=os.getuid() or info.st_mode&0o077 or Path(path).is_symlink():raise ValueError('private_auth')
        with open(path) as f:state=json.load(f)
        if str(state['userid'])!=moodle['account_ref'] or state['origin']!=moodle['site_ref']:raise ValueError('auth_binding')
    for path in (moodle['staging_dir'],moodle['spool_dir']):
        info=Path(path).lstat()
        if info.st_uid!=os.getuid() or info.st_mode&0o077 or Path(path).resolve()!=Path(path):raise ValueError('private_directory')
    # I0 owns these shared surfaces. Refuse a release before downtime if not merged.
    from assisthub_core.tools import EXPOSED_TOOLS
    from assisthub_core.tools.mcp_server import TOOL_SPECS
    from assisthub_core.tools.moodle_gateway import TOOL_NAMES
    if not set(TOOL_NAMES)<=set(EXPOSED_TOOLS) or not set(TOOL_NAMES)<={t['name'] for t in TOOL_SPECS}:raise ValueError('i0_mcp_wiring_required')


_VERIFY_STAGES = ('schema', 'tools', 'live_search', 'collector_sync_health')


def _unchecked_gap(gap):
    # Core projects Gateway coverage entries as "name:status" strings. These
    # are the only unchecked/handoff statuses in the existing Gateway contract.
    if not isinstance(gap, str):
        return False
    codes = gap.split(':')
    if codes[-1] not in ('not_checked', 'external_handoff'):
        return False
    # An allowed final status must not mask an earlier auth/transport failure.
    return not any(code.lower().startswith(('auth', 'session', 'login', 'transport',
                                           'network', 'connection', 'permission')) or
                   code.lower().endswith(('_unauthorized', '_forbidden', '_denied',
                                          '_failure', '_failed', '_error', '_timeout',
                                          '_unavailable')) or
                   code.lower() in ('denied', 'forbidden', 'unauthorized', 'unauthenticated',
                                    'invalidsesskey', 'invalid_session', 'invalid_token',
                                    'timeout', 'unavailable', 'failed', 'account_mismatch',
                                    'identity_unresolved', 'rate_limited',
                                    'retry_budget_exceeded') for code in codes)


def verify_core(config,*,query):
    """Check wiring, not complete content coverage; emit only bounded counters."""
    stage = 'schema'
    try:
        from assisthub_core.core_protocol import CoreClient
        from assisthub_core.tools.mcp_server import CoreDispatcher,handle_message
        client=CoreClient(config['core']['socket'],timeout=125)
        if client.ping()['schema_version']!=18:raise ValueError(stage)
        stage = 'tools'
        names={t['name'] for t in handle_message({'id':1,'method':'tools/list'},CoreDispatcher(config['core']['socket']))['result']['tools']}
        if not {'search_moodle','read_moodle','get_moodle_assignment_bundle','get_moodle_changes'}<=names:raise ValueError(stage)
        stage = 'live_search'
        response=client.tool('search_moodle',{'query':query,'freshness':'current'})
        if response['status'] not in ('ok', 'unknown') or response['error']:raise ValueError(stage)
        catalog=response['data']['catalog'];gaps=response['coverage_gaps']
        if not isinstance(catalog, list) or not catalog:raise ValueError(stage)
        if not isinstance(gaps, list) or not all(_unchecked_gap(gap) for gap in gaps):raise ValueError(stage)
        count=len(catalog)
        stage = 'collector_sync_health'
        health=client.tool('get_source_health',{})
        components=[c for source in health['data']['sources'].values() for c in source['components']]
        if not any(c['component_id']=='moodle-full-sync' and c['color']=='green' and c['freshness_s'] is not None and 0<=c['freshness_s']<=1200 for c in components):raise ValueError(stage)
    except Exception:
        # Include connection, malformed-response and tool errors in the stage,
        # without retaining private diagnostics in the displayed exception.
        raise ValueError(stage) from None
    print(f"status={response['status']} count={count} gaps={len(gaps)}")


def main(argv=None):
    args=sys.argv[1:] if argv is None else argv
    operation=None
    try:
        operation=args[0]
        if operation=='verify_core':verify_core(json.loads(Path(args[1]).read_text()),query=args[2])
        elif operation=='verify_delivery_binding':verify_delivery_binding(*args[1:])
        elif operation=='patch_runtime':patch_runtime(*args[1:])
        elif operation=='preflight_config':preflight_config(*args[1:])
        elif operation=='snapshot':snapshot(*args[1:])
        elif operation=='check_schema':check_schema(*args[1:])
        else:raise ValueError('operation')
        return 0
    except Exception as exc:
        if operation=='verify_core':
            stage=str(exc) if isinstance(exc,ValueError) and str(exc) in _VERIFY_STAGES else 'schema'
            sys.stderr.write(f'Moodle wiring check failed: {stage}\n')
        else:
            sys.stderr.write('Moodle wiring check failed; private diagnostics suppressed\n')
        return 1


if __name__=='__main__':raise SystemExit(main())
