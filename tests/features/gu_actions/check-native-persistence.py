#!/usr/bin/env python3
"""Read-only aggregates from this harness's disposable native/Core databases.

Never export raw sessions/databases. Refuse a live/non-/tmp path or active WAL.
"""
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

report_path=Path(sys.argv[1]).resolve()
report=json.loads(report_path.read_text())
assert report['boundary']=='FULL_NATIVE_HOST_WITH_LOCAL_MODEL_HTTP_LEAF'
assert not report.get('failure') and all(c['status']=='PASS' for c in report['checks'])
state=Path(report['state']).resolve()
assert state.is_relative_to(Path('/private/tmp')) and state.name.startswith('u26-browser-')
trace=json.loads((report_path.parent/'queue-trace.json').read_text())
assert trace['versions']==[0,1] and trace['readVersions']==[1,2]
sid=trace['turns'][0]['session_id'];mid=trace['turns'][0]['message_id']
paths=[state/'native-sessions.db',state/'core.db']
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
before={str(p):sha(p) for p in paths}
for p in paths:assert not Path(str(p)+'-wal').exists(),'active/uncheckpointed database'
native=sqlite3.connect(paths[0].as_uri()+'?mode=ro&immutable=1',uri=True)
core=sqlite3.connect(paths[1].as_uri()+'?mode=ro&immutable=1',uri=True)
try:
    counts=dict(native.execute('SELECT role,COUNT(*) FROM messages WHERE session_id=? GROUP BY role',(sid,)))
    commands=native.execute("SELECT COUNT(*) FROM messages WHERE session_id=? AND role='user' AND content LIKE ?",(sid,'Use 5 hours\n%')).fetchone()[0]
    claims=core.execute('SELECT state_revision,status FROM ui26_gu_actions WHERE session_id=? AND message_id=?',(sid,mid)).fetchall()
    records=core.execute('SELECT record_json FROM ui26_gu_messages WHERE session_id=? AND message_id=?',(sid,mid)).fetchall()
    assert counts=={'assistant':2,'user':2},counts
    assert commands==1,commands
    assert claims==[(2,'accepted')],claims
    assert len(records)==1
    block=json.loads(records[0][0])['blocks'][0]
    assert block['state_revision']==2 and block['state']['hours']==5
finally:
    native.close();core.close()
assert before=={str(p):sha(p) for p in paths},'read-only verification changed input'
print(json.dumps({'status':'PASS','evidence_level':'actual isolated native Session/Core persistence; local synthetic model leaf',
    'source_report':str(report_path),'databases_sha256':before,'session_id':sid,'message_id':mid,
    'native_role_counts':counts,'next_command_rows':commands,'action_claims':[{'state_revision':v,'status':s} for v,s in claims],
    'core_records':len(records),'final_revision':2,'hours':5,'database_bytes_unchanged':True},indent=2))
