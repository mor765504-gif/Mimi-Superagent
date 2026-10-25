"""Attempt 2: actual Git crash recovery through original I0 shell and U20 DOM.
Disposable Git/P1/P3/P6; U19 acceptance, U09 and monitor remain fixtures.
"""
from pathlib import Path
import shutil
import tempfile
import json
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from test_contract import ROOT, I0, backend_tests, route, App
from server.app import create_server
import subprocess
from unittest.mock import patch
sys.path.insert(0,str(ROOT/'.local/backend/tests/ui26/workshop_deliver'))
from isolated_git_acceptance import IsolatedGitAcceptance

case=IsolatedGitAcceptance('test_crash_after_cas_before_receipt_recovers_same_op_without_second_effect')
case.setUp()
fx=case.fx
case.readback_available=False
launches=[]
original_popen=subprocess.Popen
prefix="import os,subprocess\n_run=subprocess.run\ndef interrupted(*args,**kwargs):\n r=_run(*args,**kwargs)\n if 'update-ref' in args[0] and r.returncode==0: os._exit(91)\n return r\nsubprocess.run=interrupted\n"
def crash_driver(argv,*args,**kwargs):
    if tuple(argv)==fx.action.argv:
        launches.append(fx.run.run_id)
        argv=(*argv[:2],prefix+argv[2],*argv[3:])
    return original_popen(argv,*args,**kwargs)
patcher=patch('subprocess.Popen',side_effect=crash_driver);patcher.start()
# First execution intentionally loses readback; query restores it, never relaunches.
fx.can_read=False
class ControlPort:
    def call(self,operation,payload,identity):
        if operation=='delivery.reconcile' and not case.readback_available:
            case.restart_host();case.readback_available=True
        result=fx.delivery.call(operation,payload,identity)
        count=launches
        with (ROOT/'tests/features/workshop_deliver/attempt2/browser-git-http-complete.jsonl').open('a') as out:
            out.write(json.dumps({'operation':operation,'state':result.get('state'),'op_id':result.get('op_id'),
                                  'launch_count':len(count),'evidence_level':'actual disposable Git/P1/P3/P6; U19/U09/monitor fixtures'})+'\n')
        return result

with tempfile.TemporaryDirectory(prefix='u20-browser-',dir='/tmp') as temporary:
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
ctx.prototype.call('go','c0');ctx.prototype.set('panelSub','tk:t1');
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
    finally:server.server_close();patcher.stop();case.doCleanups()
