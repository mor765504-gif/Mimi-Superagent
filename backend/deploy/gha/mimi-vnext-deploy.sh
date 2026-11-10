#!/usr/bin/env bash
# Authorized production gateway plugin deployment; root owns Git/workflow dispatch.
set -euo pipefail
set +x
[[ $(id -u) == 0 && -f "${SRC_TGZ:-}" ]] || exit 1
export MIMI_DEPLOY_ARCHIVE="$SRC_TGZ" MIMI_DEPLOY_REV="${SRC_REV:-unknown}"
/home/hermes/.hermes/hermes-agent/venv/bin/python -B - <<'PY'
import hashlib,importlib.util,json,os,pwd,re,shlex,shutil,signal,stat,subprocess,sys,tarfile,tempfile,time
from pathlib import Path
from ruamel.yaml import YAML
UNIT='hermes-gateway-7944f2ae.service';HOME=Path('/home/hermes/.hermes');SOURCE=HOME/'hermes-agent'
PYTHON=SOURCE/'venv/bin/python';REV=os.environ['MIMI_DEPLOY_REV'];USER='hermes'
# Only remove this task's expendable source/payload copies, never DB/work/evidence.
if shutil.disk_usage(SOURCE).free<120*1024*1024:
    for old in ('mimi-vnext-ds.PEAnOp','mimi-vnext-ds.NvBZ6S'):
        for child in ('native','payload'):
            disposable=Path('/var/tmp')/old/child
            if disposable.is_dir() and not disposable.is_symlink():shutil.rmtree(disposable)
base=Path('/root/runcaihub-backups');base.mkdir(mode=0o700,parents=True,exist_ok=True)
backup=Path(tempfile.mkdtemp(prefix='mimi-vnext-'+time.strftime('%Y%m%dT%H%M%S')+'-',dir=base))
stage=Path(tempfile.mkdtemp(prefix='mimi-vnext-install-',dir='/var/tmp'));stage.chmod(0o755)
changed=[];installed={};mutated=False;stopped=False;own_drain=False;original_active=False
identity=pwd.getpwnam(USER)
def interrupted(*args):raise RuntimeError('DeploymentInterrupted')
signal.signal(signal.SIGTERM,interrupted);signal.signal(signal.SIGINT,interrupted)
def emit(stage_name,**data):print(json.dumps(dict(stage=stage_name,**data),ensure_ascii=False),flush=True)
def run(argv,**kw):return subprocess.run(argv,check=True,capture_output=True,text=True,**kw)
def system_value(prop):return run(['systemctl','show',UNIT,'-p',prop,'--value']).stdout.strip()
def native(code):
    env=['HOME=/home/hermes','USER=hermes','LOGNAME=hermes','HERMES_HOME='+str(HOME),'PYTHONDONTWRITEBYTECODE=1',
         'PATH='+str(PYTHON.parent)+':/usr/local/bin:/usr/bin:/bin']
    pre='import sys,logging;sys.path.insert(0,'+repr(str(SOURCE))+');logging.disable(logging.CRITICAL)\n'
    p=run(['runuser','-u',USER,'--','env','-i',*env,str(PYTHON),'-B','-'],input=pre+code,timeout=25)
    return json.loads(p.stdout.splitlines()[-1])
