// Isolated CDP harness based on I0 tests/integration/i0/browser-check.mjs.
// Only shell/auth/source bytes are fixtures. HTTP, Core, registry and UI are real.
import {spawn} from 'node:child_process';
import {mkdir,mkdtemp,writeFile,readFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {deflateSync} from 'node:zlib';
import path from 'node:path';
import assert from 'node:assert/strict';

const root=process.cwd(),out=path.join(root,'.local/u09-browser-attempt2');
const evidence=path.join(root,'tests/features/attachments/evidence/attempt2');
await mkdir(out,{recursive:true});await mkdir(evidence,{recursive:true});
const checks=[],exceptions=[],network=[],processes=[];
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const hash=bytes=>createHash('sha256').update(bytes).digest('hex');
// Explicit source fixture: deterministic 320x180 RGB checkerboard PNG, no fetch.
function fixturePNG(){
 const crc=bytes=>{let c=0xffffffff;for(const b of bytes){c^=b;for(let i=0;i<8;i++)c=(c>>>1)^((c&1)?0xedb88320:0);}return (c^0xffffffff)>>>0;};
 const chunk=(type,data)=>{const body=Buffer.concat([Buffer.from(type),data]),size=Buffer.alloc(4),sum=Buffer.alloc(4);size.writeUInt32BE(data.length);sum.writeUInt32BE(crc(body));return Buffer.concat([size,body,sum]);};
 const width=320,height=180,header=Buffer.alloc(13),pixels=Buffer.alloc((width*3+1)*height);
 header.writeUInt32BE(width);header.writeUInt32BE(height,4);header[8]=8;header[9]=2;
 for(let y=0;y<height;y++)for(let x=0;x<width;x++){
  const at=y*(width*3+1)+1+x*3,color=(Math.floor(x/40)+Math.floor(y/30))%2?[74,128,196]:[232,194,118];
  color.forEach((v,i)=>pixels[at+i]=v);
 }
 return Buffer.concat([Buffer.from([137,80,78,71,13,10,26,10]),chunk('IHDR',header),chunk('IDAT',deflateSync(pixels)),chunk('IEND',Buffer.alloc(0))]);
}
let socket,cdp;
async function stopCheck(){
 try {await readFile('/Users/run176504/.control-plane/failover/STOP_REQUESTED');}
 catch(error){if(error.code==='ENOENT')return;throw error;}
 throw Error('STOP_REQUESTED');
}
function start(cmd,args,name){
 const p=spawn(cmd,args,{cwd:root,stdio:['ignore','pipe','pipe']});processes.push(p);
 let log='';p.stdout.on('data',b=>log+=b);p.stderr.on('data',b=>log+=b);
 p.on('error',e=>log+=e.stack);return {p,name,log:()=>log};
}
const logs=[];
async function until(fn,label){
 for(let i=0;i<200;i++){if(await fn())return;await delay(100);}
 throw Error('Timed out: '+label);
}
async function available(port){
 try{await fetch(`http://127.0.0.1:${port}/json/version`);throw Error('Port already active '+port);}
 catch(e){if(e.message.startsWith('Port already'))throw e;}
}
let report={};
try{
 await stopCheck();
 // Never attach to another browser or use the user's profile.
 await available(18391);
 try {await fetch('http://127.0.0.1:18390/api/health');throw Error('Host port already active');}
 catch(e){if(e.message==='Host port already active')throw e;}
 logs.push(start('/private/tmp/ui26-u09-runtime/bin/python',['tests/features/attachments/isolated_host.py','--port','18390'],'host'));
 await until(async()=>{try{return (await fetch('http://127.0.0.1:18390/api/health')).ok;}catch{return false;}},'isolated host');
 const profile=await mkdtemp(path.join(out,'chrome-'));
 logs.push(start(process.env.CHROME_BIN||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',[
  '--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking',
  '--disable-component-update','--disable-sync','--disable-extensions',
  '--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only',
  '--password-store=basic','--use-mock-keychain','--remote-debugging-port=18391',
  `--user-data-dir=${profile}`,'about:blank'],'chrome'));
 await until(async()=>{try{return (await fetch('http://127.0.0.1:18391/json/version')).ok;}catch{return false;}},'isolated Chrome');
 const version=await (await fetch('http://127.0.0.1:18391/json/version')).json();
 const pages=await (await fetch('http://127.0.0.1:18391/json/list')).json();
 socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
 await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true});});
 let sequence=0;const pending=new Map();
 socket.addEventListener('message',event=>{
  const m=JSON.parse(event.data);
  if(m.id){const p=pending.get(m.id);if(!p)return;pending.delete(m.id);clearTimeout(p.timer);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}
  else if(m.method==='Runtime.exceptionThrown')exceptions.push(m.params.exceptionDetails);
  else if(m.method==='Network.responseReceived'&&m.params.response.url.includes('/api/features/attachments/'))
   network.push({url:m.params.response.url,status:m.params.response.status,requestId:m.params.requestId});
 });
 cdp=(method,params={})=>new Promise((resolve,reject)=>{
  const id=++sequence,timer=setTimeout(()=>{pending.delete(id);reject(Error('CDP timeout '+method));},15000);
  pending.set(id,{resolve,reject,timer});socket.send(JSON.stringify({id,method,params}));
 });
 const evaluate=async expression=>{
  const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});
  if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;
 };
 const check=(name)=>checks.push({name,status:'PASS'});
 const screenshot=async name=>{
  const r=await cdp('Page.captureScreenshot',{format:'png'});
  await writeFile(path.join(evidence,name),Buffer.from(r.data,'base64'));
 };
 const click=selector=>evaluate(`document.querySelector(${JSON.stringify(selector)}).click();true`);
 const items=()=>evaluate('window.attachments.items().map(x=>({request_key:x.request_key,status:x.status,error:x.error,name:x.file.name,material_ref:x.material_ref}))');
 const select=async(selector,files)=>{
  const {root:doc}=await cdp('DOM.getDocument');
  const {nodeId}=await cdp('DOM.querySelector',{nodeId:doc.nodeId,selector});
  assert.ok(nodeId);await cdp('DOM.setFileInputFiles',{nodeId,files});
 };
 const api=async(operation,body)=>{
  const response=await fetch('http://127.0.0.1:18390/api/features/attachments/'+operation+'?'+new URLSearchParams(body));
  const json=await response.json();assert.equal(response.status,200,JSON.stringify(json));return json;
 };
 await cdp('Runtime.enable');await cdp('Page.enable');await cdp('Network.enable');await cdp('DOM.enable');
 await cdp('Network.setBlockedURLs',{urls:['https://*','http://fonts.*']});
 await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
 await cdp('Page.navigate',{url:'http://127.0.0.1:18390/'});
 await until(()=>evaluate('window.ui26?.ready===true'),'shell ready');
 assert.deepEqual(await evaluate('window.ui26.failed'),[]);
 assert.deepEqual(await evaluate('window.ui26.mounted'),['attachments']);
 assert.equal(await evaluate(`(async()=>{const {getAttachments}=await import('/web/features/attachments/feature.js');window.attachments=getAttachments(window.ui26.ctx);return Object.isFrozen(window.ui26.ctx.runtimeKey);})()`),true);
 check('actual I0 shell mounts U09 and base-context exported API resolves');
 await stopCheck();
 const image=path.join(out,'controlled.png');await writeFile(image,fixturePNG());
 const text=path.join(root,'tests/features/attachments/fixtures/original.txt');
 await select('#img-in',[image]);
 await until(async()=>{const a=await items();return a.length===1&&a[0].status==='registered';},'PNG registered');
 const imageItem=(await items())[0];
 assert.equal(await evaluate(`document.querySelector('#attach .chip').dataset.attachmentState`),'registered');
 assert.match(await evaluate(`document.querySelector('#attach').textContent`),/controlled.png.*待发送/);
 const original=await api('original',{session_id:'session-a',request_key:imageItem.request_key});
 assert.equal(original.material_ref.sha256,hash(await readFile(image)));
 assert.deepEqual(Buffer.from(original.content_base64,'base64'),await readFile(image));
 assert.deepEqual(imageItem.material_ref,original.material_ref);
 check('DOM image input -> app HTTP -> real Core/registry -> native registered chip and exact byte/hash readback');
 await click('[data-act="attachment-preview"]');
 await until(()=>evaluate(`!!document.querySelector('#menu img')?.complete && document.querySelector('#menu img').naturalWidth>0`),'authorized original preview decoded');
 const preview=await evaluate(`(()=>{const i=document.querySelector('#menu img');return {alt:i.alt,width:i.naturalWidth,height:i.naturalHeight,src:i.src};})()`);
 assert.equal(preview.alt,'controlled.png');assert.equal(preview.width,320);assert.equal(preview.height,180);assert.ok(preview.src.startsWith('blob:'));
 assert.equal(await evaluate(`(()=>{const r=document.querySelector('#menu img').getBoundingClientRect();return r.top>=0&&r.left>=0&&r.bottom<=innerHeight&&r.right<=innerWidth;})()`),true,'entire decoded preview fits the viewport');
 await screenshot('browser-preview.png');check('native preview action fetches verified authorized original and browser decodes image');
 await evaluate(`window.ui26.ctx.prototype.call('closeMenu');true`);
 await select('#file-in',[text]);
 await until(async()=>{const a=await items();return a.length===2&&a[1].status==='registered';},'text registered');
 const textItem=(await items())[1];
 const textOriginal=await api('original',{session_id:'session-a',request_key:textItem.request_key});
 assert.deepEqual(Buffer.from(textOriginal.content_base64,'base64'),await readFile(text));
 check('DOM document input uses same actual HTTP/Core path and retains independent native chips');
 const corrupt=path.join(out,'corrupt.png');await writeFile(corrupt,'not PNG content');
 await select('#img-in',[corrupt]);
 await until(async()=>{const a=await items();return a.length===3&&a[2].status==='failed';},'corrupt image error');
 const corruptItem=(await items())[2];assert.ok(corruptItem.error);
 assert.equal((await api('lookup',{session_id:'session-a',request_key:corruptItem.request_key})).status,'failed');
 await select('#file-in',[path.join(root,'tests/features/attachments/fixtures/rejected.exe')]);
 await until(async()=>{const a=await items();return a.length===4&&a[3].status==='failed';},'MIME rejected');
 assert.equal((await items())[3].error,'material_type_rejected');
 assert.equal(await evaluate(`document.querySelectorAll('#attach [data-attachment-state="failed"]').length`),2);
 assert.equal(await evaluate(`document.querySelectorAll('#attach [data-attachment-state="registered"]').length`),2);
 const errorDOM=await evaluate(`[...document.querySelectorAll('#attach .chip')].map(x=>({text:x.textContent,title:x.title,state:x.dataset.attachmentState,actions:[...x.querySelectorAll('[data-act]')].map(b=>b.dataset.act)}))`);
 await screenshot('browser-errors.png');
 check('corrupt actual Core registration and MIME policy failures remain visible independently with real retry controls');
 const beforeCancel=await items();
 await click('#attach [data-act="unattach"][data-i="0"]');
 await until(async()=>(await items())[0].status==='cancelled','cancelled receipt');
 const cancelled=await api('lookup',{session_id:'session-a',request_key:imageItem.request_key});
 assert.equal(cancelled.status,'cancelled');
 assert.equal(await evaluate(`document.querySelector('#attach').textContent.includes('controlled.png')`),false);
 assert.equal(await evaluate(`window.attachments.items()[0].preview`),null);
 assert.equal((await items())[1].status,'registered');
 await screenshot('browser-cancelled.png');
 check('native remove action -> app HTTP cancel -> Core cancelled receipt; chip/local preview cleared and other drafts retained');
 assert.ok(network.some(n=>n.url.endsWith('/upload')&&n.status===200));
 assert.ok(network.some(n=>n.url.includes('/original?')&&n.status===200));
 assert.ok(network.some(n=>n.url.endsWith('/cancel')&&n.status===200));
 assert.deepEqual(exceptions,[]);check('no uncaught browser exceptions');
 const served={};
 for(const source of ['/web/shell/runtime.js','/web/features/attachments/feature.js']){
  const content=await (await fetch('http://127.0.0.1:18390'+source)).text();
  served[source]=hash(content);await writeFile(path.join(out,path.basename(source)),content);
 }
 assert.equal(served['/web/shell/runtime.js'],hash(await readFile(path.join(root,'../I0/web/shell/runtime.js'))));
 assert.equal(served['/web/features/attachments/feature.js'],hash(await readFile(path.join(root,'web/features/attachments/feature.js'))));
 report={status:'PASS',stage:'isolated_actual_browser_upload',checks,served,errorDOM,
  readback:[{name:'controlled.png',bytes:original.bytes,sha256:original.material_ref.sha256},{name:'original.txt',bytes:textOriginal.bytes,sha256:textOriginal.material_ref.sha256}],
  preview,beforeCancel,afterCancel:await items(),cancelled,network,exceptions,
  browser:version.Browser,scope:'Synthetic trusted identity/session and controlled source files; actual unmodified I0 shell, U09 HTTP, Core adoption/registry and native UI. No U01/Hermes message send, real credentials, live LinkHost or production.'};
}catch(error){report={status:'FAIL',checks,network,exceptions,error:error.stack};process.exitCode=1;console.error(error);}
finally{
 socket?.close();
 for(const p of processes.reverse())p.kill('SIGTERM');
 for(const log of logs)await writeFile(path.join(out,log.name+'.log'),log.log());
 await writeFile(path.join(evidence,'browser-report.json'),JSON.stringify(report,null,2)+'\n');
 console.log(JSON.stringify(report,null,2));
}
