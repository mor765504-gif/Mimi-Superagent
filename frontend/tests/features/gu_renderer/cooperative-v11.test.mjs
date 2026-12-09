import test from 'node:test';
import assert from 'node:assert/strict';
import {createBlockStore} from '../../../web/shared/genui-state.js';
import {guWorkCounters} from '../../../web/shared/genui/renderer.js';
function fixture(){
 const store=createBlockStore({onDirty:()=>{},localInteraction:true,authoritative:false});let seq=0;
 return {store,send:(delta)=>store.consume({name:'assistant.delta',payload:{session_id:'s',run_id:'r',message_id:'wire',seq:++seq,delta}})};
}
test('cooperative work resumes the same grammar and interruption does not duplicate lexical input',()=>{
 const {store,send}=fixture();let source='```mimi-ui\n<Card title="'+'x'.repeat(20000)+'">';send(source);
 assert.equal(store.prepare('s','wire',0).ready,false);
 source+='<Text>latest</Text>';send('<Text>latest</Text>');
 let step,yields=0;do{step=store.prepare('s','wire',0);yields++;assert.ok(yields<10000);}while(!step.ready||step.more);
 const sync=fixture();sync.send(source);
 assert.deepEqual(structuredClone(step.record.blocks),sync.store.snapshot('s','wire').blocks);
 assert.ok(yields>2);
});
test('closed subtrees in an open Card have linear actual semantic traversal, including cache probes',()=>{
 function run(count){const {store,send}=fixture();const before=guWorkCounters();send('```mimi-ui\n<Card>');store.snapshot('s','wire');
  for(let i=0;i<count;i++){send(`<Text>node ${i}</Text>`);while(!store.prepare('s','wire',0).ready){}}
  const after=guWorkCounters();return Object.fromEntries(Object.keys(after).map(k=>[k,after[k]-before[k]]));}
 const small=run(50),large=run(100);
 for(const kind of ['check_nodes','init_nodes','render_nodes','plain_nodes','inspect_nodes','control_nodes','cache_hits'])assert.ok(large[kind]<=small[kind]*2.2,`${kind}: ${small[kind]} -> ${large[kind]}`);
 assert.ok(large.html_chars>0,'serialized output bytes are counted separately');
});
test('authority retirement immediately cancels deferred rendering and clears sensitive facts',()=>{
 const {store,send}=fixture();send('```mimi-ui\n<Card><Text>'+'x'.repeat(5000));assert.equal(store.prepare('s','wire',0).ready,false);
 store.invalidateAuthority();assert.deepEqual(store.prepare('s','wire',0),{ready:true,record:null});assert.equal(store.snapshot('s','wire'),null);
});
test('preview metadata locates the draft while canonical control authority stays closed',()=>{
 const {store,send}=fixture();send('```mimi-ui\n<Card><Slider name="hours" value="25" max="100"/>');
 const record=store.snapshot('s','wire'),block=record.blocks[0];
 assert.match(block.html,/data-message-id=""/);assert.match(block.html,/data-presentation-key="/);assert.match(block.html,/data-stream-message-id="wire"/);assert.match(block.html,/data-content-generation="0"/);
 store.editControl('s',record.presentation_key,'ui_0','hours',26);
 assert.equal(store.controlView('s','wire','ui_0').draft_state.hours,26);
 assert.equal(store.snapshot('s','wire').message_id,null);
 assert.throws(()=>store.setControl('s',record.presentation_key,'ui_0','hours',27,0),/canonical identity/);
});
test('superseded compile has a stable cancellation id and final prefix watermark covers every accepted event',()=>{
 const observations=[],store=createBlockStore({onDirty:()=>{},observe:s=>observations.push(s),authoritative:false});
 const event=(name,seq,p={})=>store.consume({name,payload:{session_id:'s',run_id:'r',message_id:'wire',seq,...p}});
 event('assistant.delta',1,{delta:'```mimi-ui\n<Card title="'+'x'.repeat(9000)});store.prepare('s','wire',0);
 event('assistant.completed',2,{content:'```mimi-ui\n<Text>final</Text>\n```'});event('run.completed',3);
 let result;do{result=store.prepare('s','wire',0);}while(!result.ready||result.more);
 const cancelled=observations.find(s=>s.phase==='parse_cancel'),start=observations.find(s=>s.phase==='parse_start');
 assert.equal(cancelled.job_id,start.job_id);assert.equal(cancelled.through_event_id,1);
 assert.equal(result.record.render_event_cursor,3);assert.equal(result.record.content,'```mimi-ui\n<Text>final</Text>\n```');
});
