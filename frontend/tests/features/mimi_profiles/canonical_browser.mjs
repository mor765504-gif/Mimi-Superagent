import {spawn} from 'node:child_process';
import {mkdtemp,writeFile,mkdir} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const repo=fileURLToPath(new URL('../../../../',import.meta.url));
const out=path.join(repo,'.local/canonical-harness-final-browser');await mkdir(out,{recursive:true});
const temp=await mkdtemp(path.join(tmpdir(),'c2-browser-'));
const python=process.env.UI26_PYTHON || 'python3';
const host=spawn(python,[path.join(repo,'frontend/tests/features/mimi_profiles/canonical_browser_host.py')],{env:{PATH:process.env.PATH,HOME:temp},stdio:['ignore','pipe','pipe']});
let logs='';host.stderr.on('data',x=>logs+=x);
const delay=ms=>new Promise(r=>setTimeout(r,ms));
let chrome,socket;const checks=[];
const watchdog=setTimeout(()=>{socket?.close();chrome?.kill('SIGTERM');host.kill('SIGTERM');process.exit(124)},90000);
try{
 const config=await new Promise((resolve,reject)=>{host.stdout.once('data',x=>resolve(JSON.parse(x.toString().trim())));host.once('exit',c=>reject(Error('host exit '+c+' '+logs)));});
 chrome=spawn('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',['--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--password-store=basic','--use-mock-keychain','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1','--remote-debugging-port=18449','--user-data-dir='+path.join(temp,'chrome'),'about:blank'],{stdio:'ignore'});
 let pages;for(let i=0;i<100;i++){try{pages=await(await fetch('http://127.0.0.1:18449/json/list')).json();break;}catch{}await delay(100);}
 socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);await new Promise(r=>socket.addEventListener('open',r,{once:true}));
 let id=0;const pending=new Map();socket.addEventListener('message',e=>{const m=JSON.parse(e.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}});
 const cdp=(method,params={})=>new Promise((resolve,reject)=>{const key=++id;pending.set(key,{resolve,reject});socket.send(JSON.stringify({id:key,method,params}));});
 const ev=async expression=>{const r=await cdp('Runtime.evaluate',{expression:'(async()=>{'+expression+'})()',returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
 const check=async(name,expr)=>{const result=await ev("return "+expr);checks.push({name,result});if(result!==true)throw Error(name+': '+JSON.stringify(result));};
 const ready=async()=>{for(let i=0;i<160;i++){if(await ev('return Boolean(window.ui26?.ready)'))return;await delay(100);}throw Error('UI not ready');};
 const origin=`http://127.0.0.1:${config.port}`;
 await cdp('Network.enable');await cdp('Network.setCookie',{name:'synthetic',value:'yes',url:origin});
 await cdp('Page.enable');await cdp('Emulation.setDeviceMetricsOverride',{width:1280,height:900,deviceScaleFactor:1,mobile:false});await cdp('Page.navigate',{url:origin});await ready();
 await ev("document.querySelector('#overview-close')?.click();window.guEvents=[];ui26.ctx.on('genui:message',r=>guEvents.push({id:r.message_id,native:r.native_identity,status:r.blocks?.[0]?.status,enabled:r.blocks?.[0]?.actions_enabled}));window.sent=await ui26.ctx.dispatch('chat:send',{value:'Canonical UI fixture turn'})");
 await check('live pending then canonical terminal enables structured card',"guEvents.some(r=>r.native==='pending') && guEvents.some(r=>r.native==='verified'&&r.enabled) && !!document.querySelector('[data-gu-block] input[type=range]') && sent.status==='completed'");
 await ev("window.sid=sent.session_id;window.record=(await (await fetch('/api/features/gu_renderer/blocks?session_id='+sid)).json()).records[0];window.mid=record.message_id;window.block=record.blocks[0];window.oldVersion=block.state_revision;const slider=document.querySelector('[data-gu-block] input[type=range]');slider.value='5';slider.dispatchEvent(new Event('input',{bubbles:true}))");
 for(let i=0;i<80;i++){if(await ev("return (await (await fetch('/api/features/gu_renderer/blocks?session_id='+sid)).json()).records[0]?.blocks[0]?.state.hours===5"))break;await delay(100);}
 await check('actual browser slider persists incremented control revision',"(await (await fetch('/api/features/gu_renderer/blocks?session_id='+sid)).json()).records[0].blocks[0].state_revision===oldVersion+1");
 await check('stale control denied',"(await fetch('/api/features/gu_renderer/state',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({session_id:sid,message_id:mid,block_id:block.block_id,name:'hours',value:6,expected_version:oldVersion})})).status===409");
 await check('foreign seat control denied',"(await (async()=>{const other=(await (await fetch('/api/features/mimi_profiles/bindings')).json()).routes.find(r=>r.bot_id==='a3').native_sid;const read=async()=>await (await fetch('/api/features/gu_renderer/blocks?session_id='+other)).json();const before=await read();const response=await fetch('/api/features/gu_renderer/state',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({session_id:other,message_id:mid,block_id:block.block_id,name:'hours',value:6,expected_version:oldVersion+1})});const error=await response.json();return response.status===404 && error.error.code==='BLOCK_NOT_FOUND' && JSON.stringify(await read())===JSON.stringify(before)})())");
 await ev("sessionStorage.setItem('canonical-mid',mid);sessionStorage.setItem('canonical-sid',sid)");
 const priorOrigin=await ev('return performance.timeOrigin');
 await cdp('Page.reload');
 let newDocument=false;
 for(let i=0;i<160;i++){try{if(await ev('return performance.timeOrigin!=='+JSON.stringify(priorOrigin)+' && Boolean(window.ui26?.ready)')){newDocument=true;break;}}catch{}await delay(100);}
 if(!newDocument)throw Error('Reload did not reach a new ready document');
 await ready();
 for(let i=0;i<80;i++){if(await ev("return document.querySelector('[data-gu-block] input[type=range]')?.value==='5'"))break;await delay(100);}
 await check('history reload same canonical row and persisted slider state',"document.querySelector('[data-gu-block] input[type=range]')?.value==='5' && (await (await fetch('/api/features/gu_renderer/blocks?session_id='+sessionStorage.getItem('canonical-sid'))).json()).records[0].message_id===sessionStorage.getItem('canonical-mid')");
 await ev("await ui26.ctx.dispatch('view',{id:'a3'});window.maint=await ui26.ctx.dispatch('chat:send',{value:'Maint canonical UI fixture turn'})");
 await check('maint has isolated canonical live card',"maint.status==='completed' && document.querySelector('[data-gu-block] input[type=range]').value==='2' && (await (await fetch('/api/features/gu_renderer/blocks?session_id='+maint.session_id)).json()).records.length===1");
 await ev("await ui26.ctx.dispatch('view',{id:'mimi'})");
 await check('default slider state survives seat switch without duplicate row',"document.querySelector('[data-gu-block] input[type=range]').value==='5' && (await (await fetch('/api/features/gu_renderer/blocks?session_id='+sessionStorage.getItem('canonical-sid'))).json()).records.length===1");
 const shot=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(path.join(out,'canonical-default.png'),Buffer.from(shot.data,'base64'));
 await writeFile(path.join(out,'checks.json'),JSON.stringify({fixture:true,checks},null,2));console.log(JSON.stringify({checks}));
}finally{clearTimeout(watchdog);await writeFile(path.join(out,'host.log'),logs);socket?.close();chrome?.kill('SIGTERM');host.kill('SIGTERM');}
