// Original renderers, markup, mascot and responsive shell remain the UI.
export const HABITS = Object.freeze({
  p1: 'off_peak_browsing_enabled',
  p2: 'auto_collect_follow_enabled',
  p3: 'proactive_suggestions_enabled',
});
const CONSUMERS = { bili_browse: '刷站', bili_collect: '收藏', bili_follow: '关注', proactive: '主动提议' };
const states = new WeakMap();
const DISPLAY_KEY = 'ui26.preferences.display.v1';

function state(ctx) {
  if (!states.has(ctx)) states.set(ctx, { current: null, pending: false, error: null, retry: null });
  return states.get(ctx);
}
function documentOf(ctx) { return ctx.root.ownerDocument; }
function storage(ctx) { return documentOf(ctx).defaultView?.localStorage; }
function displaySave(ctx) {
  const doc = documentOf(ctx);
  const value = { theme: doc.documentElement.dataset.theme === 'dark' ? 'dark' : '',
    font: ctx.prototype.get('FONT') };
  try { storage(ctx)?.setItem(DISPLAY_KEY, JSON.stringify(value)); }
  catch { ctx.ui.toast('浏览器未保存展示设置，刷新后可能恢复默认'); }
}
function fontApply(ctx, id) {
  if (!ctx.prototype.get('FONTS').some(font => font.id === id)) throw new Error('未知字体');
  const doc = documentOf(ctx);
  ctx.prototype.set('FONT', id);
  if (id === 'kai' && !doc.getElementById('kai-css')) {
    const link = doc.createElement('link');
    link.id = 'kai-css'; link.rel = 'stylesheet';
    link.href = 'https://cdn.jsdelivr.net/npm/lxgw-wenkai-screen-webfont@1.7.0/style.css';
    doc.head.appendChild(link);
  }
  doc.documentElement.dataset.font = id;
}
function themeApply(ctx, value) {
  const doc = documentOf(ctx);
  doc.documentElement.dataset.theme = value;
  doc.getElementById('theme-ico')?.setAttribute('href', value === 'dark' ? '#i-sun' : '#i-moon');
  ctx.root.querySelector('[data-act="theme"]')?.setAttribute('aria-label', value === 'dark' ? '切到浅色' : '切到深色');
}
function statusText(ctx) {
  const s = state(ctx);
  if (s.pending) return '正在保存习惯…';
  if (s.error) return `习惯未保存：${s.error.message}。再次点击可重试。`;
  if (!s.current) return '习惯尚未读取';
  const waiting = Object.keys(CONSUMERS).filter(name => s.current.consumers?.[name]?.version !== s.current.version);
  const saved = s.current.version === 0 ? '默认习惯 v0' : `已保存 v${s.current.version}`;
  return `${saved} · ${waiting.length ? `等待下次消费者读取（${waiting.map(name => CONSUMERS[name]).join('、')}）` : '消费者已读取此版本'}`;
}
function paintStatus(ctx) {
  const s = state(ctx), doc = documentOf(ctx);
  ctx.root.dataset.preferencesStatus = statusText(ctx);
  const body = doc.getElementById('p-body');
  if (!body?.querySelector('[data-act="pref"]')) return;
  let note = body.querySelector('[data-preferences-status]');
  if (!note) {
    note = doc.createElement('p'); note.dataset.preferencesStatus = '';
    note.className = 't-foot'; note.setAttribute('role', 'status'); body.appendChild(note);
  }
  const text = statusText(ctx);
  if (note.textContent !== text) note.textContent = text;
  body.querySelectorAll('[data-act="pref"]').forEach(button => {
    button.setAttribute('aria-busy', String(s.pending));
    if (!s.current) button.setAttribute('aria-checked', 'mixed');
  });
}
function project(ctx, current) {
  if (!current || !Number.isInteger(current.version) || current.version < 0 ||
      Object.values(HABITS).some(key => typeof current.values?.[key] !== 'boolean')) {
    throw new Error('Core 习惯回读格式错误');
  }
  const s = state(ctx);
  if (s.current && current.version < s.current.version) return;
  s.current = current;
  ctx.prototype.get('PREFS').forEach(pref => { if (HABITS[pref.id]) pref.on = current.values[HABITS[pref.id]]; });
  ctx.prototype.call('renderPanel');
  paintStatus(ctx);
  ctx.emit('preferences:loaded', current);
}
async function reload(ctx) {
  const current = await ctx.http('/api/features/preferences');
  state(ctx).error = null;
  project(ctx, current);
  return current;
}

