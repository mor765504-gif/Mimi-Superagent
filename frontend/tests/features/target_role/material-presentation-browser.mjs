// One native U01 turn; actual selected-file inputs and a fresh browser reload.
import {readFile,writeFile} from 'node:fs/promises';
import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import assert from 'node:assert/strict';
import path from 'node:path';
const [out,tokenFD,textFile,imageFile]=process.argv.slice(2);
const linksOnly=false;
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
 check('normal bootstrap preserves complete candidate registry',()=>{assert.equal(report.boot.fixture,false);assert.deepEqual(report.boot.failed,[]);assert.deepEqual(report.boot.mounted,expected);});
 for(const file of ['web/features/attachments/feature.js','web/shared/materials/client.js','web/shared/materials/links.js','web/features/target_role/feature.js','web/features/target_role/material-presentation.js','web/shared/chat/send.js','web/shared/chat/session.js','web/shared/chat/stream.js','web/shell/runtime.js','web/shell/feature-registry.generated.js'])report.served[file]=sha(Buffer.from(await (await fetch(base+'/'+file)).arrayBuffer()));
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
 // U01-owned assertions; all inherited a7 checks remain unchanged.
 await ev(`window.ui26.ctx.dispatch('chat:open',{view:'mimi',session_id:'session-a'})`);
 await until(()=>ev(`document.querySelectorAll('[data-material-history] [data-act="attachment-original"]').length===2`),'post-send original controls');
 report.u01SendText=await ev(`document.querySelector('.mine [data-chat-text]')?.textContent`);
 check('U01 normal native send displays exact human prefix with original chips and no envelope',()=>assert.equal(report.u01SendText,'U09 a6 synthetic attachment history check. Do not call tools.'));
 await writeFile(path.join(out,'u01-send.png'),Buffer.from((await cdp('Page.captureScreenshot',{format:'png'})).data,'base64'),{flag:'wx'});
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
 await until(()=>ev(`document.querySelectorAll('[data-material-history] [data-act="attachment-original"]').length===2`),'normal reload history controls');
 report.historyDOM=await ev(`({buttons:[...document.querySelectorAll('[data-material-history] [data-act="attachment-original"]')].map(x=>({session:x.dataset.session,key:x.dataset.key,text:x.textContent})),canonicalNodes:[...document.querySelectorAll('[data-message-id]')].map(x=>({message:x.dataset.messageId,session:x.dataset.sessionId}))})`);
 check('reload renders original attachment controls without test invoking renderer',()=>{assert.equal(report.historyDOM.buttons.length,2);for(const row of report.historyDOM.buttons)assert.equal(row.session,'session-a');});
 report.u01ReloadText=await ev(`document.querySelector('.mine [data-chat-text]')?.textContent`);
 report.u01ReloadOwnership=await ev(`({rows:(window.ui26.ctx.prototype.get('THREADS').mimi||[]).filter(x=>x.role==='user').map(x=>({role:x.role,who:x.who,message_id:x.message_id,session_id:x.session_id,record:!!x.ui?.record,recordText:x.ui?.record?.text,content:x.content})),userNode:document.querySelector('.mine')?.outerHTML})`);
 check('U01 normal reload displays exact human prefix and retains native full envelope',()=>{assert.equal(report.u01ReloadText,'U09 a6 synthetic attachment history check. Do not call tools.');assert.equal(report.reloadHistory.data.find(x=>x.role==='user').content,user.content);});
 await writeFile(path.join(out,'reload.png'),Buffer.from((await cdp('Page.captureScreenshot',{format:'png'})).data,'base64'),{flag:'wx'});
 const historyRequests=()=>report.requests.filter(r=>r.url.includes('/attachments/history?')).length;
 const beforeRepeat=historyRequests();
 for(let i=0;i<3;i++)await ev(`window.ui26.ctx.dispatch('chat:recover',{})`);
 await ev(`window.ui26.ctx.dispatch('chat:open',{view:'mimi',session_id:'session-a'})`);
 await until(()=>ev(`document.querySelectorAll('[data-material-history] [data-act="attachment-original"]').length===2`),'repeat chips');
 report.repeat={before:beforeRepeat,after:historyRequests(),dom:await ev(`({containers:document.querySelectorAll('[data-material-history]').length,buttons:document.querySelectorAll('[data-material-history] button').length})`)};
 check('repeated actual U01 recovery/redraw reuses history without duplicate chips',()=>{assert.equal(report.repeat.after,report.repeat.before);assert.equal(report.repeat.dom.containers,1);assert.equal(report.repeat.dom.buttons,2);});
 await ev(`window.ui26.ctx.dispatch('chat:open',{view:'a7-secondary',session_id:'session-b'})`);
 report.switchB=await ev(`({buttons:document.querySelectorAll('[data-material-history] button').length,canonical:[...document.querySelectorAll('[data-message-id]')].map(x=>x.dataset.sessionId)})`);
 check('switch to B shows no A attachment controls',()=>assert.equal(report.switchB.buttons,0));
 await ev(`window.ui26.ctx.dispatch('chat:open',{view:'mimi',session_id:'session-a'})`);
 await until(()=>ev(`document.querySelectorAll('[data-material-history] [data-act="attachment-original"]').length===2`),'switch back chips');
 // Click both original buttons through the existing delegated DOM actions.
 const imageRow=report.uploads.find(x=>x.material_ref.mime==='image/png');
 const beforeImage=report.requests.filter(r=>r.url.includes('/attachments/original?')).length;
 await ev(`document.querySelector('[data-material-history] [data-key="${imageRow.request_key}"]').click()`);
 await until(()=>ev(`Boolean(document.querySelector('#menu img')?.naturalWidth===2)`),'image original control');
 report.imageControl={before:beforeImage,after:report.requests.filter(r=>r.url.includes('/attachments/original?')).length,dom:await ev(`({width:document.querySelector('#menu img').naturalWidth,height:document.querySelector('#menu img').naturalHeight,src:document.querySelector('#menu img').src})`)};
 check('image original button performs one authorized read and renders decoded original',()=>{assert.equal(report.imageControl.after-beforeImage,1);assert.equal(report.imageControl.dom.width,2);assert.equal(report.imageControl.dom.height,2);assert.match(report.imageControl.dom.src,/^blob:/);});
 await writeFile(path.join(out,'original-image.png'),Buffer.from((await cdp('Page.captureScreenshot',{format:'png'})).data,'base64'),{flag:'wx'});
 await cdp('Browser.setDownloadBehavior',{behavior:'allow',downloadPath:path.resolve(out,'original-downloads')});
 const textRow=report.uploads.find(x=>x.material_ref.mime==='text/plain');
 const beforeText=report.requests.filter(r=>r.url.includes('/attachments/original?')).length;
 await ev(`document.querySelector('[data-material-history] [data-key="${textRow.request_key}"]').click()`);
 await until(async()=>{try{return sha(await readFile(path.join(out,'original-downloads',textRow.material_ref.original_name)))===textRow.material_ref.sha256;}catch{return false;}},'text original downloaded');
 report.textControl={before:beforeText,after:report.requests.filter(r=>r.url.includes('/attachments/original?')).length,sha256:sha(await readFile(path.join(out,'original-downloads',textRow.material_ref.original_name)))};
 check('text original button downloads exact selected bytes through authorized read',()=>{assert.equal(report.textControl.after-beforeText,1);assert.equal(report.textControl.sha256,textRow.material_ref.sha256);});
 const beforeDispose=historyRequests();
 report.cleanup=await ev(`(async()=>{const {getAttachments}=await import('/web/features/attachments/feature.js');window.dispatchEvent(new Event('pagehide'));let removed=false;try{getAttachments(window.ui26.ctx)}catch{removed=true}window.ui26.ctx.emit('chat:projection',{session_id:'session-a',status:'completed',messages:[{role:'user',native_identity:'verified',message_id:${JSON.stringify(report.message_id)},session_id:'session-a'}]});return {removed}})()`);
 await new Promise(r=>setTimeout(r,150));
 report.cleanup.historyRequestsBefore=beforeDispose;report.cleanup.historyRequestsAfter=historyRequests();
 report.cleanup.originalURLRevoked=await ev(`fetch(${JSON.stringify(report.imageControl.dom.src)}).then(()=>false,()=>true)`);
 check('actual pagehide runtime cleanup removes U09 controller/subscription and revokes original URLs',()=>{assert.equal(report.cleanup.removed,true);assert.equal(report.cleanup.historyRequestsAfter,beforeDispose);assert.equal(report.cleanup.originalURLRevoked,true);});
 }
 report.status=report.checks.some(x=>x.status==='FAIL')?'FAIL':'PASS';
}catch(error){report.status='FAIL';report.error=error.stack;}
finally{if(socket)socket.close();await writeFile(path.join(out,'browser-report.json'),JSON.stringify(report,null,2)+'\n',{flag:'wx'});}
console.log(JSON.stringify({status:report.status,checks:report.checks,error:report.error}));
process.exitCode=report.status==='PASS'?0:1;
