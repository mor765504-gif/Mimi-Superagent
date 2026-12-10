import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { ActivityProjector } from '../web/shared/chat/activity-projector.js';
import { renderSettingsCenterHTML } from '../web/features/settings_center/render.js';
import { createSettingsCenterState } from '../web/features/settings_center/state.js';
import guRendererPlugin, { GENUI_V2_STYLESHEET_PATH } from '../web/features/gu_renderer/feature.js';
import { createEnterpriseSurface } from '../web/shell/enterprise-surface.js';
import browserRuntimePlugin from '../web/features/browser_runtime/feature.js';
import preferencesPlugin from '../web/features/preferences/feature.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, '..');

function makeSimpleDom() {
  let doc = null;
  class El {
    constructor(tag) {
      this.tagName = tag.toUpperCase();
      this.nodeType = 1;
      this.children = [];
      this.childNodes = this.children;
      this.attrs = new Map();
      this.dataset = {};
      this.style = {};
      this.hidden = false;
      this.disabled = false;
      this.value = '';
      this.textContent = '';
      this._innerHTML = '';
      this.listeners = new Map();
      this.parentElement = null;
      this.parentNode = null;
      this.ownerDocument = doc;
      this.classList = {
        _set: new Set(),
        add: (...c) => c.forEach(x => x && this.classList._set.add(x)),
        remove: (...c) => c.forEach(x => this.classList._set.delete(x)),
        toggle: (c, f) => (f ? this.classList._set.add(c) : this.classList._set.delete(c)),
        contains: c => this.classList._set.has(c),
      };
    }
    set className(v) {
      this.classList._set = new Set(String(v || '').split(/\s+/).filter(Boolean));
    }
    get className() {
      return [...this.classList._set].join(' ');
    }
    set innerHTML(v) {
      this._innerHTML = String(v || '');
      this.children = [];
      this.childNodes = this.children;
    }
    get innerHTML() {
      return this._innerHTML;
    }
    setAttribute(k, v) {
      this.attrs.set(k, String(v));
      if (k.startsWith('data-')) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
        this.dataset[camel] = String(v);
      }
    }
    getAttribute(k) {
      return this.attrs.has(k) ? this.attrs.get(k) : null;
    }
    hasAttribute(k) {
      return this.attrs.has(k);
    }
    removeAttribute(k) {
      this.attrs.delete(k);
    }
    append(...nodes) {
      for (const n of nodes) {
        if (!n) continue;
        n.parentElement = this;
        n.parentNode = this;
        this.children.push(n);
      }
    }
    appendChild(n) {
      this.append(n);
      return n;
    }
    prepend(...nodes) {
      for (let i = nodes.length - 1; i >= 0; i--) {
        const n = nodes[i];
        n.parentElement = this;
        n.parentNode = this;
        this.children.unshift(n);
      }
    }
    insertBefore(n, ref) {
      n.parentElement = this;
      n.parentNode = this;
      const idx = ref ? this.children.indexOf(ref) : -1;
      if (idx >= 0) this.children.splice(idx, 0, n);
      else this.children.push(n);
      return n;
    }
    replaceChildren(...nodes) {
      this.children = [];
      this.childNodes = this.children;
      this.append(...nodes);
    }
    remove() {
      if (this.parentElement) {
        const idx = this.parentElement.children.indexOf(this);
        if (idx >= 0) this.parentElement.children.splice(idx, 1);
      }
    }
    addEventListener(type, fn) {
      if (!this.listeners.has(type)) this.listeners.set(type, new Set());
      this.listeners.get(type).add(fn);
    }
    removeEventListener(type, fn) {
      this.listeners.get(type)?.delete(fn);
    }
    matches(sel) {
      if (sel.startsWith('.')) return this.classList.contains(sel.slice(1));
      if (sel.startsWith('#')) return this.id === sel.slice(1);
      const dm = sel.match(/^\[([a-z0-9-]+)(?:="([^"]*)")?\]$/i);
      if (dm) {
        const attrName = dm[1];
        const camel = attrName.replace(/^data-/, '').replace(/-([a-z])/g, (_, c) => c.toUpperCase());
        const has = this.attrs.has(attrName) || Object.hasOwn(this.dataset, camel);
        if (!has) return false;
        if (dm[2] !== undefined) return (this.attrs.get(attrName) ?? this.dataset[camel]) === dm[2];
        return true;
      }
      return this.tagName === sel.toUpperCase();
    }
    querySelector(sel) {
      for (const s of sel.split(',').map(x => x.trim())) {
        for (const c of this.children) {
          if (c.matches?.(s)) return c;
          const nested = c.querySelector?.(s);
          if (nested) return nested;
        }
      }
      return null;
    }
    querySelectorAll(sel) {
      const out = [];
      const visit = node => {
        for (const c of node.children || []) {
          for (const s of sel.split(',').map(x => x.trim())) {
            if (c.matches?.(s)) {
              out.push(c);
              break;
            }
          }
          visit(c);
        }
      };
      visit(this);
      return out;
    }
  }
  doc = {
    documentElement: null,
    head: null,
    body: null,
    createElement: tag => new El(tag),
    getElementById(id) {
      return doc.body.querySelector('#' + id);
    },
    querySelector: sel => doc.head.querySelector(sel) || doc.body.querySelector(sel),
    addEventListener() {},
    removeEventListener() {},
  };
  doc.documentElement = new El('html');
  doc.documentElement.attrs.set('lang', 'zh-CN');
  doc.head = new El('head');
  doc.body = new El('body');
  doc.documentElement.ownerDocument = doc;
  doc.head.ownerDocument = doc;
  doc.body.ownerDocument = doc;
  return doc;
}

