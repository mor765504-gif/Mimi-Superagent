#!/usr/bin/env python3
"""Register private, verified local tools for Mimi without changing shell settings."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

ALLOWED=('node','npm','npx','cua-driver','pdftotext','pdfinfo','ffmpeg','ffprobe','limactl','uvx')
SYSTEM='/usr/bin:/bin:/usr/sbin:/sbin'
FFMPEG_WHEEL_SHA256='5636d691e36e5274b13fe38182b1f627b2e35dcecc63944012c2470f9484fc45'

def private_home(path):
    home=Path(path).expanduser().resolve(strict=True);st=home.stat()
    if not home.is_dir() or st.st_uid!=os.getuid() or st.st_mode&0o077: raise ValueError('private_owned_home_required')
    return home

def checksum(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()

def check_dirs(home):
    for p in (home/'tools',home/'tools/paths'):
        if p.is_symlink():raise ValueError('tool_directory_symlink_refused')
        p.mkdir(mode=0o700,exist_ok=True)
        st=p.stat()
        if st.st_uid!=os.getuid() or st.st_mode&0o077:raise ValueError('private_tool_directory_required')

def load(home):
    path=home/'tools/config.json'
    try:
        st=path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077:raise ValueError('private_tool_config_required')
        obj=json.loads(path.read_text())
        if not isinstance(obj,dict) or obj.get('version')!=1 or not isinstance(obj.get('tools'),dict):raise ValueError('invalid_tool_config')
        return obj
    except FileNotFoundError:return {'version':1,'tools':{}}

def register(home, assignments):
    check_dirs(home);obj=load(home); staged=[]
    for name,raw in assignments.items():
        if name not in ALLOWED:raise ValueError('unknown_tool')
        p=Path(raw).expanduser()
        source_directory=p.parent
        if not p.is_absolute():raise ValueError('absolute_executable_required')
        p=p.resolve(strict=True)
        if not p.is_file() or not os.access(p,os.X_OK):raise ValueError('tool_not_executable: '+name)
        arg='-v' if name in ('pdftotext','pdfinfo') else '-version' if name in ('ffmpeg','ffprobe') else '--version'
        env={'HOME':str(Path.home()),'PATH':str(source_directory)+':'+str(p.parent)+':'+SYSTEM,'CUA_DRIVER_RS_TELEMETRY_ENABLED':'0'}
        q=subprocess.run([str(p),arg],env=env,text=True,capture_output=True,timeout=20)
        if q.returncode:raise ValueError('tool_version_failed: '+name)
        line=(q.stdout+'\n'+q.stderr).strip().splitlines()
        if not line:raise ValueError('tool_version_missing: '+name)
        staged.append((name,p,{'path':str(p),'version':line[0][:300],'sha256':checksum(p)}))
    for name,p,record in staged:
        slot=home/'tools/paths'/name
        if slot.is_symlink(): raise ValueError('tool_directory_symlink_refused')
        slot.mkdir(mode=0o700,exist_ok=True)
        st=slot.stat()
        if st.st_uid!=os.getuid() or st.st_mode&0o077: raise ValueError('private_tool_directory_required')
        link=slot/name; temp=slot/('.'+name+'.'+os.urandom(8).hex())
        os.symlink(str(p),temp);os.replace(temp,link);obj['tools'][name]=record
    fd,tmp=tempfile.mkstemp(prefix='.config-',dir=home/'tools')
    try:
        with os.fdopen(fd,'w') as f:json.dump(obj,f,indent=2,sort_keys=True);f.write('\n');f.flush();os.fsync(f.fileno())
        os.replace(tmp,home/'tools/config.json')
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    return status(home)

def status(home):
    for directory in (home/'tools', home/'tools/paths'):
        if directory.exists() or directory.is_symlink():
            st=directory.lstat()
            if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077:raise ValueError('private_tool_directory_required')
    obj=load(home); valid={}; invalid=[]
    base=home/'tools/paths'
    for name,record in obj['tools'].items():
        if name not in ALLOWED or not isinstance(record,dict):invalid.append(name);continue
        try:
            p=Path(record['path']);slot=base/name;link=slot/name
            st=slot.lstat()
            if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077 or set(os.listdir(slot))!={name} or not p.is_absolute() or not p.is_file() or not os.access(p,os.X_OK) or not link.is_symlink() or os.readlink(link)!=str(p) or checksum(p)!=record['sha256']:
                invalid.append(name);continue
            valid[name]={'path':str(p),'version':record['version']}
        except (OSError,KeyError,TypeError):invalid.append(name)
    cua_path = valid['cua-driver']['path'] if 'cua-driver' in valid else None
    if cua_path is None:
        rt_bin = home/'runtime/bin/cua-driver'
        if rt_bin.is_file() and os.access(rt_bin, os.X_OK):
            cua_path = str(rt_bin)
    extra_bins = [str(base/name) for name in ALLOWED if name in valid]
    if (home/'runtime/bin').is_dir() and str(home/'runtime/bin') not in extra_bins:
        extra_bins.append(str(home/'runtime/bin'))
    return {'tools':valid,'invalid':invalid,'required_missing':[] if 'node' in valid else ['node'],
            'optional_missing':[n for n in ('cua-driver','pdftotext','pdfinfo','ffmpeg','ffprobe','limactl') if n not in valid],
            'hermes_cua_driver_cmd':cua_path,
            'cua_driver':{'installed':cua_path is not None,'path':cua_path,'registered':'cua-driver' in valid,
                          'version':valid['cua-driver']['version'] if 'cua-driver' in valid else None},
            'path':':'.join(extra_bins+[SYSTEM])}

def discover(home):
    # Never replace a user's existing selection, even if it now needs repair.
    existing=load(home)['tools']
    candidates={}
    prefixes=[home/'runtime/bin',Path.home()/'.local/opt/node/bin',Path('/opt/homebrew/opt/node@22/bin'),Path('/usr/local/opt/node@22/bin'),Path('/opt/homebrew/bin'),Path('/usr/local/bin'),Path('/usr/bin'),Path('/Applications/CuaDriver.app/Contents/MacOS'),Path.home()/'.local/bin',Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/native/poppler/poppler/bin']
    for name in ALLOWED:
        if name in existing: continue
        for prefix in prefixes:
            p=prefix/name
            if p.is_file() and os.access(p,os.X_OK):candidates[name]=str(p);break
    failed=[]
    for name,path in candidates.items():
        try: register(home,{name:path})
        except (OSError,ValueError,subprocess.SubprocessError): failed.append(name)
    result=status(home);result['discovery_failed']=failed
    return result


def _load_cua_driver_bundle():
    import importlib.util
    mac_parent = Path(__file__).resolve().parent.parent
    for rel in (
        'Mimi.app/Contents/Resources/source/backend/deploy/mimi_cli/cua_driver_bundle.py',
        'Mimi.app/Contents/Resources/source/deploy/mimi_cli/cua_driver_bundle.py',
        'backend/deploy/mimi_cli/cua_driver_bundle.py',
        'deploy/mimi_cli/cua_driver_bundle.py',
    ):
        cand = mac_parent / rel
        if cand.is_file():
            spec = importlib.util.spec_from_file_location('mimi_cua_driver_bundle', cand)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    raise FileNotFoundError('cua_driver_bundle_module_missing')


def install_cua_driver(home, *, archive=None, expected_sha256=None, allow_unsigned_test=False):
    check_dirs(home)
    cua_mod = _load_cua_driver_bundle()
    installed = cua_mod.install_bundle(
        home/'runtime',
        archive_path=Path(archive) if archive else None,
        expected_sha256=expected_sha256,
        allow_unsigned_test=allow_unsigned_test,
    )
    reg = register(home, {'cua-driver': installed['binary']})
    reg['cua_driver_install'] = installed
    return reg

def install_ffmpeg(home):
    if sys.platform!='darwin' or os.uname().machine!='arm64':raise ValueError('optional_ffmpeg_installer_supports_arm64_only')
    check_dirs(home);dest=home/'tools/optional/ffmpeg'
    if dest.exists():raise ValueError('ffmpeg_destination_exists_preserved')
    if dest.parent.is_symlink():raise ValueError('tool_directory_symlink_refused')
    dest.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    info=dest.parent.stat()
    if info.st_uid!=os.getuid() or info.st_mode&0o077:raise ValueError('private_tool_directory_required')
    py=home/'runtime/bin/python3'
    if not os.access(py,os.X_OK):raise ValueError('mimi_runtime_required')
    env={'HOME':str(Path.home()),'PATH':SYSTEM,'PYTHONDONTWRITEBYTECODE':'1'}
    with tempfile.TemporaryDirectory(prefix='mimi-ffmpeg-',dir=home/'tools') as tmp:
        subprocess.run([str(py),'-m','pip','download','--only-binary=:all:','--no-deps','--dest',tmp,'imageio-ffmpeg==0.8.1'],env=env,check=True,stdout=subprocess.DEVNULL)
        wheels=list(Path(tmp).glob('imageio_ffmpeg-0.8.1-py3-none-macosx_12_0_arm64.whl'))
        if len(wheels)!=1 or checksum(wheels[0])!=FFMPEG_WHEEL_SHA256:raise ValueError('ffmpeg_wheel_digest_mismatch')
        stage=Path(tmp)/'payload'
        subprocess.run([str(py),'-m','pip','install','--no-deps','--target',str(stage),str(wheels[0])],env=env,check=True,stdout=subprocess.DEVNULL)
        binaries=list((stage/'imageio_ffmpeg/binaries').glob('ffmpeg-*'))
        if len(binaries)!=1:raise ValueError('ffmpeg_binary_missing')
        binary_name=binaries[0].name
        os.rename(stage,dest)
    return register(home,{'ffmpeg':str(dest/'imageio_ffmpeg/binaries'/binary_name)})

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--home',required=True);sub=p.add_subparsers(dest='op',required=True)
    c=sub.add_parser('configure');c.add_argument('--tool',action='append',default=[])
    sub.add_parser('discover');sub.add_parser('status');sub.add_parser('install-ffmpeg')
    cua=sub.add_parser('install-cua-driver');cua.add_argument('--archive',default=None);cua.add_argument('--expected-sha256',default=None);cua.add_argument('--allow-unsigned-test',action='store_true')
    a=p.parse_args()
    try:
        home=private_home(a.home)
        if a.op=='configure':
            pairs=[item.split('=',1) for item in a.tool]
            if not pairs or any(len(x)!=2 for x in pairs):raise ValueError('expected_tool_name_equals_absolute_path')
            result=register(home,dict(pairs))
        elif a.op=='discover':result=discover(home)
        elif a.op=='install-ffmpeg':result=install_ffmpeg(home)
        elif a.op=='install-cua-driver':result=install_cua_driver(home,archive=a.archive,expected_sha256=a.expected_sha256,allow_unsigned_test=a.allow_unsigned_test)
        else:result=status(home)
        print(json.dumps(result,ensure_ascii=False,indent=2));return 0
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as error:
        print('Mimi tools: '+str(error),file=sys.stderr);return 1
if __name__=='__main__':sys.exit(main())
