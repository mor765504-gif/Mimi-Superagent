import {translator} from '../../shared/i18n.js';
const t=translator({waiting:['已读与评价状态未知，正在等待 Core 回读','Read and rating status unknown; waiting for Core'],count:['当前内容集合 · ','Current content · '],unread:[' 条未读',' unread'],read:['标为已读','Mark as read'],failed:['Feed 状态操作失败，可重试：','Feed state operation failed; retry: '],invalid:['Core Feed 状态回执无效','Invalid Core feed state receipt'],unconfirmed:['Core 未确认状态写入','Core did not confirm the state update'],invalidRating:['无效的 Feed 评价','Invalid feed rating']});
const errorText = value => value==='Core Feed 状态回执无效' ? t('invalid') : value==='Core 未确认状态写入' ? t('unconfirmed') : value==='无效的 Feed 评价' ? t('invalidRating') : value;
const mounted = new WeakMap();
const base = '/api/features/mimi_feed_state';
const items = ctx => ctx.prototype.get('FEED') || [];
const idsNow = ctx => [...new Set(items(ctx).map(f => f.content_id).filter(Boolean))];
const state = ctx => { const s = mounted.get(ctx); if (!s) throw new Error('Feed state is not mounted'); return s; };

function paint(ctx) {
  const s = state(ctx), body = ctx.slots['p-body'];
  if (!body) return;
  const sub = ctx.prototype.get('panelSub');
  const active = ctx.prototype.call('isMimiView') && (!sub || String(sub).startsWith('feed-source:'));
  if (!active) { s.region?.remove(); return; }
  // U06 owns p-body.innerHTML. Keep this feature's status outside that subtree
  // so its MutationObserver and U06's renderer cannot invalidate each other.
  if (!s.region) {
    s.region = body.ownerDocument.createElement('div'); s.region.dataset.feedState = '';
  }
  if (!s.region.isConnected) body.after(s.region);
  let note = s.region.querySelector('[data-feed-state-status]');
  if (!note) {
    note = body.ownerDocument.createElement('p');
    note.dataset.feedStateStatus = ''; note.className = 'd-meta'; note.setAttribute('role', 'status'); s.region.append(note);
  }
  const ids = idsNow(ctx), known = ids.every(id => s.states.has(id));
  const text = s.error ? t('failed')+errorText(s.error) : (!known ? t('waiting') : `${t('count')}${ids.filter(id => !s.states.get(id).read_at).length}${t('unread')}`);
  if (note.textContent !== text) note.textContent = text;
  for (const button of body.querySelectorAll('[data-act="rate"]')) {
    const rating = s.states.get(button.dataset.id)?.rating;
    const pressed = String(rating === button.dataset.v);
    if (button.getAttribute('aria-pressed') !== pressed) button.setAttribute('aria-pressed', pressed);
  }
  const detailId = String(sub || '').startsWith('feed-source:') ? String(sub).slice(12) : null;
  let retry = s.region.querySelector('[data-feed-state-read]');
  if (detailId && !s.states.get(detailId)?.read_at) {
    if (!retry) {
      retry = body.ownerDocument.createElement('button'); retry.dataset.feedStateRead = ''; retry.dataset.act = 'mark-read'; s.region.append(retry);
    }
    retry.dataset.id = detailId; if (retry.textContent !== t('read')) retry.textContent = t('read');
  } else retry?.remove();
}
function project(ctx) {
  const s = state(ctx), ids = idsNow(ctx);
  for (const item of items(ctx)) {
    const value = s.states.get(item.content_id);
    item.unread = value ? value.read_at === null : undefined;
    item.rate = value?.rating ?? null;
  }
  const known = ids.every(id => s.states.has(id));
  ctx.emit('feed:state', { content_ids: ids, states: ids.flatMap(id => s.states.has(id) ? [s.states.get(id)] : []),
    unread_count: known ? ids.filter(id => !s.states.get(id).read_at).length : null,
    known, scope: 'explicit_content_ids' });
  paint(ctx);
}
function accept(ctx, result, ids) {
  if (!result || !Array.isArray(result.states) || result.states.length !== ids.length ||
      new Set(result.states.map(v => v.content_id)).size !== ids.length ||
      result.states.some(v => !ids.includes(v.content_id) || !Number.isInteger(v.version) || v.version < 0 ||
        ![null, 'up', 'down'].includes(v.rating) || !(v.read_at === null || typeof v.read_at === 'string'))) {
    throw new Error('Core Feed 状态回执无效');
  }
  const s = state(ctx);
  for (const value of result.states) {
    if ((s.states.get(value.content_id)?.version ?? -1) <= value.version) s.states.set(value.content_id, value);
  }
  s.error = ''; project(ctx);
}
async function hydrate(ctx, ids = idsNow(ctx)) {
  const s = state(ctx);
  if (!ids.length) { project(ctx); return; }
  const result = await ctx.http(base + '/get', { method: 'POST', body: { content_ids: ids } });
  if (!s.disposed) accept(ctx, result, ids);
}
function failed(ctx, error) {
  const s = mounted.get(ctx); if (!s || s.disposed) return;
  s.error = error.message; paint(ctx); ctx.ui.toast(t('failed')+errorText(s.error));
}
function enqueue(ctx, operation) {
  const s = state(ctx);
  const next = s.tail.catch(() => {}).then(() => { if (!s.disposed) return operation(); });
  s.tail = next; return next.catch(error => { failed(ctx, error); throw error; });
}
async function write(ctx, path, body, ids) {
  const s = state(ctx), signature = JSON.stringify({ path, body });
  const pending = s.retry?.signature === signature ? s.retry : {
    signature, key: globalThis.crypto.randomUUID() };
  s.retry = pending;
  try {
    const result = await ctx.http(base + path, { method: 'POST', body: { ...body, request_key: pending.key } });
    if (result?.applied !== true) throw new Error(result?.reason || 'Core 未确认状态写入');
    if (!s.disposed) accept(ctx, result, ids); s.retry = null; return result;
  } catch (error) {
    if (error.status === 409 && !s.disposed) {
      s.retry = null;
      await hydrate(ctx, ids);
    }
    throw error;
  }
}
function markRead(payload, ctx) {
  // Capture before the first await/queue: new arrivals are never added later.
  const ids = payload.content_ids ? [...payload.content_ids] : payload.id ? [payload.id] : idsNow(ctx);
  return enqueue(ctx, async () => {
    const s = state(ctx);
    if (ids.some(id => !s.states.has(id))) await hydrate(ctx, ids);
    const expected_versions = Object.fromEntries(ids.map(id => [id, s.states.get(id).version]));
    return write(ctx, '/read', { content_ids: ids, expected_versions }, ids);
  });
}
function rate(payload, ctx) {
  const id = payload.id, choice = Object.hasOwn(payload, 'value') ? payload.value : payload.dataset?.v ?? payload.args?.[1];
  if (!['up', 'down', null].includes(choice)) return Promise.reject(new Error(t('invalidRating')));
  return enqueue(ctx, async () => {
    const s = state(ctx);
    if (!s.states.has(id)) await hydrate(ctx, [id]);
    const current = s.states.get(id);
    const rating = current.rating === choice ? null : choice;
    return write(ctx, '/rating', { content_id: id, rating, expected_version: current.version }, [id]);
  });
}
export default {
  id: 'mimi_feed_state',
  async mount(ctx) {
    const s = { states: new Map(), tail: Promise.resolve(), error: '', retry: null, disposed: false };
    mounted.set(ctx, s);
    const refresh = () => enqueue(ctx, () => hydrate(ctx)).catch(() => {});
    const offs = [ctx.on('feed:items', () => { project(ctx); return refresh(); }),
      ctx.on('feed:opened', detail => markRead({ id: detail.content_id }, ctx).catch(() => {})),
      ctx.on('shell:render-panel', () => paint(ctx)), ctx.on('shell:view', refresh)];
    const window = ctx.root.ownerDocument.defaultView;
    window?.addEventListener('focus', refresh);
    const Observer = window?.MutationObserver;
    const observer = Observer && new Observer(() => { if (!s.disposed) paint(ctx); });
    if (ctx.slots['p-body']) observer?.observe(ctx.slots['p-body'], { childList: true, subtree: true });
    const doc=ctx.root.ownerDocument, onLanguage=()=>paint(ctx);
    doc.addEventListener?.('mimi:language',onLanguage);
    project(ctx); await refresh();
    return () => { doc.removeEventListener?.('mimi:language',onLanguage); s.disposed = true; offs.forEach(off => off()); window?.removeEventListener('focus', refresh); observer?.disconnect(); s.region?.remove(); mounted.delete(ctx); };
  },
  actions: { 'mark-read': markRead, rate, 'feed-state-refresh': (_payload, ctx) => enqueue(ctx, () => hydrate(ctx)) },
};
