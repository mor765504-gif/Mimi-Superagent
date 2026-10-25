import test from 'node:test';
import assert from 'node:assert/strict';
import feature, {layoutSeats} from '../../../web/features/org_formal/feature.js';
const data = () => ({contract_version:'seats.v1',source:{kind:'registry',id:'isolated'},version:'sha256:1',as_of:'2026-10-26',instances:null,diagnostics:[],seats:[
  {id:'new-root',seat_id:'new-root',name:'同名',layer:'apex',parent:null,status:'active',entry:{kind:'hermes'}},
  {id:'stable-b',seat_id:'stable-b',name:'同名',layer:'support',parent:'new-root',called_via:['new-root'],status:'paused'}]});
function context() {
  const events=new Map(), emitted=[], calls=[], elements={thread:{innerHTML:''},'p-body':{innerHTML:''},'p-title':{textContent:''}};
  const noop=()=>{};
  const ports={view:'org',orgMode:'formal',orgView:'list',orgCollab:false,orgSel:null,SEATS:[{id:'sample'}],GROUPS:[],LAYERS:{apex:'你',support:'支持'},GR:{vert:false,k:1,w:700,h:600},seatMark:()=>'<svg></svg>',treeLayout:noop,orgHTML:noop,seatDetail:noop,tempsOf:()=>99,graphTip:noop,orgOverview:noop,offCalls:()=>[],graphMount:noop,graphHTML:()=>'<div id="ograph"></div>',openPanel:()=>calls.push('panel'),renderThread:noop,renderPanel:noop,graphFit:()=>calls.push('fit'),zoomAt:(...args)=>calls.push(args)};
  const ctx={root:{querySelector:s=>elements[s.slice(1)] || null,ownerDocument:{defaultView:{matchMedia:()=>({matches:true})}}},slots:elements,fixture:false,auth:{authenticated:true,principal:'trusted',allowed_seats:['new-root']},http:async()=>data(),on:(n,fn)=>{events.set(n,fn);return()=>events.delete(n);},emit:(n,p)=>emitted.push([n,p]),ui:{toast:noop},dispatch:async(n,p)=>calls.push([n,p]),prototype:{get:n=>{if(!(n in ports))throw Error('Unknown port '+n);return ports[n];},set:(n,v)=>ports[n]=v,call:(n,...args)=>ports[n](...args)}};
  return {ctx,ports,events,emitted,calls,elements};
}
test('arbitrary stable ids and all hierarchy depths participate in native graph',()=>{
  const seats=data().seats.concat({id:'child',name:'Child',layer:'core',parent:'stable-b'});
  for(const vertical of [true,false]){const graph=layoutSeats(seats,vertical);assert.deepEqual([...graph.nodes.keys()].sort(),['child','new-root','stable-b']);assert.equal(graph.links.filter(x=>x.cls==='p').length,2);assert.ok([...graph.nodes.values()].every(x=>Number.isFinite(x.x)&&Number.isFinite(x.y)));}
});
test('mount, detail, refresh, stable navigation, zoom and cleanup use actual feature actions',async()=>{
  const h=context(), cleanup=await feature.mount(h.ctx);
  assert.equal(h.ports.SEATS[0].id,'new-root');assert.match(h.elements.thread.innerHTML,/正式 registry/);
  await feature.actions.oseat({id:'stable-b'},h.ctx);
  assert.match(h.elements['p-body'].innerHTML,/stable-b/);assert.match(h.elements['p-body'].innerHTML,/暂停/);assert.match(h.elements['p-body'].innerHTML,/未配置 \/ 未知/);
  await assert.rejects(()=>feature.actions['oseat-go']({id:'stable-b'},h.ctx),/暂停或归档/);
  await feature.actions['oseat-go']({id:'new-root'},h.ctx);
  assert.deepEqual(h.calls.find(x=>x[0]==='view')[1],{id:'new-root',seat_id:'new-root',registry_version:'sha256:1'});
  h.ctx.auth.allowed_seats=[];await assert.rejects(()=>feature.actions['oseat-go']({id:'new-root'},h.ctx),/未授权/);
  feature.actions['og-zoom']({id:'in'},h.ctx);assert.deepEqual(h.calls.at(-1),[350,300,1.25]);
  h.ctx.http=async()=>{const d=data();d.version='sha256:2';d.seats[1].name='改名';d.seats[1].status='archived';return d;};
  await feature.actions['org-refresh']({},h.ctx);assert.match(h.elements['p-body'].innerHTML,/归档/);assert.equal(h.elements['p-title'].textContent,'改名');
  cleanup();assert.equal(h.events.size,0);
});
test('read failure clears stale registry and fixture can never masquerade as formal',async()=>{
  const h=context();await feature.mount(h.ctx);
  h.ctx.http=async()=>{throw Object.assign(Error('unreadable'),{code:'REGISTRY_UNREADABLE'});};
  await feature.actions['org-refresh']({},h.ctx);assert.equal(h.ports.SEATS.length,0);assert.match(h.elements.thread.innerHTML,/REGISTRY_UNREADABLE/);assert.doesNotMatch(h.elements.thread.innerHTML,/同名/);
  h.ctx.http=async()=>({...data(),source:{kind:'fixture',id:'fixture'}});
  await feature.actions['org-refresh']({},h.ctx);assert.equal(h.ports.SEATS.length,0);
  h.ctx.fixture=true;await feature.actions['org-refresh']({},h.ctx);assert.match(h.elements.thread.innerHTML,/非真实组织/);
});
test('overlapping refresh responses cannot restore an obsolete registry',async()=>{
  const h=context();await feature.mount(h.ctx);let resolve;
  h.ctx.http=()=>new Promise(done=>resolve=done);const slow=feature.actions['org-refresh']({},h.ctx);
  h.ctx.http=async()=>({...data(),version:'newest'});await feature.actions['org-refresh']({},h.ctx);
  resolve({...data(),version:'obsolete'});await slow;
  assert.match(h.elements.thread.innerHTML,/newest/);assert.doesNotMatch(h.elements.thread.innerHTML,/obsolete/);
});
test('owner redraw announces controls in formal and actual modes, but not other views',async()=>{
  const h=context(), cleanup=await feature.mount(h.ctx);
  h.emitted.length=0;
  feature.actions.orgmode({id:'actual'},h.ctx);
  assert.ok(h.emitted.some(([name])=>name==='org:controls'));
  h.emitted.length=0;
  feature.actions.orgmode({id:'formal'},h.ctx);
  assert.ok(h.emitted.some(([name])=>name==='org:controls'));
  h.ports.view='mimi';h.emitted.length=0;
  await feature.actions['org-refresh']({},h.ctx);
  assert.ok(!h.emitted.some(([name])=>name==='org:controls'));
  cleanup();
});
test('U16 registry mutation event rereads authority, retains diagnostics and unsubscribes',async()=>{
  const h=context(), cleanup=await feature.mount(h.ctx);
  await feature.actions.oseat({id:'stable-b'},h.ctx);
  h.ctx.http=async()=>{const d=data();d.version='core-writeback';d.seats[1].name='Core 改名';d.seats[1].status='archived';d.diagnostics=[{severity:'warning',path:'seats[1].model',message:'Not configured'}];return d;};
  assert.equal(typeof h.events.get('org:registry-changed'),'function');
  h.events.get('org:registry-changed')({registry_version:'untrusted-event-hint'});
  await new Promise(resolve=>setImmediate(resolve));
  assert.match(h.elements.thread.innerHTML,/core-writeback/);
  assert.doesNotMatch(h.elements.thread.innerHTML,/untrusted-event-hint/);
  assert.match(h.elements.thread.innerHTML,/1 项未配置字段/);
  assert.equal(h.elements['p-title'].textContent,'Core 改名');
  assert.match(h.elements['p-body'].innerHTML,/归档/);
  assert.match(h.elements['p-body'].innerHTML,/未配置 \/ 未知/);
  h.ctx.http=async()=>{throw Object.assign(Error('unreadable'),{code:'REGISTRY_UNREADABLE'});};
  h.events.get('org:registry-changed')({});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(h.ports.SEATS.length,0);
  assert.match(h.elements.thread.innerHTML,/REGISTRY_UNREADABLE/);
  cleanup();assert.equal(h.events.size,0);
});
