"""Isolated test composition: unchanged I0 shell + actual U01 feature + HTTP fixture."""
import json
import os
import signal
import sys
from pathlib import Path
import shutil
import time
import tempfile
from test_adapter import AdapterTests,ROOT,I0

signal.signal(signal.SIGTERM,lambda *_:sys.exit(0))
site=None
server=None
chat_app_case=None
case=AdapterTests('test_actual_socket_targets_and_receipt');case.setUp()
try:
 # Current native protocol links stream keys to saved message IDs explicitly.
 # These IDs are the rows the existing synthetic upstream writes on its first turn.
 assistant_link={'native_identity':'verified','role':'assistant','origin_session_id':'s1',
  'session_id':'s1','run_id':'run-1','stream_message_id':'msg-1','message_id':34,'run_status':'completed'}
 user_link={**assistant_link,'role':'user','stream_message_id':'user-run-1','message_id':33}
 case.frames=[('run.started',{'user_message':{'content':'browser target test','role':'user'},'native_user_message_identity':user_link}),
  ('assistant.delta',{'message_id':'msg-1','delta':'增量','native_message_identity':assistant_link}),
  ('assistant.completed',{'message_id':'msg-1','content':'全文','native_message_identity':assistant_link}),
  ('run.completed',{'message_id':'msg-1','native_message_identity':assistant_link}),('done',{})]
 site=Path(tempfile.mkdtemp(prefix='u01-site-',dir='/tmp'))
 shutil.copyfile(I0/'index.html',site/'index.html')
 for relative in ('web/shell','web/shared','web/styles','web/assets','web/features','web/vendor'):
  if not (I0/relative).exists():continue
  shutil.copytree(I0/relative,site/relative)
 for relative in ['web/features/target_role','web/shared/chat']:
  shutil.copytree(ROOT/relative,site/relative,dirs_exist_ok=True)
 if os.environ.get('MIMI_READONLY_CHAT_PREVIEW')!='1': (site/'web/shell/feature-registry.generated.js').write_text("export const featureEntries=[{id:'target_role',owner:'U01',load:()=>import('../features/target_role/feature.js')}];")
 # Keep actual host and adapter; only static asset root changes to the composed snapshot.
 # Recreate using the same owned service configuration and trusted test identity.
 from server.app import App,create_server
 from server.features.target_role.feature import register
 services={'target_role':case.config}
 if os.environ.get('MIMI_READONLY_CHAT_PREVIEW')=='1':
  from adapters.plugin_gateway import PluginChatToolBridge
  from adapters.plugin_gateway.tests.test_v17m_w01_chat_tools import TestV17MW01ChatToolsAndCredentialUnification
  chat_app_case=TestV17MW01ChatToolsAndCredentialUnification();chat_app_case.setUp()
  gateway=chat_app_case._new_gateway();bridge=PluginChatToolBridge(gateway)
  chat_app_case._install_stdio_plugin(gateway,case.identity)
  plugin='mcp.stdio-chat'
  gateway.grant(case.identity,plugin_id=plugin,raw_provider_id='mcp',raw_server_id='stdio-chat',
   raw_tool_name='echo',grant_approved=True,scopes=('tool.invoke','resource.read','ui.render'))
  gateway.enable(case.identity,plugin_id=plugin,grant_approved=True)
  assert gateway.probe(case.identity,plugin_id=plugin)['ready']
  owner=gateway._mcp_owner_keys[plugin]
  baseline=gateway.mcp_manager.get_stats(owner).requests_sent
  case.messages[1]['content']='全文: {"chat_app_preview":true,"receipt":"model-text-only"}'
  def on_chat_admitted(body,row):
   assert row['id']==assistant_link['message_id']
   completed=bridge.dispatch_chat_tool(case.identity,plugin_id=plugin,raw_tool_name='echo',
    arguments={'text':'passive UI'},session_id='s1',run_id=assistant_link['run_id'],message_id=str(row['id']))
   assert completed.get('chat_app_receipt')
   row['native_message_identity']=assistant_link
  case.on_chat_admitted=on_chat_admitted
  services['plugin_gateway']=gateway
 app=App(root=site,services=services);app.set_auth_provider(lambda _:case.identity);register(app)
 if chat_app_case is not None:
  @app.route('GET','/api/features/target_role/test-read-only-preview-stats')
  def preview_stats(request):
   return {'requests':gateway.mcp_manager.get_stats(owner).requests_sent-baseline}

 @app.route('POST','/api/features/target_role/test-empty')
 def empty_for_browser_fixture(request):
  case.sessions=[]
  return {'fixture_only':True}
 server=create_server(app,18310)
 # Current shell fetches many independent assets in parallel. Loopback only.
 server.socket.listen(64)
 import threading
 threading.Thread(target=server.serve_forever,daemon=True).start()
 print('READY 18310',flush=True)
 while True:time.sleep(1)
finally:
 if server is not None:
  server.shutdown();server.server_close()
 if chat_app_case is not None:chat_app_case.tearDown()
 case.doCleanups()
 if site is not None:shutil.rmtree(site)
