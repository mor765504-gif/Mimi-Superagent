import {translator, updateCopy} from '../../shared/i18n.js';
import {listHTML, detailHTML} from './view.js';
import { feedItem, prototypeItem, conversationReference, shareText } from '../../shared/feed/content.js';

const t=translator({unavailable:['内容当前不可用','Content unavailable'],back:['返回','Back'],source:['来源内容','Source content'],failed:['来源读取失败；只保留已标注时间的旧缓存。','Could not load sources; only dated cached content is retained.'],auth:['需要可信会话身份','A trusted session identity is required'],receipt:['发送入口尚未返回真实会话消息回执','The send service has not returned a native session message receipt'],sendFailed:['发送失败：','Send failed: ']});
const errorText = error => error === '内容当前不可用' ? t('unavailable') : error === '需要可信会话身份' ? t('auth') : error === '发送入口尚未返回真实会话消息回执' ? t('receipt') : error;
const mounted = new WeakMap();
const base = '/api/features/mimi_feed_source/items';
const route = 'feed-source:';

function state(ctx) {
  const value = mounted.get(ctx);
  if (!value) throw new Error('Feed is not mounted');
  return value;
}
function currentItems(ctx) { return ctx.prototype.get('FEED'); }
function activeDetail(ctx) {
  const sub = ctx.prototype.get('panelSub');
  return typeof sub === 'string' && sub.startsWith(route) ? sub.slice(route.length) : null;
}
function renderOwned(ctx, node, html, copyOnly=false) {
  const s = state(ctx), previous = s.rendered.get(node);
  if (previous?.desired === html && node.innerHTML === previous.actual) return;
  if (copyOnly) { if (!updateCopy(node,html)) return; } else node.innerHTML = html;
  s.rendered.set(node, { desired: html, actual: node.innerHTML });
}
function paint(ctx, copyOnly=false) {
  const s = state(ctx), body = ctx.slots['p-body'];
  if (!body) return;
  const sub = ctx.prototype.get('panelSub'), id = activeDetail(ctx);
  const view = ctx.prototype.get('view');
  const isMimi = ctx.prototype.call('isMimiView');
  if (!id && (!isMimi || sub)) return;
  const items = currentItems(ctx);
  if (id) {
    const item = items.find(f => f.content_id === id);
    const html = item ? detailHTML(item, { pending: s.pending.has(id), error: s.sendError ? t('sendFailed')+errorText(s.sendError) : '' }) : `<p class="ro">${t('unavailable')}</p><button data-act="feed-back">${t('back')}</button>`;
    let detail = body.querySelector('[data-feed-detail]');
    if (!detail) {
      if (copyOnly) return;
      body.innerHTML = '';
      detail = body.ownerDocument.createElement('div');
      detail.dataset.feedDetail = '';
      body.append(detail);
    }
    renderOwned(ctx, detail, html, copyOnly);
    if (ctx.slots['p-title']) ctx.slots['p-title'].textContent = item?.kind || t('source');
    return;
  }
  // Own only the feed region; preserve U03 summary, tasks, goals and mascot.
  let region = body.querySelector('[data-feed-source]');
  if (!region) {
    const old = [...body.querySelectorAll('[data-act="feed"]')];
    const first = old[0];
    const label = first?.previousElementSibling;
    const todayFeedLabel = [...body.querySelectorAll('.today-label')].find(el => /昨夜刷到|Recent content/.test(el.textContent || ''));
    region = body.ownerDocument.createElement('section');
    region.dataset.feedSource = '';
    if (first) {
      body.insertBefore(region, first);
      old.forEach(el => el.remove());
      if (label?.classList.contains('label')) label.remove();
    } else if (todayFeedLabel) {
      const next = todayFeedLabel.nextElementSibling;
      if (next?.classList.contains('empty-line')) next.remove();
      todayFeedLabel.after(region);
    } else {
      body.prepend(region);
    }
  }
  const embeddedInToday = Boolean(body.querySelector('.today-label'));
  const html = listHTML(items, s.sources, s.error ? t('failed') : '', { embeddedInToday });
  renderOwned(ctx, region, html, copyOnly);
  // A lone unavailable-mode navigation button should not claim fresh content.
  s.view = view;
}
async function refresh(ctx) {
  const s = state(ctx), generation = ++s.generation;
  try {
    const result = await ctx.http(base);
    const old = new Map(currentItems(ctx).map(f => [f.content_id, f]));
    const items = result.items.map(raw => prototypeItem(feedItem(raw), old.get(raw.content_id)));
    if (generation !== s.generation || s.disposed) return;
    ctx.prototype.set('FEED', items);
    s.sources = result.sources; s.error = '';
    ctx.emit('feed:items', { items: currentItems(ctx), sources: s.sources });
  } catch (error) {
    if (generation !== s.generation || s.disposed) return;
    // Never retain a fresh label after request/auth/source failure.
    if (error.status === 401 || error.status === 403) ctx.prototype.set('FEED', []);
    else ctx.prototype.set('FEED', currentItems(ctx).map(f => ({ ...f, freshness: 'stale' })));
    s.sources = s.sources.map(source => ({ ...source, status: 'unavailable', freshness: 'stale' }));
    s.error = '来源读取失败；只保留已标注时间的旧缓存。';
  }
  paint(ctx);
}
async function open(payload, ctx) {
  const s = state(ctx), id = payload.id;
  if (!id) { ctx.prototype.set('panelSub', null); ctx.prototype.call('renderPanel'); paint(ctx); ctx.prototype.call('showPanelWide'); return; }
  // Load detail through the actual adapter, never by array index/prototype sample.
  const attempt = ++s.openAttempt, view = ctx.prototype.get('view'), sub = ctx.prototype.get('panelSub');
  const result = await ctx.http(`${base}/${encodeURIComponent(id)}`);
  if (s.disposed || s.openAttempt !== attempt || ctx.prototype.get('view') !== view || ctx.prototype.get('panelSub') !== sub) return;
  const item = feedItem(result.item);
  if (item.content_id !== id) throw new Error('Detail identity mismatch');
  const items = currentItems(ctx), index = items.findIndex(f => f.content_id === id);
  const projected = prototypeItem(item, index < 0 ? {} : items[index]);
  if (index < 0) items.push(projected); else items[index] = projected;
  s.sendError = '';
  // Avoid the prototype's feed: path, which mutates U24 unread state on render.
  ctx.prototype.set('panelSub', route + id);
  ctx.prototype.call('renderPanel'); paint(ctx); ctx.prototype.call('showPanelWide');
  ctx.emit('feed:opened', { content_id: id, item: projected });
  return projected;
}
async function share(payload, ctx) {
  const s = state(ctx), id = payload.id;
  if (s.pending.has(id)) return s.pending.get(id);
  const targetView = ctx.prototype.get('view');
  const item = currentItems(ctx).find(f => f.content_id === id);
  if (!item) throw new Error(t('unavailable'));
  if (!ctx.auth.authenticated || !ctx.auth.principal) throw new Error(t('auth'));
  s.sendError = '';
  const operation = Promise.resolve().then(async () => {
    const reference = conversationReference(item);
    // U01 resolves this captured view to the authoritative session and enforces
    // allowed_sessions. Plain text preserves source identity in native history.
    const receipt = await ctx.dispatch('chat:send', { view: targetView, value: shareText(item),
      attachments: [], quote: reference, references: [reference] });
    if (!receipt?.session_id || !receipt?.message_id) throw new Error('发送入口尚未返回真实会话消息回执');
    ctx.emit('feed:shared', { content_id: id, reference, receipt });
    return receipt;
  }).catch(error => { s.sendError = error.message; throw error; }).finally(() => {
    s.pending.delete(id); if (!s.disposed) paint(ctx);
  });
  s.pending.set(id, operation); paint(ctx);
  return operation;
}

