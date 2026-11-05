import {translator} from '../../shared/i18n.js';

// Status strings are owned by this controller. Diagnostic suffixes come from
// Core and are displayed verbatim, never treated as translatable content.
const copy = {
  '仅可评价助手消息':['仅可评价助手消息','Only assistant messages can be rated'],
  '等待原生消息身份':['等待原生消息身份','Waiting for the native message identity'],
  '回复完成并核验后可评价':['回复完成并核验后可评价','Rate after the reply is complete and verified'],
  '请先通过宿主身份认证':['请先通过宿主身份认证','Authenticate with the host first'],
  '当前身份无权评价此会话':['当前身份无权评价此会话','This identity cannot rate this conversation'],
  '正在读取评价':['正在读取评价','Loading rating'],
  '有用；再次点击取消':['有用；再次点击取消','Helpful; click again to remove rating'],
  '没用；再次点击取消':['没用；再次点击取消','Not helpful; click again to remove rating'],
  '已取消评价':['已取消评价','Rating removed'],
  '已记录评价':['已记录评价','Rating recorded'],
  '评价已更新，已读取当前值，请重新选择':['评价已更新，已读取当前值，请重新选择','Rating changed; the current value has been loaded. Please choose again'],
  '保存结果待确认；再次点击会查询并重试同一请求':['保存结果待确认；再次点击会查询并重试同一请求','Save outcome pending; click again to check and retry the same request'],
  '保存结果待确认；再次点击会查询同一请求':['保存结果待确认；再次点击会查询同一请求','Save outcome pending; click again to check the same request'],
  '评价读取失败：':['评价读取失败：','Could not load rating: '],
  '评价未保存：':['评价未保存：','Rating not saved: '],
  '保存结果待确认：':['保存结果待确认：','Save outcome pending: '],
};
const t = translator(copy);
function statusText(value) {
  if (!value) return '';
  if (Object.hasOwn(copy, value)) return t(value);
  for (const prefix of ['评价读取失败：','评价未保存：','保存结果待确认：'])
    if (value.startsWith(prefix)) return t(prefix) + value.slice(prefix.length);
  return value;
}
// U25 owns message-menu feedback only. THREADS/history and message IDs stay U01.
const instances = new WeakMap();
const base = '/api/features/chat_feedback';
const nativeId = value => typeof value === 'string' && value.length > 0 || Number.isSafeInteger(value);
const pairKey = (session, message) => JSON.stringify([session, String(message)]);

