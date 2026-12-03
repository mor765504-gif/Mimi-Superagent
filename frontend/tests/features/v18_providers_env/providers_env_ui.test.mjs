import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  PERSONALIZATION_SLOT_ID,
  PROVIDER_GROUPS,
  SETTINGS_SECTIONS,
  bindSettingsCenterActions,
  createSettingsCenterState,
  refreshSettingsCenterState,
  registerPersonalizationMountHook,
  renderBrandIconHTML,
  renderSettingsCenterHTML,
} from '../../../web/features/settings_center/index.js';
import preferencesFeature from '../../../web/features/preferences/feature.js';
import { getConnectionsSnapshot } from '../../../web/features/connections/feature.js';
import { IDENTITY_DECOUPLING_NOTICE, getDecoupledAccountSummary } from '../../../web/features/account_auth/feature.js';
import { getCommercialSettingsSnapshot } from '../../../web/features/commercial/feature.js';
import { fetchProfileModelRouting } from '../../../web/features/mimi_profiles/feature.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, '../../..');

function createDomEnv({ lang = 'zh-CN', themeMode = 'system', colorTheme = 'mist-blue', presMode = 'normal' } = {}) {
  let document = null;
  class FakeClassList {
    constructor(el) { this.el = el; }
    add(...cls) { cls.forEach(c => c && this.el._classSet.add(c)); }
    remove(...cls) { cls.forEach(c => this.el._classSet.delete(c)); }
    toggle(c, force) {
      if (force === undefined) {
        if (this.el._classSet.has(c)) { this.el._classSet.delete(c); return false; }
        this.el._classSet.add(c); return true;
      }
      if (force) { this.el._classSet.add(c); return true; }
      this.el._classSet.delete(c); return false;
    }
    contains(c) { return this.el._classSet.has(c); }
  }

  class FakeNode extends EventTarget {
    constructor(tagName = 'div') {
      super();
      this.tagName = tagName.toUpperCase();
      this.nodeType = 1;
      this.ownerDocument = document;
      this.children = [];
      this.childNodes = this.children;
      this.parentElement = null;
      this.parentNode = null;
      this._attrs = new Map();
      this._classSet = new Set();
      this.classList = new FakeClassList(this);
      this.style = { _props: new Map(), setProperty: (k, v) => this.style._props.set(k, v), removeProperty: k => this.style._props.delete(k) };
      this.dataset = new Proxy({}, {
        get: (_t, prop) => this._attrs.get('data-' + String(prop).replace(/[A-Z]/g, m => '-' + m.toLowerCase())),
        set: (_t, prop, val) => {
          this._attrs.set('data-' + String(prop).replace(/[A-Z]/g, m => '-' + m.toLowerCase()), String(val));
          return true;
        },
        deleteProperty: (_t, prop) => {
          this._attrs.delete('data-' + String(prop).replace(/[A-Z]/g, m => '-' + m.toLowerCase()));
          return true;
        },
      });
      this._innerHTML = '';
      this._textContent = '';
      this.value = '';
      this.checked = false;
      this.disabled = false;
      this.name = '';
    }
    get id() { return this._attrs.get('id') || ''; }
    set id(v) { this.setAttribute('id', v); }
    get className() { return [...this._classSet].join(' '); }
    set className(v) {
      this._classSet = new Set(String(v || '').split(/\s+/).filter(Boolean));
      this._attrs.set('class', this.className);
    }
    get textContent() { return this._textContent + this.children.map(c => c.textContent).join(''); }
    set textContent(v) { this._textContent = String(v ?? ''); this.children = []; }
    hasAttribute(k) { return this._attrs.has(k); }
    getAttribute(k) { return this._attrs.has(k) ? this._attrs.get(k) : null; }
    setAttribute(k, v) {
      if (k === 'class') this._classSet = new Set(String(v || '').split(/\s+/).filter(Boolean));
      if (k === 'value') this.value = String(v);
      if (k === 'name') this.name = String(v);
      this._attrs.set(k, String(v));
    }
    removeAttribute(k) { this._attrs.delete(k); }
    append(...nodes) {
      for (const n of nodes) {
        if (!n || typeof n === 'string') continue;
        if (n.parentElement) n.remove();
        n.parentElement = this;
        n.parentNode = this;
        this.children.push(n);
      }
    }
    appendChild(n) { this.append(n); return n; }
    insertBefore(n, ref) {
      if (!n || typeof n === 'string') return n;
      if (n.parentElement) n.remove();
      const idx = this.children.indexOf(ref);
      n.parentElement = this;
      n.parentNode = this;
      if (idx >= 0) this.children.splice(idx, 0, n);
      else this.children.push(n);
      return n;
    }
    remove() {
      if (!this.parentElement) return;
      const idx = this.parentElement.children.indexOf(this);
      if (idx >= 0) this.parentElement.children.splice(idx, 1);
      this.parentElement = null;
      this.parentNode = null;
    }
    contains(other) {
      if (other === this) return true;
      return this.children.some(c => c.contains(other));
    }
    closest(sel) {
      let cur = this;
      while (cur) {
        if (matches(cur, sel)) return cur;
        cur = cur.parentElement;
      }
      return null;
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
    querySelectorAll(sel) {
      const parts = sel.split(',').map(s => s.trim()).filter(Boolean);
      const out = [];
      const walk = node => {
        for (const ch of node.children) {
          if (parts.some(p => matches(ch, p))) out.push(ch);
          walk(ch);
        }
      };
      walk(this);
      return out;
    }
    get innerHTML() { return this._innerHTML; }
    set innerHTML(html) {
      this._innerHTML = String(html ?? '');
      this.children = [];
      this._textContent = '';
      parseHtmlInto(this._innerHTML, this);
    }
  }

  function matches(node, selector) {
    for (const part of selector.split(/\s+/).filter(Boolean)) {
      if (!part) continue;
    }
    let s = selector.trim();
    const tagMatch = s.match(/^[a-zA-Z0-9_-]+/);
    if (tagMatch) {
      if (node.tagName.toLowerCase() !== tagMatch[0].toLowerCase()) return false;
      s = s.slice(tagMatch[0].length);
    }
    const attrRe = /\[([^\]=]+)(?:="([^"]*)")?\]/g;
    let m;
    while ((m = attrRe.exec(s)) !== null) {
      const attr = m[1];
      const expected = m[2];
      if (!node.hasAttribute(attr)) return false;
      if (expected !== undefined && node.getAttribute(attr) !== expected) return false;
    }
    const clsRe = /\.([a-zA-Z0-9_-]+)/g;
    const stripped = s.replace(/\[[^\]]+\]/g, '');
    while ((m = clsRe.exec(stripped)) !== null) {
      if (!node.classList.contains(m[1])) return false;
    }
    const idMatch = stripped.match(/#([a-zA-Z0-9_-]+)/);
    if (idMatch && node.id !== idMatch[1]) return false;
    return true;
  }

  function parseHtmlInto(html, parent) {
    const stack = [parent];
    const tokenRe = /<\/([a-zA-Z0-9-]+)>|<([a-zA-Z0-9-]+)([^>]*)>|([^<]+)/g;
    const voidTags = new Set(['input', 'img', 'br', 'hr', 'meta', 'link']);
    let tok;
    while ((tok = tokenRe.exec(html)) !== null) {
      const top = stack[stack.length - 1];
      if (tok[1]) {
        if (stack.length > 1) stack.pop();
      } else if (tok[2]) {
        const tag = tok[2].toLowerCase();
        const rawAttrs = tok[3] || '';
        const selfClose = rawAttrs.endsWith('/') || voidTags.has(tag);
        const el = new FakeNode(tag);
        const attrRe = /([a-zA-Z0-9_:-]+)(?:="([^"]*)"|='([^']*)')?/g;
        let am;
        while ((am = attrRe.exec(rawAttrs)) !== null) {
          if (am[1] === '/') continue;
          el.setAttribute(am[1], am[2] ?? am[3] ?? '');
        }
        top.append(el);
        if (!selfClose) stack.push(el);
      } else if (tok[4]) {
        const txt = tok[4].replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&').replace(/&quot;/g, '"').replace(/&#39;/g, "'");
        if (top) top._textContent += txt;
      }
    }
  }

  document = new FakeNode('document');
  document.ownerDocument = document;
  document.documentElement = new FakeNode('html');
  document.documentElement.ownerDocument = document;
  document.documentElement.lang = lang;
  document.documentElement.dataset.themeMode = themeMode;
  document.documentElement.dataset.theme = themeMode === 'dark' ? 'dark' : '';
  document.documentElement.dataset.colorTheme = colorTheme;
  document.documentElement.dataset.presentationMode = presMode;
  document.head = new FakeNode('head');
  document.body = new FakeNode('body');
  document.append(document.documentElement);
  document.documentElement.append(document.head, document.body);

  const storageMap = new Map();
  document.defaultView = {
    localStorage: {
      getItem: k => storageMap.get(k) ?? null,
      setItem: (k, v) => storageMap.set(k, String(v)),
    },
    matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
  };
  document.createElement = tag => new FakeNode(tag);
  document.getElementById = id => document.querySelector(`[id="${id}"]`);
  document.querySelector = sel => document.documentElement.querySelector(sel);
  document.querySelectorAll = sel => document.documentElement.querySelectorAll(sel);
  document.dispatchClick = target => {
    const ev = { target, preventDefault() {} };
    document.dispatchEvent(Object.assign(new Event('click'), ev));
  };
  document.dispatchSubmit = target => {
    const ev = { target, preventDefault() {} };
    document.dispatchEvent(Object.assign(new Event('submit'), ev));
  };
  return { document, body: document.body, head: document.head };
}

