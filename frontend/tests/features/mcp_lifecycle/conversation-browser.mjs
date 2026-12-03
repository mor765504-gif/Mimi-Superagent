import {reloadDocument} from './navigation.mjs';
import {writeFile} from 'node:fs/promises';
import {setTimeout as pause} from 'node:timers/promises';
const [port,out,httpPort,phase]=process.argv.slice(2),base=`http://127.0.0.1:${httpPort}`;
const page=(await(await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(x=>x.type==='page');
if(!page?.webSocketDebuggerUrl)throw Error('CDP page target missing webSocketDebuggerUrl');
const ws=new WebSocket(page.webSocketDebuggerUrl);let seq=0,wsFailure=null;const pending=new Map(),requests=[],bodies=[];
const rejectPending=err=>{
 const error=err instanceof Error?err:Error(String(err));
 if(!wsFailure)wsFailure=error;
 for(const [id,p] of pending){pending.delete(id);p.reject(wsFailure);}
};
ws.addEventListener('close',e=>rejectPending(Error(`CDP WebSocket closed unexpectedly (code=${e.code}, reason=${e.reason||'none'})`)));
ws.addEventListener('error',e=>rejectPending(Error(`CDP WebSocket error: ${e?.message||e?.error?.message||'connection error'}`)));
await new Promise((resolve,reject)=>{
 if(wsFailure)return reject(wsFailure);
 const onOpen=()=>{cleanup();resolve();};
 const onClose=e=>{cleanup();reject(wsFailure||Error(`CDP WebSocket closed before open (code=${e.code}, reason=${e.reason||'none'})`));};
 const onError=e=>{cleanup();reject(wsFailure||Error(`CDP WebSocket error before open: ${e?.message||e?.error?.message||'connection error'}`));};
 const cleanup=()=>{ws.removeEventListener('open',onOpen);ws.removeEventListener('close',onClose);ws.removeEventListener('error',onError);};
 ws.addEventListener('open',onOpen);ws.addEventListener('close',onClose);ws.addEventListener('error',onError);
});
ws.addEventListener('message',e=>{const m=JSON.parse(e.data);if(m.method==='Network.responseReceived')requests.push(m.params);if(m.method==='Network.loadingFinished')bodies.push(m.params);if(m.method==='Fetch.requestPaused')globalThis.pausedResponse=m.params;const p=pending.get(m.id);if(p){pending.delete(m.id);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}});
const call=(method,params={})=>new Promise((resolve,reject)=>{
 if(wsFailure||ws.readyState>=WebSocket.CLOSING){reject(wsFailure||Error(`CDP WebSocket not open (readyState=${ws.readyState})`));return;}
 const id=++seq;pending.set(id,{resolve,reject});
 try{ws.send(JSON.stringify({id,method,params}));}catch(err){pending.delete(id);reject(err);}
});
const ev=async expression=>{const r=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
const wait=async e=>{for(let i=0;i<750;i++){if(await ev(e))return;await pause(40);}throw Error('timeout '+e);};
const pointer=async expression=>{
 await ev(`(${expression})?.scrollIntoView({block:'center'})`);await pause(120);
 const point=await ev(`(()=>{const e=${expression};if(!e)throw Error('missing target');const r=e.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2,top=document.elementFromPoint(x,y);if(!(top===e||e.contains(top)))throw Error('target obscured: '+e.textContent);return{x,y}})()`);
 await call('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...point});await call('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...point});
};
const shot=async name=>{const r=await call('Page.captureScreenshot');await writeFile(out+'/'+name+'.png',Buffer.from(r.data,'base64'));};
try {
 await call('Page.enable');await call('Runtime.enable');await call('Network.enable');await call('Network.setCacheDisabled',{cacheDisabled:true});await call('Emulation.setDeviceMetricsOverride',{width:1280,height:900,deviceScaleFactor:1,mobile:false});await call('Page.navigate',{url:base});await wait('window.ui26?.ready');const data=await ev(`fetch('/fixture-data').then(r=>r.json())`),g=data.group,side=data.side;
 await wait(`document.body.textContent.includes('REAL preboot group') && document.body.textContent.includes('REAL preboot side')`);if(await ev(`document.querySelector('#list').textContent.includes('秘秘小组')`))throw Error('sample group survived');
 const metrics=await ev(`({mounted:window.ui26.mounted,resources:performance.getEntriesByType('resource').map(x=>({name:new URL(x.name).pathname,bytes:x.decodedBodySize,transfer:x.transferSize,duration:x.duration}))})`);await writeFile(out+'/cold-home-metrics.json',JSON.stringify(metrics,null,2));
 await pointer(`document.querySelector('#overview-enter')`);await shot('cold-home');
 const open=async sid=>ev(`window.ui26.ctx.dispatch('chat:open',{id:${JSON.stringify(sid)}})`);
 const send=async text=>{await ev(`window.ui26.ctx.dispatch('chat:send',{value:${JSON.stringify(text)}})`);await wait(`document.querySelector('#thread').textContent.includes(${JSON.stringify(text)})`);};
 // Ordinary first, then real sidebar group and authorized member.
 await send('ordinary preserved');await pointer(`document.querySelector('[data-act="view"][data-id="'+${JSON.stringify(g.resource_id)}+'"]')`);await wait(`window.ui26.ctx.prototype.get('view')===${JSON.stringify(g.resource_id)}`);await ev(`window.ui26.ctx.dispatch('mention-menu',{element:document.querySelector('[data-act="mention-menu"]')})`);await ev(`window.ui26.ctx.dispatch('mention',{id:'seat-a'})`);await send('group via sidebar');
 await ev(`window.ui26.ctx.dispatch('chat:sessions',{})`);await pointer(`document.querySelector('[data-act="chat:open"][data-id="'+${JSON.stringify(side.session_id)}+'"]')`);await wait(`window.ui26.ctx.prototype.get('view')===${JSON.stringify(side.resource_id)}`);await send('side independent');
 await ev(`window.ui26.ctx.dispatch('chat:sessions',{})`);await pointer(`document.querySelector('[data-act="chat:open"][data-id="'+${JSON.stringify(g.session_id)}+'"]')`);await wait(`window.ui26.ctx.prototype.get('view')===${JSON.stringify(g.resource_id)}`);await ev(`window.ui26.ctx.dispatch('mention',{id:'seat-a'})`);await send('group via session menu mapping');await ev(`document.querySelector('#input').value='restored group draft';document.querySelector('#input').dispatchEvent(new Event('input',{bubbles:true}))`);await reloadDocument({call,ev,wait});await wait(`window.ui26.ctx.prototype.get('view')===${JSON.stringify(g.resource_id)} && document.querySelector('#input').value==='restored group draft'`);await ev(`window.ui26.ctx.dispatch('mention-menu',{element:document.querySelector('[data-act="mention-menu"]')})`);await ev(`window.ui26.ctx.dispatch('mention',{id:'seat-a'})`);await send('group after restore');
 await open('session-a');await ev(`document.querySelector('#input').value='ordinary draft survives';document.querySelector('#input').dispatchEvent(new Event('input',{bubbles:true}));fetch('/fixture-fail')`);await reloadDocument({call,ev,wait});await wait(`document.querySelector('#input').value==='ordinary draft survives'`);await send('ordinary during mapping failure');
 const failed=await ev(`window.ui26.ctx.dispatch('chat:open',{id:${JSON.stringify(side.session_id)}}).then(()=>false,()=>true)`);if(!failed||await ev(`window.ui26.ctx.prototype.get('view')!=='mimi'`))throw Error('failed mapping fell back or changed view');await ev(`fetch('/fixture-fail')`);await ev(`window.ui26.ctx.dispatch('groups:refresh')`);await open(side.session_id);await send('side after retry');
 const result=await ev(`fetch('/fixture-data').then(r=>r.json())`);const groupPosts=result.posts.filter(p=>p.path.includes(g.session_id));if(groupPosts.length!==3||groupPosts.some(p=>p.body.group_id!==g.group_id||p.body.group_expected_version!==g.version||p.body.seat_id!=='seat-a'))throw Error('group authority payload missing');if(!result.native_calls.some(c=>c.method==='POST'&&c.path.includes(g.session_id)&&c.body.require_model_lock===true))throw Error('configured dispatcher never reached native SSE');
 const histories={};for(const sid of ['session-a',g.session_id,side.session_id])histories[sid]=await ev(`fetch('/api/features/target_role/sessions/'+${JSON.stringify(sid)}+'/messages').then(r=>r.json())`);if(!JSON.stringify(histories[g.session_id]).includes('group after restore')||!JSON.stringify(histories[side.session_id]).includes('side after retry')||JSON.stringify(histories['session-a']).includes('side independent'))throw Error('history isolation failed');
 await writeFile(out+'/result.json',JSON.stringify({status:'PASS',result,histories},null,2));await shot('after-retry');console.log('PASS actual Core groups/sides preboot/sidebar/menu/restore/send/receipt/history/retry');
} catch(error){let body='';if(!wsFailure&&ws.readyState===WebSocket.OPEN){try{body='\n'+await ev('document.body.innerText');await shot('failure');}catch{}}await writeFile(out+'/failure.txt',String(error)+body);throw error;} finally {ws.close();}
