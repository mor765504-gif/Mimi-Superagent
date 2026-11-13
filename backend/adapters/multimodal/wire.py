"""Root deployment helpers. Fixed output only; never source or display env files."""
import argparse
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import yaml
from adapters.multimodal.production import MODELS, CATEGORIES, BUDGET_REF, CREDENTIAL_REF, TOOLS
from adapters.multimodal.host import load_host_context

FIELDS = {'region':'cn-beijing', 'allowed_model_ids':json.dumps(list(MODELS),separators=(',',':')),
          'data_policy':json.dumps(list(CATEGORIES),separators=(',',':')),
          'budget_ref':BUDGET_REF, 'credential_ref':CREDENTIAL_REF}


def regular(path):
    path = Path(path)
    if not path.is_absolute() or path.resolve() != path:
        raise ValueError('unsafe_path')
    info = path.stat()
    if not stat.S_ISREG(info.st_mode): raise ValueError('regular_file_required')
    return info


def metadata(path):
    """Count key assignments/check length, discarding each key line immediately.

    Only nonsecret names/values survive this function. No env evaluation or
    expansion; append operations never rewrite existing key bytes.
    """
    regular(path)
    count, length, values = 0, 0, {}
    fd = os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as stream:
        if os.fstat(stream.fileno()).st_size > 65536: raise ValueError('env_too_large')
        for line in stream:
            name, sep, value = line.strip().partition(b'=')
            if name == b'DASHSCOPE_API_KEY' and sep:
                count += 1
                length = len(value.strip().strip(b"\"'"))
                del line, value
                continue
            if sep and name.decode('ascii',errors='ignore') in (*FIELDS,'workspace_id'):
                name = name.decode('ascii')
                if name in values: raise ValueError('duplicate_host_field')
                values[name] = value.decode('utf-8').strip()
    if count != 1 or length == 0: raise ValueError('key_line_missing_duplicate_or_empty')
    if values.get('workspace_id'): raise ValueError('workspace_conflict')
    for name, expected in FIELDS.items():
        if name not in values: continue
        actual = values[name]
        if name in ('allowed_model_ids','data_policy'):
            if json.loads(actual) != json.loads(expected): raise ValueError('binding_conflict')
        elif actual != expected: raise ValueError('binding_conflict')
    return values


def read_config(path):
    regular(path)
    raw = Path(path).read_text()
    try: return json.loads(raw), True
    except ValueError: return yaml.safe_load(raw), False


def entry(args):
    return {'enabled':True,'command':args.python,'args':['-m','adapters.multimodal.mcp_server'],
        'timeout':150,'tools':{'include':list(TOOLS)},'env':{
            'PYTHONPATH':args.source+'/core:'+args.source, 'PYTHONDONTWRITEBYTECODE':'1',
            'ASSISTHUB_MULTIMODAL_HOST':str(Path(args.env).parent/'multimodal-host.json'),
            'ASSISTHUB_CAPABILITY_HOST_FACTORY':'adapters.multimodal.production:load_host_context',
            'ASSISTHUB_BLOB_ROOT':args.state,'ASSISTHUB_BAILIAN_ENV':args.env}}


def preflight(args):
    info = regular(args.config)
    if info.st_uid != pwd.getpwnam(args.user).pw_uid: raise ValueError('config_owner_mismatch')
    regular(args.runtime)
    values = metadata(args.env)
    cfg, _ = read_config(args.config)
    if not isinstance(cfg,dict) or not isinstance(cfg.get('mcp_servers',{}),dict): raise ValueError('invalid_config')
    # Validate all candidate inputs BEFORE backup/mutation.
    runtime = json.loads(Path(args.runtime).read_text())
    if not all(isinstance(runtime.get(k),str) and runtime[k].strip() for k in ('owner','chat')):
        raise ValueError('runtime_identity_missing')
    if Path(args.state).exists():
        state = Path(args.state)
        if state.resolve() != state or not state.is_dir(): raise ValueError('invalid_state_root')
    print('PASS wire_preflight')


