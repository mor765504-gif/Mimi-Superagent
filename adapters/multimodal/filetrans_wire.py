"""Nonsecret allowlist splice and provider-free C0 deployment verification.

Never materialize key lines. mmap searches line delimiters and assignment names;
only whitelisted metadata values are sliced. Key must precede the edited field:
then neither splice nor rollback writes any byte of the key line. Backups are
opaque filesystem copies, private to root. No env evaluation or secret reader.
"""
import argparse
import fcntl
import json
import mmap
import os
from pathlib import Path
import stat
import subprocess
import sys
from .host import _METADATA, _binding_from_values
from .production import MODELS, CATEGORIES, BUDGET_REF, CREDENTIAL_REF, TOOLS
from .wire import read_config, replace_owned

MODEL='qwen3-asr-flash-filetrans'
OLD_MODELS=('qwen3-vl-flash','qwen3-asr-flash')


def metadata_offsets(fd):
    info=os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 65536:
        raise ValueError('invalid_env')
    values={}; offsets={}; key_end=None
    with mmap.mmap(fd,0,access=mmap.ACCESS_READ) as view:
        start=0
        while start < len(view):
            newline=view.find(b'\n',start)
            end=len(view) if newline < 0 else newline
            equals=view.find(b'=',start,end)
            if equals >= 0:
                # Bound name slicing; arbitrary key values never enter Python.
                if equals-start > 128: raise ValueError('invalid_field_name')
                name=view[start:equals].strip().decode('ascii')
                if name == 'DASHSCOPE_API_KEY':
                    if key_end is not None: raise ValueError('duplicate_key_assignment')
                    key_end=end
                if name in _METADATA:
                    if name in values: raise ValueError('duplicate_field')
                    value_end=end-1 if end > equals and view[end-1:end] == b'\r' else end
                    values[name]=view[equals+1:value_end].decode('utf-8').strip()
                    offsets[name]=(equals+1,value_end)
            start=end+1
    if key_end is None: raise ValueError('key_assignment_missing')
    if 'allowed_model_ids' not in offsets or key_end >= offsets['allowed_model_ids'][0]:
        raise ValueError('key_must_precede_allowlist')
    return values, offsets


def checked_open(path, flags):
    path=Path(path)
    if not path.is_absolute() or path.resolve()!=path: raise ValueError('unsafe_env_path')
    return os.open(path,flags|os.O_NOFOLLOW|os.O_NONBLOCK)


def splice(fd, start, end, replacement):
    """Move only bytes AFTER allowlist; key inode and byte range are untouched."""
    size=os.fstat(fd).st_size
    delta=len(replacement)-(end-start)
    if delta > 0:
        os.ftruncate(fd,size+delta)
        cursor=size
        while cursor > end:
            left=max(end,cursor-4096)
            raw=os.pread(fd,cursor-left,left)
            if len(raw)!=cursor-left or os.pwrite(fd,raw,left+delta)!=len(raw): raise OSError('short_splice')
            cursor=left
    elif delta < 0:
        cursor=end
        while cursor < size:
            raw=os.pread(fd,min(4096,size-cursor),cursor)
            if not raw or os.pwrite(fd,raw,cursor+delta)!=len(raw): raise OSError('short_splice')
            cursor+=len(raw)
    if os.pwrite(fd,replacement,start)!=len(replacement): raise OSError('short_splice')
    if delta < 0: os.ftruncate(fd,size+delta)
    os.fsync(fd)


def preflight_allowlist(path):
    fd=checked_open(path,os.O_RDONLY)
    try:
        values,_=metadata_offsets(fd)
        if (values.get('region')!='cn-beijing' or
                json.loads(values['allowed_model_ids']) not in (list(OLD_MODELS),list(MODELS))):
            raise ValueError('binding_conflict')
    finally: os.close(fd)


def patch_allowlist(path):
    fd=checked_open(path,os.O_RDWR)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX)
        values,offsets=metadata_offsets(fd)
        models=json.loads(values['allowed_model_ids'])
        if values.get('region') != 'cn-beijing' or models not in (list(OLD_MODELS),list(MODELS)):
            raise ValueError('binding_conflict')
        if models == list(MODELS): return
        start,end=offsets['allowed_model_ids']
        splice(fd,start,end,json.dumps(list(MODELS),separators=(',',':')).encode())
    finally: os.close(fd)


