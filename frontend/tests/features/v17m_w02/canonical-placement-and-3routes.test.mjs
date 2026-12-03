import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  IMPORT_SUBTITLE,
  PERSONALIZATION_SECTION_ORDER,
  mountPersonalizationPanel,
} from '../../../web/features/personalization/index.js';
import mimiMemoryFeature from '../../../web/features/mimi_memory/feature.js';
import { mountOverview } from '../../../web/shell/overview.js';
import { mountCapabilityCenter } from '../../../web/shell/capability-center.js';
import { createTestDom } from '../v17p_w09/harness.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, '../../..');

function createStorage() {
  const m = new Map();
  return {
    getItem: k => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => { m.set(String(k), String(v)); },
    removeItem: k => { m.delete(String(k)); },
    clear: () => { m.clear(); },
  };
}

async function withGlobals(dom, fn) {
  const prev = {
    document: globalThis.document,
    localStorage: globalThis.localStorage,
    HTMLElement: globalThis.HTMLElement,
    Event: globalThis.Event,
    CustomEvent: globalThis.CustomEvent,
    ui26: globalThis.ui26,
  };
  if (typeof dom.doc.getElementById !== 'function') {
    dom.doc.getElementById = id => dom.doc.querySelector?.(`#${id}`) || null;
  }
  const origCreateEl = dom.doc.createElement.bind(dom.doc);
  dom.doc.createElement = tag => {
    const el = origCreateEl(tag);
    if (String(tag).toLowerCase() === 'dialog' && typeof el.showModal !== 'function') {
      el.open = false;
      el.showModal = () => { el.open = true; };
      el.close = () => { el.open = false; };
    }
    const origDispatch = el.dispatchEvent.bind(el);
    el.dispatchEvent = evt => {
      const res = origDispatch(evt);
      if (evt?.type === 'click' && typeof el.onclick === 'function') {
        el.onclick(evt);
      }
      return res;
    };
    return el;
  };
  globalThis.document = dom.doc;
  globalThis.localStorage = createStorage();
  if (dom.doc.defaultView?.HTMLElement) globalThis.HTMLElement = dom.doc.defaultView.HTMLElement;
  if (dom.doc.defaultView?.Event) globalThis.Event = dom.doc.defaultView.Event;
  if (dom.doc.defaultView?.CustomEvent) globalThis.CustomEvent = dom.doc.defaultView.CustomEvent;
  try {
    return await fn();
  } finally {
    globalThis.document = prev.document;
    globalThis.localStorage = prev.localStorage;
    globalThis.HTMLElement = prev.HTMLElement;
    globalThis.Event = prev.Event;
    globalThis.CustomEvent = prev.CustomEvent;
    globalThis.ui26 = prev.ui26;
  }
}

test('Route 1 (Primary): Settings > Personalization exact section order, bilingual subtitle, zero Data Management, and single personal_migration mount', async () => {
  for (const lang of ['zh-CN', 'en']) {
    const dom = createTestDom({ lang, theme: 'light', viewportWidth: 1280 });
    const host = dom.doc.createElement('div');
    dom.doc.body.append(host);
    let httpCalls = 0;
    const emitted = [];
    const ctx = {
      root: dom.root,
      http: async () => {
        httpCalls += 1;
        return {};
      },
      on: () => () => {},
      emit: (name, payload) => emitted.push({ name, payload }),
      ui: { toast() {} },
    };

    const panel = mountPersonalizationPanel(ctx, host);
    try {
      const sections = [...host.querySelectorAll('[data-personalization-section]')].map(el =>
        el.getAttribute('data-personalization-section'),
      );
      assert.deepEqual(sections, [
        'custom_instructions',
        'memory',
        'import_and_migration',
        'interaction_preferences',
      ]);
      assert.deepEqual(PERSONALIZATION_SECTION_ORDER, sections);

      const subtitle = host.querySelector('[data-personalization-import-subtitle]')?.textContent || '';
      assert.equal(subtitle, lang === 'en' ? IMPORT_SUBTITLE.en : IMPORT_SUBTITLE.zh);
      assert.equal(subtitle, lang === 'en' ? 'ChatGPT, Claude, Gemini and other agents' : 'ChatGPT、Claude、Gemini 及其他智能体');

      // Supersedes prior Data Management entry
      assert.equal(/Data Management|数据管理/.test(host.textContent), false);

      // Expand Import and Migration -> mounts the exact single personal_migration component with 0 eager HTTP calls
      host.querySelector('[data-pers-act="toggle-migration"]').click();
      assert.equal(httpCalls, 0);
      const migNode = host.querySelector('[data-personalization-migration-slot] [data-personal-migration]');
      assert.ok(migNode, 'personal_migration component mounted inside Personalization');
      assert.ok(migNode.querySelector('[data-pmig-source-type]'));
    } finally {
      panel.dispose();
    }
  }
});

