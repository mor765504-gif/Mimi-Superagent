import {translator} from '../../shared/i18n.js';
const t=translator({waiting:['已读与评价状态未知，正在等待 Core 回读','Read and rating status unknown; waiting for Core'],count:['当前内容集合 · ','Current content · '],unread:[' 条未读',' unread'],read:['标为已读','Mark as read'],failed:['Feed 状态操作失败，可重试：','Feed state operation failed; retry: '],invalid:['Core Feed 状态回执无效','Invalid Core feed state receipt'],unconfirmed:['Core 未确认状态写入','Core did not confirm the state update'],invalidRating:['无效的 Feed 评价','Invalid feed rating']});
const errorText = value => value==='Core Feed 状态回执无效' ? t('invalid') : value==='Core 未确认状态写入' ? t('unconfirmed') : value==='无效的 Feed 评价' ? t('invalidRating') : value;
const mounted = new WeakMap();
const base = '/api/features/mimi_feed_state';
const items = ctx => ctx.prototype.get('FEED') || [];
const idsNow = ctx => [...new Set(items(ctx).map(f => f.content_id).filter(Boolean))];
const state = ctx => { const s = mounted.get(ctx); if (!s) throw new Error('Feed state is not mounted'); return s; };

// Storage updates are synchronous compare/readback operations. The newest mount
// owns this namespace, including continuations that resume after an RPC.
const recoveryOwners = new Map();
function recoveryStorage(ctx, prefix, validate, empty) {
  const subject = [ctx.auth?.principal, ctx.auth?.profile ?? null];
  const key = `${prefix}.v2.${JSON.stringify(subject)}`;
  const legacyKey = `${prefix}.${subject[0]}.${ctx.auth?.profile}`;
  const owner = {};
  recoveryOwners.set(key, owner);
  let expected, legacy, legacyExpected, retainedRaw;
  const owns = () => recoveryOwners.get(key) === owner;
  const access = () => {
    if (typeof subject[0] !== 'string' || !subject[0] ||
        !(subject[1] === null || typeof subject[1] === 'string')) throw new Error('Recovery storage identity required');
    if (JSON.stringify([ctx.auth?.principal, ctx.auth?.profile ?? null]) !== JSON.stringify(subject)) {
      throw new Error('Recovery storage identity changed');
    }
    const storage = globalThis.sessionStorage;
    if (!storage || typeof storage.getItem !== 'function' || typeof storage.setItem !== 'function') {
      throw new Error('Recovery storage unavailable');
    }
    return storage;
  };
  const read = () => {
    const storage = access(), raw = storage.getItem(key) ?? null;
    const old = storage.getItem(legacyKey) ?? null;
    let data = empty;
    if (raw !== null) {
      const envelope = JSON.parse(raw);
      if (envelope?.version !== 2 || JSON.stringify(envelope.subject) !== JSON.stringify(subject)) {
        throw new Error('Recovery storage envelope or identity invalid');
      }
      data = envelope.data;
      legacy = envelope.legacy;
      retainedRaw = envelope.retained_raw;
      if (retainedRaw !== undefined && typeof retainedRaw !== 'string') throw new Error('Recovery raw evidence invalid');
      if (old !== null && old !== JSON.stringify(empty) && legacy?.raw !== old) {
        throw new Error('Legacy recovery state requires identity reconciliation');
      }
    } else if (old !== null && old !== JSON.stringify(empty)) {
      // Only a two-component, non-reserved legacy suffix has unique provenance.
      if (!subject.every(v => typeof v === 'string' && v && !v.includes('.') &&
          !['undefined','null'].includes(v))) throw new Error('Ambiguous legacy recovery identity');
      data = JSON.parse(old);
      legacy = {key:legacyKey, raw:old};
    }
    if (legacy) {
      if (legacy.key !== legacyKey || typeof legacy.raw !== 'string' ||
          !subject.every(v => typeof v === 'string' && v && !v.includes('.') &&
            !['undefined','null'].includes(v))) throw new Error('Legacy recovery provenance invalid');
      validate(JSON.parse(legacy.raw));
    }
    const decoded = validate(data);
    if (decoded?.blocked?.size && retainedRaw === undefined) retainedRaw = raw ?? old;
    legacyExpected = old;
    expected = raw;
    return data;
  };
  const save = data => {
    if (!owns()) throw new Error('Recovery storage owner changed');
    validate(data);
    const storage = access();
    const next = JSON.stringify({version:2, subject, data, ...(legacy ? {legacy} : {}), ...(retainedRaw === undefined ? {} : {retained_raw:retainedRaw})});
    if ((storage.getItem(legacyKey) ?? null) !== legacyExpected) throw new Error('Legacy recovery intent changed');
    const current = storage.getItem(key) ?? null;
    if (current !== expected && current !== next) throw new Error('Recovery storage intent changed');
    if (current !== next) storage.setItem(key, next);
    if (storage.getItem(key) !== next) throw new Error('Recovery storage write unconfirmed');
    expected = next;
  };
  const prepareReplay = (data, matchesLegacy) => {
    try { save(data); } catch (error) {
      // A quota failure can defer migration of an already durable command.
      // Completion updates and new commands still require a confirmed save.
      if (error.name !== 'QuotaExceededError' || expected !== null || !legacy ||
          !matchesLegacy(JSON.parse(legacy.raw))) throw error;
      if (!owns()) throw new Error('Recovery storage owner changed');
      const storage = access();
      if ((storage.getItem(key) ?? null) !== null || storage.getItem(legacyKey) !== legacyExpected) {
        throw new Error('Recovery storage intent changed');
      }
    }
  };
  return {read, save, prepareReplay, owns, close:() => { if (owns()) recoveryOwners.delete(key); }};
}
function validateRetry(record) {
  if (record === null) return;
  const invalid = () => { throw new Error('Stored Feed recovery command invalid; original retained'); };
  const ids = record?.ids, body = record?.body, intent = record?.intent;
  if (!Array.isArray(ids) || !ids.every(id => typeof id === 'string' && id) ||
      new Set(ids).size !== ids.length || !body || typeof record.key !== 'string' || !record.key ||
      !intent || intent.path !== record.path) return invalid();
  const version = v => Number.isInteger(v) && v >= 0;
  if (record.path === '/rating') {
    if (ids.length !== 1 || body.content_id !== ids[0] || intent.id !== ids[0] ||
        ![null,'up','down'].includes(intent.choice) || !(body.rating === null || body.rating === intent.choice) ||
        !version(body.expected_version) || Object.keys(body).sort().join() !== 'content_id,expected_version,rating') return invalid();
  } else if (record.path === '/read') {
    const selection = intent.selection;
    if (JSON.stringify(body.content_ids) !== JSON.stringify(ids) || !body.expected_versions ||
        JSON.stringify(Object.keys(body.expected_versions).sort()) !== JSON.stringify([...ids].sort()) ||
        !Object.values(body.expected_versions).every(version) ||
        Object.keys(body).sort().join() !== 'content_ids,expected_versions' ||
        !(selection === 'all' || (selection?.id === ids[0] && ids.length === 1) ||
          JSON.stringify(selection?.ids) === JSON.stringify(ids))) return invalid();
  } else return invalid();
}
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
  s.region.hidden = !s.error && ids.length === 0 && !sub;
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
  s.error = s.loaded ? '' : s.error; project(ctx);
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
async function write(ctx, path, body, ids, intent) {
  const s = state(ctx);
  s.loadRetry();
  if (s.retry && JSON.stringify(s.retry.intent) !== JSON.stringify(intent)) {
    throw new Error('Feed state update unresolved; retry the original action');
  }
  const pending = s.retry || {path, body, ids, intent, key: globalThis.crypto.randomUUID()};
  s.retry = pending; s.saveRetry();
  try {
    const result = await ctx.http(base + pending.path, { method: 'POST', body: { ...pending.body, request_key: pending.key } });
    if (result?.applied !== true) throw new Error(result?.reason || 'Core 未确认状态写入');
    if (s.disposed || !s.storage.owns()) return result;
    accept(ctx, result, pending.ids);
    s.storage.save(null); s.retry = null; return result;
  } catch (error) {
    if (error.status === 409 && !s.disposed && s.storage.owns()) {
      if (error.code === 'FEED_STATE_CONFLICT') { s.storage.save(null); s.retry = null; }
      await hydrate(ctx, pending.ids);
    }
    throw error;
  }
}
function markRead(payload, ctx) {
  // Capture before the first await/queue: new arrivals are never added later.
  const ids = payload.content_ids ? [...payload.content_ids] : payload.id ? [payload.id] : idsNow(ctx);
  return enqueue(ctx, async () => {
    const s = state(ctx), intent = {path:'/read', selection:payload.content_ids ? {ids} : payload.id ? {id:payload.id} : 'all'};
    s.loadRetry();
    if (s.retry) return write(ctx, null, null, null, intent);
    if (ids.some(id => !s.states.has(id))) await hydrate(ctx, ids);
    const expected_versions = Object.fromEntries(ids.map(id => [id, s.states.get(id).version]));
    return write(ctx, '/read', { content_ids: ids, expected_versions }, ids, intent);
  });
}
function rate(payload, ctx) {
  const id = payload.id, choice = Object.hasOwn(payload, 'value') ? payload.value : payload.dataset?.v ?? payload.args?.[1];
  if (!['up', 'down', null].includes(choice)) return Promise.reject(new Error(t('invalidRating')));
  return enqueue(ctx, async () => {
    const s = state(ctx), intent = {path:'/rating', id, choice};
    s.loadRetry();
    if (s.retry) return write(ctx, null, null, null, intent);
    if (!s.states.has(id)) await hydrate(ctx, [id]);
    const current = s.states.get(id);
    const rating = current.rating === choice ? null : choice;
    return write(ctx, '/rating', { content_id: id, rating, expected_version: current.version }, [id], intent);
  });
}
export default {
  id: 'mimi_feed_state',
  async mount(ctx) {
    const storage = recoveryStorage(ctx, 'ui26.feed-intent', validateRetry, null);
    const s = { states: new Map(), tail: Promise.resolve(), error: '', retry: null, disposed: false, storage, loaded:false };
    s.loadRetry = () => {
      if (!s.loaded) { s.retry = storage.read(); s.loaded = true; }
    };
    s.saveRetry = () => storage.prepareReplay(s.retry, original => JSON.stringify(original) === JSON.stringify(s.retry));
    try { s.loadRetry(); } catch (error) { s.error = error.message; }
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
    return () => { doc.removeEventListener?.('mimi:language',onLanguage); s.disposed = true; storage.close(); offs.forEach(off => off()); window?.removeEventListener('focus', refresh); observer?.disconnect(); s.region?.remove(); mounted.delete(ctx); };
  },
  actions: { 'mark-read': markRead, rate, 'feed-state-refresh': (_payload, ctx) => enqueue(ctx, () => hydrate(ctx)) },
};
