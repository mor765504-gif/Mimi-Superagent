// Actual Chrome DOM/iframe checks, with U01/U14 explicitly labelled fixture consumers.
import { spawn } from 'node:child_process';
import { writeFile, mkdir, mkdtemp } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
const out=new URL('./evidence/',import.meta.url);await mkdir(out,{recursive:true});
const profile=await mkdtemp(path.join(tmpdir(),'u13-chrome-'));
const chrome=spawn('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',[
 '--headless','--disable-gpu','--disable-background-networking','--disable-component-update','--disable-sync','--disable-default-apps',
 '--no-first-run','--no-default-browser-check','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
 '--remote-debugging-port=18439','--user-data-dir='+profile,'http://127.0.0.1:18430/'
],{stdio:['ignore','ignore','pipe']});
let log='';chrome.stderr.on('data',x=>log+=x);
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
let socket;const pending=new Map();let id=0;
function call(method,params={}) {return new Promise((resolve,reject)=>{const key=++id;pending.set(key,{resolve,reject});socket.send(JSON.stringify({id:key,method,params}))})}
try {
 let target;
 for(let i=0;i<450;i++){try{const tabs=await(await fetch('http://127.0.0.1:18439/json/list')).json();target=tabs.find(t=>t.type==='page'&&t.url.startsWith('http://127.0.0.1:18430'));if(target)break}catch{}await delay(100)}
 if(!target)throw new Error('Isolated Chrome target did not start');
 socket=new WebSocket(target.webSocketDebuggerUrl);
 await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true})});
 socket.addEventListener('message',event=>{const data=JSON.parse(event.data);if(data.id){const p=pending.get(data.id);pending.delete(data.id);data.error?p.reject(new Error(data.error.message)):p.resolve(data.result)}});
 await call('Runtime.enable');await call('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});let result;
 for(let i=0;i<150;i++){
  const r=await call('Runtime.evaluate',{expression:'JSON.stringify({status:document.getElementById("u13-results")?.dataset.status,text:document.getElementById("u13-results")?.textContent})',returnByValue:true});
  result=JSON.parse(r.result.value);if(result.status)break;await delay(200);
 }
 await writeFile(new URL('browser-result.json',out),JSON.stringify(result,null,2));
 const shot=await call('Page.captureScreenshot',{format:'png',captureBeyondViewport:false});await writeFile(new URL('browser.png',out),Buffer.from(shot.data,'base64'));
 console.log(result.text||result);
 if(result.status!=='PASS')process.exitCode=1;
} catch(error){console.error(error);process.exitCode=1}
finally {socket?.close();chrome.kill('SIGTERM');chrome.stderr.destroy();chrome.unref();await writeFile(new URL('browser-cdp.log',out),log)}
