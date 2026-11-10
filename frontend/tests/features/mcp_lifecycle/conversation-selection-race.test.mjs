// Execute actual U01 module, ChatSender history and draft storage; defer only HTTP responses.
import test from 'node:test';import assert from 'node:assert/strict';
import feature from '../../../web/features/target_role/feature.js';
import {createDrafts} from '../../../web/features/target_role/drafts.js';
const deferred=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b});return {promise,resolve,reject};};
const tick=()=>new Promise(r=>setImmediate(r));
const group={resource_id:'group-view',session_id:'group-sid',kind:'group',group_id:'g',members:['seat'],version:1};
const side={resource_id:'side-view',session_id:'side-sid',kind:'side',side_id:'side',members:[],version:1};
async function setup(saved=group.session_id){
 const disk=new Map(),storage={getItem:k=>disk.get(k)??null,setItem:(k,v)=>disk.set(k,v)};
 const auth={authenticated:true,principal:'owner',profile:'p',allowed_sessions:['ordinary','ordinary-2',group.session_id,side.session_id]};
 const drafts=createDrafts(storage,auth);for(const [sid,text] of [[group.session_id,'group draft'],[side.session_id,'side draft'],['ordinary','ordinary draft'],['ordinary-2','second draft']]){drafts.activate(sid);drafts.sync(sid,text);}drafts.activate(saved);
 const listeners=new Map(),calls=[],histories=new Map(),requests=new Map(),errors=[],toolbar={innerHTML:'',remove(){}};
 const input={value:'',dataset:{},addEventListener(){},removeEventListener(){},focus(){}};
 const thread={dataset:{},parentElement:{querySelector:()=>toolbar},querySelector:()=>null,querySelectorAll:()=>[]};
 const ports={view:'mimi',GROUPS:[],SIDES:[],THREADS:{},BOTS:[]};
 const ctx={fixture:false,auth,slots:{input,thread},root:{ownerDocument:{defaultView:{sessionStorage:storage}},querySelector:()=>null},ui:{toast:e=>errors.push(e)},
  on(name,fn){const set=listeners.get(name)||new Set();set.add(fn);listeners.set(name,set);return()=>set.delete(fn);},emit(name,p){calls.push([name,p]);for(const fn of listeners.get(name)||[])fn(p);},
  prototype:{get:name=>ports[name],set:(name,value)=>ports[name]=value,call(name,...args){if(name==='go'){ports.view=args[0];ctx.emit('shell:view',{id:args[0]});}}},
  async http(path,options={}){if(options.method==='POST'&&path.endsWith('/sessions')&&requests.has('create'))return requests.get('create').promise;if(path.endsWith('/targets'))return {version:'v1',seats:[{seat_id:'seat',name:'Seat',available:true,session_id:'ordinary-2'}]};if(path.endsWith('/sessions'))return {data:[{id:group.session_id,conversation_kind:'group'},{id:side.session_id,conversation_kind:'side'},{id:'ordinary',conversation_kind:'ordinary'},{id:'ordinary-2',conversation_kind:'ordinary'}]};
   const sid=path.match(/sessions\/([^/]+)\/messages$/)?.[1];if(sid){calls.push(['history-request',sid]);if(histories.has(sid))return histories.get(sid).promise;return {session_id:sid,data:[]};}throw Error(path);},
  async dispatch(action,p={}){if(action==='groups:refresh')throw Error('mapping unavailable');return feature.actions[action](p,ctx);}
 };
 const cleanup=await feature.mount(ctx);
 return {ctx,ports,input,drafts,calls,histories,requests,cleanup,errors,ready(){ctx.emit('groups:changed',{items:[group,side],status:'ready'});},async failedInitial(){ctx.emit('groups:changed',{items:[],status:'unavailable'});await ctx.dispatch('chat:restore-selection');ctx.emit('shell:ready',{});}};
}
for(const saved of [group.session_id,side.session_id])test(`failed initial ${saved}, explicit ordinary, then mapping recovery keeps ordinary/draft`,async()=>{
 const x=await setup(saved);try{await x.failedInitial();await x.ctx.dispatch('chat:open',{id:'ordinary'});x.input.value='new user draft';x.ready();await tick();await tick();assert.equal(x.ports.view,'mimi');assert.equal(x.input.value,'new user draft');assert.equal(x.calls.filter(([event,sid])=>event==='history-request'&&sid===saved).length,0);assert.equal((await x.ctx.dispatch('chat:draft-capture')).session_id,'ordinary');assert.equal(x.drafts.activate(saved).text,saved===group.session_id?'group draft':'side draft');}finally{x.cleanup();}
});
for(const winner of ['ordinary','side','sidebar','seat'])test(`late in-flight initial history loses to explicit ${winner} selection`,async()=>{
 const x=await setup();try{x.ready();const held=deferred();x.histories.set(group.session_id,held);const restore=x.ctx.dispatch('chat:restore-selection');await tick();
 if(winner==='ordinary')await x.ctx.dispatch('chat:open',{id:'ordinary'});
 if(winner==='side')await x.ctx.dispatch('chat:open',{id:side.session_id});
 if(winner==='sidebar')x.ctx.prototype.call('go',side.resource_id);
 if(winner==='seat')await x.ctx.dispatch('chat:open-seat',{id:'seat'});
 const selectedView=x.ports.view;x.input.value='explicit draft survives';held.resolve({session_id:group.session_id,data:[]});await restore;await tick();assert.equal(x.ports.view,selectedView);assert.equal(x.input.value,'explicit draft survives');
 if(winner!=='sidebar')assert.equal((await x.ctx.dispatch('chat:draft-capture')).session_id,winner==='side'?side.session_id:winner==='seat'?'ordinary-2':'ordinary');
 assert.ok(x.calls.some(([event,detail])=>event==='chat:history'&&detail.session_id===group.session_id),'late real history remains available under its original session');
 }finally{x.cleanup();}
});
test('mapping recovery with no explicit selection still restores saved group and draft',async()=>{const x=await setup();try{await x.failedInitial();x.ready();await tick();await tick();assert.equal(x.ports.view,group.resource_id);assert.equal(x.input.value,'group draft');assert.equal((await x.ctx.dispatch('chat:draft-capture')).session_id,group.session_id);}finally{x.cleanup();}});
test('two ordinary selections cannot let older history overwrite the newer mimi binding',async()=>{const x=await setup();try{const held=deferred();x.histories.set('ordinary',held);const old=x.ctx.dispatch('chat:open',{id:'ordinary'});await tick();await x.ctx.dispatch('chat:open',{id:'ordinary-2'});x.input.value='latest ordinary draft';held.resolve({session_id:'ordinary',data:[]});await old;assert.equal((await x.ctx.dispatch('chat:draft-capture')).session_id,'ordinary-2');assert.equal(x.input.value,'latest ordinary draft');}finally{x.cleanup();}});
test('late initial side history cannot replace later explicit group/menu selection',async()=>{const x=await setup(side.session_id);try{x.ready();const held=deferred();x.histories.set(side.session_id,held);const restore=x.ctx.dispatch('chat:restore-selection');await tick();await x.ctx.dispatch('chat:open',{id:group.session_id});x.input.value='chosen group draft';held.resolve({session_id:side.session_id,data:[]});await restore;assert.equal(x.ports.view,group.resource_id);assert.equal(x.input.value,'chosen group draft');assert.equal((await x.ctx.dispatch('chat:draft-capture')).session_id,group.session_id);}finally{x.cleanup();}});
test('late seat lookup cannot supersede a newer explicit ordinary selection',async()=>{const x=await setup();try{const held=deferred(),original=x.ctx.http;x.ctx.http=path=>path.endsWith('/targets')?held.promise:original(path);const seat=x.ctx.dispatch('chat:open-seat',{id:'seat'});await x.ctx.dispatch('chat:open',{id:'ordinary'});x.input.value='keep ordinary draft';held.resolve({version:'v2',seats:[{seat_id:'seat',available:true,session_id:'ordinary-2'}]});await seat;assert.equal(x.ports.view,'mimi');assert.equal(x.input.value,'keep ordinary draft');assert.equal((await x.ctx.dispatch('chat:draft-capture')).session_id,'ordinary');}finally{x.cleanup();}});
test('accepted new session does not steal a later explicit selection or get discarded',async()=>{const x=await setup();try{const held=deferred();x.requests.set('create',held);const created=x.ctx.dispatch('chat:new');await x.ctx.dispatch('chat:open',{id:'ordinary'});x.input.value='keep existing conversation';held.resolve({session:{id:'created'}});assert.equal((await created).session.id,'created');assert.equal((await x.ctx.dispatch('chat:draft-capture')).session_id,'ordinary');assert.equal(x.input.value,'keep existing conversation');assert.equal(x.calls.filter(([event,sid])=>event==='history-request'&&sid==='created').length,0);}finally{x.cleanup();}});
