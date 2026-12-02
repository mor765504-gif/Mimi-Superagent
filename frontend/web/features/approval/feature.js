/* U11 owns approval presentation only. Domain facts come from the host adapter. */
const controllers = new WeakMap();
const english=()=>globalThis.document?.documentElement?.lang?.startsWith('en');
const say=(zh,en)=>english()?en:zh;
const choicesEn={once:'Allow once',session:'Allow for this session',always:'Always allow',deny:'Deny'};
const choices = {once:'同意这一次',session:'这次对话都同意',always:'以后都同意',deny:'不同意'};
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const states = new Set(['pending','authorizing','authorized','executing','succeeded','failed','denied','expired','cancelled','unknown']);
const runText = {
 stop_requested:['已请求停止原运行','Stop requested for the original run'],
 stop_unknown:['停止结果待核实','Stop outcome unknown'],
 stopping:['正在停止原运行','Stopping the original run'],
 cancelled:['原运行已取消','Original run cancelled'],
 completed:['原运行已结束','Original run completed'],
 failed:['原运行失败','Original run failed'],
 interrupted:['原运行已中断','Original run interrupted'],
};

async function approvalRequest(ctx, path, options) {
 try {
  return await ctx.http(path, options);
 } catch (error) {
  const messages = {
   400: ['审批请求不完整或无效，请刷新后重试','This approval request is incomplete or invalid. Refresh to try again.'],
   401: ['请登录后查看审批','Sign in to review approvals.'],
   403: ['你没有权限进行此审批操作','You do not have permission to take this approval action.'],
   404: ['这项审批已不可用','This approval is no longer available.'],
   409: ['审批已变化，请刷新后重新确认','This approval changed. Refresh it and review the action again.'],
  };
  const fallback = options?.method === 'POST'
   ? ['无法确认操作结果，请先刷新状态','The action could not be confirmed. Refresh its status before trying again.']
   : ['无法读取审批状态，请刷新后重试','The approval status could not be loaded. Refresh to try again.'];
  throw Object.assign(new Error(say(...(messages[error?.status] || fallback))), {status:error?.status});
 }
}

async function bindBody(operation, approval, requestKey, extra) {
 const body = {
  session_id: approval.session_id,
  run_id: approval.run_id,
  request_id: approval.request_id,
  request_key: requestKey,
  expected_version: approval.version,
  expected_generation: approval.generation ?? null,
  ...extra,
 };
 const fields = [
  operation, approval.approval_id, body.session_id, body.run_id, body.request_id,
  body.request_key, body.expected_version, body.expected_generation, body.choice ?? null,
 ];
 try {
  const digest = await globalThis.crypto.subtle.digest('SHA-256', new TextEncoder().encode(JSON.stringify(fields)));
  body.body_hash = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('');
 } catch {
  throw new Error(say('无法校验审批请求，请重新打开应用后重试','The approval request could not be verified. Reopen the app and try again.'));
 }
 return body;
}

