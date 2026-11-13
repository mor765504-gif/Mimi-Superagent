import test from 'node:test';
import assert from 'node:assert/strict';
import { createActionController, plainBlock } from '../../../web/features/gu_actions/actions.js';
const block=()=>({session_id:'original',message_id:'m1',block_id:'ui_0',status:'complete',valid:true,closed:true,actions_enabled:true,state_revision:3,state:{hours:4,__cl:{todo:[true,false]}},actions:{k:{turn:'读四小时',copy:null},c:{copy:'实际复制内容',turn:null}},plain_text:'小时：4\n可以回我：「开始」'});
const payload=(key='k')=>({dataset:{sessionId:'original',messageId:'m1',blockId:'ui_0',stateRevision:'3',k:key}});
test('captures current state and original identity, concurrent clicks call adapter once',async()=>{
 const b=block(), calls=[];let finish;
 const controller=createActionController({getBlock:()=>b,authorize:()=>true,submit:e=>{calls.push(e);return new Promise(r=>finish=r)},lookup:async()=>({status:'unknown'}),writeText:async()=>{}});
 const a=controller.click(payload()), other=controller.click(payload());
 await Promise.resolve(); assert.equal(calls.length,1);assert.equal(calls[0].session_id,'original');assert.equal(calls[0].state_revision,3);
 finish({status:'accepted'});await Promise.all([a,other]);await controller.click(payload());assert.equal(calls.length,1);
});
test('copy never sends and failure remains visible',async()=>{
 let sends=0;const c=createActionController({getBlock:block,authorize:()=>true,submit:()=>sends++,lookup:async()=>({}),writeText:async()=>{throw Error('denied')}});
 await assert.rejects(c.click(payload('c')),/denied/);assert.equal(sends,0);
});
test('unknown outcome queries receipt before any later click, including changed state',async()=>{
 let sends=0,reads=0;const b=block();const c=createActionController({getBlock:()=>b,authorize:()=>true,submit:async()=>{sends++;throw Error('lost reply')},lookup:async()=>{reads++;return {status:'unknown'}},writeText:async()=>{}});
 assert.equal((await c.click(payload())).status,'unknown');b.state_revision=4;
 const p=payload();p.dataset.stateRevision='4';await c.click(p);assert.equal(sends,1);assert.equal(reads,2);
});
test('failed generation, stale controls, ambiguous action and unauthorized session never execute',async()=>{
 for(const patch of [{status:'failed'},{valid:false},{closed:false},{actions_enabled:false},{state_revision:4},{actions:{k:{turn:'x',copy:'y'}}}]){
  const b={...block(),...patch};const c=createActionController({getBlock:()=>b,authorize:()=>true,submit:()=>assert.fail('sent'),lookup:async()=>({}),writeText:async()=>assert.fail('copied')});
  await assert.rejects(c.click(payload()));
 }
});
test('plain projection includes exact command, current state, copy content and no title-as-command',()=>{
 const text=plainBlock(block());assert.match(text,/读四小时/);assert.match(text,/hours/);assert.match(text,/实际复制内容/);assert.doesNotMatch(text,/可以回我：「开始」/);
 assert.doesNotMatch(plainBlock({...block(),status:'failed'}),/可以回复|可以回我/);
});

test('known validation errors surface and unauthorized identities do not copy or send',async()=>{
 const error=Object.assign(Error('State revision conflict'),{status:409,code:'VERSION_CONFLICT'});
 const c=createActionController({getBlock:block,authorize:()=>true,submit:async()=>{throw error},lookup:()=>assert.fail('known rejection is not unknown'),writeText:async()=>{}});
 await assert.rejects(c.click(payload()),/revision conflict/);
 const denied=createActionController({getBlock:block,authorize:()=>false,submit:()=>assert.fail('sent'),lookup:()=>assert.fail('read'),writeText:()=>assert.fail('copied')});
 await assert.rejects(denied.click(payload('c')),/无权/);
});

import {resizeApp} from '../../../web/features/gu_actions/actions.js';
test('App height bridge checks active source, sandbox and bounded finite height',()=>{
 const source={},frame={contentWindow:source,style:{},getAttribute:()=> 'allow-scripts'};
 const root={querySelectorAll:()=>[frame]};
 assert.equal(resizeApp({source:{},data:{gu:'h',h:100}},root),false);
 assert.equal(resizeApp({source,data:{gu:'h',h:Infinity}},root),false);
 assert.equal(resizeApp({source,data:{gu:'h',h:1000}},root),true);assert.equal(frame.style.height,'640px');
 frame.getAttribute=()=> 'allow-scripts allow-same-origin';assert.equal(resizeApp({source,data:{gu:'h',h:100}},root),false);
});
