import {translator, updateCopy} from '../../shared/i18n.js';
import { SideChats } from '../../shared/chat/sides.js';

const t = translator({"位成员": ["位成员", "members"], "独立会话": ["独立会话", "Separate conversation"], "暂无群聊或侧聊": ["暂无群聊或侧聊", "No groups or side chats"], "正在读取群聊与侧聊…": ["正在读取群聊与侧聊…", "Loading groups and side chats…"], "群聊与侧聊读取不可用": ["群聊与侧聊读取不可用", "Groups and side chats are unavailable"], "重试": ["重试", "Retry"], "成员": ["成员", "Members"], "完成": ["完成", "Done"], "管理": ["管理", "Manage"], "还没有成员": ["还没有成员", "No members yet"], "岗位读取失败：": ["岗位读取失败：", "Could not load seats: "], "群名": ["群名", "Group name"], "侧聊名称": ["侧聊名称", "Side chat name"], "保存": ["保存", "Save"], "分叉": ["分叉", "Fork"], "以当前全部历史分叉": ["以当前全部历史分叉", "Fork the entire current history"], "；源会话 ": ["；源会话 ", "; source session "], "分叉为侧聊": ["分叉为侧聊", "Fork to side chat"], "解散这个群": ["解散这个群", "Dissolve this group"], "删掉这个侧聊": ["删掉这个侧聊", "Delete this side chat"], "重试群操作": ["重试群操作", "Retry group operation"]});
const states = new WeakMap();
const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const state = ctx => { const s=states.get(ctx); if(!s) throw new Error('群功能尚未挂载'); return s; };
const current = ctx => state(ctx).items.find(item => item.resource_id === ctx.prototype.get('view'));
const key = () => globalThis.crypto.randomUUID();
const field = (ctx,id) => ctx.root.ownerDocument.querySelector(id);
function requireItem(ctx, id) {
  const item=state(ctx).items.find(x => x.resource_id === (id || ctx.prototype.get('view')));
  if(!item) throw new Error('没有可操作的群或侧聊，请刷新后重试');
  return item;
}

// Public U01 consumer port. Native IDs are never inferred from UI labels.
export function resolveChatTarget(ctx, view, seat_id, options = {}) {
  const item=state(ctx).items.find(x => x.resource_id === view);
  if(!item) return null;
  if(item.kind==='side') return {session_id:item.session_id, side_id:item.side_id};
  if(options?.allowAutonomous && !seat_id) {
    return {session_id:item.session_id, group_id:item.group_id, seat_id:null, group_expected_version:item.version, autonomous:true};
  }
  if(!seat_id || !item.members.includes(seat_id)) throw new Error('请选择当前群成员');
  return {session_id:item.session_id, group_id:item.group_id, seat_id, group_expected_version:item.version};
}
export function groupItems(ctx) { return state(ctx).items.map(x=>({...x,members:[...x.members]})); }
export function groupCollabState(ctx, groupId) {
  const s = state(ctx);
  return {...(s.collab.get(groupId) || {muted:false,dnd:false,stop_forwarding:false,reply_in_group_only:false,unread_count:0})};
}

