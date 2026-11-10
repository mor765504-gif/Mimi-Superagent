"""Local fixture process for actual browser/App/Store composition."""
from test_host import HostTests
import signal, sys, time, json
case=HostTests('test_readonly_auth_bootstrap_and_scope');case.setUp()
signal.signal(signal.SIGTERM,lambda *_:sys.exit(0))
case.host.transport=case.stream_admit
@case.app.route('POST','/api/features/mimi_profiles/fixture-entry')
def fixture_entry(request):
 case.host.transport=case.stream_admit if request.json.get('configured') else None
 return {'fixture':True}
@case.app.route('POST','/api/features/mimi_profiles/fixture-history')
def fixture_history(request):
 case.history_fail={'default'} if request.json.get('fail_default') else set()
 return {'fixture':True}
try:
 print(json.dumps({'port':case.http.server_port,'fixture':True}),flush=True)
 while True:time.sleep(1)
finally:case.doCleanups()
