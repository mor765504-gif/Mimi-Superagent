import test from 'node:test';
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import feature from '../../../web/features/mimi_memory/feature.js';

function bridge() {
  const child=spawn(process.env.UI26_PYTHON || 'python3.11',['-u','tests/features/mimi_memory/retry_bridge.py'],{stdio:['pipe','pipe','inherit']});
  const pending=[];
  createInterface({input:child.stdout}).on('line',line=>{
    const {resolve,reject}=pending.shift();
    const result=JSON.parse(line); result.error ? reject(new Error(result.error)) : resolve(result.value);
  });
  return {request:body=>new Promise((resolve,reject)=>{pending.push({resolve,reject});child.stdin.write(JSON.stringify(body)+'\n');}),
    close:()=>new Promise(resolve=>{child.once('exit',resolve);child.stdin.end();})};
}
function host(http) {
  const listeners=new Map(), toasts=[], receipts=[], writes=[];
  const element={innerHTML:'',insertAdjacentHTML(_,html){this.innerHTML=html+this.innerHTML;}};
  const input={value:'',focus(){},setSelectionRange(){}};
  const values={MEMORY:[],panelSub:null,input,renderPanel(){},settingsPanel(el){el.innerHTML=values.MEMORY.map(m=>m.text).join('\n');},grow(){},closePanel(){}};
  const ctx={root:{querySelector:()=>element,addEventListener:(n,fn)=>listeners.set(n,fn),removeEventListener:n=>listeners.delete(n)},slots:{'p-body':element},
    prototype:{get:n=>values[n],set:(n,v)=>values[n]=v,call:(n,...args)=>values[n](...args)},
    http:async(path,options)=>{if(options)writes.push(structuredClone(options.body));return http(path,options);},
    ui:{toast:value=>toasts.push(value)},emit:(_,value)=>receipts.push(value)};
  return {ctx,values,element,listeners,toasts,receipts,writes};
}

for (const mode of ['core','http']) test(`committed ${mode} response loss recovers truthful remember and withdrawal through real Core`,async()=>{
  const b=bridge();
  try {
    await b.request({mode});
    const dropped=new Set();
    const h=host(async(path,options)=>{
      const value=await b.request({path,body:options?.body});
      if(mode==='http' && options && !dropped.has(options.body.request_key)) {
        dropped.add(options.body.request_key); throw new Error('HTTP response lost after committed route');
      }
      return value;
    });
    const cleanup=feature.mount(h.ctx);await feature.actions.memory({},h.ctx);
    await feature.actions['add-mem']({},h.ctx);h.values.input.value='记住：RETRY_SENTINEL';
    const submit=async()=>{
      h.listeners.get('submit')({target:{id:'composer'},preventDefault(){},stopImmediatePropagation(){}});
      for(let n=0;n<100 && !h.toasts.length;n++) await new Promise(resolve=>setTimeout(resolve,10));
      assert.ok(h.toasts.length,'mutation completed');
    };
    await submit();
    assert.equal(h.values.input.value,'记住：RETRY_SENTINEL');
    assert.match(h.element.innerHTML,/操作结果未知/);
    assert.equal((await b.request({inspect:true})).events,1);
    if(mode==='core')assert.equal(h.receipts.at(-1).receipt.applied,null);
    h.toasts.length=0;await submit();
    assert.deepEqual(h.writes[0],h.writes[1]);
    assert.equal(h.receipts.at(-1).receipt.reason,'already_recorded');
    assert.match(h.toasts.at(-1),/已记住/);assert.equal(h.values.input.value,'');
    assert.equal((await b.request({inspect:true})).events,1);
    const id=h.values.MEMORY[0].id;
    if(mode==='http')await assert.rejects(feature.actions['del-mem']({id},h.ctx));
    else await feature.actions['del-mem']({id},h.ctx);
    assert.match(h.element.innerHTML,/操作结果未知/);
    let state=await b.request({inspect:true});assert.equal(state.snapshot.facts.length,0);assert.equal(state.events,2);
    // Even after a refresh removes the row, the exact pending withdrawal survives.
    await feature.actions['memory:refresh']({},h.ctx);
    await feature.actions['del-mem']({id},h.ctx);
    assert.deepEqual(h.writes[2],h.writes[3]);
    assert.equal(h.receipts.at(-1).receipt.reason,'already_recorded');
    assert.match(h.toasts.at(-1),/已删除/);
    assert.ok(h.toasts.every(t=>!t.includes('操作未应用')));
    state=await b.request({inspect:true});assert.equal(state.snapshot.facts.length,0);assert.equal(state.snapshot.tombstones.length,1);
    assert.equal(state.snapshot.scope_revision,'2');assert.equal(state.events,2);cleanup();
  } finally {assert.equal(await b.close(),0);}
});
