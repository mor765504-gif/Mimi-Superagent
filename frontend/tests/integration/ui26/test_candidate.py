"""Bounded unified-candidate checks via real app HTTP and Core/P5 authorities."""
import base64
import os
from datetime import datetime, timezone
import json
import shutil
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT=Path(__file__).resolve().parents[3]
BACKEND=Path(os.environ.get('UI26_BACKEND', ROOT.parent/'backend')).resolve()
sys.path[:0]=[str(ROOT),str(BACKEND),str(BACKEND/'core')]
from assisthub_core.contracts import SCHEMA_VERSION
from assisthub_core.store import Store
from assisthub_core.service_host import CoreServiceHost, ServiceRejected
from server.app import create_server
from isolated_host import build, AUTH, SCOPE, SELECTOR, MEMORY_GRANT


class CandidateCase(unittest.TestCase):
    build = staticmethod(build)
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='u26-a5-',dir='/tmp')
        self.state=Path(self.tmp.name).resolve()
        self.store=Store(self.state/'core.db',self.state/'blobs')
        self.host=CoreServiceHost(self.store,scopes={})
        try:
            self.app,self.cleanup=self.build(self.host,ROOT,self.state)
        except BaseException:
            self.host.material_authority.close();self.store.close();self.tmp.cleanup();raise
        self.server=create_server(self.app,0)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.base='http://127.0.0.1:'+str(self.server.server_port)
        self.cookie='ui26_test_session='+self.app.test_boundary['token']

    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join(timeout=5)
        failed=any(case is self for case,_ in self._outcome.result.failures+self._outcome.result.errors)
        self.cleanup();self.host.material_authority.close();self.store.close()
        if failed:
            import os
            evidence=ROOT/os.environ.get('UI26_EVIDENCE_DIR','.local/i0-attempt5')/'failed-states';evidence.mkdir(parents=True,exist_ok=True)
            destination=Path(tempfile.mkdtemp(prefix=self._testMethodName+'-',dir=evidence))
            shutil.copytree(self.state,destination,dirs_exist_ok=True)
            (destination/'native-protocol-calls.json').write_text(json.dumps(self.app.test_boundary['native'].calls,indent=2)+'\n')
            print('FAILED_STATE_PRESERVED',destination)
        self.tmp.cleanup()

    def request(self,path,body=None,method=None,auth=True,headers=None):
        raw=json.dumps(body).encode() if body is not None else None
        request=Request(self.base+path,data=raw,method=method or ('POST' if raw is not None else 'GET'),headers={
            **({'Cookie':self.cookie} if auth else {}),
            **({'Content-Type':'application/json'} if raw is not None else {}),**(headers or {})})
        try:
            response=urlopen(request,timeout=30)
        except HTTPError as error:
            response=error
        with response:
            data=response.read()
            return response.status,json.loads(data) if 'json' in response.headers.get('Content-Type','') else data

    def ok(self,path,body=None,method=None):
        status,data=self.request(path,body,method);self.assertLess(status,300,(path,status,data));return data


