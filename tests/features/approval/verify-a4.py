"""U11 bounded Session/native UI verification. Local sockets/CDP only; no Git."""
import hashlib,json,os,platform,subprocess,sys,time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3];OUT=ROOT/'tests/features/approval'
STOP=Path.home()/'.control-plane/failover/STOP_REQUESTED'
if STOP.exists():raise SystemExit('STOP_REQUESTED exists; no new verification started')
if sys.version_info[:2]!=(3,11):raise SystemExit('Use python3.11 and the offline .local/a4-deps aiohttp runtime')
index=1
while (OUT/('verification-a4'+('' if index==1 else '-run'+str(index))+'.json')).exists():index+=1
suffix='' if index==1 else '-run'+str(index)
browser_suffix='-verify'+str(index)
checks=[
 ('native_session',[sys.executable,'-m','unittest','discover','-s','.local/backend/tests/ui26/approval','-p','test_native_session.py','-v'],'actual Session SSE/worker/queue/stop/approval + real Core/file + six patch orders'),
 ('native_terminal_compatibility',[sys.executable,'-m','unittest','discover','-s','.local/backend/tests/ui26/approval','-p','test_native_call_path.py','-v'],'existing a3 concrete terminal/native assertions, not an arbitrary tool matrix'),
 ('frontend',['node','--test','tests/features/approval/approval.test.mjs'],'existing frontend assertions'),
 ('mounted_browser',['node','tests/features/approval/browser-a4.mjs'],'actual U01 normalmode + native Session method source + Core + CDP; fake external conversation and explicit ancillary leaves')]
paths=[ROOT/'web/features/approval/feature.js',ROOT/'.local/backend/deploy/hermes/patch_hermes_approval.py',
 ROOT/'.local/backend/tests/ui26/approval/test_native_session.py',ROOT/'.local/backend/tests/ui26/approval/test_native_call_path.py',
 ROOT/'tests/features/approval/session_browser_a4.js',ROOT/'tests/features/approval/session_app_a4.py',ROOT/'tests/features/approval/browser-a4.mjs',
 ROOT.parent/'sources/hermes-api_server.py',ROOT.parent/'sources/hermes-api_server_runs.py',ROOT.parent/'sources/hermes-agent-tool_executor.py',
 ROOT.parent/'sources/hermes-tools-approval_gateway_wait.py',ROOT/'.local/native-source/tools-terminal_tool.py',
 ROOT.parent/'U01/.local/backend/deploy/hermes/ui26_message_identity.py',ROOT.parent/'U05/.local/backend/deploy/hermes/patch_hermes_memory_prompt.py',
 ROOT.parent/'U01/web/features/target_role/feature.js',*[ROOT.parent/'U01/web/shared/chat'/name for name in ('send.js','session.js','stream.js')]]
def digests():return {str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
before=digests()
def run(check):
 name,command,level=check
 path=OUT/('a4-'+name+suffix+'.txt')
 if STOP.exists():return dict(stage=name,status='NOT_RUN',reason='STOP_REQUESTED')
 with path.open('w') as log:
  r=subprocess.run(command,cwd=ROOT,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1','A4_LOG_SUFFIX':browser_suffix})
 result=dict(stage=name,status='PASS' if r.returncode==0 else 'FAIL',command=command,cwd=str(ROOT),exit_status=r.returncode,evidence_level=level,output=str(path.relative_to(ROOT)))
 print(json.dumps(result),flush=True);return result
with ThreadPoolExecutor(max_workers=4) as pool:results=list(pool.map(run,checks))
after=digests()
manifest=dict(python=sys.version,executable=sys.executable,platform=platform.platform(),
 fixed_inputs={'lab':'bdbe31aa51aa6e85c21fa7a623e6ee061118d5a3','backend':'4e9f90bcbc68c2ef3c8fcbf00a5318547e63ce91','native':'c07501ec411b5364e5b12b7258c25a6a4c758545','origin':'C0 supplied; no Git revalidation or new commit; tested working content hashes below'},
 source_sha256=before,source_unchanged_during_checks=before==after,results=results,browser_artifact='tests/features/approval/a4-browser'+browser_suffix+'.json',stop_requested=STOP.exists(),
 independent_luna='NOT_RUN: original worker does not recursively dispatch; C0 must schedule subsequent gpt-6-luna high against collected exact new heads',final_candidate='NOT_RUN: I0/C0 integration and cross-machine responsibility')
(OUT/('verification-a4'+suffix+'.json')).write_text(json.dumps(manifest,indent=2)+'\n')
raise SystemExit(0 if before==after and not STOP.exists() and all(r['status']=='PASS' for r in results) else 1)
