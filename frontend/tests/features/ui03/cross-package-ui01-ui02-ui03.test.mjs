// Cross-package integration test: UI01 (resolveIcon) -> UI02 (renderActivityGroup + applyGenuiCardTransition) -> UI03 (target_role + ActivityProjector)
import test from 'node:test';
import assert from 'node:assert/strict';
import { resolveIcon } from '../../../web/shared/icons/resolve.js';
import { renderActivityGroup, applyGenuiCardTransition } from '../../../web/shared/activity/index.js';
import { UI_CONTRACT } from '../../../web/shared/chat/mimi-ui-events.js';
import targetRole, { setActivityRenderer } from '../../../web/features/target_role/feature.js';

function createInteractiveDom() {
  class El {
    constructor(doc, tag = 'div') {
      this.ownerDocument = doc;
      this.tagName = tag.toUpperCase();
      this.className = '';
      this.id = '';
      this.hidden = false;
      this.open = false;
      this.textContent = '';
      this.value = '';
      this.dataset = {};
      this.style = { setProperty() {}, removeProperty() {} };
      this.attrs = new Map();
      this.children = [];
      this.parentElement = null;
      this.listeners = new Map();
      this.isConnected = true;
    }
    get firstChild() { return this.children[0] || null; }
    get classList() {
      const self = this;
      return {
        add(...names) {
          const set = new Set(self.className.split(/\s+/).filter(Boolean));
          names.forEach(n => set.add(n));
          self.className = [...set].join(' ');
        },
        remove(...names) {
          const set = new Set(self.className.split(/\s+/).filter(Boolean));
          names.forEach(n => set.delete(n));
          self.className = [...set].join(' ');
        },
        contains(n) { return self.className.split(/\s+/).filter(Boolean).includes(n); },
      };
    }
    setAttribute(k, v) { this.attrs.set(k, String(v)); if (k === 'class') this.className = String(v); }
    getAttribute(k) { return k === 'class' ? this.className : (this.attrs.get(k) ?? null); }
    hasAttribute(k) { return this.attrs.has(k); }
    removeAttribute(k) { this.attrs.delete(k); }
    append(...nodes) {
      for (const n of nodes) {
        if (typeof n === 'string') {
          const t = new El(this.ownerDocument, '#text');
          t.textContent = n;
          t.parentElement = this;
          this.children.push(t);
        } else if (n) {
          n.parentElement = this;
          this.children.push(n);
        }
      }
    }
    prepend(...nodes) {
      for (let i = nodes.length - 1; i >= 0; i--) {
        const n = nodes[i];
        if (n) { n.parentElement = this; this.children.unshift(n); }
      }
    }
    insertBefore(node, ref) {
      const idx = this.children.indexOf(ref);
      node.parentElement = this;
      if (idx < 0) this.children.push(node);
      else this.children.splice(idx, 0, node);
    }
    replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
    remove() {
      if (!this.parentElement) return;
      const idx = this.parentElement.children.indexOf(this);
      if (idx >= 0) this.parentElement.children.splice(idx, 1);
      this.parentElement = null;
    }
    addEventListener(type, fn) {
      if (!this.listeners.has(type)) this.listeners.set(type, new Set());
      this.listeners.get(type).add(fn);
    }
    removeEventListener(type, fn) { this.listeners.get(type)?.delete(fn); }
    allDescendants() {
      const out = [];
      for (const c of this.children) {
        out.push(c, ...c.allDescendants());
      }
      return out;
    }
    querySelectorAll(sel) {
      const parts = sel.split(',').map(s => s.trim());
      const matchesPart = (el, part) => {
        const tokens = part.split(/\s+/).filter(Boolean);
        if (tokens.length > 1) {
          const last = tokens[tokens.length - 1];
          if (!matchesPart(el, last)) return false;
          let cur = el.parentElement;
          for (let i = tokens.length - 2; i >= 0; i--) {
            while (cur && !matchesPart(cur, tokens[i])) cur = cur.parentElement;
            if (!cur) return false;
            cur = cur.parentElement;
          }
          return true;
        }
        if (part.startsWith('[') && part.endsWith(']')) {
          const attr = part.slice(1, -1);
          const dataKey = attr.startsWith('data-')
            ? attr.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())
            : null;
          return el.hasAttribute(attr) || (dataKey && dataKey in el.dataset);
        }
        if (part.startsWith('.')) return el.classList.contains(part.slice(1));
        return el.tagName.toLowerCase() === part.toLowerCase();
      };
      return this.allDescendants().filter(el => parts.some(p => matchesPart(el, p)));
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  }

  const doc = {
    documentElement: { lang: 'zh-CN', dataset: { theme: 'light' } },
    defaultView: {
      setTimeout,
      clearTimeout,
      setInterval,
      clearInterval,
      sessionStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
      matchMedia: () => ({ matches: false }),
    },
    head: null,
    body: null,
    createElement(tag) { return new El(doc, tag); },
    addEventListener() {},
    removeEventListener() {},
  };
  doc.head = new El(doc, 'head');
  doc.body = new El(doc, 'body');
  const root = new El(doc, 'div');
  const scroll = new El(doc, 'div');
  const thread = new El(doc, 'div');
  const ident = new El(doc, 'div');
  const small = new El(doc, 'small');
  ident.append(small);
  const input = new El(doc, 'textarea');
  scroll.append(thread);
  root.append(ident, scroll, input);

  return { doc, root, thread, ident, input, El };
}

