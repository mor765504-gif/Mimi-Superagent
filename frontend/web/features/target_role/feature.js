import {conversationTarget} from './conversations.js';
import {ChatSender} from '../../shared/chat/send.js';
import {CHAT_BASE, chatError} from '../../shared/chat/session.js';
import {createFeedbackTurnQueue} from '../../shared/chat/feedback-context.js';
import {createDrafts} from './drafts.js';
import {createMaterialPresentation} from './material-presentation.js';
const mounted = new WeakMap();
export function pendingFeedbackForSession(ctx, sessionId) {
  return mounted.get(ctx)?.feedbackQueue?.pendingFor(sessionId) || [];
}
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const english = () => globalThis.document?.documentElement?.lang?.startsWith('en');
const words = (zh, en) => english() ? en : zh;
const labelsEn = {idle:'Session connected',submitting:'Submitting',running:'Running',completed:'Completed',failed:'Failed',cancelled:'Cancelled',unknown:'Outcome unknown; read back',rejected:'Not dispatched'};
const statusLabel = status => (english() ? labelsEn : labels)[status] || status;
const labels = {idle:'会话已连接',submitting:'正在提交',running:'运行中',completed:'已完成',failed:'失败',cancelled:'已取消',unknown:'结果未知，请回读',rejected:'未派出'};
const state = ctx => mounted.get(ctx);
const getView = ctx => ctx.prototype.get('view');
const input = ctx => ctx.slots.input || ctx.prototype.get('input');
function activeSession(ctx){
 const s=state(ctx),binding=s.bindings.get(getView(ctx));
 if(!binding)throw chatError('SESSION_REQUIRED',words('请先选择真实会话','Select a session first'));
 return s.sender.get(binding.session_id).session_id;
}
function activateDraft(ctx,view){
 const s=state(ctx),b=s.bindings.get(view);if(!b)return;
 const sid=s.sender.get(b.session_id).session_id;
 const row=s.draftStore.activate(sid);input(ctx).value=row.text;s.composerSession=sid;
 ctx.emit('chat:session',{view,session_id:sid});
}
function composerTarget(ctx,view){
 const s=state(ctx),b=s.bindings.get(view),selection=s.selected.get(view);
 const sid=selection?.seat_id || b?.seat_id,seat=s.targets.find(x=>x.seat_id===sid),el=input(ctx);
 if(sid){el.dataset.seatId=sid;el.placeholder=words(`发送给 ${seat?.name || sid} (${sid})`, `Message ${seat?.name || sid} (${sid})`);}
 else{delete el.dataset.seatId;el.placeholder=words('发消息','Message');}
}
function emptyComposer(ctx){
 const s=state(ctx),view=getView(ctx);if(!s || s.bindings.has(view) || view!=='mimi')return;
 const thread=ctx.slots.thread;if(!thread || thread.parentElement?.querySelector(':scope > [data-chat-toolbar]'))return;
 const toolbar=thread.ownerDocument.createElement('div');toolbar.className='stamp';toolbar.dataset.chatToolbar='';
 toolbar.innerHTML=`<span role="status">${words('请创建或选择会话','Create or select a session')}</span> <button data-act="chat:sessions">${words('会话','Sessions')}</button> <button data-act="chat:new">${words('新会话','New session')}</button>`;thread.parentElement.insertBefore(toolbar,thread);
}
// History may contain assistant tool-call rows with null content and separate
// tool result rows. Only use the actual call ID within this session.
export function displayableMessage(m) {
  const content=m.ui?.record?.text ?? m.content;
  const blocks=m.ui?.record?.blocks;
  return Boolean((typeof content==='string' ? content.trim() : content!=null && JSON.stringify(content)!=='[]') || (Array.isArray(blocks) && blocks.length) || (Array.isArray(m.tool_calls) && m.tool_calls.length));
}
export function toolActivityParts(message,rows) {
  const calls=Array.isArray(message.tool_calls)?message.tool_calls:[];
  const index=rows.findIndex(r=>r.presentation_key===message.presentation_key && r.session_id===message.session_id);
  const following=index<0?[]:rows.slice(index+1);
  const nextMessage=following.findIndex(r=>r.role==='assistant' || r.role==='user');
  const results=nextMessage<0?following:following.slice(0,nextMessage);
  return calls.map(call=>{const result=results.find(r=>r.role==='tool' && r.session_id===message.session_id && call.id!=null && r.tool_call_id===call.id);return {name:call.function?.name || call.name || '',args:call.function?.arguments ?? call.arguments,result:result?.content,call,record:result};});
}
function toolActivity(node,message,rows) {
  const calls=Array.isArray(message.tool_calls)?message.tool_calls:[];
  let detail=node.querySelector('[data-chat-tool-activity]');
  if(!calls.length){detail?.remove();return;}
  const parts=toolActivityParts(message,rows);
  const signature=JSON.stringify([english(),parts]);
  if(detail?.dataset.signature===signature)return;
  const opened=detail?.open || false;if(!detail){detail=node.ownerDocument.createElement('details');detail.dataset.chatToolActivity='';node.append(detail);}
  detail.dataset.signature=signature;detail.replaceChildren();detail.open=opened;
  const summary=node.ownerDocument.createElement('summary');summary.textContent=words('工具活动','Tool activity');detail.append(summary);
  for(const part of parts){
    const title=node.ownerDocument.createElement('b');title.textContent=part.name || words('工具调用','Tool call');detail.append(title);
    for(const [label,value] of [[words('输入','Input'),part.args],[words('返回','Output'),part.result]]){
      if(value==null || value==='')continue;
      const pre=node.ownerDocument.createElement('pre');pre.textContent=label+': '+(typeof value==='string'?value:JSON.stringify(value));detail.append(pre);
    }
    const raw=node.ownerDocument.createElement('details'), rawTitle=node.ownerDocument.createElement('summary'), pre=node.ownerDocument.createElement('pre');
    rawTitle.textContent=words('原始工具记录','Raw tool records');pre.textContent=JSON.stringify({call:part.call,...(part.record?{result:part.record}:{})},null,2);raw.append(rawTitle,pre);detail.append(raw);
  }
}
function project(ctx, session, redraw = false) {
  const s = state(ctx); if (!s || s.disposed) return;
  const threads = ctx.prototype.get('THREADS');
  for(const m of session.messages)if(m.target?.seat_id)ensureBot(ctx,{...m.target,name:s.targets.find(t=>t.seat_id===m.target.seat_id)?.name || m.target.seat_id});
  for (const [view, binding] of s.bindings) {
    if (s.sender.get(binding.session_id) !== session) continue;
    const previous = threads[view] || [];
    const allProjected = session.messages.filter(m => ['user','assistant'].includes(m.role)).map(m => {
      const old = previous.find(p => p.presentation_key === m.presentation_key);
      return {...old, ...m, id:m.presentation_key || m.local_key, t:'', me:m.role === 'user', text:old?.ui?.record?.text ?? '',
        who:m.target?.seat_id || binding.seat_id || 'mimi'};
    });
    const projected=allProjected.filter(displayableMessage);
    threads[view] = projected;
    if (getView(ctx) !== view) continue;
    const thread = ctx.slots.thread;
    const scroll=ctx.genuiFlags?.incremental_rendering?ctx.prototype.get('threadScroll'):null;
    scroll?.select(JSON.stringify([view,session.origin_session_id]));
    scroll?.beforeChange();
    const signature = projected.map(m => `${m.role}:${m.presentation_key || m.local_key}:${Boolean((typeof m.content==='string' && m.content.trim()) || m.ui?.record)}`).join('|');
    if (redraw || thread?.dataset.chatSignature !== signature) {
      if(ctx.genuiFlags?.incremental_rendering&&typeof ctx.prototype.get('reconcileThreadMessages')==='function')ctx.prototype.call('reconcileThreadMessages',projected);
      else if(s.shellHook && !s.drawing){s.drawing=true;try{ctx.prototype.call('renderThread');}finally{s.drawing=false;}}
      else ctx.prototype.call('original:renderThread');
      if (thread) thread.dataset.chatSignature = signature;
      // The original main-chat greeting contains a fixed sample date.
      const hero = thread?.querySelector('.hero');
      if (hero) { const title=hero.querySelector('b'),sub=hero.querySelector('span'); if(title)title.textContent=words('秘秘','Mimi');if(sub)sub.textContent=''; }
    }
    // Empty workspace uses real navigation actions; no prompt is sent automatically.
    const hero=thread?.querySelector('.hero');
    if(hero && !projected.length){
      const en=english();hero.classList.add('workspace-welcome');
      const mascot=typeof ctx.prototype?.get==='function' ? ctx.prototype.call('dango','idle',96,88) : '';
      hero.innerHTML=`${mascot}<b>${en?'What would you like to work on?':'今天想推进什么？'}</b><span>${en?'Start with a message. Connect tools on demand and track progress in one place.':'从一条消息开始；按需启用工具与服务，在同一会话里跟进进展与结果。'}</span><div class="welcome-actions"><button type="button" data-workspace-focus>${en?'Write a message':'写消息'}</button><button type="button" data-open-capabilities>${en?'Capabilities':'能力中心'}</button><button type="button" data-act="chat:sessions">${en?'Sessions':'切换会话'}</button></div>`;
    }
    const nodes = [...(thread?.querySelectorAll('.mine,.grp .bub') || [])];
    const materialPresentations=[];
    projected.forEach((m,i) => {
      const node=nodes[i];if(!node)return;
      node.dataset.sessionId=session.session_id;if(m.message_id!=null)node.dataset.messageId=m.message_id;else delete node.dataset.messageId;
      node.dataset.presentationKey=m.presentation_key;node.dataset.nativeIdentity=m.native_identity;
      if(m.run_id)node.dataset.runId=m.run_id;
      // U09's quote action consumes a canonical selector; the row/menu UI key stays stable.
      node.querySelectorAll('[data-act="m-quote"]').forEach(button=>{button.dataset.id=String(m.message_id ?? m.presentation_key);});
      node.dataset.chatStatus=m.status || session.status;
      // U13 owns its markup, but native tool activity remains U01's responsibility.
      if(m.ui?.record){
        node.querySelector(':scope > [data-chat-text]')?.remove();
        toolActivity(node,m,session.messages);
        if(m.role==='assistant' && !(typeof m.content==='string' && m.content.trim()) && !(m.ui.record.blocks?.length))node.querySelector('.macts')?.remove();
        return;
      }
      let text=node.querySelector('[data-chat-text]');
      if(!text){text=node.ownerDocument.createElement('span');text.dataset.chatText='';node.prepend(text);}
      const native=session.messages.find(x=>x.presentation_key===m.presentation_key);
      const content=m.ui?.record?.text ?? native.content;
      const displayText=content==null?'':typeof content==='string'?content:JSON.stringify(content);
      // Even an equal textContent assignment replaces the selected Text child.
      if(text.textContent!==displayText)text.textContent=displayText;
      toolActivity(node,m,session.messages);
      if(m.role==='assistant' && !text.textContent.trim() && !m.ui?.record)node.querySelector('.macts')?.remove();
      materialPresentations.push({node,text,message:m,content,session_id:session.session_id,current:()=>{
        const binding=s.bindings.get(view),current=session.messages.find(x=>x.presentation_key===m.presentation_key);
        return !s.disposed&&getView(ctx)===view&&binding&&s.sender.get(binding.session_id)===session&&
          session.session_id===m.session_id&&current?.session_id===m.session_id&&current?.native_identity===m.native_identity&&
          current?.message_id===m.message_id&&current?.content===content&&!current?.ui?.record;
      }});
    });
    let toolbar = thread?.parentElement?.querySelector(':scope > [data-chat-toolbar]');
    if (!toolbar && thread) { toolbar=thread.ownerDocument.createElement('div');toolbar.className='stamp';toolbar.dataset.chatToolbar='';thread.parentElement.insertBefore(toolbar,thread); }
    if(toolbar?.dataset) toolbar.dataset.status=session.status || 'idle';
    const queuedCount = s.feedbackQueue?.pendingFor(session.session_id)?.length || 0;
    const showRunDetail = session.status && session.status !== 'idle' && session.status !== 'completed';
    if(toolbar) toolbar.innerHTML=`<span role="status">${esc(statusLabel(session.status))}${session.error?' · '+esc(session.error):''}${session.target?' · '+esc(session.target.seat_id):''}${showRunDetail && session.run_id?' · '+esc(session.run_id):''}</span>${queuedCount?` <span class="feedback-queued-pill" data-feedback-queued>${words(`待随下轮附带 ${queuedCount} 条反馈`,`${queuedCount} feedback queued`)}</span>`:''} <button data-act="chat:recover">${words('回读','Refresh')}</button> <button data-act="chat:sessions">${words('会话','Sessions')}</button> <button data-act="chat:new">${words('新会话','New session')}</button>`;
    const subtitle=ctx.slots.ident?.querySelector('small');if(subtitle)subtitle.textContent=`${statusLabel(session.status)} · ${session.session_id}`;
    ctx.emit('chat:projection',{view,session_id:session.session_id,messages:allProjected,status:session.status});
    for(const presentation of materialPresentations)s.presentMaterials(presentation);
    scroll?.changed();
  }
}
function ensureBot(ctx,target){
  const bots=ctx.prototype.get('BOTS');let b=bots.find(x=>x.id===target.seat_id);
  const fields={id:target.seat_id,seat_id:target.seat_id,name:target.name || target.seat_id,kind:'seat',st:'rest',model:target.model_id || '',ico:b?.ico || 'research',act:'',t:'',face:'idle'};
  if(b)Object.assign(b,fields);else bots.push(fields);
}
function persistence(ctx,s){
  const storage=ctx.root.ownerDocument?.defaultView?.sessionStorage;
  const key='ui26-chat:'+JSON.stringify([ctx.auth.principal,ctx.auth.profile]);
  return {
    save(){ if(!storage)return;const rows=[...new Set(s.sender.sessions.values())].filter(x=>x.pending).map(x=>({session_id:x.origin_session_id,run_id:x.run_id,status:x.status,target:x.target}));storage.setItem(key,JSON.stringify(rows)); },
    restore(){if(!storage)return;let rows;try{rows=JSON.parse(storage.getItem(key)||'[]');}catch{return;}for(const r of rows){if(typeof r.session_id!=='string')continue;const x=s.sender.get(r.session_id);x.run_id=r.run_id;x.status='unknown';x.pending=true;x.target=r.target;}}
  };
}
async function refreshTargets(ctx){const s=state(ctx);const result=await ctx.http(`${CHAT_BASE}/targets`);s.targets=result.seats;s.version=result.version;s.targets.forEach(t=>ensureBot(ctx,t));return result;}
function selectionCurrent(s,generation){return !s.disposed && s.selectionGeneration===generation;}
function explicitSelection(ctx){const s=state(ctx);s.initialPending=false;return ++s.selectionGeneration;}
function publishView(ctx,view,generation){
 const s=state(ctx);if(!selectionCurrent(s,generation))return false;
 s.publishingSelection=generation;
 try{ctx.prototype.call('go',view);}finally{s.publishingSelection=null;}
 return selectionCurrent(s,generation);
}
async function bind(ctx,view,session_id,seat_id=null,generation=state(ctx).selectionGeneration){
 const s=state(ctx);
 const x=await s.sender.history(session_id);if(!selectionCurrent(s,generation))return null;if(x.pending){await s.sender.recover(session_id);if(!selectionCurrent(s,generation))return null;}
 if(view===getView(ctx)&&s.composerSession)s.draftStore.sync(s.composerSession,input(ctx).value);
 s.bindings.set(view,{session_id:x.session_id,seat_id});
 if(view===getView(ctx))activateDraft(ctx,view);
 project(ctx,x,true);return x;
}
async function selectConversation(ctx,sid,generation=explicitSelection(ctx)){
 const s=state(ctx);
 let target;
 try{target=conversationTarget(sid,[...s.groups.values()],s.mappingStatus,s.sessionList);}
 catch(error){if(error.code!=='CONVERSATION_MAPPING_REQUIRED')throw error;await ctx.dispatch('groups:refresh');if(!selectionCurrent(s,generation))return null;target=conversationTarget(sid,[...s.groups.values()],s.mappingStatus,s.sessionList);}
 if(!selectionCurrent(s,generation))return null;
 const x=await bind(ctx,target.view,sid,null,generation);if(!x || !publishView(ctx,target.view,generation))return null;project(ctx,x,true);return x;
}
async function restoreSelection(ctx){
 const s=state(ctx);if(!s.initialPending)return;
 if(s.restoreFlight)return s.restoreFlight;
 const sid=s.initialSid;
 if(!sid){s.initialPending=false;emptyComposer(ctx);return;}
 const generation=++s.selectionGeneration;
 const flight=(async()=>{
  try{await selectConversation(ctx,sid,generation);if(selectionCurrent(s,generation))s.initialPending=false;}
  catch(error){if(selectionCurrent(s,generation)){ctx.ui.toast(error.message);emptyComposer(ctx);}}
 })();
 s.restoreFlight=flight;
 try{return await flight;}finally{if(s.restoreFlight===flight)s.restoreFlight=null;}
}
async function openSeat(payload,ctx){
 const s=state(ctx),generation=explicitSelection(ctx);
 if(s.profileMode && ['mimi','a3'].includes(payload.seat_id || payload.id)){publishView(ctx,payload.seat_id || payload.id,generation);return;}
 await refreshTargets(ctx);if(!selectionCurrent(s,generation))return;const t=s.targets.find(x=>x.seat_id===(payload.seat_id || payload.id));
 if(!t)throw chatError('SEAT_NOT_FOUND',words('岗位已不存在或未获授权','This seat is unavailable or not authorized'));
 if(!t.available)throw chatError('SEAT_UNAVAILABLE',t.reason || words('岗位尚不可派发','This seat is not available'));
 const active=s.bindings.get(getView(ctx)) || s.bindings.get('mimi');
 const sid=t.session_id || active?.session_id;if(!sid)throw chatError('SESSION_REQUIRED',words('请先创建或选择会话','Create or select a session first'));
 const x=await bind(ctx,t.seat_id,sid,t.seat_id,generation);if(!x || !selectionCurrent(s,generation))return;
 s.selected.set(t.seat_id,{seat_id:t.seat_id,expected_version:s.version});
 if(publishView(ctx,t.seat_id,generation))project(ctx,x,true);
}
export default {
 id:'target_role',
 async mount(ctx){
  if(!ctx.fixture){ctx.prototype.set('GROUPS',[]);ctx.prototype.set('SIDES',[]);ctx.prototype.call('renderList');}
  const style=ctx.root.ownerDocument?.createElement?.('style');
  if(style){style.textContent=`[data-chat-tool-activity]{font-size:13px;white-space:normal;max-width:100%;color:var(--ink-2)}[data-chat-tool-activity] summary{cursor:pointer;font-weight:600}[data-chat-tool-activity] pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:220px;overflow:auto;font:inherit;margin:4px 0 8px}`;ctx.root.ownerDocument.head?.append(style);}
  const s={targets:[],version:null,bindings:new Map(),selected:new Map(),groups:new Map(),mappingStatus:'loading',sessionList:[],initialPending:true,selectionGeneration:0,publishingSelection:null,restoreFlight:null,outgoing:new Map(),feedbackQueue:createFeedbackTurnQueue(),disposed:false};mounted.set(ctx,s);
  s.presentMaterials=createMaterialPresentation(ctx);
  s.draftStore=createDrafts(ctx.root.ownerDocument?.defaultView?.sessionStorage,ctx.auth);
  s.sender=new ChatSender({http:ctx.http,emit:(name,event)=>{
   ctx.emit(name,event);const session=s.sender.get(event.origin_session_id || event.session_id);
   if(name==='chat:accepted'){
    // Clear only the unchanged composer for the captured view/session.
    const captured=s.outgoing.get(session);const current=s.bindings.get(getView(ctx));
    if(captured?.feedbackToken)s.feedbackQueue.commitAccepted(captured.feedbackToken);
    if(captured && s.composerSession===captured.session_id)s.draftStore.sync(captured.session_id,input(ctx).value);
    const cleared=captured && s.draftStore.accepted(captured.session_id,captured.draft_id,captured.revision,event.text);
    if(cleared && captured?.view===getView(ctx) && current && s.sender.get(current.session_id)===session && input(ctx).value===event.text){input(ctx).value='';ctx.prototype.call('grow');}
   }
   if(name==='chat:event'&&event.name==='assistant.delta'&&ctx.genuiFlags?.incremental_rendering){
    const p=event.payload||{};
    if(ctx.prototype.call('patchMessage',p.presentation_key||p.local_key,{native_delta:true,session_id:p.session_id}))return;
   }
   project(ctx,session);s.persistence.save();
  }});
  s.persistence=persistence(ctx,s);s.persistence.restore();
  const safely=fn=>Promise.resolve().then(fn).catch(e=>{ctx.ui.toast(e.message);ctx.emit('chat:error',{error:e});});
  const edited=()=>{if(s.composerSession)s.draftStore.sync(s.composerSession,input(ctx).value);};
  input(ctx).addEventListener('input',edited);
  const off=[ctx.on('shell:before-render-thread',detail=>{s.shellHook=true;const b=s.bindings.get(detail.view);if(!b){ctx.slots.thread?.parentElement?.querySelector(':scope > [data-chat-toolbar]')?.remove();return;}detail.handled=true;const previous=s.drawing;s.drawing=true;try{project(ctx,s.sender.get(b.session_id),true);}finally{s.drawing=previous;}}),
   ctx.on('shell:render-thread',({view,handled})=>{const b=s.bindings.get(view);if(b && !handled)project(ctx,s.sender.get(b.session_id),true);else if(!b)emptyComposer(ctx);}),
   ctx.on('shell:view',({id})=>{if(s.publishingSelection===null)explicitSelection(ctx);edited();s.composerSession=null;input(ctx).value='';composerTarget(ctx,id);const b=s.bindings.get(id);if(b){activateDraft(ctx,id);project(ctx,s.sender.get(b.session_id),true);}}),
   ctx.on('org:seat-open',p=>void safely(()=>openSeat(p,ctx))),
   ctx.on('chat:bind',p=>{const generation=explicitSelection(ctx);void safely(()=>bind(ctx,p.view,p.session_id,p.seat_id,generation));}),
   ctx.on('groups:changed',({items,status='ready'})=>{s.mappingStatus=status;if(status!=='ready')return;s.groups=new Map(items.map(x=>[x.resource_id,x]));for(const item of items)s.bindings.set(item.resource_id,{session_id:item.session_id});if(s.booted && s.initialPending)void safely(()=>restoreSelection(ctx));}),
   ctx.on('groups:session-selected',p=>{if(p.view===getView(ctx))edited();s.bindings.set(p.view,{session_id:p.session_id});if(p.view===getView(ctx))activateDraft(ctx,p.view);}),
   ctx.on('groups:history',p=>{const x=s.sender.get(s.bindings.get(p.view)?.session_id || p.session_id);x.restore(p);ctx.emit('chat:history',{...p,messages:x.messages});project(ctx,x,true);}),
   ctx.on('chat:refresh',p=>void safely(async()=>{const x=await s.sender.recover(p.session_id);project(ctx,x);})),
   ctx.on('org:registry-unavailable',()=>{s.targets=[];}),
   ctx.on('chat_feedback:receipt',r=>{if(s.feedbackQueue.recordRatingReceipt(r)){const b=s.bindings.get(getView(ctx));if(b)project(ctx,s.sender.get(b.session_id));}}),
   ctx.on('chat:feedback-note',p=>{if(s.feedbackQueue.recordNote(p||{})){const b=s.bindings.get(getView(ctx));if(b)project(ctx,s.sender.get(b.session_id));}}),
   ctx.on('auth:stale',()=>s.feedbackQueue.clear()),
   ctx.on('auth:retired',()=>s.feedbackQueue.clear()),
   ctx.on('shell:ready',()=>{s.booted=true;const view=getView(ctx),b=s.bindings.get(view);if(b)ctx.emit('chat:session',{view,session_id:s.sender.get(b.session_id).session_id});})];
  try{
   s.profileMode=ctx.hostFeatures?.includes('mimi_profiles')===true;
   const list=await s.sender.api.list();s.sessionList=list.data || [];s.initialSid=s.sessionList.find(row=>row.id===s.draftStore.active())?.id || s.sessionList[0]?.id;
   // U01 installs consumers first; ordered U02 bootstrap supplies mapping before replay.
   if(s.profileMode)s.initialPending=false;
   emptyComposer(ctx);
  }catch(error){ctx.ui.toast(error.message);emptyComposer(ctx);}
  try{await refreshTargets(ctx);const b=s.bindings.get(getView(ctx));if(b)project(ctx,s.sender.get(b.session_id),true);}catch(error){ctx.ui.toast(error.message);}
  const focusComposer=e=>{if(e.target.closest?.('[data-workspace-focus]')) input(ctx).focus();};
  ctx.root.addEventListener?.('click',focusComposer);
  const onLanguage=()=>{const b=s.bindings.get(getView(ctx));if(b)project(ctx,s.sender.get(b.session_id));else {ctx.slots.thread?.parentElement?.querySelector(':scope > [data-chat-toolbar]')?.remove();emptyComposer(ctx);} composerTarget(ctx,getView(ctx));};
  ctx.root.ownerDocument?.addEventListener?.('mimi:language',onLanguage);
  return()=>{style?.remove?.();ctx.root.removeEventListener?.('click',focusComposer);ctx.root.ownerDocument?.removeEventListener?.('mimi:language',onLanguage);edited();input(ctx).removeEventListener('input',edited);s.disposed=true;ctx.slots.thread?.parentElement?.querySelector(':scope > [data-chat-toolbar]')?.remove();off.forEach(fn=>fn());mounted.delete(ctx);};
 },
 actions:{
  'chat:draft-capture':(_,ctx)=>{
   const s=state(ctx),sid=activeSession(ctx);
   if(s.composerSession!==sid)throw chatError('DRAFT_BINDING_CHANGED',words('会话已变化，请重新选择','The session changed. Select it again'));
   return s.draftStore.capture(sid,input(ctx).value);
  },
  'chat:draft-insert':(p,ctx)=>{
   const s=state(ctx);let sid;try{sid=activeSession(ctx);}catch{return {inserted:false};}
   if(s.composerSession!==sid)return {inserted:false};
   const result=s.draftStore.insert(p,sid,input(ctx).value);
   if(result.inserted){input(ctx).value=result.text;ctx.prototype.call('grow');}
   return {inserted:result.inserted};
  },
  'mention-menu':async(p,ctx)=>{
   const s=state(ctx);if(s.menuOwner===p.element && ctx.root.ownerDocument.querySelector('#menu')?.classList.contains('open')){ctx.prototype.call('closeMenu');return;}await refreshTargets(ctx);s.menuOwner=p.element;
   const group=s.groups.get(getView(ctx));
   const content=`<h6>${words('@ 谁','Mention a seat')}</h6>`+s.targets.filter(t=>group?.kind!=='group'||group.members.includes(t.seat_id)).map(t=>`<button role="menuitem" data-act="mention" data-id="${esc(t.seat_id)}"><span class="mk">${ctx.prototype.call('seatMark',{id:t.seat_id,name:t.name,ico:'research'},18)}</span>${esc(t.name)}<small>${esc(t.seat_id)} · ${esc(t.available?t.model_id:t.reason)}</small></button>`).join('')+`<button role="menuitem" data-act="chat:clear-target">${words('由秘秘回复','Reply with Mimi')}</button><button role="menuitem" data-act="mic">${words('语音输入','Voice input')}</button><button role="menuitem" data-act="pick-img">${words('发图片','Add image')}</button><button role="menuitem" data-act="pick-file">${words('上传文件','Add file')}</button><button role="menuitem" data-act="quote">${words('引用','Quote')}</button>`;
   ctx.prototype.call('openMenu',p.element,content);
  },
  'mention':async(p,ctx)=>{
   const s=state(ctx);const t=s.targets.find(x=>x.seat_id===p.id);if(!t)throw chatError('SEAT_NOT_FOUND',words('岗位已变更，请重新选择','The seat changed. Select it again'));
   s.selected.set(getView(ctx),{seat_id:t.seat_id,expected_version:s.version});ctx.prototype.call('closeMenu');
   composerTarget(ctx,getView(ctx));input(ctx).focus();
   if(!t.available)ctx.ui.toast(t.reason || '岗位不可用，发送前将再次核验');
  },
  'chat:clear-target':(_,ctx)=>{state(ctx).selected.delete(getView(ctx));composerTarget(ctx,getView(ctx));ctx.prototype.call('closeMenu');},
  'chat:open-seat':openSeat,
  'chat:send':async(p,ctx)=>{
   const s=state(ctx),view=p.view || getView(ctx),b=s.bindings.get(view);
   if(!b)throw chatError('SESSION_REQUIRED',words('请先选择或创建真实会话','Create or select a session first'));
   const selected=s.selected.get(view) || (b.seat_id?{seat_id:b.seat_id,expected_version:s.version}:{});
   const x=s.sender.get(b.session_id);
   const draft=s.draftStore.capture(x.session_id,p.value);
   if(x.pending)throw chatError('SESSION_BUSY',words('该会话仍在运行或提交结果未知，请回读','This session is running or its result is unknown. Refresh before retrying'));
   const group=s.groups.get(view);
   if(group?.kind==='group' && !group.members.includes(selected.seat_id))throw chatError('GROUP_TARGET_REQUIRED',words('请选择当前群成员','Select a current group member'));
   // Local echo is added only on the native run.started acceptance event; no fake receipt.
   let material=null;
   try{material=await ctx.dispatch('attachments:prepare-send',{session_id:b.session_id});}
   catch(error){if(error.code!=='FEATURE_UNAVAILABLE')throw error;}
   const quotes=[p.quote,...(material?.quotes||[]).map(q=>q.text)].filter(Boolean).join('\n');
   const feedbackCapture=s.feedbackQueue.captureForNextTurn(x.session_id,quotes);
   s.outgoing.set(x,{view,text:p.value,feedbackToken:feedbackCapture.token,...draft});
   const done=s.sender.send({session_id:b.session_id,text:p.value,...selected,...(group?.kind==='group'?{group_id:group.group_id,group_expected_version:group.version}:{}),attachments:material?.attachments || p.attachments || [],quote:feedbackCapture.quote});
   project(ctx,x);
   try{
    const result=await done;
    if(material){
      const user=result.messages.find(m=>m.role==='user' && m.run_id===result.run_id && m.native_identity==='verified');
      if(!user)throw chatError('MATERIAL_BINDING_UNKNOWN',words('消息已提交，附件绑定结果待回读，请勿重发','Message submitted. Refresh the attachment result; do not resend'));
      await ctx.dispatch('attachments:commit-send',{token:material.token,message_id:user.message_id});
    }
    return result;
   }catch(error){
    if(material && x.status==='rejected')await ctx.dispatch('attachments:release-send',{token:material.token,rejected:true});
    throw error;
   }finally{s.outgoing.delete(x);project(ctx,x);}
  },
  'chat:recover':async(_,ctx)=>{const s=state(ctx),b=s.bindings.get(getView(ctx));if(!b)throw chatError('SESSION_REQUIRED',words('尚未绑定会话','No session selected'));const x=await s.sender.recover(b.session_id);project(ctx,x);return x;},
  'chat:restore-selection':(_,ctx)=>restoreSelection(ctx),
  'chat:open':async(p,ctx)=>{
   const s=state(ctx),sid=p.session_id || p.id;
   const view=p.view || (s.profileMode && s.sessionList.find(row=>row.id===sid)?.bot_id);
   if(!view)return selectConversation(ctx,sid);
   const generation=p.background?s.selectionGeneration:explicitSelection(ctx);
   const x=await bind(ctx,view,sid,null,generation);if(!x)return null;
   if(!p.background && !publishView(ctx,view,generation))return null;
   project(ctx,x,true);return x;
  },
  'chat:new':async(p,ctx)=>{const s=state(ctx);if(s.profileMode)return ctx.dispatch('profiles:new',p);const generation=explicitSelection(ctx);const r=await s.sender.api.create({});s.sessionList.push({...r.session,conversation_kind:'ordinary'});if(!selectionCurrent(s,generation))return r;const x=await bind(ctx,'mimi',r.session.id,null,generation);if(x && publishView(ctx,'mimi',generation))project(ctx,x,true);return r;},
  'chat:sessions':async(p,ctx)=>{
   const s=state(ctx);if(s.mappingStatus!=='ready'){try{await ctx.dispatch('groups:refresh');}catch(error){ctx.ui.toast(error.message);}}const list=await s.sender.api.list();s.sessionList=list.data || [];
   const el=p.element || ctx.root.querySelector('[data-act="mention-menu"]');
   ctx.prototype.call('openMenu',el,`<h6>${words('会话','Sessions')}</h6>`+s.sessionList.map(x=>`<button role="menuitem" data-act="chat:open" data-id="${esc(x.id)}">${esc([...s.groups.values()].find(item=>item.session_id===x.id)?.name || x.title || x.id)}</button>`).join('')+(s.mappingStatus!=='ready'?`<button data-act="groups:refresh">${words('重试群与侧聊读取','Retry group and side chat history')}</button>`:'')+`<button data-act="chat:new">${words('新会话','New session')}</button>`);
  }
 }
};
