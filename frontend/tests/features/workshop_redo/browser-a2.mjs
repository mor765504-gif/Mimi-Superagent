// Isolated CDP only: real native I0 shell + U18 feature; loopback test host.
import assert from 'node:assert/strict';
import {writeFile} from 'node:fs/promises';
const out = new URL('./evidence/',import.meta.url);
const delay=ms=>new Promise(r=>setTimeout(r,ms));
const tabs=await (await fetch('http://127.0.0.1:18489/json/list')).json();
const target=tabs.find(t=>t.type==='page');
const ws=new WebSocket(target.webSocketDebuggerUrl);
await new Promise((resolve,reject)=>{ws.onopen=resolve;ws.onerror=reject;});
let seq=0;const pending=new Map(),posts=[],errors=[];
ws.onmessage=e=>{const m=JSON.parse(e.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);m.error?p.reject(m.error):p.resolve(m.result);}else{
  if(m.method==='Network.requestWillBeSent'&&m.params.request.method==='POST') posts.push(m.params.request);
  if(m.method==='Runtime.exceptionThrown')errors.push(m.params.exceptionDetails);
}};
const call=(method,params={})=>new Promise((resolve,reject)=>{const id=++seq;pending.set(id,{resolve,reject});ws.send(JSON.stringify({id,method,params}));});
const evaluate=async expression=>{const r=await call('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
async function until(check,label){const end=Date.now()+20000;while(!(await check())){if(Date.now()>end)throw Error('timeout: '+label);await delay(80);}}
// Actual input events via CDP; no DOM value assignment or direct feature calls.
async function click(selector){const point=await evaluate(`(()=>{const e=document.querySelector(${JSON.stringify(selector)});if(!e)throw Error('missing control');e.scrollIntoView({block:'center'});const r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2};})()`);await call('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...point});await call('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...point});}
async function type(text){
  await click('[data-redo-goal]');
  // Select existing text in the real editor, then use the browser input engine.
  // macOS headless key chords did not select text; never assign the input value.
  await evaluate('document.querySelector("[data-redo-goal]").select()');
  await call('Input.insertText',{text});
  assert.equal(await evaluate('document.querySelector("[data-redo-goal]").value'),text);
}
async function shot(name){const {data}=await call('Page.captureScreenshot',{format:'png',captureBeyondViewport:false});await writeFile(new URL(name,out),Buffer.from(data,'base64'));}
const read=()=>evaluate("fetch('/api/features/workshop_redo/tasks').then(r=>r.json())");
async function finishRedo(taskId,oldId){
  for(let i=0;i<30;i++){
    const data=await read();
    if(data.attempts.some(a=>a.attempt_id!==oldId&&a.task_id===taskId&&a.state==='RUNNING'))return data;
    const label=await evaluate('document.querySelector("[data-v=redo]")?.textContent');
    if(label==='继续查询重派')await click('[data-v=redo]');
    await delay(100);
  }throw Error('redo did not start');
}
try {
  await call('Page.enable');await call('Runtime.enable');await call('Network.enable');
  // Forbid browser requests beyond the isolated origin (including background resources).
  await call('Fetch.enable',{patterns:[{urlPattern:'*'}]});
  ws.addEventListener('message',async e=>{const m=JSON.parse(e.data);if(m.method==='Fetch.requestPaused'){
    const {requestId,request}=m.params;
    await call(request.url.startsWith('http://127.0.0.1:18480/')?'Fetch.continueRequest':'Fetch.failRequest',request.url.startsWith('http://127.0.0.1:18480/')?{requestId}:{requestId,errorReason:'BlockedByClient'});
  }});
  await call('Emulation.setDeviceMetricsOverride',{width:1440,height:1100,deviceScaleFactor:1,mobile:false});
  await call('Page.navigate',{url:'http://127.0.0.1:18480/'});
  await until(()=>evaluate('window.ui26?.ready'), 'native feature mount');
  assert.deepEqual(await evaluate('window.ui26.failed'),[]);
  // Navigate with the shell's existing public port; all task/edit actions below are physical CDP clicks.
  await evaluate("window.ui26.ctx.dispatch('view',{id:'c0'})");
  await delay(200);
  await evaluate("window.ui26.ctx.dispatch('workshop:refresh')");
  await until(()=>evaluate('!!document.querySelector("[data-act=tdetail][data-id=task]")'),'task row');
  await click('[data-act=tdetail][data-id=task]');
  await until(()=>evaluate('!!document.querySelector("[data-redo-editor]")'),'native detail');
  const initial=await read(),old=initial.attempts[0];
  await click('[data-redo-editor] summary');
  await type('');await click('[data-act="workshop:redo-revised"]');await delay(160);
  assert.equal(posts.length,0);
  await type('Cancelled approach');await click('[data-act="workshop:redo-cancel"]');
  assert.equal(await evaluate('document.querySelector("[data-redo-editor]").open'),false);
  assert.equal(posts.length,0);
  await click('[data-v=redo]');
  await until(()=>evaluate('document.querySelector("[data-v=redo]")?.textContent==="继续查询重派"||document.querySelector("#shell-status")?.textContent.includes("已启动")'),'same-brief receipt');
  const same=await finishRedo('task',old.attempt_id);
  assert.equal(same.tasks.length,1);
  const current=same.tasks[0].current_attempt_id;assert.notEqual(current,old.attempt_id);
  assert.equal(JSON.parse(posts[0].postData).task_spec,undefined);
  await until(()=>evaluate('document.querySelector("[data-v=redo]")?.textContent==="按原任务重派"'),'receipt clear');
  await click('[data-redo-editor] summary');
  const goal='先对照旧失败证据，比较两个实现方案，再选择最小修复。';
  await type(goal);await shot('a2-editor.png');
  const boundary=posts.length;
  await click('[data-act="workshop:redo-revised"]');
  await until(()=>evaluate('document.querySelector("[data-v=redo]")?.textContent==="继续查询重派"||document.querySelector("#shell-status")?.textContent.includes("关联任务")'),'changed-brief receipt');
  let result;
  for(let i=0;i<30;i++){
    result=await read();
    if(result.tasks.some(t=>t.spec.goal===goal&&result.attempts.some(a=>a.attempt_id===t.current_attempt_id&&a.state==='RUNNING')))break;
    if(await evaluate('document.querySelector("[data-v=redo]")?.textContent==="继续查询重派"'))await click('[data-v=redo]');
    await delay(100);
  }
  const source=result.tasks.find(t=>t.spec.task_id==='task'),linked=result.tasks.find(t=>t.spec.goal===goal);
  assert.ok(linked);assert.notEqual(linked.spec.task_id,'task');assert.equal(source.spec.goal,'original goal');
  assert.equal(source.current_attempt_id,current);assert.equal(result.tasks.length,2);assert.equal(result.attempts.length,3);
  const link=result.links.find(l=>l.task_id===linked.spec.task_id);
  assert.equal(link.source_task_id,'task');assert.equal(link.old_attempt_id,current);assert.equal(link.linked,true);
  const newAttempt=result.attempts.find(a=>a.attempt_id===linked.current_attempt_id);
  assert.equal(newAttempt.state,'RUNNING');assert.ok(newAttempt.process_ref.pid);
  for(const a of result.attempts.filter(a=>a.task_id==='task')){assert.ok(a.result_refs.length);assert.ok(!result.claims.some(c=>c.owner_ref===a.attempt_id));}
  for(const request of posts.slice(boundary)){const body=JSON.parse(request.postData);assert.equal(body.task_spec.goal,goal);assert.deepEqual(body.task_spec,same.tasks[0].spec&&{...same.tasks[0].spec,goal});assert.deepEqual(Object.keys(body).sort(),['attempt_id','expected_version','request_key','task_id','task_spec']);}
  const revisedBodies=posts.slice(boundary).map(p=>JSON.parse(p.postData));for(const body of revisedBodies)assert.deepEqual(body,revisedBodies[0]);
  await until(()=>evaluate('!!document.querySelector("[data-act=tdetail][data-id^=redo-]")'),'linked-task navigation');
  await shot('a2-source-retained.png');
  await click('[data-act=tdetail][data-id^=redo-]');
  await until(()=>evaluate(`document.querySelector('#p-title').textContent===${JSON.stringify(goal)}`),'linked task title');
  await shot('a2-linked-task.png');
  assert.equal(await evaluate(`(()=>{const rows=[...document.querySelectorAll('.tl li')];return rows.every((row,i)=>{const r=row.getBoundingClientRect();return row.querySelector('time').getBoundingClientRect().bottom<=r.bottom+1&&(!rows[i+1]||r.bottom<=rows[i+1].getBoundingClientRect().top+1);});})()`),true);
  await click('[data-act=tdetail][data-id=task]');
  await until(()=>evaluate('document.querySelector("#p-title").textContent==="original goal"'),'return to original task');
  const renderedRefs=await evaluate('[...document.querySelectorAll(".artchip")].map(e=>e.textContent)');
  for(const old of result.attempts.filter(a=>a.task_id==='task'))for(const ref of old.result_refs)assert.ok(renderedRefs.includes(ref));
  await shot('a2-source-retained.png');
  assert.deepEqual(errors,[]);
  await writeFile(new URL('a2-browser-result.json',out),JSON.stringify({status:'PASS',evidence_level:'isolated_real_application_with_proposed_U17_extension',goal,initial,same,result,posts:posts.map(p=>({url:p.url,body:JSON.parse(p.postData)})),errors},null,2));
  console.log(JSON.stringify({status:'PASS',task_id:linked.spec.task_id,attempt_id:newAttempt.attempt_id,source_attempt_ids:result.attempts.filter(a=>a.task_id==='task').map(a=>a.attempt_id),post_count:posts.length,empty_cancel_posts:0}));
} catch(error) {
  await shot('a2-browser-failure.png');
  await writeFile(new URL('a2-browser-failure.json',out),JSON.stringify({message:String(error),body:await evaluate('document.body.innerText'),errors},null,2));
  throw error;
} finally {await call('Browser.close');ws.close();}