test('Spec 01-08: 8-section Settings IA, 3-identity decoupling, Hermes 4 groups, Codex reuse, Model Roles, Cloud PC, WPE Viewport & Confirm Dialogs', async t => {
  assert.equal(SETTINGS_SECTIONS.length, 8);
  assert.deepEqual(PROVIDER_GROUPS.map(g => g.id), ['connected', 'subscriptions', 'api_providers', 'custom_local']);

  const env = createDomEnv({ colorTheme: 'quiet-violet', themeMode: 'dark' });
  const container = env.document.createElement('div');
  env.body.append(container);

  const calls = [];
  let connected = [];
  let roles = {
    version: 0,
    roles: {
      coordinator: { role_id: 'coordinator', zh_label: '默认总控模型', en_label: 'Default Coordinator Model', provider_id: 'openai-codex', model_id: 'gpt-5.3-codex' },
      auxiliary: { role_id: 'auxiliary', zh_label: '辅助模型', en_label: 'Auxiliary Model', provider_id: 'deepseek', model_id: 'deepseek-chat' },
      worker: { role_id: 'worker', zh_label: 'Worker 模型', en_label: 'Worker Model', provider_id: 'anthropic', model_id: 'claude-sonnet-4-5' },
    },
  };
  let envs = [
    { env_id: 'local', kind: 'local', label: '本机 / This Device', status: 'ready', os_name: 'darwin', arch: 'arm64', security_tier: { tier_id: 'apple_silicon_sep', zh_label: 'Apple Silicon 安全隔区 (SEP)', en_label: 'Apple Silicon SEP' }, capabilities: { shell: true, files: true, browser: true, gui: true } },
  ];
  let activeEnvId = 'local';
  let syncState = { version: 1, active_environment_id: 'local', appearance: { theme_mode: 'dark', color_theme: 'quiet-violet', presentation_mode: 'normal', font_id: 'sys' }, last_client_surface: 'desktop_web' };

  const buildSnapshot = () => ({
    variant: 'A',
    identities: {
      decoupled: true,
      mimi_account: { signed_in: false, required_for_local_or_byok: false },
      model_providers: { connected_count: connected.length, connected_ids: connected.map(p => p.provider_id), codex_detected: true, codex_ready: true },
      execution_environments: { active_environment_id: activeEnvId, local_ready: true, cloud_pc_count: envs.filter(e => e.kind === 'cloud_pc').length, paired_device_count: 1 },
    },
    providers: {
      groups: [...PROVIDER_GROUPS],
      catalog_by_group: {
        connected,
        subscriptions: [{ provider_id: 'openai-codex', brand_icon: 'openai', zh_name: 'Codex / ChatGPT 订阅', protocol: 'codex_responses', default_model: 'gpt-5.3-codex', connected: connected.some(c => c.provider_id === 'openai-codex'), ready: connected.some(c => c.provider_id === 'openai-codex') }],
        api_providers: [{ provider_id: 'openai', brand_icon: 'openai', zh_name: 'OpenAI API', protocol: 'openai_chat', default_model: 'gpt-5', connected: connected.some(c => c.provider_id === 'openai'), ready: connected.some(c => c.provider_id === 'openai') }],
        custom_local: [{ provider_id: 'ollama', brand_icon: 'ollama', zh_name: 'Ollama 本地模型', protocol: 'ollama_native', default_model: 'qwen2.5:14b', connected: false, ready: false }],
      },
      connected_providers: connected,
      codex_auth: { detected: true, ready: true, plan_type: 'plus', email_masked: 'al***@example.com' },
    },
    model_roles: roles,
    environments: {
      active_environment_id: activeEnvId,
      environments: envs,
      local_environment: envs[0],
      cloud_environments: envs.filter(e => e.kind === 'cloud_pc'),
      paired_devices: [{ device_id: 'dev-cloud-1', label: 'My Cloud PC', algorithm: 'ecdsa-p256', key_backing: 'keychain_software_fallback', revoked: false }],
    },
    sync: syncState,
  });

  const cloud = '/api/features/desktop_target/cloud/cloud-1';
  const viewport = { width: 1280, height: 800 };
  let desktopState = { version: 'browser-ui/1', handle: 'wpe-1', generation: 1, control: 'agent', status: 'confirmed', viewport };
  const png = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 13, 73, 72, 68, 82, 0, 0, 5, 0, 0, 0, 3, 32]).toString('base64');
  Object.assign(container.ownerDocument.defaultView, { Blob, URL, setInterval, clearInterval });

  const ctx = {
    root: container,
    ui: { toast() {} },
    prototype: { get: () => 'sys' },
    http: async (url, opts = {}) => {
      calls.push({ url, method: opts.method || 'GET', body: opts.body });
      if (url === '/api/features/settings_ia') return buildSnapshot();
      if (url === '/api/features/providers/codex/reuse') {
        connected = [{ provider_id: 'openai-codex', brand_icon: 'openai', zh_name: 'Codex / ChatGPT 订阅', protocol: 'codex_responses', default_model: 'gpt-5.3-codex', connected: true, ready: true }];
        return { ok: true, catalog: buildSnapshot().providers };
      }
      if (url === '/api/features/providers/connect') {
        connected = [...connected, { provider_id: opts.body.provider_id, brand_icon: opts.body.provider_id, zh_name: opts.body.provider_id, protocol: opts.body.protocol, default_model: opts.body.model_id, connected: true, ready: true, credential_hint: 'sk-••••1234' }];
        return { ok: true, catalog: buildSnapshot().providers };
      }
      if (url.endsWith('/disconnect')) {
        connected = connected.filter(c => !url.includes(c.provider_id));
        return { ok: true, catalog: buildSnapshot().providers };
      }
      if (url === '/api/features/model_roles' && opts.method === 'PATCH') {
        roles = { version: roles.version + 1, roles: { ...roles.roles, ...opts.body.roles } };
        return roles;
      }
      if (url === '/api/features/model_roles/resolve') {
        return { role_id: opts.body.role_id, provider_id: 'openai-codex', model_id: 'gpt-5.3-codex', auth_source: 'codex_auth_reuse', used_fallback: false };
      }
      if (url === '/api/features/environments/cloud/import') {
        envs = [...envs, { env_id: 'cloud-1', kind: 'cloud_pc', label: 'ubuntu@cloud.test', status: 'imported', os_name: 'linux', arch: 'x86_64', security_tier: { tier_id: 'standard_vps', zh_label: '标准云主机 (VPS)' }, capabilities: { shell: true, files: true, browser: false, gui: true } }];
        return { ok: true };
      }
      if (url === cloud + '/install' && opts.method === 'POST') {
        envs[1] = { ...envs[1], status: 'ready', install_job_id: 'inst-1' };
        return { ok: true };
      }
      if (url === cloud + '/viewport' && !opts.method) {
        return { env_id: 'cloud-1', session_id: 'sess-wpe', lease_id: 'lease-wpe', supported: true,
          transport: 'wpe-viewport', stream_protocol: 'selkies/1', viewport_kind: 'wpe_browser_viewport',
          full_desktop_available: false, metrics: { display_present: true } };
      }
      if (url.startsWith(cloud + '/browser/')) {
        const { body, session_id, lease_id } = opts.body;
        assert.equal(opts.method, 'POST');
        assert.equal(session_id, 'sess-wpe');
        assert.equal(lease_id, 'lease-wpe');
        const operation = url.slice((cloud + '/browser/').length);
        if (operation === 'open') {
          assert.deepEqual(body, { session_id });
          return desktopState;
        }
        assert.equal(body.handle, desktopState.handle);
        assert.equal(body.generation, desktopState.generation);
        if (operation === 'pointer-events') {
          // Leave the subscription pending until takeover cancels it.
          return new Promise(resolve => opts.signal.addEventListener('abort', resolve, { once: true }));
        }
        if (operation === 'frame') return { state: desktopState, frame: { mime: 'image/png', data_base64: png, ...viewport } };
        if (operation === 'takeover') return (desktopState = { ...desktopState, control: 'self', generation: 2 });
        if (operation === 'input') return desktopState;
        if (operation === 'disconnect') return { released: true };
        assert.fail(`unexpected viewport operation ${operation}`);
      }
      if (url === '/api/features/settings_ia/sync' && opts.method === 'POST') {
        syncState = { ...syncState, version: syncState.version + 1 };
        return { ok: true, sync: syncState };
      }
      return {};
    },
  };

  const state = createSettingsCenterState();
  const render = () => {
    container.innerHTML = renderSettingsCenterHTML(state, { en: false, colorTheme: 'quiet-violet', themeMode: 'dark' });
  };
  const binding = bindSettingsCenterActions(container, ctx, state, render);
  t.after(() => binding.dispose());
  await refreshSettingsCenterState(ctx, state, render);

  // Verify [data-settings-variant="A"], 8 sections, 3-identity bar, Personalization slot
  assert.ok(container.querySelector('[data-settings-variant="A"]'));
  assert.equal(container.querySelectorAll('[data-sc-section]').length, 8);
  assert.ok(container.querySelector('[data-sc-identities]'));
  assert.ok(container.querySelector(`[data-settings-slot="${PERSONALIZATION_SLOT_ID}"]`));

  // Switch active nav tab -> hides non-selected sections cleanly
  await binding.handleClick({ target: container.querySelector('[data-sc-act="nav-section"][data-section="providers"]') });
  assert.equal(container.querySelector('[data-sc-section="providers"]').hasAttribute('hidden'), false);
  assert.equal(container.querySelector('[data-sc-section="account"]').hasAttribute('hidden'), true);
  await binding.handleClick({ target: container.querySelector('[data-sc-act="nav-section"][data-section="all"]') });

  // Reuse Codex Auth
  await binding.handleClick({ target: container.querySelector('[data-sc-act="reuse-codex"]') });
  assert.equal(state.providers.connected_providers.length, 1);

  // Connect BYOK via form submit
  const form = container.querySelector('[data-sc-form="connect-provider"]');
  form.querySelector('input[name="provider_id"]').value = 'openai';
  form.querySelector('input[name="model_id"]').value = 'gpt-5';
  form.querySelector('input[name="api_key"]').value = 'sk-test-12345678';
  await binding.handleSubmit({ target: form });
  assert.equal(state.providers.connected_providers.length, 2);

  // High-risk disconnect requires independent confirm dialog before executing
  await binding.handleClick({ target: container.querySelector('[data-sc-act="confirm-disconnect-provider"][data-provider-id="openai"]') });
  assert.ok(container.querySelector('[data-sc-confirm-dialog="remove_provider"]'));
  assert.equal(state.providers.connected_providers.length, 2, 'Must NOT disconnect before user confirms dialog');
  await binding.handleClick({ target: container.querySelector('[data-sc-act="confirm-execute"]') });
  assert.equal(state.providers.connected_providers.length, 1);

  // Model roles save & verify route
  await binding.handleClick({ target: container.querySelector('[data-sc-act="save-model-roles"]') });
  await binding.handleClick({ target: container.querySelector('[data-sc-act="resolve-role"][data-role-id="coordinator"]') });
  assert.ok(container.querySelector('[data-sc-resolved-route]'));

  // Cloud PC import -> install -> remote desktop -> input readback
  const cloudForm = container.querySelector('[data-sc-form="import-cloud"]');
  cloudForm.querySelector('input[name="host"]').value = 'cloud.test';
  cloudForm.querySelector('input[name="username"]').value = 'ubuntu';
  cloudForm.querySelector('input[name="known_hosts_path"]').value = '/tmp/kh';
  await binding.handleSubmit({ target: cloudForm });
  assert.ok(container.querySelector('[data-sc-env="cloud-1"]'));

  await binding.handleClick({ target: container.querySelector('[data-sc-act="install-cloud"][data-env-id="cloud-1"]') });
  await binding.handleClick({ target: container.querySelector('[data-sc-act="open-desktop"][data-env-id="cloud-1"]') });
  const remote = container.querySelector('[data-sc-remote-desktop="cloud-1"]');
  assert.equal(remote?.getAttribute('data-sc-viewport-kind'), 'wpe_browser_viewport');
  const preview = remote.querySelector('[data-sc-wpe-viewport]');
  assert.ok(preview);
  const flush = () => new Promise(resolve => setImmediate(resolve));
  await flush();
  const image = preview.querySelector('.brw-canvas');
  assert.equal(preview.dataset.brwState, 'agent');
  assert.match(image.src, /^blob:/);

  preview.querySelector('.brw-btn-take').dispatchEvent(new Event('click'));
  await flush();
  assert.equal(preview.dataset.brwState, 'self');
  const takeoverFrame = image.src;
  assert.match(takeoverFrame, /^blob:/);
  image.getBoundingClientRect = () => ({ left: 0, top: 0, ...viewport });
  image.dispatchEvent(Object.assign(new Event('click'), { clientX: 250, clientY: 140 }));
  await flush();
  assert.deepEqual(calls.filter(call => call.url === cloud + '/browser/input'), [{
    url: cloud + '/browser/input', method: 'POST',
    body: { session_id: 'sess-wpe', lease_id: 'lease-wpe', body: { handle: 'wpe-1', generation: 2, kind: 'click', x: 250, y: 140 } },
  }]);
  assert.deepEqual(calls.filter(call => call.url === cloud + '/browser/frame').at(-1)?.body.body,
    { handle: 'wpe-1', generation: 2 }, 'input must receive a confirmed frame for the active lease');
  assert.match(image.src, /^blob:/);
  assert.notEqual(image.src, takeoverFrame);
  await binding.handleClick({ target: remote.querySelector('[data-sc-act="close-desktop"]') });
  assert.equal(container.querySelector('[data-sc-wpe-viewport]'), null);
  assert.equal(state.environments.activeDesktop, null);
  assert.deepEqual(calls.filter(call => call.url === cloud + '/browser/disconnect'), [{
    url: cloud + '/browser/disconnect', method: 'POST',
    body: { session_id: 'sess-wpe', lease_id: 'lease-wpe', body: { handle: 'wpe-1', generation: 2 } },
  }]);

  // Cross-client sync
  await binding.handleClick({ target: container.querySelector('[data-sc-act="sync-config"]') });
  assert.equal(state.sync.version, 2);

  // Check feature hooks/exports
  assert.equal(typeof getConnectionsSnapshot, 'function');
  assert.equal(getDecoupledAccountSummary({ authenticated: false }).requiredForLocalOrByok, false);
  assert.ok(IDENTITY_DECOUPLING_NOTICE.en.includes('without signing in'));
  assert.equal(getCommercialSettingsSnapshot({ loaded: true }).loaded, true);
  assert.equal(typeof fetchProfileModelRouting, 'function');

});

