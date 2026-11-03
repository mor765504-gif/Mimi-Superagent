"""Isolated test composition: unchanged I0 shell + actual U01 feature + HTTP fixture."""
import json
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
 for relative in ('web/shell','web/shared','web/styles','web/assets'):
  shutil.copytree(I0/relative,site/relative)
 for relative in ['web/features/target_role','web/shared/chat']:
  shutil.copytree(ROOT/relative,site/relative,dirs_exist_ok=True)
 (site/'web/shell/feature-registry.generated.js').write_text("export const featureEntries=[{id:'target_role',owner:'U01',load:()=>import('../features/target_role/feature.js')}];")
 # Keep actual host and adapter; only static asset root changes to the composed snapshot.
 # Recreate using the same owned service configuration and trusted test identity.
 from server.app import App,create_server
 from server.features.target_role.feature import register
 app=App(root=site,services={'target_role':case.config});app.set_auth_provider(lambda _:case.identity);register(app)
 @app.route('POST','/api/features/target_role/test-empty')
 def empty_for_browser_fixture(request):
  case.sessions=[]
  return {'fixture_only':True}
 server=create_server(app,18310)
 import threading
 threading.Thread(target=server.serve_forever,daemon=True).start()
 print('READY 18310',flush=True)
 while True:time.sleep(1)
finally:
 if server is not None:
  server.shutdown();server.server_close()
 case.doCleanups()
 if site is not None:shutil.rmtree(site)
