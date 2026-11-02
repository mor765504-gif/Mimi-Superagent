#!/usr/bin/env bash
# Production read-only deployment inventory. No model calls or state writes.
set -euo pipefail
set +x
df -h / /home/hermes/.hermes
df -i / /home/hermes/.hermes
systemctl show hermes-gateway-7944f2ae.service -p ActiveState -p SubState -p MainPID -p User -p WorkingDirectory -p UnitFileState
runuser -u hermes -- env -i HOME=/home/hermes USER=hermes LOGNAME=hermes \
 PATH=/home/hermes/.hermes/hermes-agent/venv/bin:/usr/bin:/bin HERMES_HOME=/home/hermes/.hermes PYTHONDONTWRITEBYTECODE=1 \
 /home/hermes/.hermes/hermes-agent/venv/bin/python -B - <<'PY'
import io,json,os,re,sqlite3,sys
from pathlib import Path
import httpx,yaml
from dotenv import dotenv_values
home=Path('/home/hermes/.hermes');source=home/'hermes-agent';sys.path.insert(0,str(source))
def emit(**data):print(json.dumps(data,ensure_ascii=False),flush=True)
def safe(value):return value if isinstance(value,(int,float,bool,type(None))) else str(value)[:120]
cfg=yaml.safe_load((home/'config.yaml').read_text()) or {}
from gateway.control_socket import query_gateway_control
status=query_gateway_control(home,'status') or {}
identity=query_gateway_control(home,'identify') or {}
emit(stage='native_live_control',socket_answered=bool(status),pid=status.get('answering_pid'),
     state=status.get('gateway_state'),active_agents=status.get('active_agents'),
     served_profiles=identity.get('served_profiles'),drain_marker_present=(home/'.drain_request.json').exists())
model=cfg.get('model') or {};deleg=cfg.get('delegation') or {}
emit(stage='configuration',python=sys.executable,home=str(home),source=str(source),
     parent_route={k:model.get(k) for k in ('default','provider','api_mode')},
     child_route={k:deleg.get(k) for k in ('model','provider','max_concurrent_children','toolsets','child_toolsets')},
     platform_toolsets=cfg.get('platform_toolsets'),enabled_plugins=(cfg.get('plugins') or {}).get('enabled'),
     managed_enabled=(cfg.get('mimi_orchestration') or {}).get('enabled',False))
key=None
for path in (source/'.env',home/'.env'):
    if path.is_file():
        selected=''.join(line for line in path.read_text().splitlines(True) if re.match(r'^\s*(?:export\s+)?API_SERVER_KEY\s*=',line))
        value=dotenv_values(stream=io.StringIO(selected),interpolate=False).get('API_SERVER_KEY')
        if value:key=value
api=(cfg.get('platforms') or {}).get('api_server') or {};extra=api.get('extra') or {}
port=api.get('port',extra.get('port',8642));host=api.get('host',extra.get('host','127.0.0.1'))
emit(stage='api_locator',host=host,port=port,key_present=bool(key),enabled=api.get('enabled'))
if key and host in ('127.0.0.1','localhost','::1'):
    try:
        url='http://'+('['+host+']' if ':' in host else host)+':'+str(port)+'/health/detailed'
        response=httpx.get(url,headers={'Authorization':'Bearer '+key},trust_env=False,timeout=5)
        body=response.json();queues=((body.get('readiness') or {}).get('checks') or {}).get('background_queues') or {}
        emit(stage='api_live_counts',http_status=response.status_code,pid=body.get('pid'),state=body.get('gateway_state'),
             active_agents=body.get('active_agents'),background={k:queues.get(k) for k in ('active_api_runs','process_completions','active_delegations')})
    except Exception as exc:emit(stage='api_read_failed',error_type=type(exc).__name__)
from gateway.status import get_process_start_time,start_time_fingerprints_match
pid=status.get('answering_pid')
for profile in [home]+sorted((home/'profiles').glob('*')):
    dbpath=profile/'state.db'
    if not dbpath.is_file():continue
    db=sqlite3.connect(dbpath.as_uri()+'?mode=ro',uri=True);db.execute('PRAGMA query_only=ON')
    tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    counts={};live=0;other=0
    if 'async_delegations' in tables:
        columns={r[1] for r in db.execute('PRAGMA table_info(async_delegations)')}
        if {'state','owner_pid','owner_started_at'}<=columns:
            for state,owner,started in db.execute("SELECT state,owner_pid,owner_started_at FROM async_delegations WHERE state IN ('running','stalling','finalizing','dispatched')"):
                if owner==pid and start_time_fingerprints_match(started,get_process_start_time(int(pid)) or 0):live+=1
                else:other+=1
    managed=0
    if 'mimi_orchestration_attempts' in tables:
        managed=sum(not json.loads(row[0]).get('quiet',False) for row in db.execute('SELECT data FROM mimi_orchestration_attempts'))
    emit(stage='durable_counts',profile='default' if profile==home else profile.name,current_pid_native_unfinished=live,
         other_owner_unfinished=other,managed_nonquiet=managed)
    db.close()
PY
