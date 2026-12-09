"""Synthetic native protocol, actual Core/App/U01/U13; no providers."""
from test_canonical import CanonicalTests
import signal,sys,time,json
case=CanonicalTests('test_actual_repository_canonical_control_and_isolation');case.setUp()
case.host.transport=case.canonical_admit
signal.signal(signal.SIGTERM,lambda *_:sys.exit(0))
try:
 print(json.dumps({'port':case.http.server_port,'fixture':True}),flush=True)
 while True:time.sleep(1)
finally:case.doCleanups()