test('Route 2 (Shortcut): Memory Management renders "Import existing memories" mounting single personal_migration and refreshes on migration:applied', async () => {
  for (const lang of ['zh-CN', 'en']) {
    const dom = createTestDom({ lang, theme: 'light', viewportWidth: 1280 });
    await withGlobals(dom, async () => {
      const panelBody = dom.doc.createElement('div');
      panelBody.id = 'p-body';
      panelBody.insertAdjacentHTML = (pos, html) => {
        panelBody.innerHTML = pos === 'afterbegin' ? `${html}${panelBody.innerHTML}` : `${panelBody.innerHTML}${html}`;
      };
      dom.root.append(panelBody);

      const busHandlers = new Map();
      const calls = [];
      let panelSub = 'memory';
      const protoMap = new Map([
        ['panelSub', panelSub],
        ['MEMORY', []],
        ['renderPanel', () => {}],
        ['settingsPanel', el => { if (el) el.innerHTML = ''; }],
      ]);

      const ctx = {
        root: dom.root,
        slots: { 'p-body': panelBody },
        prototype: {
          get: k => protoMap.get(k),
          set: (k, v) => { protoMap.set(k, v); },
          call: () => {},
        },
        on(name, fn) {
          if (!busHandlers.has(name)) busHandlers.set(name, new Set());
          busHandlers.get(name).add(fn);
          return () => busHandlers.get(name)?.delete(fn);
        },
        emit(name, payload) {
          for (const fn of busHandlers.get(name) || []) fn(payload);
        },
        http: async p => {
          calls.push(p);
          if (p.endsWith('/scopes')) return { scopes: [{ scope: 'user:personal', write: true }] };
          if (p.includes('/snapshot')) return { scope: 'user:personal', scope_revision: '1', facts: [], tombstones: [] };
          return {};
        },
        ui: { toast() {} },
      };

      const stop = mimiMemoryFeature.mount(ctx);
      try {
        await mimiMemoryFeature.actions['memory:refresh']({}, ctx);
        const importBtn = panelBody.querySelector('[data-act="memory:import"][data-memory-import-trigger]');
        assert.ok(importBtn, 'Import existing memories shortcut button rendered');
        assert.equal(importBtn.textContent, lang === 'en' ? 'Import existing memories' : '导入现有记忆');

        // Clicking opens the exact single `personal_migration` component
        importBtn.click();
        const migNode = panelBody.querySelector('[data-memory-import-host] [data-personal-migration]');
        assert.ok(migNode, 'personal_migration mounted inside Memory Management');
        assert.equal(migNode.querySelector('[data-pmig-source-type]').value, 'quick-memory');

        const callsBefore = calls.length;
        ctx.emit('migration:applied', { migration_id: 'mig-mem-1' });
        await new Promise(r => setImmediate(r));
        assert.ok(calls.length > callsBefore, 'mimi_memory refreshes after migration:applied');
      } finally {
        stop();
      }
    });
  }
});