test('Phase 1: index.html includes genui-v2.css and prototype removes hk-vps demo string + collapses duplicate settings', () => {
  const indexHtml = fs.readFileSync(path.join(FRONTEND_DIR, 'index.html'), 'utf8');
  assert.ok(indexHtml.includes('/web/shared/genui/genui-v2.css'), 'index.html must load genui-v2.css');
  assert.ok(!indexHtml.includes('派活或问进度'), 'index.html should use neutral personal-assistant placeholder');

  const protoJs = fs.readFileSync(path.join(FRONTEND_DIR, 'web/shell/prototype.js'), 'utf8');
  assert.ok(!protoJs.includes('hk-vps'), 'prototype.js must not contain hk-vps fixture copy');
  assert.ok(protoJs.includes('data-sc-legacy-fallback'), 'prototype.js must collapse legacy settings when settings_center is present');
});

test('Phase 1: enterprise-surface hides .enterprise-nav when hostFeatures has no enterprise modules while keeping browser button', () => {
  const doc = makeSimpleDom();
  const root = doc.createElement('div');
  const panel = doc.createElement('aside');
  const tHead = doc.createElement('div');
  tHead.className = 't-head';
  const pBody = doc.createElement('div');
  panel.append(tHead, pBody);
  root.append(panel);
  doc.body.append(root);

  const stopPersonal = createEnterpriseSurface({
    root,
    hostFeatures: ['target_role', 'providers_env', 'browser_runtime'],
    slots: { panel, 'p-body': pBody },
    on: () => () => {},
    prototype: { call() {}, get: () => () => true },
  });
  const entBtnPersonal = tHead.querySelector('.enterprise-nav');
  const brwBtnPersonal = tHead.querySelector('.browser-nav');
  assert.ok(entBtnPersonal && brwBtnPersonal);
  assert.equal(entBtnPersonal.hidden, true);
  assert.equal(brwBtnPersonal.hidden, false);
  stopPersonal();

  const stopEnt = createEnterpriseSurface({
    root,
    hostFeatures: ['target_role', 'enterprise_finance'],
    slots: { panel, 'p-body': pBody },
    on: () => () => {},
    prototype: { call() {}, get: () => () => true },
  });
  const entBtnEnterprise = tHead.querySelector('.enterprise-nav');
  assert.equal(entBtnEnterprise.hidden, false);
  stopEnt();
});

