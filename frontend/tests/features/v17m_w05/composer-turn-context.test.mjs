import test from 'node:test';
import assert from 'node:assert/strict';
import { webcrypto, createHash } from 'node:crypto';
import { createRuntime } from '../../../web/shell/runtime.js';
import guRenderer, { getRenderer, getBlockState } from '../../../web/features/gu_renderer/feature.js';
import guActions from '../../../web/features/gu_actions/feature.js';
import targetRole, {
  composerObjectsForSession,
  queuedMessagesForSession,
  turnErrorForSession,
  turnModeForSession,
} from '../../../web/features/target_role/feature.js';
import asr from '../../../web/features/asr/feature.js';
import {
  artifactToTurnObject,
  attachArtifactFollowup,
  buildArtifactFollowupContext,
  createWorkshopArtifactFollowup,
  submitArtifactFollowup,
} from '../../../web/features/workshop/artifacts.js';
import {
  TURN_CONTEXT_SCHEMA_VERSION,
  buildTurnContext,
  classifyTurnContextError,
  normalizeTurnObject,
  snapshotTurnContext,
} from '../../../web/shared/chat/turn-context.js';
import { createBlockStore } from '../../../web/shared/genui-state.js';

globalThis.crypto ||= webcrypto;

const tick = (ms = 5) => new Promise(resolve => setTimeout(resolve, ms));
const sha256Hex = text => createHash('sha256').update(text).digest('hex');

function sseFrame(name, data) {
  return `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`;
}

function makeControllableSSE() {
  let ctrl;
  const stream = new ReadableStream({
    start(c) { ctrl = c; },
  });
  const encoder = new TextEncoder();
  return {
    response: new Response(stream, {
      status: 200,
      headers: { 'Content-Type': 'text/event-stream' },
    }),
    push(name, payload) {
      ctrl.enqueue(encoder.encode(sseFrame(name, payload)));
    },
    close() {
      try { ctrl.close(); } catch {}
    },
  };
}

function createDom({ lang = 'zh-CN', storageMap = new Map() } = {}) {
  class MiniEl {
    constructor(doc, tag = 'div') {
      this.ownerDocument = doc;
      this.tagName = tag.toUpperCase();
      this.id = '';
      this.className = '';
      this.type = '';
      this.hidden = false;
      this.disabled = false;
      this.readOnly = false;
      this.value = '';
      this.placeholder = '';
      this.dataset = {};
      this.style = {};
      this.attrs = new Map();
      this.children = [];
      this.parentElement = null;
      this.parentNode = null;
      this.listeners = new Map();
      this._html = '';
      this._text = '';
    }
    get isConnected() { return true; }
    get classList() {
      const self = this;
      return {
        add(...cs) {
          const set = new Set(self.className.split(/\s+/).filter(Boolean));
          cs.forEach(c => set.add(c));
          self.className = [...set].join(' ');
        },
        remove(...cs) {
          const set = new Set(self.className.split(/\s+/).filter(Boolean));
          cs.forEach(c => set.delete(c));
          self.className = [...set].join(' ');
        },
        toggle(c, force) {
          const has = this.contains(c);
          const next = force === undefined ? !has : Boolean(force);
          if (next) this.add(c); else this.remove(c);
          return next;
        },
        contains(c) { return self.className.split(/\s+/).filter(Boolean).includes(c); },
      };
    }
    get textContent() {
      if (this.children.length) return this._text + this.children.map(c => c.textContent).join('');
      return this._text;
    }
    set textContent(v) {
      this._text = String(v ?? '');
      this._html = '';
      this.children = [];
    }
    get innerHTML() { return this._html || this._text; }
    set innerHTML(v) {
      this._html = String(v ?? '');
      this._text = this._html;
      this.children = [];
    }
    setAttribute(k, v) { this.attrs.set(k, String(v)); }
    getAttribute(k) { return this.attrs.get(k) ?? null; }
    removeAttribute(k) { this.attrs.delete(k); }
    hasAttribute(k) { return this.attrs.has(k); }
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
    removeChild(n) {
      const i = this.children.indexOf(n);
      if (i >= 0) this.children.splice(i, 1);
      if (n) { n.parentElement = null; n.parentNode = null; }
      return n;
    }
    cloneNode() {
      const copy = new MiniEl(this.ownerDocument, this.tagName);
      copy.className = this.className;
      copy.dataset = { ...this.dataset };
      return copy;
    }
    prepend(...nodes) {
      for (let i = nodes.length - 1; i >= 0; i--) {
        const n = nodes[i];
        if (!n) continue;
        n.parentElement = this;
        n.parentNode = this;
        this.children.unshift(n);
      }
    }
    insertBefore(node, ref) {
      node.parentElement = this;
      node.parentNode = this;
      const idx = this.children.indexOf(ref);
      if (idx < 0) this.children.push(node);
      else this.children.splice(idx, 0, node);
    }
    replaceChildren(...nodes) {
      this.children = [];
      this._text = '';
      this._html = '';
      this.append(...nodes);
    }
    remove() {
      if (this.parentElement) {
        const i = this.parentElement.children.indexOf(this);
        if (i >= 0) this.parentElement.children.splice(i, 1);
      }
      this.parentElement = null;
      this.parentNode = null;
    }
    focus() {}
    addEventListener(type, fn) {
      if (!this.listeners.has(type)) this.listeners.set(type, new Set());
      this.listeners.get(type).add(fn);
    }
    removeEventListener(type, fn) {
      this.listeners.get(type)?.delete(fn);
    }
    dispatchEvent(event) {
      for (const fn of this.listeners.get(event.type) || []) fn(event);
    }
    matchesSimple(part) {
      if (part.startsWith('#')) return this.id === part.slice(1);
      if (part.startsWith('.')) {
        const classes = part.slice(1).split('.');
        return classes.every(c => this.classList.contains(c));
      }
      const attrMatch = part.match(/^\[([^\]=]+)(?:="([^"]*)")?\]$/);
      if (attrMatch) {
        const [, attr, expected] = attrMatch;
        const dsKey = attr.startsWith('data-')
          ? attr.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())
          : null;
        const actual = dsKey && Object.hasOwn(this.dataset, dsKey)
          ? this.dataset[dsKey]
          : this.attrs.get(attr);
        if (actual === undefined) return false;
        return expected === undefined ? true : String(actual) === expected;
      }
      return this.tagName.toLowerCase() === part.toLowerCase();
    }
    querySelectorAll(selector) {
      if (selector.startsWith(':scope > ')) {
        const sub = selector.slice(':scope > '.length).trim();
        return this.children.filter(c => c.matchesSimple(sub));
      }
      const groups = selector.split(',').map(s => s.trim());
      const out = [];
      const walk = node => {
        for (const child of node.children) {
          const matched = groups.some(g => {
            const parts = g.split(/\s+/).filter(Boolean);
            if (parts.length === 1) return child.matchesSimple(parts[0]);
            if (!child.matchesSimple(parts[parts.length - 1])) return false;
            let anc = child.parentElement;
            for (let i = parts.length - 2; i >= 0; i--) {
              while (anc && !anc.matchesSimple(parts[i])) anc = anc.parentElement;
              if (!anc) return false;
              anc = anc.parentElement;
            }
            return true;
          });
          if (matched) out.push(child);
          walk(child);
        }
      };
      walk(this);
      return out;
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
    closest(sel) {
      let cur = this;
      while (cur) {
        if (cur.matchesSimple(sel)) return cur;
        cur = cur.parentElement;
      }
      return null;
    }
  }

  const sessionStorage = {
    getItem: k => storageMap.get(k) ?? null,
    setItem: (k, v) => storageMap.set(k, String(v)),
    removeItem: k => storageMap.delete(k),
  };
  const docListeners = new Map();
  const doc = {
    documentElement: { lang, dataset: {} },
    defaultView: {
      sessionStorage,
      localStorage: sessionStorage,
      matchMedia: () => ({ matches: false }),
      setTimeout: globalThis.setTimeout.bind(globalThis),
      clearTimeout: globalThis.clearTimeout.bind(globalThis),
      requestAnimationFrame: fn => globalThis.setTimeout(() => fn(performance.now()), 0),
      cancelAnimationFrame: id => globalThis.clearTimeout(id),
      CustomEvent: globalThis.CustomEvent || class CustomEvent {
        constructor(type, init = {}) { this.type = type; this.detail = init.detail; }
      },
    },
    head: null,
    body: null,
    createElement: tag => new MiniEl(doc, tag),
    querySelector: sel => root.querySelector(sel),
    querySelectorAll: sel => root.querySelectorAll(sel),
    addEventListener(type, fn) {
      if (!docListeners.has(type)) docListeners.set(type, new Set());
      docListeners.get(type).add(fn);
    },
    removeEventListener(type, fn) { docListeners.get(type)?.delete(fn); },
  };
  doc.head = new MiniEl(doc, 'head');
  doc.body = new MiniEl(doc, 'body');

  const root = new MiniEl(doc, 'div'); root.id = 'app';
  const ident = new MiniEl(doc, 'div'); ident.id = 'ident';
  const identSmall = new MiniEl(doc, 'small'); ident.append(identSmall);
  const scroll = new MiniEl(doc, 'div'); scroll.id = 'scroll';
  const thread = new MiniEl(doc, 'div'); thread.id = 'thread';
  scroll.append(thread);

  const composer = new MiniEl(doc, 'div'); composer.id = 'composer';
  const comp = new MiniEl(doc, 'div'); comp.id = 'comp'; comp.className = 'comp';
  const input = new MiniEl(doc, 'textarea'); input.id = 'input';
  const sendBtn = new MiniEl(doc, 'button'); sendBtn.className = 'round send'; sendBtn.dataset.act = 'chat:send';
  const recBtn = new MiniEl(doc, 'button'); recBtn.className = 'round stop'; recBtn.dataset.act = 'stop-rec';
  comp.append(input, sendBtn, recBtn);
  composer.append(comp);
  root.append(ident, scroll, composer);
  doc.body.append(root);

  return { doc, root, ident, scroll, thread, composer, comp, input, sendBtn, recBtn, storageMap };
}

