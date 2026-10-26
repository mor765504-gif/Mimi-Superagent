import test from 'node:test';
import assert from 'node:assert/strict';
import {createRuntime} from '../../../web/shell/runtime.js';

test('actual owner consumers see context grants before synchronous session events, then deletion revokes',async()=>{
 let sessions=['ordinary'],consumer;const calls=[];
 const host=async(path,options={})=>{
  calls.push([path,options.method||'GET']);
  if(path==='/api/context')return {auth:{authenticated:true,allowed_sessions:[...sessions],allowed_seats:['seat']}};
  if(options.method==='POST')sessions.push('native-saved-id');
  if(options.method==='DELETE')sessions=sessions.filter(s=>s!=='native-saved-id');
  return {item:{session_id:'never-authorize-from-this-return-value'}};
 };
 const runtime=createRuntime({http:host,auth:Object.freeze({authenticated:true,allowed_sessions:['ordinary']}),root:{id:'app',querySelectorAll:()=>[]},ui:{}});
 await runtime.mount({id:'consumer',mount(ctx){consumer=ctx;ctx.on('chat:session',({session_id})=>assert.ok(ctx.auth.allowed_sessions.includes(session_id)));}},'consumer');
 await runtime.ctx.http('/api/features/groups/items',{method:'POST',body:{}});
 consumer.emit('chat:session',{session_id:'native-saved-id'});
 assert.ok(!consumer.auth.allowed_sessions.includes('never-authorize-from-this-return-value'));
 assert.ok(Object.isFrozen(consumer.auth)&&Object.isFrozen(consumer.auth.allowed_sessions));
 await runtime.ctx.http('/api/features/groups/items/group-id',{method:'DELETE',body:{}});
 assert.deepEqual(consumer.auth.allowed_sessions,['ordinary']);
 assert.deepEqual(calls.map(c=>c[0]),['/api/features/groups/items','/api/context','/api/features/groups/items/group-id','/api/context']);
 runtime.dispose();
});

test('context refresh failure fails closed; reads and ordinary chat do not refresh',async()=>{
 const calls=[];
 const runtime=createRuntime({http:async(path)=>{calls.push(path);if(path==='/api/context')throw Error('current authority unavailable');return {};},auth:{authenticated:true,allowed_sessions:['old']},root:{id:'app',querySelectorAll:()=>[]},ui:{}});
 await runtime.ctx.http('/api/features/groups/items');
 await runtime.ctx.http('/api/features/target_role/sessions/s/chat',{method:'POST'});
 assert.equal(calls.length,2);
 await assert.rejects(runtime.ctx.http('/api/features/target_role/sessions',{method:'POST'}),/current authority unavailable/);
 assert.equal(runtime.ctx.auth.authenticated,false);assert.deepEqual(runtime.ctx.auth.allowed_sessions,[]);
 runtime.dispose();
});
