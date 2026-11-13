import test from 'node:test';
import assert from 'node:assert/strict';
import {createRuntime} from '../../../web/shell/runtime.js';
import renderer,{getRenderer} from '../../../web/features/gu_renderer/feature.js';
import actions from '../../../web/features/gu_actions/feature.js';
import {createBlockStore} from '../../../web/shared/genui-state.js';
import {recordText} from '../../../web/features/gu_actions/actions.js';
const tick=()=>new Promise(r=>setImmediate(r));
const content='before😀\n```mimi-ui\n<Card><Slider name="h" value="2"/><Choice name="c" options="a|b" value="a"/><Checklist name="todo"><Item>one</Item><Item>two</Item></Checklist><Button turn="Use {h}">go</Button></Card>\n```\nafter';
async function mounted(t,{preview=false,capability=true,fail,markup=content}={}) {
 const content=markup;
 const calls={puts:[],turns:[],reads:[],toasts:[]};
 const values={THREADS:{mimi:[]},view:'elsewhere',guHTML:()=>'',guSrcHTML:()=>'',guPlainText:()=>'',renderThread:()=>{}};
 const core=createBlockStore();let canonical;
 const runtime=createRuntime({genuiFlags:{incremental_rendering:true,local_streaming_interaction:true,motion:true},root:{querySelectorAll:()=>[]},auth:{authenticated:true,principal:'test',allowed_sessions:['s']},ui:{toast:x=>calls.toasts.push(x)},http:async(url,opt)=>{
  if(opt?.method==='PUT') {
   calls.puts.push(structuredClone(opt.body));
   if(fail&&fail!=='lost')throw Object.assign(Error('write failed'),{status:fail});
   const p=opt.body;core.setControl('s','native','ui_0',p.name,p.value,p.expected_version);canonical=core.snapshot('s','native');
   if(fail==='lost')throw Error('lost response after commit');
   return {record:canonical};
  }
  if(url.startsWith('/api/features/gu_renderer/blocks?'))return new Promise((resolve,reject)=>calls.reads.push({resolve,reject,record:structuredClone(canonical)}));
  if(url==='/api/features/gu_actions/turns'){calls.turns.push(opt.body);return {status:'accepted'}}
  if(url==='/api/features/gu_actions/status')return {status:'unknown'};
  assert.fail(url);
 }});
 runtime.attachPrototype({get:k=>values[k],set:(k,v)=>values[k]=v,call:(k,...a)=>values[k](...a)});
 await runtime.mount(renderer,'gu_renderer');await runtime.mount(actions,'gu_actions');
 const store=getRenderer(runtime.ctx);
 function feed(s){s.consume({name:'message.started',payload:{session_id:'s',run_id:'r',message_id:'wire'}});s.consume({name:'assistant.delta',payload:{session_id:'s',run_id:'r',message_id:'wire',delta:content}})}
 feed(store);feed(core);
 if(!preview){for(const s of [core,store]){s.consume({name:'assistant.completed',payload:{session_id:'s',run_id:'r',message_id:'wire',content}});s.consume({name:'run.completed',payload:{session_id:'s',run_id:'r',message_id:'wire'}});s.bindIdentity({session_id:'s',run_id:'r',stream_message_id:'wire',message_id:'native',native_identity:'verified'})}canonical=core.snapshot('s','native');store.restore(canonical,{provenance:'core'})}
 values.THREADS.mimi.push({session_id:'s',message_id:preview?null:'native',stream_message_id:'wire'});
 if(!preview){const read=runtime.ctx.dispatch('genui:restore',{session_id:'s',message_id:'native'});await tick();calls.reads.shift().resolve({record:canonical,capabilities:{absoluteChecklist:capability}});await read}
 t.after(()=>runtime.dispose());
 const d={sessionId:'s',messageId:preview?'wire':'native',blockId:'ui_0',stateRevision:'0'};
 const edit=(name,v,act='gu:slider')=>runtime.ctx.dispatch(act,{dataset:{...d,name,act,i:'0'},value:v,event:{type:act==='gu:slider'?'input':'click'}});
 const button=()=>({dataset:{...d,k:Object.keys(store.snapshot('s',d.messageId).blocks[0].actions)[0]}});
 return {runtime,ctx:runtime.ctx,store,core,calls,edit,button,d,content};
}
test('streaming controls edit actual B drafts without PUT/turn/App',async t=>{
 const m=await mounted(t,{preview:true});
 await m.edit('h',4);await m.edit('c','b','gu-pick');await m.edit('todo',undefined,'gu-tick');
 const view=m.store.controlView('s','wire','ui_0');assert.equal(view.draft_state.h,4);assert.equal(view.draft_state.c,'b');assert.equal(view.draft_state.todo[0],true);
 await assert.rejects(m.ctx.dispatch('gu-btn',m.button()));assert.equal(m.calls.puts.length,0);assert.equal(m.calls.turns.length,0);assert.doesNotMatch(m.store.snapshot('s','wire').blocks[0].html,/<iframe/);
});
test('slider burst merges, click flushes final value and sends once after actual B ACK',async t=>{
 const m=await mounted(t),edits=[m.edit('h',3),m.edit('h',4),m.edit('h',5)];
 const click=m.ctx.dispatch('gu-btn',m.button()),dup=m.ctx.dispatch('gu-btn',m.button());
 const outcomes=Promise.allSettled([...edits,click,dup]);await tick();
 assert.equal(m.calls.puts.length,1);assert.equal(m.calls.puts[0].value,5);assert.equal(m.calls.turns.length,0);
 m.calls.reads[0].resolve({record:m.calls.reads[0].record,capabilities:{absoluteChecklist:true}});
 const results=await outcomes;assert.ok(results.every(x=>x.status==='fulfilled'),results.map(x=>x.reason?.message).join(','));assert.equal(m.calls.turns.length,1);assert.equal(m.calls.turns[0].state_revision,1);
 assert.equal(m.store.captureDraft('s','native','ui_0').edits.length,0);
});
test('post-click edit cancels intent, late ACK preserves newer draft',async t=>{
 const m=await mounted(t),first=m.edit('h',4),clicked=m.ctx.dispatch('gu-btn',m.button());
 const rejected=assert.rejects(clicked,/变化/);await tick();const next=m.edit('h',5);
 m.calls.reads[0].resolve({record:m.calls.reads[0].record});await first;await rejected;
 assert.equal(m.store.controlView('s','native','ui_0').draft_state.h,5);assert.equal(m.calls.turns.length,0);

 // Dispose cancels the pending debounced write without resending a turn.
 m.runtime.dispose();await assert.rejects(next);
});
test('unknown Checklist capability keeps local draft and performs zero writes',async t=>{
 const m=await mounted(t,{capability:false});await m.edit('todo',undefined,'gu-tick');assert.equal(m.calls.puts.length,0);assert.equal(m.store.controlView('s','native','ui_0').draft_state.todo[0],true);
});
test('mixed text copy follows source segment order including astral text',()=>{
 assert.equal(recordText({content:'a😀Xz',segments:[{kind:'text',start:0,end:3},{kind:'ui',block_id:'b'},{kind:'text',start:4,end:5}],blocks:[{block_id:'b',plain_text:'card'}]}),'a😀card\n（本块未成功完成，动作不可用）z');
});
test('two fields remain queued separately with actual validator revisions',async t=>{
 const m=await mounted(t),a=m.edit('h',4),b=m.edit('c','b','gu-pick');
 const turn=m.ctx.dispatch('gu-btn',m.button()),out=Promise.allSettled([a,b,turn]);await tick();
 assert.equal(m.calls.puts.length,1);assert.equal(m.calls.puts[0].name,'c');
 m.calls.reads[0].resolve({record:m.calls.reads[0].record});await tick();
 assert.equal(m.calls.puts.length,2);assert.equal(m.calls.puts[1].name,'h');assert.equal(m.calls.puts[1].expected_version,1);
 m.calls.reads[1].resolve({record:m.calls.reads[1].record});const results=await out;
 assert.ok(results.every(x=>x.status==='fulfilled'),results.map(x=>x.reason?.message).join(','));assert.equal(m.calls.turns.length,1);
});
test('absolute Checklist uses supported object, no toggle fallback on HTTP error',async t=>{
 const m=await mounted(t),edit=m.edit('todo',undefined,'gu-tick');await tick();
 assert.deepEqual(m.calls.puts[0].value,{index:0,checked:true});m.calls.reads[0].resolve({record:m.calls.reads[0].record});await edit;
 assert.equal(m.core.snapshot('s','native').blocks[0].state.__cl.todo[0],true);
 const denied=await mounted(t,{fail:400});await assert.rejects(denied.edit('todo',undefined,'gu-tick'),/write failed/);assert.equal(denied.calls.puts.length,1);assert.equal(typeof denied.calls.puts[0].value,'object');
});
for(const change of ['content','revision','auth'])test('waiting click rejects '+change+' change without turn',async t=>{
 const m=await mounted(t),edit=m.edit('h',4),turn=m.ctx.dispatch('gu-btn',m.button());
 const out=Promise.allSettled([edit,turn]);await tick();
 if(change==='auth')m.ctx.emit('auth:stale',{});
 else if(change==='content') {const r=m.store.snapshot('s','native');r.content=r.content.replace('Use {h}','Changed {h}');m.store.restore(r,{provenance:'core'})}
 else m.calls.reads[0].record.blocks[0].state_revision=8;
 m.calls.reads[0].resolve({record:m.calls.reads[0].record});const results=await out;
 assert.equal(results[1].status,'rejected');assert.equal(m.calls.turns.length,0);
});
for(const fail of [409,503])test('write '+fail+' reads Core once and never automatically replays',async t=>{
 const m=await mounted(t,{fail}),edit=m.edit('c','b','gu-pick'),rejected=assert.rejects(edit,/write failed/);await tick();
 assert.equal(m.calls.puts.length,1);assert.equal(m.calls.reads.length,1);m.calls.reads[0].resolve({record:m.calls.reads[0].record});await rejected;await tick();
 assert.equal(m.calls.puts.length,1);assert.equal(m.calls.turns.length,0);assert.equal(m.store.controlView('s','native','ui_0').draft_state.c,'b');
});
test('preview draft migrates only after successful canonical Core confirmation',async t=>{
 const m=await mounted(t,{preview:true});
 await m.ctx.dispatch('gu:slider',{dataset:renderedDataset(m.store),value:5,event:{type:'input'}});
 assert.equal(m.calls.puts.length,0);
 for(const store of [m.core,m.store]) {
  store.consume({name:'assistant.completed',payload:{session_id:'s',run_id:'r',message_id:'wire',content:m.content}});
  store.consume({name:'run.completed',payload:{session_id:'s',run_id:'r',message_id:'wire'}});
  store.bindIdentity({session_id:'s',run_id:'r',stream_message_id:'wire',message_id:'native',native_identity:'verified'});
 }
 // Explicit authenticated Core response, independent authoritative validator store.
 m.store.restore(m.core.snapshot('s','native'),{provenance:'core'});
 for(let attempt=0;attempt<200&&m.calls.puts.length===0;attempt++)await new Promise(resolve=>setTimeout(resolve,5));
 assert.equal(m.calls.puts.length,1,JSON.stringify({view:m.store.controlView('s','native','ui_0'),capture:m.store.captureDraft('s','native','ui_0'),block:m.store.snapshot('s','native').blocks[0],toasts:m.calls.toasts}));assert.equal(m.calls.puts[0].value,5);assert.equal(m.calls.puts[0].message_id,'native');
 m.calls.reads[0].resolve({record:m.calls.reads[0].record});await tick();assert.equal(m.calls.turns.length,0);
 assert.equal(m.store.controlView('s','native','ui_0').committed_state.h,5);
 const dataset=renderedDataset(m.store,'native','button');
 await m.ctx.dispatch('gu-btn',{dataset});assert.equal(m.calls.turns.length,1);assert.equal(m.calls.turns[0].message_id,'native');assert.equal(m.calls.turns[0].state_revision,1);
});
test('100 slider inputs debounce to one final PUT after idle',async t=>{
 const m=await mounted(t),started=performance.now(),edits=[];
 const dataset=renderedDataset(m.store,'native');
 for(let i=0;i<100;i++)edits.push(m.ctx.dispatch('gu:slider',{dataset,value:i%10,event:{type:'input'}}));
 const outcomes=Promise.all(edits);await tick();assert.equal(m.calls.puts.length,0);
 await new Promise(resolve=>setTimeout(resolve,170));assert.equal(m.calls.puts.length,1);assert.equal(m.calls.puts[0].value,9);
 const at=performance.now()-started;m.calls.reads[0].resolve({record:m.calls.reads[0].record});await outcomes;
 console.log(JSON.stringify({scope:'Node HTTP/native fixtures, actual B/C',inputs:100,puts:m.calls.puts.length,turns:m.calls.turns.length,observed_at_ms:at}));
});
test('lost PUT response reads committed target without inventing ACK or resending',async t=>{
 const m=await mounted(t,{fail:'lost'}),edit=m.edit('c','b','gu-pick'),rejected=assert.rejects(edit,/lost response/);await tick();
 m.calls.reads[0].resolve({record:m.calls.reads[0].record});await rejected;
 const view=m.store.controlView('s','native','ui_0');assert.equal(view.committed_state.c,'b');assert.equal(view.draft_state.c,'b');
 assert.equal(m.calls.puts.length,1);assert.equal(m.calls.turns.length,0);
});
test('different Checklist items retain both absolute targets during in-flight ACK',async t=>{
 const m=await mounted(t),first=m.edit('todo',undefined,'gu-tick');await tick();
 const second=m.ctx.dispatch('gu-tick',{dataset:{...m.d,name:'todo',act:'gu-tick',i:'1'}}),out=Promise.all([first,second]);
 await tick();assert.equal(m.calls.puts.length,1);m.calls.reads[0].resolve({record:m.calls.reads[0].record});await tick();
 assert.equal(m.calls.puts.length,2);assert.deepEqual(m.calls.puts[1].value,{index:1,checked:true});
 m.calls.reads[1].resolve({record:m.calls.reads[1].record});await out;
 assert.deepEqual(m.core.snapshot('s','native').blocks[0].state.__cl.todo,[true,true]);
});

