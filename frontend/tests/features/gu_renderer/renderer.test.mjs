import test from 'node:test';
import assert from 'node:assert/strict';
import { createBlockStore } from '../../../web/shared/genui-state.js';
import { GU_CAT, CATALOG_VERSION } from '../../../web/shared/genui/catalog.js';

const content = '前文\n```mimi-ui\n<Card title="计划"><Slider name="h" value="2"/><Text>{ceil(9/h)}</Text><Actions><Button turn="每天 {h} 小时">确定</Button></Actions></Card>\n```\n后文';
function event(store, name, payload, seq) {
  return store.consume({name, payload:{session_id:'s1', message_id:'m1', native_message_id:'m1', native_identity:'verified', run_id:'r1', seq, ...payload}});
}
function complete(chunks) {
  const store=createBlockStore(); let seq=0;
  for (const delta of chunks) event(store,'assistant.delta',{delta},++seq);
  event(store,'assistant.completed',{content},++seq);
  event(store,'run.completed',{},++seq);
  return store;
}
test('catalog preserves the sixteen original native tags plus additive V16 tags with a version',()=>{
 assert.equal(Object.keys(GU_CAT).length,25); assert.ok(CATALOG_VERSION);
 for (const orig of ['Card','Row','Stat','Text','Slider','Choice','Checklist','Item','Table','Tr','Bars','Bar','If','Actions','Button','App']) assert.ok(GU_CAT[orig]);
});
test('full and arbitrarily segmented contents produce the same final block and card',()=>{
 const full=complete([content]).snapshot('s1','m1');
 for(const size of [1,2,7,31]) {
  const chunks=Array.from({length:Math.ceil(content.length/size)},(_,i)=>content.slice(i*size,(i+1)*size));
  const segmented=complete(chunks).snapshot('s1','m1');
  assert.equal(segmented.content,full.content);assert.equal(segmented.text,full.text);
  assert.deepEqual(segmented.blocks,full.blocks);assert.equal(segmented.terminal,full.terminal);
 }
 assert.equal(full.blocks.length,1); assert.equal(full.blocks[0].status,'complete');
 assert.equal(full.blocks[0].actions_enabled,true);
});
test('assistant completed alone, failures, cancellation and incomplete markup never enable actions',()=>{
 for (const terminal of ['run.failed','run.cancelled','error','done']) {
  const store=createBlockStore(); event(store,'assistant.completed',{content},1);
  assert.equal(store.snapshot('s1','m1').blocks[0].actions_enabled,false);
  event(store,terminal,{},2);
  const block=store.snapshot('s1','m1').blocks[0];
  assert.equal(block.actions_enabled,false); assert.notEqual(block.status,'complete');
 }
 const store=createBlockStore(); event(store,'assistant.completed',{content:'```mimi-ui\n<Card><Button turn="x">ok'},1); event(store,'run.completed',{},2);
 assert.equal(store.snapshot('s1','m1').blocks[0].actions_enabled,false);
});
test('duplicate deltas are ignored and another session cannot take ownership',()=>{
 const store=createBlockStore(); const e={name:'assistant.delta',payload:{session_id:'s1',message_id:'m1',run_id:'r1',seq:1,delta:content}};
 store.consume(e); store.consume(e);
 event(store,'assistant.completed',{content},2); event(store,'run.completed',{},3);
 store.consume({name:'assistant.completed',payload:{session_id:'s2',message_id:'m1',run_id:'r2',seq:1,content:'other'}});
 assert.equal(store.snapshot('s1','m1').content,content);
 assert.equal(store.snapshot('s1','m1').blocks.length,1);
});
test('raw markup and control revision survive history replay through the same renderer',()=>{
 const store=complete([content]); store.setControl('s1','m1','ui_0','h',3,0);
 const saved=store.snapshot('s1','m1'); const refreshed=createBlockStore(); refreshed.restore(saved,{provenance:'core'});
 assert.deepEqual(refreshed.snapshot('s1','m1'),saved);
 assert.equal(saved.blocks[0].state_revision,1);
 assert.equal(Object.values(saved.blocks[0].actions)[0].turn,'每天 3 小时');
 assert.match(saved.blocks[0].html,/value="3"/);
 assert.throws(()=>store.setControl('s1','m1','ui_0','h',4,0),/revision/i);
});
test('invalid components, attributes and expressions retain diagnosis and explicit plain text fallback',()=>{
 for(const raw of ['<Alien>bad</Alien>','<Button turn="x" __proto__={bad}>bad</Button>','<Card onclick="bad"><Text>ok</Text></Card>','<Text>{window.alert(1)}</Text>','<Card><Text>bad</Card>','<Card><Button turn="x">ok</Button>']) {
  const source='```mimi-ui\n'+raw+'\n```'; const store=createBlockStore();
  event(store,'assistant.completed',{content:source},1); event(store,'run.completed',{},2);
  const block=store.snapshot('s1','m1').blocks[0];
  assert.equal(block.actions_enabled,false,raw); assert.ok(block.diagnostics.length,raw);
  assert.match(block.html,/纯文本降级/); assert.equal(block.raw_markup,raw+'\n');
 }
});

