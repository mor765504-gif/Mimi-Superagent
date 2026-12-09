// Actual U01 producer normalization + actual U13 mount/store/DOM, frozen native input.
import { createHash } from 'node:crypto';
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { spawn } from 'node:child_process';
import { writeFile, mkdir, mkdtemp } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
const evidence=process.env.U01_EVIDENCE_DIR ? path.resolve(process.env.U01_EVIDENCE_DIR) : fileURLToPath(new URL('./evidence/repair-attempt3/',import.meta.url));
const out=new URL('file://'+evidence+'/browser/');await mkdir(out,{recursive:true});
const lab=fileURLToPath(new URL('../../../',import.meta.url));
const u01=lab;const i0=path.resolve(lab,'../I0');const u13=path.resolve(lab,'../U13');
const u14=path.resolve(process.env.UI26_U14_ROOT||path.resolve(lab,'../U14'));
const inputs=[path.resolve(evidence,'native-app.json'),...['web/shared/chat/session.js','web/shared/chat/send.js','web/features/target_role/feature.js','tests/features/target_role/identity-browser.mjs'].map(p=>path.resolve(lab,p)),...['web/shared/genui-state.js','web/shared/genui/renderer.js','web/features/gu_renderer/feature.js'].map(p=>path.resolve(u13,p)),path.resolve(i0,'web/shell/prototype.js')];
const sha=b=>createHash('sha256').update(b).digest('hex');
const baseline=Object.fromEntries(await Promise.all(inputs.map(async p=>[p,sha(await readFile(p))])));
await writeFile(new URL('browser-sources.json',out),JSON.stringify(baseline,null,2)+'\n');
const server=createServer(async(req,res)=>{
 try{
  const relative=decodeURIComponent(new URL(req.url,'http://localhost').pathname).slice(1);
  let base=lab,target=relative;
  if(!relative){base=i0;target='index.html'}
  else if(relative==='native-app.json'){base=evidence;target='native-app.json';}
  else if(relative.startsWith('web/shared/genui')||relative.startsWith('web/features/gu_renderer/'))base=u13;
  else if(relative==='web/features/gu_actions/actions.js')base=u14;
  else if(relative.startsWith('web/shell/')||relative.startsWith('web/styles/')||relative.startsWith('web/shared/ui/'))base=i0;
  const file=path.resolve(base,target);if(!file.startsWith(path.resolve(base)+'/'))throw Error('path');
  let data=await readFile(file);if(!relative)data=Buffer.from(data.toString().replace('/web/shell/main.js','/tests/features/target_role/identity-browser.mjs'));res.writeHead(200,{'Content-Type':file.endsWith('.html')?'text/html':file.endsWith('.css')?'text/css':file.endsWith('.json')?'application/json':'text/javascript'});res.end(data);
 }catch(e){res.writeHead(404);res.end('not found');}
});
await new Promise((resolve,reject)=>{server.once('error',reject);server.listen(18353,'127.0.0.1',resolve)});
const profile=await mkdtemp(path.join(tmpdir(),'u13-chrome-'));
const chrome=spawn('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',[
 '--headless','--disable-gpu','--disable-background-networking','--disable-component-update','--disable-sync','--disable-default-apps',
 '--no-first-run','--no-default-browser-check','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
 '--remote-debugging-port=18359','--user-data-dir='+profile,'http://127.0.0.1:18353/'
],{stdio:['ignore','ignore','pipe']});
let log='';chrome.stderr.on('data',x=>log+=x);
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
let socket;const pending=new Map();let id=0;
function call(method,params={}) {return new Promise((resolve,reject)=>{const key=++id;pending.set(key,{resolve,reject});socket.send(JSON.stringify({id:key,method,params}))})}
try {
 let target;
 for(let i=0;i<450;i++){try{const tabs=await(await fetch('http://127.0.0.1:18359/json/list')).json();target=tabs.find(t=>t.type==='page'&&t.url.startsWith('http://127.0.0.1:18353'));if(target)break}catch{}await delay(100)}
 if(!target)throw new Error('Isolated Chrome target did not start');
 socket=new WebSocket(target.webSocketDebuggerUrl);
 await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true})});
 socket.addEventListener('message',event=>{const data=JSON.parse(event.data);if(data.id){const p=pending.get(data.id);pending.delete(data.id);data.error?p.reject(new Error(data.error.message)):p.resolve(data.result)}});
 await call('Runtime.enable');await call('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});let result;
 for(let i=0;i<150;i++){
  const r=await call('Runtime.evaluate',{expression:'JSON.stringify({status:document.getElementById("result")?.dataset.status,text:document.getElementById("result")?.textContent})',returnByValue:true});
  result=JSON.parse(r.result.value);if(result.status)break;await delay(200);
 }
 await writeFile(new URL('browser-result.json',out),JSON.stringify(result,null,2));
 const shot=await call('Page.captureScreenshot',{format:'png',captureBeyondViewport:false});await writeFile(new URL('browser.png',out),Buffer.from(shot.data,'base64'));
 console.log(result.text||result);
 if(result.status!=='PASS')process.exitCode=1;
 for(const p of inputs)if(sha(await readFile(p))!==baseline[p])throw Error('Source changed during browser check: '+p);
} catch(error){console.error(error);process.exitCode=1}
finally {server.closeAllConnections();server.close();socket?.close();chrome.kill('SIGTERM');chrome.stderr.destroy();chrome.unref();await writeFile(new URL('browser-cdp.log',out),log)}