def restore_allowlist(path, backup):
    """Restore opaque suffix from backup even after an interrupted splice.

    Copy begins at allowlist VALUE offset, never at the key. Prefix size/layout
    must match; no full env-file rewrite or replacement on rollback.
    """
    source=checked_open(backup,os.O_RDONLY); target=checked_open(path,os.O_RDWR)
    try:
        fcntl.flock(target,fcntl.LOCK_EX)
        _,offsets=metadata_offsets(source)
        start,_=offsets['allowed_model_ids']
        size=os.fstat(source).st_size
        # prefix must be the original inode content (script never changes it).
        cursor=start
        while cursor < size:
            raw=os.pread(source,min(4096,size-cursor),cursor)
            if not raw or os.pwrite(target,raw,cursor)!=len(raw): raise OSError('short_restore')
            cursor+=len(raw)
        os.ftruncate(target,size); os.fsync(target)
    finally: os.close(source); os.close(target)


def patch_source(config, source, python, backup=None):
    if backup and Path(config).read_bytes()!=Path(backup).read_bytes():
        raise ValueError('config_changed_since_backup')
    cfg,is_json=read_config(config)
    spec=cfg['mcp_servers']['multimodal']
    if (spec.get('enabled') is not True or spec.get('args') != ['-m','adapters.multimodal.mcp_server']
            or set(spec.get('tools',{}).get('include',[])) != set(TOOLS)):
        raise ValueError('multimodal_entry_mismatch')
    if backup: (Path(backup).parent/'config-patched').touch(mode=0o600)
    spec['command']=python
    spec['env']['PYTHONPATH']=source+'/core:'+source
    replace_owned(config,json.dumps(cfg,ensure_ascii=False,indent=2)+'\n' if is_json else
                  __import__('yaml').safe_dump(cfg,allow_unicode=True,sort_keys=False))


def verify(config, envfile, source, python):
    fd=checked_open(envfile,os.O_RDONLY)
    try: values,_=metadata_offsets(fd)
    finally: os.close(fd)
    binding=_binding_from_values(values)
    if (binding.region!='cn-beijing' or binding.workspace_id is not None or binding.allowed_model_ids!=MODELS
            or binding.data_policy!=CATEGORIES or binding.budget_ref!=BUDGET_REF
            or binding.credential_ref!=CREDENTIAL_REF): raise ValueError('host_binding_failed')
    cfg,_=read_config(config); spec=cfg['mcp_servers']['multimodal']
    if (spec.get('enabled') is not True or spec.get('command')!=python
            or spec.get('args')!=['-m','adapters.multimodal.mcp_server']
            or spec['env'].get('PYTHONPATH')!=source+'/core:'+source
            or spec['env'].get('ASSISTHUB_BAILIAN_ENV')!=envfile
            or spec['env'].get('ASSISTHUB_CAPABILITY_HOST_FACTORY')!='adapters.multimodal.production:load_host_context'
            or set(spec.get('tools',{}).get('include',[]))!=set(TOOLS)):
        raise ValueError('multimodal_entry_mismatch')
    env=dict(os.environ,**spec['env'])
    result=subprocess.run([python,*spec['args']],env=env,input=json.dumps(
        {'jsonrpc':'2.0','id':1,'method':'tools/list'})+'\n',text=True,capture_output=True,timeout=30,check=True)
    rows=[json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    if len(rows)!=1 or {t['name'] for t in rows[0]['result']['tools']}!=set(TOOLS):
        raise ValueError('tool_list_mismatch')
    # Build production host from nonsecret projection, not load_host_context's env reader.
    from . import production
    previous=dict(os.environ)
    try:
        os.environ.update(spec['env'])
        ctx=production.load_host_context()
        if not ctx.get('owner_ref') or not ctx.get('chat_id') or not callable(ctx.get('audio_upload')):
            raise ValueError('host_identity_missing')
        if str(ctx['blob_root']) != spec['env'].get('ASSISTHUB_BLOB_ROOT'): raise ValueError('blob_binding_mismatch')
        if ctx['job_store'].state.path.exists():
            production.read_json(ctx['job_store'].state.path)
        if ctx['usage_sink'].state.path.exists():
            production.MonthlyBudget.validate_state(ctx['usage_sink'].snapshot())
        ctx['transport'].close()
    finally:
        os.environ.clear(); os.environ.update(previous)
    print('PASS tools_list host_binding filetrans (no provider call or key read)')


def main():
    parser=argparse.ArgumentParser(); parser.add_argument('phase',choices=('preflight','patch','restore','source','verify'))
    for name in ('env','backup','config','source','python'): parser.add_argument('--'+name)
    args=parser.parse_args()
    try:
        if args.phase=='preflight': preflight_allowlist(args.env)
        elif args.phase=='patch': patch_allowlist(args.env)
        elif args.phase=='restore': restore_allowlist(args.env,args.backup)
        elif args.phase=='source': patch_source(args.config,args.source,args.python,args.backup)
        else: verify(args.config,args.env,args.source,args.python)
    except Exception:
        print('ABORT filetrans '+args.phase+' failed',file=sys.stderr); return 1
    return 0

if __name__=='__main__': raise SystemExit(main())