function makeCoreControlServer({ sessionId = 's1', messageId = 'm-42', markup } = {}) {
  const blockContent = markup || (
    '计划参数：\n```mimi-ui\n' +
    '<Card title="行程设置">' +
    '<NumberInput name="days" label="天数" value="2" min="1" max="10" step="1" />' +
    '<Actions><Button turn="按当前天数继续规划">按当前参数继续</Button></Actions>' +
    '</Card>\n```'
  );
  const coreStore = createBlockStore({ authoritative: true });
  coreStore.consume({ name: 'message.started', payload: { session_id: sessionId, run_id: 'r0', seq: 1, message: { id: 'w-42', role: 'assistant' } } });
  coreStore.consume({ name: 'assistant.completed', payload: { session_id: sessionId, run_id: 'r0', seq: 2, message_id: 'w-42', content: blockContent } });
  coreStore.consume({ name: 'run.completed', payload: { session_id: sessionId, run_id: 'r0', seq: 3, message_id: 'w-42' } });
  coreStore.bindIdentity({
    origin_session_id: sessionId,
    session_id: sessionId,
    run_id: 'r0',
    stream_message_id: 'w-42',
    message_id: messageId,
    native_identity: 'verified',
  });

  const puts = [];
  const turns = [];

  return {
    coreStore,
    blockContent,
    puts,
    turns,
    historyRow() {
      return {
        id: messageId,
        session_id: sessionId,
        role: 'assistant',
        content: blockContent,
        native_message_identity: {
          origin_session_id: sessionId,
          session_id: sessionId,
          run_id: 'r0',
          stream_message_id: 'w-42',
          message_id: messageId,
          native_identity: 'verified',
          role: 'assistant',
        },
      };
    },
    handleHttp(path, options = {}) {
      if (path === '/api/features/gu_renderer/state' && options.method === 'PUT') {
        puts.push(structuredClone(options.body));
        const { session_id: sid, message_id: mid, block_id: bid, name, value, expected_version } = options.body;
        coreStore.setControl(sid, mid, bid, name, value, expected_version);
        return { record: coreStore.snapshot(sid, mid) };
      }
      if (path.startsWith('/api/features/gu_renderer/blocks?')) {
        const qs = new URLSearchParams(path.split('?')[1]);
        const sid = qs.get('session_id');
        const mid = qs.get('message_id');
        if (mid) {
          return { record: coreStore.snapshot(sid, mid), capabilities: { absoluteChecklist: true } };
        }
        return {
          records: coreStore.all().filter(r => r.session_id === sid),
          capabilities: { absoluteChecklist: true },
        };
      }
      if (path === '/api/features/gu_actions/turns' && options.method === 'POST') {
        turns.push(structuredClone(options.body));
        return { status: 'accepted', request_key: options.body.request_key };
      }
      return null;
    },
  };
}

