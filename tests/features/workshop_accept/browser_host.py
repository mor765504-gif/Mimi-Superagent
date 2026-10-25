"""Isolated UI host: real U19 routes, patched U17 port, real P1 Store.
Only candidate preparation/tree identity is fixture. Never production/live.
"""
from pathlib import Path
import shutil
import sys
import tempfile
import signal

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
sys.path.insert(0,str(ROOT/'.local/backend/tests/ui26/workshop_accept'))
sys.path.insert(0,str(HERE))
from test_acceptance import AcceptanceTests
from test_routes import I0, App, feature, producer
from server.app import create_server

signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
case=AcceptanceTests(); case.setUp()
state=tempfile.TemporaryDirectory(prefix='u19-browser-',dir='/tmp')
root=Path(state.name)
try:
    shutil.copy2(I0/'index.html',root/'index.html')
    for relative in ('web/shell','web/styles','web/shared/ui'):
        shutil.copytree(I0/relative,root/relative)
    shutil.copy2(I0/'web/shared/http.js',root/'web/shared/http.js')
    shutil.copytree(ROOT/'web/features/workshop_accept',root/'web/features/workshop_accept')
    (root/'web/shell/feature-registry.generated.js').write_text("export const featureEntries=[{id:'workshop_accept',owner:'U19',load:()=>import('../features/workshop_accept/feature.js')}];\n")
    control=producer.WorkshopControl({('user','r'):producer.HostBinding(client=case.client,acceptance=case.service_under_test)})
    app=App(root=root,fixture=True,services={'workshop_control':control,'workshop_accept_repo_id':'r'})
    app.set_auth_provider(lambda r:case.identity)
    feature.register(app)
    server=create_server(app,18490)
    print('U19_ISOLATED_HOST_READY 18490',flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
finally:
    case.doCleanups(); state.cleanup()
