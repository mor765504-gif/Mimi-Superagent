"""Bounded script helpers. No credentials/provider loading or external sends."""
import json
import os
from pathlib import Path
import sqlite3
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


def patch_runtime(source,target,release_root,base_url,auth_ref,staging):
    config=json.loads(Path(source).read_text());state=json.loads(Path(auth_ref).read_text())
    url=urlsplit(base_url);origin=url.scheme+'://'+url.netloc
    if url.scheme!='https' or url.username or url.password or url.path not in ('','/') or url.query or url.fragment:raise ValueError('base_url')
    if state['origin']!=origin or type(state['userid']) is not int or state['userid']<=0:raise ValueError('auth_scope')
    config['source_root']=release_root
    config['moodle_gateway']={'owner_ref':config['owner'],'chat_ref':config['chat'],
        'account_ref':str(state['userid']),'site_ref':origin,
        'core_socket':config['core']['socket'],'core_host_socket':config['core']['host_socket'],
        'delivery_binding':{'chat_ref':config['chat']},'staging_dir':staging,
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


def verify_core(config,*,query):
    from assisthub_core.core_protocol import CoreClient
    from assisthub_core.tools.mcp_server import CoreDispatcher,handle_message
    client=CoreClient(config['core']['socket'],timeout=125)
    if client.ping()['schema_version']!=18:raise ValueError('schema')
    names={t['name'] for t in handle_message({'id':1,'method':'tools/list'},CoreDispatcher(config['core']['socket']))['result']['tools']}
    if not {'search_moodle','read_moodle','get_moodle_assignment_bundle','get_moodle_changes'}<=names:raise ValueError('tools')
    response=client.tool('search_moodle',{'query':query,'freshness':'current'})
    if response['status']!='ok':raise ValueError('live_search')
    data=response['data'];count=len(data['catalog'])
    health=client.tool('get_source_health',{})
    components=[c for source in health['data']['sources'].values() for c in source['components']]
    if not any(c['component_id']=='moodle-full-sync' and c['color']=='green' and c['freshness_s'] is not None and 0<=c['freshness_s']<=1200 for c in components):raise ValueError('collector_sync_health')
    print(f'status=ok count={count}')


def main(argv=None):
    args=sys.argv[1:] if argv is None else argv
    try:
        operation=args[0]
        if operation=='verify_core':verify_core(json.loads(Path(args[1]).read_text()),query=args[2])
        elif operation=='patch_runtime':patch_runtime(*args[1:])
        elif operation=='preflight_config':preflight_config(*args[1:])
        elif operation=='snapshot':snapshot(*args[1:])
        elif operation=='check_schema':check_schema(*args[1:])
        else:raise ValueError('operation')
        return 0
    except Exception:
        sys.stderr.write('Moodle wiring check failed; private diagnostics suppressed\n');return 1


if __name__=='__main__':raise SystemExit(main())