def replace_owned(path, text):
    path = Path(path); info = regular(path)
    fd, name = tempfile.mkstemp(prefix='.'+path.name+'-wire-',dir=path.parent)
    try:
        # Retain xattrs/ACLs (including Core read ACL) in addition to uid/mode.
        shutil.copy2(path,name)
        with os.fdopen(fd,'w') as stream:
            os.fchmod(stream.fileno(),stat.S_IMODE(info.st_mode))
            if os.geteuid()==0: os.fchown(stream.fileno(),info.st_uid,info.st_gid)
            stream.seek(0); stream.truncate()
            stream.write(text); stream.flush(); os.fsync(stream.fileno())
        os.replace(name,path)
        fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
        try: os.fsync(fd)
        finally: os.close(fd)
    finally:
        if os.path.exists(name): os.unlink(name)


def patch_config(args):
    # Abort on a Hermes rewrite since backup; rollback will not overwrite a
    # concurrent update unless this script has already changed the config.
    if Path(args.config).read_bytes()!=Path(args.backup+'/config.yaml').read_bytes():
        raise ValueError('config_changed_since_backup')
    cfg, is_json = read_config(args.config)
    cfg.setdefault('mcp_servers',{})['multimodal'] = entry(args)
    text = json.dumps(cfg,ensure_ascii=False,indent=2)+'\n' if is_json else yaml.safe_dump(cfg,allow_unicode=True,sort_keys=False)
    Path(args.backup+'/config-patched').touch(mode=0o600)
    replace_owned(args.config,text)
    print('PASS config_patch')


def append_env(args):
    values = metadata(args.env)
    missing = [f'{k}={v}\n' for k,v in FIELDS.items() if k not in values]
    if missing:
        fd = os.open(args.env,os.O_RDWR|os.O_APPEND|os.O_NOFOLLOW)
        with os.fdopen(fd,'a+b') as stream:
            stream.seek(-1,os.SEEK_END)
            newline = stream.read(1) == b'\n'
            stream.write(('' if newline else '\n').encode()+''.join(missing).encode())
            stream.flush(); os.fsync(stream.fileno())
    print('PASS env_append')


def _validate_host_extensions(config):
    # This phase projects identity; it must not initialize stores or contact
    # brokers to validate their configuration. Preserve all other host fields.
    for key in ('free_quota_only_confirmed','material_authority_required'):
        if key in config and type(config[key]) is not bool:
            raise ValueError('host_boolean_required')
    for key in ('mm_control_root','material_authority_broker',
                'processing_authority_broker','asr_completion_socket'):
        if key in config:
            value=config[key]
            if not isinstance(value,str) or not value.strip() or not Path(value).is_absolute() or '..' in Path(value).parts or '\x00' in value:
                raise ValueError('host_absolute_path_required')
    if config.get('material_authority_required') is True and not config.get('material_authority_broker'):
        raise ValueError('material_authority_broker_required')
    for key in ('profile_ref','host_ref','task_ref'):
        if key in config and (not isinstance(config[key],str) or not config[key].strip()):
            raise ValueError('host_processing_identity_required')
    if 'processing_grant_ttl_s' in config:
        from adapters.multimodal.production import ProcessingBrokerAuthority
        ProcessingBrokerAuthority._Lifetime(config['processing_grant_ttl_s'])