export function createFeedbackController(ctx, { requestKey = () => globalThis.crypto.randomUUID() } = {}) {
  const entries = new Map();
  let disposed = false;
  const activeMessages = () => ctx.prototype.get('THREADS')[ctx.prototype.get('view')] || [];
  function descriptor(message) {
    if (!message || message.role !== 'assistant') return { reason: '仅可评价助手消息' };
    if (!message.session_id || !nativeId(message.message_id)) return { reason: '等待原生消息身份' };
    if (message.status !== 'completed' || message.streaming === true) return { reason: '回复完成并核验后可评价' };
    if (!ctx.auth.authenticated || !ctx.auth.principal || !ctx.auth.profile) return { reason: '请先通过宿主身份认证' };
    if (!ctx.auth.allowed_sessions?.includes(message.session_id)) return { reason: '当前身份无权评价此会话' };
    return { session_id: message.session_id, message_id: String(message.message_id) };
  }
  function entryFor(d) {
    const key = pairKey(d.session_id, d.message_id);
    if (!entries.has(key)) entries.set(key, { ...d, rating: null, version: 0, loaded: false, status: '', command: null });
    return entries.get(key);
  }
  function validFeedback(value, entry) {
    if (!value || value.session_id !== entry.session_id || String(value.message_id) !== entry.message_id ||
        ![null, 'up', 'down'].includes(value.rating) || !Number.isSafeInteger(value.version) || value.version < 0) {
      throw new Error('评价回执无效，请查询原请求');
    }
    return value;
  }
  function accept(entry, feedback) {
    const value = validFeedback(feedback, entry);
    // A read started before a write may finish after it; revisions never regress.
    if (!entry.loaded || value.version >= entry.version) Object.assign(entry, value, { loaded: true });
  }
  function paint() {
    if (disposed) return;
    const messages = activeMessages();
    for (const button of ctx.root.querySelectorAll('[data-act="m-rate"]')) {
      const message = messages.find(m => String(m.id) === button.dataset.id);
      const d = descriptor(message), entry = d.reason ? null : entryFor(d);
      const busy = Boolean(entry?.saving || entry?.loading);
      button.setAttribute('aria-pressed', String(Boolean(entry?.loaded && entry.rating === button.dataset.v)));
      button.setAttribute('aria-busy', String(busy));
      button.setAttribute('aria-disabled', String(Boolean(d.reason || busy)));
      const status = statusText(d.reason || entry.status || (entry.loaded ? '' : '正在读取评价'));
      button.title = status || t(button.dataset.v === 'up' ? '有用；再次点击取消' : '没用；再次点击取消');
      const bubble = button.closest('.bub');
      if (bubble) {
        let note = bubble.querySelector('[data-chat-feedback-status]');
        if (!note && status) {
          note = bubble.ownerDocument.createElement('small');
          note.dataset.chatFeedbackStatus = '';
          note.className = 'ro';
          note.style.display = 'block';
          note.setAttribute('role', 'status');
          bubble.append(note);
        }
        if (note && note.textContent !== status) note.textContent = status;
      }
    }
  }
  async function load(entriesToLoad, force = false) {
    const groups = new Map();
    for (const entry of entriesToLoad) {
      if (entry.loading || entry.saving || entry.command || (!force && (entry.loaded || entry.attempted))) continue;
      const group = groups.get(entry.session_id) || [];
      group.push(entry); groups.set(entry.session_id, group);
    }
    await Promise.all([...groups].map(async ([session, all]) => {
      // The Core batch limit is 200. Preserve each captured native pair.
      for (let start = 0; start < all.length; start += 200) {
        const batch = all.slice(start, start + 200);
        batch.forEach(e => { e.attempted = true; e.status = '正在读取评价'; });
        const task = (async () => {
          const params = new URLSearchParams({ session_id: session });
          batch.forEach(e => params.append('message_id', e.message_id));
          try {
            const response = await ctx.http(`${base}/ratings?${params}`);
            if (!Array.isArray(response.feedback)) throw new Error('评价读回无效');
            for (const e of batch) {
              const value = response.feedback.find(f => f.session_id === session && String(f.message_id) === e.message_id);
              accept(e, value); e.status = '';
            }
          } catch (error) {
            batch.forEach(e => { e.status = '评价读取失败：' + error.message; });
          } finally {
            batch.forEach(e => { e.loading = null; }); paint();
          }
        })();
        batch.forEach(e => { e.loading = task; }); paint();
        await task;
      }
    }));
  }
  async function sync(force = false) {
    if (disposed) return;
    const candidates = activeMessages().map(descriptor).filter(d => !d.reason).map(entryFor);
    paint();
    await load(candidates, force);
  }
  function finish(entry, receipt, current = receipt?.current_feedback || receipt?.feedback) {
    if (!receipt || typeof receipt.applied !== 'boolean' || receipt.request_key !== entry.command.request_key) throw new Error('评价请求回执不匹配');
    accept(entry, current);
    entry.command = null;
    entry.status = receipt.applied ? (entry.rating === null ? '已取消评价' : '已记录评价') :
      receipt.reason === 'version_conflict' ? '评价已更新，已读取当前值，请重新选择' : '评价未保存：' + receipt.reason;
    ctx.ui.toast(statusText(entry.status));
    ctx.emit('chat_feedback:receipt', { ...receipt, current_feedback: current });
  }
  async function query(entry, resend) {
    const params = new URLSearchParams({ session_id: entry.session_id, message_id: entry.message_id, request_key: entry.command.request_key });
    const response = await ctx.http(`${base}/request?${params}`);
    if (response.known === true) { finish(entry, response.receipt, response.feedback); return; }
    if (response.known !== false) throw new Error('评价请求查询无效');
    accept(entry, response.feedback);
    if (resend) await post(entry, false);
    else entry.status = '保存结果待确认；再次点击会查询并重试同一请求';
  }
  async function post(entry, recover = true) {
    try {
      const receipt = await ctx.http(`${base}/rating`, { method: 'POST', body: entry.command });
      finish(entry, receipt);
    } catch (error) {
      if (error.status >= 400 && error.status < 500) {
        entry.command = null;
        entry.status = '评价未保存：' + error.message;
        ctx.ui.toast(statusText(entry.status));
      } else {
        entry.status = '保存结果待确认；再次点击会查询同一请求';
        if (recover) {
          try { await query(entry, false); }
          catch (queryError) { entry.status = '保存结果待确认：' + queryError.message; }
        }
      }
    }
  }
  async function rate(payload) {
    const message = activeMessages().find(m => String(m.id) === String(payload.id ?? payload.dataset?.id));
    const d = descriptor(message), value = payload.value ?? payload.dataset?.v;
    if (d.reason) { ctx.ui.toast(statusText(d.reason)); paint(); return; }
    if (!['up', 'down'].includes(value)) throw new Error('评价值无效');
    const entry = entryFor(d);
    if (entry.saving) return;
    if (entry.loading) await entry.loading;
    if (!entry.loaded && !entry.command) await load([entry], true);
    if (!entry.loaded && !entry.command) { ctx.ui.toast(statusText(entry.status)); return; }
    if (entry.saving) return;
    // Lock before awaiting. The captured pair never follows current view changes.
    entry.saving = true; paint();
    try {
      if (entry.command) {
        try { await query(entry, true); }
        catch (error) { entry.status = '保存结果待确认：' + error.message; }
      } else {
        entry.command = { session_id: d.session_id, message_id: d.message_id,
          rating: entry.rating === value ? null : value, expected_version: entry.version, request_key: requestKey() };
        await post(entry);
      }
    } finally { entry.saving = false; paint(); }
  }
  return { rate, sync, paint, dispose() { disposed = true; },
    // Read-only local UI projection; authority remains Core.
    snapshot(session, message) { const e = entries.get(pairKey(session, message)); return e && { ...e }; } };
}

export default {
  id: 'chat_feedback',
  async mount(ctx) {
    const controller = createFeedbackController(ctx);
    instances.set(ctx, controller);
    const off = [ctx.on('shell:view', () => { void controller.sync(true); }),
      ctx.on('shell:render-thread', () => { void controller.sync(); }),
      ctx.on('chat_feedback:refresh', () => { void controller.sync(true); })];
    // The fixed original renderer does not emit after every local redraw.
    // Observe child changes only; do not replace renderThread or redraw App iframes.
    const thread = ctx.slots?.thread;
    const observer = thread && typeof MutationObserver !== 'undefined' ? new MutationObserver(() => { void controller.sync(); }) : null;
    observer?.observe(thread, { childList: true, subtree: true });
    const doc = ctx.root.ownerDocument;
    const onLanguage = () => controller.paint();
    doc?.addEventListener?.('mimi:language', onLanguage);
    await controller.sync();
    return () => { doc?.removeEventListener?.('mimi:language', onLanguage); off.forEach(fn => fn()); observer?.disconnect(); controller.dispose(); instances.delete(ctx); };
  },
  actions: { 'm-rate': (payload, ctx) => instances.get(ctx).rate(payload) },
};