test('Phase 2: gu_renderer injects and cleans up genui-v2.css alongside genui-v17m.css', () => {
  assert.equal(GENUI_V2_STYLESHEET_PATH, '/web/shared/genui/genui-v2.css');
  const doc = makeSimpleDom();
  const root = doc.createElement('div');
  doc.body.append(root);
  const protoVars = new Map([['THREADS', {}]]);
  const dispose = guRendererPlugin.mount({
    root,
    auth: { authenticated: true, principal: 'owner', allowed_sessions: [] },
    genuiFlags: { incremental_rendering: false },
    prototype: {
      get: k => protoVars.get(k),
      set: (k, v) => protoVars.set(k, v),
      call: () => {},
    },
    on: () => () => {},
    emit: () => {},
    http: async () => ({}),
    ui: { toast: () => {} },
  });
  assert.ok(doc.head.querySelector('[data-genui-v17m-css]'));
  assert.ok(doc.head.querySelector('[data-genui-v2-css]'));
  dispose();
  assert.equal(doc.head.querySelector('[data-genui-v2-css]'), null);
});

test('Phase 2: ActivityProjector handles Unified Harness tool.call, tool.result with evidence_refs, approval_required, and run.steered', () => {
  const proj = new ActivityProjector({ sessionId: 's1' });
  proj.consume({
    name: 'tool.call',
    payload: { session_id: 's1', run_id: 'r1', call_id: 'c1', tool_name: 'web_search', arguments: { query: 'Mimi harness' } },
  });
  let items = proj.getRunActivities('r1', 's1');
  assert.equal(items.length, 1);
  assert.equal(items[0].status, 'running');
  assert.equal(items[0].type, 'search');

  proj.consume({
    name: 'tool.result',
    payload: {
      session_id: 's1',
      run_id: 'r1',
      call_id: 'c1',
      tool_name: 'web_search',
      result: { evidence_refs: [{ url: 'https://docs.example.org/spec', title: 'Spec' }] },
    },
  });
  items = proj.getRunActivities('r1', 's1');
  assert.equal(items[0].status, 'completed');
  assert.equal(items[0].sources[0].domain, 'docs.example.org');

  proj.consume({
    name: 'approval_required',
    payload: { session_id: 's1', run_id: 'r1', approval_id: 'apr_123', action_kind: 'file_write', summary: 'Write config' },
  });
  items = proj.getRunActivities('r1', 's1');
  const aprItem = items.find(i => i.approval_id === 'apr_123');
  assert.ok(aprItem);
  assert.equal(aprItem.status, 'waiting_user');

  proj.consume({
    name: 'run.steered',
    payload: { session_id: 's1', run_id: 'r1', message: 'Focus on security' },
  });
  items = proj.getRunActivities('r1', 's1');
  assert.ok(items.some(i => String(i.title || '').includes('引导') || String(i.summary || '').includes('Focus')));
});

test('Phase 3: Settings Center renders Pi AI SDK status, Universal Token Metering, and reserved Google AI Ultra slot honestly', () => {
  const state = createSettingsCenterState();
  state.providers.pi_sdk = {
    available: true,
    google_ai_ultra_configured: false,
    google_ai_ultra_status: 'reserved_awaiting_oauth_approval',
  };
  state.usageStats = {
    lifetime_tokens: 1626,
    estimated_tokens: 0,
    unknown_usage_calls: 0,
    total_calls: 1,
    peak_daily_tokens: 1626,
    longest_task_duration_ms: 4200,
    current_streak_days: 1,
    longest_streak_days: 1,
    by_provider: [
      { family: 'openai', label_zh: 'OpenAI / Codex', label_en: 'OpenAI / Codex', tokens: 1626, share_pct: 100.0, calls: 1 },
    ],
    by_source_origin: { mimi_native: { tokens: 1626, calls: 1 }, external_import: { tokens: 0, calls: 0 } },
    honesty_note: '不同模型的 Token 可进行数量汇总，但不代表等量的计算资源消耗。',
  };
  const html = renderSettingsCenterHTML(state, { en: false });
  assert.ok(html.includes('data-sc-pi-sdk-banner'));
  assert.ok(html.includes('SDK 已就绪'));
  assert.ok(html.includes('data-sc-universal-usage'));
  assert.ok(html.includes('1,626'));
  assert.ok(html.includes('OpenAI / Codex'));
  assert.ok(html.includes('不同模型的 Token 可进行数量汇总'));
  assert.ok(html.includes('data-sc-google-ultra-reserved="true"'));
  assert.ok(html.includes('待 Google 开放 OAuth 授权'));
  assert.ok(html.includes('data-provider-id="google-ai-ultra" disabled'));
});

