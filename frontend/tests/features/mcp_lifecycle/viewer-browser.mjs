import {writeFile} from 'node:fs/promises';
import {setTimeout as pause} from 'node:timers/promises';
const [port,out,httpPort]=process.argv.slice(3),base=`http://127.0.0.1:${httpPort}`;
const page=(await(await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(x=>x.type==='page');
const ws=new WebSocket(page.webSocketDebuggerUrl);await new Promise(r=>ws.addEventListener('open',r));let seq=0;const pending=new Map(),requests=[],bodies=[];
ws.addEventListener('message',e=>{const m=JSON.parse(e.data);if(m.method==='Network.responseReceived')requests.push(m.params);if(m.method==='Network.loadingFinished')bodies.push(m.params);if(m.method==='Fetch.requestPaused')globalThis.pausedResponse=m.params;const p=pending.get(m.id);if(p){pending.delete(m.id);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}});
const call=(method,params={})=>new Promise((resolve,reject)=>{const id=++seq;pending.set(id,{resolve,reject});ws.send(JSON.stringify({id,method,params}));});
const ev=async expression=>{const r=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
const wait=async e=>{for(let i=0;i<350;i++){if(await ev(e))return;await pause(40);}throw Error('timeout '+e);};
const pointer=async expression=>{
 await ev(`(${expression})?.scrollIntoView({block:'center'})`);await pause(120);
 const point=await ev(`(()=>{const e=${expression};if(!e)throw Error('missing target');const r=e.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2,top=document.elementFromPoint(x,y);if(!(top===e||e.contains(top)))throw Error('target obscured: '+e.textContent);return{x,y}})()`);
 await call('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...point});await call('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...point});
};
const shot=async name=>{const r=await call('Page.captureScreenshot');await writeFile(out+'/'+name+'.png',Buffer.from(r.data,'base64'));};
try {
 await call('Page.enable');await call('Network.enable');await call('Emulation.setDeviceMetricsOverride',{width:1280,height:900,deviceScaleFactor:1,mobile:false});await call('Page.navigate',{url:base});await wait('window.ui26?.ready');
 await pointer(`document.querySelector('#overview-enter')`);await pointer(`document.querySelector('#pbtn')`);await pause(300);await pointer(`document.querySelector('.enterprise-nav')`);
 const byText=t=>`[...document.querySelectorAll('button')].find(x=>x.textContent===${JSON.stringify(t)})`;
 await wait(`document.body.textContent.includes('Synthetic PDF statement')`);await pointer(byText('Synthetic PDF statement · r1'));await wait(`document.querySelector('.finance-cell')?.textContent.includes('synthetic 42')`);
 await pointer(byText('打开原文位置'));await wait(`document.querySelector('iframe[title="财务原文 PDF"]')?.src.includes('#page=2')`);
 const blob=await ev(`document.querySelector('iframe[title="财务原文 PDF"]').src.split('#')[0]`),meta=await ev(`fetch('/fixture-meta').then(r=>r.json())`);
 const bytes=await ev(`fetch(${JSON.stringify(blob)}).then(r=>r.arrayBuffer()).then(async b=>({size:b.byteLength,sha256:[...new Uint8Array(await crypto.subtle.digest('SHA-256',b))].map(x=>x.toString(16).padStart(2,'0')).join('')}))`);
 if(bytes.size!==meta.size||bytes.sha256!==meta.sha256||meta.reads.length<2)throw Error('viewer integrity failed');await shot('viewer');
 await pointer(`document.querySelector('.enterprise-nav')`);await wait(`!document.querySelector('[data-enterprise-feature]')`);if(await ev(`fetch(${JSON.stringify(blob)}).then(()=>true,()=>false)`))throw Error('view-away blob retained');await wait(`fetch('/fixture-meta').then(r=>r.json()).then(x=>x.releases>=1)`);
 await pointer(`document.querySelector('.enterprise-nav')`);await wait(`document.body.textContent.includes('Synthetic PDF statement')`);if(await ev(`Boolean(document.querySelector('iframe[title="财务原文 PDF"]'))`))throw Error('stale viewer remounted');
 await writeFile(out+'/viewer-lifecycle.json',JSON.stringify({status:'PASS',bytes,meta,after:await ev(`fetch('/fixture-meta').then(r=>r.json())`)},null,2));console.log('VIEWER_ACTUAL_APP_PASS view-away revoked URL/handle, bounded bytes verified');await call('Browser.close');
} finally {ws.close();}
