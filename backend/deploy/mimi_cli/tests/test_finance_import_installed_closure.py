"""Finite extracted finance import closure; no external provider or sends."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[3]
spec=importlib.util.spec_from_file_location('finance_closure_extract',ROOT/'.github/scripts/check_public_extract.py')
check=importlib.util.module_from_spec(spec);spec.loader.exec_module(check)

class FinanceImportClosure(unittest.TestCase):
 def test_extracted_imports_and_default_deny(self):
  with tempfile.TemporaryDirectory(prefix='fin409-') as d:
   base=Path(d).resolve(); artifact=base/'extract'
   result=check.extract_payload(ROOT,artifact,profile='synthetic')
   self.assertEqual(result['state'],'extracted',result)
   install=base/'install'; config=base/'desired.json'
   config.write_text(json.dumps(dict(version=1,profile='synthetic',timezone='UTC',
       model=dict(provider='synthetic',model='synthetic',credential_ref=dict(file=str(base/'absent'),key='api_key')),
       lark=dict(enabled=False),google_accounts=[],memory=dict(owner_ref='fixture',owner_user_id='fixture',
       bindings={'work':dict(scope='work:synthetic',read=True,write=True)}),search_backend='disabled',packs=[])))
   env={'PATH':'/usr/bin:/bin','HOME':str(base),'HERMES_HOME':str(base),'TMPDIR':str(base),'PYTHONDONTWRITEBYTECODE':'1','HERMES_ENABLE_PROJECT_PLUGINS':'0'}
   installer="import runpy,sys;from pathlib import Path;r=Path(sys.argv.pop(1));sys.path[:0]=[str(r/'core'),str(r)];sys.argv[0]='deploy.mimi_cli';runpy.run_module('deploy.mimi_cli',run_name='__main__')"
   q=subprocess.run([sys.executable,'-I','-B','-c',installer,str(artifact),'install','--root',str(install),'--config',str(config)],env=env,cwd=base,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=45)
   self.assertEqual(q.returncode,0,q.stdout+q.stderr)
   code='''import importlib,json,sys
from pathlib import Path
r=Path(sys.argv[1]);sys.path[:0]=[str(r/'core'),str(r)]
names=('deploy.mimi_cli.native_prepare','deploy.mimi_cli.native_turn_entry','deploy.mimi_cli.native_attach','deploy.mimi_cli.invocation_bootstrap','deploy.mimi_cli.bound_mcp','assisthub_core.tools.authority','deploy.mimi_cli.invocation_authority','deploy.mimi_cli.native_mcp_authority','deploy.mimi_cli.ui26_host','deploy.mimi_cli.ui26_connections','deploy.mimi_cli.ui26_native_material','deploy.mimi_cli.ui26_finance_action_journal','deploy.mimi_cli.finance_import_factory','deploy.mimi_cli.finance_first_import','deploy.mimi_cli.native_import_approval','deploy.mimi_cli.ui26_finance_approval','adapters.enterprise_finance.pdf_parser','assisthub_core.enterprise_finance.parsing','assisthub_core.groups','deploy.hermes.ui26_actions','deploy.hermes.ui26_blocks')
for n in names:
 m=importlib.import_module(n);assert Path(m.__file__).resolve().is_relative_to(r.resolve()),(n,m.__file__)
# Fake in-memory native SessionDB: verifies scope/retention semantics only.
import sqlite3
from deploy.mimi_cli.ui26_host import NativeSessionOwnership
from deploy.mimi_cli.ui26_finance_action_journal import NativeFinanceActionJournal,NativeFinanceActionHost
class FixtureSessionDB:
 def __init__(self):
  self.conn=sqlite3.connect(':memory:');self.conn.row_factory=sqlite3.Row;self.conn.execute('PRAGMA foreign_keys=ON')
  self.conn.execute('CREATE TABLE sessions(id TEXT PRIMARY KEY,source TEXT,user_id TEXT,profile_name TEXT)')
  self.conn.execute("INSERT INTO sessions VALUES ('s','api_server','p','f')");self.conn.commit()
 def _execute_write(self,func):
  try:
   value=func(self.conn);self.conn.commit();return value
  except BaseException:self.conn.rollback();raise
 def _read_all(self,sql,args):return self.conn.execute(sql,args).fetchall()
db=FixtureSessionDB();identity={'authenticated':True,'principal':'p','profile':'f'}
own=NativeSessionOwnership({('p','f'):db});journal=NativeFinanceActionJournal(own)
journal.install(identity);journal.install(identity)
material=dict(source_ref={'surface':'ui26-attachments','session_id':'s','request_key':'upload'},revision='upload',sha256='a'*64,mime='application/pdf',original_name='fixture.pdf',blob_ref='blob:fixture',fetched_at='2026-01-01T00:00:00Z',locators=[],kind='original')
aid=journal.record(identity,session_id='s',action='read',request_id='r',customer='c',generation=1,material=material,pages=[1],document_id='doc')
assert journal.read(identity,session_id='s',action_id=aid)['intent']['pages']==[1]
try:journal.read(dict(identity,principal='other'),session_id='s',action_id=aid)
except PermissionError:pass
else:raise AssertionError('foreign scope admitted')
db.conn.execute("DELETE FROM sessions WHERE id='s'");db.conn.commit();assert db.conn.execute('SELECT count(*) FROM ui26_finance_actions').fetchone()[0]==0
try:NativeFinanceActionHost(core=None,journal=journal,session_for=None,signer_for=None)
except ValueError:pass
else:raise AssertionError('unconfigured native host accepted')
# Synthetic configured host: unauthenticated action must stop before any UDS.
from assisthub_core.core_protocol import CoreClient
host=NativeFinanceActionHost(core=CoreClient(r/'no-host.sock'),journal=journal,session_for=lambda _:None,signer_for=lambda _:None)
try:host.admit(selector='s',operation='import_approve_read',request_id='r',identity={'authenticated':False})
except PermissionError:pass
else:raise AssertionError('unauthenticated native action admitted')
db.conn.close()
from assisthub_core.store import Store
from assisthub_core.service_host import ServiceUnavailable
from deploy.mimi_cli.enterprise_service import EnterpriseService
from deploy.mimi_cli.native_import_approval import NativeImportApprovalPort
from deploy.mimi_cli.ui26_host import compose
from assisthub_core.server import CoreServer
port=NativeImportApprovalPort(bindings=None,materials=None,provider=None)
port._requests['r']={'selector':'s','state':'AWAITING_READ'}
try:port.request_read('s',request_id='r',authenticated_action=None)
except PermissionError as e:assert str(e)=='current_finance_operation_denied'
else:raise AssertionError('missing trusted provider admitted read')
s=Store(Path(sys.argv[2])/'db',Path(sys.argv[2])/'blobs')
try:
 from assisthub_core.service_host import CoreServiceHost
 host=CoreServiceHost(s)
 assembled=compose(host,lab_root=Path(sys.argv[2]),identity_for=lambda _:None,native_for=lambda _:None,u01_request=lambda *_:None)
 assert 'enterprise' not in assembled
 from contextlib import contextmanager
 @contextmanager
 def no_session(_):yield None
 svc=EnterpriseService(s,no_session)
 try:svc.call('finance',{'selector':'synthetic','operation':'import_prepare','args':{'upload_key':'upload','request_key':'key','pages':[1]}})
 except __import__('assisthub_core.service_host',fromlist=['ServiceRejected']).ServiceRejected as e:assert str(e)=='current_finance_operation_denied',str(e)
 else:raise AssertionError('missing provider admitted import')
 assert s.conn.execute('SELECT count(*) FROM finance_initial_import_receipts').fetchone()[0]==0
finally:s.close()
from assisthub_core.tools.authority import HostIdentity,bind_local_client
from assisthub_core.tools.mcp_server import CoreDispatcher,handle_message
base=Path(sys.argv[2])
with CoreServer(base/'bound-db',base/'bound-blobs',base/'bound-s',service_scopes={},memory_authority_path=base/'bound-memory') as server:
 identity=HostIdentity('fixture','default','fixture','shared',1)
 client=bind_local_client(server,current=lambda:identity,permits=lambda i,d,o:o=='get_tasks')
 dispatcher=CoreDispatcher(base/'bound-s',binding_ref=client.binding_ref)
 assert [t['name'] for t in handle_message({'id':1,'method':'tools/list'},dispatcher)['result']['tools']]==['get_tasks']
 assert client.tool('get_tasks')['status']=='empty'
 assembled=compose(server.services,lab_root=base,identity_for=lambda _:None,native_for=lambda _:None,u01_request=lambda *_:None,legacy_scopes=('shared',),tool_bindings={'shared':(server.tool_authority,client.binding_ref)})
 from assisthub_core.tools.registry import call_tool
 assert call_tool('get_tasks',{},assembled['ui26.tool_contexts']['shared'])['status']=='empty'
 server.tool_authority.revoke(client.binding_ref)
 assert client.tool_discovery()==[]
 from deploy.mimi_cli.invocation_bootstrap import InvocationHost
 host=InvocationHost(server,current=lambda:identity,permits=lambda i,d,o:o=='get_tasks',raw_pairs={('core','get_tasks'):('assistant','get_tasks')})
 try:
  from deploy.mimi_cli.native_attach import attach
  private=base/'native-binding.json'
  private.write_text(json.dumps({'contexts':{'installed':host.native_attachment()}}));private.chmod(0o600)
  attached=attach(private)
  try:
   with attached.activate('installed'):
    from deploy.mimi_cli.native_mcp_authority import require
    assert require('core','get_tasks')==host.reference
  finally:attached.close()
  child=host.spawn_mcp()
  child.stdin.write('{"jsonrpc":"2.0","id":1,"method":"tools/list"}\\n');child.stdin.flush()
  assert [t['name'] for t in json.loads(child.stdout.readline())['result']['tools']]==['get_tasks']
 finally:host.close()
print(json.dumps({'origins':'pinned','default':'denied'}))'''
   for index,root in enumerate((artifact,install/'app')):
    checkdir=base/('store'+str(index));checkdir.mkdir()
    p=subprocess.run([sys.executable,'-I','-B','-c',code,str(root),str(checkdir)],env=env,cwd=base,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=45)
    self.assertEqual(p.returncode,0,p.stdout+p.stderr)
    self.assertEqual(json.loads(p.stdout),{'origins':'pinned','default':'denied'})