test('multiple blocks retain stable identities and ordinary code fences are not UI',()=>{
 const source='```text\n```mimi-ui\n<Alien/>\n```\n\n```mimi-ui\n<Text>one</Text>\n```\nbridge\n~~~mimi-ui\n<Text>two</Text>\n~~~';
 const store=createBlockStore();event(store,'assistant.completed',{content:source},1);event(store,'run.completed',{},2);
 const r=store.snapshot('s1','m1');assert.deepEqual(r.blocks.map(b=>b.block_id),['ui_0','ui_1']);assert.ok(r.blocks.every(b=>b.actions_enabled));
 assert.match(r.text,/bridge/);
});
test('App completeness, hidden expressions, unsafe names and catalog drift keep blocks inert',()=>{
 for(const raw of ['<App><p>unfinished','<If test="false"><Button turn="{window.alert(1)}">bad</Button></If>','<Slider name="__proto__"/>','<Text>broken {x</Text><Button turn="go">go</Button>']) {
  const store=createBlockStore();event(store,'assistant.completed',{content:'```mimi-ui\n'+raw+'\n```'},1);event(store,'run.completed',{},2);
  const b=store.snapshot('s1','m1').blocks[0];assert.equal(b.actions_enabled,false,raw);assert.ok(b.diagnostics.length);
 }
 const record=complete([content]).snapshot('s1','m1');record.blocks[0].catalog_version='older-catalog';const store=createBlockStore();store.restore(record,{provenance:'core'});
 assert.equal(store.snapshot('s1','m1').blocks[0].actions_enabled,false);assert.match(store.snapshot('s1','m1').blocks[0].diagnostics.join(''),/版本/);
});
test('terminal errors without message_id bind to their native run',()=>{
 const store=createBlockStore();event(store,'assistant.completed',{content},1);
 store.consume({name:'error',payload:{session_id:'s1',run_id:'r1',seq:2,message:'provider failed'}});
 const b=store.snapshot('s1','m1').blocks[0];assert.equal(b.status,'failed');assert.match(b.html,/本轮生成失败/);
});

test('streaming history restore rejects already observed sequence numbers',()=>{
 const store=createBlockStore();event(store,'assistant.delta',{delta:content.slice(0,80)},1);
 const record=store.snapshot('s1','m1'),replay=createBlockStore();replay.restore(record);
 event(replay,'assistant.delta',{delta:content.slice(0,80)},1);
 assert.equal(replay.snapshot('s1','m1').content,record.content);
});

test('control updates validate against native evaluated numeric bounds',()=>{
 const store=createBlockStore();const source='```mimi-ui\n<Card><Slider name="limit" value="4"/><Slider name="h" min={limit-2} max={limit*2} value="3"/></Card>\n```';
 event(store,'assistant.completed',{content:source},1);event(store,'run.completed',{},2);
 assert.throws(()=>store.setControl('s1','m1','ui_0','h',1,0),/Invalid slider/);
 store.setControl('s1','m1','ui_0','h',5,0);assert.equal(store.snapshot('s1','m1').blocks[0].state.h,5);
});
