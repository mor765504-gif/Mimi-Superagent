"""Actual Chrome DOM -> I0 HTTP/App -> U21 -> native socket/Core -> U18.

Only host routing/identity and canonical input events are test bindings. No HTTP
business fixture. Real U17 routing and deployed authorization remain separate.
Uses assigned loopback ports 18510/18519 and a disposable Chrome profile.
"""
import base64
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[3]
I0 = ROOT.parent / 'I0'
BACKEND = ROOT / '.local/backend'
OUT = ROOT / 'tests/features/workshop_flags/evidence/attempt2'
sys.path[:0] = [str(BACKEND), str(BACKEND / 'core/tests'), str(I0)]
import test_ui26_workshop_flags as fixture
from server.app import App, create_server
from server.shared.transport import ApiError
from engineering.parallel_control.runners import RunnerBinding
from engineering.parallel_control.service import ControlClient
from engineering.parallel_control.supervisor import Supervisor
from engineering.parallel_control.ui26_workshop_flags import WorkshopFlagsControlService, WorkshopFlagsClient, U18RedoPort


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def module(path):
    return 'data:text/javascript;base64,' + base64.b64encode(path.read_bytes()).decode()


SCRIPT = r'''
import {mountPrototype} from 'PROTOTYPE';
import {http} from 'HTTP';
import feature from 'FEATURE';
const events=new Map(),errors=[],requests=[];
let prototype,pending=Promise.resolve();
const ctx={root:document.querySelector('#app'),slots:Object.fromEntries([...document.querySelectorAll('[id]')].map(n=>[n.id,n])),
 fixture:false,auth:{authenticated:true,principal:'c0'},
 on:(name,fn)=>{const f=events.get(name)||[];f.push(fn);events.set(name,f);return ()=>{};},
 emit:(name,data)=>(events.get(name)||[]).forEach(fn=>fn(data)),
 prototype:{get:name=>prototype.get(name),set:(name,v)=>prototype.set(name,v),call:(name,...args)=>prototype.call(name,...args)},
 route:(name,p)=>{if(!feature.actions[name])return false;pending=Promise.resolve(feature.actions[name](p,ctx)).then(()=>true).catch(e=>{errors.push({message:e.message,code:e.code,status:e.status});return true;});return pending;},
 routeSync:(name,p)=>{if(!feature.actions[name])return false;pending=Promise.resolve(feature.actions[name](p,ctx)).catch(e=>errors.push({message:e.message,code:e.code,status:e.status}));return true;},
 http:async(path,options)=>{if(options)requests.push({path,body:options.body});return http(path,options);},ui:{toast:()=>{}}};
ctx.dispatch=(name,p)=>feature.actions[name]?feature.actions[name](p,ctx):prototype.action(name,p);
const assert=(value,message)=>{if(!value)throw new Error(message);};
const pause=()=>new Promise(r=>setTimeout(r,20));
const data=async()=> (await http('/api/features/workshop_flags/decisions?incident_id=incident-1'));
const click=async selector=>{const button=document.querySelector(selector);assert(button,'visible control '+selector);button.click();await pause();await pending;};
try {
 prototype=mountPrototype(ctx);await feature.mount(ctx);prototype.call('go','c0');
 document.querySelector('[data-act="workers"]').click();await pause();ctx.emit('shell:render-panel');
 // I0 normal mode (prototype.js:900-917) renders unavailable-service links,
 // whereas fixture mode renders wfilter controls. Compare the ACTUAL normal
 // controls across U21 actions instead of assuming fixture worker data exists.
 const workerControls=()=>[...document.querySelectorAll('#p-body > button.item')].map(n=>n.outerHTML);
 const retainedControls=workerControls();assert(retainedControls.length>0,'normal-mode worker navigation exists');
 const banner=document.createElement('div');banner.className='shell-mode';banner.textContent='U21 · 隔离 Core/U18 组合验证';document.body.append(banner);
 const scoped='[data-u21-incident="incident-1"] ';
 const initial=await data(),ref=initial.current.decision_ref;
 assert(initial.effects[ref].status==='unknown','real lost acknowledgement is unknown');
 await click(scoped+'[data-act="flag-undo"]');
 let corrected=await data();assert(corrected.current.action==='correct' && corrected.current.supersedes===ref,'real append-only correction');
 const retry=document.querySelector(scoped+'[data-act="flag-redo-retry"]');
 assert(retry?.dataset.decisionRef===ref && retry.getBoundingClientRect().height>0,'historical recovery visible after correction');
 await click(scoped+'[data-v="redo"]');
 assert(errors.length===1 && errors[0].status===409 && errors[0].code==='REDO_UNRESOLVED','fresh redo rejected through real HTTP');
 assert(document.querySelector(scoped+'[role="alert"]').textContent.includes(ref),'specific recovery error visible');
 assert((await data()).version===2,'blocked redo does not append history');
 await click(scoped+'[data-act="flag-redo-retry"]');
 let recovered=await data();
 for(let n=0;n<50 && recovered.effects[ref].status!=='accepted';n++){
  await pause();await click(scoped+'[data-act="flag-redo-retry"]');recovered=await data();
 }
 assert(recovered.effects[ref].status==='accepted','same original redo recovered');
 assert(recovered.current.action==='correct' && recovered.version===2,'recovery does not overwrite correction');
 assert(requests.filter(r=>r.path.endsWith('/redo')).every(r=>r.body.decision_ref===ref),'all recovery calls use original reference');
 assert(!document.querySelector(scoped+'[data-act="flag-redo-retry"]'),'terminal receipt removes completed recovery control');
 assert(JSON.stringify(workerControls())===JSON.stringify(retainedControls) && document.querySelector('svg'),'actual normal-mode worker controls and mascot retained');
 const result=document.createElement('pre');result.id='u21-result';result.hidden=true;
 result.textContent=JSON.stringify({status:'PASS',level:'isolated-browser-Core-U18',ref,requests,errors,projection:recovered});document.body.append(result);
}catch(error){const result=document.createElement('pre');result.id='u21-result';result.hidden=true;result.textContent=JSON.stringify({status:'FAIL',message:error.stack,errors,requests});document.body.append(result);}
'''