def host_config(args):
    runtime=json.loads(Path(args.runtime).read_text())
    path=Path(args.env).parent/'multimodal-host.json'
    # Preserve an explicit existing free-only attestation; never invent one.
    projection=dict(owner=runtime['owner'],chat=runtime['chat'],blob_root=args.state,
                    free_quota_only_confirmed=False)
    if not all(isinstance(runtime.get(k),str) and runtime[k].strip() for k in ('owner','chat')):
        raise ValueError('runtime_identity_missing')
    if path.exists():
        info=regular(path)
        if info.st_uid not in (0,os.geteuid()) or info.st_mode & 0o027: raise ValueError('host_permissions')
        old=json.loads(path.read_text())
        if not isinstance(old,dict): raise ValueError('host_object_required')
        if (old.get('owner'),old.get('chat'),old.get('blob_root'))!=(runtime['owner'],runtime['chat'],args.state):
            raise ValueError('host_identity_conflict')
        _validate_host_extensions(old)
        projection.update(old)
    content=json.dumps(projection,ensure_ascii=False,indent=2)+'\n'
    if not path.exists():
        fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o640)
        with os.fdopen(fd,'w') as stream: stream.write(content); stream.flush(); os.fsync(stream.fileno())
    else: replace_owned(path,content)
    print('PASS host_identity_projection')


def verify(args):
    cfg,_=read_config(args.config)
    spec=cfg['mcp_servers']['multimodal']
    if spec!=entry(args): raise ValueError('entry_mismatch')
    env=dict(os.environ,**spec['env'])
    # tools/list reads no host credentials and makes no provider request.
    result=subprocess.run([spec['command'],*spec['args']],env=env,input=json.dumps(
        {'jsonrpc':'2.0','id':1,'method':'tools/list'})+'\n',text=True,capture_output=True,timeout=30,check=True)
    rows=[json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    if len(rows)!=1 or {t['name'] for t in rows[0]['result']['tools']}!=set(TOOLS): raise ValueError('tool_list_mismatch')
    previous=dict(os.environ)
    try:
        os.environ.update(spec['env'])
        ctx=load_host_context()
        binding=ctx.get('binding')
        if (binding is None or binding.region!='cn-beijing' or binding.workspace_id is not None
                or binding.allowed_model_ids!=MODELS or binding.data_policy!=CATEGORIES
                or binding.budget_ref!=BUDGET_REF or binding.credential_ref!=CREDENTIAL_REF
                or ctx.get('client') is None or not ctx.get('task_ref') or not ctx.get('owner_ref')):
            raise ValueError('host_binding_failed')
        # Factory only builds a closed/lazy transport; do not read the key or reserve.
        ctx['client'].close()
        free_only=ctx['transport'].confirmed
    finally:
        os.environ.clear(); os.environ.update(previous)
    print('PASS tools_list host_binding (no provider call)')
    if not free_only: print('LIMITATION free_quota_guard_unverified; outbound disabled')


def regression(args):
    def checks(path):
        raw=Path(path).read_text().splitlines(); values={}
        for line in raw:
            m=re.fullmatch(r'(PASS|FAIL|MISSING) ([A-Za-z0-9_.-]+)',line)
            if not m or m[2] in values: raise ValueError('invalid_preflight_evidence')
            values[m[2]]=m[1]
        if not values: raise ValueError('empty_preflight_evidence')
        return values
    before,after=checks(args.backup+'/preflight-before'),checks(args.backup+'/preflight-after')
    if set(before)-set(after) or any(v!='PASS' and before.get(k)=='PASS' or
        v!='PASS' and k not in before for k,v in after.items()): raise ValueError('preflight_regression')
    print('PASS school_regression_gate')


def main():
    p=argparse.ArgumentParser(); p.add_argument('phase',choices=['preflight','append','host','patch','verify','regression'])
    for name in ('config','env','runtime','state','source','python','user','backup'): p.add_argument('--'+name,required=True)
    args=p.parse_args()
    try:
        {'preflight':preflight,'append':append_env,'host':host_config,'patch':patch_config,
         'verify':verify,'regression':regression}[args.phase](args)
    except Exception:
        # Neither arbitrary diagnostics, paths, config values nor provider bodies.
        print('ABORT multimodal '+args.phase+' failed',file=sys.stderr); return 1
    return 0

if __name__=='__main__': raise SystemExit(main())