test('Route 3 (Shortcut): Onboarding migration shortcut is gated until AFTER model & execution environment configuration, then mounts personal_migration', async () => {
  const dom = createTestDom({ lang: 'en', theme: 'light', viewportWidth: 1280 });
  await withGlobals(dom, async () => {
    globalThis.localStorage.setItem('mimi.language', 'en');
    globalThis.localStorage.setItem('mimi.overview.dismissed', '1');
    const migCtx = {
      root: dom.root,
      http: async () => {
        throw new Error('Unexpected eager HTTP call');
      },
      on: () => () => {},
      emit: () => {},
      ui: { toast() {} },
    };
    globalThis.ui26 = { ctx: migCtx };

    const overview = mountOverview(dom.root, { ctx: migCtx });
    try {
      const ovDialog = dom.doc.getElementById('mimi-overview');
      // 1. Before model & execution env setup -> gated!
      assert.equal(overview.isEnvironmentConfigured(), false);
      assert.equal(ovDialog.querySelector('#overview-migrate'), null, 'Migration shortcut must NOT appear before model & env setup');
      assert.ok(ovDialog.querySelector('[data-migration-gated="awaiting-model-env"]'));
      assert.equal(overview.openMigration(), false, 'Cannot open migration shortcut before model & env configuration');

      // 2. Complete model & execution environment setup -> unlocks shortcut!
      const EventCtor = dom.doc.defaultView?.Event || globalThis.Event || class { constructor(t) { this.type = t; } };
      dom.doc.dispatchEvent(new EventCtor('mimi:onboarding-env-configured'));
      assert.equal(overview.isEnvironmentConfigured(), true);
      let migBtn = ovDialog.querySelector('#overview-migrate[data-post-setup-migration="true"]');
      assert.ok(migBtn, 'Import and Migration shortcut unlocks after model & env config');
      assert.ok(/导入与迁移|Import and Migration/.test(migBtn.textContent));

      // Verify language toggle switches shortcut to English cleanly
      if (migBtn.textContent === '导入与迁移') {
        const langBtn = ovDialog.querySelector('#overview-language');
        if (typeof langBtn.onclick === 'function') langBtn.onclick();
        else langBtn.click();
        migBtn = ovDialog.querySelector('#overview-migrate[data-post-setup-migration="true"]');
      }
      assert.equal(migBtn.textContent, 'Import and Migration');

      // 3. Clicking opens the exact single `personal_migration` component directly
      if (typeof migBtn.onclick === 'function') migBtn.onclick();
      else migBtn.click();
      assert.ok(ovDialog.querySelector('[data-overview-migration-host] [data-personal-migration]'));
    } finally {
      overview.dispose();
    }
  });
});

test('Capability Center and Library contain NO import/migration trigger UI', async () => {
  const dom = createTestDom({ lang: 'zh-CN', theme: 'light', viewportWidth: 1280 });
  await withGlobals(dom, async () => {
    const bus = new Map();
    const ctx = {
      root: dom.root,
      auth: { authenticated: true, principal: 'owner', profile: 'default' },
      ui: { toast() {} },
      on: (n, f) => {
        if (!bus.has(n)) bus.set(n, new Set());
        bus.get(n).add(f);
        return () => bus.get(n)?.delete(f);
      },
      emit: () => {},
      http: async () => ({ entries: [] }),
    };

    const center = mountCapabilityCenter(ctx);
    try {
      center.open({ section: 'migration' });
      await new Promise(r => setImmediate(r));
      const dialog = dom.doc.getElementById('mimi-capability-center');
      assert.equal(dialog.querySelector('[data-cap-section="migration"]'), null, 'Capability Center has NO migration tab');
      assert.equal(dialog.querySelector('[data-personal-migration]'), null, 'Capability Center mounts NO migration wizard');
      assert.equal(center.snapshot().migrationMounted, false);
      assert.equal(/导入已有环境|Import existing AI setup/.test(dialog.textContent), false);
    } finally {
      center.dispose();
    }
  });

  // Static check: no import entry injected into Library / attachments views
  const capSrc = fs.readFileSync(path.join(FRONTEND_DIR, 'web/shell/capability-center.js'), 'utf8');
  assert.equal(/personal_migration|mountPersonalMigrationView|导入已有环境/.test(capSrc), false);
});