async function mountWorkspace({
  coreServer,
  storageMap = new Map(),
  lang = 'zh-CN',
  httpExtra = null,
  fetchHandler = null,
  mountGuActions = false,
  mountAsr = false,
  genuiFlags = { incremental_rendering: true, local_streaming_interaction: true },
} = {}) {
  const dom = createDom({ lang, storageMap });
  const toasts = [];
  const emitted = [];
  const auth = { authenticated: true, principal: 'alice', profile: 'default', allowed_sessions: ['s1'], allowed_seats: [] };
  const serverQueue = [];
  let qSeq = 0;

  const rt = createRuntime({
    root: dom.root,
    fixture: false,
    auth,
    genuiFlags,
    http: async (path, options = {}) => {
      if (httpExtra) {
        const custom = await httpExtra(path, options);
        if (custom !== undefined) return custom;
      }
      const coreRes = coreServer?.handleHttp(path, options);
      if (coreRes !== null && coreRes !== undefined) return coreRes;
      if (path.endsWith('/sessions')) return { data: [{ id: 's1', conversation_kind: 'ordinary' }] };
      if (path.endsWith('/targets')) return { version: 'v1', seats: [] };
      if (path.includes('/messages')) {
        return { session_id: 's1', data: coreServer ? [coreServer.historyRow()] : [] };
      }
      if (path.includes('/queue')) {
        const method = (options.method || 'GET').toUpperCase();
        if (method === 'GET') return { session_id: 's1', items: structuredClone(serverQueue) };
        if (method === 'POST') {
          const item = {
            queue_id: `q-${++qSeq}`,
            session_id: 's1',
            ...structuredClone(options.body),
            turn_context_snapshot: options.body?.turn_context ? structuredClone(options.body.turn_context) : null,
            status: 'queued',
          };
          serverQueue.push(item);
          return { item };
        }
        if (method === 'DELETE') {
          const hit = serverQueue.find(x => x.queue_id === options.body?.queue_id);
          if (hit) hit.status = options.body?.status === 'dispatched' ? 'dispatched' : 'cancelled';
          return { queue_id: options.body?.queue_id, status: hit?.status || 'cancelled' };
        }
      }
      if (path.includes('/runs/')) return { run_id: 'r1', session_id: 's1', status: 'completed' };
      if (path.includes('/asr/jobs')) return { jobs: [] };
      return {};
    },
    ui: {
      toast(msg) { toasts.push(msg); },
      refresh() {},
    },
  });

  const proto = {
    view: 'mimi',
    GROUPS: [],
    SIDES: [],
    BOTS: [],
    THREADS: { mimi: [] },
    FEED: [],
    attached: [],
    input: dom.input,
    thread: dom.thread,
    renderList() {},
    renderThread() {},
    'original:renderThread'() {},
    grow() {},
    go(v) { proto.view = v; },
    dango() { return ''; },
    guHTML() { return ''; },
    guSrcHTML() { return ''; },
    guPlainText() { return ''; },
    patchMessage() { return false; },
    releaseMessage() { return true; },
    threadScroll: {
      selectCalls: 0,
      beforeCalls: 0,
      changedCalls: 0,
      select() { this.selectCalls++; },
      beforeChange() { this.beforeCalls++; },
      changed() { this.changedCalls++; },
    },
  };
  rt.attachPrototype({
    get: k => proto[k],
    set: (k, v) => { proto[k] = v; },
    call: (k, ...a) => (typeof proto[k] === 'function' ? proto[k](...a) : undefined),
  });

  rt.ctx.on('chat:turn-context-error', e => emitted.push(['chat:turn-context-error', e]));

  const origFetch = globalThis.fetch;
  if (fetchHandler) {
    globalThis.fetch = fetchHandler;
  }

  await rt.mount(targetRole, 'target_role');
  await rt.mount(guRenderer, 'gu_renderer');
  if (mountGuActions) await rt.mount(guActions, 'gu_actions');
  if (mountAsr) await rt.mount(asr, 'asr');

  await rt.ctx.dispatch('chat:open', { session_id: 's1', view: 'mimi' });
  await tick(15);

  return {
    rt,
    ctx: rt.ctx,
    dom,
    proto,
    toasts,
    emitted,
    serverQueue,
    dispose() {
      rt.dispose();
      globalThis.fetch = origFetch;
    },
  };
}

/* ---------- 1. Control 2->3 continue + unrelated question + refresh retention ---------- */

