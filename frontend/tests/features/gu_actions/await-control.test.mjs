// Actual mounted U14/U13a4/I0 runtime. HTTP and clipboard below are protocol
// fixtures, never live Core/native/provider evidence.
import test from 'node:test';
import assert from 'node:assert/strict';
import {createRuntime} from '../../../web/shell/runtime.js';
import renderer,{getRenderer} from '../../../web/features/gu_renderer/feature.js';
import actions from '../../../web/features/gu_actions/feature.js';
import {finish,binding} from '../gu_renderer/identity-fixture.mjs';
const tick=()=>new Promise(r=>setImmediate(r));
const slider=value=>({dataset:{sessionId:'rotated',messageId:'native-42',blockId:'ui_0',name:'h',act:'gu:slider',stateRevision:'0'},value});
async function mounted(t,kind='success') {
 const calls={puts:[],reads:[],turns:[],copies:[],restores:[],projections:[],refreshes:[]};
 const values={THREADS:{mimi:[]},view:'elsewhere',guHTML:()=>'',guSrcHTML:()=>'',guPlainText:()=>'',renderThread:()=>{}};
 let canonical,revision=0;
 const rootListeners=new Map();
 const root={id:'test',querySelectorAll:()=>[],addEventListener(name,fn){const listeners=rootListeners.get(name)||new Set();listeners.add(fn);rootListeners.set(name,listeners)},removeEventListener(name,fn){rootListeners.get(name)?.delete(fn)}};
 const runtime=createRuntime({root,auth:{authenticated:true,principal:'test',allowed_sessions:['rotated']},ui:{toast:()=>{}},
  http:async(url,options)=>{
   if(options?.method==='PUT') {
    calls.puts.push(structuredClone(options.body));
    if(kind==='put')throw Object.assign(Error('PUT denied'),{status:403});
    if(options.body.expected_version!==revision)throw Object.assign(Error('State revision conflict'),{status:409});
    canonical=getRenderer(runtime.ctx).snapshot('rotated','native-42');
    canonical.blocks[0].state_revision=++revision;canonical.blocks[0].state.h=options.body.value;canonical.blocks[0].committed_state=structuredClone(canonical.blocks[0].state);
    return {record:structuredClone(canonical)};
   }
   if(url.startsWith('/api/features/gu_renderer/blocks?'))return new Promise((resolve,reject)=>calls.reads.push({resolve,reject,record:structuredClone(canonical)}));
   if(url==='/api/features/gu_actions/turns'){calls.turns.push(options.body);return {status:'accepted'}}
   assert.fail('unexpected HTTP '+url);
  }});
 runtime.attachPrototype({get:k=>values[k],set:(k,v)=>values[k]=v,call:(k,...a)=>values[k](...a)});
 await runtime.mount(renderer,'gu_renderer');await runtime.mount(actions,'gu_actions');
 values.THREADS.mimi.push({session_id:'rotated',message_id:'native-42',stream_message_id:'wire'});
 const store=getRenderer(runtime.ctx);finish(store);store.bindIdentity(binding);
 // This protocol fixture explicitly supplies authenticated Core history before controls can persist.
 canonical=store.snapshot('rotated','native-42');store.restore(canonical,{provenance:'core'});
 const beforeClipboard=Object.getOwnPropertyDescriptor(navigator,'clipboard');
 Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async text=>calls.copies.push(text)}});
 t.after(()=>{runtime.dispose();if(beforeClipboard)Object.defineProperty(navigator,'clipboard',beforeClipboard);else delete navigator.clipboard});
 runtime.ctx.on('genui:restore',r=>calls.restores.push(r));
 runtime.ctx.on('genui:message',r=>calls.projections.push(r));
 runtime.ctx.on('chat:refresh',r=>calls.refreshes.push(r));
 return {runtime,ctx:runtime.ctx,store,calls,values,rootListeners,button:()=>({dataset:{...slider(0).dataset,k:Object.keys(store.snapshot('rotated','native-42').blocks[0].actions)[0]}})};
}
test('two queued controls await trusted projection, then immediate duplicate turn uses revision 2 once',async t=>{
 const m=await mounted(t);let completed=false;
 const first=m.ctx.dispatch('gu:slider',slider(4)).then(r=>{completed=true;return r});
 const second=m.ctx.dispatch('gu:slider',slider(5));
 const button=m.button(),turn=m.ctx.dispatch('gu-btn',button),duplicate=m.ctx.dispatch('gu-btn',button);
 // Attach immediately so a red run records assertions without unhandled rejections.
 const outcomes=Promise.allSettled([first,second,turn,duplicate]);
 await tick();assert.equal(completed,false,'PUT success alone must not complete control');
 assert.deepEqual(m.calls.puts.map(p=>p.expected_version),[0]);assert.equal(m.calls.reads.length,1);
 assert.equal(m.calls.turns.length,0);assert.equal(m.store.snapshot('rotated','native-42').blocks[0].state_revision,0);
 m.calls.reads[0].resolve({record:m.calls.reads[0].record});await tick();
 assert.equal(completed,true);assert.deepEqual(m.calls.puts.map(p=>p.expected_version),[0,1]);
 assert.equal(m.calls.reads.length,2);assert.equal(m.calls.turns.length,0);
 m.calls.reads[1].resolve({record:m.calls.reads[1].record});
 const results=await outcomes;assert.ok(results.every(r=>r.status==='fulfilled'),JSON.stringify(results));
 assert.equal(results[0].value.record.blocks[0].state_revision,1);assert.equal(results[1].value.record.blocks[0].state_revision,2);
 assert.equal(m.store.snapshot('rotated','native-42').blocks[0].state.h,5);
 assert.equal(m.values.THREADS.mimi[0].ui.blocks[0].state_revision,2);
 assert.equal(m.calls.turns.length,1);assert.equal(m.calls.turns[0].state_revision,2);
 assert.equal(m.calls.refreshes.length,1);assert.equal(m.calls.copies.length,0);
 assert.equal(m.calls.restores.length,0,'no second legacy event');assert.equal(m.calls.projections.length,2);
 assert.equal(m.values.THREADS.mimi.length,1,'U14 creates no second message/store');
 await m.ctx.dispatch('m-copy',{dataset:{sessionId:'rotated',messageId:'native-42'}});
 assert.equal(m.calls.copies.length,1);assert.match(m.calls.copies[0],/Use 5/);assert.equal(m.calls.turns.length,1);
 console.log(JSON.stringify({evidence:'mounted modules with HTTP/clipboard fixtures',expected_versions:m.calls.puts.map(p=>p.expected_version),final_revision:2,turn_revision:m.calls.turns[0].state_revision,turns:m.calls.turns.length,projections:m.calls.projections.length,legacy_restores:m.calls.restores.length}));
});
for(const failure of ['put','read','missing','session','message','run','unmount'])test('control queue rejects '+failure+' and prevents queued control/turn side effects',async t=>{
 const m=await mounted(t,failure),before=m.store.snapshot('rotated','native-42');
 const p=m.ctx.dispatch('gu:slider',slider(4)),second=m.ctx.dispatch('gu:slider',slider(5)),turn=m.ctx.dispatch('gu-btn',m.button());
 const settled=Promise.allSettled([p,second,turn]);await tick();
 if(failure!=='put') {
  assert.equal(m.calls.reads.length,1);const read=m.calls.reads[0],record=read.record;
  if(failure==='read')read.reject(Error('canonical read denied'));
  else if(failure==='missing')read.resolve({record:null});
  else {if(failure==='session')record.session_id='other';if(failure==='message')record.message_id='other';if(failure==='run')record.run_id='other';if(failure==='unmount')m.runtime.dispose();read.resolve({record})}
 }
 const results=await settled;assert.ok(results.every(r=>r.status==='rejected'),failure);
 const expected=failure==='put'?/PUT denied/:failure==='read'?/canonical read denied/:/identity mismatch/;
 for(const r of results) {
  if(failure==='unmount')assert.equal(r.reason.code,'AUTH_RETIRED');
  else assert.match(r.reason.message,expected);
 }
 // Disposal cancels the intent immediately, while the in-flight HTTP rejects on its epoch guard.
 if(failure!=='unmount'){assert.equal(results[0].reason,results[1].reason);assert.equal(results[0].reason,results[2].reason);}
 assert.equal(m.calls.puts.length,1);assert.equal(m.calls.turns.length,0);assert.equal(m.calls.copies.length,0);
 assert.equal(m.calls.restores.length,0);assert.equal(m.calls.projections.length,0);
 assert.deepEqual(m.store.snapshot('rotated','native-42'),before);
});
test('settled rejection is removed from queue; explicit later input reconciles with Core, with no automatic retry',async t=>{
 const m=await mounted(t);const failed=m.ctx.dispatch('gu:slider',slider(4));
 const rejected=assert.rejects(failed,/lost read/);await tick();m.calls.reads[0].reject(Error('lost read'));await rejected;await tick();
 assert.equal(m.calls.puts.length,1);assert.equal(m.calls.reads.length,1);
 // Core may already have committed PUT; consumer must explicitly read it first.
 const readback=m.ctx.dispatch('genui:restore',{session_id:'rotated',message_id:'native-42'});await tick();
 m.calls.reads[1].resolve({record:m.calls.reads[0].record});await readback;
 const next=m.ctx.dispatch('gu:slider',slider(5));await tick();
 assert.deepEqual(m.calls.puts.map(p=>p.expected_version),[0,1]);m.calls.reads[2].resolve({record:m.calls.reads[2].record});await next;
 assert.equal(m.store.snapshot('rotated','native-42').blocks[0].state_revision,2);assert.equal(m.calls.turns.length,0);
});