test('Cross-package UI01 -> UI02 -> UI03: live SSE projects activities rendered with UI02 visuals and UI01 brand/system icons, settling cleanly without residual spinners', async () => {
  const { doc, root, thread, ident, input, El } = createInteractiveDom();
  const bus = new Map();
  const threads = { mimi: [] };

  const proto = {
    view: 'mimi',
    THREADS: threads,
    BOTS: [{ id: 'mimi', name: '秘秘' }],
    GROUPS: [],
    SIDES: [],
    input,
    thread,
    threadScroll: { select() {}, beforeChange() {}, changed() {} },
    go(v) { proto.view = v; },
    grow() {},
    renderList() {},
    renderHead() {},
    renderPanel() {},
    'original:renderThread'() {
      thread.replaceChildren();
      for (const m of threads[proto.view] || []) {
        if (m.me) {
          const mine = new El(doc, 'div');
          mine.className = 'mine';
          thread.append(mine);
        } else {
          const grp = new El(doc, 'div');
          grp.className = 'grp';
          const bub = new El(doc, 'div');
          bub.className = 'bub';
          grp.append(bub);
          thread.append(grp);
        }
      }
    },
    renderThread() { proto['original:renderThread'](); },
  };

  let sentTurn = false;
  const ctx = {
    root,
    auth: { principal: 'owner', profile: 'default', allowed_sessions: ['s-cross'] },
    fixture: false,
    hostFeatures: [],
    genuiFlags: { incremental_rendering: false, motion: true },
    slots: { thread, ident, input },
    ui: {
      toast() {},
      activityRenderer: { renderActivityGroup, resolveIcon },
    },
    prototype: {
      get: k => proto[k],
      set: (k, v) => { proto[k] = v; },
      call: (k, ...args) => proto[k]?.(...args),
    },
    on(name, fn) {
      if (!bus.has(name)) bus.set(name, new Set());
      bus.get(name).add(fn);
      return () => bus.get(name)?.delete(fn);
    },
    emit(name, payload) {
      for (const fn of bus.get(name) || []) fn(payload);
    },
    async dispatch() {
      const err = new Error('unavailable');
      err.code = 'FEATURE_UNAVAILABLE';
      throw err;
    },
    async http(path) {
      if (path.endsWith('/targets')) return { version: 'v1', seats: [] };
      if (path.endsWith('/sessions')) return { data: [{ id: 's-cross', title: 'Cross Session' }] };
      if (path.includes('/runs/')) return { run_id: 'r-cross', session_id: 's-cross', status: 'completed' };
      if (path.endsWith('/messages')) {
        return {
          session_id: 's-cross',
          data: sentTurn
            ? [
                {
                  id: '100',
                  session_id: 's-cross',
                  role: 'user',
                  content: '核对进度',
                  native_message_identity: { native_identity: 'verified', role: 'user', origin_session_id: 's-cross', session_id: 's-cross', run_id: 'r-cross', stream_message_id: 'u-1', message_id: '100' },
                },
                {
                  id: '101',
                  session_id: 's-cross',
                  role: 'assistant',
                  content: '已完成核对。',
                  tool_calls: [
                    { id: 'c-gh', function: { name: 'github_get_pr', arguments: '{}' } },
                    { id: 'c-src', function: { name: 'search_sources', arguments: '{}' } },
                  ],
                  native_message_identity: { native_identity: 'verified', role: 'assistant', origin_session_id: 's-cross', session_id: 's-cross', run_id: 'r-cross', stream_message_id: 'm-1', message_id: '101' },
                },
                {
                  id: '102',
                  session_id: 's-cross',
                  role: 'tool',
                  tool_call_id: 'c-src',
                  name: 'search_sources',
                  content: JSON.stringify({ data: { candidates: [{ url: 'https://github.com/lobehub/lobe-icons', title: 'Lobe Icons' }] } }),
                },
                {
                  id: '103',
                  session_id: 's-cross',
                  role: 'tool',
                  tool_call_id: 'c-gh',
                  name: 'github_get_pr',
                  content: JSON.stringify({ merged: true }),
                },
              ]
            : [],
        };
      }
      return {};
    },
  };

  const originalFetch = globalThis.fetch;
  const sseBody = [
    { contract: UI_CONTRACT, type: 'turn.started', session_id: 's-cross', run_id: 'r-cross', message_id: 'm-1', state_revision: '1', payload: { provider: 'deepseek', reasoning_summary: '先核对 GitHub 仓库与检索来源' } },
    { contract: UI_CONTRACT, type: 'tool.status', session_id: 's-cross', run_id: 'r-cross', message_id: 'm-1', state_revision: '2', payload: { tool: 'github_get_pr', call_id: 'c-gh', status: 'running', provider: 'github' } },
    { contract: UI_CONTRACT, type: 'tool.status', session_id: 's-cross', run_id: 'r-cross', message_id: 'm-1', state_revision: '3', payload: { tool: 'search_sources', call_id: 'c-src', status: 'ok', sources: [{ domain: 'github.com', url: 'https://github.com/lobehub/lobe-icons', title: 'Lobe Icons' }] } },
    { contract: UI_CONTRACT, type: 'tool.status', session_id: 's-cross', run_id: 'r-cross', message_id: 'm-1', state_revision: '4', payload: { tool: 'github_get_pr', call_id: 'c-gh', status: 'ok', result: { merged: true } } },
    { contract: UI_CONTRACT, type: 'text.delta', session_id: 's-cross', run_id: 'r-cross', message_id: 'm-1', state_revision: '5', payload: { delta: '已完成核对。' } },
    { contract: UI_CONTRACT, type: 'turn.completed', session_id: 's-cross', run_id: 'r-cross', message_id: 'm-1', state_revision: '6', payload: { status: 'ok' } },
  ].map(ev => `event: ${ev.type}\ndata: ${JSON.stringify(ev)}\n\n`).join('');

  globalThis.fetch = async () => {
    sentTurn = true;
    return new Response(sseBody, { headers: { 'Content-Type': 'text/event-stream' } });
  };

  let unmount = () => {};
  try {
    unmount = await targetRole.mount(ctx);
    setActivityRenderer(ctx, { renderActivityGroup, resolveIcon });
    await targetRole.actions['chat:open']({ session_id: 's-cross', view: 'mimi' }, ctx);
    await targetRole.actions['chat:send']({ value: '核对进度', view: 'mimi' }, ctx);

    const githubIcon = resolveIcon({ id: 'github', kind: 'tool' });
    assert.equal(githubIcon.source, 'brand_local');
    assert.equal(githubIcon.src, '/web/assets/icons/brand/github.svg');

    const actGroups = thread.querySelectorAll('.act-group');
    assert.ok(actGroups.length >= 1, 'UI02 renderActivityGroup mounted inside UI03 thread');
    const spinnersAfterComplete = thread.querySelectorAll('.act-spinner');
    assert.equal(spinnersAfterComplete.length, 0, 'No residual UI02 spinners after turn.completed');
    const sourceLinks = thread.querySelectorAll('.act-source-pill');
    assert.ok(sourceLinks.length >= 1, 'Search source domain pill rendered by UI02');

    // Verify GenUI card transition cleanup
    const card = new El(doc, 'div');
    const cleanup = applyGenuiCardTransition(card, 'enter');
    assert.equal(card.getAttribute('data-act-transition'), 'enter');
    cleanup();
    assert.equal(card.getAttribute('data-act-transition'), null);
  } finally {
    unmount();
    globalThis.fetch = originalFetch;
  }
});
