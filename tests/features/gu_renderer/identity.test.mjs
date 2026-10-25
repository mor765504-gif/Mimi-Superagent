import test from 'node:test';
import assert from 'node:assert/strict';
import {createBlockStore} from '../../../web/shared/genui-state.js';
import {blockHTML, persistControl} from '../../../web/features/gu_renderer/feature.js';
import {createActionController} from '../../../web/features/gu_actions/actions.js';
import {event, binding, content, finish} from './identity-fixture.mjs';

test('wire-only successful terminal is an inert preview until explicit native binding',async()=>{
 const store=createBlockStore();finish(store);
 const before=store.snapshot('rotated','wire');
 assert.equal(before.message_id,null);assert.equal(before.stream_message_id,'wire');
 assert.equal(before.native_identity,'pending');assert.equal(before.terminal,'completed');
 assert.equal(before.blocks[0].valid,true);assert.equal(before.blocks[0].actions_enabled,false);
 assert.match(before.blocks[0].html,/disabled/);assert.doesNotMatch(before.blocks[0].html,/<iframe/);
 assert.throws(()=>store.setControl('rotated','wire','ui_0','h',3,0),/complete|identity/);
 assert.equal(store.bindIdentity({...binding,origin_session_id:'other'}),false);
 assert.equal(store.bindIdentity({...binding,stream_message_id:'other'}),false);
 assert.equal(store.bindIdentity(binding),true);
 const bound=store.snapshot('rotated','native-42');
 assert.equal(bound.message_id,'native-42');assert.equal(bound.native_identity,'verified');
 assert.equal(bound.presentation_key,before.presentation_key);
 assert.equal(bound.blocks[0].raw_markup,before.blocks[0].raw_markup);
 assert.equal(bound.blocks[0].state_revision,0);assert.deepEqual(bound.blocks[0].state,before.blocks[0].state);
 assert.equal(bound.blocks[0].actions_enabled,true);assert.match(bound.blocks[0].html,/<iframe/);
 const domkey=s=>blockHTML(s.blocks[0]).match(/data-k="([^"]+)"/)[1];
 assert.equal(domkey(bound),domkey(before));assert.equal(store.all().length,1);
 store.setControl('rotated','native-42','ui_0','h',4,0);
 const edited=store.snapshot('rotated','native-42');
 store.bindIdentity(binding);assert.deepEqual(store.snapshot('rotated','native-42'),edited);
 assert.equal(store.bindIdentity({...binding,message_id:'conflict'}),false);
 const effects=[];const controller=createActionController({getBlock:(s,m)=>store.snapshot(s,m)?.blocks[0],authorize:()=>true,
  submit:async e=>{effects.push(e);return e},lookup:()=>assert.fail('lookup'),writeText:()=>assert.fail('copy')});
 const b=edited.blocks[0],k=Object.keys(b.actions)[0];
 const receipt=await controller.click({dataset:{sessionId:'rotated',messageId:'native-42',blockId:'ui_0',stateRevision:'1',k}});
 assert.equal(receipt.message_id,'native-42');assert.equal(receipt.state_revision,1);assert.equal(effects.length,1);
});

test('binding order, terminal failures and native metadata never promote a failed run',()=>{
 for(const terminal of ['run.completed','run.failed','run.cancelled','error','done']){
  const store=createBlockStore();store.consume(event('message.started',0));store.bindIdentity(binding);
  store.consume(event('assistant.completed',1,{content}));store.consume(event(terminal,2));
  const b=store.snapshot('rotated','native-42').blocks[0];assert.equal(b.actions_enabled,terminal==='run.completed');
 }
 const store=createBlockStore();
 store.consume(event('assistant.completed',1,{content,native_identity:'verified',native_message_id:'native-42'}));
 store.consume(event('run.completed',2));
 assert.equal(store.snapshot('rotated','native-42').blocks[0].actions_enabled,true);
 store.consume(event('run.failed',3));store.bindIdentity(binding);
 store.consume(event('run.completed',4));
 assert.equal(store.snapshot('rotated','native-42').blocks[0].actions_enabled,false);
});

test('history needs an explicit trusted source, not a plausible ID or saved frontend flags',()=>{
 const store=createBlockStore();finish(store);store.bindIdentity(binding);store.setControl('rotated','native-42','ui_0','h',4,0);
 const record=store.snapshot('rotated','native-42');
 const untrusted=createBlockStore();untrusted.restore(record);
 assert.equal(untrusted.snapshot('rotated','native-42').blocks[0].actions_enabled,false);
 const restored=createBlockStore();restored.restore(record,{provenance:'core'});
 assert.deepEqual(restored.snapshot('rotated','native-42'),record);
 // Recovery arriving after live rendering merges into the original presentation identity.
 const live=createBlockStore();finish(live);live.bindIdentity(binding);
 const key=live.snapshot('rotated','native-42').presentation_key;
 live.restore({...record,presentation_key:'history-different-key'},{provenance:'core'});
 assert.equal(live.all().length,1);assert.equal(live.snapshot('rotated','native-42').presentation_key,key);
 assert.equal(live.snapshot('rotated','native-42').blocks[0].state_revision,1);
 live.restore({...record,last_seq:0,terminal:null,final_received:false},{provenance:'core'});
 assert.equal(live.snapshot('rotated','native-42').blocks[0].actions_enabled,true,'late Core read cannot undo newer observed completion');
 const legacy={...record};delete legacy.native_identity;
 restored.restore(legacy,{provenance:'core'});
 assert.equal(restored.snapshot('rotated','native-42').blocks[0].actions_enabled,false);
});

test('persist control rejects pending identity before any HTTP state write',async()=>{
 let calls=0;
 await assert.rejects(persistControl({dataset:{sessionId:'s',messageId:'wire',blockId:'ui_0'}},{root:{},http:()=>{calls++}}),/block|identity/i);
 assert.equal(calls,0);
});
