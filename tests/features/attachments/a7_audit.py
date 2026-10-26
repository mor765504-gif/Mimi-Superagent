"""Audit exact local evidence and preservation. This is not independent acceptance."""
import hashlib,json,re,socket,sqlite3,subprocess
from pathlib import Path
from a7_prepare import tree
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
E=HERE/'evidence/attempt7'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
    assert not (Path.home()/'.control-plane/failover/STOP_REQUESTED').exists()
    leaf='web/features/attachments/feature.js'
    before=json.loads((E/'preserved-before.json').read_text())
    changed=[p for p,v in before.items() if not (ROOT/p).is_file() or sha(ROOT/p)!=v]
    assert changed==[leaf],changed
    manifest=json.loads((E/'working-candidate.json').read_text())
    candidate=Path(manifest['path']);backend=candidate/'.local/backend'
    assert tree(Path(manifest['input']['path']))==manifest['input_files']
    assert tree(candidate)==manifest['working_files']
    assert [p for p in manifest['input_files'] if manifest['input_files'][p]!=manifest['working_files'][p]]==[leaf]
    assert sha(ROOT/leaf)==sha(candidate/leaf)
    red=json.loads((E/'original-red/browser-report.json').read_text())
    redcmd=json.loads((E/'original-red/command.json').read_text())
    failed=[c for c in red['checks'] if c['status']=='FAIL']
    assert len(failed)==1 and failed[0]['name']=='reload renders original attachment controls without test invoking renderer'
    assert len(red['historyDOM']['buttons'])==0 and redcmd['browser_exit']==1 and redcmd['host_exit']==0
    final=E/'final-working'
    b=json.loads((final/'browser-report.json').read_text());n=json.loads((final/'native-observation.json').read_text());cmd=json.loads((final/'command.json').read_text())
    assert cmd['candidate']==str(candidate) and cmd['backend']==str(backend)
    assert cmd['browser_exit']==cmd['host_exit']==0
    assert b['status']=='PASS' and len(b['checks'])==13 and all(c['status']=='PASS' for c in b['checks'])
    assert len(b['historyDOM']['buttons'])==2 and not b['exceptions']
    assert b['repeat']['before']==b['repeat']['after'] and b['repeat']['dom']=={'containers':1,'buttons':2}
    assert b['cleanup']['originalURLRevoked'] and b['cleanup']['removed']
    assert n['all_message_rows']==[dict(id=1,session_id='session-a',role='user'),dict(id=2,session_id='session-a',role='assistant')]
    assert len(n['agents'])==1 and n['model_calls']==1 and n['source_transport_calls']==0
    assert all(x['native_AIAgent'] and x['tools']==0 and x['toolsets']==[] for x in n['agents'])
    scratch=Path(cmd['state_parent']);roots={'ui':candidate,'backend':backend,'native':scratch/'native-source'}
    runtime=json.loads((final/'runtime-sources.json').read_text())
    for name,value in runtime.items():
        label,part=name.split('/',1);assert sha(roots[label]/part)==value,name
    for name,value in b['served'].items():assert sha(candidate/name)==value,name
    served_paths=set(re.findall(r'GET (/(?:web/[^ ?]+|index.html)) HTTP/',(final/'host.log').read_text()))
    served={p.lstrip('/'):sha(candidate/p.lstrip('/')) for p in sorted(served_paths)}
    served['index.html']=sha(candidate/'index.html')
    native_original=Path(cmd['native_original'])
    original={name[7:]:sha(native_original/name[7:]) for name in runtime if name.startswith('native/') and (native_original/name[7:]).is_file()}
    db=sqlite3.connect('file:'+str(scratch/'state/core.db')+'?mode=ro',uri=True)
    schema=dict(db.execute("SELECT key,value FROM schema_meta WHERE key IN ('schema_version','sqlite_version')"))
    assert schema['schema_version']=='35'
    rows=[dict(zip(('request_key','session_id','message_id','status','sha256'),row)) for row in db.execute('SELECT request_key,session_id,message_id,status,content_sha256 FROM ui26_attachment_uploads ORDER BY original_name')]
    db.close();assert len(rows)==2 and all(r['status']=='bound' and r['session_id']=='session-a' and str(r['message_id'])==b['message_id'] for r in rows)
    ports={}
    for port in (18265,18266,18391):
        with socket.socket() as sock:ports[str(port)]=sock.connect_ex(('127.0.0.1',port))
    assert all(ports.values()),ports
    head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
    assert head=='33acd6c0fd57715a50c07fd30c883d5d94bec279'
    diff=subprocess.check_output(['git','diff','--name-only'],cwd=ROOT,text=True).splitlines();assert diff==[leaf],diff
    sources={'own_head':head,'own_backend_historical_baseline':'d77f3da6a0187a3f7c14cc515b23e3587f74f4ca',
      'runtime_kind':manifest['kind'],'input':manifest['input'],'overlay':manifest['overlay'],
      'native_pin':'c07501ec411b5364e5b12b7258c25a6a4c758545','native_provenance':'operator supplied, original/prepared loaded source byte hashes; no independent Git reconstruction',
      'served_sources':served,'loaded_sources':runtime,'native_original_loaded_sources':original,
      'harness':{p.name:sha(p) for p in HERE.glob('a7*') if p.is_file()},
      'inherited_host':{'a6_host.py':sha(HERE/'a6_host.py')},'prior_files_unchanged':len(before)-1}
    (E/'source-manifest.json').write_text(json.dumps(sources,indent=2)+'\n')
    result={'scope':'U09 a7 bounded local repair; independent acceptance NOT_RUN','local_checks':'PASS',
      'browser_counts':{'PASS':len(b['checks']),'FAIL':0},'projection_checks':7,'existing_affected_checks':3,
      'original_red':{'browser_exit':1,'buttons':0,'expected':2,'state':redcmd['state_parent']},
      'final_working':{'browser_exit':0,'host_exit':0,'buttons':2,'state':str(scratch),'product_leaf_sha256':sha(ROOT/leaf)},
      'core_rows':rows,'schema_meta':schema,'closed_ports':ports,'STOP_REQUESTED':False,
      'presentation_followup':'U01 target_role/feature.js project fallback text.textContent still renders native mimi-materials envelope; U13 owns ui.record markup; no text truncation by U09',
      'not_run':['independent LunaHigh review','C0 actual collected candidate','actual external LinkHost source','live selected provider','outbound delivery','production','Git publication'],
      'inherited_signed_source_fixture':'attempt6/final-bounded unchanged proof; a7 final made zero source transport calls'}
    (E/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({'audit':'PASS','local_browser_checks':13,'prior_files_unchanged':len(before)-1,'served_sources':len(served),'loaded_sources':len(runtime),'independent_acceptance':'NOT_RUN'}))
if __name__=='__main__':main()