export function statusText(a) {
 const labels = {pending:'等待点头',authorizing:'正在确认授权，请稍候',authorized:'已授权，等待动作结果',executing:'已授权，执行中',succeeded:a.receipt?.status==='succeeded'?'已完成':'等待动作结果确认',failed:'执行失败',denied:'已拒绝，未执行',expired:'已过期，未执行',cancelled:'已撤回，未执行',unknown:'动作结果待核实，请勿重复执行'};
 const labelsEn={pending:'Approval needed',authorizing:'Confirming authorization',authorized:'Authorized, awaiting the result',executing:'Authorized and running',succeeded:a.receipt?.status==='succeeded'?'Completed':'Awaiting result confirmation',failed:'The action failed',denied:'Denied before execution',expired:'Expired before execution',cancelled:'Withdrawn before execution',unknown:'Outcome unknown. Avoid repeating the action.'};
 const labelsForLanguage=english()?labelsEn:labels;
 let text=Object.hasOwn(labelsForLanguage,a.status)?labelsForLanguage[a.status]:say('状态待核实','Status unknown');
 if(a.status==='authorized' && a.authorization?.status==='submitting') text=say('正在确认授权，请稍候','Confirming authorization');
 if(a.status==='cancelled' && a.revocation_error) text=say('权限已失效，动作未执行','Permission is no longer valid. The action did not run.');
 if(a.undo?.status==='compensated') text+=say('。补偿已完成，原执行记录保留','. Compensation completed and the original record was kept');
 if(a.undo?.status==='corrected') text+=say('。更正已记录，原执行记录保留','. Correction recorded and the original record was kept');
 if(a.undo?.status==='irreversible') text+=say('。无法确认撤回原动作','. Undo of the original action could not be confirmed');
 if(a.undo?.status==='pending') text+=say('。正在补偿','. Compensation in progress');
 if(a.undo?.status==='failed') text+=say('。补偿失败','. Compensation failed');
 if(a.undo?.status==='unknown') text+=say('。补偿结果待核实','. Compensation outcome unknown');
 if(a.undo?.status==='in_progress') text+=say('。动作执行中，需等待结果','. The action is still running. Wait for the result');
 if(Object.hasOwn(runText,a.run_status))text+=say('。','. ')+say(...runText[a.run_status]);
 return text;
}
export function approvalMarkup(a, busy=false) {
 const deadline=a.deadline?new Date(a.deadline*1000).toLocaleString():say('未提供','Not provided');
 const button=(act,value,label,cls='')=>`<button class="${cls}" data-act="${act}" data-id="${esc(a.approval_id)}" data-v="${esc(value)}"${busy?' disabled':''}>${esc(label)}</button>`;
 const undoLabel=['pending','authorized'].includes(a.status)?say('撤销审批','Revoke approval'):say('撤销','Undo');
 return `<span class="k">${esc(a.summary)}</span><p>${say('期限：','Deadline: ')}${esc(deadline)}</p><span role="status">${esc(statusText(a))}</span>`+
 (a.status==='pending'?`<div class="decide">${a.allowed_choices.map(c=>button('decide',c,(english()?choicesEn:choices)[c],c==='deny'?'no':'yes')).join('')}</div>`:'')+
 `<div class="after">${button('undo','',undoLabel)}${button('approval-stop','',say('停止','Stop'))}${button('approval-refresh','',say('刷新状态','Refresh status'))}</div>`+
 (a.receipt?.receipt_id?`<p>${say('已记录动作回执','Action receipt recorded')}</p>`:'');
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
  for(const field of ['approval_id','request_id','session_id','run_id','message_id']) if(typeof a[field]!=='string'||!a[field])throw new Error(say('审批信息不完整，请刷新后重试','This approval is missing information. Refresh to try again.'));
  if(!Number.isFinite(a.deadline)||!Number.isInteger(a.version)||!states.has(a.status)||!Array.isArray(a.allowed_choices)||a.allowed_choices.some(c=>!Object.hasOwn(choices,c)))throw new Error('审批状态格式无效');
  if(a.generation!=null && (!Number.isSafeInteger(a.generation)||a.generation<0))throw new Error(say('无法确认审批权限，请刷新后重试','The approval permissions could not be verified. Refresh to try again.'));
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
 async function refresh(p) {const a=target(p);return ingest(await approvalRequest(ctx,base(a)+query(a)));}
 async function mutate(p,operation,extra={}) {
  const a=target(p),key=a.approval_id;
  if(Object.hasOwn(ctx.auth,'actor')&&ctx.auth.actor!=='user')throw new Error(say('只有已登录的用户可以处理审批','Only a signed-in user can take approval actions.'));
  if(inflight.has(key)){const current=inflight.get(key);if(current.operation!==operation||current.choice!==extra.choice)throw new Error('原审批操作尚在处理中');return current.promise;}
  const retryKey=JSON.stringify([key,a.version,a.generation??null,operation,extra.choice??null]);
  if(!keys.has(retryKey))keys.set(retryKey,globalThis.crypto.randomUUID());
  const work=Promise.resolve().then(async()=>{
   try {
    const body=await bindBody(operation,a,keys.get(retryKey),extra);
    const result=await approvalRequest(ctx,base(a)+'/'+operation,{method:'POST',body});
    return ingest(result);
   } catch(error) {
    if(error.status===409)return refresh({id:a.approval_id});
    if(error.status>=500){try{await refresh({id:a.approval_id});}catch{ /* Keep the operation error visible. */ }}
    throw error;
   }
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
   const html=approvalMarkup(a,inflight.has(a.approval_id));
   if(renderedMarkup.get(card)!==html){renderedMarkup.set(card,html);card.innerHTML=html;}
  }
 }
 async function load(session_id,run_id) {
  if(!permitted(session_id))throw new Error('会话未授权');
  const result=await approvalRequest(ctx,'/api/features/approval/items?session_id='+encodeURIComponent(session_id)+(run_id?'&run_id='+encodeURIComponent(run_id):''));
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