test('Personalization mount slot hook + zero eager fetch on preferences mount', async () => {
  const env = createDomEnv();
  const app = env.document.createElement('div');
  app.id = 'app';
  const pBody = env.document.createElement('div');
  pBody.id = 'p-body';
  const prefBtn = env.document.createElement('button');
  prefBtn.setAttribute('data-act', 'pref');
  pBody.append(prefBtn);
  app.append(pBody);
  env.body.append(app);

  let mountedSlotEl = null;
  const unregister = registerPersonalizationMountHook((_ctx, slotEl) => {
    mountedSlotEl = slotEl;
    slotEl.setAttribute('data-track4-mounted', 'true');
  });

  const requestedUrls = [];
  const listeners = new Map();
  const values = { FONT: 'sys', FONTS: [{ id: 'sys' }], PREFS: [{ id: 'p1', on: false }, { id: 'p2', on: false }, { id: 'p3', on: false }], panelSub: 'settings' };
  const ctx = {
    root: app,
    auth: { authenticated: true, principal: 'u1', profile: { display_name: 'Tester' } },
    hostFeatures: ['providers_env'],
    prototype: { get: k => values[k], set: (k, v) => { values[k] = v; }, call: () => {} },
    http: async url => {
      requestedUrls.push(url);
      if (url === '/api/features/preferences') return { version: 1, consumers: {}, values: { off_peak_browsing_enabled: false, auto_collect_follow_enabled: false, proactive_suggestions_enabled: false } };
      if (url === '/api/features/settings_ia') return createSettingsCenterState();
      return {};
    },
    ui: { toast() {} },
    on: (name, fn) => {
      if (!listeners.has(name)) listeners.set(name, new Set());
      listeners.get(name).add(fn);
      return () => listeners.get(name)?.delete(fn);
    },
    emit: (name, detail) => { for (const fn of listeners.get(name) || []) fn(detail); },
  };

  const stop = await preferencesFeature.mount(ctx);
  try {
    assert.deepEqual(requestedUrls, ['/api/features/preferences'], 'Zero eager settings_ia fetches on mount');
    ctx.emit('shell:render-panel', { panelSub: 'settings' });
    await new Promise(r => setTimeout(r, 15));
    assert.ok(requestedUrls.includes('/api/features/settings_ia'));
    assert.ok(mountedSlotEl);
    assert.equal(mountedSlotEl.getAttribute('data-track4-mounted'), 'true');
    assert.ok(env.head.querySelector('link[data-settings-center-css]'));
  } finally {
    unregister();
    stop();
  }
});