test('V17M-W05-1: control 2->3 local edit does NOT submit; continue flushes via W07 port, unrelated question keeps 3, and refresh retains 3 + draft', async () => {
  const coreServer = makeCoreControlServer();
  const sharedStorage = new Map();
  const sentBodies = [];
  let runSeq = 0;

  const makeFetch = () => async (_url, init) => {
    const body = JSON.parse(init.body);
    sentBodies.push(body);
    const rid = `r-${++runSeq}`;
    const sse = makeControllableSSE();
    sse.push('run.started', { session_id: 's1', run_id: rid, seq: 1 });
    sse.push('assistant.completed', { session_id: 's1', run_id: rid, message_id: `am-${runSeq}`, content: `reply-${runSeq}`, seq: 2 });
    sse.push('run.completed', { session_id: 's1', run_id: rid, seq: 3 });
    sse.close();
    return sse.response;
  };

  // First tab lifecycle
  const ws1 = await mountWorkspace({
    coreServer,
    storageMap: sharedStorage,
    fetchHandler: makeFetch(),
  });
  try {
    const store = getRenderer(ws1.ctx);
    assert.equal(getBlockState(ws1.ctx, 'm-42', 'ui_0', { session_id: 's1' }).confirmed_state.days, 2);

    // Local control edit 2 -> 3 must NOT trigger a chat submission
    store.editControl('s1', 'm-42', 'ui_0', 'days', 3);
    assert.equal(sentBodies.length, 0, 'local control edit must stay separated from turn submission');
    assert.equal(coreServer.puts.length, 0, 'local draft edit has not been flushed yet');

    const preState = getBlockState(ws1.ctx, 'm-42', 'ui_0', { session_id: 's1' });
    assert.equal(preState.confirmed_state.days, 2);
    assert.equal(preState.draft_state.days, 3);
    assert.equal(preState.pending, true);

    // Composer shows a removable control_state chip for the edited control
    const ctrlChips = composerObjectsForSession(ws1.ctx, 's1').filter(o => o.kind === 'control_state');
    assert.equal(ctrlChips.length, 1);
    assert.equal(ctrlChips[0].ref_id, 'm-42:ui_0');
    assert.equal(ctrlChips[0].pending, true);
    assert.match(ctrlChips[0].title, /days=3/);

    // Turn 1: "Continue" flushes 2->3 to Core via W07 flushPendingControlState before sending
    ws1.dom.input.value = '继续生成 3 天计划';
    await ws1.ctx.dispatch('chat:send', { view: 'mimi' });
    await tick(20);

    assert.equal(coreServer.puts.length, 1, 'W07 flushPendingControlState persisted 2->3 to Core');
    assert.equal(coreServer.puts[0].name, 'days');
    assert.equal(coreServer.puts[0].value, 3);
    assert.equal(coreServer.puts[0].expected_version, 0);

    assert.equal(sentBodies.length, 1);
    const tc1 = sentBodies[0].turn_context;
    assert.equal(tc1.schema_version, TURN_CONTEXT_SCHEMA_VERSION);
    assert.equal(tc1.origin.session_id, 's1');
    assert.equal(tc1.origin.branch_path, 'main');
    assert.equal(tc1.origin.message_id, 'm-42');
    assert.equal(tc1.origin.block_id, 'ui_0');
    assert.equal(tc1.origin.expected_state_revision, 1);
    assert.equal(tc1.confirmed_state.days, 3);
    assert.equal(tc1.draft_state, null);
    assert.ok(tc1.objects.some(o => o.kind === 'control_state' && o.ref_id === 'm-42:ui_0' && o.version === '1'));

    // Turn 2: Unrelated question keeps Core control state at 3 (no extra PUT, no regression to 2)
    ws1.dom.input.value = '顺便问下京都明天天气怎么样？';
    await ws1.ctx.dispatch('chat:send', { view: 'mimi' });
    await tick(20);

    assert.equal(coreServer.puts.length, 1, 'unrelated question does not issue extra control PUT');
    assert.equal(sentBodies.length, 2);
    assert.equal(sentBodies[1].turn_context.confirmed_state.days, 3);
    assert.equal(sentBodies[1].turn_context.origin.expected_state_revision, 1);
    assert.equal(coreServer.coreStore.snapshot('s1', 'm-42').blocks[0].state.days, 3);

    // Stage an unsubmitted draft + mode before simulated page refresh
    ws1.dom.input.value = '刷新前写了一半的草稿';
    ws1.dom.input.dispatchEvent({ type: 'input' });
    await ws1.ctx.dispatch('chat:set-mode', { mode: 'study' });
  } finally {
    ws1.dispose();
  }

  // Simulated full page refresh: new DOM, new runtime, same sessionStorage + Core server
  const ws2 = await mountWorkspace({
    coreServer,
    storageMap: sharedStorage,
    fetchHandler: makeFetch(),
  });
  try {
    assert.equal(ws2.dom.input.value, '刷新前写了一半的草稿', 'draft retained across refresh');
    assert.equal(turnModeForSession(ws2.ctx, 's1'), 'study', 'turn mode retained across refresh');
    const restoredState = getBlockState(ws2.ctx, 'm-42', 'ui_0', { session_id: 's1' });
    assert.equal(restoredState.confirmed_state.days, 3, 'Core control value 3 retained across refresh');
    assert.equal(restoredState.state_revision, 1);
    assert.equal(restoredState.draft_state, null);

    // Turn 3 after refresh still sends confirmed_state.days === 3 and mode === 'study'
    await ws2.ctx.dispatch('chat:send', { view: 'mimi' });
    await tick(20);
    assert.equal(sentBodies.length, 3);
    assert.equal(sentBodies[2].turn_context.mode, 'study');
    assert.equal(sentBodies[2].turn_context.confirmed_state.days, 3);
    assert.equal(sentBodies[2].turn_context.origin.expected_state_revision, 1);
  } finally {
    ws2.dispose();
  }
});

/* ---------- 2. Queue snapshot freeze (3 queued then edited to 4) ---------- */