function project(ctx) {
  const s=state(ctx);
  const rows=kind=>s.items.filter(x=>x.kind===kind).map(x=>{
    const meta = s.collab.get(x.resource_id) || {};
    return {...x,id:x.resource_id,mine:true,
      unread_count: meta.unread_count ?? x.unread_count ?? 0,
      muted: meta.muted ?? x.muted ?? false,
      dnd: meta.dnd ?? x.dnd ?? false,
      stop_forwarding: meta.stop_forwarding ?? x.stop_forwarding ?? false,
      act:x.kind==='group'?`${x.members.length} ${t('位成员')}`:t('独立会话'),t:''};
  });
  ctx.prototype.set('GROUPS',rows('group'));
  ctx.prototype.set('SIDES',rows('side'));
  ctx.emit('groups:changed',{items:groupItems(ctx),status:s.status});
}
function repaint(ctx) {
  project(ctx);
  ctx.ui.refresh();
  paintPanel(ctx);
}
export async function reloadGroups(ctx) {
  const s=state(ctx), serial=++s.load;
  s.status='loading';project(ctx);paintMapping(ctx);
  let items;try{({items}=await ctx.http('/api/features/groups/items'));}catch(error){if(!s.disposed && serial===s.load){s.status='unavailable';project(ctx);paintMapping(ctx);}throw error;}
  if(s.disposed || serial!==s.load) return;
  if(!Array.isArray(items)){s.status='unavailable';project(ctx);paintMapping(ctx);throw new Error('群服务返回了无效映射');}
  const selected=ctx.prototype.get('view'), wasOwned=s.items.some(x=>x.resource_id===selected);
  s.items=items;s.status='ready';paintMapping(ctx);
  if(wasOwned && !items.some(x=>x.resource_id===selected)) ctx.prototype.call('go','mimi');
  repaint(ctx);
}
function paintMapping(ctx, copyOnly=false){
 const s=state(ctx);if(!s.mappingElement)return;
 const hasRosterEntries=Boolean((ctx.prototype.get('WORKERS')||[]).length)||Boolean(ctx.slots?.list?.querySelector?.('.rs-agent-row, .rs-layer-agents, .rs-chat, [data-worker-id]'));
 s.mappingElement.hidden=s.status==='ready' && (s.items.length>0 || hasRosterEntries);
 const html=s.status==='ready'?t('暂无群聊或侧聊'):s.status==='loading'?t('正在读取群聊与侧聊…'):`${t('群聊与侧聊读取不可用')} <button data-act="groups:refresh">${t('重试')}</button>`;
 if(copyOnly) updateCopy(s.mappingElement,html); else s.mappingElement.innerHTML=html;
}
async function loadSeats(ctx) {
  const s=state(ctx);
  try {
    const result=await ctx.http('/api/features/org_formal/registry');
    if(result.contract_version!=='seats.v1'||!Array.isArray(result.seats)) throw new Error('岗位接口返回无效数据');
    s.seats=result.seats.filter(x=>ctx.auth.allowed_seats?.includes(x.seat_id)); s.seatError=null;
  } catch(error) { s.seatError=error; s.seats=[]; }
}
function paintPanel(ctx, copyOnly = false) {
  const s=state(ctx), item=current(ctx), panel=ctx.slots['p-body'];
  if(!item || !panel || ctx.prototype.get('panelSub')) return;
  const title=ctx.slots['p-title']; if(title) title.textContent=item.name;
  const manage=ctx.prototype.get('manageMembers');
  const names=id=>s.seats.find(x=>x.seat_id===id)?.name || id;
  const known=new Map(s.seats.map(x=>[x.seat_id,x]));
  // Removed/archived seats remain removable, even when no longer offered for addition.
  for(const id of item.members) if(!known.has(id)) known.set(id,{seat_id:id,name:id,status:'unavailable'});
  const members=item.kind==='group' ? `<div class="d-h mrow">${t('成员')}<button data-act="manage-members">${t(manage?'完成':'管理')}</button></div>`+
    (manage?`<div class="members">${[...known.values()].map(seat=>`<button class="mchip ${item.members.includes(seat.seat_id)?'on':''}" data-act="member" data-id="${escape(seat.seat_id)}" aria-pressed="${item.members.includes(seat.seat_id)}">${escape(seat.name)}</button>`).join('')}</div>`:
      `<p class="d-p mline">${escape(item.members.map(names).join('、')||t('还没有成员'))}</p>`)+
    (s.seatError?`<p class="ro" role="status">${t('岗位读取失败：')}${escape(s.seatError.message)}<button data-act="groups:refresh">${t('重试')}</button></p>`:'') : '';
  const html=`<div class="d-h">${t(item.kind==='group'?'群名':'侧聊名称')}</div><div class="field"><input id="groups-name" maxlength="80" value="${escape(s.nameDrafts.get(item.resource_id)??item.name)}" aria-label="${t(item.kind==='group'?'群名':'侧聊名称')}"><button class="mini" data-act="groups:rename" data-id="${escape(item.resource_id)}">${t('保存')}</button></div>`+
    members+(item.kind==='side'?`<div class="d-h">${t('分叉')}</div><p class="d-p">${t('以当前全部历史分叉')}${item.parent_session_id?`${t('；源会话 ')}${escape(item.parent_session_id)}`:''}</p><button class="mini" data-act="fork-side" data-id="${escape(item.resource_id)}">${t('分叉为侧聊')}</button>`:'')+
    `<button class="dropbtn" data-act="${item.kind==='group'?'drop-group':'drop-side'}" data-id="${escape(item.resource_id)}">${t(item.kind==='group'?'解散这个群':'删掉这个侧聊')}</button>`;
  if (copyOnly) updateCopy(panel, html); else panel.innerHTML=html;
}
async function selectHistory(ctx,id) {
  const s=state(ctx), item=s.items.find(x=>x.resource_id===id);
  if(!item) return;
  const serial=++s.historyLoad;
  // Clearing only this resource's stale projection prevents an old successful
  // history from masking a failed reload. Hermes remains the message authority.
  ctx.emit('groups:session-selected',{view:id,session_id:item.session_id,group_id:item.group_id,side_id:item.side_id});
  try {
    const result=await s.sides.messages(item);
    if(s.disposed || serial!==s.historyLoad) return;
    s.histories.set(id,result);
    ctx.emit('groups:history',{view:id,...result});
    // U01's actual consumer emits chat:projection synchronously. Once present,
    // leave its message/run/UI state and DOM ownership intact.
    if(!s.chatViews.has(id)) {
      const thread=ctx.prototype.get('THREADS');
      thread[id]=result.data.map(m=>({...m,mid:m.id,message_id:m.id,session_id:result.session_id,
        me:m.role==='user',who:'mimi',text:typeof m.content==='string'?m.content:JSON.stringify(m.content??'')}));
      if(ctx.prototype.get('view')===id) ctx.prototype.get('original:renderThread')();
    }
  } catch(error) {
    s.histories.delete(id);
    if(ctx.prototype.get('view')===id && ctx.slots.thread) ctx.slots.thread.innerHTML=`<p class="ro" role="alert">历史读取失败：${escape(error.message)}<button data-act="groups:refresh">${t('重试')}</button></p>`;
    ctx.ui.toast(error.message);
  }
}
async function open(ctx,item) {
  // Pre-seed an empty own projection so fixture go() cannot invent sample history.
  ctx.prototype.get('THREADS')[item.resource_id] ||= [];
  const s=state(ctx);
  if(!s.items.some(x=>x.resource_id===item.resource_id))throw new Error('会话已发生变化，请刷新后重试');
  s.opening=true;
  try { ctx.prototype.call('go',item.resource_id); } finally { s.opening=false; }
  paintPanel(ctx);
  await selectHistory(ctx,item.resource_id);
}
function paintRetries(ctx, copyOnly=false) {
  const s=state(ctx);
  s.retryElement.hidden=s.retries.size===0;
  const html=[...s.retries.entries()].map(([id,retry])=>`${escape(retry.error.message)} <button class="mini" data-act="groups:retry" data-id="${escape(id)}">${t('重试群操作')}</button>`).join('<br>');
  if(copyOnly) updateCopy(s.retryElement,html); else s.retryElement.innerHTML=html;
}
async function mutate(ctx, operation, run, requestInfo) {
  const s=state(ctx);
  if(s.pending) throw new Error('上一项群操作仍在处理');
  s.pending=true;
  try {
    const result=await run();
    if(requestInfo){s.retries.delete(requestInfo.request_key);s.requests.delete(requestInfo.signature);}
    paintRetries(ctx);await reloadGroups(ctx);return result;
  } catch(error) {
    if(requestInfo)s.retries.set(requestInfo.request_key,{operation,run,requestInfo,error});
    paintRetries(ctx);
    // Preserve each failed operation independently; a successful unrelated
    // operation must not discard a pending native cleanup/reconciliation retry.
    try { await reloadGroups(ctx); } catch(readError) { ctx.ui.toast(`重新读取失败：${readError.message}`); }
    ctx.emit('groups:error',{operation,error});throw error;
  } finally { s.pending=false; }
}

