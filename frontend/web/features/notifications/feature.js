import {language, updateCopy} from '../../shared/i18n.js';
const say=(zh,en)=>language()==='en'?en:zh;
const states = new WeakMap();
const base = '/api/features/notifications';
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const state = ctx => { const s = states.get(ctx); if (!s) throw new Error(say('通知未挂载','Notifications are not mounted')); return s; };

export function statusText(item) {
  const labels = { local_available: 'local_available · 已在工作区可读', queued: 'queued · 排队中', failed: 'failed · 失败', rejected: 'rejected · 被拒绝',
    delivery_unknown: 'delivery_unknown · 投递结果未知', sent: 'sent · 未确认送达', deduplicated: 'deduplicated · 重复请求已合并' };
  // The adapter alone validates the ACK/alias chain. Never infer it from status.
  const enLabels={local_available:'Available in workspace',queued:'Queued',failed:'Failed',rejected:'Rejected',delivery_unknown:'Delivery outcome unknown',sent:'Sent; delivery not confirmed',deduplicated:'Duplicate request merged'};
  return ['sent', 'deduplicated'].includes(item.status) && item.delivered === true && typeof item.remote_receipt_id === 'string' && item.remote_receipt_id.trim()
    ? say(`${item.status} · 已送达`,`${item.status} · Delivered`) : (say(labels[item.status],enLabels[item.status] ? `${item.status} · ${enLabels[item.status]}` : undefined) || say('投递状态未知','Delivery status unknown'));
}
function timeText(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? String(value ?? '') : new Intl.DateTimeFormat(say('zh-CN','en'), {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
  }).format(date);
}
export function centerHTML(s) {
  return `<button data-act="notifications-refresh">${say('刷新回执','Refresh receipts')}</button>` +
    (s.error ? `<p class="err" role="alert">${esc(s.errorContext === 'channels' ? say('通道读取失败：','Could not load channels: ') : s.errorContext === 'send' ? say('通知操作未确认：','Notification operation unconfirmed: ') : say('通知读取失败：','Could not load notifications: '))}${esc(s.error)}</p>` : '') +
    (s.compose ? `<div class="d-h">${say('发送通知','Send notification')}</div><p class="d-meta">${esc(s.compose.reference.content_id || s.compose.reference.message_id)}</p>` +
      `<label for="notification-channel">${say('接收通道','Channel')}</label><select id="notification-channel">${s.channels.map(c => `<option value="${esc(c.channel_id)}"${s.channel===c.channel_id?' selected':''}>${esc(c.label)}</option>`).join('')}</select>` +
      `<div class="t-foot"><button data-act="notification-cancel">${say('取消','Cancel')}</button><button class="primary" data-act="notification-send" ${s.pending ? 'disabled' : ''}>${s.pending ? say('发送中…','Sending…') : say('发送通知','Send notification')}</button></div>` +
      (s.channelsLoading ? `<p class="ro">${say('正在读取通道…','Loading channels…')}</p>` : !s.channels.length && s.errorContext!=='channels' ? `<p class="ro">${say('当前没有已授权的通知通道。','No authorized notification channels.')}</p>` : '') : '') +
    (s.items.length ? s.items.map(item => `<div class="opt" data-notification-id="${esc(item.notification_id)}"><span class="t"><b>${esc(item.title)}</b>` +
      `<span>${esc(statusText(item))}</span><small title="${esc(item.created_at)}">${esc(timeText(item.created_at))} · ${item.read_at ? say('已读 ','Read ') + esc(timeText(item.read_at)) : say('未读','Unread')}</small></span>` +
      `<button class="mini" data-act="notification-read" data-id="${esc(item.notification_id)}">${item.read_at ? say('查看','View') : say('标为已读','Mark read')}</button></div>`).join('') : `<p class="ro">${say('没有通知。','No notifications.')}</p>`);
}
function referenceFrom(payload) {
  if (payload.reference) return { ...payload.reference };
  if (payload.dataset?.reference) return JSON.parse(payload.dataset.reference);
  throw new Error(say('缺少真实消息或内容引用','A native message or content reference is required'));
}
function button(ref) {
  return `<button class="mini" data-act="notification-compose" data-reference="${esc(JSON.stringify(ref))}">${say('通知','Notify')}</button>`;
}
function renderRegion(ctx, parent, key, html, prepend = false, copyOnly = false) {
  if (!parent) return;
  let region = parent.querySelector(`:scope > [data-notifications-region="${key}"]`);
  if (!region) {
    region = parent.ownerDocument.createElement('section');
    region.dataset.notificationsRegion = key;
    if (prepend) parent.prepend(region); else parent.append(region);
  }
  const s = state(ctx), previous = s.rendered.get(region);
  if (previous?.desired === html && region.innerHTML === previous.actual) return;
  if(copyOnly) { if(!updateCopy(region,html)) return; } else region.innerHTML = html;
  s.rendered.set(region, {desired: html, actual: region.innerHTML});
}
function paint(ctx, copyOnly=false) {
  const s = state(ctx);
  if (s.disposed) return;
  const panel = ctx.slots['p-body'];
  const ownPanel = ctx.prototype.get('panelSub') === 'notifications';
  if (panel && ownPanel) {
    const html = centerHTML(s), previous = s.rendered.get(panel);
    if (previous?.desired !== html || previous.actual !== panel.innerHTML) {
      if(!copyOnly || updateCopy(panel,html)){if(!copyOnly)panel.innerHTML=html; s.rendered.set(panel, {desired: html, actual: panel.innerHTML});}
    }
    if (ctx.slots['p-title']) ctx.slots['p-title'].textContent = say('通知中心','Notifications');
  } else if (panel) {
    const view = ctx.prototype.get('view');
    const sub = ctx.prototype.get('panelSub');
    if (view === 'mimi' && !sub) {
      renderRegion(ctx, panel, 'entry', `<button data-act="notifications-open">${say('通知中心','Notifications')} · ${s.items.filter(i => !i.read_at).length} ${say('未读','unread')}</button>`, true, copyOnly);
    } else {
      panel.querySelector(':scope > [data-notifications-region="entry"]')?.remove();
    }
    const contentId = typeof sub === 'string' && sub.startsWith('feed-source:') ? sub.slice('feed-source:'.length) : null;
    if (contentId) {
      const items = s.items.filter(i => i.reference.content_id === contentId);
      renderRegion(ctx, panel, 'feed', button({content_id: contentId}) + items.map(i => `<p class="d-meta">${esc(statusText(i))}</p>`).join(''), false, copyOnly);
    } else panel.querySelector('[data-notifications-region="feed"]')?.remove();
  }
  // U01 assigns canonical identity only to these outer native message nodes.
  // U13/U14 descendants repeat that identity on controls, not message containers.
  const thread = ctx.slots.thread;
  if (!thread) return;
  const messages = ctx.prototype.get('THREADS')[ctx.prototype.get('view')] || [];
  for (const node of thread.querySelectorAll(':scope > .mine[data-session-id][data-message-id], :scope > .grp > .bub[data-session-id][data-message-id]')) {
    const {sessionId: session, messageId: message} = node.dataset;
    const m = messages.find(m => m.session_id === session && String(m.message_id ?? m.id) === message);
    const content=m?.content;
    const shareable=typeof content==='string' && content.trim().length>0;
    const existing=node.querySelector('[data-notifications-region="message"]');
    if (!m || m.native_identity!=='verified' || m.message_id==null || String(m.message_id)!==message || !shareable || !ctx.auth.allowed_sessions?.includes(session)) {existing?.remove();continue;}
    let actions=node.querySelector(':scope > .macts');
    if(!actions){actions=node.ownerDocument.createElement('span');actions.className='macts';actions.dataset.notificationActions='';node.append(actions);}
    node.classList.add('notification-action-owner');
    const items = s.items.filter(i => i.reference.session_id === session && i.reference.message_id === message);
    const label=say('通知','Notify'), statuses=items.map(statusText).join(' · '), ref={session_id:session,message_id:message};
    const html=`<button type="button" data-act="notification-compose" data-reference="${esc(JSON.stringify(ref))}" aria-label="${esc(statuses ? label+' · '+statuses : label)}" title="${esc(statuses ? label+' · '+statuses : label)}">${esc(label)}</button>`;
    renderRegion(ctx, actions, 'message', html, false, copyOnly);
  }
}
async function refresh(ctx) {
  const s = state(ctx), generation = ++s.generation;
  try {
    const result = await ctx.http(base + '/items');
    if (s.disposed || generation !== s.generation) return;
    s.items = result.items; s.error = ''; s.errorContext=null;
    ctx.emit('notifications:items', { items: s.items });
  } catch (error) {
    if (s.disposed || generation !== s.generation) return;
    // Old delivery/read facts must not survive an auth/refresh failure as current.
    s.items = []; s.error = error.message; s.errorContext='refresh';
  }
  paint(ctx);
}
function open(_payload, ctx) {
  ctx.prototype.set('panelSub', 'notifications');
  ctx.prototype.call('renderPanel');
  ctx.prototype.call('showPanelWide');
  paint(ctx);
}
async function compose(payload, ctx) {
  const s = state(ctx), ref = referenceFrom(payload);
  if (!ctx.auth.authenticated || !ctx.auth.principal) throw new Error(say('需要可信宿主身份','A trusted host identity is required'));
  s.compose = {reference: ref}; s.channels = []; s.channel=null; s.error = ''; s.errorContext=null; s.channelsLoading=true;
  open(payload, ctx);
  try {
    const response = await ctx.http(base + '/channels');
    if (s.disposed || s.compose?.reference !== ref) return;
    s.channels = response.channels; s.channel=s.channels[0]?.channel_id ?? null;
  } catch (error) { if(!s.disposed && s.compose?.reference===ref) {s.error = error.message;s.errorContext='channels';} }
  finally {if(!s.disposed && s.compose?.reference===ref) s.channelsLoading=false;}
  paint(ctx);
}
async function requestKey(ctx, ref, channel) {
  const bytes = new TextEncoder().encode(JSON.stringify([ctx.auth.principal, ctx.auth.profile, ref, channel, 'notify']));
  const digest = await globalThis.crypto.subtle.digest('SHA-256', bytes);
  return 'notification:' + Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, '0')).join('');
}
async function send(payload, ctx) {
  const s = state(ctx);
  if (s.pending) return s.pending;
  if (!s.compose) throw new Error(say('先选择真实消息或内容','Select a native message or content first'));
  const composition = s.compose, ref = { ...composition.reference };
  const channel = payload.channel_id || ctx.slots['p-body']?.querySelector('#notification-channel')?.value;
  if (!s.channels.some(c => c.channel_id === channel)) throw new Error(say('选择已授权的通知通道','Select an authorized notification channel'));
  s.channel=channel;
  s.pending = Promise.resolve().then(async () => {
    const dedupe_key = payload.dedupe_key || await requestKey(ctx, ref, channel);
    const response = await ctx.http(base + '/send', {method: 'POST', body: {
      reference: ref, channel_id: channel, dedupe_key, action: 'notify',
    }});
    ctx.emit('notifications:receipt', response);
    if (s.compose === composition) s.compose = null;
    await refresh(ctx);
    return response;
  }).catch(error => { s.error = error.message; s.errorContext='send'; throw error; }).finally(() => {
    s.pending = null; if (!s.disposed) paint(ctx);
  });
  paint(ctx);
  return s.pending;
}
async function markRead(payload, ctx) {
  const s = state(ctx);
  const result = await ctx.http(`${base}/items/${encodeURIComponent(payload.id)}/read`, {method: 'POST', body: {}});
  s.items = s.items.map(item => item.notification_id === result.item.notification_id ? result.item : item);
  ctx.emit('notifications:read', result);
  paint(ctx);
  return result;
}
export default {
  id: 'notifications',
  async mount(ctx) {
    const style=ctx.root.ownerDocument.createElement?.('style');
    if(style){style.textContent=`.notification-action-owner{position:relative}.notification-action-owner>.macts{position:absolute;right:10px;bottom:-15px;display:flex;gap:2px;padding:3px;border-radius:999px;background:var(--sheet);box-shadow:0 0 0 1px var(--line),0 4px 12px rgba(20,24,34,.08);opacity:0;pointer-events:none;z-index:1}.notification-action-owner:hover>.macts,.notification-action-owner:focus-within>.macts{opacity:1;pointer-events:auto}.notification-action-owner>.macts button{width:28px;height:28px;border-radius:50%;display:flex;align-items:center;justify-content:center;color:var(--ink-3)}.notification-action-owner>.macts .ico{width:16px;height:16px}.notification-action-owner>.macts [data-act="notification-compose"]{width:auto;min-width:28px;padding:0 6px;font-size:12px}@media (hover:none){.bub.mb.notification-action-owner>.macts,.notification-action-owner>.macts{position:static;opacity:1;pointer-events:auto;transform:none;width:max-content;max-width:100%;margin:6px 0 -4px auto;padding:0;background:transparent;box-shadow:none}.bub.mb.notification-action-owner>.macts button,.notification-action-owner>.macts button{width:36px;height:36px}.bub.mb.notification-action-owner>.macts [data-act="notification-compose"],.notification-action-owner>.macts [data-act="notification-compose"]{width:auto;min-width:36px}}`;ctx.root.ownerDocument.head?.append(style);}
    const s = {items: [], channels: [], compose: null, pending: null, channel:null, error: '', errorContext:null, channelsLoading:false, generation: 0, rendered: new WeakMap(), disposed: false};
    states.set(ctx, s);
    const off = ['shell:render-panel', 'shell:render-thread', 'shell:view', 'shell:ready', 'feed:opened'].map(name => ctx.on(name, () => paint(ctx)));
    const Observer = ctx.root.ownerDocument.defaultView?.MutationObserver;
    const observer = Observer && new Observer(() => paint(ctx));
    if (ctx.slots['p-body']) observer?.observe(ctx.slots['p-body'], {childList: true, subtree: true});
    if (ctx.slots.thread) observer?.observe(ctx.slots.thread, {childList: true, subtree: true});
    const timer = setInterval(() => {
      if (!s.disposed && ctx.prototype.get('panelSub') === 'notifications') void refresh(ctx);
    }, 15000);
    const onChange=event=>{if(event.target?.id==='notification-channel')s.channel=event.target.value;};
    ctx.root.addEventListener?.('change',onChange);
    const doc=ctx.root.ownerDocument;const languageChanged=()=>paint(ctx,true);doc.addEventListener?.('mimi:language',languageChanged);
    await refresh(ctx);
    return () => { style?.remove?.();ctx.root.removeEventListener?.('change',onChange);doc.removeEventListener?.('mimi:language',languageChanged);s.disposed = true; ++s.generation; clearInterval(timer); observer?.disconnect(); off.forEach(fn => fn()); states.delete(ctx); };
  },
  actions: {
    'notifications-open': open,
    'notifications-refresh': (_payload, ctx) => refresh(ctx),
    'notification-compose': compose,
    'notification-send': send,
    'notification-read': markRead,
    'notification-cancel': (_payload, ctx) => { state(ctx).compose = null; paint(ctx); },
  },
};
