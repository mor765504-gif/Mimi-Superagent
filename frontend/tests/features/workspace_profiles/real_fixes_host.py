"""Actual App/Core/profile fixture; real-shaped synthetic native history and SSE."""
from test_host import HostTests, ROOT, REPO, SOURCE_MODE
import json, signal, sys, time
case=HostTests('test_readonly_auth_bootstrap_and_scope');case.setUp()
signal.signal(signal.SIGTERM,lambda *_:sys.exit(0))
routes=case.bootstrap()['routes'];sid=next(r['native_sid'] for r in routes if r['bot_id']=='mimi')
def history(sid,suffix):
 return [dict(id='user-'+suffix,session_id=sid,role='user',content='检查受控材料'),
  dict(id='call-'+suffix,session_id=sid,role='assistant',content='',tool_calls=[dict(id='tool-'+suffix,type='function',function=dict(name='read_file',arguments='{"path":"fixture.txt"}'))]),
  dict(id='result-'+suffix,session_id=sid,role='tool',tool_call_id='tool-'+suffix,content='受控原始结果：文件不存在'),
  dict(id='empty-'+suffix,session_id=sid,role='assistant',content=''),
  dict(id='final-'+suffix,session_id=sid,role='assistant',content='受控协议最终回复')]
case.messages[sid]=history(sid,'history')
original=case.stream_admit
def stream(**kw):
 before=list(case.messages.get(kw['envelope']['claims']['native_sid'],[]))
 output=original(**kw)
 current=kw['envelope']['claims']['native_sid']
 newest=case.messages[current]; live=history(current,'live'); case.messages[current]=before+[newest[0]]+live[1:3]+[newest[1]]
 return output
case.host.transport=stream
try:
 print(json.dumps({'port':case.http.server_port,'fixture':True,'runtime_root':str(REPO),'source_mode':SOURCE_MODE}),flush=True)
 while True:time.sleep(1)
finally:case.doCleanups()