test('V17M-W05-2: queued item freezes turn_context (days=3, mode=study, artifact v1) at enqueue time; later edits to 4/brainstorm/v2 never alter queued turn', async () => {
  const coreServer = makeCoreControlServer();
  const v1Sha = sha256Hex('plan v1 bytes');
  const v2Sha = sha256Hex('plan v2 bytes');
  const sentBodies = [];
  let r1Stream = null;
  let turnNum = 0;

  const ws = await mountWorkspace({
    coreServer,
    fetchHandler: async (_url, init) => {
      const body = JSON.parse(init.body);
      sentBodies.push(body);
      turnNum++;
      if (turnNum === 1) {
        r1Stream = makeControllableSSE();
        r1Stream.push('run.started', { session_id: 's1', run_id: 'r-busy-1', seq: 1 });
        return r1Stream.response;
      }
      const sse = makeControllableSSE();
      sse.push('run.started', { session_id: 's1', run_id: `r-busy-${turnNum}`, seq: 1 });
      sse.push('assistant.completed', { session_id: 's1', run_id: `r-busy-${turnNum}`, message_id: `m-out-${turnNum}`, content: 'ok', seq: 2 });
      sse.push('run.completed', { session_id: 's1', run_id: `r-busy-${turnNum}`, seq: 3 });
      sse.close();
      return sse.response;
    },
  });

  try {
    // Start active run r-busy-1
    const firstTurn = ws.ctx.dispatch('chat:send', { value: '先分析背景', view: 'mimi' });
    await tick(20);

    // Edit control 2 -> 3, switch mode to 'study', attach artifact v1
    const store = getRenderer(ws.ctx);
    store.editControl('s1', 'm-42', 'ui_0', 'days', 3);
    await ws.ctx.dispatch('chat:set-mode', { mode: 'study' });
    await ws.ctx.dispatch('chat:attach-object', {
      object: { kind: 'artifact', ref_id: 'art-plan', version: 'v1', checksum: v1Sha, title: 'plan.md' },
    });

    // Submit while busy -> enqueues with frozen snapshot (days=3, rev=1, study, art-plan@v1)
    ws.dom.input.value = '按 3 天方案执行';
    const queued = await ws.ctx.dispatch('chat:send', { view: 'mimi' });
    assert.equal(queued.status, 'queued');
    assert.equal(queued.turn_context.confirmed_state.days, 3);
    assert.equal(queued.turn_context.origin.expected_state_revision, 1);
    assert.equal(queued.turn_context.mode, 'study');
    assert.ok(queued.turn_context.objects.some(o => o.kind === 'artifact' && o.ref_id === 'art-plan' && o.version === 'v1' && o.checksum === `sha256:${v1Sha}`));
    assert.ok(Object.isFrozen(queued.turn_context), 'queued turn_context snapshot must be frozen');

    // Verify server /queue POST received the exact frozen context
    assert.equal(ws.serverQueue.length, 1);
    assert.equal(ws.serverQueue[0].turn_context.confirmed_state.days, 3);
    assert.equal(ws.serverQueue[0].turn_context.mode, 'study');

    // Now mutate live UI BEFORE r-busy-1 finishes: edit control 3 -> 4, mode -> brainstorm, attach v2
    store.editControl('s1', 'm-42', 'ui_0', 'days', 4);
    await ws.ctx.dispatch('chat:set-mode', { mode: 'brainstorm' });
    await ws.ctx.dispatch('chat:attach-object', {
      object: { kind: 'artifact', ref_id: 'art-plan', version: 'v2', checksum: v2Sha, title: 'plan-v2.md' },
    });

    // Queued item MUST remain completely unchanged at days=3, study, v1!
    const pendingNow = queuedMessagesForSession(ws.ctx, 's1');
    assert.equal(pendingNow.length, 1);
    assert.equal(pendingNow[0].turn_context.confirmed_state.days, 3);
    assert.equal(pendingNow[0].turn_context.mode, 'study');
    assert.ok(pendingNow[0].turn_context.objects.some(o => o.ref_id === 'art-plan' && o.version === 'v1'));
    assert.ok(!pendingNow[0].turn_context.objects.some(o => o.version === 'v2'));

    // Finish r-busy-1 -> queue drains automatically with the frozen days=3 snapshot
    r1Stream.push('run.completed', { session_id: 's1', run_id: 'r-busy-1', seq: 2 });
    r1Stream.close();
    await firstTurn;
    await tick(35);

    assert.equal(sentBodies.length, 2);
    const dispatchedQueuedTc = sentBodies[1].turn_context;
    assert.equal(sentBodies[1].message, '按 3 天方案执行');
    assert.equal(dispatchedQueuedTc.confirmed_state.days, 3, 'queued turn must execute with frozen days=3, NOT 4');
    assert.equal(dispatchedQueuedTc.origin.expected_state_revision, 1);
    assert.equal(dispatchedQueuedTc.mode, 'study');
    assert.ok(dispatchedQueuedTc.objects.some(o => o.kind === 'artifact' && o.ref_id === 'art-plan' && o.version === 'v1'));
    assert.ok(!dispatchedQueuedTc.objects.some(o => o.version === 'v2'));

    // Subsequent live send now flushes 4 -> rev 2 and sends brainstorm + v2
    ws.dom.input.value = '再按 4 天头脑风暴';
    await ws.ctx.dispatch('chat:send', { view: 'mimi' });
    await tick(20);
    assert.equal(sentBodies.length, 3);
    assert.equal(sentBodies[2].turn_context.confirmed_state.days, 4);
    assert.equal(sentBodies[2].turn_context.origin.expected_state_revision, 2);
    assert.equal(sentBodies[2].turn_context.mode, 'brainstorm');
    assert.ok(sentBodies[2].turn_context.objects.some(o => o.kind === 'artifact' && o.version === 'v2' && o.checksum === `sha256:${v2Sha}`));
  } finally {
    ws.dispose();
  }
});

/* ---------- 3. Wrong-branch / unauthorized object denial with recoverable error UI ---------- */

test('V17M-W05-3: wrong-branch and unauthorized object rejections preserve draft, show recoverable error banner/toast, and allow clean recovery', async () => {
  const coreServer = makeCoreControlServer();
  let mode = 'branch_mismatch';
  const sentBodies = [];

  const ws = await mountWorkspace({
    coreServer,
    lang: 'en',
    fetchHandler: async (_url, init) => {
      const body = JSON.parse(init.body);
      sentBodies.push(body);
      if (mode === 'branch_mismatch') {
        return new Response(
          JSON.stringify({ error: { code: 'TURN_CONTEXT_BRANCH_MISMATCH', message: 'Branch "main" does not match active branch "branch-2"' } }),
          { status: 409, headers: { 'Content-Type': 'application/json' } },
        );
      }
      if (mode === 'object_forbidden') {
        return new Response(
          JSON.stringify({ error: { code: 'TURN_CONTEXT_OBJECT_FORBIDDEN', message: 'Artifact is not authorized for this session' } }),
          { status: 403, headers: { 'Content-Type': 'application/json' } },
        );
      }
      const sse = makeControllableSSE();
      sse.push('run.started', { session_id: 's1', run_id: 'r-ok', seq: 1 });
      sse.push('run.completed', { session_id: 's1', run_id: 'r-ok', seq: 2 });
      sse.close();
      return sse.response;
    },
  });

  try {
    // 3a. Client-side forged path and cross-session object attachment fail closed with recoverable error UI
    await assert.rejects(
      ws.ctx.dispatch('chat:attach-object', {
        object: { kind: 'artifact', ref_id: '/Users/alice/private/secret.txt', title: 'secret.txt' },
      }),
      err => err.code === 'TURN_CONTEXT_FORGED_PATH',
    );
    assert.equal(turnErrorForSession(ws.ctx, 's1')?.code, 'TURN_CONTEXT_FORGED_PATH');
    assert.equal(ws.dom.composer.querySelector('[data-composer-turn-error]').hidden, false);

    await assert.rejects(
      ws.ctx.dispatch('chat:attach-object', {
        session_id: 's-other',
        object: { kind: 'material', ref_id: 'mat-foreign', title: 'foreign.pdf' },
      }),
      err => err.code === 'TURN_CONTEXT_SESSION_MISMATCH',
    );
    assert.equal(composerObjectsForSession(ws.ctx, 's1').length, 0);

    // 3b. Wrong-branch server denial (409 TURN_CONTEXT_BRANCH_MISMATCH)
    ws.dom.input.value = 'Draft that must survive branch error';
    await ws.ctx.dispatch('chat:attach-object', {
      object: { kind: 'artifact', ref_id: 'art-ok', version: 'v1', title: 'summary.md' },
    });
    await assert.rejects(
      ws.ctx.dispatch('chat:send', { view: 'mimi' }),
      err => err.code === 'TURN_CONTEXT_BRANCH_MISMATCH' || err.status === 409,
    );
    assert.equal(ws.dom.input.value, 'Draft that must survive branch error', 'draft text preserved on branch mismatch');
    assert.equal(composerObjectsForSession(ws.ctx, 's1').length, 1, 'attached chip preserved on branch mismatch');
    const errBanner = ws.dom.composer.querySelector('[data-composer-turn-error]');
    assert.equal(errBanner.hidden, false);
    assert.equal(errBanner.dataset.errorCode, 'TURN_CONTEXT_BRANCH_MISMATCH');
    assert.ok(errBanner.querySelector('[data-act="chat:recover"]'), 'recovery refresh button visible');
    assert.ok(ws.toasts.some(m => /branch/i.test(m)));

    // 3c. Unauthorized object server denial (403 TURN_CONTEXT_OBJECT_FORBIDDEN)
    mode = 'object_forbidden';
    await assert.rejects(
      ws.ctx.dispatch('chat:send', { view: 'mimi' }),
      err => err.code === 'TURN_CONTEXT_OBJECT_FORBIDDEN' || err.status === 403,
    );
    assert.equal(ws.dom.input.value, 'Draft that must survive branch error');
    assert.equal(errBanner.dataset.errorCode, 'TURN_CONTEXT_OBJECT_FORBIDDEN');
    assert.ok(errBanner.querySelector('[data-act="chat:clear-objects"]'), 'clear-objects recovery button shown for forbidden object');

    // User recovers by clearing unauthorized object chip and retrying -> succeeds!
    await ws.ctx.dispatch('chat:clear-objects', {});
    assert.equal(composerObjectsForSession(ws.ctx, 's1').length, 0);
    assert.equal(errBanner.hidden, true, 'error banner clears after recovery action');

    mode = 'ok';
    await ws.ctx.dispatch('chat:send', { view: 'mimi' });
    await tick(15);
    assert.equal(ws.dom.input.value, '', 'draft clears only after successful recovery send');
    assert.equal(turnErrorForSession(ws.ctx, 's1'), null);
  } finally {
    ws.dispose();
  }
});

