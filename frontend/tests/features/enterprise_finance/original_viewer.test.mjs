import test from 'node:test';
import assert from 'node:assert/strict';
import {webcrypto,createHash} from 'node:crypto';
import {createOriginalViewer} from '../../../web/shell/enterprise.js';
const bytes=new TextEncoder().encode('%PDF-1.4\nsynthetic\n%%EOF\n');
const sha=createHash('sha256').update(bytes).digest('hex');
class Element {constructor(doc){this.ownerDocument=doc;this.children=[];}replaceChildren(...nodes){this.children=nodes;}addEventListener(name,fn){this[name]=fn;}}
function setup(read){
 const revoked=[],closed=[];const doc={};doc.defaultView={Blob,crypto:webcrypto,URL:{createObjectURL(){return 'blob:synthetic'},revokeObjectURL(url){revoked.push(url)}}};doc.createElement=()=>new Element(doc);
 const root=new Element(doc),port={open:async r=>({viewer_id:'a'.repeat(32),document_id:r.document_id,revision:r.revision,locator:{kind:'page',page:r.citation.page},mime:'application/pdf',size:bytes.length,sha256:sha}),read:read|| (async()=>bytes),close:async id=>closed.push(id)};
 return {root,port,revoked,closed,viewer:createOriginalViewer(root,port)};
}
const citation={document_id:'d',revision:'r1',page:2,table:1,row:3,column:4};
test('exact citation opens byte-verified PDF and revokes on dispose',async()=>{
 const x=setup();const result=await x.viewer.open(citation);assert.deepEqual(result.payload,citation);assert.match(x.root.children[0].textContent,/第 2 页.*行 3.*列 4/);assert.equal(x.root.children[2].src,'blob:synthetic#page=2');x.viewer.dispose();await new Promise(r=>setImmediate(r));assert.deepEqual(x.revoked,['blob:synthetic']);assert.deepEqual(x.closed,['a'.repeat(32)]);assert.equal(x.root.children.length,0);
});
test('late range cannot install viewer after disposal',async()=>{
 let done;const x=setup(()=>new Promise(r=>{done=r}));const pending=x.viewer.open(citation);await new Promise(r=>setImmediate(r));x.viewer.dispose();done(bytes);await assert.rejects(pending,/失效/);await new Promise(r=>setImmediate(r));assert.equal(x.root.children.length,0);assert.deepEqual(x.closed,['a'.repeat(32)]);assert.deepEqual(x.revoked,[]);
});
test('digest mismatch closes capability and no viewer is shown',async()=>{
 const x=setup(async()=>new Uint8Array(bytes.length));await assert.rejects(x.viewer.open(citation),/校验/);await new Promise(r=>setImmediate(r));assert.equal(x.root.children.length,0);assert.deepEqual(x.closed,['a'.repeat(32)]);
});

test('late open after disposal releases capability without installing viewer',async()=>{
 let finish;const x=setup();const original=x.port.open;x.port.open=r=>new Promise(resolve=>{finish=async()=>resolve(await original(r))});
 const pending=x.viewer.open(citation);await new Promise(r=>setImmediate(r));x.viewer.dispose();await finish();await assert.rejects(pending,/失效/);await new Promise(r=>setImmediate(r));assert.deepEqual(x.closed,['a'.repeat(32)]);assert.equal(x.root.children.length,0);
});
test('viewer can recover after a failed byte read',async()=>{
 let first=true;const x=setup(async()=>{if(first){first=false;throw Error('synthetic read failure')}return bytes});await assert.rejects(x.viewer.open(citation),/synthetic read failure/);await x.viewer.open(citation);assert.equal(x.root.children[2].src,'blob:synthetic#page=2');x.viewer.dispose();
});

test('partial nonempty ranges are reassembled and verified',async()=>{
 const x=setup(async(id,offset,length)=>bytes.slice(offset,Math.min(offset+3,bytes.length)));await x.viewer.open(citation);assert.equal(x.root.children[2].src,'blob:synthetic#page=2');x.viewer.dispose();
});

