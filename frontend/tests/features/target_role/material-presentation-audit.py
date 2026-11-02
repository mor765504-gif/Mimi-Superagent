"""Bounded evidence/scope audit; does not convert the reload FAIL to PASS."""
from pathlib import Path
import difflib,hashlib,json,re,runpy,socket,subprocess
ROOT=Path(__file__).resolve().parents[3]
BASE=ROOT/'tests/features/target_role/evidence/material-presentation'
SOURCE=ROOT/'.local/rc-a14-u09a7'
CANDIDATE=ROOT/'.local/u01-material-final-v2'
LEAVES=['web/features/target_role/feature.js','web/features/target_role/material-presentation.js']
sha=lambda data:hashlib.sha256(data).hexdigest()
if (Path.home()/'.control-plane/failover/STOP_REQUESTED').exists():raise RuntimeError('STOP_REQUESTED')
tree=runpy.run_path(str(ROOT/'tests/features/target_role/material-presentation-prepare.py'))['tree']
manifest=json.loads((BASE/'candidate-final-v2.json').read_text())
assert tree(SOURCE)==manifest['input_files'],'frozen input changed'
assert tree(CANDIDATE)==manifest['working_files'],'working candidate changed'
for leaf in LEAVES:assert (ROOT/leaf).read_bytes()==(CANDIDATE/leaf).read_bytes()
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()=='2c34c86b2aab81b7f75ff54fbabf2b443be63514'
assert subprocess.check_output(['git','-C','.local/backend','rev-parse','HEAD'],cwd=ROOT,text=True).strip()=='679dad33c6dbf9c481f721aef30203584ab2e34f'
assert subprocess.check_output(['git','show','HEAD:'+LEAVES[0]],cwd=ROOT)==(SOURCE/LEAVES[0]).read_bytes()
original=(ROOT.parent/'U09/tests/features/attachments/a7_browser.mjs').read_text()
ours=(ROOT/'tests/features/target_role/material-presentation-browser.mjs').read_text()
original_checks=re.findall(r"check\('([^']+)',",original)
assert len(original_checks)==13
for line in original.splitlines():
    if "check('" in line:assert line in ours,'inherited check modified'
report=json.loads((BASE/'final-v2/browser-report.json').read_text())
checks={c['name']:c for c in report['checks']}
assert all(checks[name]['status']=='PASS' for name in original_checks)
assert checks['U01 normal native send displays exact human prefix with original chips and no envelope']['status']=='PASS'
assert checks['U01 normal reload displays exact human prefix and retains native full envelope']['status']=='FAIL'
for path,digest in report['served'].items():assert sha((CANDIDATE/path).read_bytes())==digest,path
native=json.loads((BASE/'final-v2/native-observation.json').read_text())
user=next(m for m in native['history']['data'] if m['role']=='user')
assert user['content']==next(m for m in report['nativeHistory']['data'] if m['role']=='user')['content']
assert native['model_calls']==1 and len(native['agents'])==1 and native['agents'][0]['native_AIAgent']
assert native['agents'][0]['tools']==0 and native['source_transport_calls']==0
assert len(native['all_message_rows'])==2
owner=report['u01ReloadOwnership']['rows'][0]
assert owner['role']=='user' and owner['record'] and owner['recordText']==user['content']
for port in [18265,18266,18391]:
    with socket.socket() as s:assert s.connect_ex(('127.0.0.1',port))!=0,'owned port still open'
patch=''
for leaf in LEAVES:
    before=(SOURCE/leaf).read_text().splitlines(keepends=True) if (SOURCE/leaf).exists() else []
    after=(ROOT/leaf).read_text().splitlines(keepends=True)
    patch+=''.join(difflib.unified_diff(before,after,fromfile='a/'+leaf if before else '/dev/null',tofile='b/'+leaf))
(BASE/'u01-product.patch').write_text(patch)
files={str(p.relative_to(ROOT)):sha(p.read_bytes()) for p in sorted((ROOT/'tests/features/target_role').glob('material*')) if p.is_file()}
for relative in ['tests/features/attachments/a7_run.py','tests/features/attachments/a7_browser.mjs','tests/features/attachments/a6_host.py','tests/features/attachments/a7_projection.test.mjs']:
    files['readonly U09/'+relative]=sha((ROOT.parent/'U09'/relative).read_bytes())
canonical=lambda data:sha(json.dumps(data,sort_keys=True,separators=(',',':')).encode())
result={'scope_audit':'PASS','required_normal_reload_presentation':'FAIL','independent_review':'NOT_RUN',
    'inherited_a7_checks':{'PASS':13,'FAIL':0},'added_browser_checks':{'PASS':1,'FAIL':1},
    'native_history_exact_envelope':'PASS','model_turns':native['model_calls'],
    'direct_model_http_prompt_observation':'NOT_RUN; inherited read-only host retains count, not request bodies',
    'input_inventory_sha256':canonical(manifest['input_files']),
    'working_inventory_sha256':canonical(manifest['working_files']),
    'product_patch_sha256':sha(patch.encode()),'harness_sha256':files,
    'u13_handoff':{'path':'web/features/gu_renderer/feature.js','lines':[91,92],
      'observed':owner,'minimum_contract':'Bootstrap only canonical assistant roles, consistent with restoreNativeHistory; do not promote user role via who=mimi'},
    'ports_closed':[18265,18266,18391],'stop_requested':False}
(BASE/'audit.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps({k:v for k,v in result.items() if k not in ['harness_sha256','u13_handoff']},indent=2))