test('Spec 08 & Brand SVGs: settings.css 4-theme/glass/44pt rules & manifest-registered brand SVGs', () => {
  const css = fs.readFileSync(path.join(FRONTEND_DIR, 'web/features/settings_center/settings.css'), 'utf8');
  assert.match(css, /\[data-settings-variant="A"\]/);
  assert.match(css, /--sc-row-height:\s*44px/);
  assert.match(css, /:root\[data-theme="dark"\][\s\S]*#000000/);
  assert.match(css, /:root\[data-color-theme="quiet-violet"\][\s\S]*#72246C/);
  assert.match(css, /backdrop-filter:\s*blur/);
  assert.match(css, /prefers-reduced-transparency:\s*reduce/);
  assert.match(css, /@media\s*\(max-width:\s*639px\)/);

  const manifest = JSON.parse(fs.readFileSync(path.join(FRONTEND_DIR, 'web/assets/icons/manifest.json'), 'utf8'));
  for (const brandId of ['ollama', 'lmstudio', 'nous', 'aliyun', 'aws', 'digitalocean', 'hetzner', 'volcengine']) {
    assert.ok(manifest.brand[brandId], `${brandId} registered in manifest.json`);
    const svgPath = path.join(FRONTEND_DIR, 'web/assets/icons/brand', `${brandId}.svg`);
    assert.ok(fs.existsSync(svgPath), `${brandId}.svg exists`);
    const svg = fs.readFileSync(svgPath, 'utf8');
    assert.match(svg, /<svg[^>]+viewBox="0 0 24 24"/);
    assert.equal(/<script|foreignObject|\son[a-z]+\s*=|javascript:/i.test(svg), false, `${brandId}.svg must be strictly sanitized`);
    assert.ok(renderBrandIconHTML(brandId).includes(`/web/assets/icons/brand/${brandId}.svg`));
  }
});

test('WP-1B: settings.css drawer typography/sticky-nav/switch rules and target_role mention menu cleanup', async () => {
  const css = fs.readFileSync(path.join(FRONTEND_DIR, 'web/features/settings_center/settings.css'), 'utf8');
  assert.match(css, /\.sc-nav-glass\s*\{[^}]*z-index:\s*8/);
  assert.match(css, /\.sc-nav-glass\s*\{[^}]*margin:\s*0\s+-4px\s+10px/);
  assert.match(css, /\.v18-pers-item\s*\{[^}]*flex-direction:\s*column/);
  assert.match(css, /\.v18-pers-head\s*\{[^}]*flex-wrap:\s*wrap/);
  assert.match(css, /\.v18-pers-pill\s*\{[^}]*white-space:\s*nowrap/);
  assert.match(css, /\.v18-choice-btn\[role="switch"\][\s\S]*white-space:\s*nowrap/);
  assert.match(css, /\.v18-choice-btn\[role="switch"\][\s\S]*word-break:\s*keep-all/);
  assert.match(css, /\.today\s+\[data-settings-variant="A"\]\s+\.sc-identities-bar/);
  assert.match(css, /\.today\s+\[data-settings-variant="A"\]\s+\.sc-row[\s\S]*flex-direction:\s*column/);
  assert.equal(/overflow-wrap:\s*anywhere/.test(css), false);

  const { default: targetRoleFeature } = await import('../../../web/features/target_role/feature.js');
  const env = createDomEnv({ lang: 'zh-CN' });
  const prevDoc = globalThis.document;
  globalThis.document = env.document;
  const app = env.document.createElement('div');
  const thread = env.document.createElement('div');
  const input = env.document.createElement('textarea');
  const btn = env.document.createElement('button');
  app.append(thread, input, btn);
  env.body.append(app);

  let openedHtml = '';
  let seatMarkCalls = 0;
  const protoValues = { view: 'mimi', BOTS: [], THREADS: {}, GROUPS: [], SEATS: [] };
  const ctx = {
    root: app,
    slots: { thread, input },
    auth: { authenticated: true, principal: 'u1', profile: { display_name: 'Tester' } },
    http: async url => {
      if (url.endsWith('/sessions')) return { data: [] };
      if (url.endsWith('/targets')) {
        return {
          version: 'v1',
          seats: [
            { seat_id: 'mimi', name: '秘秘', available: false, reason: 'Seat has no trusted runtime role binding' },
            { seat_id: 'c0', name: '总控', available: true, model_id: 'gpt-5.4' },
          ],
        };
      }
      if (url.endsWith('/items')) return { items: [] };
      return {};
    },
    prototype: {
      get: k => protoValues[k],
      set: (k, v) => { protoValues[k] = v; },
      call: (name, ...args) => {
        if (name === 'seatMark') { seatMarkCalls += 1; return '<svg></svg>'; }
        if (name === 'openMenu') { openedHtml = args[1] || ''; }
        return '';
      },
    },
    ui: { toast() {} },
    on: () => () => {},
    emit() {},
  };

  const unmount = await targetRoleFeature.mount(ctx);
  try {
    await targetRoleFeature.actions['mention-menu']({ element: btn }, ctx);
    assert.equal(seatMarkCalls, 0, 'mention-menu must not call seatMark for @ rows');
    assert.equal(openedHtml.includes('class="mk"'), false, 'mention-menu must omit .mk seat icon');
    assert.equal(openedHtml.includes('Seat has no trusted'), false, 'diagnostic seat reason must not leak');
    assert.match(openedHtml, /<button role="menuitem" data-act="mention" data-id="mimi"><span>秘秘<\/span><small>待配置角色<\/small><\/button>/);
    assert.match(openedHtml, /<button role="menuitem" data-act="mention" data-id="c0"><span>总控<\/span><small>gpt-5\.4<\/small><\/button>/);

    env.document.documentElement.lang = 'en';
    await targetRoleFeature.actions['mention-menu']({ element: btn }, ctx);
    assert.match(openedHtml, /<small>Unassigned<\/small>/);
  } finally {
    unmount();
    globalThis.document = prevDoc;
  }
});
