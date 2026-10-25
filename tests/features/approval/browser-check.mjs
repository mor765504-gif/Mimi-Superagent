// Isolated Chrome/CDP over actual I0 shell + U11 routes/Core. Hermes is a fixture.
import {spawn} from 'node:child_process';
import {mkdtemp, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import assert from 'node:assert/strict';
const out=path.resolve('tests/features/approval'), children=[], logs=[];
const start=(cmd,args)=>{const p=spawn(cmd,args,{stdio:['ignore','pipe','pipe']});children.push(p);p.stdout.on('data',b=>logs.push(String(b)));p.stderr.on('data',b=>logs.push(String(b)));p.on('error',e=>logs.push(e.stack));return p;};
const delay=ms=>new Promise(r=>setTimeout(r,ms));
async function wait(url){for(let i=0;i<600;i++){try{const r=await fetch(url);if(r.ok)return r;}catch(error){if(error.cause?.code==='EPERM')throw error;}await delay(100);}throw Error('Timeout '+url);}
let socket, report;
try {
 start('python3',['tests/features/approval/isolated_app.py']);
 await wait('http://127.0.0.1:18410/api/context');
 const profile=await mkdtemp(path.join(tmpdir(),'ui26-u11-chrome-'));
 start('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',['--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only','--password-store=basic','--use-mock-keychain','--remote-debugging-port=18419',`--user-data-dir=${profile}`,'about:blank']);
 await wait('http://127.0.0.1:18419/json/version');
 const pages=await(await fetch('http://127.0.0.1:18419/json/list')).json();
 socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
 await new Promise((r,j)=>{socket.addEventListener('open',r,{once:true});socket.addEventListener('error',j,{once:true});});
 let id=0;const pending=new Map(),exceptions=[];
 socket.addEventListener('message',e=>{const m=JSON.parse(e.data);if(m.id){const p=pending.get(m.id);if(!p)return;pending.delete(m.id);clearTimeout(p.timer);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}else if(m.method==='Runtime.exceptionThrown')exceptions.push(m.params.exceptionDetails);});
 const cdp=(method,params={})=>new Promise((resolve,reject)=>{const key=++id;const timer=setTimeout(()=>{pending.delete(key);reject(Error('CDP timeout '+method));},10000);pending.set(key,{resolve,reject,timer});socket.send(JSON.stringify({id:key,method,params}));});
 const evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
 await cdp('Runtime.enable');await cdp('Page.enable');await cdp('Network.enable');
 await cdp('Network.setBlockedURLs',{urls:['https://*','http://fonts.*']});
 await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
 await cdp('Page.navigate',{url:'http://127.0.0.1:18410/'});
 let smoke;
 for(let i=0;i<160;i++){smoke=await evaluate('window.smoke || null');if(smoke?.status)break;await delay(100);}
 assert.equal(smoke?.status,'PASS',JSON.stringify({smoke,exceptions}));
 assert.deepEqual(exceptions,[]);
 const evidence=await(await fetch('http://127.0.0.1:18410/api/test/evidence')).json();
 const cards=await evaluate(`Array.from(document.querySelectorAll('[data-approval-id]')).map(c=>({id:c.dataset.approvalId,text:c.textContent}))`);
 const shot=await cdp('Page.captureScreenshot',{format:'png'});
 await writeFile(path.join(out,'browser-final.png'),Buffer.from(shot.data,'base64'));
 report={status:'PASS',stage:'isolated_browser_final',baseline:{lab:'c724f6d70c9d3811d903895c9d64fcac80901e32',backend:'a48b58345f87e23e61235503863351ebf75a858c'},evidence_level:'actual shell/U11/Core temp DB/file effects; Hermes protocol fixture',smoke,evidence,cards,exceptions};
 console.log(JSON.stringify(report,null,2));
} catch(error) {report={status:'FAIL',stage:'isolated_browser_final',error:error.stack};console.error(error);process.exitCode=1;}
finally {socket?.close();for(const p of children.reverse()){p.kill('SIGTERM');p.stdout.destroy();p.stderr.destroy();p.unref();}await writeFile(path.join(out,'browser-final.json'),JSON.stringify(report,null,2)+'\n');await writeFile(path.join(out,'browser-final-log.txt'),logs.join(''));process.exit(process.exitCode||0);}