function request(ctx, op, body) {
  const s=state(ctx), signature=JSON.stringify([op,body]);
  if(!s.requests.has(signature)) s.requests.set(signature,key());
  return {signature,request_key:s.requests.get(signature)};
}
async function create(ctx,payload,kind) {
  const name=(payload.name??payload.value??field(ctx,'#mf-name')?.value??'').trim() || (kind==='group'?'新群聊':'新侧聊');
  const body=kind==='group'?{name,members:payload.members??[]}:{name};
  const r=request(ctx,`create:${kind}`,body);
  const result=await mutate(ctx,'create',()=>kind==='group'?
    ctx.http('/api/features/groups/items',{method:'POST',body:{...body,request_key:r.request_key}}):state(ctx).sides.create(name,r),r);
  state(ctx).requests.delete(r.signature);
  ctx.prototype.call('closeMenu');
  ctx.prototype.set('manageMembers',kind==='group');
  await open(ctx,result.item);
  if(kind==='group') ctx.prototype.call('openPanel');
  return result;
}
async function remove(ctx,payload) {
  const item=requireItem(ctx,payload.id), body={expected_version:item.version};
  const r=request(ctx,`delete:${item.resource_id}`,body);
  await mutate(ctx,'delete',()=>state(ctx).sides.delete(item,r),r);
  state(ctx).requests.delete(r.signature);
  delete ctx.prototype.get('THREADS')[item.resource_id];
  state(ctx).histories.delete(item.resource_id);
  if(ctx.prototype.get('view')===item.resource_id) ctx.prototype.call('go','mimi');
}
async function rename(ctx,payload) {
  const s=state(ctx), item=requireItem(ctx,payload.id);
  const name=(payload.name??payload.value??field(ctx,'#groups-name')?.value??'').trim();
  s.nameDrafts.set(item.resource_id,name);
  const r=request(ctx,`rename:${item.resource_id}`,{name,expected_version:item.version});
  const result=await mutate(ctx,'rename',()=>s.sides.rename(item,name,r),r);
  s.requests.delete(r.signature); s.nameDrafts.delete(item.resource_id); paintPanel(ctx); return result;
}
export default {
  id:'groups',
  async mount(ctx) {
    const s={status:'loading',items:[],seats:[],seatError:null,requests:new Map(),retries:new Map(),nameDrafts:new Map(),histories:new Map(),chatViews:new Set(),collab:new Map(),
      load:0,historyLoad:0,pending:false,disposed:false,sides:new SideChats(ctx.http)};
    s.retryElement=ctx.root.ownerDocument.createElement('div');
    s.retryElement.className='ro';s.retryElement.setAttribute('role','status');s.retryElement.hidden=true;
    (ctx.slots.list?.parentElement || ctx.root).append(s.retryElement);
    states.set(ctx,s);
    s.mappingElement=ctx.root.ownerDocument.createElement('div');s.mappingElement.className='ro';s.mappingElement.setAttribute('role','status');(ctx.slots.list?.parentElement || ctx.root).append(s.mappingElement);
    project(ctx);paintMapping(ctx);ctx.ui.refresh();
    // Keep owner actions installed even if a backend is unavailable on first mount.
    const off=[ctx.on('chat:projection',({view})=>s.chatViews.add(view)),ctx.on('shell:render-panel',()=>paintPanel(ctx)),ctx.on('shell:render-list',()=>paintMapping(ctx)),ctx.on('shell:view',({id})=>{paintPanel(ctx);if(!s.opening)void selectHistory(ctx,id);}),
      ctx.on('shell:render-thread',({view})=>{const history=s.histories.get(view);if(history&&!s.chatViews.has(view))ctx.prototype.get('original:renderThread')();})];
    const onInput=event=>{if(event.target.id==='groups-name'){const item=current(ctx);if(item)s.nameDrafts.set(item.resource_id,event.target.value);}};
    ctx.root.addEventListener('input',onInput);
    const doc=ctx.root.ownerDocument, onLanguage=()=>{ paintMapping(ctx,true); paintRetries(ctx,true); paintPanel(ctx,true); };
    doc.addEventListener?.('mimi:language',onLanguage);
    try { await loadSeats(ctx); await reloadGroups(ctx); }
    catch(error) { ctx.ui.toast(error.message); ctx.emit('groups:error',{operation:'mount',error}); }
    return ()=>{doc.removeEventListener?.('mimi:language',onLanguage);s.disposed=true;++s.load;++s.historyLoad;off.forEach(fn=>fn());ctx.root.removeEventListener('input',onInput);s.retryElement.remove();s.mappingElement.remove();states.delete(ctx);};
  },
  actions:{
    'create-group':(p,ctx)=>create(ctx,p,'group'),
    'create-side':(p,ctx)=>create(ctx,p,'side'),
    'drop-group':(p,ctx)=>remove(ctx,p),
    'drop-side':(p,ctx)=>remove(ctx,p),
    'groups:rename':(p,ctx)=>rename(ctx,p),
    'rename-group':(p,ctx)=>rename(ctx,p),
    'rename-side':(p,ctx)=>rename(ctx,p),
    'manage-members':(_,ctx)=>{ctx.prototype.set('manageMembers',!ctx.prototype.get('manageMembers'));paintPanel(ctx);},
    'member':async(p,ctx)=>{
      const item=requireItem(ctx), seat=p.seat_id??p.id;
      if(item.kind!=='group')throw new Error('当前会话不是群');
      const members=item.members.includes(seat)?item.members.filter(x=>x!==seat):[...item.members,seat];
      const body={members,expected_version:item.version},r=request(ctx,`members:${item.resource_id}`,body);
      const result=await mutate(ctx,'members',()=>ctx.http(`/api/features/groups/items/${encodeURIComponent(item.resource_id)}`,
        {method:'PATCH',body:{...body,request_key:r.request_key}}),r);
      state(ctx).requests.delete(r.signature);return result;
    },
    'fork-side':async(p,ctx)=>{
      const source=p.session_id || requireItem(ctx,p.id).session_id;
      const name=p.name??`${requireItem(ctx,p.id).name} 分叉`;
      const r=request(ctx,'fork',{source,name});
      const result=await mutate(ctx,'fork',()=>state(ctx).sides.fork(source,name,r),r);
      state(ctx).requests.delete(r.signature);await open(ctx,result.item);return result;
    },
    'groups:retry':async(p,ctx)=>{const retries=state(ctx).retries;const retry=p.id?retries.get(p.id):[...retries.values()].at(-1);if(!retry)throw new Error('没有待重试的操作');const result=await mutate(ctx,retry.operation,retry.run,retry.requestInfo);if(result?.item?.state==='active')await open(ctx,result.item);return result;},
    'groups:refresh':async(_,ctx)=>{await loadSeats(ctx);await reloadGroups(ctx);const item=current(ctx);if(item)await selectHistory(ctx,item.resource_id);},
    'groups:set-flags':async(p={},ctx)=>{
      const s=state(ctx), item=requireItem(ctx, p.group_id || p.id);
      const body={};
      for(const k of ['muted','dnd','stop_forwarding','reply_in_group_only','hop_budget']){
        if(p[k]!==undefined) body[k]=p[k];
      }
      const res=await ctx.http(`/api/features/groups/items/${encodeURIComponent(item.resource_id)}/flags`,{method:'PATCH',body});
      const prev=s.collab.get(item.resource_id)||{};
      const next={...prev,...body,...(res?.group||{})};
      s.collab.set(item.resource_id,next);
      project(ctx);
      ctx.emit('groups:flags-changed',{group_id:item.resource_id,flags:next});
      return res;
    },
    'groups:discuss':async(p={},ctx)=>{
      const s=state(ctx), item=requireItem(ctx, p.group_id || p.id);
      const body={text:p.text||p.message||'',...(p.sender_seat?{sender_seat:p.sender_seat}:{}),...(p.mentions?{mentions:p.mentions}:{}),...(p.reply_to?{reply_to:p.reply_to}:{}),...(p.attachments?{attachments:p.attachments}:{}),...(p.idempotency_key?{idempotency_key:p.idempotency_key}:{}),...(p.kind?{kind:p.kind}:{}),...(p.takeover_window_id?{takeover_window_id:p.takeover_window_id}:{})};
      const res=await ctx.http(`/api/features/groups/items/${encodeURIComponent(item.resource_id)}/discuss`,{method:'POST',body});
      ctx.emit('groups:discussion-result',{group_id:item.resource_id,...res});
      return res;
    },
    'groups:handoff':async(p={},ctx)=>{
      const res=await ctx.http('/api/features/groups/handoffs',{method:'POST',body:p});
      ctx.emit('groups:handoff-sent',res);
      return res;
    },
    'groups:inbox':async(p={},ctx)=>{
      const s=state(ctx), item=p.group_id||p.id ? requireItem(ctx, p.group_id||p.id) : current(ctx);
      const params=new URLSearchParams();
      if(p.session_id) params.set('session_id', p.session_id);
      else if(item?.session_id) params.set('session_id', item.session_id);
      if(item?.resource_id) params.set('group_id', item.resource_id);
      const res=await ctx.http(`/api/features/groups/handoffs?${params.toString()}`);
      if(item){
        const prev=s.collab.get(item.resource_id)||{};
        s.collab.set(item.resource_id,{...prev,unread_count:res.unread_count??0});
        project(ctx);
      }
      ctx.emit('groups:handoff-inbox',{group_id:item?.resource_id||null,...res});
      return res;
    },
    'groups:jump-source':async(p={},ctx)=>{
      const jump=p.source_jump||p;
      const s=state(ctx);
      const targetGroup=jump.source_group_id ? s.items.find(x=>x.resource_id===jump.source_group_id || x.group_id===jump.source_group_id) : null;
      if(targetGroup) await open(ctx, targetGroup);
      ctx.emit('collab:jump-source',{
        source_group_id: jump.source_group_id||null,
        source_session_id: jump.source_session_id||null,
        source_window_id: jump.source_window_id||null,
        source_message_id: jump.source_message_id||null,
      });
      return {jumped:true,source_jump:jump};
    },
  },
};