test('missing original port is visibly unavailable and disabled',async()=>{
 const {mountMaterials}=await import('../../../web/features/enterprise_finance/materials.js');
 class N {constructor(){this.children=[];this.listeners={};this.classList={add(){}};this.textContent='';this.disabled=false;}appendChild(x){this.children.push(x)}replaceChildren(){this.children=[]}setAttribute(){}addEventListener(k,f){this.listeners[k]=f}}
 const prior=globalThis.document;globalThis.document={createElement:()=>new N()};const root=new N(),ok=payload=>({version:'c-f/1.0',outcome:'success',reason:null,payload});
 const cell={document_id:'d',revision:'r1',page:2,table:1,row:3,column:4,text:'42',verification_status:'unverified'};
 const api={list:async()=>ok([{document_id:'d',revision:'r1',title:'Doc'}]),read:async()=>ok({document_id:'d',revision:'r1',cells:[cell]}),revise:async()=>{throw Error('unused')}};
 const store={getItem(){return null},setItem(){},removeItem(){}};const find=(n,t)=>n.textContent===t?n:n.children.map(c=>find(c,t)).find(Boolean);
 try {const dispose=mountMaterials(root,{mode:'fixture',api,operationStore:store});await new Promise(r=>setImmediate(r));await find(root,'Doc · r1').listeners.click();assert.ok(find(root,'原文服务未配置'));assert.equal(find(root,'打开原文位置').disabled,true);dispose();}
 finally {if(prior===undefined)delete globalThis.document;else globalThis.document=prior;}
});

