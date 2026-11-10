import test from 'node:test';
import assert from 'node:assert/strict';
import feature, {resolveChatTarget,groupItems} from '../../../web/features/groups/feature.js';
import {SideChats} from '../../../web/shared/chat/sides.js';

const group={resource_id:'group_1',group_id:'group_1',session_id:'native_1',kind:'group',name:'Original',members:['seat.a','seat.b'],version:1,state:'active'};
function context(http) {
  const listeners=new Map(),ports={GROUPS:[],SIDES:[],THREADS:{},view:'group_1',panelSub:null,manageMembers:true};
  const retryElement={hidden:true,innerHTML:'',setAttribute(){},remove(){}};
  const input={value:'Draft name'};
  const ctx={http,auth:{authenticated:true,principal:'alice',allowed_seats:['seat.a','seat.b']},slots:{},
    root:{ownerDocument:{createElement:()=>{if(!retryElement.created){retryElement.created=true;return retryElement;}return {hidden:true,innerHTML:'',setAttribute(){},remove(){}};},querySelector:()=>input},append(){},addEventListener(){},removeEventListener(){}},
    on(name,fn){const set=listeners.get(name)||new Set();set.add(fn);listeners.set(name,set);return()=>set.delete(fn);},
    emit(name,payload){for(const fn of listeners.get(name)||[])fn(payload);},
    ui:{refresh(){},toast(){}},
    prototype:{get(name){if(name==='original:renderThread')return()=>{};return ports[name];},set(name,value){ports[name]=value;},call(name,...args){if(name==='go'){ports.view=args[0];ctx.emit('shell:view',{id:args[0]});}}},
    dispatch:(name,payload={})=>feature.actions[name](payload,ctx),
  };return {ctx,ports,retryElement,input};
}
function fixtureResponses(items=[group]) {
  return async(path,opts)=>{
    if(path==='/api/features/org_formal/registry')return{contract_version:'seats.v1',seats:[{seat_id:'seat.a',name:'A',status:'active'},{seat_id:'seat.b',name:'B',status:'active'}]};
    if(path==='/api/features/groups/items'&&!opts)return{items:structuredClone(items)};
    if(path.endsWith('/messages'))return{session_id:'native_1',data:[]};
    throw Error('Unexpected adapter call: '+path);
  };
}

test('SideChats calls implemented adapter endpoints with native fork basis and versions',async()=>{
  const calls=[],sides=new SideChats(async(path,options)=>{calls.push([path,options]);return{item:group};},()=> 'key');
  await sides.create('Side');await sides.fork('native/source','Fork');await sides.rename(group,'Renamed');await sides.delete(group);
  assert.deepEqual(calls.map(x=>[x[0],x[1].method]),[
    ['/api/features/groups/sides','POST'],['/api/features/groups/sides','POST'],
    ['/api/features/groups/items/group_1','PATCH'],['/api/features/groups/items/group_1','DELETE']]);
  assert.deepEqual(calls[1][1].body,{name:'Fork',parent_session_id:'native/source',fork_basis:'all_messages_at_fork',request_key:'key'});
  assert.equal(calls[2][1].body.expected_version,1);
});

test('member action uses current Core version and exports captured native routing ids',async()=>{
  const calls=[],base=fixtureResponses();
  const {ctx}=context(async(path,opts)=>{if(opts?.method==='PATCH'){calls.push([path,opts]);return{item:{...group,members:['seat.b'],version:2}};}return base(path,opts);});
  const cleanup=await feature.mount(ctx);
  assert.deepEqual(resolveChatTarget(ctx,'group_1','seat.a'),{group_id:'group_1',session_id:'native_1',seat_id:'seat.a',group_expected_version:1});
  await ctx.dispatch('member',{id:'seat.a'});
  assert.equal(calls[0][0],'/api/features/groups/items/group_1');
  assert.deepEqual(calls[0][1].body.members,['seat.b']);
  assert.equal(calls[0][1].body.expected_version,1);
  assert.throws(()=>resolveChatTarget(ctx,'group_1','seat.missing'),/当前群成员/);
  const snapshot=groupItems(ctx);snapshot[0].members.length=0;
  assert.equal(groupItems(ctx)[0].members.length,2,'public snapshot cannot mutate routing state');
  cleanup();
});

test('rename failure preserves draft and retry uses the exact original request key/version',async()=>{
  const calls=[],base=fixtureResponses();let fail=true;
  const {ctx,retryElement}=context(async(path,opts)=>{
    if(opts?.method==='PATCH'){
      calls.push(structuredClone(opts));if(fail)throw Object.assign(Error('native unavailable'),{status:503});
      return{item:{...group,name:'Draft name',version:2}};
    }return base(path,opts);
  });
  const cleanup=await feature.mount(ctx);
  await assert.rejects(ctx.dispatch('groups:rename',{id:'group_1',name:'Draft name'}),/native unavailable/);
  assert.equal(retryElement.hidden,false);
  assert.ok(retryElement.innerHTML.includes('groups:retry'));
  fail=false;await ctx.dispatch('groups:retry');
  assert.deepEqual(calls[0].body,calls[1].body);
  assert.equal(calls[1].body.name,'Draft name');
  assert.equal(retryElement.hidden,true);
  cleanup();
});

test('history hands off to U01 projection without replacing its message/UI state',async()=>{
  const {ctx,ports}=context(fixtureResponses());
  const kept=[{id:'native-1',ui:{state_revision:7},text:'owned by U01'}];let renders=0;
  const get=ctx.prototype.get;ctx.prototype.get=name=>name==='original:renderThread'?()=>renders++:get(name);
  ctx.on('groups:history',({view})=>{ports.THREADS[view]=kept;ctx.emit('chat:projection',{view});});
  const cleanup=await feature.mount(ctx);
  await ctx.dispatch('groups:refresh');
  assert.equal(ports.THREADS.group_1,kept);
  assert.equal(ports.THREADS.group_1[0].ui.state_revision,7);
  ctx.emit('shell:render-thread',{view:'group_1'});
  assert.equal(renders,0,'U01 consumer controls its native renderer and GenUI state');
  cleanup();
});

test('a successful create retry releases its key for a later intentional new side',async()=>{
  const side1={...group,kind:'side',resource_id:'side_1',side_id:'side_1',session_id:'side_native_1',members:[]};
  const side2={...side1,resource_id:'side_2',side_id:'side_2',session_id:'side_native_2'};
  let posts=0,visible=[group];const keys=[],base=fixtureResponses();
  const {ctx}=context(async(path,opts)=>{
    if(path==='/api/features/groups/items'&&!opts)return{items:structuredClone(visible)};
    if(path==='/api/features/groups/sides'&&opts?.method==='POST'){
      keys.push(opts.body.request_key);posts++;
      if(posts===1)throw Error('lost response');
      const item=posts===2?side1:side2;
      visible=posts===2?[group,side1]:[group,side1,side2];return{item};
    }return base(path,opts);
  });
  const cleanup=await feature.mount(ctx);
  await assert.rejects(ctx.dispatch('create-side',{name:'Same intent'}),/lost response/);
  await ctx.dispatch('groups:retry');
  await ctx.dispatch('create-side',{name:'Same intent'});
  assert.equal(keys[0],keys[1],'retry uses original Core reservation key');
  assert.notEqual(keys[1],keys[2],'later intentional create receives a new reservation');
  cleanup();
});
