"""Isolated test composition: unchanged I0 shell + actual U01 feature + HTTP fixture."""
import json
from pathlib import Path
import shutil
import time
import tempfile
from test_adapter import AdapterTests,ROOT,I0

case=AdapterTests('test_actual_socket_targets_and_receipt');case.setUp()
try:
 site=Path(tempfile.mkdtemp(prefix='u01-site-',dir='/tmp'))
 files=['index.html','web/styles/base.css','web/shared/http.js','web/shared/ui/events.js']
 files += ['web/shell/'+name for name in ('main.js','runtime.js','prototype.js','action-map.js')]
 for relative in files:
  dst=site/relative;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(I0/relative,dst)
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
 case.doCleanups()
 shutil.rmtree(site)