if (process.argv[2]==='--browser') {
 const {writeFile}=await import('node:fs/promises');const {setTimeout:pause}=await import('node:timers/promises');
 const [port,out,httpPort]=process.argv.slice(3);let socket,seq=0,paused;const pending=new Map(),finished=new Set();
 const call=(method,params={})=>new Promise((resolve,reject)=>{const id=++seq;pending.set(id,{resolve,reject});socket.send(JSON.stringify({id,method,params}));});
 try {
  let page;for(let i=0;i<200;i++){try{page=(await(await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(p=>p.type==='page'&&p.url.startsWith(`http://127.0.0.1:${httpPort}/`));}catch{}if(page)break;await pause(50);}if(!page)throw Error('no Chrome page');
  socket=new WebSocket(page.webSocketDebuggerUrl);await new Promise((r,j)=>{socket.addEventListener('open',r,{once:true});socket.addEventListener('error',j,{once:true});});
  socket.addEventListener('message',event=>{const m=JSON.parse(event.data),h=pending.get(m.id);if(m.method==='Fetch.requestPaused')paused=m.params;if(m.method==='Network.loadingFinished')finished.add(m.params.requestId);if(h){pending.delete(m.id);m.error?h.reject(Error(JSON.stringify(m.error))):h.resolve(m.result);}});
  const ev=async expression=>{const r=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
  const wait=async(expr,label)=>{for(let i=0;i<300;i++){const v=await ev(expr);if(v)return v;await pause(50);}throw Error('timeout '+label);};
  const button=t=>`[...document.querySelectorAll('button')].find(x=>x.textContent===${JSON.stringify(t)})`;
  const locate=selector=>ev(`(()=>{const e=${selector};if(!e)return null;const r=e.getBoundingClientRect(),x=(r.left+r.right)/2,y=(r.top+r.bottom)/2,h=document.elementFromPoint(x,y);return{x,y,visible:x>=0&&x<innerWidth&&y>=0&&y<innerHeight&&(h===e||e.contains(h))}})()`);
  const click=async selector=>{const p=await wait(`(()=>{const e=${selector};if(!e||e.disabled)return null;const r=e.getBoundingClientRect(),x=(r.left+r.right)/2,y=(r.top+r.bottom)/2,h=document.elementFromPoint(x,y);return x>=0&&x<innerWidth&&y>=0&&y<innerHeight&&(h===e||e.contains(h))?{x,y}:null})()`,selector);await call('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...p});await call('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...p});};
  const scroll=async(selector,delta=480)=>{for(let i=0;i<30;i++){if((await locate(selector))?.visible)return;const p=await ev(`(()=>{const r=document.querySelector('.enterprise-surface').getBoundingClientRect();return{x:r.left+r.width/2,y:r.top+r.height/2}})()`);await call('Input.dispatchMouseEvent',{type:'mouseWheel',...p,deltaX:0,deltaY:delta});await pause(100);}throw Error('unreachable '+selector);};
  const shot=async name=>{const x=await call('Page.captureScreenshot',{format:'png'});await writeFile(`${out}/${name}.png`,Buffer.from(x.data,'base64'));};
  await call('Emulation.setDeviceMetricsOverride',{width:1280,height:900,deviceScaleFactor:1,mobile:false});await call('Network.enable');await wait('window.ui26?.ready','boot');
  await ev("document.querySelector('#mimi-overview')?.open && document.querySelector('#overview-enter')?.click();true");
  await ev(`(()=>{window.__viewerBodies=0;const original=window.fetch.bind(window);window.fetch=async(...args)=>{const response=await original(...args);if(String(args[0]).includes('/viewer/read?')){const read=response.arrayBuffer.bind(response);response.arrayBuffer=async()=>{const bytes=await read();window.__viewerBodies++;return bytes;};}return response;};})()`);await pause(400);
  if(!(await locate(button('企业')))?.visible){await click(`document.querySelector('#pbtn')`);await pause(400);}await click(button('企业'));
  const item=button('Synthetic PDF statement · r1');await wait(`${item} != null`,'material');await scroll(item);await click(item);await wait(`document.querySelector('.finance-cell')?.innerText.includes('synthetic 42')`,'cell');
  const source=button('打开原文位置');await scroll(source);await click(source);const frame=`document.querySelector('iframe[title="财务原文 PDF"]')`;
  await wait(`${frame}?.src.includes('#page=2')`,'viewer');const blob=await ev(`${frame}.src.split('#')[0]`);const meta=await ev(`fetch('/fixture-meta').then(r=>r.json())`);const blobInfo=await ev(`fetch(${JSON.stringify(blob)}).then(r=>r.arrayBuffer()).then(async b=>({size:b.byteLength,sha:[...new Uint8Array(await crypto.subtle.digest('SHA-256',b))].map(x=>x.toString(16).padStart(2,'0')).join('')}))`);
  if(blobInfo.size!==meta.size||blobInfo.sha!==meta.sha256||meta.reads.length<2)throw Error('PDF integrity or chunk coverage mismatch');await scroll(frame,-480);await pause(5000);await shot('viewer-before');
  const close=button('关闭原文');await scroll(close,-480);await click(close);if(await ev(`fetch(${JSON.stringify(blob)}).then(()=>true,()=>false)`))throw Error('blob still readable after close');
  if(process.env.UI26_ORIGINAL_FOCUSED==='1') {
   await writeFile(`${out}/viewer-result.json`,JSON.stringify({status:'PASS_FOCUSED_FIXTURE',size:meta.size,sha256:meta.sha256,reads:meta.reads,page:2,blobRevokedAfterClose:true},null,2)+'\n');
   console.log('VIEWER_FOCUSED_FIXTURE_PASS');await call('Browser.close');
  } else {
  const question=`document.querySelector('[data-finance-question] input')`;await scroll(question);await click(question);await call('Input.insertText',{text:'fixture question'});await click(`document.querySelector('[data-finance-question] button')`);await wait(`document.body.innerText.includes('SYNTHETIC ANSWER 42')`,'answer');
  const citation=button('打开原文');await scroll(citation);await click(citation);await wait(`${frame}?.src.includes('#page=2')`,'citation viewer');const blob2=await ev(`${frame}.src.split('#')[0]`);await scroll(frame,-480);await pause(5000);await shot('viewer-citation');
  await click(`document.querySelector('#fixture-invalidate')`);await wait(`fetch('/api/features/enterprise_access/context').then(r=>r.json()).then(x=>x.generation===2)`,'first new generation');await wait(`${frame} == null`,'active viewer cleared by watch');
  if(await ev(`fetch(${JSON.stringify(blob2)}).then(()=>true,()=>false)`))throw Error('active blob remained readable after watch');await shot('viewer-watch-closed');
  await wait(`${item} != null`,'fresh material');await scroll(item);await click(item);await wait(`document.querySelector('.finance-cell')?.innerText.includes('synthetic 42')`,'fresh cell');
  await scroll(source);await call('Fetch.enable',{patterns:[{urlPattern:'*/api/features/enterprise_finance/viewer/read?*',requestStage:'Response'}]});await click(source);
  for(let i=0;i<200&&!paused;i++)await pause(50);if(!paused)throw Error('range response not intercepted');await click(`document.querySelector('#fixture-invalidate')`);
  await wait(`fetch('/api/features/enterprise_access/context').then(r=>r.json()).then(x=>x.generation===3)`,'new generation');await wait(`!document.querySelector('iframe[title="财务原文 PDF"]')`,'viewer cleared');
  const held=paused,bodyBefore=await ev('window.__viewerBodies');await call('Fetch.continueRequest',{requestId:held.requestId});await call('Fetch.disable');for(let i=0;i<100&&!finished.has(held.networkId);i++)await pause(50);if(!finished.has(held.networkId))throw Error('late range network body not completed');await wait(`window.__viewerBodies > ${bodyBefore}`,'late range body consumed');await pause(400);
  if(await ev(`${frame} != null`))throw Error('late range installed viewer');if(await ev(`fetch(${JSON.stringify(blob2)}).then(()=>true,()=>false)`))throw Error('prior blob remained readable');await shot('viewer-after');
  const final=await ev(`fetch('/fixture-meta').then(r=>r.json())`);await writeFile(`${out}/viewer-result.json`,JSON.stringify({status:'PASS_FIXTURE',size:meta.size,sha256:meta.sha256,reads:final.reads,releases:final.releases,page:2,activeBlobRevokedByWatch:true,lateRangeNetworkCompleted:true,lateRangeArrayBufferCompleted:true},null,2)+'\n');console.log('VIEWER_BROWSER_FIXTURE_PASS',JSON.stringify({size:meta.size,sha256:meta.sha256,reads:final.reads,releases:final.releases}));await call('Browser.close');
  }
 } catch(e){console.error(e.stack);if(socket?.readyState===1)try{const shot=await call('Page.captureScreenshot',{format:'png'});await writeFile(`${out}/viewer-failure.png`,Buffer.from(shot.data,'base64'));}catch{}process.exitCode=1;}finally{socket?.close();}
}

test('same mounted answer exposes original after capability refresh and opens its exact citation',async()=>{
 const {mountEnterprise}=await import('../../../web/shell/enterprise.js');
 const {mountAnswers}=await import('../../../web/features/enterprise_finance/answers.js');
 const roots=[], closed=[], opened=[], changes=new Set(); let available=false, answerController, materialOptions, answerPort, materialButton, materialNote;
 class DOM {
  constructor(doc){this.ownerDocument=doc;this.children=[];this.dataset={};this.listeners={};this.html='';}
  append(...nodes){for(const n of nodes){n.parent=this;this.children.push(n)}}
  replaceChildren(...nodes){this.children=nodes}
  setAttribute(){} addEventListener(k,f){this.listeners[k]=f} removeEventListener(k){delete this.listeners[k]}
  remove(){if(this.parent)this.parent.children=this.parent.children.filter(x=>x!==this)}
  set innerHTML(v){this.html=v;this.answerButton=v.includes('data-finance-source="0"') ? {dataset:{financeSource:'0'},disabled:false,closest(s){return s==='[data-finance-source]'?this:null}} : null} get innerHTML(){return this.html}
  querySelectorAll(selector){return selector==='.finance-cell button' && this.sourceButton ? [this.sourceButton] : selector==='p' && this.sourceNote ? [this.sourceNote] : selector==='[data-finance-source]' && this.answerButton ? [this.answerButton] : []} querySelector(){return null}
 }
 const doc={};doc.createElement=()=>new DOM(doc);doc.defaultView={Blob,crypto:webcrypto,URL:{createObjectURL:()=> 'blob:synthetic',revokeObjectURL(){}}};
 const root=new DOM(doc),cell={...citation,revision:'r2',text:'67535',verification_status:'unverified'};
 const original={get available(){return available},subscribe(f){changes.add(f);return()=>changes.delete(f)},open:async req=>{opened.push(req);return {viewer_id:(opened.length===1?'a':'b').repeat(32),document_id:req.document_id,revision:req.revision,locator:{kind:'page',page:req.citation.page},mime:'application/pdf',size:bytes.length,sha256:sha}},read:async()=>bytes,close:async id=>closed.push(id)};
 const config={intentScope:{customer:'c',principal:'p',session:'s',generation:1},materials:{},original,newKey:()=> 'key',answers:{ask:async()=>{available=true;for(const f of changes)f(true);return {outcome:'success',payload:{revision:'r2',answer:'same answer',citations:[cell]}}}},loader:async path=>path.includes('materials')?{mountMaterials:(r,o)=>{roots.push(r);materialOptions=o;materialButton=r.sourceButton={textContent:'打开原文位置',disabled:true,title:'原文服务未配置'};materialNote=r.sourceNote={textContent:'原文服务未配置',hidden:false};return ()=>{}}}:{mountAnswers:(r,p,o)=>{roots.push(r);answerPort=p;answerController=mountAnswers(r,p,o);return answerController}}};
 const dispose=mountEnterprise({root,fixture:false},'enterprise_finance',config);await dispose.ready;materialOptions.onSelection({revision:'r2'});assert.equal(typeof answerPort.openSource,'undefined');assert.equal(materialOptions.api.sourceConfigured,true);assert.equal(typeof materialOptions.api.openSource,'undefined');
 await answerController.ask('q');assert.equal(answerController.state.answer.answer,'same answer');assert.equal(typeof answerPort.openSource,'function');assert.equal(typeof materialOptions.api.openSource,'function');assert.equal(materialButton.disabled,false);assert.equal(materialNote.hidden,true);
 assert.equal(roots[1].answerButton.disabled,false);roots[1].listeners.click({target:roots[1].answerButton});for(let i=0;i<30 && !root.children[0]?.children.some(n=>n.children?.some(x=>x.src));i++) await new Promise(r=>setImmediate(r));assert.deepEqual(opened,[{document_id:'d',revision:'r2',citation:{page:2,table:1,row:3,column:4}}]);assert.equal(answerController.state.revision,'r2');assert.equal(answerController.state.answer.citations[0],cell);assert.equal(roots.length,2);
 available=false;for(const f of changes)f(false);assert.equal(roots[1].answerButton.disabled,true);await new Promise(r=>setImmediate(r));assert.deepEqual(closed,['a'.repeat(32)]);available=true;for(const f of changes)f(true);assert.equal(roots[1].answerButton.disabled,false);roots[1].listeners.click({target:roots[1].answerButton});for(let i=0;i<30 && opened.length<2;i++) await new Promise(r=>setImmediate(r));assert.deepEqual(opened[1],opened[0]);for(let i=0;i<30 && !root.children[0]?.children.some(n=>n.children?.some(x=>x.src));i++) await new Promise(r=>setImmediate(r));available=false;for(const f of changes)f(false);await new Promise(r=>setImmediate(r));assert.deepEqual(closed,['a'.repeat(32),'b'.repeat(32)]);assert.equal(typeof answerPort.openSource,'undefined');assert.equal(materialButton.disabled,true);assert.equal(materialNote.hidden,false);assert.equal(answerController.state.answer.answer,'same answer');dispose();
});


test('configured but unavailable material source stays disabled and is not called unconfigured',async()=>{
 const {mountMaterials}=await import('../../../web/features/enterprise_finance/materials.js');
 class N {constructor(){this.children=[];this.listeners={};this.classList={add(){}};this.textContent='';this.disabled=false;}appendChild(x){this.children.push(x)}replaceChildren(){this.children=[]}setAttribute(){}addEventListener(k,f){this.listeners[k]=f}}
 const prior=globalThis.document;globalThis.document={createElement:()=>new N()};const root=new N(),ok=payload=>({version:'c-f/1.0',outcome:'success',reason:null,payload});
 const cell={document_id:'d',revision:'r1',page:2,table:1,row:3,column:4,text:'42',verification_status:'unverified'};
 const api={sourceConfigured:true,list:async()=>ok([{document_id:'d',revision:'r1',title:'Doc'}]),read:async()=>ok({document_id:'d',revision:'r1',cells:[cell]}),revise:async()=>{throw Error('unused')}};
 const store={getItem(){return null},setItem(){},removeItem(){}};const find=(n,t)=>n.textContent===t?n:n.children.map(c=>find(c,t)).find(Boolean);
 try {const dispose=mountMaterials(root,{mode:'fixture',api,operationStore:store});await new Promise(r=>setImmediate(r));await find(root,'Doc · r1').listeners.click();assert.ok(find(root,'原文当前不可用，请检查授权与服务状态'));assert.equal(find(root,'打开原文位置').disabled,true);dispose();}
 finally {if(prior===undefined)delete globalThis.document;else globalThis.document=prior;}
});
