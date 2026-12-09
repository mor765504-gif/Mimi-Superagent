/* U11 owns approval presentation only. Domain facts come from the host adapter. */
const controllers = new WeakMap();
const english=()=>globalThis.document?.documentElement?.lang?.startsWith('en');
const say=(zh,en)=>english()?en:zh;
const choicesEn={once:'Allow once',session:'Allow for this session',always:'Always allow',deny:'Deny'};
const choices = {once:'同意这一次',session:'这次对话都同意',always:'以后都同意',deny:'不同意'};
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const states = new Set(['pending','authorizing','authorized','executing','succeeded','failed','denied','expired','cancelled','unknown']);
export function statusText(a) {
 const labels = {pending:'等待点头',authorizing:'正在确认授权，请稍候',authorized:'已授权，等待动作结果',executing:'已授权，执行中',succeeded:a.receipt?.status==='succeeded'?'已完成':'等待动作结果确认',failed:'执行失败，请查看动作回执',denied:'已拒绝，未执行',expired:'已过期，未执行',cancelled:'已撤回，未执行',unknown:'动作结果待核实，请勿重复执行'};
 const labelsEn={pending:'Approval needed',authorizing:'Confirming authorization',authorized:'Authorized; awaiting result',executing:'Authorized; running',succeeded:a.receipt?.status==='succeeded'?'Completed':'Awaiting result confirmation',failed:'Execution failed; inspect receipt',denied:'Denied; not executed',expired:'Expired; not executed',cancelled:'Withdrawn; not executed',unknown:'Outcome unknown; do not repeat'};
 let text=(english()?labelsEn:labels)[a.status] || say('状态待核实','Status unknown');
 if(a.undo?.status==='compensated') text+=say('；补偿已完成，原执行记录保留','; Compensation completed; original record retained');
 if(a.undo?.status==='corrected') text+=say('；更正已记录，原执行事实保留','; Correction recorded; execution retained');
 if(a.undo?.status==='irreversible') text+=say('；动作已发生，不可撤回','; Action occurred and cannot be undone');
 if(a.undo?.status==='pending') text+=say('；正在补偿','; Compensation in progress');
 if(a.undo?.status==='failed') text+=say('；补偿失败，原动作仍有效','; Compensation failed; original action remains');
 if(a.undo?.status==='unknown') text+=say('；补偿结果待核实','; Compensation outcome unknown');
 if(a.undo?.status==='in_progress') text+=say('；动作执行中，暂不能撤回','; Action running; cannot undo yet');
 if(a.run_status==='stop_requested')text+=say('；已请求停止原运行','; Stop requested');
 if(a.run_status==='stop_unknown')text+=say('；停止结果待核实','; Stop outcome unknown');
 if(a.run_status==='stopping') text+=say('；正在停止原运行','; Stopping');
 if(['cancelled','completed','failed','interrupted'].includes(a.run_status))text+=say('；原运行：','; Run: ')+a.run_status;
 return text;
}
export function approvalMarkup(a, busy=false) {
 const deadline=a.deadline?new Date(a.deadline*1000).toLocaleString():say('未提供','Not provided');
 const button=(act,value,label,cls='')=>`<button class="${cls}" data-act="${act}" data-id="${esc(a.approval_id)}" data-v="${esc(value)}"${busy?' disabled':''}>${esc(label)}</button>`;
 return `<span class="k">${esc(a.summary)}</span><p>${say('期限：','Deadline: ')}${esc(deadline)}</p><span role="status">${esc(statusText(a))}</span>`+
 (a.status==='pending'?`<div class="decide">${a.allowed_choices.map(c=>button('decide',c,(english()?choicesEn:choices)[c],c==='deny'?'no':'yes')).join('')}</div>`:'')+
 `<div class="after">${button('undo','', say('撤销','Undo'))}${button('approval-stop','',say('停止','Stop'))}${button('approval-refresh','',say('刷新状态','Refresh status'))}</div>`+
 (a.receipt?`<p>${say('动作回执：','Action receipt: ')}${esc(a.receipt.receipt_id)} · ${esc(a.receipt.detail || a.receipt.status)}</p>`:'')+
 (a.undo?.detail?`<p>${esc(a.undo.detail)}</p>`:'');
}
export function createApprovalController(ctx) {
 const records=new Map(),inflight=new Map(),keys=new Map(),renderedMarkup=new WeakMap(),expiryTimers=new Map();
 const sessions=new Map();let watching=false,disposed=false;
 function armExpiry(a){
  clearTimeout(expiryTimers.get(a.approval_id));expiryTimers.delete(a.approval_id);
  if(!watching||a.status!=='pending')return;
  const delay=Math.max(0,Math.min(2147483647,a.deadline*1000-Date.now()+30));
  expiryTimers.set(a.approval_id,setTimeout(()=>{expiryTimers.delete(a.approval_id);void refresh({id:a.approval_id}).catch(e=>ctx.ui.toast(e.message));},delay));
 }
 const permitted=s=>ctx.auth?.authenticated && ctx.auth?.principal && ctx.auth.allowed_sessions?.includes(s);
 function ingest(a) {
  if(!a || !permitted(a.session_id))throw new Error('审批不属于宿主授权会话');
  for(const field of ['approval_id','request_id','session_id','run_id','message_id']) if(typeof a[field]!=='string'||!a[field])throw new Error('审批缺少真实身份：'+field);
  if(!Number.isFinite(a.deadline)||!Number.isInteger(a.version)||!states.has(a.status)||!Array.isArray(a.allowed_choices)||a.allowed_choices.some(c=>!Object.hasOwn(choices,c)))throw new Error('审批状态格式无效');
  const old=records.get(a.approval_id);
  if(old && ['session_id','run_id','request_id','message_id'].some(k=>old[k]!==a[k]))throw new Error('审批身份发生冲突');
  if(old && old.version>=a.version)return old;
  records.set(a.approval_id,Object.freeze({...a}));armExpiry(a);render();return a;
 }
 function target(p={}) {
  const id=p.approval_id || p.id || p.args?.[0];
  const matches=[...records.values()].filter(a=>a.approval_id===id||a.message_id===id);
  if(matches.length!==1)throw new Error('审批尚未绑定真实请求，请刷新后重试');
  if(!permitted(matches[0].session_id))throw new Error('审批会话未授权');
  return matches[0];
 }
 const base=a=>`/api/features/approval/items/${encodeURIComponent(a.approval_id)}`;
 const query=a=>`?session_id=${encodeURIComponent(a.session_id)}&run_id=${encodeURIComponent(a.run_id)}`;
 async function refresh(p) {const a=target(p);return ingest(await ctx.http(base(a)+query(a)));}
 async function mutate(p,operation,extra={}) {
  const a=target(p),key=a.approval_id;
  if(inflight.has(key)){const current=inflight.get(key);if(current.operation!==operation||current.choice!==extra.choice)throw new Error('原审批操作尚在处理中');return current.promise;}
  const retryKey=[key,a.version,operation,extra.choice||''].join(':');
  if(!keys.has(retryKey))keys.set(retryKey,globalThis.crypto.randomUUID());
  const work=Promise.resolve().then(async()=>{
   try {const result=await ctx.http(base(a)+'/'+operation,{method:'POST',body:{session_id:a.session_id,run_id:a.run_id,request_id:a.request_id,expected_version:a.version,request_key:keys.get(retryKey),...extra}});return ingest(result);}
   catch(error) {if(error.status===409)return refresh({id:a.approval_id});if(error.status===503){try{await refresh({id:a.approval_id});}catch{ /* Keep the original uncertain-outcome error visible. */ }}throw error;}
   finally {inflight.delete(key);render();}
  });inflight.set(key,{operation,choice:extra.choice,promise:work});render();return work;
 }
 async function decide(p) {
  const a=target(p);let choice=p.choice??p.dataset?.v??p.value??p.args?.[1];
  if(choice==='yes')choice='once';if(choice==='no')choice='deny';
  if(!a.allowed_choices.includes(choice))throw new Error('当前审批不允许此选择');
  if(a.status!=='pending')return refresh({id:a.approval_id});
  // Deadline is authoritative on the server; a local expired card re-reads it.
  return mutate(p,'decision',{choice});
 }
 function render() {
  if(!ctx.root?.querySelectorAll)return;
  const threads=ctx.prototype.get('THREADS');
  // Original messages/mascot/markup remain with the native renderer. Replace only
  // the ask controls that already carry the original message's id.
  for(const [view,messages] of Object.entries(threads||{}))for(const m of messages) {
   if(!m.ask)continue; // Historical prototype-only decoration, never a producer requirement.
   const a=[...records.values()].find(x=>x.message_id===(m.message_id||m.id)&&m.session_id===x.session_id);
   const nodes=[...ctx.root.querySelectorAll('[data-act="decide"], [data-act="undo"], [data-approval-id], [data-approval-message]')];
   const found=nodes.find(n=>a?n.dataset.approvalId===a.approval_id||n.dataset.approvalMessage===m.id||n.dataset.id===m.id:n.dataset.approvalMessage===m.id||n.dataset.id===m.id);
   if(!found)continue;
   const box=(found.dataset.approvalId||found.dataset.approvalMessage)?found:found.closest('.decide, .after');if(!box)continue;
   const html=a?approvalMarkup(a,inflight.has(a.approval_id)):'<span role="status">审批尚未绑定真实请求</span><div class="decide"><button data-act="decide" data-id="'+esc(m.id)+'" data-v="no">'+esc(m.ask.no)+'</button><button data-act="decide" data-id="'+esc(m.id)+'" data-v="yes">'+esc(m.ask.yes)+'</button></div>';
   box.className='approval-card';
   box.dataset.approvalMessage=m.id;
   if(a)box.dataset.approvalId=a.approval_id;
   if(renderedMarkup.get(box)!==html){renderedMarkup.set(box,html);box.innerHTML=html;}
  }
  // Host facts have their own presentation region INSIDE the native thread.
  // These are approval objects, never canonical chat messages or U01 .bub rows.
  const thread=ctx.slots?.thread || ctx.root.querySelector?.('#thread');
  if(!thread?.ownerDocument)return;
  const session=sessions.get(ctx.prototype.get('view'));
  const visible=[...records.values()].filter(a=>a.session_id===session&&permitted(a.session_id));
  const old=[...thread.querySelectorAll('[data-approval-host-card]')];
  for(const node of old)if(!visible.some(a=>a.approval_id===node.dataset.approvalId))node.remove();
  for(const a of visible){
   let card=old.find(n=>n.dataset.approvalId===a.approval_id);
   if(!card){card=thread.ownerDocument.createElement('section');card.className='guard approval-card';card.dataset.approvalHostCard='';thread.append(card);}
   card.dataset.approvalId=a.approval_id;card.dataset.sessionId=a.session_id;card.dataset.runId=a.run_id;card.dataset.requestId=a.request_id;
   card.setAttribute('aria-label','审批 '+a.summary);
   const html=approvalMarkup(a,inflight.has(a.approval_id))+`<p>${say('运行：','Run: ')}${esc(a.run_id)} · ${say('请求：','Request: ')}${esc(a.request_id)}</p>`;
   if(renderedMarkup.get(card)!==html){renderedMarkup.set(card,html);card.innerHTML=html;}
  }
 }
 async function load(session_id,run_id) {
  if(!permitted(session_id))throw new Error('会话未授权');
  const result=await ctx.http('/api/features/approval/items?session_id='+encodeURIComponent(session_id)+(run_id?'&run_id='+encodeURIComponent(run_id):''));
  if(!disposed)result.items.forEach(ingest);return result.items;
 }
 function bindSession({view,session_id}){if(typeof view!=='string'||!permitted(session_id))throw new Error('会话未授权');sessions.set(view,session_id);render();}
 return {ingest,get:id=>records.get(id),decide,undo:p=>mutate(p,'undo'),stop:p=>mutate(p,'stop'),refresh,load,render,bindSession,watchExpiry(){watching=true;records.forEach(armExpiry)},dispose(){disposed=true;watching=false;expiryTimers.forEach(clearTimeout);expiryTimers.clear();ctx.root?.querySelectorAll?.('[data-approval-host-card]').forEach(n=>n.remove())}};
}
function controller(ctx){if(!controllers.has(ctx))controllers.set(ctx,createApprovalController(ctx));return controllers.get(ctx);}
export default {
 id:'approval',
 async mount(ctx) {
  const c=controller(ctx),cleanups=[];c.watchExpiry();
  cleanups.push(ctx.on('shell:render-thread',()=>c.render()));
  cleanups.push(ctx.on('shell:view',()=>c.render()));
  cleanups.push(ctx.on('chat:session',p=>{try{c.bindSession(p);void c.load(p.session_id).catch(e=>ctx.ui.toast(e.message));}catch(e){ctx.ui.toast(e.message)}}));
  cleanups.push(ctx.on('chat:projection',p=>{try{c.bindSession(p);}catch(e){ctx.ui.toast(e.message)}}));
  // U01 supplies native session events; no second stream is opened here.
  cleanups.push(ctx.on('approval:pending',a=>{void c.load(a.session_id,a.run_id).catch(e=>ctx.ui.toast(e.message));}));
  cleanups.push(ctx.on('approval:updated',a=>{void c.load(a.session_id,a.run_id).catch(e=>ctx.ui.toast(e.message));}));
  const nativeEvent=e=>{if(e.name?.startsWith('approval.')||e.name?.startsWith('run.')||['tool.completed','tool.failed'].includes(e.name)){const p=e.payload||e.data||{};if(permittedEvent(p))void c.load(p.session_id,p.run_id).then(items=>Promise.all(items.filter(a=>a.run_status==='stopping').map(a=>c.refresh({id:a.approval_id})))).catch(err=>ctx.ui.toast(err.message));}};
  const permittedEvent=p=>ctx.auth?.allowed_sessions?.includes(p.session_id)&&typeof p.run_id==='string';
  cleanups.push(ctx.on('session:event',nativeEvent));
  cleanups.push(ctx.on('chat:event',nativeEvent));
  if(ctx.root && globalThis.MutationObserver){const observer=new MutationObserver(()=>c.render());observer.observe(ctx.root,{childList:true,subtree:true});cleanups.push(()=>observer.disconnect());}
  const doc=ctx.root.ownerDocument;const onLanguage=()=>c.render();doc?.addEventListener('mimi:language',onLanguage);cleanups.push(()=>doc?.removeEventListener('mimi:language',onLanguage));
  c.render();
  for(const session of ctx.auth?.allowed_sessions||[])void c.load(session).catch(e=>ctx.ui.toast(e.message));
  return ()=>{cleanups.forEach(f=>f());c.dispose();controllers.delete(ctx)};
 },
 actions:{decide:(p,ctx)=>controller(ctx).decide(p),undo:(p,ctx)=>controller(ctx).undo(p),'approval-stop':(p,ctx)=>controller(ctx).stop(p),'approval-refresh':(p,ctx)=>controller(ctx).refresh(p)}
};