class BrowserComposition(fixture.IsolatedFlagsCase):
    def test_historical_recovery_through_actual_browser_http_and_u18(self):
        producer = load('engineering.parallel_control.u21_browser_u18',
            ROOT.parent / 'U18/.local/backend/engineering/parallel_control/ui26_workshop_redo.py')
        feature = load('u21_browser_feature', ROOT / 'server/features/workshop_flags/feature.py')
        binding = RunnerBinding(runner_ref='runner', argv=(sys.executable, '-c',
            "import os,time; from pathlib import Path\nwhile not Path(str(os.getpid())+'.exit').exists(): time.sleep(.02)"),
            cwd=self.root, model_id='isolated-local-runner', effort='high', cancel_grants=('cancel',))
        supervisor = Supervisor(self.root / 'processes', bindings=(binding,))
        service = WorkshopFlagsControlService(self.store, self.store.root / 'browser.sock', self.authority).start()
        native = ControlClient(service.socket_path, self.authority.bind_channel('c0'))
        client = WorkshopFlagsClient(native, 'c0')
        identity = {'authenticated':True,'principal':'c0'}
        redo = producer.WorkshopRedo(client=native, supervisor=supervisor, repo_id='r', journal_root=self.root / 'redo',
            cancel_grant='cancel', confirm_exit=self.authority.confirm_exit,
            authorize=lambda ident, op, task:ident.get('principal')=='c0')
        real_call, lost = redo.call, threading.Event()
        def lose_ack(operation, payload, ident):
            result = real_call(operation, payload, ident)
            if result.get('status') == 'started' and not lost.is_set():
                lost.set()
                raise TimeoutError('browser composition: dropped real start acknowledgement')
            return result
        redo.call = lose_ack
        service.flags.redo = U18RedoPort(self.store, redo, runner_for=lambda task, ctx:'runner')
        http_server = None
        try:
            first = client.call('record_ui_decision', dict(request_key='browser-real', incident_id='incident-1',
                action='redo', expected_version=0), identity)
            ref = first['decision']['decision_ref']
            deadline = time.monotonic() + 10
            while not lost.is_set() and time.monotonic() < deadline:
                client.call('resume_ui_redo', {'decision_ref':ref}, identity)
                time.sleep(.05)
            self.assertTrue(lost.is_set())
            while ref in service.flags._scheduled_effects and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertEqual(client.call('read_ui_decisions', {'incident_id':'incident-1'}, identity)['effects'][ref]['status'], 'unknown')
            before = native.snapshot('r')
            journal = next((self.root / 'redo').glob('*.json'))
            journal_before = journal.read_bytes()

            class IsolatedHostBinding:
                def call(inner, operation, payload, ident):
                    if payload.get('repo_id') != 'r':
                        raise ApiError(403, 'DENIED', 'isolated host repository mismatch')
                    return client.call(operation, {k:v for k,v in payload.items() if k != 'repo_id'}, ident)

            page_root = self.root / 'pages'
            page_root.mkdir()
            html = (I0 / 'index.html').read_text().replace('<link rel="stylesheet" href="/web/styles/base.css">',
                '<style>' + (I0 / 'web/styles/base.css').read_text() + '</style>')
            script = SCRIPT.replace('PROTOTYPE', module(I0 / 'web/shell/prototype.js')).replace('HTTP',
                module(I0 / 'web/shared/http.js')).replace('FEATURE', module(ROOT / 'web/features/workshop_flags/feature.js'))
            html = html.replace('<script type="module" src="/web/shell/main.js"></script>', '<script type="module">' + script + '</script>')
            (page_root / 'index.html').write_text(html)
            app = App(root=page_root, services={'workshop_control':IsolatedHostBinding(), 'workshop_flags_repo_id':'r'})
            app.set_auth_provider(lambda req:identity)
            feature.register(app)
            http_server = create_server(app, port=18510)
            threading.Thread(target=http_server.serve_forever, daemon=True).start()
            command = ['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', '--headless', '--disable-gpu',
                '--no-first-run', '--no-default-browser-check', '--disable-background-networking', '--disable-component-update',
                '--disable-sync', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost',
                '--user-data-dir='+str(self.root / 'chrome-profile'), '--remote-debugging-address=127.0.0.1',
                '--remote-debugging-port=18519', '--window-size=1440,1100', 'http://127.0.0.1:18510/']
            with (OUT / 'browser-composition-stderr.log').open('w') as stderr:
                chrome = subprocess.Popen(command, stdout=stderr, stderr=stderr)
                try:
                    result = subprocess.run(['/Users/run176504/.local/node/bin/node',
                        str(ROOT / 'tests/features/workshop_flags/browser-cdp.mjs'), '18519', str(OUT)],
                        capture_output=True,text=True,timeout=35)
                    (OUT / 'browser-cdp.log').write_text(result.stdout + result.stderr)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    chrome.wait(timeout=10)
                    self.assertEqual(chrome.returncode, 0)
                finally:
                    if chrome.poll() is None:
                        chrome.terminate()
                        chrome.wait(timeout=10)
            (OUT / 'browser-command.json').write_text(json.dumps({'command':command,'exit':chrome.returncode,
                'cdp_exit':result.returncode},indent=2)+'\n')
            observed = json.loads((OUT / 'browser-composition-result.json').read_text())
            self.assertEqual(observed['status'], 'PASS', observed)
            after = native.snapshot('r')
            self.assertEqual(after.attempts, before.attempts)
            self.assertEqual(after.tasks, before.tasks)
            self.assertEqual(len(after.attempts), 1)
            self.assertEqual(journal.read_bytes(), journal_before)
            self.assertEqual(len(list((self.root / 'redo').glob('*.json'))), 1)
            print('Chrome/Core/U18: corrected unknown -> rejected fresh redo -> visible original recovery; one unchanged attempt/journal')
        finally:
            if http_server:
                http_server.shutdown()
                http_server.server_close()
            for attempt in native.snapshot('r').attempts:
                observed = supervisor.reconcile(attempt.attempt_id)
                if observed.process_ref and not observed.confirmed_terminal:
                    (self.root / (str(observed.process_ref.pid) + '.exit')).touch()
                    deadline = time.monotonic() + 8
                    while not supervisor.reconcile(attempt.attempt_id).confirmed_terminal:
                        if time.monotonic() >= deadline:
                            print('browser cleanup observation=' + repr(supervisor.reconcile(attempt.attempt_id)))
                        self.assertLess(time.monotonic(), deadline, 'browser isolated runner cleanup')
                        time.sleep(.03)
            service.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
