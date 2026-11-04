// Only an owned ephemeral Chrome group/profile; actual recovered application UI.
import {spawn} from 'node:child_process';
import {mkdtemp,readFile,writeFile,rm} from 'node:fs/promises';
import {setTimeout as delay} from 'node:timers/promises';
const [url,tokenPath,screenshot]=process.argv.slice(2);
const profile=await mkdtemp('/tmp/u26-abrupt-chrome-');
const child=spawn(process.env.CHROME_BIN||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',[
 '--headless=new','--disable-gpu','--no-first-run','--no-default-browser-check',
 '--disable-background-networking','--disable-component-update','--disable-sync',
 '--disable-extensions','--disable-default-apps','--no-pings',
 '--disable-domain-reliability','--disable-client-side-phishing-detection',
 '--metrics-recording-only','--password-store=basic','--use-mock-keychain',
 '--disable-features=MediaRouter,OptimizationHints,AutofillServerCommunication',
 '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1, EXCLUDE [::1]',
 '--proxy-server=direct://','--proxy-bypass-list=*',
 '--remote-debugging-port=0','--user-data-dir='+profile,'about:blank'
],{detached:true,stdio:'ignore',env:{...Object.fromEntries(['PATH','LANG','LC_ALL','TZ','TMPDIR'].filter(k=>process.env[k]).map(k=>[k,process.env[k]])),HOME:profile}});
let socket, result;
const absoluteDeadline=Date.now()+30000;
const until=async(fn,ms=15000,enforceGlobal=true)=>{const deadline=enforceGlobal?Math.min(Date.now()+ms,absoluteDeadline):Date.now()+ms;while(Date.now()<deadline){try{const r=await fn();if(r)return r;}catch{}await delay(80);}throw Error('condition deadline');};
try {
 const port=await until(async()=>Number((await readFile(profile+'/DevToolsActivePort','utf8')).split('\n')[0]));
 const pages=await (await fetch(`http://127.0.0.1:${port}/json/list`,{signal:AbortSignal.timeout(2000)})).json();
 socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
 await new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(Error('websocket deadline')),3000);socket.onopen=()=>{clearTimeout(timer);resolve();};socket.onerror=reject;});
 let id=0;const pending=new Map();
 socket.onmessage=event=>{const m=JSON.parse(event.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);if(p)m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}};
 const cdp=(method,params={})=>new Promise((resolve,reject)=>{const key=++id;const timer=setTimeout(()=>{pending.delete(key);reject(Error('CDP deadline '+method));},3000);pending.set(key,{resolve:r=>{clearTimeout(timer);resolve(r);},reject:e=>{clearTimeout(timer);reject(e);}});socket.send(JSON.stringify({id:key,method,params}));});
 const evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
 await cdp('Network.enable');await cdp('Network.setBlockedURLs',{urls:['https://*']});
 await cdp('Network.setCookie',{name:'ui26_test_session',value:(await readFile(tokenPath,'utf8')).trim(),url,httpOnly:true,sameSite:'Strict'});
 await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
 await cdp('Page.navigate',{url});
 await until(()=>evaluate('window.ui26?.ready===true'));
 if(await evaluate("document.querySelector('#mimi-overview')?.open===true")) {
   await evaluate("document.querySelector('#overview-enter').click();true");
 }
 await evaluate("window.ui26.ctx.dispatch('view',{id:'mimi'}).then(()=>true)");
 await evaluate("window.ui26.ctx.dispatch('panel',{}).then(()=>true)");
 await evaluate("window.ui26.ctx.dispatch('tracking-refresh',{}).then(()=>true)");
 await until(()=>evaluate("[...document.querySelectorAll('[data-track-row]')].some(t=>t.textContent.includes('Dualhost bounded-recovery-durable'))"));
 await evaluate("[...document.querySelectorAll('[data-track-row]')].find(t=>t.textContent.includes('Dualhost bounded-recovery-durable')).querySelector('[data-act=track-details]').click();true");
 await until(()=>evaluate("!!document.querySelector('[data-act=tracking-confirm-read][data-id]')"));
 const taskDetails=await evaluate("!!document.querySelector('[data-mimi-tasks]').textContent.includes('done')");
 if(!taskDetails)throw Error('actual retained task details not usable');
 // Read actual persisted task through the recovered authenticated browser context.
 const retained=await evaluate("fetch('/api/features/mimi_tasks/items').then(r=>r.json()).then(r=>r.items.some(t=>t.title==='Dualhost bounded-recovery-durable'))");
 if(!retained)throw Error('retained task missing in browser');
 const usable=await evaluate("!!document.querySelector('#app') && !document.querySelector('#app').inert && !!window.ui26.ctx.dispatch");
 if(!usable)throw Error('workspace not usable');
 await evaluate("document.querySelector('[data-track-row]').scrollIntoView({block:'center'});true");
 const shot=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(screenshot,Buffer.from(shot.data,'base64'));
 result={ready:true,workspace_usable:usable,retained_task_from_browser:retained,retained_task_rendered_and_details_opened:taskDetails,chat_scope:"observed HTTP 503 in session area; chat usability not accepted",screenshot};
} finally {
 socket?.close();
 const exited=child.exitCode!==null||child.signalCode!==null?Promise.resolve():new Promise(resolve=>child.once('exit',resolve));
 try{process.kill(-child.pid,'SIGKILL');}catch(e){if(e.code!=='ESRCH')throw e;}
 await exited;
 await until(()=>{try{process.kill(-child.pid,0);return false;}catch(e){if(e.code==='ESRCH')return true;throw e;}},5000,false);
 await rm(profile,{recursive:true});
}

console.log(JSON.stringify({...result,chrome_group_gone:true,chrome_profile_removed:true}));
