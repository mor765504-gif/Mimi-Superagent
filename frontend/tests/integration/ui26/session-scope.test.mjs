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

test('temporary authority failure pauses new writes, preserves mounted work and recovers only same subject',async()=>{
 let fail=true, writes=0, disposed=0, stale=0, restored=0;
 const original={authenticated:true,principal:'p',profile:'profile',allowed_sessions:['s'],allowed_seats:[]};
 const runtime=createRuntime({http:async(path,options={})=>{
  if(path==='/api/context'){if(fail)throw Error('offline');return {...{auth:original}};}
  if(options.method==='POST')writes++;return {};
 },auth:original,root:{id:'app',querySelectorAll:()=>[]},ui:{}});
 await runtime.mount({id:'background',mount(ctx){ctx.on('auth:stale',()=>stale++);ctx.on('auth:restored',()=>restored++);return ()=>disposed++;}},'background');
 await assert.rejects(runtime.ctx.http('/api/features/target_role/sessions',{method:'POST'}),/offline/);
 assert.equal(writes,1);assert.equal(stale,1);assert.equal(disposed,0);
 await assert.rejects(runtime.ctx.http('/api/features/groups/items',{method:'POST'}),{code:'AUTH_STALE'});assert.equal(writes,1);
 fail=false;await runtime.refreshAuth();assert.equal(restored,1);assert.equal(disposed,0);assert.deepEqual(runtime.ctx.auth.allowed_sessions,['s']);
 await runtime.ctx.http('/api/features/target_role/sessions/s/chat',{method:'POST'});assert.equal(writes,2);runtime.dispose();assert.equal(disposed,1);
});

test('direct context read failure also makes authority stale',async()=>{
 const runtime=createRuntime({http:async()=>{throw Error('offline')},auth:{authenticated:true,allowed_sessions:['s']},root:{id:'app',querySelectorAll:()=>[]},ui:{}});
 await assert.rejects(runtime.ctx.http('/api/context'),/offline/);assert.equal(runtime.ctx.auth.authenticated,false);assert.deepEqual(runtime.ctx.auth.allowed_sessions,[]);runtime.dispose();
});

test('profile bootstrap and new session refresh grants before returning',async()=>{
 let count=0;const calls=[];
 const auth={authenticated:true,principal:'p',profile:'f',allowed_sessions:[]};
 const runtime=createRuntime({auth,root:{id:'app',querySelectorAll:()=>[]},ui:{},http:async(path)=>{
  calls.push(path);if(path==='/api/context')return {auth:{...auth,allowed_sessions:['s'+count]}};
  count++;return {route:{state:'active'}};
 }});
 await runtime.ctx.http('/api/features/mimi_profiles/bootstrap',{method:'POST'});assert.deepEqual(runtime.ctx.auth.allowed_sessions,['s1']);
 await runtime.ctx.http('/api/features/mimi_profiles/a3/sessions',{method:'POST'});assert.deepEqual(runtime.ctx.auth.allowed_sessions,['s2']);
 assert.deepEqual(calls,['/api/features/mimi_profiles/bootstrap','/api/context','/api/features/mimi_profiles/a3/sessions','/api/context']);runtime.dispose();
});
