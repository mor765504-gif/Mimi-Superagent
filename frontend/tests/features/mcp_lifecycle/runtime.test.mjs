import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile,mkdtemp,cp,rm,writeFile} from 'node:fs/promises';
import {createRuntime,createWrapperRegistry,resolveAction} from '../../../web/shell/runtime.js';
import {buildRegistry} from '../../../tools/build-feature-registry.mjs';
import {featureEntries} from '../../../web/shell/feature-registry.generated.js';
const defer=()=>{let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};};
const app=entries=>createRuntime({entries,root:{querySelectorAll:()=>[]},http:async()=>({}),auth:{},ui:{toast(){}}});
test('single flight dependencies, dispatch snapshot, retry and owner cleanup',async()=>{
 const gate=defer(),order=[],seen=[];let attempts=0,events=0;
 const a=app([{id:'dep',dependencies:[],load:async()=>({default:{id:'dep',mount(){order.push('dep');}}})},{id:'x',lifetime:'view',dependencies:['dep'],actions:['effect'],load:async()=>{attempts++;await gate.promise;return {default:{id:'x',mount(c){order.push('x');c.on('tick',()=>events++);if(attempts===1)throw Error('mount failed');return ()=>order.push('release');},actions:{effect:p=>seen.push([p.value,p.dataset.v])}}};}}]);
 const first=a.ensure('x'),second=a.ensure('x');gate.resolve();await assert.rejects(first,/mount failed/);await assert.rejects(second,/mount failed/);assert.equal(attempts,1);assert.deepEqual(a.inspect().mounted,['dep']);a.ctx.emit('tick');assert.equal(events,0);
 const payload={value:'original',dataset:{v:'first'}};const dispatch=a.ctx.dispatch('effect',payload);payload.value='changed';payload.dataset.v='changed';await dispatch;assert.deepEqual(seen,[['original','first']]);assert.equal(attempts,2);a.ctx.emit('tick');assert.equal(events,1);a.unmount('x');a.ctx.emit('tick');assert.equal(events,1);assert.ok(!a.mounted.has('x'));assert.equal(order.filter(x=>x==='release').length,1);
});
test('converted wrappers release A beneath B, then B; reverse order too',()=>{
 for(const order of [['A','B'],['B','A']]){let fn=()=>['base'];const reg=createWrapperRegistry(()=>({get:()=>fn,set:(_,v)=>fn=v}));for(const owner of ['A','B'])reg.add(owner,'render',next=>()=>[...next(),owner]);assert.deepEqual(fn(),['base','A','B']);reg.release(order[0]);assert.deepEqual(fn(),['base',order[1]]);reg.release(order[1]);assert.deepEqual(fn(),['base']);}
});
test('joint refresh remains live after non-LIFO owner release',async()=>{
 const a=app([]),seen=[];for(const id of ['workshop_hold_stop','workshop_redo'])await a.mount({id,actions:{'workshop:refresh':()=>seen.push(id)}},id);a.unmount('workshop_hold_stop');await a.ctx.dispatch('workshop:refresh');assert.deepEqual(seen,['workshop_redo']);a.unmount('workshop_redo');await assert.rejects(a.ctx.dispatch('workshop:refresh'),{code:'FEATURE_UNAVAILABLE'});
});
test('all 41 IDs have truthful declarations, exact aliases and action owners',async()=>{
 const index=JSON.parse(await readFile(new URL('../../../docs/worklines/index.json',import.meta.url)));const names=featureEntries.flatMap(x=>[x.id,...x.aliases]);assert.equal(index.lines.length,30);assert.equal(index.direct_reuse.length,11);assert.equal(new Set(names).size,41);assert.equal(featureEntries.filter(x=>x.load).length,28);
 for(const e of featureEntries.filter(x=>x.load)){const f=(await import(new URL(`../../../web/features/${e.id}/feature.js`,import.meta.url))).default;assert.deepEqual(Object.keys(f.actions||{}),e.actions);}
 assert.equal(resolveAction('task',{dataset:{v:'accept'}}),'task:accept');
});
test('generator rejects dependency cycles, alias theft, missing declarations and duplicate ownership',async()=>{
 const root=await mkdtemp('/tmp/mcp-registry-');try{const source=new URL('../../../',import.meta.url);await cp(source.pathname+'docs/worklines',root+'/docs/worklines',{recursive:true});await cp(source.pathname+'contracts/common',root+'/contracts/common',{recursive:true});const original=JSON.parse(await readFile(root+'/contracts/common/feature-lifecycle.json'));for(const change of [m=>m.features[0].dependencies.push('target_role'),m=>m.features[0].aliases.push('mimi_side'),m=>delete m.features[0].declaration,m=>m.features[1].actions.push('chat:send')]){const m=structuredClone(original);change(m);await writeFile(root+'/contracts/common/feature-lifecycle.json',JSON.stringify(m));await assert.rejects(buildRegistry(root));}}finally{await rm(root,{recursive:true,force:true});}
});
test('first routeSync claims while loading, identical duplicate clicks dispatch once, I0 is claimed',async()=>{
 const gate=defer();let effects=0,loads=0;const a=app([{id:'mimi_memory',lifetime:'session',actions:['memory'],load:async()=>{loads++;await gate.promise;return {default:{id:'mimi_memory',actions:{memory:p=>{assert.equal(p.value,'captured');effects++;}}}};}}]);
 assert.equal(a.ctx.routeSync('memory',{value:'captured'}),true);assert.equal(a.ctx.routeSync('memory',{value:'captured'}),true);gate.resolve();await a.ensure('mimi_memory');await new Promise(r=>setImmediate(r));assert.equal(loads,1);assert.equal(effects,1);assert.equal(a.unmount('mimi_memory').retained,'session');
});
test('deactivation during pending mount releases a view and allows a fresh activation',async()=>{
 const gate=defer();let releases=0;const a=app([{id:'v',lifetime:'view',load:async()=>({default:{id:'v',async mount(){await gate.promise;return ()=>releases++;}}})}]);const pending=a.activate('v');await new Promise(r=>setImmediate(r));a.deactivate('v');gate.resolve();await pending;assert.equal(releases,1);assert.equal(a.mounted.size,0);await a.activate('v');assert.equal(a.mounted.size,1);a.deactivate('v');assert.equal(releases,2);
});
test('failed legacy raw-wrapper mount restores the original function',async()=>{
 let fn=()=>42;const original=fn;const a=app([]);a.attachPrototype({get:()=>fn,set:(_,v)=>fn=v});await assert.rejects(a.mount({id:'broken',mount(c){c.prototype.set('render',()=>0);throw Error('failed');}},'broken'),/failed/);assert.equal(fn,original);assert.equal(a.mounted.size,0);
});

