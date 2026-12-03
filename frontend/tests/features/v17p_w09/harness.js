// V17P-W09 Shared Test Harness (DOM parser + Stateful `/api/features/plugins/*` Simulator
// backed by W02 frozen contracts in `runtime/plugin-host/contracts/index.mjs`).

import {
  CONTRACT_VERSION,
  PluginContractError,
  assertNoModelAuthorityClaims,
  assertRuntimeStateConsistent,
  computePlanDigest,
  evaluateReadiness,
  validateApplyResult,
  validateInstallPlan,
  validatePlanForApply,
} from '../../../../runtime/plugin-host/contracts/index.mjs';

const VOID_TAGS = new Set(['area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr']);

function decodeEntities(str) {
  return String(str ?? '')
    .replace(/&#39;/g, "'")
    .replace(/&quot;/g, '"')
    .replace(/&gt;/g, '>')
    .replace(/&lt;/g, '<')
    .replace(/&amp;/g, '&');
}

function toCamelDatasetKey(attrName) {
  return attrName
    .slice(5)
    .replace(/-([a-z0-9])/gi, (_, ch) => ch.toUpperCase());
}

function matchesSingleSelector(el, rawSel) {
  if (!el || el.nodeType !== 1) return false;
  let sel = rawSel.trim();
  if (!sel) return false;

  const attrPattern = /\[([a-zA-Z0-9_:-]+)(?:="([^"]*)")?\]/g;
  const attrChecks = [];
  sel = sel.replace(attrPattern, (_, name, val) => {
    attrChecks.push({ name, val });
    return '';
  });

  let tagPart = sel;
  const classes = [];
  let idCheck = null;

  if (tagPart.includes('#')) {
    const [before, rest] = tagPart.split('#');
    tagPart = before;
    const dotIdx = rest.indexOf('.');
    if (dotIdx === -1) idCheck = rest;
    else {
      idCheck = rest.slice(0, dotIdx);
      classes.push(...rest.slice(dotIdx + 1).split('.').filter(Boolean));
    }
  } else if (tagPart.includes('.')) {
    const parts = tagPart.split('.');
    tagPart = parts[0];
    classes.push(...parts.slice(1).filter(Boolean));
  }

  if (tagPart && tagPart !== '*' && el.tagName !== tagPart.toUpperCase()) return false;
  if (idCheck !== null && el.id !== idCheck) return false;
  if (classes.length > 0) {
    const elClasses = new Set(String(el.className || '').split(/\s+/).filter(Boolean));
    if (classes.some(c => !elClasses.has(c))) return false;
  }
  for (const { name, val } of attrChecks) {
    if (!el.hasAttribute(name)) return false;
    if (val !== undefined && el.getAttribute(name) !== val) return false;
  }
  return true;
}

function matchesSelectorChain(el, selector) {
  const groups = selector.split(',').map(s => s.trim()).filter(Boolean);
  return groups.some(group => {
    const parts = group.split(/\s+/).filter(Boolean);
    let curr = el;
    if (!matchesSingleSelector(curr, parts[parts.length - 1])) return false;
    for (let i = parts.length - 2; i >= 0; i -= 1) {
      let ancestor = curr.parentNode;
      while (ancestor && !matchesSingleSelector(ancestor, parts[i])) {
        ancestor = ancestor.parentNode;
      }
      if (!ancestor) return false;
      curr = ancestor;
    }
    return true;
  });
}

class MiniElement {
  constructor(tagName, ownerDocument) {
    this.nodeType = 1;
    this.tagName = String(tagName || 'DIV').toUpperCase();
    this.nodeName = this.tagName;
    this.ownerDocument = ownerDocument;
    this.parentNode = null;
    this.childNodes = [];
    this.attrs = new Map();
    this.dataset = {};
    this.listeners = new Map();
    this.style = {};
    this._value = undefined;
    this._checked = false;
    this.open = false;
    this.inert = false;
  }

  get children() {
    return this.childNodes.filter(n => n.nodeType === 1);
  }

  get id() {
    return this.attrs.get('id') || '';
  }

  set id(v) {
    this.setAttribute('id', v);
  }

  get className() {
    return this.attrs.get('class') || '';
  }

  set className(v) {
    this.setAttribute('class', v);
  }

  get disabled() {
    return this.attrs.has('disabled');
  }

  set disabled(v) {
    if (v) this.setAttribute('disabled', '');
    else this.removeAttribute('disabled');
  }

  get checked() {
    return Boolean(this._checked);
  }

  set checked(v) {
    this._checked = Boolean(v);
    if (this._checked) this.attrs.set('checked', '');
    else this.attrs.delete('checked');
  }

  get value() {
    if (this._value !== undefined) return this._value;
    if (this.tagName === 'TEXTAREA') return this.textContent;
    if (this.tagName === 'SELECT') {
      const opts = this.querySelectorAll('option');
      const sel = opts.find(o => o.hasAttribute('selected')) || opts[0];
      return sel ? (sel.getAttribute('value') ?? sel.textContent) : '';
    }
    return this.attrs.get('value') ?? '';
  }

  set value(v) {
    this._value = String(v ?? '');
  }

  get textContent() {
    return this.childNodes.map(c => (c.nodeType === 3 ? c.data : c.textContent)).join('');
  }

  set textContent(v) {
    this.childNodes = [];
    if (v !== '' && v !== null && v !== undefined) {
      this.childNodes.push({ nodeType: 3, nodeName: '#text', data: String(v), parentNode: this });
    }
  }

  get innerHTML() {
    return this._rawHtml ?? this.textContent;
  }

  set innerHTML(html) {
    this._rawHtml = String(html ?? '');
    this.childNodes = [];
    parseHtmlFragment(this._rawHtml, this.ownerDocument, this);
  }

  setAttribute(name, value) {
    const k = String(name);
    const v = String(value ?? '');
    this.attrs.set(k, v);
    if (k.startsWith('data-')) {
      this.dataset[toCamelDatasetKey(k)] = v;
    }
    if (k === 'checked') this._checked = true;
    if (k === 'value' && this._value === undefined) this._value = v;
  }

  getAttribute(name) {
    return this.attrs.has(name) ? this.attrs.get(name) : null;
  }

  hasAttribute(name) {
    return this.attrs.has(name);
  }

  removeAttribute(name) {
    this.attrs.delete(name);
    if (name.startsWith('data-')) {
      delete this.dataset[toCamelDatasetKey(name)];
    }
    if (name === 'checked') this._checked = false;
  }

  append(...nodes) {
    for (const node of nodes) {
      if (!node) continue;
      node.parentNode = this;
      this.childNodes.push(node);
    }
  }

  prepend(...nodes) {
    for (let i = nodes.length - 1; i >= 0; i -= 1) {
      const node = nodes[i];
      if (!node) continue;
      node.parentNode = this;
      this.childNodes.unshift(node);
    }
  }

  remove() {
    if (!this.parentNode) return;
    const idx = this.parentNode.childNodes.indexOf(this);
    if (idx !== -1) this.parentNode.childNodes.splice(idx, 1);
    this.parentNode = null;
  }

  contains(target) {
    let curr = target;
    while (curr) {
      if (curr === this) return true;
      curr = curr.parentNode;
    }
    return false;
  }

  closest(selector) {
    let curr = this;
    while (curr && curr.nodeType === 1) {
      if (matchesSelectorChain(curr, selector)) return curr;
      curr = curr.parentNode;
    }
    return null;
  }

  querySelectorAll(selector) {
    const results = [];
    const walk = node => {
      for (const child of node.childNodes || []) {
        if (child.nodeType === 1) {
          if (matchesSelectorChain(child, selector)) results.push(child);
          walk(child);
        }
      }
    };
    walk(this);
    return results;
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }

  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type).add(fn);
  }

  removeEventListener(type, fn) {
    this.listeners.get(type)?.delete(fn);
  }

  dispatchEvent(event) {
    const evt = {
      type: event.type,
      target: event.target || this,
      key: event.key,
      bubbles: event.bubbles !== false,
      defaultPrevented: false,
      stopped: false,
      preventDefault() { this.defaultPrevented = true; },
      stopPropagation() { this.stopped = true; },
    };
    let curr = this;
    while (curr) {
      const set = curr.listeners?.get(evt.type);
      if (set) {
        for (const fn of [...set]) fn(evt);
      }
      if (!evt.bubbles || evt.stopped) break;
      curr = curr.parentNode || (curr !== this.ownerDocument ? this.ownerDocument : null);
    }
    return !evt.defaultPrevented;
  }

  click() {
    if (this.disabled) return;
    if (this.tagName === 'INPUT' && this.getAttribute('type') === 'checkbox') {
      this.checked = !this.checked;
      this.dispatchEvent({ type: 'change', target: this, bubbles: true });
    }
    this.dispatchEvent({ type: 'click', target: this, bubbles: true });
  }

  showModal() {
    this.open = true;
    this.setAttribute('open', '');
  }

  close() {
    this.open = false;
    this.removeAttribute('open');
  }
}

