import { createRuntime } from '/web/shell/runtime.js';
import { mountPrototype } from '/web/shell/prototype.js';
import feature, { getRenderer } from '/web/features/gu_renderer/feature.js';
import actionFeature from '/web/features/gu_actions/feature.js';

const results=[], toast=[];
const mid='m13_'+crypto.randomUUID(), runId='r13_'+crypto.randomUUID();
const report=document.createElement('pre');report.id='u13-results';report.style='position:fixed;right:8px;top:8px;z-index:99999;background:white;color:black;padding:12px;font-size:12px;max-width:540px';document.body.append(report);
const assert=(condition,name)=>{results.push({status:condition?'PASS':'FAIL',name});if(!condition)throw new Error(name)};
async function http(path,{method='GET',body}={}) {const response=await fetch(path,{method,headers:{'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body)});const data=await response.json();if(!response.ok)throw new Error(data.error?.message||'HTTP '+response.status);return data}
const wait=()=>new Promise(resolve=>setTimeout(resolve,50));
try {
 const runtime=createRuntime({root:document.querySelector('#app'),http,auth:(await http('/api/context')).auth,fixture:false,ui:{toast:m=>toast.push(m),refresh(){}}});
 runtime.attachPrototype(mountPrototype(runtime.ctx));
 // Frozen U01 render port fixture binds only the original renderer to its injected messages.
 runtime.ctx.prototype.set('renderThread',runtime.ctx.prototype.get('original:renderThread'));
 await runtime.mount(feature,'gu_renderer');
 // Actual read-only U14 consumer; its real control path calls the U13/Core adapter.
 await runtime.mount(actionFeature,'gu_actions');
 const ctx=runtime.ctx,threads=ctx.prototype.get('THREADS');threads.mimi=[{id:mid,message_id:mid,session_id:'s13',who:'mimi',t:'U13 fixture',text:''}];ctx.prototype.set('view','mimi');
 let started=0;addEventListener('message',e=>{if(e.data?.u13==='app-start')started++});
 const raw='<Card title="U13 隔离浏览器检查"><Choice name="pace" options="慢|快"/><Slider name="h" label="小时" min="0" max="10" value="2"/><Checklist name="todo"><Item>读一篇</Item></Checklist><Text>{h} 小时，{pace}</Text><Actions><Button turn="{h} {pace}">下一轮</Button></Actions><App height="90"><p>原生沙箱小工具</p><script>parent.postMessage({u13:"app-start"},"*")</script></App></Card>';
 const content='前文\n```mimi-ui\n'+raw+'\n```\n后文';let seq=0;
 async function deliver(name,payload={}){const event={name,payload:{session_id:'s13',message_id:mid,run_id:runId,seq:++seq,...payload}};await http('/__test__/event',{method:'POST',body:event});ctx.emit('chat:event',event);ctx.prototype.call('renderThread')}
 await deliver('assistant.delta',{delta:content.slice(0,75)});
 assert([...document.querySelectorAll('[data-gu-block] button')].every(b=>b.disabled),'partial UI has no active controls');
 await deliver('assistant.completed',{content});
 assert(!document.querySelector('[data-gu-block] iframe'),'App scripts wait for successful run terminal');
 assert(document.querySelector('[data-act="gu-btn"]').disabled,'assistant.completed does not authorize Button');
 await deliver('run.completed');
 for(let i=0;i<40&&!started;i++)await wait();
 const frame=document.querySelector('[data-gu-block] iframe'),win=frame?.contentWindow;
 assert(frame&&started===1,'successful terminal mounts native sandboxed App exactly once');
 assert(!document.querySelector('[data-act="gu-btn"]').disabled,'valid complete block enables action');
 ctx.prototype.call('renderThread');await wait();
 assert(document.querySelector('[data-gu-block] iframe')===frame&&frame.contentWindow===win&&started===1,'native thread redraw preserves iframe node and browsing context');
 const pick=[...document.querySelectorAll('[data-act="gu-pick"]')].find(el=>el.dataset.v==='快');
 await ctx.dispatch('gu-pick',{dataset:pick.dataset});
 const block=getRenderer(ctx).snapshot('s13',mid).blocks[0];
 assert(block.state.pace==='快'&&block.state_revision===1,'actual U14 consumer updates real Core via U13 port');
 assert(document.querySelector('[data-gu-block] iframe')===frame&&started===1,'persisted local control patch preserves App');
 const tick=document.querySelector('[data-act="gu-tick"]');await ctx.dispatch('gu-tick',{dataset:tick.dataset});
 assert(getRenderer(ctx).snapshot('s13',mid).blocks[0].state.__cl.todo[0]===true,'checklist change persisted');
 const slider=document.querySelector('[data-gu-slider]');await ctx.dispatch('gu:slider',{dataset:slider.dataset,value:4});
 assert(getRenderer(ctx).snapshot('s13',mid).blocks[0].state.h===4,'slider change persisted');
 const saved=(await http('/api/features/gu_renderer/blocks?session_id=s13&message_id='+encodeURIComponent(mid))).record;
 ctx.emit('chat:history',{session_id:'s13',messages:[{id:mid,session_id:'s13',role:'assistant',content}]});
 for(let i=0;i<60&&getRenderer(ctx).snapshot('s13',mid).blocks[0].state_revision!==3;i++)await wait();
 const replay=getRenderer(ctx).snapshot('s13',mid).blocks[0];
 assert(replay.raw_markup===raw+'\n'&&replay.state.h===4&&replay.state.pace==='快'&&replay.state_revision===3,'history reload restores exact raw markup and persisted revision');
 ctx.prototype.set('view','s-other');ctx.prototype.call('renderThread');
 ctx.emit('chat:event',{name:'run.failed',payload:{session_id:'s13',message_id:mid,run_id:runId,seq:++seq}});
 assert(getRenderer(ctx).snapshot('s13',mid).blocks[0].status==='failed'&&!threads['s-other']?.length,'old stream completion cannot write to a newly selected session');
 assert(document.querySelector('.dango')||document.querySelector('svg'),'native visual shell and mascot assets remain present');
 assert(toast.length===0,'no hidden mount/adapter failures');
 ctx.emit('genui:restore',saved);ctx.prototype.set('view','mimi');ctx.prototype.call('renderThread');
 await Promise.race([new Promise(resolve=>document.querySelector('[data-gu-block] iframe')?.addEventListener('load',resolve,{once:true})),new Promise(resolve=>setTimeout(resolve,1000))]);
 report.style='position:fixed;right:8px;bottom:8px;z-index:99999;background:white;color:black;padding:8px;font-size:11px;max-width:420px;max-height:110px;overflow:auto';
 report.textContent=JSON.stringify({evidence_level:'U01 event fixture + actual native shell/U13/U14 + isolated Core/adapter',results},null,2);report.dataset.status='PASS';
}catch(error){results.push({status:'FAIL',name:error.message,stack:error.stack});report.textContent=JSON.stringify({results,toast},null,2);report.dataset.status='FAIL';console.error(error)}