STATUS=r'''
import io,json,re,sqlite3,os
from pathlib import Path
from dotenv import dotenv_values
import httpx,yaml
from gateway.control_socket import query_gateway_control
from gateway.status import get_process_start_time,start_time_fingerprints_match
h=Path('/home/hermes/.hermes');cfg=yaml.safe_load((h/'config.yaml').read_text()) or {}
s=query_gateway_control(h,'status') or {};pid=s.get('answering_pid');key=None
for f in (h/'hermes-agent/.env',h/'.env'):
 if f.is_file():
  data=''.join(x for x in f.read_text().splitlines(True) if re.match(r'^\s*(?:export\s+)?API_SERVER_KEY\s*=',x))
  key=dotenv_values(stream=io.StringIO(data),interpolate=False).get('API_SERVER_KEY') or key
api=(cfg.get('platforms') or {}).get('api_server') or {};extra=api.get('extra') or {}
host=api.get('host',extra.get('host','127.0.0.1'));port=api.get('port',extra.get('port',8642))
assert key and host in ('127.0.0.1','localhost','::1'),'local authenticated health required'
u='http://'+('['+host+']' if ':' in host else host)+':'+str(port)+'/health/detailed'
r=httpx.get(u,headers={'Authorization':'Bearer '+key},trust_env=False,timeout=5);r.raise_for_status();body=r.json()
q=body['readiness']['checks']['background_queues'];live=0;managed=0;tools=set();unresolved=0
for home in [h]+sorted((h/'profiles').glob('*')):
 f=home/'state.db'
 if f.is_file():
  db=sqlite3.connect(f.as_uri()+'?mode=ro',uri=True);db.execute('PRAGMA query_only=ON')
  tables={x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
  if 'async_delegations' in tables:
   for state,owner,start in db.execute("SELECT state,owner_pid,owner_started_at FROM async_delegations WHERE state IN ('running','stalling','finalizing','dispatched')"):
    if owner==pid and start_time_fingerprints_match(start,get_process_start_time(int(pid)) or 0):live+=1
  if 'mimi_orchestration_attempts' in tables:
   managed+=sum(not json.loads(x[0]).get('quiet',False) for x in db.execute('SELECT data FROM mimi_orchestration_attempts'))
  db.close()
 checkpoint=home/'processes.json'
 if checkpoint.is_file():
  for item in json.loads(checkpoint.read_text()):
   toolpid=item.get('pid')
   if not toolpid:continue
   if item.get('pid_scope','host')!='host':unresolved+=1;continue
   actual=get_process_start_time(int(toolpid))
   if actual and (item.get('host_start_time') is None or start_time_fingerprints_match(item['host_start_time'],actual)):tools.add((toolpid,actual))
print(json.dumps({'pid':pid,'api_pid':body.get('pid'),'state':s.get('gateway_state'),'active_agents':body['active_agents'],
 'active_api_runs':q['active_api_runs'],'active_delegations':q['active_delegations'],'completion_queue':q['process_completions'],
 'current_pid_durable_unfinished':live,'managed_nonquiet':managed,'background_tool_live':len(tools),'background_tool_unresolved':unresolved}))
'''
def status():
    s=native(STATUS)
    if not s['pid'] or s['pid']!=s['api_pid']:raise RuntimeError('GatewayIdentityMismatch')
    return s
def quiet(s):return all(s[k]==0 for k in ('active_agents','active_api_runs','active_delegations','completion_queue','current_pid_durable_unfinished','managed_nonquiet','background_tool_live','background_tool_unresolved'))
def drain(on):
    code=('from gateway.drain_control import write_drain_request\nwrite_drain_request(principal='+repr('mimi-vnext-deploy:'+REV)+',suppress_notification=True)'
          if on else 'from gateway.drain_control import clear_drain_request\nclear_drain_request()')
    native(code+'\nimport json;print(json.dumps({"ok":True}))')
def await_quiet(seconds=180):
    end=time.monotonic()+seconds;stable=0
    while time.monotonic()<end:
        s=status();stable=stable+1 if s['state']=='draining' and quiet(s) else 0
        if stable>=2:return s
        time.sleep(1)
    emit('drain_not_quiet',**s);raise RuntimeError('ActiveWorkStillPresent')
def fingerprint(path):
    if path.is_symlink():return ('symlink',os.readlink(path))
    if path.is_file():return ('file',hashlib.sha256(path.read_bytes()).hexdigest())
    if path.is_dir():return ('directory',tuple((str(p.relative_to(path)),fingerprint(p)) for p in sorted(path.rglob('*')) if '__pycache__' not in p.parts and p.is_file()))
    return ('absent',)
def remember(path):
    index=len(changed);saved=backup/str(index);exists=path.exists() or path.is_symlink()
    if exists:run(['cp','-a','--',str(path),str(saved)])
    changed.append((path,saved,exists))
    (backup/'manifest.json').write_text(json.dumps([{'path':str(p),'backup':str(b),'existed':e} for p,b,e in changed],indent=2))
def restore():
    for path,saved,existed in reversed(changed):
        if path not in installed:continue
        if fingerprint(path) not in installed[path]:raise RuntimeError('ConcurrentChangeDuringRollback')
        if path.is_symlink() or path.is_file():path.unlink()
        elif path.is_dir():shutil.rmtree(path)
        if existed:run(['cp','-a','--',str(saved),str(path)])
def stop_service():
    global stopped
    s=await_quiet()
    native('from gateway.status import write_planned_stop_marker\nwrite_planned_stop_marker('+str(s['pid'])+')\nimport json;print(json.dumps({"ok":True}))')
    since=time.time();stopped=True;run(['systemctl','stop',UNIT],timeout=120)
    if system_value('MainPID')!='0':raise RuntimeError('GatewayDidNotStop')
    group=system_value('ControlGroup')
    members=Path('/sys/fs/cgroup')/group.lstrip('/')/'cgroup.procs' if group else None
    if members and members.is_file() and members.read_text().strip():raise RuntimeError('GatewayCgroupNotEmpty')
    marker=HOME/'.clean_shutdown'
    if not marker.exists() or marker.stat().st_mtime<since-1:raise RuntimeError('NativeCleanShutdownMissing')
    emit('gateway_stopped_cleanly',prior_pid=s['pid'])
