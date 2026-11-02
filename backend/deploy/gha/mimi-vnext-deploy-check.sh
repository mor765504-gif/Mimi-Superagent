#!/usr/bin/env bash
# Post-install real DS A->C using actual installed modules in a dedicated scope.
# Does not claim the live API bypasses its separate TurnRunner/trust boundary.
set -euo pipefail
set +x
[[ $(id -u) == 0 ]] || exit 1
STAGE=$(mktemp -d /var/tmp/mimi-vnext-installed-canary.XXXXXX)
chmod 0700 "$STAGE"; chown hermes:hermes "$STAGE"
runuser -u hermes -- env -i HOME=/home/hermes USER=hermes LOGNAME=hermes \
 PATH=/home/hermes/.hermes/hermes-agent/venv/bin:/usr/local/bin:/usr/bin:/bin \
 PYTHONDONTWRITEBYTECODE=1 timeout --signal=TERM --kill-after=15 340 \
 /home/hermes/.hermes/hermes-agent/venv/bin/python -B - "$STAGE" <<'PY'
import importlib.util,io,json,os,re,secrets,shutil,socket,subprocess,sys
from pathlib import Path
from urllib.parse import urlsplit
import yaml
from dotenv import dotenv_values
stage=Path(sys.argv[1]); production=Path('/home/hermes/.hermes'); source=production/'hermes-agent'
root=production; native=source; home=stage/'home'; work=stage/'work'; os_home=stage/'os-home'
for p in (home,work,os_home,stage/'locks',home/'plugins'):p.mkdir(mode=0o700,parents=True,exist_ok=True)
def emit(**data):print(json.dumps(data,ensure_ascii=False),flush=True)
try:
    original=yaml.safe_load((production/'config.yaml').read_text()) or {}
    model=original.get('model',{}); delegation=original.get('delegation',{})
    if not isinstance(model,dict) or 'deepseek' not in str(model.get('default','')).lower():
        raise RuntimeError('CurrentMainIsNotDS')
    if 'deepseek' not in str(delegation.get('model','')).lower():raise RuntimeError('CurrentDelegationIsNotDS')
    provider=model.get('provider'); entry=(original.get('providers') or {}).get(provider,{})
    if not isinstance(entry,dict) or not entry.get('base_url'):raise RuntimeError('NamedDSProviderMissing')
    key_name=entry.get('key_env') or entry.get('api_key_env') or 'DEEPSEEK_API_KEY'
    allowed={key_name,'DEEPSEEK_API_KEY','OPENROUTER_API_KEY','HTTPS_PROXY','HTTP_PROXY','ALL_PROXY','NO_PROXY',
             'https_proxy','http_proxy','all_proxy','no_proxy'}
    borrowed={}
    for path in (source/'.env',production/'.env'):
        if not path.is_file():continue
        selected=[]
        for line in path.read_text().splitlines(True):
            match=re.match(r'^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=',line)
            if match and match.group(1) in allowed:selected.append(line)
        borrowed.update({k:v for k,v in dotenv_values(stream=io.StringIO(''.join(selected)),interpolate=False).items() if isinstance(v,str)})
    parent_key=borrowed.get(key_name) or entry.get('api_key')
    if not parent_key:raise RuntimeError('ExistingDSCredentialUnavailable')
    if delegation.get('provider')=='openrouter' and not borrowed.get('OPENROUTER_API_KEY'):
        raise RuntimeError('ExistingChildCredentialUnavailable')
    endpoint=urlsplit(entry['base_url'])
    if endpoint.username or endpoint.password:raise RuntimeError('CredentialBearingEndpointUnsupported')
    p=subprocess.run(['git','-C',str(source),'rev-parse','HEAD'],capture_output=True,text=True)
    head=p.stdout.strip() if p.returncode==0 and re.fullmatch('[0-9a-f]{40,64}',p.stdout.strip()) else 'UNKNOWN'
    plugin=production/'plugins/mimi_orchestration'
    if not (plugin/'live_prototype.py').is_file():raise RuntimeError('InstalledCanaryEntryMissing')
    (home/'plugins/mimi_orchestration').symlink_to(plugin,target_is_directory=True)
    public_provider={k:v for k,v in entry.items() if k in ('name','base_url','api_mode','transport','default_model')}
    public_provider['api_key_env']='MIMI_LIVE_PARENT_KEY'
    child={k:v for k,v in delegation.items() if k in ('provider','model','reasoning_effort','max_iterations','api_mode','base_url')}
    capacity=delegation.get('max_concurrent_children')
    if type(capacity) is not int or capacity<1:raise RuntimeError('ProductionCapacityMissing')
    child.update(max_concurrent_children=capacity,toolsets=[],child_timeout_seconds=180)
    if child.get('base_url') and (urlsplit(child['base_url']).username or urlsplit(child['base_url']).password):
        raise RuntimeError('CredentialBearingChildEndpointUnsupported')
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    config={'model':{k:v for k,v in model.items() if k in ('default','provider','api_mode','base_url','reasoning_effort')},
            'providers':{provider:public_provider},'delegation':child,
            'plugins':{'enabled':['mimi_orchestration']},
            'platforms':{'api_server':{'enabled':True,'host':'127.0.0.1','port':port}},
            'platform_toolsets':{'api_server':['mimi_orchestration']},
            'gateway':{'multiplex_profiles':False,'auto_multiplex_migration':False,'allow_all_users':False,
                       'write_sessions_json':False,'startup_watchdog':False},
            'terminal':{'backend':'local','cwd':str(work),'timeout':450},
            'display':{'streaming':False,'tool_progress':'off','thinking_progress':False},
            'mimi_orchestration':{'enabled':True,'execution_profiles':{'inherit':{'source_profile':'default'}},
                'environments':{'workspace':{'cwd':str(work)}},'resource_capacities':{'live-slots':capacity}}}
    (home/'config.yaml').write_text(yaml.safe_dump(config,sort_keys=False));(home/'config.yaml').chmod(0o600)
    original_path=os.environ['PATH'];os.environ.clear()
    os.environ.update(HOME=str(os_home),USER='hermes',LOGNAME='hermes',PATH=original_path,HERMES_HOME=str(home),
        HERMES_GATEWAY_LOCK_DIR=str(stage/'locks'),PYTHONDONTWRITEBYTECODE='1',PYTHONNOUSERSITE='1',
        CODEX_HOME=str(stage/'no-codex'),TERMINAL_CWD=str(work),GATEWAY_ALLOWED_USERS='mimi-live-driver',
        API_SERVER_KEY=secrets.token_hex(32),MIMI_LIVE_PARENT_KEY=parent_key)
    os.environ.update(borrowed)
    sys.path[:0]=[str(production/'plugins'),str(native)]
    # Keep native dotenv parsing, but never let installed SOURCE/.env import bot
    # credentials into this independent canary. No model/client/response is mocked.
    from hermes_cli import env_loader
    native_load=env_loader.load_hermes_dotenv
    def isolated_load(**kwargs):
        kwargs.update(hermes_home=home,project_env=home/'.env',load_external_secrets=False)
        return native_load(**kwargs)
    env_loader.load_hermes_dotenv=isolated_load
    os.chdir(work)
    emit(stage='isolated_config_ready',source_head=head,parent_provider=provider,parent_model=model['default'],
         child_provider=child.get('provider'),child_model=child.get('model'),isolated_capacity=capacity,installed_source=True,native_env_loader_redirected=True,
         production_capacity=delegation.get('max_concurrent_children'),secrets_copied_to_disk=False)
    from mimi_orchestration.live_prototype import main
    sys.argv=['live_prototype','--workdir',str(work),'--max-seconds','300','--source-head',head,'--mode','minimal']
    main()
except SystemExit:raise
except BaseException as exc:
    emit(stage='bootstrap_failed',error_type=type(exc).__name__,
         condition=str(exc) if type(exc) is RuntimeError and re.fullmatch('[A-Za-z0-9_]+',str(exc)) else None)
    raise SystemExit(1)
PY
