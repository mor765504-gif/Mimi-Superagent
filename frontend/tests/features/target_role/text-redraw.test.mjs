import test from 'node:test';
import assert from 'node:assert/strict';
import feature from '../../../web/features/target_role/feature.js';

// Exercise the mounted U01 projection with observable Text-child replacement.
// Real DOM Range coverage runs through the normal ProductRuntime local fixture.
async function fixture(role='user', incremental=true) {
  const listeners=new Map(), rows=new Map(), stored=new Map();
  const ownerDocument={defaultView:{sessionStorage:{getItem:key=>stored.get(key)??null,setItem:(key,value)=>stored.set(key,value)}}};
  const toolbar={dataset:{},remove(){}};
  const input={value:'',dataset:{},addEventListener(){},removeEventListener(){}};
  const thread={dataset:{},parentElement:{querySelector:()=>toolbar},
    querySelector:()=>null,querySelectorAll:()=>[...rows.values()]};
  const values={view:'mimi',THREADS:{},BOTS:[]};
  function reconcile(messages) {
    const keep=new Set(messages.map(m=>m.presentation_key));
    for(const key of rows.keys())if(!keep.has(key))rows.delete(key);
    for(const m of messages) {
      if(rows.has(m.presentation_key))continue;
      const text={writes:0,child:null,
        get textContent(){return this.child?.data || '';},
        set textContent(value){this.writes++;this.child={data:value};}};
      rows.set(m.presentation_key,{dataset:{},text,
        querySelector:selector=>selector==='[data-chat-text]'?text:null,
        querySelectorAll:()=>[]});
    }
  }
  values.reconcileThreadMessages=reconcile;
  const emit=(name,payload)=>{for(const fn of listeners.get(name)||[])fn(payload);};
  const ctx={fixture:false,auth:{principal:'test'},root:{ownerDocument,addEventListener(){},removeEventListener(){}},
    slots:{input,thread},genuiFlags:{incremental_rendering:incremental},
    prototype:{get:k=>values[k],set:(k,v)=>{values[k]=v;},call:(k,...args)=>{
      if(k==='reconcileThreadMessages')return reconcile(...args);
      if(k==='renderThread')return emit('shell:before-render-thread',{view:'mimi'});
      if(k==='original:renderThread')return reconcile(values.THREADS.mimi);
    }},
    on:(name,fn)=>{const handlers=listeners.get(name)||[];handlers.push(fn);listeners.set(name,handlers);return ()=>handlers.splice(handlers.indexOf(fn),1);},
    emit,ui:{toast:message=>assert.fail(message)},
    http:async path=>path.endsWith('/targets')?{seats:[],version:1}:{data:[]}};
  const dispose=await feature.mount(ctx);
  emit('groups:session-selected',{view:'mimi',session_id:'session'});
  function history(content, second=false) {
    emit('groups:history',{view:'mimi',session_id:'session',data:[{id:'one',role,content},
      ...(second?[{id:'two',role:'user',content:'new appended message'}]:[])]});
  }
  function redraw(){const detail={view:'mimi'};emit('shell:before-render-thread',detail);assert.equal(detail.handled,true);}
  return {history,redraw,dispose,rows,get text(){return rows.get('history:session:one').text;}};
}

for(const incremental of [true,false])for(const role of ['user','assistant']) {
  test(`unchanged ${role} history retains its Text child through forced redraw and append (incremental=${incremental})`,async()=>{
    const f=await fixture(role,incremental);
    try {
      f.history('D13dc original bottom setup one');
      const text=f.text,child=text.child,writes=text.writes;
      for(let i=0;i<5;i++)f.redraw();
      f.history('D13dc original bottom setup one',true);
      assert.equal(f.text,text);assert.equal(text.child,child);assert.equal(text.writes,writes);
      assert.equal(text.textContent,'D13dc original bottom setup one');
      assert.equal(f.rows.size,2);
    } finally {f.dispose();}
  });
}

test('real content updates replace stale text and repeated normalized object content stays stable',async()=>{
  const f=await fixture();
  try {
    f.history('old');const text=f.text,old=text.child;
    f.history('updated');assert.equal(text.textContent,'updated');assert.notEqual(text.child,old);
    f.history({answer:42});assert.equal(text.textContent,'{"answer":42}');
    const child=text.child,writes=text.writes;
    f.history({answer:42});f.redraw();assert.equal(text.child,child);assert.equal(text.writes,writes);
    f.history('');assert.equal(f.rows.size,0);
    f.history('new content after empty history');assert.equal(f.text.textContent,'new content after empty history');
  } finally {f.dispose();}
});