for(const retirement of ['auth-stale','auth-retired','session-unmount','runtime-dispose'])test('mounted queue settles unsent edits on '+retirement+' without undoing committed active PUT',async t=>{
 const m=await mounted(t),active=m.ctx.dispatch('gu:slider',slider(4));
 const activeResult=Promise.allSettled([active]);await tick();
 assert.equal(m.calls.puts.length,1);assert.equal(m.calls.reads.length,1);
 // The fixture's server committed before its authenticated readback was delayed.
 const committed=m.calls.reads[0].record;
 assert.equal(committed.blocks[0].state.h,4);assert.equal(committed.blocks[0].state_revision,1);
 const queued=m.ctx.dispatch('gu:slider',slider(5)),turn=m.ctx.dispatch('gu-btn',m.button());
 const pendingResult=Promise.allSettled([queued,turn]);await tick();
 if(retirement==='auth-stale')m.ctx.emit('auth:stale',{});
 if(retirement==='auth-retired')m.runtime.retireAuth('fixture');
 if(retirement==='session-unmount')m.runtime.unmount('gu_actions');
 if(retirement==='runtime-dispose'){m.runtime.dispose();m.runtime.dispose()}
 const results=await pendingResult;
 assert.ok(results.every(r=>r.status==='rejected'));assert.equal(results[0].reason.code,'AUTH_RETIRED');
 assert.equal(m.calls.puts.length,1);assert.equal(m.calls.turns.length,0);
 m.calls.reads[0].resolve({record:committed});
 const [finished]=await activeResult;assert.equal(finished.status,'rejected');
 assert.equal(committed.blocks[0].state.h,4);assert.equal(committed.blocks[0].state_revision,1);
 assert.equal(m.calls.puts.length,1);assert.equal(m.calls.reads.length,1);assert.equal(m.calls.turns.length,0);
 m.runtime.dispose();m.runtime.dispose();assert.deepEqual(m.runtime.inspect().subscriptions,{});
 assert.ok([...m.rootListeners.values()].every(listeners=>listeners.size===0),'all root interaction listeners released');
});
