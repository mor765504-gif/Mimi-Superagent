"""Run actual imported shell + U21 owner DOM actions in isolated headless Chrome.

The HTTP data in this check is explicitly a fixture, not domain persistence.
No Playwright install, external network, existing browser profile, or root edits.
"""
import base64
import json
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[3]
I0 = ROOT.parent / 'I0'
OUT = ROOT / 'tests/features/workshop_flags/evidence'
OUT.mkdir(exist_ok=True)

def module(path):
    return 'data:text/javascript;base64,' + base64.b64encode(path.read_bytes()).decode()

html = (I0 / 'index.html').read_text()
html = html.replace('<link rel="stylesheet" href="/web/styles/base.css">', '<style>' + (I0 / 'web/styles/base.css').read_text() + '</style>')
script = r'''
import {mountPrototype} from 'PROTOTYPE';
import feature from 'FEATURE';
const events=new Map(), actions=feature.actions, errors=[];
let prototype, pending=Promise.resolve(),writes=[];
const item={incident_id:'browser-incident',task_id:'真实任务标识',attempt_id:'真实尝试标识',kind:'PRODUCT_DEFECT',claim:'证据报告需复核',
 evidence_refs:['e-browser'],evidence:[{evidence_id:'e-browser',outcome:'FAIL',output_refs:['可回读证据']}],version:0,current:null,history:[],effects:{}};
const ctx={root:document.querySelector('#app'),slots:Object.fromEntries([...document.querySelectorAll('[id]')].map(n=>[n.id,n])),
 fixture:true,auth:{authenticated:true,principal:'browser-fixture'},
 on:(name,fn)=>{const f=events.get(name)||[];f.push(fn);events.set(name,f);return ()=>{};},emit:(name,data)=>(events.get(name)||[]).forEach(fn=>fn(data)),
 prototype:{get:name=>prototype.get(name),set:(name,v)=>prototype.set(name,v),call:(name,...args)=>prototype.call(name,...args)},
 route:async(name,p)=>{if(!actions[name])return false;await actions[name](p,ctx);return true;},
 routeSync:(name,p)=>{if(!actions[name])return false;pending=Promise.resolve(actions[name](p,ctx)).catch(e=>errors.push(e.message));return true;},
 http:async(path,options)=>{
  if (!options) return {incidents:[structuredClone(item)]};
  writes.push(options.body);
  const d={decision_ref:'browser-decision-'+(item.version+1),version:item.version+1,author_ref:'browser-fixture',created_at:123,
    action:options.body.action||'correct',supersedes:options.body.supersedes,reason:options.body.reason};
  item.version++;item.current=d;item.history.push(d);
  if(d.action==='redo') item.effects[d.decision_ref]={status:'unknown'};
  return {decision:d};
 },ui:{toast:text=>errors.push(text)}};
ctx.dispatch=(name,p)=>actions[name]?actions[name](p,ctx):prototype.action(name,p);
const assert=(v,m)=>{if(!v)throw new Error(m);};
try{
 prototype=mountPrototype(ctx);
 await feature.mount(ctx);
 prototype.call('go','c0');
 document.querySelector('[data-act="workers"]').click();await new Promise(r=>setTimeout(r,20));
 const banner=document.createElement('div');banner.className='shell-mode';banner.textContent='U21 · FIXTURE 浏览器动作验证';document.body.append(banner);
 ctx.emit('shell:render-panel');
 assert(document.querySelector('[data-u21]'),'owner flags mounted');
 const panel=document.querySelector('#panel');assert(panel.getBoundingClientRect().width>250&&getComputedStyle(panel).visibility!=='hidden','worker panel visible');
 const click=async selector=>{document.querySelector(selector).click();await new Promise(r=>setTimeout(r,10));await pending;};
 await click('[data-u21] [data-act="flag-ev"]');
 assert(document.querySelector('[data-u21] ul').textContent.includes('e-browser'),'evidence expands');
 await click('[data-u21] [data-v="redo"]');
 assert(document.querySelector('[data-u21]').textContent.includes('重派结果未知'),'unknown receipt shown');
 assert(!document.querySelector('[data-u21]').textContent.includes('带着证据重做'),'no false execution claim');
 await click('[data-u21] [data-act="flag-undo"]');
 assert(item.history[1].supersedes==='browser-decision-1','supersedes');
 assert(document.querySelector('[data-u21] [data-v="ok"]'),'reopened action');
 await click('[data-u21] [data-v="ok"]');
 assert(item.current.action==='ok','ok button writes');
 assert(document.querySelector('[data-u21]').textContent.includes('browser-decision-3'),'decision ref visible');
 assert(document.querySelector('[data-act="wfilter"]'),'worker layout preserved');
 assert(document.querySelector('svg'),'mascot/symbols retained');
 assert(errors.length===0,errors.join(';'));
 const result=document.createElement('pre');result.id='u21-result';result.hidden=true;result.textContent=JSON.stringify({status:'PASS',level:'browser-fixture',writes:writes.length,history:item.history});document.body.append(result);
}catch(error){const result=document.createElement('pre');result.id='u21-result';result.hidden=true;result.textContent=JSON.stringify({status:'FAIL',message:error.stack,errors});document.body.append(result);}
'''.replace('PROTOTYPE',module(I0/'web/shell/prototype.js')).replace('FEATURE',module(ROOT/'web/features/workshop_flags/feature.js'))
html = html.replace('<script type="module" src="/web/shell/main.js"></script>', '<script type="module">' + script + '</script>')
with tempfile.TemporaryDirectory(prefix='u21-browser-') as temp:
    page=Path(temp)/'check.html';page.write_text(html)
    command=['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome','--headless','--disable-gpu','--no-first-run',
             '--no-default-browser-check','--disable-background-networking','--disable-component-update',
             '--user-data-dir='+str(Path(temp)/'profile'),'--window-size=1440,1100','--virtual-time-budget=5000',
             '--screenshot='+str(OUT/'browser.png'),'--dump-dom',page.as_uri()]
    result=subprocess.run(command,capture_output=True,text=True,timeout=40)
    excerpt=re.search(r'<section data-u21="flags">.*?</section>',result.stdout,re.S)
    (OUT/'browser-dom.html').write_text('<!-- Observed U21 fixture DOM excerpt -->\n'+(excerpt.group(0) if excerpt else 'No flag section observed'))
    (OUT/'browser-stderr.log').write_text(result.stderr)
    print('Chrome exit:',result.returncode)
    match=re.search(r'<pre id="u21-result"[^>]*>(.*?)</pre>',result.stdout,re.S)
    if not match:
        raise SystemExit('No observed browser result: see browser-stderr.log')
    from html import unescape
    observed=json.loads(unescape(match.group(1)))
    observed['chrome_exit']=result.returncode
    observed['process_status']='PASS' if result.returncode==0 else 'FAIL'
    (OUT/'browser-result.json').write_text(json.dumps(observed,ensure_ascii=False,indent=2))
    print(json.dumps(observed,ensure_ascii=False))
    raise SystemExit(0 if result.returncode==0 and observed['status']=='PASS' else 1)
