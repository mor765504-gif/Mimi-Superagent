import {createRuntime} from '/web/shell/runtime.js';
import {mountPrototype} from '/web/shell/prototype.js';
import approval from '/web/features/approval/feature.js';
import chat from '/web/features/target_role/feature.js';
const checks=[];
const http=async(path,options={})=>{const r=await fetch(path,{method:options.method||'GET',headers:{'Content-Type':'application/json'},body:options.body?JSON.stringify(options.body):undefined});const data=await r.json();if(!r.ok)throw Object.assign(Error(data.error?.message||data.error||'HTTP '+r.status),{status:r.status});return data;};
const wait=async(p)=>{const end=Date.now()+10000;while(!p()){if(Date.now()>end)throw Error('browser wait timeout');await new Promise(r=>setTimeout(r,20));}};
const check=(p,label)=>{if(!p)throw Error(label);checks.push({status:'PASS',label});};
const card=id=>document.querySelector(`[data-approval-id="${id}"]`);
window.a4={checks};
try{
 const prior=await http('/api/test/evidence');
 const seed=await http('/api/test/start',{method:'POST',body:{}});
 const {auth}=await http('/api/context');
 const rt=createRuntime({http,root:document.querySelector('#app'),auth,fixture:false,ui:{toast:text=>checks.push({toast:text}),refresh(){}}});
 rt.attachPrototype(mountPrototype(rt.ctx));window.a4.rt=rt;
 check(Object.values(rt.ctx.prototype.get('THREADS')).flat().length===0,'normalmode starts with empty THREADS');
 await rt.mount(approval,'approval');await new Promise(r=>setTimeout(r,60));
 check(!card(seed.approval_id),'approval before projection does not leak to unbound view');
 await rt.mount(chat,'target_role');rt.ctx.emit('shell:ready',{});
 await wait(()=>card(seed.approval_id));
 check(Object.values(rt.ctx.prototype.get('THREADS')).flat().length===0,'host-read card mounts with zero chat rows and no ask');
 check(!!document.querySelector('#thread .hero svg'),'native mascot remains mounted');
 check(card(seed.approval_id).dataset.runId===seed.run_id,'card has exact native run');
 window.a4.pendingReady=true;
 if(prior.phase!=='after')await wait(()=>window.a4.continue===true);
 if(prior.phase==='after'){
  await wait(()=>card(seed.approval_id).textContent.includes('已完成'));
  check(card(seed.approval_id).textContent.includes('动作回执'),'page reload reads persisted resolved card');
  check((await http('/api/test/evidence')).effect_readback==='original\neffect\n','page reload preserves actual effect once');
  window.a4.status='PASS';window.a4.phase='reloaded';
 }else{
  const button=card(seed.approval_id).querySelector('[data-act="decide"][data-v="once"]');button.click();button.click();
  await wait(()=>card(seed.approval_id).textContent.includes('已授权'));
  let ev=await http('/api/test/evidence');check(ev.effects===0&&ev.effect_readback==='original\n','authorization is not effect completion');
  check(ev.decisions.filter(x=>x.path.endsWith('/decision')).length===1,'duplicate UI decisions cause one native decision');
  await rt.ctx.dispatch('chat:open',{view:'mimi',session_id:'other-session'});
  check(!card(seed.approval_id),'session switch removes original approval controls');
  await rt.ctx.dispatch('chat:open',{view:'mimi',session_id:'native-session'});await wait(()=>card(seed.approval_id));
  check(card(seed.approval_id).dataset.runId===seed.run_id,'return restores original run association');
  await http('/api/test/release',{method:'POST',body:{}});
  card(seed.approval_id).querySelector('[data-act="approval-refresh"]').click();await wait(()=>card(seed.approval_id).textContent.includes('已完成'));
  ev=await http('/api/test/evidence');check(ev.effects===1&&ev.effect_readback==='original\neffect\n','real Session path executes one isolated file append');
  // Actual U01 sender starts the next Session stream; U11 observes its existing chat:event.
  const before=ev.approvals.length;
  rt.ctx.slots.input.value='another isolated file';
  const sending=rt.ctx.dispatch('chat:send',{value:'another isolated file'});sending.catch(e=>checks.push({send_error:e.message}));
  let second;
  const until=Date.now()+10000;
  while(Date.now()<until){ev=await http('/api/test/evidence');second=ev.approvals.find(a=>a.approval_id!==seed.approval_id&&a.status==='pending');if(second&&card(second.approval_id))break;await new Promise(r=>setTimeout(r,40));}
  check(!!second&&!!card(second.approval_id)&&ev.approvals.length===before+1,'native approval after projection mounts through actual U01 chat:event');
  check(!Object.values(rt.ctx.prototype.get('THREADS')).flat().some(m=>m.ask||m.message_id?.startsWith?.('ui_card_')),'approval does not fabricate canonical chat rows');
  card(second.approval_id).querySelector('[data-act="undo"]').click();await wait(()=>card(second.approval_id).textContent.includes('已撤回'));
  await sending;ev=await http('/api/test/evidence');check(ev.effects===1,'pending cancellation prevents second native effect');
  window.a4.status='PASS';window.a4.phase='first';
 }
 window.a4.cards=Array.from(document.querySelectorAll('[data-approval-host-card]')).map(n=>({id:n.dataset.approvalId,run_id:n.dataset.runId,session_id:n.dataset.sessionId,text:n.textContent}));
 window.a4.evidence=await http('/api/test/evidence');
}catch(e){window.a4.status='FAIL';window.a4.error=e.stack;console.error(e);}