test('task-new loads and dispatches through U04 without activating professional domains',async()=>{
 const descriptor=featureEntries.find(e=>e.id==='mimi_tasks');
 assert.ok(descriptor.actions.includes('task-new'));
 let loads=0,reads=0;
 const entries=featureEntries.filter(e=>e.load).map(e=>e.id==='mimi_tasks'?{...e,load:async()=>{loads++;return import('../../../web/features/mimi_tasks/feature.js');}}:{...e,load:async()=>{throw Error('Unexpected eager domain: '+e.id);}});
 const root={id:'app',querySelectorAll:()=>[],querySelector:()=>null,addEventListener(){},removeEventListener(){},ownerDocument:{addEventListener(){},removeEventListener(){}}};
 const runtime=createRuntime({entries,root,auth:{authenticated:true},ui:{toast(){}},http:async path=>{assert.equal(path,'/api/features/mimi_tasks/items');reads++;return {items:[]};}});
 runtime.attachPrototype({get:()=>null,set(){},call:name=>name==='isMimiView'?false:undefined});
 await runtime.ctx.dispatch('task-new');
 assert.deepEqual(runtime.inspect().mounted,['mimi_tasks']);assert.equal(loads,1);assert.equal(reads,1);assert.deepEqual(runtime.inspect().active,[]);
 runtime.dispose();
});