test('Phase 3: Preferences Privacy UI renders engine mode, explicit assets, and watchlist forms; Browser Runtime renders noVNC & ProfileImporter', async () => {
  const doc = makeSimpleDom();
  const root = doc.createElement('div');
  const pBody = doc.createElement('div');
  pBody.id = 'p-body';
  const brwHost = doc.createElement('div');
  brwHost.dataset.enterpriseFeature = 'browser_runtime';
  root.append(pBody, brwHost);
  doc.body.append(root);

  const mockFuncs = new Map([
    ['PREFS', [{ id: 'p1', name: 'P1', on: false }, { id: 'p2', name: 'P2', on: false }, { id: 'p3', name: 'P3', on: false }]],
    ['FONTS', [{ id: 'sys', name: 'System', css: 'sans-serif' }]],
    ['setLayout', () => {}],
    ['applyCalm', () => {}],
    ['renderPanel', () => {
      pBody.innerHTML = '';
      const dh = doc.createElement('div');
      dh.className = 'd-h';
      const prefBtn = doc.createElement('button');
      prefBtn.dataset.act = 'pref';
      pBody.append(dh, prefBtn);
    }],
  ]);

  const listeners = new Map();
  const mockOn = (name, fn) => {
    if (!listeners.has(name)) listeners.set(name, new Set());
    listeners.get(name).add(fn);
    return () => listeners.get(name)?.delete(fn);
  };
  const mockEmit = (name, detail) => {
    for (const fn of listeners.get(name) || []) fn(detail);
  };

  const prefCleanup = await preferencesPlugin.mount({
    root,
    fixture: true,
    hostFeatures: ['preferences', 'providers_env'],
    auth: { authenticated: true, principal: 'owner' },
    slots: { 'p-body': pBody },
    prototype: {
      get: k => mockFuncs.get(k),
      set: (k, v) => mockFuncs.set(k, v),
      call: (k, ...a) => mockFuncs.get(k)?.(...a),
      wrap: () => () => {},
    },
    http: async url => {
      if (url === '/api/features/preferences') return { preferences: { version: 1, values: {} } };
      if (url === '/api/features/preferences/privacy') {
        return {
          enabled: true,
          status: 'active',
          engine_ready: true,
          engine_details: { astrlink_onnx_ready: false, explicit_rules_ready: true },
          private_assets: [{ id: 'a1', label: 'ClientX', value_preview: 'CL••••X' }],
          watchlist_terms: [{ id: 'w1', term: 'ProjectPhoenix', category: 'business' }],
          generation: 1,
          version: 1,
        };
      }
      return {};
    },
    on: mockOn,
    emit: mockEmit,
    ui: { toast: () => {} },
  });
  mockEmit('shell:render-panel', { panelSub: 'settings' });
  await new Promise(r => setTimeout(r, 20));
  const settingsRoot = pBody.querySelector('[data-v18-settings-root]');
  assert.ok(settingsRoot);
  assert.ok(settingsRoot.innerHTML.includes('data-v18-form="privacy-asset"'));
  assert.ok(settingsRoot.innerHTML.includes('data-v18-form="privacy-watchlist"'));
  assert.ok(settingsRoot.innerHTML.includes('data-v18-privacy-engine-mode'));
  prefCleanup();

  const brwCleanup = browserRuntimePlugin.mount({
    root,
    fixture: false,
    slots: { enterprise: root },
    on: () => () => {},
    http: async url => {
      if (url.endsWith('/vnc/status')) return { ok: true, vnc: { session_id: 'vm_1', takeover_active: false }, descriptor: { display: ':99', live: false } };
      if (url.endsWith('/profile-import/status')) return { ok: true, needs_first_launch_prompt: true, vm_profile_ready: false, supported_browsers: ['chrome', 'edge', 'brave'] };
      return {};
    },
  });
  await new Promise(r => setTimeout(r, 20));
  const vncPanel = brwHost.querySelector('[data-browser-vnc-panel]');
  assert.ok(vncPanel, 'browser_runtime must mount noVNC & ProfileImporter panel');
  assert.ok(vncPanel.querySelector('[data-act="vnc-toggle-takeover"]'));
  assert.ok(vncPanel.querySelector('[data-profile-import-banner]'));
  brwCleanup();
});