/* ---------- 4. Zero duplicate prompt_hint append ---------- */

test('V17M-W05-4: mimi:evidence-followup attaches removable chip with ZERO raw prompt_hint duplication even when legacy shell and artifact hooks both fire', async () => {
  const coreServer = makeCoreControlServer();
  const v1Sha = sha256Hex('report html v1');
  const ws = await mountWorkspace({ coreServer });

  try {
    const promptHint = '继续处理产物「report.html @v1」（art-rpt）：';

    // Simulate legacy main.js listener (runs on ctx.emit)
    const offLegacyMain = ws.ctx.on('mimi:evidence-followup', detail => {
      const hint = String(detail?.prompt_hint || '').trim();
      if (hint) {
        ws.dom.input.value = ws.dom.input.value.trim()
          ? `${ws.dom.input.value.trimEnd()}\n${hint}`
          : hint;
      }
    });

    // User already typed real instructions in composer
    ws.dom.input.value = '帮我把第三节改成对比表格';
    ws.dom.input.dispatchEvent({ type: 'input' });

    const detail = {
      prompt_hint: promptHint,
      selected_refs: ['art-rpt'],
      entity: 'report.html',
      request_key: 'rk-art-1',
      session_id: 's1',
      message_id: 'm-42',
      artifact: {
        ref: 'art-rpt',
        output_ref: 'art-rpt',
        name: 'report.html',
        version: 'v1',
        sha256: v1Sha,
      },
    };

    // Simulate artifact card click: dispatches ctx.emit + DOM CustomEvent + legacy triggerComposerHook!
    const simulateLegacyClick = () => {
      ws.ctx.emit('mimi:evidence-followup', detail);
      ws.dom.root.dispatchEvent({ type: 'mimi:evidence-followup', detail });
      // Legacy triggerComposerHook synchronously appends prompt_hint a second time:
      ws.dom.input.value = ws.dom.input.value
        ? `${ws.dom.input.value}\n${detail.prompt_hint}`
        : detail.prompt_hint;
    };

    simulateLegacyClick();
    await tick(5);
    // Repeated click after dedupe window still produces zero duplicates
    await tick(90);
    simulateLegacyClick();
    await tick(5);

    assert.equal(
      ws.dom.input.value,
      '帮我把第三节改成对比表格',
      'user draft stays clean with ZERO raw prompt_hint appended or duplicated',
    );
    const chips = composerObjectsForSession(ws.ctx, 's1');
    assert.equal(chips.length, 1, 'repeated follow-up clicks produce exactly 1 deduplicated chip');
    assert.equal(chips[0].kind, 'artifact');
    assert.equal(chips[0].ref_id, 'art-rpt');
    assert.equal(chips[0].version, 'v1');
    assert.equal(chips[0].checksum, `sha256:${v1Sha}`);

    // Pure text-only follow-up (no structured object) also never duplicates prompt_hint
    ws.dom.input.value = '';
    const textOnlyDetail = {
      prompt_hint: '继续追问这个概念',
      request_key: 'rk-text-only',
      session_id: 's1',
    };
    ws.ctx.emit('mimi:evidence-followup', textOnlyDetail);
    ws.dom.input.value = `${ws.dom.input.value}\n${textOnlyDetail.prompt_hint}`;
    await tick(5);
    assert.equal(ws.dom.input.value, '继续追问这个概念', 'text-only fallback prompt_hint appears at most once');

    offLegacyMain();
  } finally {
    ws.dispose();
  }
});

/* ---------- 5. Artifact version / material / source / agent_result chips & workshop follow-up ---------- */