try:
    if os.geteuid()!=0 or system_value('User')!=USER:raise RuntimeError('UnexpectedExecutionUser')
    original_active=system_value('ActiveState')=='active';enabled=system_value('UnitFileState')
    if not original_active:raise RuntimeError('ExpectedExistingActiveGateway')
    cwd=Path(system_value('WorkingDirectory')).resolve()
    if not cwd.is_dir() or cwd==Path('/'):raise RuntimeError('ManagedWorkingDirectoryInvalid')
    if (HOME/'.drain_request.json').exists():raise RuntimeError('ExistingDrainOwner')
    before=status();emit('preflight_live',unit=UNIT,enabled_state=enabled,managed_cwd=str(cwd),**before)
    # Preserve unit/path metadata privately; this deployment does not edit service units.
    (backup/'unit-state.json').write_text(json.dumps({k:system_value(k) for k in ('FragmentPath','DropInPaths','UnitFileState','ActiveState','WorkingDirectory')}))
    payload=stage/'payload';payload.mkdir()
    names=('schema','native','input','gateway');prefix='deploy/hermes/plugins/mimi_orchestration/'
    with tarfile.open(os.environ['MIMI_DEPLOY_ARCHIVE'],'r:gz') as archive:
        for member in archive:
            wanted=(member.name.startswith(prefix) and member.isfile() and '__pycache__' not in member.name and '/tests/' not in member.name) or member.name in ['deploy/hermes/patch_hermes_orchestration_'+n+'.py' for n in names] or member.name in ('deploy/gha/mimi-vnext-deploy-check.sh','deploy/gha/mimi-vnext-preflight.py')
            if not wanted:continue
            target=payload/member.name
            if member.issym() or member.islnk() or not target.resolve().is_relative_to(payload.resolve()):raise RuntimeError('UnsafePayload')
            target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(archive.extractfile(member).read());target.chmod(0o644)
    package=payload/prefix;patches=[];relative=set()
    for name in names:
        f=payload/('deploy/hermes/patch_hermes_orchestration_'+name+'.py')
        spec=importlib.util.spec_from_file_location('deployment_patch_'+name,f);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
        patches.append((name,mod));relative.update(getattr(mod,'CHANGES',getattr(mod,'EDITS',{})))
    relative.add('hermes_state_schema.py');preview=stage/'native-preview';source_before={}
    for rel in relative:
        f=SOURCE/rel
        if not f.is_file() or f.is_symlink():raise RuntimeError('UnexpectedNativeSourceFile')
        source_before[rel]=fingerprint(f)
        target=preview/rel;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(f,target)
    for name,mod in patches:(mod.patch if name=='native' else mod.apply_patch)(preview)
    emit('all_native_patch_preflights_pass',source_files=len(relative),archive_revision=REV)
    # Execute the staged child path before drain/stop or replacement of live files.
    preflight=payload/'deploy/gha/mimi-vnext-preflight.py'
    if not preflight.is_file():raise RuntimeError('StagedPluginPreflightMissing')
    spec=importlib.util.spec_from_file_location('deployment_preflight',preflight)
    checker=importlib.util.module_from_spec(spec);spec.loader.exec_module(checker)
    report=checker.run_staged_preflight(payload,python=PYTHON,stage=stage,user=USER)
    emit('staged_plugin_runtime_checked',report=report)
    config=HOME/'config.yaml';remember(config)
    yaml=YAML();yaml.preserve_quotes=True;cfg=yaml.load(config.read_text());old_routes=json.dumps({'model':cfg.get('model'),'delegation':cfg.get('delegation')},sort_keys=True)
    cap=(cfg.get('delegation') or {}).get('max_concurrent_children')
    if type(cap)is not int or cap<1:raise RuntimeError('ExplicitProductionCapacityMissing')
    plugins=cfg.setdefault('plugins',{});enabled_plugins=plugins.setdefault('enabled',[])
    if not isinstance(enabled_plugins,list):raise RuntimeError('PluginAllowlistShape')
    if 'mimi_orchestration' not in enabled_plugins:enabled_plugins.append('mimi_orchestration')
    toolsets=cfg.setdefault('platform_toolsets',{});surfaces=[]
    defaults=native('from hermes_cli.tools_config import _platform_default_toolset\nimport json\nprint(json.dumps({k:_platform_default_toolset(k) for k in '+repr(list((cfg.get('platforms') or {}).keys()))+'}))')
    for platform,settings in (cfg.get('platforms') or {}).items():
        if not isinstance(settings,dict) or settings.get('enabled') is not True:continue
        current=toolsets.setdefault(platform,[defaults[platform]])
        if not isinstance(current,list):raise RuntimeError('PlatformToolAllowlistShape')
        if 'mimi_orchestration' not in current:current.append('mimi_orchestration')
        surfaces.append(platform)
    runtime=cfg.setdefault('mimi_orchestration',{});runtime.update(enabled=True,accepting=True)
    runtime.setdefault('execution_profiles',{}).setdefault('inherit',{'source_profile':'default'})
    runtime.setdefault('environments',{}).setdefault('workspace',{'cwd':str(cwd)})
    runtime.setdefault('resource_capacities',{}).setdefault('native-slots',cap)
    if runtime['resource_capacities']['native-slots']!=cap or runtime['environments']['workspace']['cwd']!=str(cwd):raise RuntimeError('ExistingManagedBindingDiffers')
    if json.dumps({'model':cfg.get('model'),'delegation':cfg.get('delegation')},sort_keys=True)!=old_routes:raise RuntimeError('RouteMutationForbidden')
    staged_config=stage/'config.yaml';run(['cp','-a',str(config),str(staged_config)])
    with staged_config.open('w') as out:yaml.dump(cfg,out)
    plugin_path=HOME/'plugins/mimi_orchestration'
    if plugin_path.is_symlink():raise RuntimeError('UnexpectedPluginSymlink')
    plugin_before=fingerprint(plugin_path);remember(plugin_path)
    site=native('import sysconfig,json;print(json.dumps(sysconfig.get_paths()["purelib"]))')
    pathfile=Path(site)/'mimi_orchestration.pth'
    if pathfile.is_symlink():raise RuntimeError('UnexpectedImportPathSymlink')
    path_before=fingerprint(pathfile);remember(pathfile)
    for rel in sorted(relative):remember(SOURCE/rel)
    # Only the explicitly authorized old test source copies may be removed for space.
    if shutil.disk_usage(SOURCE).free<120*1024*1024:
        for name in ('mimi-vnext-ds.PEAnOp','mimi-vnext-ds.NvBZ6S'):
            for child in ('native','payload'):
                p=Path('/var/tmp')/name/child
                if p.is_dir() and not p.is_symlink():shutil.rmtree(p)
        emit('scoped_test_copies_cleanup',remaining_free_bytes=shutil.disk_usage(SOURCE).free)
    drain(True);own_drain=True;stop_service()
    if fingerprint(plugin_path)!=plugin_before or fingerprint(pathfile)!=path_before:raise RuntimeError('PluginPathChangedSinceBackup')
    if any(fingerprint(SOURCE/rel)!=source_before[rel] for rel in relative):raise RuntimeError('NativeSourceChangedSincePreview')
    if config.read_bytes()!=(backup/'0').read_bytes():raise RuntimeError('ConfigChangedSinceBackup')
    mutated=True
    plugin_path.parent.mkdir(exist_ok=True)
    package_temp=plugin_path.with_name('.mimi_orchestration-new-'+str(os.getpid()))
    package_old=plugin_path.with_name('.mimi_orchestration-old-'+str(os.getpid()))
    if package_temp.exists() or package_old.exists():raise RuntimeError('PluginTemporaryPathOccupied')
    shutil.copytree(package,package_temp)
    for f in [package_temp,*package_temp.rglob('*')]:os.chown(f,identity.pw_uid,identity.pw_gid);f.chmod(0o755 if f.is_dir() else 0o644)
    installed[plugin_path]=(plugin_before,fingerprint(package_temp),('absent',))
    if plugin_path.exists():os.replace(plugin_path,package_old)
    os.replace(package_temp,plugin_path)
    path_text=str(plugin_path.parent)+'\n'
    path_temp=pathfile.with_name(pathfile.name+'.mimi-new-'+str(os.getpid()))
    if path_temp.exists():raise RuntimeError('ImportTemporaryPathOccupied')
    path_temp.write_text(path_text);path_temp.chmod(0o644)
    installed[pathfile]=(path_before,fingerprint(path_temp))
    os.replace(path_temp,pathfile)
    for rel in sorted(relative):
        f=SOURCE/rel
        if fingerprint(f)!=source_before[rel]:raise RuntimeError('NativeSourceChangedBeforeReplace')
        installed[f]=(source_before[rel],fingerprint(preview/rel))
        temp=f.with_name(f.name+'.mimi-new');run(['cp','-a',str(f),str(temp)]);temp.write_bytes((preview/rel).read_bytes());os.replace(temp,f)
    if config.read_bytes()!=(backup/'0').read_bytes():raise RuntimeError('ConfigChangedSinceBackup')
    config_temp=config.with_name(config.name+'.mimi-new')
    if config_temp.exists():raise RuntimeError('ConfigTemporaryPathOccupied')
    run(['cp','-a',str(staged_config),str(config_temp)])
    installed[config]=(fingerprint(backup/'0'),fingerprint(staged_config))
    os.replace(config_temp,config)
    native('import mimi_orchestration,json;print(json.dumps({"importable":True}))')
    run(['systemctl','start',UNIT],timeout=90);stopped=False
    deadline=time.monotonic()+60
    while True:
        try:after=status();break
        except Exception:
            if time.monotonic()>=deadline:raise RuntimeError('GatewayPostStartHealthUnavailable')
            time.sleep(1)
    if system_value('ActiveState')!='active' or system_value('UnitFileState')!=enabled:raise RuntimeError('ServiceStateChanged')
    visibility=native('from hermes_cli.plugins import get_plugin_manager\nfrom hermes_cli.config import load_config_readonly\nfrom hermes_cli.tools_config import _get_platform_tools\nfrom tools.registry import registry\nimport json\nget_plugin_manager().discover_and_load()\nc=load_config_readonly()\nprint(json.dumps({"enabled":c["mimi_orchestration"]["enabled"],"platform_visible":{k:"mimi_orchestration" in _get_platform_tools(c,k) for k in '+repr(surfaces)+'},"registered":{k:registry.get_entry(k) is not None for k in ["mimi_submit_plan","mimi_amend_task","mimi_append_context","mimi_stop_task","mimi_resume_task","mimi_status"]}}))')
    if not visibility['enabled'] or not all(visibility['platform_visible'].values()) or not all(visibility['registered'].values()):raise RuntimeError('PluginNotVisible')
    emit('production_installed',unit=UNIT,pid=after['pid'],capacity=cap,backup=str(backup),visibility=visibility,
         source_digest=hashlib.sha256(b''.join((SOURCE/r).read_bytes() for r in sorted(relative))).hexdigest(),models_unchanged=True)
    check=payload/'deploy/gha/mimi-vnext-deploy-check.sh'
    if not check.is_file():raise RuntimeError('DeployedModuleCanaryMissing')
    # The API path has no TurnRunner binding; use the expressly allowed installed-module scope.
    subprocess.run(['bash',str(check)],check=True,timeout=360)
    if package_old.exists():shutil.rmtree(package_old)
    final_active=system_value('ActiveState')=='active';final_pid=system_value('MainPID')
    if not final_active:raise RuntimeError('ServiceStoppedBeforeIntakeRelease')
    drain(False);own_drain=False
    emit('deployment_complete',active=final_active,pid=final_pid,
         schema_rollback=False,production_api_intake='UNVERIFIED',installed_native_scope_canary='PASS')
