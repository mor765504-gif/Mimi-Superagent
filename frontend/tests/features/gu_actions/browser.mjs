import { spawn } from 'node:child_process';
import { mkdtemp, writeFile, mkdir } from 'node:fs/promises';
import assert from 'node:assert/strict';
import path from 'node:path';
const out=path.resolve('tests/features/gu_actions/browser-evidence');await mkdir(out,{recursive:true});
const processes=[];let socket;const checks=[];
const delay=ms=>new Promise(r=>setTimeout(r,ms));
function start(cmd,args){const p=spawn(cmd,args,{stdio:['ignore','pipe','pipe']});processes.push(p);let log='';p.stdout.on('data',b=>log+=b);p.stderr.on('data',b=>log+=b);p.on('error',e=>log+=e.message);return ()=>log}
async function wait(url){for(let i=0;i<150;i++){try{const r=await fetch(url);if(r.ok)return r}catch{}await delay(100)}throw Error('Timed out '+url)}
let hostLog,chromeLog;
try{
 hostLog=start('python3',['tests/features/gu_actions/browser_host.py']);await wait('http://127.0.0.1:18440/api/health');
 const profile=await mkdtemp('/tmp/u14-chrome-');
 chromeLog=start(process.env.CHROME_BIN||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',['--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only','--password-store=basic','--use-mock-keychain','--remote-debugging-port=18449',`--user-data-dir=${profile}`,'about:blank']);
 await wait('http://127.0.0.1:18449/json/version');
 const pages=await(await fetch('http://127.0.0.1:18449/json/list')).json();socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
 await new Promise((r,j)=>{socket.addEventListener('open',r,{once:true});socket.addEventListener('error',j,{once:true})});
 let id=0;const pending=new Map();socket.addEventListener('message',e=>{const m=JSON.parse(e.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result)}});
 const cdp=(method,params={},sessionId)=>new Promise((resolve,reject)=>{const key=++id;pending.set(key,{resolve,reject});socket.send(JSON.stringify({id:key,method,params,...(sessionId?{sessionId}:{})}))});
 const evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value};
 await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
 await cdp('Runtime.enable');await cdp('Page.enable');await cdp('Network.enable');await cdp('Network.setBlockedURLs',{urls:['https://*']});
 await cdp('Page.navigate',{url:'http://127.0.0.1:18440/'});
 for(let i=0;i<100;i++){if(await evaluate('window.ui26?.ready'))break;await delay(100)}
 assert.deepEqual(await evaluate('window.ui26.failed'),[]);
 await evaluate(`(async()=>{const x=await(await fetch('/api/features/gu_actions/test/state')).json(),ctx=ui26.ctx;ctx.prototype.get('THREADS').mimi=[{id:'m14',message_id:'m14',session_id:'s14',who:'mimi',t:'U14 fixture',text:x.record.text,ui:{}}];ctx.emit('genui:restore',x.record);ctx.prototype.call('renderThread');return true})()`);
 const check=async(name,expr)=>{assert.equal(await evaluate(expr),true,name);checks.push({name,status:'PASS'})};
 const selector='[data-gu-block]';
 await check('actual U13 native controls and sandboxed App mounted',`!!document.querySelector('${selector} input[type=range]') && document.querySelector('iframe.gu-app').getAttribute('sandbox')==='allow-scripts'`);
 await check('Slider Choice Checklist persist via real HTTP adapter/Core and click reads new state',`(async()=>{const ctx=ui26.ctx;for(const [sel,act,value]of [['[data-gu-slider]','gu:slider',4],['[data-act=gu-pick][data-v=深入]','gu-pick','深入'],['[data-act=gu-tick][data-i="0"]','gu-tick',undefined]]){const el=document.querySelector('${selector} '+sel);await ctx.dispatch(act,{element:el,dataset:{...el.dataset},value})}const x=await(await fetch('/api/features/gu_actions/test/state')).json(),b=x.record.blocks[0];return b.state.hours===4&&b.state.mode==='深入'&&b.state.__cl.todo[0]===true&&b.state_revision===3})()`);
 const targets=await cdp('Target.getTargets');
 const frameTarget=targets.targetInfos.find(t=>t.type==='iframe');
 assert.ok(frameTarget,'sandbox App has actual out-of-process browsing context');
 const frameId=frameTarget.targetId;
 const {sessionId:frameSession}=await cdp('Target.attachToTarget',{targetId:frameId,flatten:true});
 await cdp('Runtime.enable',{},frameSession);
 const frameEval=async expression=>{const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true},frameSession);if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value};
 assert.equal(await frameEval(`(()=>{document.querySelector('#local').click();return document.querySelector('#local').textContent})()`),'1');
 await check('App cannot read parent DOM or host dispatch',`document.querySelector('iframe.gu-app').sandbox.value==='allow-scripts'`);
 assert.equal(await frameEval(`(()=>{try{parent.document.querySelector('#app');return false}catch(e){return e.name==='SecurityError'}})()`),true);checks.push({name:'opaque App parent access throws SecurityError',status:'PASS'});
 const frameBefore=frameId;
 await evaluate(`ui26.ctx.prototype.call('renderThread');true`);
 const frameAfter=(await cdp('Target.getTargets')).targetInfos.find(t=>t.type==='iframe').targetId;assert.equal(frameAfter,frameBefore);
 assert.equal(await frameEval(`document.querySelector('#local').textContent`),'1');checks.push({name:'ordinary thread redraw retains actual iframe context and local state',status:'PASS'});
 await check('forged height from parent ignored',`(()=>{const f=document.querySelector('iframe.gu-app'),h=f.style.height;dispatchEvent(new MessageEvent('message',{source:window,data:{gu:'h',h:600}}));return f.style.height===h})()`);
 await frameEval(`parent.postMessage({gu:'h',h:300},'*');true`);await delay(100);
 await check('own iframe resize accepted',`document.querySelector('iframe.gu-app').style.height==='300px'`);
 await check('copy failure shown truthfully and creates zero turns',`(async()=>{Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async()=>{throw Error('fixture clipboard denied')}}});const b=[...document.querySelectorAll('${selector} [data-act=gu-btn]')].find(b=>b.textContent==='复制计划');try{await ui26.ctx.dispatch('gu-btn',{element:b,dataset:{...b.dataset}})}catch(e){}const x=await(await fetch('/api/features/gu_actions/test/state')).json();return x.sends.length===0&&document.querySelector('#shell-status').textContent.includes('复制失败')})()`);
 await check('copy content uses current state without send',`(async()=>{window.copied=[];Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async text=>copied.push(text)}});const b=[...document.querySelectorAll('${selector} [data-act=gu-btn]')].find(b=>b.textContent==='复制计划');await ui26.ctx.dispatch('gu-btn',{element:b,dataset:{...b.dataset}});return copied[0]==='复制 4 小时'})()`);
 await check('source plain tab and message copy preserve real action meanings',`(async()=>{const ctx=ui26.ctx,m=ctx.prototype.get('THREADS').mimi[0];m.ui.show=true;await ctx.dispatch('gu-tab',{dataset:{sessionId:'s14',messageId:'m14',v:'plain'}});const shown=document.querySelector('.gu-src pre')?.textContent;await ctx.dispatch('m-copy',{id:'m14'});const x=await(await fetch('/api/features/gu_actions/test/state')).json();return shown.includes('按 4 小时 / 深入 / 1 项安排')&&copied.at(-1).includes('复制 4 小时')&&x.sends.length===0})()`);
 await check('double turn sends exactly once to original native session with bound state',`(async()=>{ui26.ctx.prototype.set('view','g2');const b=[...document.querySelectorAll('${selector} [data-act=gu-btn]')].find(b=>b.textContent==='制定计划'),p={element:b,dataset:{...b.dataset}};await Promise.all([ui26.ctx.dispatch('gu-btn',p),ui26.ctx.dispatch('gu-btn',p)]);const x=await(await fetch('/api/features/gu_actions/test/state')).json();return x.sends.length===1&&x.sends[0].message.includes('按 4 小时 / 深入 / 1 项安排')&&x.sends[0].message.includes('"hours":4')})()`);
 await check('channel route contains command and copy, not button label command',`(async()=>{const x=await(await fetch('/api/features/gu_actions/plain?session_id=s14&message_id=m14')).json();return x.text.includes('按 4 小时 / 深入 / 1 项安排')&&x.text.includes('复制 4 小时')&&!x.text.includes('可以回我：「制定计划」')})()`);
 // Reload actual page, restore the persisted record, and click same action; server dedup survives frontend loss.
 await cdp('Page.reload');for(let i=0;i<100;i++){if(await evaluate('window.ui26?.ready'))break;await delay(100)}
 await check('reload state/action identity restored from actual Core; no second ordinary turn',`(async()=>{const x=await(await fetch('/api/features/gu_actions/test/state')).json(),ctx=ui26.ctx;ctx.prototype.get('THREADS').mimi=[{id:'m14',message_id:'m14',session_id:'s14',who:'mimi',t:'U14 fixture',text:x.record.text,ui:{}}];ctx.emit('genui:restore',x.record);ctx.prototype.call('renderThread');const b=[...document.querySelectorAll('${selector} [data-act=gu-btn]')].find(b=>b.textContent==='制定计划');await ctx.dispatch('gu-btn',{element:b,dataset:{...b.dataset}});const after=await(await fetch('/api/features/gu_actions/test/state')).json();return after.sends.length===1&&document.querySelector('${selector} input').value==='4'})()`);
 await delay(350);await evaluate(`document.querySelector('#scroll').scrollTop=0;true`);
 const shot=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(path.join(out,'actions.png'),Buffer.from(shot.data,'base64'));
 const report={status:'PASS',stage:'isolated_composed_browser',evidence_level:'actual I0 shell/U13 renderer/U14 adapter/Core temp DB; native Hermes and clipboard explicit fixtures',checks};await writeFile(path.join(out,'report.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report,null,2));
}catch(error){await writeFile(path.join(out,'report.json'),JSON.stringify({status:'FAIL',checks,error:error.stack},null,2));console.error(error);process.exitCode=1}
finally{socket?.close();for(const p of processes.reverse())p.kill('SIGTERM');await writeFile(path.join(out,'host.log'),hostLog?.()||'');await writeFile(path.join(out,'chrome.log'),chromeLog?.()||'')}