test('V17M-W05-5: composer renders removable material, artifact(version+checksum), source(title+URL), and agent_result chips; workshop artifact follow-up submits canonical turn_context', async () => {
  const coreServer = makeCoreControlServer();
  const matSha = sha256Hex('slides pdf bytes');
  const artSha = sha256Hex('artifact v2 html bytes');
  const sentBodies = [];

  const ws = await mountWorkspace({
    coreServer,
    lang: 'en',
    fetchHandler: async (_url, init) => {
      sentBodies.push(JSON.parse(init.body));
      const sse = makeControllableSSE();
      sse.push('run.started', { session_id: 's1', run_id: 'r-chips', seq: 1 });
      sse.push('run.completed', { session_id: 's1', run_id: 'r-chips', seq: 2 });
      sse.close();
      return sse.response;
    },
  });

  try {
    // 1. Staged material from U09 attachments:changed
    ws.ctx.emit('attachments:changed', {
      session_id: 's1',
      attachments: [
        {
          request_key: 'mat-rk-1',
          status: 'registered',
          original_name: 'slides.pdf',
          material_ref: {
            material_id: 'm-slides',
            original_name: 'slides.pdf',
            sha256: matSha,
            revision: 3,
            mime: 'application/pdf',
          },
        },
      ],
    });

    // 2. Artifact attached via W05 workshop/artifacts.js (no raw prompt_hint appended!)
    const artMeta = {
      output_ref: 'art-deck',
      name: 'deck-summary.html',
      version: 'v2',
      sha256: artSha,
      mime: 'text/html',
      status: 'verified',
      session_id: 's1',
    };
    const attachRes = await attachArtifactFollowup(ws.ctx, artMeta);
    assert.equal(attachRes.attached, true);
    assert.equal(ws.dom.input.value, '', 'attachArtifactFollowup does NOT stuff raw prompt_hint into composer textarea');

    // 3. Source with real title + URL, and agent_result
    await ws.ctx.dispatch('chat:attach-object', {
      objects: [
        {
          kind: 'source',
          ref_id: 'src-rfc',
          title: 'RFC 9110 HTTP Semantics',
          source_url: 'https://www.rfc-editor.org/rfc/rfc9110',
        },
        {
          kind: 'agent_result',
          ref_id: 'exec-42',
          version: '1',
          title: 'Benchmark run PASS',
        },
      ],
    });

    // Verify all 4 chips render cleanly in [data-composer-objects]
    const tray = ws.dom.composer.querySelector('[data-composer-objects]');
    assert.equal(tray.hidden, false);
    const chipEls = tray.querySelectorAll('[data-composer-object]');
    assert.equal(chipEls.length, 4);

    const artChipEl = chipEls.find(el => el.dataset.objectKind === 'artifact');
    assert.ok(artChipEl);
    assert.equal(artChipEl.dataset.version, 'v2');
    assert.equal(artChipEl.dataset.checksum, `sha256:${artSha}`);
    assert.equal(artChipEl.querySelector('[data-object-version]').textContent, '@v2');
    assert.equal(artChipEl.querySelector('[data-object-checksum]').textContent, `sha256:${artSha.slice(0, 8)}`);

    const srcChipEl = chipEls.find(el => el.dataset.objectKind === 'source');
    assert.ok(srcChipEl);
    assert.equal(srcChipEl.querySelector('[data-object-title]').textContent, 'RFC 9110 HTTP Semantics');
    const linkEl = srcChipEl.querySelector('[data-object-source-link]');
    assert.equal(linkEl.getAttribute('href'), 'https://www.rfc-editor.org/rfc/rfc9110');

    const matChipEl = chipEls.find(el => el.dataset.objectKind === 'material');
    assert.ok(matChipEl);
    assert.equal(matChipEl.dataset.refId, 'mat-rk-1');
    assert.equal(matChipEl.dataset.checksum, `sha256:${matSha}`);

    // Remove agent_result chip via chat:remove-object
    const agentChipEl = chipEls.find(el => el.dataset.objectKind === 'agent_result');
    await ws.ctx.dispatch('chat:remove-object', { chip_id: agentChipEl.dataset.chipId });
    assert.equal(tray.querySelectorAll('[data-composer-object]').length, 3);

    // Send turn from composer -> turn_context carries material, artifact(v2+sha256), and source(title+URL)
    ws.dom.input.value = 'Synthesize these materials';
    await ws.ctx.dispatch('chat:send', { view: 'mimi' });
    await tick(20);

    assert.equal(sentBodies.length, 1);
    const objs = sentBodies[0].turn_context.objects;
    assert.equal(objs.length, 3);
    assert.ok(objs.some(o => o.kind === 'material' && o.ref_id === 'mat-rk-1' && o.checksum === `sha256:${matSha}` && o.version === '3'));
    assert.ok(objs.some(o => o.kind === 'artifact' && o.ref_id === 'art-deck' && o.version === 'v2' && o.checksum === `sha256:${artSha}`));
    assert.ok(objs.some(o => o.kind === 'source' && o.title === 'RFC 9110 HTTP Semantics' && o.source_url === 'https://www.rfc-editor.org/rfc/rfc9110'));
    assert.ok(!objs.some(o => o.kind === 'agent_result'), 'removed chip must not be sent');

    // Workshop submitArtifactFollowup preserves unrelated composer draft and deduplicates repeated clicks
    ws.dom.input.value = 'Unrelated draft being composed';
    const followup = createWorkshopArtifactFollowup(ws.ctx);
    await followup.submit(artMeta, { text: 'Convert deck v2 to speaker notes', turn_mode: 'brainstorm', view: 'mimi' });
    const dup = await followup.submit(artMeta, { text: 'Convert deck v2 to speaker notes', turn_mode: 'brainstorm', view: 'mimi' });
    assert.equal(dup.deduplicated, true);
    await tick(15);

    assert.equal(sentBodies.length, 2);
    assert.equal(sentBodies[1].message, 'Convert deck v2 to speaker notes');
    assert.equal(sentBodies[1].turn_context.mode, 'brainstorm');
    assert.ok(sentBodies[1].turn_context.objects.some(o => o.kind === 'artifact' && o.ref_id === 'art-deck' && o.version === 'v2' && o.checksum === `sha256:${artSha}`));
    assert.equal(ws.dom.input.value, 'Unrelated draft being composed', 'artifact followup does not wipe unrelated composer draft');

    // Forged host path rejected by artifactToTurnObject
    assert.throws(
      () => artifactToTurnObject({ ref: '/etc/passwd', name: 'passwd' }),
      err => err.code === 'TURN_CONTEXT_FORGED_PATH',
    );
  } finally {
    ws.dispose();
  }
});

/* ---------- 6. Button.turn parity, Steer parity, and stop/stop-rec separation ---------- */