test('Phase 4: Frozen Design System compliance across GenUI tokens, R2 composer/browser-nav, and Hermes removal', () => {
  const genuiCss = fs.readFileSync(path.join(FRONTEND_DIR, 'web/shared/genui/genui-v2.css'), 'utf8');
  assert.ok(!genuiCss.includes('--gu-'), 'genui-v2.css must inherit Mimi tokens directly without creating a separate --gu-* token layer');

  const composerJs = fs.readFileSync(path.join(FRONTEND_DIR, 'web/features/target_role/composer-control.js'), 'utf8');
  assert.ok(!composerJs.includes('composer-model-control'), 'composer-control.js must not inject an extra model bar outside the R2 2-button composer');
  assert.ok(!composerJs.includes('modelStrip'), 'composer-control.js must not reintroduce modelStrip');

  const rebuildCss = fs.readFileSync(path.join(FRONTEND_DIR, 'web/styles/mimi-rebuild.css'), 'utf8');
  assert.match(
    rebuildCss,
    /\.app\s*>\s*\.today\s*>\s*\.today-in\s*>\s*\.t-head\s*>\s*\.enterprise-nav\[hidden\],\s*[\s\S]{0,80}\.browser-nav\s*\{\s*display:\s*none\s*!important;/,
    'mimi-rebuild.css must keep R2 single-layer header rules hiding .browser-nav and hidden/desktop .enterprise-nav',
  );
  assert.ok(rebuildCss.includes(':root[data-mimi-platform="macos-desktop"] .app > .today > .today-in > .t-head > .enterprise-nav'), 'mimi-rebuild.css must hide .enterprise-nav on macos-desktop');
  assert.ok(rebuildCss.includes(':root[data-mimi-platform="desktop-tauri"] .app > .today > .today-in > .t-head > .enterprise-nav'), 'mimi-rebuild.css must hide .enterprise-nav on desktop-tauri');

  const catalogPy = fs.readFileSync(path.join(FRONTEND_DIR, 'server/features/providers_env/catalog.py'), 'utf8');
  const stateJs = fs.readFileSync(path.join(FRONTEND_DIR, 'web/features/settings_center/state.js'), 'utf8');
  assert.ok(!catalogPy.includes('nous-portal'), 'providers_env/catalog.py must exclude nous-portal');
  assert.ok(!stateJs.includes('nous-portal'), 'settings_center/state.js must exclude nous-portal');

  const guFeatureJs = fs.readFileSync(path.join(FRONTEND_DIR, 'web/features/gu_renderer/feature.js'), 'utf8');
  assert.ok(guFeatureJs.includes("dataset.genuiCardless='true'") || guFeatureJs.includes("dataset.genuiCardless = 'true'"), 'gu_renderer must set dataset.genuiCardless on .bub for frozen Variant A');

  // Phase 4b: sleek de-bloated left/right rail proportions + ~62% composer pill + top-left traffic lights + paper-airplane send icon
  assert.ok(rebuildCss.includes('--roster: clamp(192px, 14.2vw, 202px)'), 'mimi-rebuild.css must use sleek ~14.2% left rail ratio with unfolded header actions');
  assert.ok(rebuildCss.includes('--today: clamp(216px, 16.2vw, 240px)'), 'mimi-rebuild.css must use sleek ~16.2% right rail ratio');
  assert.ok(rebuildCss.includes('.brand-lights'), 'mimi-rebuild.css must style top-left macOS traffic lights');
  assert.ok(rebuildCss.includes('width: min(62%, 540px)'), 'mimi-rebuild.css must match ~62% centered composer pill width');
  assert.ok(rebuildCss.includes('corner-shape: round;') && rebuildCss.includes('border-radius: 20px;'), 'mimi-rebuild.css must use crisp 20px round floating sheet geometry');
  assert.ok(rebuildCss.includes('.app:has(.enterprise-surface:not([hidden]))'), 'mimi-rebuild.css must widen .today when browser viewport is open');
  assert.ok(rebuildCss.includes(':root[data-mimi-platform="macos-desktop"] .app > .roster .brand'), 'mimi-rebuild.css must scope 68px brand inset strictly to macos-desktop so web brand sits flush-left');
  const lanesCss = fs.readFileSync(path.join(FRONTEND_DIR, 'web/shared/workshop/lanes.css'), 'utf8');
  assert.ok(lanesCss.includes('rgba(15,23,42,.16)'), 'lanes.css must render visible fine-line trunk and forks instead of invisible mist-2');
  assert.ok(lanesCss.includes('.lane .lane-actions') && lanesCss.includes('display: none'), 'lanes.css must suppress cramped 5-button hover bar inside desktop narrow right rail');
  const indexHtml = fs.readFileSync(path.join(FRONTEND_DIR, 'index.html'), 'utf8');
  assert.ok(indexHtml.includes('data-settings-section="official_services"') && indexHtml.includes('data-settings-section="general"'), 'index.html must differentiate bottom-left avatar (account/usage) and gear (general settings)');
  const tasksJs = fs.readFileSync(path.join(FRONTEND_DIR, 'web/shared/workshop/tasks.js'), 'utf8');
  assert.ok(!tasksJs.includes('class="ls-time"'), 'tasks.js must not duplicate timestamp in .ls-meta');
  const protoJs = fs.readFileSync(path.join(FRONTEND_DIR, 'web/shell/prototype.js'), 'utf8');
  assert.ok(protoJs.includes('class="brand-lights"'), 'prototype.js must render top-left macOS traffic lights instead of text wordmark');
  assert.ok(protoJs.includes('closeOtherOverlays') && protoJs.includes('openWorkerDetailFloating') && protoJs.includes('savedBackstageBeforeOverlay'), 'prototype.js must enforce 3-layer mutual-exclusion overlays and non-destructive backstage restore');
  assert.ok(protoJs.includes('const showAgentsInSidebar=inTasks||isWorkshopWorkspace()'), 'prototype.js must scope sidebar Agents layer exclusively to Workshop mode so Mimi stays pure chat');
  assert.ok(rebuildCss.includes('data-mimi-surface="flat"') && rebuildCss.includes('backdrop-filter: none !important'), 'mimi-rebuild.css must provide flat non-Apple surfaces without Liquid Glass blur');
  const mainJs = fs.readFileSync(path.join(FRONTEND_DIR, 'web/shell/main.js'), 'utf8');
  assert.ok(mainJs.includes('dataset.mimiSurface') && mainJs.includes('liquid-glass') && mainJs.includes("'flat'"), 'main.js must tag Apple vs non-Apple surfaces cleanly');
  assert.ok(!protoJs.includes('stroke-width="2.9"'), 'prototype.js must replace thick 2.9px clunky shell icons with refined 1.5px glyphs');
  assert.ok(protoJs.includes('<symbol id="i-send" viewBox="0 0 24 24"><g transform="translate(12 12) scale(1.08) translate(-12.75 -11.25)"'), 'prototype.js must preserve the paper-airplane send icon');
  const settingsCss = fs.readFileSync(path.join(FRONTEND_DIR, 'web/features/settings_center/settings.css'), 'utf8');
  assert.ok(settingsCss.includes('grid-template-columns: 184px minmax(0, 1fr)'), 'settings.css must render desktop Settings in a centered 2-column modal');
  const brwCss = fs.readFileSync(path.join(FRONTEND_DIR, 'web/styles/browser-preview.css'), 'utf8');
  assert.ok(brwCss.includes(':has(.brw-preview-root) .brw-vnc-head'), 'browser-preview.css must hide duplicate takeover header when mountBrowser is active');
  const targetRoleJs = fs.readFileSync(path.join(FRONTEND_DIR, 'web/features/target_role/feature.js'), 'utf8');
  assert.ok(targetRoleJs.includes('s.sender?.api?.create'), 'target_role/feature.js must auto-create session on first send in home view');
  assert.ok(targetRoleJs.includes('markdownToHTML') && targetRoleJs.includes('mimi-stream-reveal'), 'target_role/feature.js must render Markdown and streaming reveal animations');
  const activityCss = fs.readFileSync(path.join(FRONTEND_DIR, 'web/shared/activity/activity.css'), 'utf8');
  assert.ok(activityCss.includes('@keyframes cwr-shimmer') && activityCss.includes('.cwr-root[data-state="working"] .cwr-label'), 'activity.css must provide live shimmer animation for working tool state');
  assert.ok(protoJs.includes('isSoloMimiReply') && protoJs.includes('isMimiVmOnlyRightRail'), 'prototype.js must omit repeating 秘秘 header in 1:1 chat and open only VM right rail');
});
