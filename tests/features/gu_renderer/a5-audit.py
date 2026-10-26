"""Scoped read-only evidence audit; no full-tree inventory or live-provider claim."""
from pathlib import Path
import difflib,hashlib,json,socket,sqlite3
ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'tests/features/gu_renderer/evidence/attempt5'
def read(p):return json.loads(p.read_text())
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def check(ok,label):
    assert ok,label
    checks.append({'name':label,'status':'PASS'})
checks=[]
check(not (Path.home()/'.control-plane/failover/STOP_REQUESTED').exists(),'STOP_REQUESTED absent')
candidate=read(OUT/'candidate.json');work=Path(candidate['candidate']);native=OUT/'native-green'
b=read(native/'browser-report.json');c=read(native/'command.json');n=read(native/'native-observation.json')
check(c['host_exit']==0 and c['browser_exit']==0 and b['status']=='PASS','unchanged native runner/browser exits 0')
check(len(b['checks'])==15 and all(x['status']=='PASS' for x in b['checks']),'all original 15 browser assertions pass')
rows=b['u01ReloadOwnership']['rows'];check(len(rows)==1 and rows[0]['role']=='user' and rows[0]['who']=='mimi' and rows[0]['record'] is False,'actual cold user/who:mimi has no GenUI record')
prefix='U09 a6 synthetic attachment history check. Do not call tools.'
check(b['u01ReloadText']==b['u01SendText']==prefix,'exact send/reload human prefix, no internal JSON dump')
check(len(b['historyDOM']['buttons'])==2 and b['imageControl']['dom']['width']==2 and b['textControl']['sha256']==c['fixture_sha256']['synthetic.txt'],'two original attachment buttons decode/download exact bytes')
check(b['nativeHistory']['data']==b['reloadHistory']['data']==n['history']['data'],'native API content and identities unchanged through send/reload/shutdown')
state=Path(c['state_parent'])/'state'
db=sqlite3.connect((state/'native-sessions.db').as_uri()+'?mode=ro&immutable=1',uri=True);db.row_factory=sqlite3.Row
stored=[dict(x) for x in db.execute('SELECT id,session_id,role,content FROM messages ORDER BY id')];db.close()
check(stored==[{k:x[k] for k in ['id','session_id','role','content']} for x in n['history']['data']],'read-only native DB exactly matches API user/assistant stored content')
check(rows[0]['content']==stored[0]['content'] and '```mimi-materials\n' in stored[0]['content'],'user presentation preserves full native envelope/content')
db=sqlite3.connect((state/'core.db').as_uri()+'?mode=ro&immutable=1',uri=True);db.row_factory=sqlite3.Row
core=[dict(x) for x in db.execute('SELECT session_id,message_id,run_id,record_json FROM ui26_gu_messages')];db.close()
check(len(core)==1 and core[0]['message_id']==str(stored[1]['id']),'Core owns exactly actual assistant GenUI record, no native user record')
r=json.loads(core[0]['record_json'])
check(r['native_identity']=='verified' and r['terminal']=='completed' and r['blocks'][0]['valid'] and r['blocks'][0]['actions_enabled'],'actual assistant canonical Core block valid/complete/actions enabled')
check(n['model_calls']==1 and n['source_transport_calls']==0 and len(n['agents'])==1 and n['agents'][0]['native_AIAgent'] and n['agents'][0]['tools']==0,'one native AIAgent + loopback fake model call; zero tools/source transport')
check(b['exceptions']==[],'no uncaught browser exceptions')
for name,expected in b['served'].items():check(sha(work/name)==expected,'HTTP body hash matches candidate: '+name)
for name,item in candidate['overlay'].items():
 check(sha(ROOT/name)==sha(work/name)==item['after'],'single U13 overlay remains exact')
 check(sha(Path(candidate['source'])/name)==item['before'],'frozen U13 baseline retained')
for p,h in candidate['readonly_test_inputs'].items():check(sha(Path(p))==h,'read-only existing test input retained: '+str(Path(p).name))
# Immutable candidate + actual file-serving implementation + GET log records bind
# U13 to the supplied file; the original browser did not hash its HTTP response.
server=work/'server/app.py';loaded=read(native/'runtime-sources.json')
check(sha(server)==loaded['ui/server/app.py'],'loaded actual static server source matches frozen file server')
check('self.send_bytes(200, path.read_bytes()' in server.read_text(),'normal static serving reads exact candidate bytes')
check('GET /web/features/gu_renderer/feature.js HTTP/1.1" 200' in (native/'host.log').read_text(),'actual cold boot and reload fetched U13 leaf (HTTP 200)')
for port in [18265,18266,18391]:
 with socket.socket() as s:check(s.connect_ex(('127.0.0.1',port))!=0,'owned port closed: '+str(port))
leaf='web/features/gu_renderer/feature.js';before=(OUT/'feature.before.js').read_text();after=(ROOT/leaf).read_text()
patch=''.join(difflib.unified_diff(before.splitlines(True),after.splitlines(True),fromfile='a/'+leaf,tofile='b/'+leaf))
(OUT/'u13-product.patch').write_text(patch)
old=ROOT.parent/'U01/tests/features/target_role/evidence/material-presentation/final-v2/browser-report.json'
check(read(old)['status']=='FAIL','original U01 final-v2 reload FAIL retained')
result={'status':'PASS','checks':checks,'candidate':candidate['kind'],
 'product_sha256':candidate['overlay'][leaf], 'patch_sha256':sha(OUT/'u13-product.patch'),
 'state_retained':str(state),'native_stored_content_sha256':{str(x['id']):hashlib.sha256(x['content'].encode()).hexdigest() for x in stored},
 'core_assistant':{'session_id':r['session_id'],'message_id':r['message_id'],'run_id':r['run_id'],'native_identity':r['native_identity'],'state':r['blocks'][0]['state'],'revision':r['blocks'][0]['state_revision']},
 'u13_served_evidence':'Actual HTTP 200 + loaded exact path.read_bytes static server + immutable candidate SHA256; original browser did not separately hash U13 HTTP response body',
 'positive_browser_evidence':'native-green/reload.png visually checked: actual native assistant Slider, Continue Button and App restored',
 'model_HTTP_body':'NOT_RUN; inherited host records call count only; no claim of captured exact model prompt',
 'joint_LunaHigh_review':'NOT_RUN; C0 subsequent U01/U09/U13/I0 review',
 'global_RC':'NOT_CLAIMED','production_or_external_source':'NOT_RUN'}
(OUT/'audit.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps({'status':'PASS','checks':len(checks),'audit':str(OUT/'audit.json')}))
