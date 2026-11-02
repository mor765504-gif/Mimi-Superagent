"""R4 source/timeout patch and provider-free check; env uses filetrans splice."""
import argparse
import importlib
import json
import os
from pathlib import Path
import sys

from .filetrans_wire import verify as verify_filetrans
from .production import TOOLS
from .wire import read_config, regular, replace_owned


def _checked(config, wait_seconds):
    cfg,is_json=read_config(config)
    spec=cfg['mcp_servers']['multimodal']
    if (spec.get('enabled') is not True or spec.get('args')!=['-m','adapters.multimodal.mcp_server']
            or set(spec.get('tools',{}).get('include',[]))!=set(TOOLS)):
        raise ValueError('multimodal_entry_mismatch')
    actual=float(spec.get('env',{}).get('ASSISTHUB_MM_WAIT_SECONDS',os.environ.get('ASSISTHUB_MM_WAIT_SECONDS','600')))
    if not 0 <= wait_seconds <= 3600 or actual!=wait_seconds:
        raise ValueError('asr_wait_binding_mismatch')
    return cfg,is_json,spec


def patch_timeout(config, *, wait_seconds=600, backup=None, source=None, python=None):
    if backup and Path(config).read_bytes()!=Path(backup).read_bytes():
        raise ValueError('config_changed_since_backup')
    cfg,is_json,spec=_checked(config,wait_seconds)
    # Source publication requires exactly the same two source fields as filetrans.
    # All profile/toolset/other MCP fields retain their values.
    if source is not None:
        spec['command']=python
        spec['env']['PYTHONPATH']=source+'/core:'+source
    spec['timeout']=wait_seconds+60
    if backup: (Path(backup).parent/'config-patched').touch(mode=0o600)
    text=json.dumps(cfg,ensure_ascii=False,indent=2)+'\n' if is_json else __import__('yaml').safe_dump(cfg,allow_unicode=True,sort_keys=False)
    replace_owned(config,text)
    if backup:
        # Only public config; private 0700 backup parent. Preserve rewrite fence.
        (Path(backup).parent/'patched-config').write_bytes(Path(config).read_bytes())
        (Path(backup).parent/'patched-config').chmod(0o600)


def restore(config, backup):
    patched=Path(backup).parent/'patched-config'
    if patched.exists() and Path(config).read_bytes()!=patched.read_bytes():
        raise ValueError('config_changed_after_patch')
    replace_owned(config,Path(backup).read_text())


def verify(config, envfile, source, python, wait_seconds):
    _,_,spec=_checked(config,wait_seconds)
    if spec['timeout'] != wait_seconds+60:
        raise ValueError('mcp_timeout_mismatch')
    # Imports are the host dependency check. ffmpeg is optional and runtime-gated.
    importlib.import_module('pypdfium2')
    importlib.import_module('PIL')
    verify_filetrans(config,envfile,source,python)
    import shutil
    print('PASS R4 host_self_check pdfium/PIL; ffmpeg='+('available' if shutil.which('ffmpeg') else 'unavailable'))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('phase',choices=('preflight','patch','restore','verify'))
    for name in ('config','backup','source','python','env'): parser.add_argument('--'+name)
    parser.add_argument('--wait-seconds',type=int,default=600)
    args=parser.parse_args()
    try:
        if args.phase=='preflight':
            if regular(args.config).st_uid!=os.getuid(): raise ValueError('config_owner_mismatch')
            _checked(args.config,args.wait_seconds)
        elif args.phase=='patch':
            patch_timeout(args.config,wait_seconds=args.wait_seconds,backup=args.backup,source=args.source,python=args.python)
        elif args.phase=='restore': restore(args.config,args.backup)
        else: verify(args.config,args.env,args.source,args.python,args.wait_seconds)
    except Exception:
        print('ABORT R4 '+args.phase+' failed',file=sys.stderr)
        return 1
    return 0


if __name__=='__main__': raise SystemExit(main())
