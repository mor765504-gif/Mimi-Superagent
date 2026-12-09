import test from 'node:test';
import assert from 'node:assert/strict';
import { createRuntime } from '../../../web/shell/runtime.js';
const root={id:'app',querySelectorAll:()=>[]};
const create=()=>createRuntime({root,auth:{},http(){},ui:{toast(){}}});

test('panel decorators run after every owner wrapper and teardown keeps function identity',async()=>{
 const app=create(),order=[];
 const base=()=>{order.push('base');app.ctx.emit('shell:render-panel',{element:'panel'});};
 const ports=new Map([['renderPanel',base]]);
 app.attachPrototype({get:name=>ports.get(name),set:(name,value)=>ports.set(name,value),call:(name,...args)=>ports.get(name)(...args)});
 const wrapper=()=>{base();order.push('owner-paint');};
 app.ctx.prototype.set('renderPanel',wrapper);
 assert.equal(app.ctx.prototype.get('renderPanel'),wrapper);
 app.ctx.on('shell:render-panel',()=>order.push('sibling-decorator'));
 app.ctx.prototype.call('renderPanel');
 await Promise.resolve();
 assert.deepEqual(order,['base','owner-paint','sibling-decorator']);
 app.dispose();
});

test('joint workshop refresh calls both actual owners and preserves either failure',async()=>{
 const app=create(),calls=[];
 await app.mount({id:'workshop_hold_stop',actions:{'workshop:refresh':()=>{calls.push('U17');throw Error('real U17 failure');}}},'workshop_hold_stop');
 await app.mount({id:'workshop_redo',actions:{'workshop:refresh':async()=>{calls.push('U18');return 'read';}}},'workshop_redo');
 await assert.rejects(app.ctx.dispatch('workshop:refresh'),/real U17 failure/);
 assert.deepEqual(calls,['U17','U18']);
 app.dispose();
});
