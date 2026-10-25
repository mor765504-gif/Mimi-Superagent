"""Loopback U22 browser harness. Real I0 shell/host + real Core temp DB.

Remote Hermes/monitor authority is fixture; conspicuous label, no external effects.
No shared files are copied or modified. Ctrl-C closes the isolated Store.
"""
import argparse
from datetime import datetime, timezone, timedelta
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parents[3]
I0=ROOT.parent/'I0'
sys.path.insert(0,str(I0))
sys.path.insert(0,str(ROOT/'.local/backend/core'))
from server.app import App, create_server
from assisthub_core.store import Store
from assisthub_core.ui26_routines import RoutineService

def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

adapters=load('u22_adapters',ROOT/'.local/backend/deploy/hermes/ui26_routines.py')
feature=load('u22_feature',ROOT/'server/features/routines_guard/feature.py')

class FixtureAuthority:
    def __init__(self):
        self.job={'id':'fixture-job','enabled':True,'name':'隔离例程','schedule':'每天 08:00'}
    def request(self,path,method='GET',body=None):
        if method=='POST':
            self.job['enabled']=path.endswith('/resume')
        return {'job':dict(self.job)}
    def result(self,job_id,ref):
        return {'text':'隔离例程运行失败：测试结果可读。<script>escaped</script>','result_ref':ref}

class FixtureMonitor:
    def request(self,service,path):
        assert (service,path)==('monitor','/api/status')
        return {'sources':{'quotas':{'stale':True,'source':'explicit-fixture-monitor','items':[
            {'label':'Codex · 隔离缓存','remaining_pct':91,'observed_at':'2026-01-01T00:00:00Z','reset_at':'2026-01-01T02:00:00Z'},
            {'label':'未知额度','remaining_pct':None,'status':'unknown'}]},'execution':{'counts':{'confirmed':2,'lower_bound':True}}}}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--port',type=int,default=18520,choices=(18520,18529))
    args=parser.parse_args()
    auth={'authenticated':True,'principal':'isolated-alice','profile':'isolated-fixture','allowed_sessions':['s1'],'allowed_seats':['a1']}
    with tempfile.TemporaryDirectory(prefix='u22-browser-') as tmp:
        store=Store(Path(tmp)/'core.db',Path(tmp)/'blobs')
        store.conn.executescript((ROOT/'.local/backend/core/assisthub_core/ui26_schema_routines_guard.sql').read_text())
        fixture=FixtureAuthority()
        provider=adapters.HermesJobs(fixture.request,fixture.result)
        service=RoutineService(store,{'hermes':provider},[{'provider':'hermes','job_id':'fixture-job',
            'name':'隔离例程','owner':'a1','session_id':'s1','principals':['isolated-alice'],'timezone':'Asia/Shanghai',
            'history_complete':True,'guard_after':1,'inactivity_seconds':0}])
        service.record_terminal('hermes','fixture-job','fixture-run','failed',datetime.now(timezone.utc)-timedelta(days=4),'fixture-result')
        # Normal shell rendering, authenticated test principal; remote authorities explicitly fixtures.
        app=App(root=I0,services={'routines_guard':service},transport=FixtureMonitor())
        app.set_auth_provider(lambda request:auth)
        feature.register(app)
        server=create_server(app,args.port)
        parent=server.RequestHandlerClass
        class Handler(parent):
            def serve(self):
                path=urlsplit(self.path).path
                if path.startswith('/api/'):
                    return super().serve()
                if self.command!='GET':
                    return super().serve()
                if path=='/web/shell/feature-registry.generated.js':
                    return self.send_bytes(200,b"export const featureEntries=[{id:'routines_guard',owner:'U22',load:()=>import('/web/features/routines_guard/feature.js')}];",'text/javascript')
                if path=='/web/shell/main.js':
                    source=(I0/'web/shell/main.js').read_text().replace("'本地应用 · 等待功能服务连接'", "'U22 ISOLATED FIXTURE · 真实 Core / 模拟远端来源'")
                    return self.send_bytes(200,source.encode(),'text/javascript')
                if path.startswith('/web/features/routines_guard/') or path=='/web/shared/workshop/quota.js':
                    file=(ROOT/path.lstrip('/')).resolve()
                    if ROOT not in file.parents or not file.is_file():
                        return self.send_bytes(404,b'Not found','text/plain')
                    return self.send_bytes(200,file.read_bytes(),'text/javascript')
                return super().serve()
            do_GET=do_HEAD=do_POST=do_PUT=do_PATCH=do_DELETE=do_OPTIONS=serve
        server.RequestHandlerClass=Handler
        print('U22 ISOLATED FIXTURE http://127.0.0.1:'+str(args.port),flush=True)
        try:
            server.serve_forever()
        finally:
            server.server_close()
            store.close()

if __name__=='__main__':
    main()
