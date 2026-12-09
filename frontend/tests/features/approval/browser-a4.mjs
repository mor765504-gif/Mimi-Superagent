import {spawn} from 'node:child_process';
import {mkdtemp,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import assert from 'node:assert/strict';
const out=path.resolve('tests/features/approval'),children=[],logs=[];let socket,report;
const suffix=process.env.A4_LOG_SUFFIX||'';
const start=(cmd,args)=>{const p=spawn(cmd,args,{stdio:['ignore','pipe','pipe'],env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}});children.push(p);p.stdout.on('data',b=>logs.push(String(b)));p.stderr.on('data',b=>logs.push(String(b)));p.on('error',e=>logs.push(e.stack));return p;};
const delay=ms=>new Promise(r=>setTimeout(r,ms));
async function wait(url){for(let i=0;i<150;i++){try{const r=await fetch(url);if(r.ok)return r;}catch{}await delay(100);}throw Error('timeout '+url);}
try{
 const server=start('python3.11',['tests/features/approval/session_app_a4.py']);
 let url;
 for(let i=0;i<150;i++){for(const line of logs.join('').split('\n')){try{const x=JSON.parse(line);if(x.url)url=x.url;}catch{}}if(url)break;if(server.exitCode!=null)throw Error(logs.join(''));await delay(100);}
 assert.ok(url,'server startup '+logs.join(''));
 const profile=await mkdtemp(path.join(tmpdir(),'u11-a4-chrome-'));
 start('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',['--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-notifications','--disable-breakpad','--disable-domain-reliability','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only','--password-store=basic','--use-mock-keychain','--remote-debugging-port=18429',`--user-data-dir=${profile}`,'about:blank']);
 await wait('http://127.0.0.1:18429/json/version');
 const pages=await(await fetch('http://127.0.0.1:18429/json/list')).json();socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
 await new Promise((r,j)=>{socket.addEventListener('open',r,{once:true});socket.addEventListener('error',j,{once:true});});
 let id=0;const pending=new Map(),exceptions=[];
 socket.addEventListener('message',e=>{const m=JSON.parse(e.data);if(m.id){const p=pending.get(m.id);if(!p)return;pending.delete(m.id);clearTimeout(p.timer);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}else if(m.method==='Runtime.exceptionThrown')exceptions.push(m.params.exceptionDetails);});
 const cdp=(method,params={})=>new Promise((resolve,reject)=>{const key=++id;const timer=setTimeout(()=>{pending.delete(key);reject(Error('CDP timeout '+method));},10000);pending.set(key,{resolve,reject,timer});socket.send(JSON.stringify({id:key,method,params}));});
 const evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
 await cdp('Runtime.enable');await cdp('Page.enable');await cdp('Network.enable');await cdp('Network.setBlockedURLs',{urls:['https://*']});
 await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1100,deviceScaleFactor:1,mobile:false});
 async function result(){let r;for(let i=0;i<350;i++){r=await evaluate('window.a4?.status ? {status:a4.status,error:a4.error,phase:a4.phase,checks:a4.checks,cards:a4.cards,evidence:a4.evidence}:null');if(r?.status)break;await delay(100);}assert.equal(r?.status,'PASS',JSON.stringify({result:r,exceptions,server:logs.join('').slice(-6000)}));return r;}
 await cdp('Page.navigate',{url});
 for(let i=0;i<200;i++){if(await evaluate('window.a4?.pendingReady || false'))break;if(await evaluate('window.a4?.status === \'FAIL\''))break;await delay(100);}
 const pendingShot=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(path.join(out,`a4-browser-empty-pending${suffix}.png`),Buffer.from(pendingShot.data,'base64'));
 await evaluate('window.a4.continue=true');const first=await result();
 const firstShot=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(path.join(out,`a4-browser-first${suffix}.png`),Buffer.from(firstShot.data,'base64'));
 await cdp('Page.reload',{ignoreCache:true});await delay(300);const reloaded=await result();assert.equal(reloaded.phase,'reloaded');assert.deepEqual(exceptions,[]);
 const shot=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(path.join(out,`a4-browser-reload${suffix}.png`),Buffer.from(shot.data,'base64'));
 report={status:'PASS',command:'node tests/features/approval/browser-a4.mjs',evidence_level:'actual normalmode shell + U01 ChatSender/native Session method source + U11/Core/aiohttp loopback + CDP; fake model and explicit ancillary bootstrap doubles',first,reloaded,exceptions};
 console.log(JSON.stringify(report,null,2));
}catch(e){report={status:'FAIL',error:e.stack};console.error(e);process.exitCode=1;}
finally{socket?.close();for(const p of children.reverse()){p.kill('SIGTERM');p.stdout.destroy();p.stderr.destroy();p.unref();}await writeFile(path.join(out,`a4-browser${suffix}.json`),JSON.stringify(report,null,2)+'\n');await writeFile(path.join(out,`a4-browser-server${suffix}.txt`),logs.join(''));process.exit(process.exitCode||0);}