function parseAttributes(attrText, element) {
  const attrRe = /([a-zA-Z0-9_:-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+)))?/g;
  let match;
  while ((match = attrRe.exec(attrText)) !== null) {
    const [, rawName, dVal, sVal, bareVal] = match;
    const val = dVal !== undefined ? decodeEntities(dVal)
      : sVal !== undefined ? decodeEntities(sVal)
        : bareVal !== undefined ? decodeEntities(bareVal)
          : '';
    element.setAttribute(rawName, val);
  }
}

function parseHtmlFragment(html, doc, rootParent) {
  const stack = [rootParent];
  const tokenRe = /<!--[\s\S]*?-->|<\/([a-zA-Z0-9-]+)\s*>|<([a-zA-Z0-9-]+)((?:[^>"']|"[^"]*"|'[^']*')*?)(\/?)>|([^<]+)/g;
  let match;
  while ((match = tokenRe.exec(html)) !== null) {
    const [, closeTag, openTag, attrStr, selfClose, textChunk] = match;
    const currentParent = stack[stack.length - 1];
    if (closeTag) {
      const upper = closeTag.toUpperCase();
      for (let i = stack.length - 1; i >= 1; i -= 1) {
        if (stack[i].tagName === upper) {
          stack.length = i;
          break;
        }
      }
    } else if (openTag) {
      const el = new MiniElement(openTag, doc);
      parseAttributes(attrStr || '', el);
      el.parentNode = currentParent;
      currentParent.childNodes.push(el);
      const lower = openTag.toLowerCase();
      if (!selfClose && !VOID_TAGS.has(lower)) {
        stack.push(el);
      }
    } else if (textChunk !== undefined) {
      const decoded = decodeEntities(textChunk);
      currentParent.childNodes.push({
        nodeType: 3,
        nodeName: '#text',
        data: decoded,
        parentNode: currentParent,
      });
    }
  }
  return rootParent.childNodes;
}

export function createTestDom({ lang = 'en', theme = 'light', viewportWidth = 1280 } = {}) {
  const docListeners = new Map();
  const doc = {
    nodeType: 9,
    listeners: docListeners,
    activeElement: null,
    defaultView: {
      innerWidth: viewportWidth,
      innerHeight: 820,
    },
    documentElement: null,
    body: null,
    createElement(tag) {
      return new MiniElement(tag, doc);
    },
    addEventListener(type, fn) {
      if (!docListeners.has(type)) docListeners.set(type, new Set());
      docListeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      docListeners.get(type)?.delete(fn);
    },
    dispatchEvent(event) {
      const set = docListeners.get(event.type);
      if (set) {
        for (const fn of [...set]) fn(event);
      }
    },
    querySelectorAll(sel) {
      return doc.body.querySelectorAll(sel);
    },
    querySelector(sel) {
      return doc.body.querySelector(sel);
    },
  };

  const htmlEl = new MiniElement('html', doc);
  htmlEl.lang = lang;
  htmlEl.setAttribute('lang', lang);
  htmlEl.setAttribute('data-theme', theme);
  Object.defineProperty(htmlEl, 'lang', {
    get() { return this.getAttribute('lang') || 'zh'; },
    set(v) { this.setAttribute('lang', v); },
  });
  doc.documentElement = htmlEl;

  const body = new MiniElement('body', doc);
  htmlEl.append(body);
  doc.body = body;

  const root = new MiniElement('div', doc);
  root.id = 'app';
  const head = new MiniElement('header', doc);
  head.className = 'head';
  const tools = new MiniElement('div', doc);
  tools.className = 'tools';
  head.append(tools);
  root.append(head);
  body.append(root);

  // Existing Capability Center Dialog container (never a second standalone store!)
  const capDialog = new MiniElement('dialog', doc);
  capDialog.id = 'mimi-capability-center';
  capDialog.className = 'cap-center';
  capDialog.showModal();
  const pluginSlot = new MiniElement('div', doc);
  pluginSlot.setAttribute('data-cap-plugin-slot', '');
  capDialog.append(pluginSlot);
  body.append(capDialog);

  return {
    doc,
    root,
    body,
    capDialog,
    pluginSlot,
    setTheme(nextTheme) {
      htmlEl.setAttribute('data-theme', nextTheme);
    },
    setLang(nextLang) {
      htmlEl.lang = nextLang;
      doc.dispatchEvent({ type: 'mimi:language' });
    },
    setViewport(width) {
      doc.defaultView.innerWidth = width;
    },
  };
}

/**
 * Stateful `/api/features/plugins/*` test backend enforcing W02 frozen contracts.
 */
export function createStatefulPluginBackend() {
  const marketCatalog = new Map([
    [
      'acme.mcp-weather',
      {
        schema_version: CONTRACT_VERSION,
        plugin_id: 'acme.mcp-weather',
        package_name: '@acme/mcp-weather',
        name: 'Acme Weather MCP',
        description: 'Read-only weather forecast MCP stdio server',
        version: '1.2.0',
        available_updates: {
          '1.3.0': {
            version: '1.3.0',
            source_ref: {
              kind: 'npm',
              package_name: '@acme/mcp-weather',
              digest: 'sha256:1313131313131313131313131313131313131313131313131313131313131313',
              registry: 'https://registry.npmjs.org',
            },
          },
        },
        publisher: 'acme-labs',
        source_kind: 'npm',
        source_ref: {
          kind: 'npm',
          package_name: '@acme/mcp-weather',
          digest: 'sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
          registry: 'https://registry.npmjs.org',
        },
        runtime_kind: 'mcp',
        platforms: ['darwin-arm64', 'linux-x64'],
        engines_dsh: '>=0.2.3-alpha.2 <0.3.0',
        requires_build_script: false,
        required_grants: ['tool.invoke', 'network.egress'],
        credential_refs: [
          {
            ref_id: 'acme.weather.api',
            provider: 'acme-weather',
            auth_mode: 'api_key_ref',
            scopes: ['forecast.read'],
            required: false,
          },
        ],
        config_schema: {
          type: 'object',
          properties: {
            units: { type: 'string', description: 'metric or imperial', default: 'metric' },
            cache_ttl_sec: { type: 'integer', description: 'Cache seconds', default: 300 },
          },
        },
        capabilities: [
          {
            raw_name: 'weather.get_forecast',
            display_alias: 'Weather Forecast',
            kind: 'tool',
            description: 'Fetch forecast by city',
            input_schema: { type: 'object', properties: { city: { type: 'string' } }, required: ['city'] },
            required: true,
            mutating: false,
          },
        ],
        compatibility: {
          compatible: true,
          status: 'compatible',
          engines_dsh: '>=0.2.3-alpha.2 <0.3.0',
          reasons: [],
        },
      },
    ],
    [
      'dsh.community-sample',
      {
        schema_version: CONTRACT_VERSION,
        plugin_id: 'dsh.community-sample',
        package_name: '@deepseek-community/cordis-graph',
        name: 'DSH Cordis Graph Inspector',
        description: 'Pinned community DSH native Cordis plugin with lifecycle build step',
        version: '0.2.3-alpha.2',
        available_updates: {
          '0.2.4': {
            version: '0.2.4',
            source_ref: {
              kind: 'git',
              url: 'https://github.com/deepseek-ai/dsh-community-plugin',
              commit: '9999999999999999999999999999999999999999',
              path: 'packages/sample-plugin',
            },
          },
        },
        publisher: 'deepseek-community',
        source_kind: 'git',
        source_ref: {
          kind: 'git',
          url: 'https://github.com/deepseek-ai/dsh-community-plugin',
          commit: '4b399c39a6d1479cd84ca591b4d7c88e24d38a96',
          path: 'packages/sample-plugin',
        },
        runtime_kind: 'dsh-native',
        platforms: ['darwin-arm64', 'linux-x64'],
        engines_dsh: '>=0.2.3-alpha.2 <0.3.0',
        requires_build_script: true,
        required_grants: ['tool.invoke', 'ui.render', 'build.script'],
        credential_refs: [
          {
            ref_id: 'partner.calendar.oauth',
            provider: 'partner-oauth',
            auth_mode: 'oauth',
            scopes: ['graph.readonly'],
            required: false,
          },
        ],
        config_schema: {
          type: 'object',
          properties: {
            max_depth: { type: 'integer', description: 'Max graph traversal depth', default: 4 },
          },
        },
        capabilities: [
          {
            raw_name: 'cordis.inspect_graph',
            display_alias: 'Inspect Graph',
            kind: 'tool',
            description: 'Inspect service dependency graph',
            input_schema: { type: 'object', properties: { target: { type: 'string' } }, required: ['target'] },
            required: true,
            mutating: false,
          },
        ],
        dependencies: { cordis: '^4.0.0' },
        compatibility: {
          compatible: true,
          status: 'compatible',
          engines_dsh: '>=0.2.3-alpha.2 <0.3.0',
          reasons: [],
        },
      },
    ],
    [
      'dsh.future-linux-only',
      {
        schema_version: CONTRACT_VERSION,
        plugin_id: 'dsh.future-linux-only',
        package_name: '@example/future-linux-only',
        name: 'Future Linux Native Bundle',
        description: 'Incompatible DSH engine & platform bundle',
        version: '9.0.0',
        publisher: 'third-party',
        source_kind: 'npm',
        source_ref: {
          kind: 'npm',
          package_name: '@example/future-linux-only',
          digest: 'sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb',
        },
        runtime_kind: 'dsh-native',
        platforms: ['linux-x64'],
        engines_dsh: '>=0.9.0',
        requires_build_script: false,
        required_grants: ['tool.invoke'],
        credential_refs: [],
        capabilities: [
          {
            raw_name: 'future.noop',
            kind: 'tool',
            input_schema: { type: 'object' },
          },
        ],
        compatibility: {
          compatible: false,
          status: 'incompatible',
          engines_dsh: '>=0.9.0',
          reasons: [
            {
              code: 'incompatible_dsh_engine',
              field: 'engines.dsh',
              expected: '>=0.9.0',
              actual: '0.2.3-alpha.2',
              message: 'engines.dsh requires ">=0.9.0", host dshVersion is "0.2.3-alpha.2"',
            },
            {
              code: 'incompatible_platform',
              field: 'platforms',
              expected: 'linux-x64',
              actual: 'darwin-arm64',
              message: 'platform mismatch: requires linux-x64, host is darwin-arm64',
            },
          ],
        },
      },
    ],
  ]);

  const installations = new Map();
  const requestsLog = [];
  const pendingInvocations = new Map();
  let marketMode = 'ok';
  let probeShouldFail = false;
  let availableUpdatesEnabled = false;

  const availableCredentialRefs = [
    {
      ref_id: 'partner.calendar.oauth',
      provider: 'partner-oauth',
      auth_mode: 'oauth',
      scopes: ['graph.readonly'],
      required: false,
    },
    {
      ref_id: 'acme.weather.api',
      provider: 'acme-weather',
      auth_mode: 'api_key_ref',
      scopes: ['forecast.read'],
      required: false,
    },
  ];

  function serializeInstalled(rec) {
    const evidence = {
      package_state: rec.package_state,
      enabled: rec.enabled,
      compatible: rec.compatibility.compatible,
      active_grant: rec.active_grant,
      healthy_probe: rec.healthy_probe,
      callable_capabilities: rec.callable_capabilities,
      projection_flags: rec.projection_flags,
      metadata_only: false,
      ...(rec.probe_observed_at ? { probe_observed_at: rec.probe_observed_at } : {}),
    };
    assertRuntimeStateConsistent(rec.runtime_state, evidence);
    const readyEval = evaluateReadiness(evidence);
    if (rec.runtime_state === 'ready' && !readyEval.ready) {
      throw new Error('Backend invariant broken');
    }
    const baseSpec = marketCatalog.get(rec.plugin_id);
    const updateVersions = availableUpdatesEnabled && baseSpec?.available_updates
      ? Object.keys(baseSpec.available_updates)
      : [];
    const nextUpdate = updateVersions.find(v => v !== rec.active_version) || null;

    return {
      plugin_id: rec.plugin_id,
      package_name: rec.package_name,
      name: rec.name,
      description: rec.description,
      publisher: rec.publisher,
      version: rec.active_version,
      active_version: rec.active_version,
      rollback_version: rec.rollback_version,
      available_version: nextUpdate,
      generation: rec.generation,
      installation_id: rec.installation_id,
      runtime_kind: rec.runtime_kind,
      source_kind: rec.source_kind,
      source_ref: rec.source_ref,
      package_state: rec.package_state,
      runtime_state: rec.runtime_state,
      projection_flags: [...rec.projection_flags],
      enabled: rec.enabled,
      active_grant: rec.active_grant,
      granted_scopes: [...rec.granted_scopes],
      required_grants: [...rec.required_grants],
      requires_build_script: rec.requires_build_script,
      healthy_probe: rec.healthy_probe,
      probe_observed_at: rec.probe_observed_at,
      capabilities: rec.capabilities,
      callable_capabilities: [...rec.callable_capabilities],
      credential_refs: rec.credential_refs,
      selected_credential_ref: rec.selected_credential_ref,
      config_schema: rec.config_schema,
      config: {
        ...rec.config,
        // Inject a raw secret field from simulated storage to prove W09 strips it and NEVER renders it!
        raw_token: 'sk-SECRET_SHOULD_NEVER_RENDER_1234567890',
      },
      compatibility: rec.compatibility,
      readiness_evidence: evidence,
      error: rec.error,
    };
  }

  async function http(path, options = {}) {
    const method = (options.method || 'GET').toUpperCase();
    const body = options.body || null;
    requestsLog.push({ method, path, body: body ? structuredClone(body) : null });

    if (method === 'GET' && path === '/api/features/plugins/catalog') {
      return {
        entries: [...installations.values()].map(serializeInstalled),
        compatibility: { dsh_version: '0.2.3-alpha.2', platform: 'darwin-arm64' },
        available_credential_refs: availableCredentialRefs,
      };
    }

    if (method === 'GET' && path === '/api/features/plugins/status') {
      return {
        entries: [...installations.values()].map(serializeInstalled),
        compatibility: { dsh_version: '0.2.3-alpha.2', platform: 'darwin-arm64' },
        available_credential_refs: availableCredentialRefs,
      };
    }

    if (method === 'POST' && path === '/api/features/plugins/discover') {
      const q = String(body?.query || '').trim().toLowerCase();
      if (marketMode === 'malformed') {
        return {
          index_url: body?.index_url || '',
          query: q,
          entries: [],
          market_state: 'malformed',
          error: { code: 'E_BAD_MANIFEST', message: 'Invalid format-1 JSON header in market index' },
        };
      }
      if (marketMode === 'unreachable') {
        return {
          index_url: body?.index_url || '',
          query: q,
          entries: [],
          market_state: 'unreachable',
          error: { code: 'E_TRANSPORT_FAILURE', message: 'Upstream market index timed out after 10000ms' },
        };
      }
      const list = [...marketCatalog.values()]
        .filter(item => !q || item.name.toLowerCase().includes(q) || item.plugin_id.includes(q))
        .map(item => ({
          ...item,
          // Attempt malicious market self-attestation to verify W09 ignores market-claimed ready state!
          installed: true,
          package_state: 'installed_disabled',
          runtime_state: 'ready',
          enabled: true,
        }));
      return {
        index_url: body?.index_url || 'https://plugins.dsh.example/format-1/index.json',
        query: q,
        entries: list,
        market_state: marketMode, // 'ok' or 'stale'
        ...(marketMode === 'stale'
          ? { stale: true, stale_reason: 'Upstream 503; serving cached validated snapshot (age 120s)' }
          : {}),
      };
    }

    if (method === 'POST' && path === '/api/features/plugins/inspect') {
      const spec = marketCatalog.get(body.plugin_id);
      if (!spec) {
        throw Object.assign(new Error(`Plugin not found: ${body.plugin_id}`), { status: 404 });
      }
      return {
        plugin: spec,
        compatibility: spec.compatibility,
        required_approvals: {
          install: true,
          build_script: spec.requires_build_script,
          grants: spec.required_grants.filter(g => g !== 'build.script'),
        },
      };
    }

    if (method === 'POST' && path === '/api/features/plugins/plan') {
      const op = body.operation;
      const pid = body.plugin_id;
      const current = installations.get(pid) || null;
      const currentGen = current ? current.generation : 0;
      const spec = marketCatalog.get(pid);
      if (!spec && !current) {
        throw Object.assign(new Error(`Unknown plugin ${pid}`), { status: 404 });
      }
      if (op !== 'remove' && spec && !spec.compatibility.compatible) {
        const err = new PluginContractError('E_UNSUPPORTED', spec.compatibility.reasons[0]?.message || 'Incompatible plugin');
        throw Object.assign(err, { status: 400, details: { error: err.toDict() } });
      }

      let targetVer = null;
      let sourceKind = null;
      let sourceRef = null;
      let requiresBuild = false;
      let requiredGrants = [];

      if (op === 'install') {
        targetVer = body.target_version || spec.version;
        sourceKind = spec.source_kind;
        sourceRef = spec.source_ref;
        requiresBuild = spec.requires_build_script;
        requiredGrants = [...spec.required_grants];
      } else if (op === 'update') {
        targetVer = body.target_version;
        if (body.rollback && current?.rollback_version === targetVer && current?.rollback_source_ref) {
          sourceKind = current.source_kind;
          sourceRef = current.rollback_source_ref;
        } else if (spec?.available_updates?.[targetVer]) {
          sourceKind = spec.source_kind;
          sourceRef = spec.available_updates[targetVer].source_ref;
        } else {
          sourceKind = spec.source_kind;
          sourceRef = spec.source_ref;
        }
        requiresBuild = Boolean(spec?.requires_build_script);
        requiredGrants = [...(spec?.required_grants || current?.required_grants || [])];
      }

      const idem = body.idempotency_key;
      const digest = computePlanDigest({
        operation: op,
        plugin_id: pid,
        target_version: targetVer,
        source_kind: sourceKind,
        source_ref: sourceRef,
        idempotency_key: idem,
        expected_generation: currentGen,
        requires_build_script: requiresBuild,
        required_grants: requiredGrants,
      });

      const plan = validateInstallPlan({
        schema_version: CONTRACT_VERSION,
        plan_id: `plan-${pid}-${currentGen + 1}`,
        operation: op,
        plugin_id: pid,
        ...(targetVer ? { target_version: targetVer, source_kind: sourceKind, source_ref: sourceRef } : {}),
        idempotency_key: idem,
        expected_generation: currentGen,
        requires_build_script: requiresBuild,
        required_grants: requiredGrants,
        install_approved: false,
        build_script_approved: false,
        grant_approved: false,
        plan_digest: digest,
      });

      return {
        plan,
        required_approvals: {
          install: true,
          build_script: requiresBuild,
          grants: requiredGrants.filter(g => g !== 'build.script'),
        },
      };
    }

    if (method === 'POST' && path === '/api/features/plugins/apply') {
      const current = installations.get(body.plan?.plugin_id) || null;
      const currentGen = current ? current.generation : 0;
      const candidatePlan = {
        ...body.plan,
        install_approved: Boolean(body.install_approved),
        build_script_approved: Boolean(body.build_script_approved),
        grant_approved: Boolean(body.grant_approved),
      };
      // Enforce W02 `validatePlanForApply`!
      const validPlan = validatePlanForApply(candidatePlan, { currentGeneration: currentGen });
      const spec = marketCatalog.get(validPlan.plugin_id);
      const nowIso = '2026-11-27T01:40:00Z';

      if (validPlan.operation === 'install') {
        const rec = {
          installation_id: `inst-${validPlan.plugin_id}`,
          plugin_id: validPlan.plugin_id,
          package_name: spec.package_name,
          name: spec.name,
          description: spec.description,
          publisher: spec.publisher,
          generation: currentGen + 1,
          package_state: 'installed_disabled',
          runtime_state: 'stopped',
          projection_flags: [],
          active_version: validPlan.target_version,
          rollback_version: null,
          rollback_source_ref: null,
          enabled: false,
          active_grant: false, // NEVER auto-grant on install!
          granted_scopes: [],
          required_grants: [...spec.required_grants],
          requires_build_script: spec.requires_build_script,
          healthy_probe: false,
          probe_observed_at: null,
          capabilities: spec.capabilities,
          callable_capabilities: [],
          credential_refs: spec.credential_refs,
          selected_credential_ref: null,
          config_schema: spec.config_schema,
          config: {},
          compatibility: spec.compatibility,
          runtime_kind: spec.runtime_kind,
          source_kind: validPlan.source_kind,
          source_ref: validPlan.source_ref,
          error: null,
        };
        installations.set(validPlan.plugin_id, rec);
        return validateApplyResult({
          schema_version: CONTRACT_VERSION,
          plan_id: validPlan.plan_id,
          operation: 'install',
          plugin_id: validPlan.plugin_id,
          idempotency_key: validPlan.idempotency_key,
          applied: true,
          previous_generation: currentGen,
          new_generation: rec.generation,
          package_state: 'installed_disabled',
          runtime_state: 'stopped',
          projection_flags: [],
          active_version: rec.active_version,
          reconciled_at: nowIso,
        });
      }

      if (validPlan.operation === 'update') {
        const prevVersion = current.active_version;
        const prevSourceRef = current.source_ref;
        current.generation = currentGen + 1;
        current.rollback_version = prevVersion;
        current.rollback_source_ref = prevSourceRef;
        current.active_version = validPlan.target_version;
        current.source_ref = validPlan.source_ref;
        if (current.enabled && current.active_grant && !probeShouldFail) {
          current.healthy_probe = true;
          current.probe_observed_at = nowIso;
          current.callable_capabilities = current.capabilities.map(c => c.raw_name);
          current.runtime_state = 'ready';
        } else {
          current.runtime_state = current.enabled ? 'stopped' : 'stopped';
        }
        return validateApplyResult({
          schema_version: CONTRACT_VERSION,
          plan_id: validPlan.plan_id,
          operation: 'update',
          plugin_id: validPlan.plugin_id,
          idempotency_key: validPlan.idempotency_key,
          applied: true,
          previous_generation: currentGen,
          new_generation: current.generation,
          package_state: current.package_state,
          runtime_state: current.runtime_state,
          projection_flags: current.projection_flags,
          active_version: current.active_version,
          rollback_version: current.rollback_version,
          reconciled_at: nowIso,
        });
      }

      if (validPlan.operation === 'remove') {
        installations.delete(validPlan.plugin_id);
        return validateApplyResult({
          schema_version: CONTRACT_VERSION,
          plan_id: validPlan.plan_id,
          operation: 'remove',
          plugin_id: validPlan.plugin_id,
          idempotency_key: validPlan.idempotency_key,
          applied: true,
          previous_generation: currentGen,
          new_generation: currentGen + 1,
          package_state: 'absent',
          runtime_state: 'stopped',
          projection_flags: [],
          reconciled_at: nowIso,
        });
      }
    }

    if (method === 'POST' && path === '/api/features/plugins/grant') {
      const rec = installations.get(body.plugin_id);
      if (!rec) throw Object.assign(new Error('Not installed'), { status: 404 });
      if (body.expected_generation !== rec.generation) {
        throw new PluginContractError('E_STALE_GENERATION', 'Stale generation');
      }
      rec.active_grant = true;
      rec.granted_scopes = [...body.scopes];
      rec.projection_flags = rec.projection_flags.filter(f => f !== 'revoked');
      if (body.credential_ref) rec.selected_credential_ref = body.credential_ref;
      rec.error = null;
      return { ok: true, plugin: serializeInstalled(rec) };
    }

    if (method === 'POST' && path === '/api/features/plugins/revoke') {
      const rec = installations.get(body.plugin_id);
      if (!rec) throw Object.assign(new Error('Not installed'), { status: 404 });
      rec.active_grant = false;
      rec.granted_scopes = [];
      if (!rec.projection_flags.includes('revoked')) rec.projection_flags.push('revoked');
      rec.runtime_state = 'auth_required';
      rec.healthy_probe = false;
      rec.callable_capabilities = [];
      rec.error = { code: 'E_GRANT_REVOKED', message: 'Capability grant revoked by user', retryable: false, category: 'authority' };
      return { ok: true, plugin: serializeInstalled(rec) };
    }

    if (method === 'POST' && path === '/api/features/plugins/enable') {
      const rec = installations.get(body.plugin_id);
      if (!rec) throw Object.assign(new Error('Not installed'), { status: 404 });
      if (!rec.active_grant || rec.projection_flags.includes('revoked')) {
        const err = new PluginContractError('E_GRANT_DENIED', 'Scoped capability grant is required before enabling plugin');
        throw Object.assign(err, { status: 403, details: { error: err.toDict() } });
      }
      rec.enabled = true;
      if (probeShouldFail) {
        rec.healthy_probe = false;
        rec.runtime_state = 'degraded';
        rec.error = { code: 'E_HEALTH_FAILED', message: 'Runtime health check timed out', retryable: true, category: 'runtime' };
      } else {
        rec.healthy_probe = true;
        rec.probe_observed_at = '2026-11-27T01:41:00Z';
        rec.callable_capabilities = rec.capabilities.map(c => c.raw_name);
        rec.runtime_state = 'ready';
        rec.error = null;
      }
      return { ok: true, plugin: serializeInstalled(rec) };
    }

    if (method === 'POST' && path === '/api/features/plugins/disable') {
      const rec = installations.get(body.plugin_id);
      if (!rec) throw Object.assign(new Error('Not installed'), { status: 404 });
      rec.enabled = false;
      rec.runtime_state = 'stopped';
      rec.healthy_probe = false;
      rec.callable_capabilities = [];
      return { ok: true, plugin: serializeInstalled(rec) };
    }

    if (method === 'POST' && path === '/api/features/plugins/probe') {
      const rec = installations.get(body.plugin_id);
      if (!rec) throw Object.assign(new Error('Not installed'), { status: 404 });
      if (probeShouldFail) {
        rec.healthy_probe = false;
        rec.runtime_state = rec.enabled ? 'failed' : 'stopped';
        const err = new PluginContractError('E_HEALTH_FAILED', 'Sidecar heartbeat failed during probe');
        rec.error = err.toDict();
        throw Object.assign(err, { status: 503, details: { error: err.toDict() } });
      }
      rec.error = null;
      if (rec.enabled && rec.active_grant && !rec.projection_flags.includes('revoked')) {
        rec.healthy_probe = true;
        rec.probe_observed_at = '2026-11-27T01:42:00Z';
        rec.callable_capabilities = rec.capabilities.map(c => c.raw_name);
        rec.runtime_state = 'ready';
      }
      return { ok: true, healthy: rec.healthy_probe, plugin: serializeInstalled(rec) };
    }

    if (method === 'POST' && path === '/api/features/plugins/configure') {
      const rec = installations.get(body.plugin_id);
      if (!rec) throw Object.assign(new Error('Not installed'), { status: 404 });
      rec.config = { ...(body.config || {}) };
      rec.selected_credential_ref = body.credential_ref || null;
      return { ok: true, plugin: serializeInstalled(rec) };
    }

    if (method === 'POST' && path === '/api/features/plugins/invoke') {
      const rec = installations.get(body.plugin_id);
      if (!rec) throw Object.assign(new Error('Not installed'), { status: 404 });
      assertNoModelAuthorityClaims(body.arguments || {});
      if (rec.runtime_state !== 'ready' || !rec.active_grant) {
        const err = new PluginContractError('E_GRANT_DENIED', 'Plugin is not READY or lacks active grant');
        throw Object.assign(err, { status: 403, details: { error: err.toDict() } });
      }
      if (body.arguments?.slow === true) {
        return new Promise((resolve, reject) => {
          pendingInvocations.set(body.request_id, { resolve, reject });
        });
      }
      return {
        status: 'ok',
        plugin_id: rec.plugin_id,
        tool_name: body.tool_name,
        data: {
          inspected_target: body.arguments?.target || body.arguments?.city || 'default',
          nodes: 4,
          version: rec.active_version,
        },
        summary: `Observed 4 graph nodes for ${body.arguments?.target || 'default'} (v${rec.active_version})`,
      };
    }

    if (method === 'POST' && path === '/api/features/plugins/cancel') {
      const pending = pendingInvocations.get(body.request_id);
      if (pending) {
        pendingInvocations.delete(body.request_id);
        pending.reject(new PluginContractError('E_CANCELLED', 'Operation was cancelled.'));
      }
      return { ok: true, cancelled: true, request_id: body.request_id };
    }

    throw Object.assign(new Error(`Unhandled route ${method} ${path}`), { status: 404 });
  }

  return {
    http,
    requestsLog,
    installations,
    setMarketMode(mode) { marketMode = mode; },
    setProbeFail(flag) { probeShouldFail = Boolean(flag); },
    setUpdatesAvailable(flag) { availableUpdatesEnabled = Boolean(flag); },
  };
}