// Read the actual renderer output. Do not replace its empty canonical ID with a test wire ID.
function renderedDataset(store, locator='wire',kind='slider') {
 const record=store.snapshot('s',locator);
 const pattern=kind==='slider'?/<input\b[^>]*data-gu-slider[^>]*>/:/<button\b[^>]*data-act="gu-btn"[^>]*>/;
 const input=record.blocks[0].html.match(pattern)?.[0];
 assert.ok(input,'actual B renderer must expose the locally interactive Slider');
 const decode=text=>text.replace(/&quot;/g,'"').replace(/&#39;/g,"'").replace(/&lt;/g,'<').replace(/&gt;/g,'>').replace(/&amp;/g,'&');
 return Object.fromEntries([...input.matchAll(/data-([\w-]+)(?:="([^"]*)")?/g)].map(([,key,value])=>[key.replace(/-([a-z])/g,(_,c)=>c.toUpperCase()),decode(value||'')]));
}
test('actual renderer preview dataset edits shared B draft and survives later delta',async t=>{
 const m=await mounted(t,{preview:true});
 const dataset=renderedDataset(m.store);
 assert.equal(dataset.messageId,'','wire identity must remain separate from canonical identity');
 assert.equal(m.store.snapshot('s','wire').message_id,null);
 await m.ctx.dispatch('gu:slider',{dataset,value:4,event:{type:'input'}});
 let view=m.store.controlView('s','wire','ui_0');
 assert.equal(view.edit_seq,1);assert.equal(view.draft_state.h,4);
 m.store.consume({name:'assistant.delta',payload:{session_id:'s',run_id:'r',message_id:'wire',delta:'\nmore'}});
 view=m.store.controlView('s','wire','ui_0');assert.equal(view.edit_seq,1);assert.equal(view.draft_state.h,4);
 assert.match(m.store.snapshot('s','wire').blocks[0].html,/value="4"/);
 assert.equal(m.store.snapshot('s','wire').message_id,null);
 assert.equal(m.calls.puts.length,0);assert.equal(m.calls.turns.length,0);assert.equal(m.calls.reads.length,0);
 assert.doesNotMatch(m.store.snapshot('s','wire').blocks[0].html,/<iframe/);
});

test('actual preview dataset is rejected after auth retirement without writes',async t=>{
 const m=await mounted(t,{preview:true}),dataset=renderedDataset(m.store);
 m.ctx.emit('auth:stale',{});
 await assert.rejects(m.ctx.dispatch('gu:slider',{dataset,value:4,event:{type:'input'}}));
 assert.equal(m.calls.puts.length,0);assert.equal(m.calls.turns.length,0);assert.equal(m.calls.reads.length,0);
});

test('old rendered input from previous content generation cannot edit current draft',async t=>{
 const m=await mounted(t,{preview:true}),dataset=renderedDataset(m.store),old=m.store.snapshot('s','wire');
 assert.notEqual(dataset.contentGeneration,undefined,'renderer must bind local input to a content generation');
 m.store.restore({...old,content:'changed prefix\n'+old.content},{provenance:'native-history'});
 assert.notEqual(m.store.snapshot('s','wire').content_generation,Number(dataset.contentGeneration));
 await assert.rejects(m.ctx.dispatch('gu:slider',{dataset,value:4,event:{type:'input'}}),/代次|generation|变化/);
 assert.equal(m.store.controlView('s','wire','ui_0').edit_seq,0);
 assert.equal(m.calls.puts.length,0);assert.equal(m.calls.turns.length,0);
});

test('D numeric 25 to 26 counterexample now changes actual shared preview draft',async t=>{
 const markup='```mimi-ui\n<Card><Slider name="hours" label="时长" min="0" max="100" value="25"/><App><p>must stay inert</p></App></Card>\n```';
 const m=await mounted(t,{preview:true,markup}),dataset=renderedDataset(m.store);
 assert.equal(dataset.messageId,'');assert.equal(dataset.streamMessageId,'wire');assert.ok(dataset.presentationKey);
 assert.equal(m.store.snapshot('s','wire').blocks[0].state.hours,25);
 await m.ctx.dispatch('gu:slider',{dataset,value:26,event:{type:'input'}});
 const view=m.store.controlView('s','wire','ui_0');assert.equal(view.edit_seq,1);assert.equal(view.draft_state.hours,26);
 m.store.consume({name:'assistant.delta',payload:{session_id:'s',run_id:'r',message_id:'wire',delta:'\nfollowing text'}});
 const record=m.store.snapshot('s','wire');assert.equal(record.message_id,null);assert.equal(record.blocks[0].state.hours,26);
 assert.equal(m.calls.puts.length,0);assert.equal(m.calls.turns.length,0);assert.equal(m.calls.reads.length,0);assert.doesNotMatch(record.blocks[0].html,/<iframe/);
 console.log(JSON.stringify({scope:'D numeric reproduction using actual B rendered dataset, U14 and shared store',dataset,edit_seq:view.edit_seq,draft_hours:view.draft_state.hours,canonical:record.message_id,GET:0,PUT:0,turn:0,iframe:0}));
});