class CandidateJourneys(CandidateCase):
    def test_registration_auth_and_one_store(self):
        health=self.ok('/api/health')
        self.assertEqual(sorted(health['features']), ['approval', 'asr', 'attachments', 'browser_runtime', 'chat_feedback', 'connections', 'enterprise_access', 'enterprise_finance', 'enterprise_meetings', 'groups', 'gu_actions', 'gu_injection', 'gu_renderer', 'mimi_feed_source', 'mimi_feed_state', 'mimi_goals', 'mimi_memory', 'mimi_tasks', 'mimi_today_brief', 'notifications', 'org_actual', 'org_formal', 'preferences', 'routines_guard', 'target_role', 'workshop_accept', 'workshop_deliver', 'workshop_flags', 'workshop_hold_stop', 'workshop_redo'])
        self.assertFalse(health['fixture'])
        self.assertEqual(self.store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],str(SCHEMA_VERSION))
        for name in ('mimi_goals','mimi_feed_state','chat_feedback','gu_renderer','gu_actions','connections','routines_guard','attachments'):
            self.assertIs(self.app.services[name].store if hasattr(self.app.services[name],'store') else self.app.services[name].service.store,self.store)
        before=self.store.conn.execute('SELECT count(*) FROM mimi_goals').fetchone()[0]
        status,_=self.request('/api/features/mimi_goals/command',dict(operation='create_goal',args=dict(title='forged',request_key='forged')),auth=False,headers={'X-Principal':SCOPE[0]})
        self.assertEqual(status,401)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM mimi_goals').fetchone()[0],before)
        request=dict(selector=SELECTOR,operation='get',args={})
        with self.assertRaises(ServiceRejected):self.host.call('ui26_preferences',request,privileged=False)
        self.app.test_boundary['identities'].clear()
        status,_=self.request('/api/features/mimi_goals/items');self.assertEqual(status,401)
        with self.assertRaises(ServiceRejected):self.host.call('ui26_preferences',request,privileged=True)

    def test_today_tasks_goals_feed_memory_use_core(self):
        created=self.ok('/api/features/mimi_tasks/commands/record_task',dict(title='Integrated task',request_key='task-one'))
        task=created['task']
        items=self.ok('/api/features/mimi_tasks/items')['items']
        self.assertIn(task['task_id'],[row['original_id'] for row in items])
        self.ok('/api/features/mimi_tasks/commands/complete_task',dict(task_id=task['task_id'],expected_version=task['version'],request_key='complete-one'))
        self.assertTrue(next(row for row in self.ok('/api/features/mimi_tasks/items')['items'] if row['original_id']==task['task_id'])['done'])
        self.ok('/api/features/mimi_tasks/commands/reopen_task',dict(task_id=task['task_id'],expected_version=task['version']+1,request_key='reopen-one'))
        goal=self.ok('/api/features/mimi_goals/command',dict(operation='create_goal',args=dict(title='Integrated goal',first_step='First step',request_key='goal-one')))['goal']
        today=self.ok('/api/features/mimi_today_brief/today')
        self.assertIn(goal['goal_id'],[g['goal_id'] for g in today['goals']['items']])
        feed=self.ok('/api/features/mimi_feed_source/items')['items']
        self.assertTrue(feed)
        ids=[item['content_id'] for item in feed]
        state=self.ok('/api/features/mimi_feed_state/get',dict(content_ids=ids))
        changed=self.ok('/api/features/mimi_feed_state/read',dict(content_ids=ids,expected_versions={cid:0 for cid in ids},request_key='read-one'))
        self.assertEqual(changed['unread_count'],0)
        self.assertEqual(self.ok('/api/features/mimi_today_brief/today')['feed']['unread_count'],0)
        remembered=self.ok('/api/features/mimi_memory/remember',dict(scope=MEMORY_GRANT['scope'],subject_key='integration-style',summary='Isolated persistent memory',request_key='memory-one',expected_version=0,expected_scope_revision='0'))
        self.assertTrue(remembered['receipt']['applied'])
        forgotten=self.ok('/api/features/mimi_memory/forget',dict(scope=MEMORY_GRANT['scope'],subject_key='integration-style',request_key='forget-one',expected_version=1,expected_scope_revision=remembered['snapshot']['scope_revision']))
        self.assertTrue(forgotten['receipt']['applied']);self.assertEqual(forgotten['snapshot']['facts'],[])
        self.assertTrue(forgotten['snapshot']['tombstones'])

    def test_chat_injection_history_and_feedback_real_entry(self):
        status,raw=self.request('/api/features/target_role/sessions/session-a/chat/stream',dict(message='Isolated turn'))
        self.assertEqual(status,200)
        self.assertIn(b'event: assistant.completed',raw)
        posts=[c for c in self.app.test_boundary['native'].calls if c['method']=='POST' and c['path'].endswith('/chat/stream')]
        self.assertEqual(len(posts),1);self.assertIn('instructions',posts[0]['body'])
        self.assertIn('mimi-ui',posts[0]['body']['instructions'])
        history=self.ok('/api/features/target_role/sessions/session-a/messages')
        assistant=next(m for m in history['data'] if m['role']=='assistant')
        receipt=self.ok('/api/features/chat_feedback/rating',dict(session_id='session-a',message_id=assistant['id'],rating='up',request_key='feedback-one',expected_version=0))
        self.assertTrue(receipt['applied'])
        rows=self.ok('/api/features/chat_feedback/ratings?session_id=session-a&message_id='+assistant['id'])
        self.assertEqual(rows['feedback'][0]['rating'],'up')
        status,_=self.request('/api/features/target_role/sessions/forbidden/chat/stream',dict(message='forged'))
        self.assertEqual(status,403)

    def test_materials_connections_notifications_and_routine(self):
        policy=self.ok('/api/features/attachments/policy?session_id=session-a')
        self.assertEqual(policy['max_bytes'],100*1024*1024)
        self.assertGreaterEqual(self.app.max_body_bytes,4*((policy['max_bytes']+2)//3)+1024*1024)
        data=b'%PDF-1.4\nIsolated material\n%%EOF\n'
        payload=dict(session_id='session-a',request_key='attachment-one',original_name='test.pdf',declared_mime='application/pdf',content_base64=base64.b64encode(data).decode())
        first=self.ok('/api/features/attachments/upload',payload)
        self.assertEqual(first['status'],'registered')
        self.assertEqual(self.ok('/api/features/attachments/upload',payload),first)
        original=self.ok('/api/features/attachments/original?session_id=session-a&request_key=attachment-one')
        self.assertEqual(base64.b64decode(original['content_base64']),data)
        current=self.ok('/api/features/connections/sources')['sources']
        wecom=next(s for s in current if s['source']=='wecom')
        result=self.ok('/api/features/connections/action',dict(source='wecom',operation='connect',request_key='connect-one',expected_version=wecom['version']))
        self.assertEqual(result['status'],'PASS')
        self.assertEqual(self.ok('/api/features/notifications/items')['items'],[])
        routines=self.ok('/api/features/routines_guard/items')['items']
        self.assertEqual(routines[0]['job_id'],'morning')
        self.ok('/api/features/routines_guard/set_enabled',dict(provider='hermes',job_id='morning',enabled=False,expected_version=routines[0]['version'],request_key='pause-one'))
        self.assertFalse(self.ok('/api/features/routines_guard/items')['items'][0]['enabled'])

    def test_formal_actual_organization_and_native_p5_hold(self):
        registry=self.ok('/api/features/org_formal/registry')
        actual=self.ok('/api/features/org_actual/snapshot')
        self.assertEqual({s['seat_id'] for s in registry['seats']},{s['id'] for s in actual['seats']})
        self.assertFalse(actual['history']['coverage']['complete'])
        from engineering.parallel_control.contracts import ControlRequest,RegisterTask,TaskSpec,Transition
        client=self.app.test_boundary['control_client']
        for action,payload in [('register_task',RegisterTask(task=TaskSpec(task_id='task',repo_id='isolated',goal='Synthetic task',acceptance_refs=('gate',),base_sha='fixed',write_set=('owned',)))),('transition',Transition(entity_kind='task',entity_id='task',state='READY'))]:
            result=client.dispatch(ControlRequest(request_id=action,expected_revision=client.snapshot('isolated').revision,action=action,payload=payload))
            self.assertEqual(result.status,'ok',result.reason)
        snapshot=self.ok('/api/features/workshop_hold_stop/snapshot?repo_id=isolated')
        held=self.ok('/api/features/workshop_hold_stop/hold',dict(repo_id='isolated',task_id='task',reason='Wait for evidence',resume_rule='manual_after_terminal_and_claims_released',expected_revision=snapshot['revision'],request_key='hold-one'))
        self.assertEqual(held['status'],'ok')
        self.assertEqual(client.snapshot('isolated').tasks[0].state,'BLOCKED')
        # U21's native threaded IPC shares the exact same P5 authority and writer.
        from engineering.parallel_control.ui26_workshop_flags import WorkshopFlagsClient
        flags=WorkshopFlagsClient(client,'c0')
        self.assertIsNotNone(flags.call('read_ui_incidents',{},dict(AUTH,principal='c0')))


if __name__=='__main__':unittest.main()
