"""Isolated original-UI browser harness. Not production or full U17/U19 acceptance.
Copies only direct I0 shell assets into a disposable root, mounts the real U20
entry, and binds real local P1/P3 with explicitly frozen P6/U09/monitor fixtures.
"""
from pathlib import Path
import shutil
import tempfile
import json
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_contract import ROOT, I0, backend_tests, route, App
from server.app import create_server

fx=backend_tests.DeliveryTests('test_accepted_is_not_delivered_then_real_effect_and_readback')
fx.setUp()
# First execution intentionally loses readback; query restores it, never relaunches.
fx.can_read=False
class ControlPort:
    def call(self,operation,payload,identity):
        if operation=='delivery.reconcile': fx.can_read=True
        result=fx.delivery.call(operation,payload,identity)
        count=(fx.root/'count').read_text().splitlines() if (fx.root/'count').exists() else []
        with (ROOT/'tests/features/workshop_deliver/browser-http.jsonl').open('a') as out:
            out.write(json.dumps({'operation':operation,'state':result.get('state'),'op_id':result.get('op_id'),
                                  'launch_count':len(count),'evidence_level':'P1/P3 real isolated; P6/U09/monitor fixtures'})+'\n')
        return result

with tempfile.TemporaryDirectory(prefix='u20-browser-',dir=ROOT/'.local') as temporary:
    root=Path(temporary)
    (root/'web/shared').mkdir(parents=True)
    (root/'web/features').mkdir()
    shutil.copy(I0/'index.html',root/'index.html')
    for name in ('shell','styles'):
        shutil.copytree(I0/'web'/name,root/'web'/name)
    shutil.copytree(I0/'web/shared/ui',root/'web/shared/ui')
    shutil.copy(I0/'web/shared/http.js',root/'web/shared/http.js')
    shutil.copytree(ROOT/'web/features/workshop_deliver',root/'web/features/workshop_deliver')
    shutil.copytree(ROOT/'web/shared/workshop',root/'web/shared/workshop')
    (root/'web/shell/feature-registry.generated.js').write_text("export const featureEntries=[{id:'workshop_deliver',owner:'U20',load:()=>import('../features/workshop_deliver/feature.js')}];\n")
    fixture="""<script type="module">
while (!window.ui26?.ready) await new Promise(r=>setTimeout(r,20));
const ctx=window.ui26.ctx;
ctx.prototype.set('TASKS',[{id:'t1',name:'U20 隔离交付验证',owner:'w1',at:4,ts:[],arts:[]}]);
ctx.prototype.set('view','c0');ctx.prototype.set('panelSub','tk:t1');
ctx.prototype.call('renderPanel');ctx.prototype.call('openPanel');
</script>"""
    index=(root/'index.html').read_text()
    (root/'index.html').write_text(index.replace('</body>',fixture+'</body>'))
    app=App(root=root,fixture=True,services={'workshop_control':ControlPort(),'workshop_deliver_repo_id':'r'})
    app.set_auth_provider(lambda request:fx.identity)
    route.register(app)
    app.features.append('workshop_deliver')
    server=create_server(app,18500)
    print('U20 isolated browser host http://127.0.0.1:18500',flush=True)
    try:server.serve_forever(poll_interval=.1)
    except KeyboardInterrupt:pass
    finally:server.server_close();fx.doCleanups()
