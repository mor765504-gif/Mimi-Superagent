import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {createBlockStore} from '../../../web/shared/genui-state.js';
import {createIncrementalParser,extractBlocks} from '../../../web/shared/genui/blocks.js';
import {createMarkupParser,guParse} from '../../../web/shared/genui/renderer.js';
const sources=['before\n```mimi-ui\n<Card><Slider name="h" value="2"/><Text>😀 {h}</Text><App><script>const x="<x>"</script></App></Card>\n```\nbridge\n~~~mimi-ui\n<Text>two</Text>\n~~~\nafter','```text\n```mimi-ui\n<Alien/>\n```\ntext','```mimi-ui\n<Card><Choice name="x" options="a|b"/><Text>{x}</Text>'];
for(const source of sources)for(const size of [1,2,7,31]){
 const parser=createIncrementalParser();let out;
 for(let i=0;i<source.length;i+=size){out=parser.append(source.slice(i,i+size));assert.deepEqual(out,extractBlocks(source.slice(0,i+size)));}
 assert.deepEqual(out,extractBlocks(source));
 for(const block of out.blocks){const p=createMarkupParser();let tree;for(const ch of block.raw_markup)tree=p.append(ch);assert.deepEqual(tree.root,guParse(block.raw_markup).root);assert.deepEqual(tree.D,guParse(block.raw_markup).D);}
}
const source='```mimi-ui\n<Card><Slider name="h" value="2"/><Checklist name="todo"><Item>one</Item></Checklist><Button turn="use {h}">go</Button>';
let changes=[],cloneChars=0;const original=structuredClone;globalThis.structuredClone=x=>{cloneChars+=x?.content?.length||0;return original(x)};
const store=createBlockStore({onDirty:c=>changes.push(c),localInteraction:true,authoritative:false});
let seq=0;const event=(name,p={})=>store.consume({name,payload:{session_id:'s',run_id:'r',message_id:'wire',seq:++seq,...p}});
for(const delta of source)event('assistant.delta',{delta});
assert.equal(cloneChars,0);assert.ok(changes.every(c=>!('content'in c)&&!('blocks'in c)));
let b=store.snapshot('s','wire').blocks[0];assert.equal(b.controls.h.local_interactive,true);assert.equal(b.actions_enabled,false);assert.doesNotMatch(b.html,/<iframe/);
store.editControl('s','wire','ui_0','h',4);let cap=store.captureDraft('s','wire','ui_0');assert.equal(store.draftBarrierValid('s','wire','ui_0',cap),true);
store.editControl('s','wire','ui_0','h',5);assert.equal(store.draftBarrierValid('s','wire','ui_0',cap),false);
event('assistant.completed',{content:source+'</Card>\n```'});event('run.completed');store.bindIdentity({session_id:'s',origin_session_id:'s',run_id:'r',stream_message_id:'wire',message_id:'42',native_identity:'verified'});
assert.equal(store.snapshot('s','42').blocks[0].actions_enabled,false);
const record=store.snapshot('s','42');record.blocks[0].state.h=3;record.blocks[0].state_revision=1;delete record.blocks[0].committed_state;store.restore(record,{provenance:'core'});
assert.equal(store.snapshot('s','42').blocks[0].state.h,5);assert.equal(store.snapshot('s','42').blocks[0].committed_state.h,3);
cap=store.captureDraft('s','42','ui_0');const ack=store.snapshot('s','42');ack.blocks[0].state.h=5;ack.blocks[0].state_revision=2;delete ack.blocks[0].committed_state;
store.editControl('s','42','ui_0','h',6);store.ackDraft('s','42','ui_0',cap,ack);assert.equal(store.snapshot('s','42').blocks[0].state.h,6);
store.invalidateAuthority();assert.equal(store.snapshot('s','42'),null);assert.equal(store.draftBarrierValid('s','42','ui_0',cap),false);
const native=createBlockStore();native.restore(record,{provenance:'core'});const canonical=native.snapshot('s','42');
function validate(value,expected=0){const result=spawnSync(process.execPath,['frontend/web/shared/genui/validate.mjs'],{input:JSON.stringify({operation:'control',record:canonical,control:{block_id:'ui_0',name:'todo',value,expected_version:1}}),encoding:'utf8'});assert.equal(result.status,expected,result.stderr);return result.status===0?JSON.parse(result.stdout):null;}
const once=validate({index:0,checked:true});canonical.blocks=once.blocks;validate({index:0,checked:true},1);canonical.blocks=record.blocks;
for(const value of [{index:true,checked:true},{index:0,checked:'true'},{index:-1,checked:true},true])validate(value,1);
console.log(JSON.stringify({status:'PASS',segmentationCases:sources.length*4,deltaEvents:changes.length,hotCloneContentChars:0,scope:'actual JS and Node validator, synthetic native records'},null,2));

// Regression assertions use the public store entries and synthetic authenticated records.
const preview=createBlockStore({onDirty:()=>{},localInteraction:true,authoritative:false});
let revisionSeq=0;
const previewEvent=(name,p={})=>preview.consume({name,payload:{session_id:'draft',run_id:'run',message_id:'wire',seq:++revisionSeq,...p}});
const pending='```mimi-ui\n<Card><Slider name="h" min="0" max="10" value="2"/>';
previewEvent('assistant.delta',{delta:pending});preview.editControl('draft','wire','ui_0','h',8);
previewEvent('assistant.completed',{content:pending.replace('max="10"','max="5"')+'</Card>\n```'});
const conflicted=preview.snapshot('draft','wire');assert.equal(conflicted.content_generation,1);assert.equal(conflicted.blocks[0].draft_state.h,8);assert.deepEqual(conflicted.blocks[0].draft_conflicts,['h']);assert.equal(conflicted.blocks[0].controls.h.local_interactive,false);assert.equal(conflicted.blocks[0].actions_enabled,false);
assert.match(conflicted.blocks[0].html,/草稿待确认/);
assert.throws(()=>preview.editControl('draft','wire','ui_0','h',4),/not locally/);
const invalid=createBlockStore({onDirty:()=>{},localInteraction:true,authoritative:false});invalid.consume({name:'assistant.delta',payload:{session_id:'invalid',run_id:'run',message_id:'wire',delta:'```mimi-ui\n<Card><Slider name="x" min="bad"/><Choice name="c" options="a|b"/>'}});
assert.equal(invalid.snapshot('invalid','wire').blocks[0].controls.x.local_interactive,false);assert.equal(invalid.snapshot('invalid','wire').blocks[0].controls.c.local_interactive,true);
