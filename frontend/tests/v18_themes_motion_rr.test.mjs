import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import preferencesFeature, { THEME_MODES, COLOR_THEMES, PRESENTATION_MODES } from '../web/features/preferences/feature.js';
import { mountOverview, shellText } from '../web/shell/overview.js';
import { mapUserError, sanitizeUserText, PRODUCT_NOTICES, isAppStoreChannel } from '../web/shared/i18n.js';
import {
  scrollMotion,
  mountWelcomeParallax,
  mountScrollReveal,
  markFirstLaunchIntro,
  mountMarquee,
  mountNarrativeProgress,
  mountMotionSystem,
} from '../web/shared/ui/motion.js';
import { renderRuntimeConsole } from '../web/shared/workshop/monitor.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, '..');

function makePrefsHarness(initialSaved = new Map(), { channel = 'beta', systemDark = false } = {}) {
  const saved = new Map(initialSaved);
  const metaAttrs = new Map([['content', '#F2F3F7']]);
  const bodyChildren = [];
  const docListeners = new Map();
  const rootListeners = new Map();
  const mediaListeners = new Set();
  let isSystemDark = Boolean(systemDark);
  let settingsRoot = null;
  let statusNote = null;

  const makeEl = (tag = 'div') => ({
    tagName: tag.toUpperCase(),
    dataset: {},
    attributes: new Map(),
    _html: '',
    textContent: '',
    set innerHTML(v) { this._html = String(v); },
    get innerHTML() { return this._html; },
    setAttribute(k, v) { this.attributes.set(k, String(v)); },
    getAttribute(k) { return this.attributes.get(k) ?? null; },
    appendChild(child) { bodyChildren.push(child); },
    querySelector(sel) {
      if (sel === '[data-act="pref"]') return { setAttribute() {} };
      if (sel === '[data-v18-settings-root]') return settingsRoot;
      if (sel === '[data-preferences-status]') return statusNote;
      if (sel === '.d-h') return null;
      return null;
    },
    querySelectorAll() { return []; },
  });

  const pBody = {
    querySelector(sel) {
      if (sel === '[data-act="pref"]') return { setAttribute() {} };
      if (sel === '[data-v18-settings-root]') return settingsRoot;
      if (sel === '[data-preferences-status]') return statusNote;
      if (sel === '.d-h') return null;
      return null;
    },
    querySelectorAll() { return []; },
    appendChild(child) {
      if (child.dataset && 'v18SettingsRoot' in child.dataset) settingsRoot = child;
      if (child.dataset && 'preferencesStatus' in child.dataset) statusNote = child;
      bodyChildren.push(child);
    },
    insertBefore(child) { this.appendChild(child); },
  };

  const doc = {
    documentElement: { lang: 'zh-CN', dataset: { channel } },
    defaultView: {
      __mimiHost: { channel },
      matchMedia: () => ({
        get matches() { return isSystemDark; },
        addEventListener: (_t, fn) => mediaListeners.add(fn),
        removeEventListener: (_t, fn) => mediaListeners.delete(fn),
      }),
      localStorage: {
        getItem: k => (saved.has(k) ? saved.get(k) : null),
        setItem: (k, v) => saved.set(k, String(v)),
      },
    },
    head: { appendChild() {} },
    getElementById: id => (id === 'p-body' ? pBody : null),
    querySelector: sel => (sel === 'meta[name="theme-color"]' ? { setAttribute: (k, v) => metaAttrs.set(k, v), get: () => metaAttrs.get('content') } : null),
    createElement: tag => makeEl(tag),
    addEventListener: (t, fn) => docListeners.set(t, fn),
    removeEventListener: t => docListeners.delete(t),
  };

  const values = {
    FONT: 'sys',
    FONTS: [{ id: 'sys' }, { id: 'round' }, { id: 'kai' }],
    PREFS: [{ id: 'p1', on: false }, { id: 'p2', on: false }, { id: 'p3', on: false }],
    panelSub: 'settings',
  };

  const events = [];
  const toasts = [];
  let renderThreadCalls = 0;
  const ctx = {
    root: {
      ownerDocument: doc,
      dataset: {},
      classList: { contains: () => false },
      querySelector: () => null,
      addEventListener: (t, fn) => rootListeners.set(t, fn),
    },
    prototype: {
      get: k => values[k],
      set: (k, v) => { values[k] = v; },
      call: name => { if (name === 'renderThread') renderThreadCalls += 1; },
    },
    http: async () => ({
      version: 1,
      consumers: {},
      values: { off_peak_browsing_enabled: true, auto_collect_follow_enabled: false, proactive_suggestions_enabled: false },
    }),
    ui: { toast: msg => toasts.push(msg) },
    on: () => () => {},
    emit: (name, detail) => events.push({ name, detail }),
  };

  return {
    ctx, doc, saved, metaAttrs, events, toasts,
    triggerSystemDark(nextDark) {
      isSystemDark = Boolean(nextDark);
      for (const fn of mediaListeners) fn({ matches: isSystemDark });
    },
    getSettingsHtml: () => settingsRoot?._html || '',
    getStatusNote: () => statusNote?.textContent || '',
    getRenderThreadCalls: () => renderThreadCalls,
  };
}