except BaseException as exc:
    emit('deployment_failed',error_type=type(exc).__name__,condition=str(exc) if type(exc)is RuntimeError else None,backup=str(backup))
    try:
        if mutated:
            current_pid=int(system_value('MainPID') or 0)
            if current_pid:
                try:stop_service()
                except Exception:
                    state=native('from pathlib import Path\nfrom gateway.control_socket import query_gateway_control\nimport json\nprint(json.dumps(query_gateway_control(Path("/home/hermes/.hermes"),"status") or {}))')
                    if state.get('answering_pid')!=current_pid or state.get('gateway_state') not in ('starting','startup') or state.get('active_agents')!=0:raise
                    run(['systemctl','stop',UNIT],timeout=120)
            else:run(['systemctl','stop',UNIT],timeout=120)
            if system_value('MainPID')!='0':raise RuntimeError('RollbackProcessStillPresent')
            restore()
            if original_active:run(['systemctl','start',UNIT],timeout=90)
            emit('rollback_files_restored',database_tables_and_records_preserved=True)
        elif original_active and system_value('ActiveState')!='active':run(['systemctl','start',UNIT],timeout=90)
        if own_drain:drain(False);own_drain=False
    except BaseException as rollback_error:emit('rollback_incomplete',error_type=type(rollback_error).__name__,backup=str(backup))
    raise SystemExit(1)
PY