export default {
  id: 'preferences',
  async mount(ctx) {
    const s = state(ctx);
    let display;
    try { display = JSON.parse(storage(ctx)?.getItem(DISPLAY_KEY) || 'null'); }
    catch { ctx.ui.toast('展示设置读取失败，将使用当前界面设置'); }
    if (display && typeof display === 'object') {
      if (display.theme === '' || display.theme === 'dark') themeApply(ctx, display.theme);
      if (ctx.prototype.get('FONTS').some(font => font.id === display.font)) fontApply(ctx, display.font);
    }
    // Preserve the prototype's native layout keys, including changes made by
    // shell-owned panel controls after the last theme/font change.
    try {
      for (const key of ['no-roster', 'no-panel']) {
        const saved = storage(ctx)?.getItem(key);
        if (saved !== null && saved !== undefined) ctx.prototype.call('setLayout', key, saved === '1');
      }
    } catch { ctx.ui.toast('布局设置读取失败，将保留当前布局'); }
    ctx.prototype.call('applyCalm');
    ctx.prototype.call('renderPanel');
    try { await reload(ctx); }
    catch (error) { s.error = error; ctx.ui.toast(error.message); paintStatus(ctx); }
    const Observer = documentOf(ctx).defaultView?.MutationObserver;
    const observer = Observer && new Observer(() => paintStatus(ctx));
    observer?.observe(documentOf(ctx).getElementById('p-body') || ctx.root, { childList: true, subtree: true });
    const unsubscribe = ctx.on('preferences:refresh', () => {
      void reload(ctx).catch(error => { s.error = error; paintStatus(ctx); });
    });
    return () => { observer?.disconnect(); unsubscribe(); states.delete(ctx); };
  },
  actions: {
    async pref(payload, ctx) {
      const s = state(ctx), key = HABITS[payload.id ?? payload.args?.[0]];
      if (!key) throw new Error('未知习惯开关');
      if (s.pending) return; // One in-flight mutation per mounted UI.
      s.pending = true; paintStatus(ctx);
      try {
        if (!s.current) await reload(ctx);
        const value = typeof payload.value === 'boolean' ? payload.value : !s.current.values[key];
        // A transport failure reuses the exact intent/key. A different intent
        // first refreshes the authority, avoiding overwriting an uncertain save.
        let body;
        if (s.retry && Object.hasOwn(s.retry.changes, key) && s.retry.changes[key] === value) body = s.retry;
        else {
          if (s.retry) { await reload(ctx); s.retry = null; }
          body = { changes: { [key]: typeof payload.value === 'boolean' ? payload.value : !s.current.values[key] },
            expected_version: s.current.version, request_key: globalThis.crypto.randomUUID() };
        }
        s.retry = body;
        const result = await ctx.http('/api/features/preferences', { method: 'PATCH', body });
        project(ctx, result.preferences);
        s.retry = null; s.error = null;
        ctx.emit('preferences:saved', result);
        return result;
      } catch (error) {
        s.error = error;
        if (error.status === 409) {
          s.retry = null;
          await reload(ctx).catch(() => {});
          s.error = error;
        }
        throw error;
      } finally { s.pending = false; paintStatus(ctx); }
    },
    font(payload, ctx) {
      fontApply(ctx, payload.id ?? payload.args?.[0]); displaySave(ctx); ctx.prototype.call('renderPanel'); paintStatus(ctx);
    },
    theme(payload, ctx) {
      const doc = documentOf(ctx);
      themeApply(ctx, doc.documentElement.dataset.theme === 'dark' ? '' : 'dark');
      displaySave(ctx);
      if (doc.querySelector('.gu-app')) ctx.prototype.call('renderThread');
    },
    'roster-toggle'(payload, ctx) {
      ctx.prototype.call('setLayout', 'no-roster', !ctx.root.classList.contains('no-roster'));
      displaySave(ctx);
    },
  },
};
