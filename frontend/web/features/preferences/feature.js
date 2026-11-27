import {language} from '../../shared/i18n.js';
const say = (zh, en) => language() === 'en' ? en : zh;
// Original renderers, markup, mascot and responsive shell remain the UI.
export const HABITS = Object.freeze({
  p1: 'off_peak_browsing_enabled',
  p2: 'auto_collect_follow_enabled',
  p3: 'proactive_suggestions_enabled',
});
const CONSUMERS = { bili_browse: ['刷站', 'Browsing'], bili_collect: ['收藏', 'Collecting'], bili_follow: ['关注', 'Following'], proactive: ['主动提议', 'Suggestions'] };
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
  ctx.root.querySelector('[data-act="theme"]')?.setAttribute('aria-label', value === 'dark' ? say('切到浅色', 'Switch to light theme') : say('切到深色', 'Switch to dark theme'));
}
function statusText(ctx) {
  const s = state(ctx);
  if (s.pending) return say('正在保存习惯…', 'Saving habits…');
  if (s.error) return `${say('习惯未保存', 'Habits not saved')}: ${s.error.message}. ${say('再次点击可重试。', 'Click again to retry.')}`;
  if (!s.current) return say('习惯尚未读取', 'Habits have not been loaded');
  const waiting = Object.keys(CONSUMERS).filter(name => s.current.consumers?.[name]?.version !== s.current.version);
  const saved = s.current.version === 0 ? say('默认习惯 v0', 'Default habits v0') : `${say('已保存', 'Saved')} v${s.current.version}`;
  return `${saved} · ${waiting.length ? `${say('等待下次消费者读取', 'Waiting for consumers to read this version')} (${waiting.map(name => say(...CONSUMERS[name])).join(', ')})` : say('消费者已读取此版本', 'Consumers have read this version')}`;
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
const ACTIVE_RUN_STATUSES = new Set(['submitting', 'running', 'stopping']);
function isRunActive(ctx) {
  const doc = documentOf(ctx);
  const toolbarStatus = doc?.querySelector?.('[data-chat-toolbar]')?.dataset?.status;
  if (toolbarStatus && ACTIVE_RUN_STATUSES.has(toolbarStatus)) return true;
  const activeNode = doc?.querySelector?.('[data-chat-status="running"],[data-chat-status="submitting"],[data-chat-status="stopping"]');
  return Boolean(activeNode);
}
function shouldRenderPanel(ctx) {
  const sub = ctx.prototype.get?.('panelSub');
  return typeof sub !== 'string' || sub === '' || sub === 'settings';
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
  if (shouldRenderPanel(ctx)) ctx.prototype.call('renderPanel');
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
    if (!ctx.fixture) {
      ctx.prototype.get('PREFS').forEach(pref => { if (HABITS[pref.id]) pref.on = false; });
    }
    ctx.prototype.call('applyCalm');
    if (shouldRenderPanel(ctx)) ctx.prototype.call('renderPanel');
    try { await reload(ctx); }
    catch (error) { s.error = error; ctx.ui.toast(error.message); paintStatus(ctx); }
    const Observer = documentOf(ctx).defaultView?.MutationObserver;
    const observer = Observer && new Observer(() => paintStatus(ctx));
    observer?.observe(documentOf(ctx).getElementById('p-body') || ctx.root, { childList: true, subtree: true });
    const localeChanged = () => { paintStatus(ctx); const dark = documentOf(ctx).documentElement.dataset.theme === 'dark'; ctx.root.querySelector('[data-act="theme"]')?.setAttribute('aria-label', dark ? say('切到浅色', 'Switch to light theme') : say('切到深色', 'Switch to dark theme')); };
    documentOf(ctx).addEventListener?.('mimi:language', localeChanged);
    const invalidateAuth = code => {
      s.current = null; s.retry = null; s.error = Object.assign(new Error(say('身份状态需要重新确认', 'Identity requires re-confirmation')), { code });
      ctx.prototype.get('PREFS').forEach(pref => { if (HABITS[pref.id]) pref.on = false; });
      if (shouldRenderPanel(ctx)) ctx.prototype.call('renderPanel');
      paintStatus(ctx);
    };
    const unsubs = [
      ctx.on('preferences:refresh', () => {
        void reload(ctx).catch(error => { s.error = error; paintStatus(ctx); });
      }),
      ctx.on('auth:stale', () => invalidateAuth('AUTH_STALE')),
      ctx.on('auth:retired', () => invalidateAuth('AUTH_RETIRED')),
    ];
    return () => { documentOf(ctx).removeEventListener?.('mimi:language', localeChanged); observer?.disconnect(); unsubs.forEach(fn => fn?.()); states.delete(ctx); };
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
      fontApply(ctx, payload.id ?? payload.args?.[0]); displaySave(ctx);
      if (shouldRenderPanel(ctx)) ctx.prototype.call('renderPanel');
      paintStatus(ctx);
    },
    theme(payload, ctx) {
      const doc = documentOf(ctx);
      const nextTheme = doc.documentElement.dataset.theme === 'dark' ? '' : 'dark';
      themeApply(ctx, nextTheme);
      displaySave(ctx);
      // Preserve live streaming/GenUI DOM during active runs or incremental rendering.
      if (!ctx.genuiFlags?.incremental_rendering && !isRunActive(ctx) && doc.querySelector('.gu-app')) {
        ctx.prototype.call('renderThread');
      }
      ctx.emit('shell:theme', { theme: nextTheme });
    },
    'roster-toggle'(payload, ctx) {
      ctx.prototype.call('setLayout', 'no-roster', !ctx.root.classList.contains('no-roster'));
      displaySave(ctx);
      ctx.emit('workspace:layout', { key: 'no-roster', value: ctx.root.classList.contains('no-roster') });
    },
  },
};