export default {
  id: 'mimi_feed_source',
  async mount(ctx) {
    const s = { sources: [], error: '', sendError: '', pending: new Map(), rendered: new WeakMap(), generation: 0, openAttempt: 0, disposed: false };
    mounted.set(ctx, s);
    // Discard prototype FEED samples even in fixture mode. Only explicit source
    // fixtures injected through the real backend/HTTP adapter may populate it.
    ctx.prototype.set('FEED', []);
    const offs = ['shell:render-panel', 'shell:view', 'shell:ready', 'feed:state'].map(name => ctx.on(name, () => paint(ctx)));
    // Original fixture renderers predate shell events. Observe only the panel;
    // do not replace shared renderers or the actions of another owner.
    const Observer = ctx.root.ownerDocument.defaultView?.MutationObserver;
    const observer = Observer && new Observer(() => { if (!s.disposed) paint(ctx); });
    observer?.observe(ctx.slots['p-body'], { childList: true, subtree: true });
    const doc=ctx.root.ownerDocument, onLanguage=()=>paint(ctx,true);
    doc.addEventListener?.('mimi:language',onLanguage);
    await refresh(ctx);
    return () => { doc.removeEventListener?.('mimi:language',onLanguage); s.disposed = true; s.generation++; observer?.disconnect(); offs.forEach(off => off()); mounted.delete(ctx); };
  },
  actions: {
    feed: open,
    share,
    'feed-refresh': (_payload, ctx) => refresh(ctx),
    'feed-back': (_payload, ctx) => { ctx.prototype.set('panelSub', null); ctx.prototype.call('renderPanel'); paint(ctx); },
  },
};
