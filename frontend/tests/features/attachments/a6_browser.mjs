// One native U01 turn; actual selected-file inputs and a fresh browser reload.
import {readFile,writeFile} from 'node:fs/promises';
import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import assert from 'node:assert/strict';
import path from 'node:path';
const [out,tokenFD,textFile,imageFile]=process.argv.slice(2);
const linksOnly=process.argv.includes('--links-only');
const localLinks=process.argv.includes('--local-links');
const token=readFileSync(Number(tokenFD),'utf8').trim(),base='http://127.0.0.1:18265';
const report={checks:[],served:{},boundary:'ACTUAL_CANDIDATE_NATIVE_WITH_EXPLICIT_HOST_DI_MODEL_AND_SOURCE_FIXTURES'};
let socket;
const sha=b=>createHash('sha256').update(b).digest('hex');
async function until(fn,label){for(let i=0;i<600;i++){if(await fn())return;await new Promise(r=>setTimeout(r,100));}throw Error('timeout '+label);}
const check=(name,fn)=>{try{fn();report.checks.push({name,status:'PASS'});}catch(e){report.checks.push({name,status:'FAIL',error:e.message});}};
try {
 const pages=await (await fetch('http://127.0.0.1:18391/json/list')).json();
 socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
 await new Promise((res,rej)=>{socket.onopen=res;socket.onerror=rej;});
 let seq=0;const pending=new Map();report.exceptions=[];report.requests=[];
 socket.onmessage=e=>{const m=JSON.parse(e.data);if(m.id){const p=pending.get(m.id);if(!p)return;pending.delete(m.id);clearTimeout(p.timer);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}
  else if(m.method==='Runtime.exceptionThrown')report.exceptions.push(m.params.exceptionDetails);
  else if(m.method==='Network.requestWillBeSent'){const r=m.params.request;if(r.url.includes('/api/features/'))report.requests.push({url:r.url,method:r.method,body:r.postData});}};
 const cdp=(method,params={})=>new Promise((resolve,reject)=>{const id=++seq,timer=setTimeout(()=>{pending.delete(id);reject(Error('CDP timeout '+method));},90000);pending.set(id,{resolve,reject,timer});socket.send(JSON.stringify({id,method,params}));});
 const ev=async expression=>{const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
 const call=async(route,body)=>{const r=await fetch(base+route,{method:body?'POST':'GET',headers:{Cookie:'ui26_test_session='+token,'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});const data=await r.json();assert.equal(r.status,200,JSON.stringify(data));return data;};
 const image=await readFile(imageFile),text=await readFile(textFile);
 for(const method of ['Runtime.enable','Page.enable','Network.enable','DOM.enable'])await cdp(method);
 await cdp('Network.setCookie',{name:'ui26_test_session',value:token,url:base,httpOnly:true,sameSite:'Strict'});
 await cdp('Network.setBlockedURLs',{urls:['https://*','http://fonts.*']});
 await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
 await cdp('Page.navigate',{url:base+'/'});await until(()=>ev('window.ui26?.ready===true'),'normal boot');
 report.boot=await ev('({mounted:window.ui26.mounted,failed:window.ui26.failed,fixture:window.ui26.ctx.fixture})');
 const expected=await ev(`(async()=>{const {featureEntries}=await import('/web/shell/feature-registry.generated.js');return featureEntries.map(e=>e.id)})()`);
 if(localLinks) check('normal bootstrap mounts attachment feature',()=>{assert.equal(report.boot.fixture,false);assert.deepEqual(report.boot.failed,[]);assert.ok(report.boot.mounted.includes('attachments'));});
 else check('normal bootstrap preserves complete candidate registry',()=>{assert.equal(report.boot.fixture,false);assert.deepEqual(report.boot.failed,[]);assert.deepEqual(report.boot.mounted,expected);});
 for(const file of ['web/features/attachments/feature.js','web/shared/materials/client.js','web/shared/materials/links.js','web/features/target_role/feature.js','web/shared/chat/send.js','web/shared/chat/session.js','web/shared/chat/stream.js','web/shell/runtime.js','web/shell/feature-registry.generated.js'])report.served[file]=sha(Buffer.from(await (await fetch(base+'/'+file)).arrayBuffer()));
 if(!linksOnly){
 await ev(`window.u09Errors=[];window.ui26.ctx.on('shell:error',e=>window.u09Errors.push({action:e.action,code:e.error?.code,message:e.error?.message}));window.ui26.ctx.dispatch('chat:open',{view:'mimi',session_id:'session-a'})`);
 const items=()=>ev(`(async()=>{const {getAttachments}=await import('/web/features/attachments/feature.js');return getAttachments(window.ui26.ctx).items().map(x=>({request_key:x.request_key,status:x.status,session_id:x.session_id,material_ref:x.material_ref,error:x.error}));})()`);
 async function select(selector,file){const {root}=await cdp('DOM.getDocument');const {nodeId}=await cdp('DOM.querySelector',{nodeId:root.nodeId,selector});assert.ok(nodeId);await cdp('DOM.setFileInputFiles',{nodeId,files:[path.resolve(file)]});}
 await select('#file-in',textFile);await until(async()=>{const rows=await items();return rows.length===1&&['registered','failed'].includes(rows[0].status)},'text upload');
 await select('#img-in',imageFile);await until(async()=>{const rows=await items();return rows.length===2&&rows.every(x=>['registered','failed'].includes(x.status));},'image upload');
 report.uploads=await items();assert.ok(report.uploads.every(x=>x.status==='registered'),JSON.stringify(report.uploads));
 check('actual file inputs privately upload two complete MaterialRefs in A',()=>{assert.equal(report.uploads.length,2);for(const [i,row] of report.uploads.entries()){assert.equal(row.session_id,'session-a');assert.equal(row.material_ref.sha256,sha(i===0?text:image));}});
 // Dispatch exactly the actual U01 action, then change the real active view.
 await ev(`window.u09Send=window.ui26.ctx.dispatch('chat:send',{view:'mimi',value:'U09 a6 synthetic attachment history check. Do not call tools.'}).then(x=>({status:x.status,run_id:x.run_id,messages:x.messages}),e=>({error:e.message,code:e.code}));true`);
 await ev(`window.ui26.ctx.dispatch('chat:open',{view:'a6-secondary',session_id:'session-b'})`);
 report.send=await ev('window.u09Send');report.postSendItems=await items();report.shellErrors=await ev('window.u09Errors');
 report.nativeHistory=await call('/api/features/target_role/sessions/session-a/messages');
 const users=report.nativeHistory.data.filter(m=>m.role==='user');assert.equal(users.length,1,JSON.stringify(report.send));const user=users[0];report.message_id=String(user.id);
 check('one actual native user message carries exact refs and A identity',()=>{assert.ok(user.native_message_identity);assert.equal(user.session_id,'session-a');assert.equal(user.native_message_identity.origin_session_id,'session-a');assert.equal(user.native_message_identity.run_id,report.send.run_id);assert.equal(String(user.native_message_identity.message_id),String(user.id));const m=user.content.match(/```mimi-materials\n(.*?)\n```/s);assert.ok(m);assert.deepEqual(JSON.parse(m[1]),report.uploads.map(x=>x.material_ref));assert.equal(report.send.status,'completed');});
 report.bound=await call('/api/features/attachments/history?'+new URLSearchParams({session_id:'session-a',message_id:report.message_id}));
 check('actual U01 completion commits every upload to original native message',()=>{assert.equal(report.bound.attachments.length,2,JSON.stringify(report.send));for(const row of report.bound.attachments){assert.equal(row.status,'bound');assert.equal(row.session_id,'session-a');assert.equal(String(row.message_id),report.message_id);assert.deepEqual(row.material_ref,report.uploads.find(x=>x.request_key===row.request_key).material_ref);}});
 await cdp('Page.reload',{ignoreCache:true});await until(()=>ev('window.ui26?.ready===true'),'reload');
 await ev(`window.ui26.ctx.dispatch('chat:open',{view:'mimi',session_id:'session-a'})`);
 report.reloadHistory=await call('/api/features/target_role/sessions/session-a/messages');
 report.reloadBindings=await call('/api/features/attachments/history?'+new URLSearchParams({session_id:'session-a',message_id:report.message_id}));
 check('reload actual native and attachment history retain exact message/session/refs',()=>{assert.deepEqual(report.reloadHistory.data,report.nativeHistory.data);assert.deepEqual(report.reloadBindings,report.bound);assert.equal(report.reloadBindings.attachments.length,2);});
 report.readback=[];
 for(const row of report.uploads){const original=await call('/api/features/attachments/original?'+new URLSearchParams({session_id:'session-a',request_key:row.request_key}));const bytes=Buffer.from(original.content_base64,'base64');report.readback.push({request_key:row.request_key,sha256:sha(bytes),bytes:bytes.length,ref:original.material_ref});assert.deepEqual(original.material_ref,row.material_ref);assert.equal(sha(bytes),row.material_ref.sha256);}
 check('after reload authenticated actual U09 originals match selected byte hashes',()=>assert.equal(report.readback.length,2));
 const anon=await fetch(base+'/api/features/attachments/original?'+new URLSearchParams({session_id:'session-a',request_key:report.uploads[0].request_key}));report.anonymous_status=anon.status;
 check('original route rejects unauthenticated read',()=>assert.equal(anon.status,401));
 report.historyDOM=await ev(`({buttons:[...document.querySelectorAll('[data-material-history] [data-act="attachment-original"]')].map(x=>({session:x.dataset.session,key:x.dataset.key,text:x.textContent})),canonicalNodes:[...document.querySelectorAll('[data-message-id]')].map(x=>({message:x.dataset.messageId,session:x.dataset.sessionId}))})`);
 check('reload renders original attachment controls without test invoking renderer',()=>{assert.equal(report.historyDOM.buttons.length,2);for(const row of report.historyDOM.buttons)assert.equal(row.session,'session-a');});
 await writeFile(path.join(out,'reload.png'),Buffer.from((await cdp('Page.captureScreenshot',{format:'png'})).data,'base64'),{flag:'wx'});
 }
 // Separate capture/download from delivery. No apply/dismiss or model analysis.
 const source=await call('/api/features/u09-a6/source');report.source=source;
 if(localLinks){
  const [a,b]=source.sessions;
  const items=()=>ev(`(async()=>{const {getAttachments}=await import('/web/features/attachments/feature.js');return getAttachments(window.ui26.ctx).items().map(x=>({request_key:x.request_key,status:x.status,session_id:x.session_id,material_ref:x.material_ref}));})()`);
  const open=async sid=>{await ev(`window.ui26.ctx.dispatch('chat:open',{view:'mimi',session_id:${JSON.stringify(sid)}})`);};
  const click=async selector=>{
   const pt=await ev(`(()=>{const el=document.querySelector(${JSON.stringify(selector)});if(!el)throw Error('missing '+${JSON.stringify(selector)});el.scrollIntoView({block:'center'});const r=el.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2;const top=document.elementFromPoint(x,y);if(!r.width||!r.height||!(el===top||el.contains(top)))throw Error('element not visible '+${JSON.stringify(selector)});return {x,y}})()`);
   await cdp('Input.dispatchMouseEvent',{type:'mousePressed',x:pt.x,y:pt.y,button:'left',clickCount:1});
   await cdp('Input.dispatchMouseEvent',{type:'mouseReleased',x:pt.x,y:pt.y,button:'left',clickCount:1});
  };
  const dismissOverview=async()=>{if(await ev(`!!document.querySelector('#mimi-overview[open]')`)) await click('#overview-enter');};
  await dismissOverview();
  const lookup=async(sid,key)=>call('/api/features/attachments/links/lookup',{session_id:sid,request_key:key});
  await open(a);
  await ev(`window.prompt=()=>${JSON.stringify(source.url)}`);
  await until(()=>ev(`!!document.querySelector('.rs-nav[data-act="attachment-link"]')`),'sidebar link');
  await click('.rs-nav[data-act="attachment-link"]');
  await until(()=>ev(`!!document.querySelector('#menu [data-act="attachment-link-apply"]')`),'IANA local preview');
  const first=await ev(`(()=>{const x=document.querySelector('#menu [data-act="attachment-link-apply"]');return {key:x.dataset.linkKey,sid:x.dataset.session,text:document.querySelector('#menu').innerText}})()`);
  check('sidebar creates actual IANA preview in C1 session A',()=>{assert.equal(first.sid,a);assert.ok(first.text.includes('IANA'));assert.ok(first.text.includes(source.url));});
  await cdp('Page.reload',{ignoreCache:true});await until(()=>ev('window.ui26?.ready===true'),'preview reload');
  await dismissOverview();
  await open(a);
  await until(()=>ev(`!!document.querySelector('#menu [data-act="attachment-link-apply"]')`),'restored preview');
  const restoredKey=await ev(`document.querySelector('#menu [data-act="attachment-link-apply"]').dataset.linkKey`);
  check('reload restores preview using same key without refetch',()=>{assert.equal(restoredKey,first.key);assert.equal(report.requests.filter(x=>x.url.endsWith('/links/create')).length,1);});
  assert.equal(await ev(`!!document.querySelector('#mimi-overview[open]')`),false);
  await writeFile(path.join(out,'debug-visible.png'),Buffer.from((await cdp('Page.captureScreenshot',{format:'png'})).data,'base64'),{flag:'wx'});
  assert.equal(await ev(`(()=>{const m=document.querySelector('#menu'),b=m.querySelector('[data-act="attachment-link-apply"]'),r=b.getBoundingClientRect(),e=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);return m.classList.contains('open')&&m.innerText.includes('IANA')&&(e===b||b.contains(e))})()`),true);
  await writeFile(path.join(out,'visible-iana-preview.png'),Buffer.from((await cdp('Page.captureScreenshot',{format:'png'})).data,'base64'),{flag:'wx'});
  const viewport=await ev(`(()=>{const p=document.querySelector('[data-link-preview-scroll]'),buttons=[...document.querySelectorAll('#menu [data-act="attachment-link-apply"],#menu [data-act="attachment-link-dismiss"]')];return {width:innerWidth,height:innerHeight,scrollable:p.scrollHeight>p.clientHeight,buttons:buttons.map(b=>{const r=b.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2,e=document.elementFromPoint(x,y);return y>=0&&y<innerHeight&&(e===b||b.contains(e))})}})()`);
  check('1000px viewport keeps both buttons accessible and preview scrollable',()=>{assert.equal(viewport.width,1440);assert.equal(viewport.height,1000);assert.equal(viewport.scrollable,true);assert.deepEqual(viewport.buttons,[true,true]);});
  const scrollPoint=await ev(`(()=>{const r=document.querySelector('[data-link-preview-scroll]').getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2}})()`);
  await cdp('Input.dispatchMouseEvent',{type:'mouseWheel',...scrollPoint,deltaY:350,deltaX:0});
  await until(()=>ev(`document.querySelector('[data-link-preview-scroll]').scrollTop>0`),'preview scroll');
  const buttonsAfterScroll=await ev(`([...document.querySelectorAll('#menu [data-act="attachment-link-apply"],#menu [data-act="attachment-link-dismiss"]')].map(b=>{const r=b.getBoundingClientRect(),e=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);return e===b||b.contains(e)}))`);
  check('mouse wheel scrolls preview without hiding actions',()=>assert.deepEqual(buttonsAfterScroll,[true,true]));
  await cdp('Input.dispatchKeyEvent',{type:'keyDown',key:'Escape',code:'Escape',windowsVirtualKeyCode:27});
  await cdp('Input.dispatchKeyEvent',{type:'keyUp',key:'Escape',code:'Escape',windowsVirtualKeyCode:27});
  const menuOpenAfterEscape=await ev(`document.querySelector('#menu').classList.contains('open')`);
  check('Escape closes preview menu',()=>assert.equal(menuOpenAfterEscape,false));
  await open(b); await open(a);
  await until(()=>ev(`!!document.querySelector('#menu.open [data-act="attachment-link-apply"]')`),'preview after session return');
  assert.equal(await ev(`document.querySelector('#menu [data-act="attachment-link-apply"]').dataset.linkKey`),first.key);
  await click('#menu [data-act="attachment-link-apply"]');
  await until(async()=> (await lookup(a,first.key)).status==='applied','apply');
  await until(async()=> (await items()).some(x=>x.session_id===a&&x.status==='registered'),'attachment applied');
  const applied=await lookup(a,first.key);
  await open(b);
  await ev(`window.prompt=()=>${JSON.stringify(source.url)}`);
  const inB=await items();
  check('session switch isolates A draft from B',()=>assert.ok(!inB.some(x=>x.session_id===a)));
  await click('.rs-nav[data-act="attachment-link"]');
  await until(()=>ev(`!!document.querySelector('#menu [data-act="attachment-link-dismiss"][data-session=${JSON.stringify(b)}]')`),'B preview');
  const second=await ev(`document.querySelector('#menu [data-act="attachment-link-dismiss"]').dataset.linkKey`);
  assert.notEqual(first.key,second);
  await click('#menu [data-act="attachment-link-dismiss"]');
  await until(async()=> (await lookup(b,second)).status==='dismissed','dismiss');
  await open(a);
  await cdp('Page.reload',{ignoreCache:true});await until(()=>ev('window.ui26?.ready===true'),'local reload');
  await dismissOverview();
  await open(a);
  await until(async()=> (await items()).some(x=>x.session_id===a&&x.request_key===applied.upload_request_key),'applied restoration');
  const restored=await items();
  const original=await call('/api/features/attachments/original?'+new URLSearchParams({session_id:a,request_key:applied.upload_request_key}));
  check('reload restores exact applied original and readback',()=>{assert.deepEqual(restored.find(x=>x.request_key===applied.upload_request_key).material_ref,applied.material_ref);assert.deepEqual(original.material_ref,applied.material_ref);assert.equal(sha(Buffer.from(original.content_base64,'base64')),applied.material_ref.sha256);});
  const before=report.requests.filter(x=>x.url.endsWith('/links/create')).length;
  assert.equal(before,2);
  assert.equal((await lookup(b,second)).status,'dismissed');
  check('apply, dismiss and reload do not repeat creation',()=>assert.equal(report.requests.filter(x=>x.url.endsWith('/links/create')).length,2));
  await writeFile(path.join(out,'local-preview.png'),Buffer.from((await cdp('Page.captureScreenshot',{format:'png'})).data,'base64'),{flag:'wx'});
 } else {
 await ev(`window.ui26.ctx.dispatch('chat:open',{view:'mimi',session_id:'session-a'})`);
 report.link=await ev(`window.ui26.ctx.dispatch('attachment-link',{value:${JSON.stringify(source.url)},requested_outputs:[]})`);
 const originals=report.link.files.filter(f=>f.material_ref);assert.equal(originals.length,1,JSON.stringify(report.link));const original=originals[0];
 check('actual LinkHost adopts public source original and never claims delivery',()=>{assert.equal(report.link.cards_delivered,false);assert.ok(report.link.phases.some(p=>p.phase==='adopt'&&p.status==='ok'));assert.ok(report.link.phases.filter(p=>p.phase==='deliver').every(p=>p.dispatched===false));assert.ok(report.link.files.every(f=>f.delivery_message_id==null));});
 const valid=await ev(`(async()=>{const {signedPreview}=await import('/web/shared/materials/links.js');return signedPreview(${JSON.stringify(original)})})()`);assert.equal(valid,original.download_url);
 const download=await fetch(valid,{headers:{Cookie:'ui26_test_session='+token}});const bytes=Buffer.from(await download.arrayBuffer());
 report.signed={status:download.status,sha256:sha(bytes),bytes:bytes.length,expires:original.download_expires_at,anonymous_status:(await fetch(valid)).status};
 check('current signed preview + authenticated existing HTTP original download',()=>{assert.equal(download.status,200);assert.equal(sha(bytes),original.material_ref.sha256);assert.equal(bytes.length,original.size_bytes);assert.equal(report.signed.anonymous_status,403);assert.ok(Date.parse(original.download_expires_at)>Date.now());});
 // The existing attachment-link action above rendered this receipt itself.
 report.previewDOM=await ev(`[...document.querySelectorAll('#menu a')].map(x=>({href:x.href,text:x.textContent}))`);
 check('actual U09 receipt renders a valid signed original link',()=>assert.ok(report.previewDOM.some(x=>x.href===valid)));
 await writeFile(path.join(out,'signed-preview.png'),Buffer.from((await cdp('Page.captureScreenshot',{format:'png'})).data,'base64'),{flag:'wx'});
 }
 report.status=report.checks.some(x=>x.status==='FAIL')?'FAIL':'PASS';
}catch(error){report.status='FAIL';report.error=error.stack;}
finally{if(socket)socket.close();await writeFile(path.join(out,'browser-report.json'),JSON.stringify(report,null,2)+'\n',{flag:'wx'});}
console.log(JSON.stringify({status:report.status,checks:report.checks,error:report.error}));
process.exitCode=report.status==='PASS'?0:1;