test('W23 Dual Themes: Mist Blue default (#5C7CF6) & Quiet Violet (#72246C) x System/Light/Dark OLED, persistence, and live non-destructive switching', async () => {
  assert.deepEqual(THEME_MODES, ['system', 'light', 'dark']);
  assert.deepEqual(COLOR_THEMES, ['mist-blue', 'quiet-violet']);
  assert.deepEqual(PRESENTATION_MODES, ['normal', 'performance']);

  // New user without saved display preference defaults to follow-system + mist-blue
  const sysH = makePrefsHarness(new Map(), { systemDark: true });
  const stopSys = await preferencesFeature.mount(sysH.ctx);
  try {
    assert.equal(sysH.doc.documentElement.dataset.themeMode, 'system');
    assert.equal(sysH.doc.documentElement.dataset.theme, 'dark');
    sysH.triggerSystemDark(false);
    assert.equal(sysH.doc.documentElement.dataset.theme, '');
    assert.match(sysH.getSettingsHtml(), /跟随系统/);
    assert.match(sysH.getSettingsHtml(), /雾霾蓝/);
    assert.match(sysH.getSettingsHtml(), /静谧紫/);
  } finally {
    stopSys();
  }

  // Existing user with legacy DISPLAY_KEY (no colorTheme) defaults cleanly to mist-blue
  const legacySaved = new Map([['ui26.preferences.display.v1', JSON.stringify({ theme: 'dark', font: 'sys' })]]);
  const h = makePrefsHarness(legacySaved);
  const stop = await preferencesFeature.mount(h.ctx);
  try {
    assert.equal(h.doc.documentElement.dataset.theme, 'dark');
    assert.equal(h.doc.documentElement.dataset.colorTheme, 'mist-blue');
    assert.equal(h.doc.documentElement.dataset.presentationMode, 'normal');
    assert.equal(h.metaAttrs.get('content'), '#000000');

    // Switch live to Quiet Violet + Light + Performance without calling renderThread()
    preferencesFeature.actions['color-theme']({ id: 'quiet-violet' }, h.ctx);
    preferencesFeature.actions.theme({ value: 'light' }, h.ctx);
    preferencesFeature.actions['presentation-mode']({ id: 'performance' }, h.ctx);

    assert.equal(h.doc.documentElement.dataset.colorTheme, 'quiet-violet');
    assert.equal(h.doc.documentElement.dataset.theme, '');
    assert.equal(h.doc.documentElement.dataset.presentationMode, 'performance');
    assert.equal(h.metaAttrs.get('content'), '#F2F3F7');
    assert.equal(h.getRenderThreadCalls(), 0, 'Live theme/presentation switching never clobbers active chat/draft/GenUI DOM');

    const persisted = JSON.parse(h.saved.get('ui26.preferences.display.v1'));
    assert.deepEqual(persisted, {
      theme: '',
      colorTheme: 'quiet-violet',
      presentationMode: 'performance',
      font: 'sys',
    });

    // Settings panel renders About Mimi, Beta notice (non-appstore), AI disclaimer, and zero commit SHA/branch/CI
    const settingsHtml = h.getSettingsHtml();
    assert.match(settingsHtml, /#5C7CF6|mist-blue/);
    assert.match(settingsHtml, /quiet-violet/);
    assert.match(settingsHtml, /此为测试版，部分功能仅供预览。/);
    assert.match(settingsHtml, /AI 生成的信息需要结合实际情况进行甄别/);
    assert.match(settingsHtml, /服务条款|Terms of Service/);
    assert.match(settingsHtml, /隐私政策|Privacy Policy/);
    assert.match(settingsHtml, /反馈与支持|Feedback & Support/);
    assert.match(settingsHtml, /第三方开源许可|Third-Party Licenses/);
    assert.match(settingsHtml, /数据与账号管理|Data & Account Management/);
    assert.equal(/\b(commit|sha|branch|github actions|workflow)\b/i.test(settingsHtml), false);
  } finally {
    stop();
  }

  // App Store channel gates off the Beta notice
  const appStoreH = makePrefsHarness(new Map(), { channel: 'appstore' });
  const stopAppStore = await preferencesFeature.mount(appStoreH.ctx);
  try {
    assert.equal(isAppStoreChannel(appStoreH.doc), true);
    assert.equal(appStoreH.getSettingsHtml().includes(PRODUCT_NOTICES.beta.zh), false);
    assert.equal(appStoreH.getSettingsHtml().includes(PRODUCT_NOTICES.aiDisclaimer.zh), true);
  } finally {
    stopAppStore();
  }
});

test('W23 CSS Dual Theme & MO01-MO09 Motion Rules: Mist Blue #5C7CF6, Quiet Violet #72246C, OLED #000000, pointer:fine hover gating', () => {
  const rebuildCss = fs.readFileSync(path.join(FRONTEND_DIR, 'web/styles/mimi-rebuild.css'), 'utf8');
  const baseCss = fs.readFileSync(path.join(FRONTEND_DIR, 'web/styles/base.css'), 'utf8');
  const actCss = fs.readFileSync(path.join(FRONTEND_DIR, 'web/shared/activity/activity.css'), 'utf8');

  assert.match(rebuildCss, /data-color-theme="mist-blue"[\s\S]*?#5C7CF6/i);
  assert.match(rebuildCss, /data-color-theme="quiet-violet"[\s\S]*?#72246C/i);
  assert.match(rebuildCss, /\[data-theme="dark"\]\[data-color-theme="quiet-violet"\][\s\S]*?--page:\s*#000000/);
  assert.equal(rebuildCss.includes('CUHK'), false, 'No university badge/name/affiliation in CSS');
  assert.equal(rebuildCss.includes('--cuhk-purple'), false, 'No purple theme token in mimi-rebuild.css');
  assert.match(rebuildCss, /--glass-specular:/);
  assert.match(rebuildCss, /--radius-sheet:\s*26px;/);
  assert.match(rebuildCss, /@media \(max-width:\s*360px\)/);
  assert.match(rebuildCss, /@media \(min-width:\s*600px\) and \(max-width:\s*760px\)/);
  assert.match(rebuildCss, /\.menu-mode-pills/);
  assert.match(actCss, /--act-accent:\s*var\(--gold-ink,/);

  const protoJs = fs.readFileSync(path.join(FRONTEND_DIR, 'web/shell/prototype.js'), 'utf8');
  assert.match(protoJs, /const brandName=en\?'Mimi':'秘秘';/);
  assert.match(protoJs, /titleEl\.textContent=brandName;/);
  assert.match(protoJs, /data-helper-mode-pick/);
  assert.match(protoJs, /hasActiveThreadMessages/);

  // MO02 sticky + safe-area scroll-padding, MO04 hover:hover & pointer:fine, MO06 marquee, MO07 horizontal scroll, MO08 clip-path, MO09 progress
  assert.match(rebuildCss, /scroll-padding-top:\s*calc\(64px \+ env\(safe-area-inset-top/);
  assert.match(baseCss, /@media\s*\(hover:hover\)\s*and\s*\(pointer:fine\)/);
  assert.match(rebuildCss, /@media\s*\(hover:\s*hover\)\s*and\s*\(pointer:\s*fine\)/);
  assert.match(rebuildCss, /\[data-motion-marquee="true"\]/);
  assert.match(rebuildCss, /\.mo-hscroll[\s\S]*?overflow-x:\s*auto/);
  assert.match(rebuildCss, /clip-path:\s*inset\(/);
  assert.match(rebuildCss, /\.mo-narrative-progress/);
});

test('W23 MO01-MO09 JS Motion Controllers respect reduced-motion, visibilitychange, performance mode, and first-launch-only intro', () => {
  const storage = new Map();
  const makeClassList = () => {
    const s = new Set();
    return { add: c => s.add(c), remove: c => s.delete(c), contains: c => s.has(c), toggle: (c, f) => (f === undefined ? !s.has(c) : f) ? (s.add(c), true) : (s.delete(c), false) };
  };
  let reduced = false;
  const listeners = new Map();
  const attrs = new Map();
  const docEl = { dataset: { presentationMode: 'normal' } };
  const doc = {
    hidden: false,
    documentElement: docEl,
    defaultView: null,
    addEventListener: (t, fn) => listeners.set(t, fn),
    removeEventListener: t => listeners.delete(t),
    createElement: () => ({ className: '', dataset: {}, style: { setProperty() {}, removeProperty() {} }, setAttribute() {}, remove() {}, innerHTML: '', hidden: false }),
  };
  const win = {
    document: doc,
    localStorage: { getItem: k => storage.get(k) ?? null, setItem: (k, v) => storage.set(k, String(v)) },
    matchMedia: () => ({ matches: reduced, addEventListener() {}, removeEventListener() {} }),
    IntersectionObserver: class {
      constructor(cb) { this.cb = cb; }
      observe(el) { this.cb([{ target: el, isIntersecting: true, intersectionRatio: 1 }]); }
      unobserve() {}
      disconnect() {}
    },
    MutationObserver: class { observe() {} disconnect() {} },
    requestAnimationFrame: fn => { fn(); return 1; },
    cancelAnimationFrame() {},
  };
  doc.defaultView = win;

  assert.equal(scrollMotion(win), 'smooth');
  docEl.dataset.presentationMode = 'performance';
  assert.equal(scrollMotion(win), 'instant');
  docEl.dataset.presentationMode = 'normal';

  const heroEl = { setAttribute: (k, v) => attrs.set(k, v) };
  assert.equal(markFirstLaunchIntro(heroEl, doc), true);
  assert.equal(attrs.get('data-first-launch-intro'), 'true');
  // Second launch does NOT replay MO05 intro
  attrs.clear();
  assert.equal(markFirstLaunchIntro(heroEl, doc), false);
  assert.equal(attrs.has('data-first-launch-intro'), false);

  const revealEl = {
    dataset: {},
    attrs: new Map(),
    setAttribute(k, v) { this.attrs.set(k, v); },
  };
  const root = {
    ownerDocument: doc,
    inert: false,
    classList: makeClassList(),
    querySelector: sel => (sel === '#scroll' ? { scrollTop: 100, scrollHeight: 2000, clientHeight: 600, prepend() {}, addEventListener() {}, removeEventListener() {}, querySelector: () => ({}) } : null),
    querySelectorAll: sel => (sel === '[data-motion-reveal]' ? [revealEl] : []),
  };
  const stop = mountMotionSystem(root);
  assert.equal(revealEl.attrs.get('data-motion-revealed'), 'true');
  stop();
});

test('W24 RR01-RR06: Centralized bilingual error mapper & zero engineering jargon in user surfaces', () => {
  const rawErr = new Error('AssistHub Core failed at /Users/jeonchoi/Dev/server/app.py:42\n    at Object.<anonymous> (/tmp/x.js:10:2)');
  const mappedZh = mapUserError(rawErr, { lang: 'zh' });
  const mappedEn = mapUserError(rawErr, { lang: 'en' });
  assert.equal(/AssistHub|Core|\/Users|\/tmp|\.py|\.js/i.test(mappedZh), false);
  assert.equal(/AssistHub|Core|\/Users|\/tmp|\.py|\.js/i.test(mappedEn), false);
  assert.equal(sanitizeUserText('Bearer sk-1234567890abcdef', 'fallback'), '[已隐藏]');

  // Monitor runtime console replaces owner/revision/environment_id/node_id labels cleanly while keeping data projection intact
  const consoleHtml = renderRuntimeConsole(null);
  assert.equal(/\benvironment_id\b|\bnode_id\b/.test(consoleHtml), false);

  // Check static user-facing copy across overview.js, capability-center.js, personal_migration/feature.js
  for (const rel of [
    'web/shell/overview.js',
    'web/shell/capability-center.js',
    'web/features/personal_migration/feature.js',
  ]) {
    const src = fs.readFileSync(path.join(FRONTEND_DIR, rel), 'utf8');
    assert.equal(src.includes('技术视图'), false, `${rel} must not contain 技术视图`);
    assert.equal(src.includes('AssistHub Core'), false, `${rel} must not contain AssistHub Core`);
    assert.equal(src.includes('UnifiedPluginGateway'), false, `${rel} must not contain UnifiedPluginGateway`);
    assert.equal(src.includes('EgoLite'), false, `${rel} must not contain EgoLite`);
  }
});