test('V17M-W05-6: Button.turn flushes W07 control drafts and sends canonical v17m-turn-context/1; Steer carries turn_context; chat:stop and stop-rec stay strictly separated', async () => {
  const coreServer = makeCoreControlServer();
  const steerRequests = [];
  let activeStream = null;

  const ws = await mountWorkspace({
    coreServer,
    mountGuActions: true,
    mountAsr: true,
    httpExtra: async (path, options = {}) => {
      if (path.endsWith('/runs/r-live/steer') && options.method === 'POST') {
        steerRequests.push(structuredClone(options.body));
        return { object: 'hermes.run.steer', run_id: 'r-live', session_id: 's1', accepted: true };
      }
      return undefined;
    },
    fetchHandler: async () => {
      activeStream = makeControllableSSE();
      activeStream.push('run.started', { session_id: 's1', run_id: 'r-live', seq: 1, steer_supported: true });
      return activeStream.response;
    },
  });

  try {
    // 6a. Button.turn parity: local W07 NumberInput edit 2 -> 3 is flushed BEFORE Button.turn submits
    const store = getRenderer(ws.ctx);
    store.editControl('s1', 'm-42', 'ui_0', 'days', 3);
    const snapBefore = store.snapshot('s1', 'm-42');
    const actionKey = Object.keys(snapBefore.blocks[0].actions)[0];
    assert.ok(actionKey);

    const receipt = await ws.ctx.dispatch('gu-btn', {
      dataset: {
        sessionId: 's1',
        messageId: 'm-42',
        blockId: 'ui_0',
        k: actionKey,
        stateRevision: '0',
      },
      turn_mode: 'study',
    });
    assert.equal(receipt.status, 'accepted');
    assert.equal(coreServer.puts.length, 1, 'W07 draft edit flushed to Core prior to Button.turn');
    assert.equal(coreServer.puts[0].value, 3);
    assert.equal(coreServer.turns.length, 1);

    const turnBody = coreServer.turns[0];
    assert.equal(turnBody.state_revision, 1);
    assert.equal(turnBody.turn_context.schema_version, TURN_CONTEXT_SCHEMA_VERSION);
    assert.equal(turnBody.turn_context.mode, 'study');
    assert.equal(turnBody.turn_context.origin.session_id, 's1');
    assert.equal(turnBody.turn_context.origin.message_id, 'm-42');
    assert.equal(turnBody.turn_context.origin.block_id, 'ui_0');
    assert.equal(turnBody.turn_context.origin.expected_state_revision, 1);
    assert.equal(turnBody.turn_context.origin.request_key, turnBody.request_key);
    assert.equal(turnBody.turn_context.confirmed_state.days, 3);
    assert.equal(turnBody.turn_context.draft_state, null);
    assert.ok(turnBody.turn_context.objects.some(o => o.kind === 'control_state' && o.ref_id === 'm-42:ui_0' && o.version === '1'));

    // 6b. Steer parity: mid-run steer carries canonical turn_context with confirmed state & mode
    const liveTurn = ws.ctx.dispatch('chat:send', { value: '开始规划行程', view: 'mimi' });
    await tick(20);

    await ws.ctx.dispatch('chat:set-mode', { mode: 'brainstorm' });
    const steerReceipt = await ws.ctx.dispatch('chat:steer', { value: '优先考虑公共交通', view: 'mimi' });
    assert.equal(steerReceipt.confirmed, true);
    assert.equal(steerRequests.length, 1);
    assert.equal(steerRequests[0].turn_context.schema_version, TURN_CONTEXT_SCHEMA_VERSION);
    assert.equal(steerRequests[0].turn_context.mode, 'brainstorm');
    assert.equal(steerRequests[0].turn_context.confirmed_state.days, 3);
    assert.equal(steerRequests[0].turn_context.origin.expected_state_revision, 1);

    // 6c. chat:stop vs stop-rec separation & scroll preservation remain intact
    const chatStopBtn = ws.dom.comp.querySelector('[data-act="chat:stop"]');
    const recStopBtn = ws.dom.comp.querySelector('[data-act="stop-rec"]');
    assert.ok(chatStopBtn && recStopBtn && chatStopBtn !== recStopBtn);
    assert.equal(chatStopBtn.hidden, false, 'chat:stop visible while run is active');
    await assert.rejects(ws.ctx.dispatch('stop-rec', {}), /not_recording/, 'stop-rec remains bound exclusively to ASR');

    activeStream.push('run.completed', { session_id: 's1', run_id: 'r-live', seq: 2 });
    activeStream.close();
    await liveTurn;
    await tick(15);
    assert.equal(chatStopBtn.hidden, true, 'chat:stop hides once run completes');
  } finally {
    ws.dispose();
  }
});

/* ---------- 7. Pure builder unit checks (normalization, error classification, buildArtifactFollowupContext) ---------- */

test('V17M-W05-7: pure turn-context normalization rejects host paths/bad URLs and buildArtifactFollowupContext produces strict wire schema', async () => {
  assert.equal(normalizeTurnObject({ kind: 'artifact', ref_id: 'file:///tmp/x' }), null);
  assert.throws(
    () => normalizeTurnObject({ kind: 'material', ref_id: '../escape' }, { strict: true }),
    err => err.code === 'TURN_CONTEXT_FORGED_PATH',
  );
  assert.throws(
    () => normalizeTurnObject({ kind: 'source', ref_id: 's-1', source_url: 'javascript:alert(1)' }, { strict: true }),
    err => err.code === 'TURN_CONTEXT_FORGED_PATH',
  );

  const sha = sha256Hex('verified artifact body');
  const tc = await buildArtifactFollowupContext(
    { output_ref: 'art-99', version: 'v3', sha256: sha, name: 'brief.md', session_id: 's1' },
    null,
    { session_id: 's1', branch_path: 'branch-a', mode: 'study', request_key: 'rk-99' },
  );
  assert.deepEqual(Object.keys(tc).sort(), ['confirmed_state', 'draft_state', 'mode', 'origin', 'objects', 'schema_version'].sort());
  assert.equal(tc.schema_version, TURN_CONTEXT_SCHEMA_VERSION);
  assert.equal(tc.mode, 'study');
  assert.deepEqual(tc.origin, { session_id: 's1', branch_path: 'branch-a', request_key: 'rk-99' });
  assert.deepEqual(tc.objects, [{ kind: 'artifact', ref_id: 'art-99', version: 'v3', checksum: `sha256:${sha}`, title: 'brief.md' }]);
  assert.deepEqual(tc.confirmed_state, {});
  assert.equal(tc.draft_state, null);

  const snap = snapshotTurnContext(tc);
  assert.ok(Object.isFrozen(snap));
  assert.ok(Object.isFrozen(snap.objects[0]));

  const classifiedBranch = classifyTurnContextError({ code: 'TURN_CONTEXT_BRANCH_MISMATCH', status: 409 }, { documentElement: { lang: 'en' } });
  assert.equal(classifiedBranch.recoverable, true);
  assert.equal(classifiedBranch.recoveryAction, 'recover');
  const classifiedObj = classifyTurnContextError({ code: 'TURN_CONTEXT_OBJECT_FORBIDDEN', status: 403 }, { documentElement: { lang: 'en' } });
  assert.equal(classifiedObj.recoveryAction, 'remove_objects');

  const emptyTc = await buildTurnContext({ session_id: 's1', branch_path: 'main', mode: 'normal' });
  assert.deepEqual(emptyTc.confirmed_state, {});
  assert.equal(emptyTc.draft_state, null);
});
