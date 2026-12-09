"""Deterministic evidence/source/preservation audit; never product acceptance."""
import hashlib
import json
from pathlib import Path
import re
import socket
import sqlite3
import subprocess

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
E=HERE/'evidence/attempt6'


def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    stop=Path.home()/'.control-plane/failover/STOP_REQUESTED'
    if stop.exists():raise RuntimeError('STOP_REQUESTED')
    before=json.loads((E/'preserved-before.json').read_text())
    changed=[name for name,sha in before.items() if not (ROOT/name).is_file() or digest(ROOT/name)!=sha]
    assert not changed,changed
    final=E/'final-bounded'
    b=json.loads((final/'browser-report.json').read_text())
    n=json.loads((final/'native-observation.json').read_text())
    cmd=json.loads((final/'command.json').read_text())
    assert cmd['browser_exit']==1 and cmd['host_exit']==0
    failed=[c for c in b['checks'] if c['status']=='FAIL']
    assert len(failed)==1 and failed[0]['name']=='reload renders original attachment controls without test invoking renderer'
    assert len(n['agents'])==1 and n['model_calls']==1
    assert all(a['tools']==0 and a['toolsets']==[] and a['native_AIAgent'] for a in n['agents'])
    assert n['all_message_rows']==[dict(id=1,session_id='session-a',role='user'),dict(id=2,session_id='session-a',role='assistant')]
    assert not b['exceptions']
    link_only=json.loads((E/'links-final-action/native-observation.json').read_text())
    assert link_only['model_calls']==0 and link_only['agents']==[] and link_only['all_message_rows']==[]
    candidate=Path(cmd['candidate']);backend=Path(cmd['backend']);scratch=Path(cmd['state_parent'])
    assert all(digest(candidate/p)==sha for p,sha in b['served'].items())
    raw_runtime=json.loads((final/'runtime-sources.json').read_text())
    # Initial recorder enumerated UI before its nested backend directory.
    # Preserve raw evidence and normalize labels only, without changing hashes.
    runtime={('backend/'+k.removeprefix('ui/.local/backend/') if k.startswith('ui/.local/backend/') else k):v for k,v in raw_runtime.items()}
    roots={'ui':candidate,'backend':backend,'native':scratch/'native-source'}
    assert all(digest(roots[key.split('/',1)[0]]/key.split('/',1)[1])==sha for key,sha in runtime.items())
    # Exact actually served UI source closure, taken from actual HTTP access log.
    served_paths=set(re.findall(r'GET (/(?:web/[^ ?]+|index.html)) HTTP/',(final/'host.log').read_text()))
    served={p.lstrip('/'):digest(candidate/p.lstrip('/')) for p in sorted(served_paths)}
    served['index.html']=digest(candidate/'index.html')
    original_root=Path(cmd['native_original'])
    original={p.split('/',1)[1]:digest(original_root/p.split('/',1)[1]) for p in runtime if p.startswith('native/') and (original_root/p.split('/',1)[1]).is_file()}
    def git(root,*args):
        return subprocess.run(['git','-C',str(root),*args],capture_output=True,text=True,check=True).stdout.strip()
    heads={name:git(root,'rev-parse','HEAD') for name,root in (('U09',ROOT),('candidate',candidate),('backend',backend))}
    assert heads==dict(U09='c2f3c01a48d716b48373f6dc3f6624935e0bbe1a',candidate='51203c1b0297bcd879ade280e9bfef9931dd5758',backend='9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146')
    scopes={name:git(root,'diff','--name-only') for name,root in (('U09',ROOT),('candidate',candidate),('backend',backend))}
    connection=sqlite3.connect('file:'+str(scratch/'state/core.db')+'?mode=ro',uri=True)
    migrations=connection.execute("SELECT key,value FROM schema_meta WHERE key IN ('schema_version','sqlite_version') ORDER BY key").fetchall()
    assert dict(migrations)['schema_version']=='35',migrations
    schema=connection.execute('PRAGMA user_version').fetchone()[0]
    rows=connection.execute('SELECT request_key,session_id,message_id,status,content_sha256 FROM ui26_attachment_uploads ORDER BY original_name').fetchall()
    connection.close()
    source_original=next(f for f in b['link']['files'] if f.get('material_ref'))
    assert digest(scratch/'state/blobs'/source_original['material_ref']['blob_ref'])==source_original['sha256']
    ports={}
    for port in (18265,18266,18391):
        with socket.socket() as sock:ports[str(port)]=sock.connect_ex(('127.0.0.1',port))
    assert all(ports.values()),ports
    sources=dict(heads=heads,native_pin='c07501ec411b5364e5b12b7258c25a6a4c758545',native_pin_provenance='operator supplied; actual original/prepared loaded source hashes below',
        tracked_deltas=scopes,served_sources=served,loaded_sources=runtime,native_original_loaded_sources=original,
        task_inputs={p:digest(ROOT/p) for p in ('source-lock.json','docs/worklines/U09/task.json','docs/worklines/U09/IMPLEMENTATION.md','docs/ownership.json')},
        harness={p.name:digest(p) for p in HERE.glob('a6*') if p.is_file()})
    (E/'source-manifest.json').write_text(json.dumps(sources,indent=2)+'\n')
    result=dict(status='FAIL',scope='U09 a6 bounded closure; no acceptance promotion',
        counts=dict(PASS=sum(c['status']=='PASS' for c in b['checks']),FAIL=len(failed)),checks=b['checks'],
        native_message=dict(session_id='session-a',message_id=b['message_id'],run_id=b['send']['run_id'],native_rows=n['all_message_rows'],fake_model_calls=n['model_calls']),
        uploads=b['readback'],signed=b['signed'],link_status=b['link']['status'],link_original=source_original,
        source_capture='PASS/controlled public transport fixture through actual SecureFetcher/LinkHost/Core',
        external_source='NOT_RUN/C0 real SecureFetcher command required',actual_selected_model='NOT_RUN/C0 existing model FD',
        delivery='NOT_RUN/needs_authorization; actual authority refused all dispatches',
        preserved_old_files=len(before),old_files_changed=changed,registered_schema=dict(user_version=schema,schema_meta=migrations,mechanism='unmodified Store.MIGRATIONS, from-zero normal bootstrap; no manual DDL'),
        actual_core_upload_rows=rows,closed_ports=ports,STOP_REQUESTED=False,state_preserved=str(scratch),
        precise_handoff='Wire canonical native message DOM nodes to existing attachments:history-render; keep session/message identity and repeated projection semantics. No permitted product path can add the missing U01/shared projection call.',
        source_manifest='source-manifest.json',evidence='final-bounded/browser-report.json')
    (E/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(dict(audit='PASS',product_journey=result['status'],counts=result['counts'],preserved=len(before),served_sources=len(served),loaded_sources=len(runtime))))


if __name__=='__main__':main()
