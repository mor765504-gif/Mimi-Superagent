"""Local fixture process for actual browser/App/Store composition."""
from test_host import HostTests, ROOT, REPO, SOURCE_MODE
import signal, sys, time, json
case=HostTests('test_readonly_auth_bootstrap_and_scope');case.setUp()
signal.signal(signal.SIGTERM,lambda *_:sys.exit(0))
case.slow_next=False
def transport(**kw):
 upstream=case.stream_admit(**kw)
 if not case.slow_next:return upstream
 case.slow_next=False
 class Slow:
  def __init__(self,source):self.source=source;self.first=True
  def readline(self,*args):
   if self.first:self.first=False;time.sleep(0.6)
   return self.source.readline(*args)
  def close(self):self.source.close()
 return Slow(upstream)
case.host.transport=transport
@case.app.route('POST','/api/features/mimi_profiles/fixture-entry')
def fixture_entry(request):
 case.host.transport=transport if request.json.get('configured') else None
 return {'fixture':True}
@case.app.route('POST','/api/features/mimi_profiles/fixture-delay')
def fixture_delay(request):
 case.slow_next=True
 return {'fixture':True}
@case.app.route('POST','/api/features/mimi_profiles/fixture-history')
def fixture_history(request):
 case.history_fail={'default'} if request.json.get('fail_default') else set()
 return {'fixture':True}
try:
 print(json.dumps({'port':case.http.server_port,'fixture':True,'ui_frontend':str(ROOT),'runtime_root':str(REPO),'source_mode':SOURCE_MODE}),flush=True)
 while True:time.sleep(1)
finally:case.doCleanups()
