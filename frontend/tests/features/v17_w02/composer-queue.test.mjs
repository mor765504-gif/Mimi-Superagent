import test from 'node:test';
import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';
import targetRole, {
  pendingFeedbackForSession,
  queuedMessagesForSession,
  steerCapabilityForSession,
} from '../../../web/features/target_role/feature.js';
import { ChatSender, isConfirmedSteerReceipt } from '../../../web/shared/chat/send.js';
import { createChatQueue } from '../../../web/shared/chat/queue.js';
import asr from '../../../web/features/asr/feature.js';
import attachments from '../../../web/features/attachments/feature.js';
import { createRuntime } from '../../../web/shell/runtime.js';

globalThis.crypto ||= webcrypto;

function sseFrame(name, data) {
  return `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`;
}

function makeControllableSSE() {
  let controllerRef;
  const stream = new ReadableStream({
    start(c) { controllerRef = c; },
  });
  const encoder = new TextEncoder();
  return {
    response: new Response(stream, {
      status: 200,
      headers: { 'Content-Type': 'text/event-stream' },
    }),
    push(name, payload) {
      controllerRef.enqueue(encoder.encode(sseFrame(name, payload)));
    },
    close() {
      try { controllerRef.close(); } catch {}
    },
    error(err) {
      try { controllerRef.error(err); } catch {}
    },
  };
}

function createDom(lang = 'zh-CN', { preseedChatStop = false } = {}) {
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

  const storageMap = new Map();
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

  const composer = new MiniEl(doc, 'form'); composer.id = 'composer'; composer.className = 'composer';
  const attach = new MiniEl(doc, 'div'); attach.id = 'attach'; attach.className = 'attach';
  const comp = new MiniEl(doc, 'div'); comp.id = 'comp'; comp.className = 'comp';
  const addBtn = new MiniEl(doc, 'button'); addBtn.className = 'ghost add'; addBtn.dataset.act = 'mention-menu';
  const input = new MiniEl(doc, 'textarea'); input.id = 'input';
  const recTime = new MiniEl(doc, 'span'); recTime.id = 'rec-time';
  const sendBtn = new MiniEl(doc, 'button'); sendBtn.className = 'round send'; sendBtn.type = 'submit';
  const recBtn = new MiniEl(doc, 'button'); recBtn.className = 'round recb'; recBtn.type = 'button'; recBtn.dataset.act = 'stop-rec';
  comp.append(addBtn, input, recTime, sendBtn);
  if (preseedChatStop) {
    const preStop = new MiniEl(doc, 'button');
    preStop.className = 'round stop-gen';
    preStop.type = 'button';
    preStop.dataset.act = 'chat:stop';
    preStop.hidden = true;
    comp.append(preStop);
  }
  comp.append(recBtn);
  composer.append(attach, comp);
  root.append(ident, scroll, composer);

  return { doc, root, ident, thread, composer, attach, comp, input, sendBtn, recBtn, MiniEl };
}

function makeTestHarness({ httpHandler, preseedChatStop = false, dispatchOverride = null } = {}) {
  const dom = createDom('zh-CN', { preseedChatStop });
  const protoState = {
    view: 'mimi',
    GROUPS: [],
    SIDES: [],
    BOTS: [{ id: 'mimi', name: '秘秘' }],
    THREADS: {},
    attached: [],
    input: dom.input,
    thread: dom.thread,
  };
  const listeners = new Map();
  const emitted = [];
  const dispatches = [];
  const toasts = [];

  const ctx = {
    root: dom.root,
    fixture: false,
    auth: Object.freeze({
      authenticated: true,
      principal: 'alice',
      profile: 'default',
      allowed_sessions: ['s1', 's2'],
      allowed_seats: ['mimi'],
    }),
    slots: {
      app: dom.root,
      ident: dom.ident,
      thread: dom.thread,
      composer: dom.composer,
      attach: dom.attach,
      comp: dom.comp,
      input: dom.input,
      'rec-time': dom.root.querySelector('#rec-time'),
    },
    hostFeatures: [],
    genuiFlags: {},
    ui: { toast: msg => toasts.push(msg) },
    prototype: {
      get: k => protoState[k],
      set: (k, v) => { protoState[k] = v; },
      call: (k, ...args) => {
        if (k === 'go') {
          protoState.view = args[0];
          ctx.emit('shell:view', { id: args[0] });
        }
        if (k === 'original:renderThread' || k === 'renderThread') {
          dom.thread.replaceChildren();
          for (const m of protoState.THREADS[protoState.view] || []) {
            if (m.me) {
              const mine = new dom.MiniEl(dom.doc, 'div');
              mine.className = 'mine';
              dom.thread.append(mine);
            } else {
              const grp = new dom.MiniEl(dom.doc, 'div');
              grp.className = 'grp';
              const bub = new dom.MiniEl(dom.doc, 'div');
              bub.className = 'bub';
              grp.append(bub);
              dom.thread.append(grp);
            }
          }
        }
      },
    },
    on(name, fn) {
      if (!listeners.has(name)) listeners.set(name, new Set());
      listeners.get(name).add(fn);
      return () => listeners.get(name)?.delete(fn);
    },
    emit(name, payload) {
      emitted.push([name, payload]);
      for (const fn of listeners.get(name) || []) fn(payload);
    },
    async dispatch(name, payload = {}) {
      dispatches.push([name, payload]);
      if (dispatchOverride) {
        const res = await dispatchOverride(name, payload, ctx);
        if (res !== undefined) return res;
      }
      if (targetRole.actions[name]) return targetRole.actions[name](payload, ctx);
      const err = new Error(`Unavailable: ${name}`);
      err.code = 'FEATURE_UNAVAILABLE';
      throw err;
    },
    http: httpHandler,
  };

  return { dom, ctx, protoState, emitted, dispatches, toasts };
}

test('V17-W02-1 (A01): separates chat:stop from U10 stop-rec, preserves ASR voice semantics, and awaits authoritative terminal stop readback without treating SSE abort as stopped', async () => {
  const stopRequests = [];
  let runStatus = 'running';
  const messages = [];

  const harness = makeTestHarness({
    httpHandler: async (path, options = {}) => {
      if (path.endsWith('/sessions')) return { data: [{ id: 's1', conversation_kind: 'ordinary' }] };
      if (path.endsWith('/targets')) return { version: 'v1', seats: [{ seat_id: 'mimi', name: '秘秘', available: true, model_id: 'm1' }] };
      if (path.endsWith('/queue')) return { data: [] };
      if (path.endsWith('/runs/r1/stop')) {
        stopRequests.push(options.body);
        runStatus = 'stopping';
        setTimeout(() => { runStatus = 'cancelled'; }, 25);
        return { run_id: 'r1', session_id: 's1', scope: options.body.scope, status: 'stopping', terminal: false };
      }
      if (path.endsWith('/runs/r-sse-drop')) {
        return { run_id: 'r-sse-drop', session_id: 's1', status: 'running' };
      }
      if (path.endsWith('/runs/r1')) {
        return { run_id: 'r1', session_id: 's1', status: runStatus };
      }
      if (path.endsWith('/runs/r2')) {
        return { run_id: 'r2', session_id: 's1', status: 'completed' };
      }
      if (path.includes('/messages')) {
        return { session_id: 's1', data: [...messages] };
      }
      return {};
    },
  });

  const origFetch = globalThis.fetch;
  let activeStream = null;
  let streamCall = 0;
  globalThis.fetch = async () => {
    streamCall++;
    if (streamCall === 1) {
      // First check: SSE stream disconnects abruptly WITHOUT terminal event while backend run is STILL running!
      const drop = makeControllableSSE();
      drop.push('run.started', { session_id: 's1', run_id: 'r-sse-drop', seq: 1, user_message: { role: 'user', content: 'drop test' } });
      drop.close();
      return drop.response;
    }
    if (streamCall === 2) {
      activeStream = makeControllableSSE();
      activeStream.push('run.started', { session_id: 's1', run_id: 'r1', seq: 1, user_message: { role: 'user', content: 'long generation' } });
      activeStream.push('assistant.delta', { session_id: 's1', run_id: 'r1', message_id: 'm1', delta: 'part 1...', seq: 2 });
      return activeStream.response;
    }
    const next = makeControllableSSE();
    next.push('run.started', { session_id: 's1', run_id: 'r2', seq: 1, user_message: { role: 'user', content: 'after stop' } });
    next.push('assistant.completed', { session_id: 's1', run_id: 'r2', message_id: 'm2', content: 'ready again', seq: 2 });
    next.push('run.completed', { session_id: 's1', run_id: 'r2', message_id: 'm2', seq: 3 });
    next.close();
    return next.response;
  };

  const dispose = await targetRole.mount(harness.ctx);
  try {
    await targetRole.actions['chat:open']({ session_id: 's1', view: 'mimi' }, harness.ctx);

    const stopGenBtn = harness.dom.comp.querySelector('[data-act="chat:stop"]');
    const stopRecBtn = harness.dom.comp.querySelector('[data-act="stop-rec"]');
    assert.ok(stopGenBtn, 'chat:stop button is mounted separately');
    assert.ok(stopRecBtn, 'stop-rec button remains untouched');
    assert.notEqual(stopGenBtn, stopRecBtn);
    assert.equal(stopGenBtn.hidden, true, 'idle composer hides chat:stop');
    assert.equal(harness.dom.comp.dataset.runPhase, 'idle');

    // 1. Prove SSE disconnect alone does NOT fake cancellation when backend run is still running
    const droppedSession = await targetRole.actions['chat:send']({ value: 'drop test', view: 'mimi' }, harness.ctx);
    assert.equal(droppedSession.status, 'running', 'SSE close must read back backend running status, never fake cancelled');
    assert.equal(droppedSession.pending, true);
    // Settle r-sse-drop via recover mock before starting r1
    droppedSession.status = 'completed';
    droppedSession.pending = false;

    // 2. Start active streaming generation r1
    const turn1Promise = targetRole.actions['chat:send']({ value: 'long generation', view: 'mimi' }, harness.ctx);
    await new Promise(r => setTimeout(r, 15));

    assert.equal(stopGenBtn.hidden, false, 'running generation shows chat:stop');
    assert.equal(stopGenBtn.disabled, false);
    assert.equal(stopGenBtn.dataset.stopState, 'running');
    assert.equal(stopGenBtn.dataset.runId, 'r1');

    // 3. Click chat:stop twice (idempotent request_key) while SSE has not closed yet
    const stopP1 = targetRole.actions['chat:stop']({ view: 'mimi' }, harness.ctx);
    const stopP2 = targetRole.actions['chat:stop']({ view: 'mimi' }, harness.ctx);
    await new Promise(r => setTimeout(r, 5));

    // While status === 'stopping', button must be disabled/busy and session NOT yet treated as stopped
    assert.equal(stopGenBtn.disabled, true);
    assert.equal(stopGenBtn.dataset.stopState, 'stopping');
    assert.equal(stopGenBtn.getAttribute('aria-busy'), 'true');
    assert.equal(stopRequests.length, 1, 'duplicate chat:stop click reuses inflight idempotent stop');
    assert.equal(stopRequests[0].scope, 'current_turn');
    assert.ok(stopRequests[0].request_key);

    // Close stream after backend reaches cancelled
    setTimeout(() => activeStream.close(), 30);
    const [receipt1, receipt2] = await Promise.all([stopP1, stopP2]);
    await turn1Promise;

    assert.equal(receipt1.status, 'cancelled');
    assert.equal(receipt1.terminal, true);
    assert.equal(receipt2.request_key, receipt1.request_key);
    assert.equal(stopGenBtn.hidden, true, 'after authoritative cancelled readback, chat:stop returns to idle');
    assert.equal(harness.dom.comp.dataset.runPhase, 'idle');

    // 4. Next message sends cleanly after stop!
    const turn2 = await targetRole.actions['chat:send']({ value: 'after stop', view: 'mimi' }, harness.ctx);
    assert.equal(turn2.status, 'completed');
  } finally {
    globalThis.fetch = origFetch;
    dispose();
  }
});

test('V17-W02-2 (A02 Queue): submitting two messages while busy preserves server-synced FIFO order, supports cancellation without duplicates, and preserves V16 feedbackQueue', async () => {
  const serverQueue = [];
  const dispatchedMessages = [];
  const historyRows = [];
  let qSeq = 0;

  const harness = makeTestHarness({
    preseedChatStop: true, // Also verifies reusing C0 pre-rendered chat:stop button!
    httpHandler: async (path, options = {}) => {
      const method = (options.method || 'GET').toUpperCase();
      if (path.endsWith('/sessions')) return { data: [{ id: 's1', conversation_kind: 'ordinary' }] };
      if (path.endsWith('/targets')) return { version: 'v1', seats: [] };
      if (path.includes('/queue')) {
        if (method === 'GET') return { data: serverQueue.filter(x => x.status === 'queued') };
        if (method === 'POST') {
          const item = {
            queue_id: `srv-q-${++qSeq}`,
            session_id: 's1',
            text: options.body.text,
            attachments: options.body.attachments || [],
            mode: options.body.mode || 'queue',
            request_key: options.body.request_key,
            status: 'queued',
            created_at: `2026-11-26T12:00:0${qSeq}Z`,
          };
          serverQueue.push(item);
          return item;
        }
        if (method === 'DELETE') {
          const qid = options.body?.queue_id;
          const hit = serverQueue.find(x => x.queue_id === qid);
          if (hit) hit.status = options.body?.status === 'dispatched' ? 'dispatched' : 'cancelled';
          return { queue_id: qid, status: hit?.status || 'cancelled' };
        }
      }
      if (path.includes('/runs/')) {
        const rid = path.split('/runs/')[1];
        return { run_id: rid, session_id: 's1', status: 'completed' };
      }
      if (path.includes('/messages')) {
        return { session_id: 's1', data: [...historyRows] };
      }
      return {};
    },
  });

  const origFetch = globalThis.fetch;
  let turn1Stream = null;
  let runCounter = 0;
  globalThis.fetch = async (_url, init) => {
    const body = JSON.parse(init.body);
    dispatchedMessages.push(body);
    const n = ++runCounter;
    const rid = `r-${n}`;
    if (n === 1) {
      turn1Stream = makeControllableSSE();
      turn1Stream.push('run.started', { session_id: 's1', run_id: rid, seq: 1, user_message: { role: 'user', content: body.message } });
      return turn1Stream.response;
    }
    historyRows.push({
      id: String(100 + n),
      session_id: 's1',
      role: 'user',
      content: body.message,
      native_message_identity: { native_identity: 'verified', role: 'user', origin_session_id: 's1', session_id: 's1', run_id: rid, stream_message_id: `u-${n}`, message_id: String(100 + n) },
    });
    const auto = makeControllableSSE();
    auto.push('run.started', { session_id: 's1', run_id: rid, seq: 1, user_message: { role: 'user', content: body.message } });
    auto.push('assistant.completed', { session_id: 's1', run_id: rid, message_id: `m-${n}`, content: `reply-${n}`, seq: 2 });
    auto.push('run.completed', { session_id: 's1', run_id: rid, message_id: `m-${n}`, seq: 3 });
    auto.close();
    return auto.response;
  };

  const dispose = await targetRole.mount(harness.ctx);
  try {
    await targetRole.actions['chat:open']({ session_id: 's1', view: 'mimi' }, harness.ctx);
    assert.equal(harness.dom.comp.querySelectorAll('[data-act="chat:stop"]').length, 1, 'reuses preseeded C0 chat:stop button without duplicating');

    // Start run 1
    const turn1 = targetRole.actions['chat:send']({ value: 'first active message', view: 'mimi' }, harness.ctx);
    await new Promise(r => setTimeout(r, 15));
    assert.equal(harness.dom.input.disabled, false, 'composer input stays editable while run is active');

    // Record V16 rating feedback while run 1 is active
    harness.ctx.emit('chat_feedback:receipt', {
      applied: true,
      current_feedback: { session_id: 's1', message_id: '42', rating: 'up', version: 1 },
    });
    assert.equal(pendingFeedbackForSession(harness.ctx, 's1').length, 1);

    // Type and submit 3 queued messages while run 1 is active; cancel the middle one!
    harness.dom.input.value = 'queued-one';
    const q1 = await targetRole.actions['chat:send']({ value: 'queued-one', view: 'mimi' }, harness.ctx);
    assert.equal(q1.queue_id, 'srv-q-1');
    assert.equal(q1.persistence, 'server');
    assert.equal(harness.dom.input.value, '', 'composer clears after queue admission so user can type next message');

    harness.dom.input.value = 'queued-two-to-cancel';
    const q2 = await targetRole.actions['chat:send']({ value: 'queued-two-to-cancel', view: 'mimi' }, harness.ctx);
    assert.equal(q2.queue_id, 'srv-q-2');

    harness.dom.input.value = 'queued-three';
    const q3 = await targetRole.actions['chat:send']({ value: 'queued-three', view: 'mimi' }, harness.ctx);
    assert.equal(q3.queue_id, 'srv-q-3');

    assert.deepEqual(
      queuedMessagesForSession(harness.ctx, 's1').map(x => x.queue_id),
      ['srv-q-1', 'srv-q-2', 'srv-q-3'],
    );
    assert.equal(harness.dom.composer.querySelector('[data-chat-queue]').hidden, false);

    // Cancel q2 before dispatch
    const cancelled = await targetRole.actions['chat:queue-cancel']({ id: 'srv-q-2', view: 'mimi' }, harness.ctx);
    assert.equal(cancelled.status, 'cancelled');
    assert.deepEqual(
      queuedMessagesForSession(harness.ctx, 's1').map(x => x.queue_id),
      ['srv-q-1', 'srv-q-3'],
    );

    // Complete run 1 -> q1 and q3 must dispatch strictly in FIFO order, skipping cancelled q2!
    turn1Stream.push('assistant.completed', { session_id: 's1', run_id: 'r-1', message_id: 'm-1', content: 'done-1', seq: 2 });
    turn1Stream.push('run.completed', { session_id: 's1', run_id: 'r-1', message_id: 'm-1', seq: 3 });
    turn1Stream.close();
    await turn1;
    await new Promise(r => setTimeout(r, 40));

    assert.deepEqual(
      dispatchedMessages.map(b => b.message),
      ['first active message', 'queued-one', 'queued-three'],
    );
    assert.match(dispatchedMessages[1].quote || '', /helpful \(up\)/, 'V16 feedbackQueue delivered on first queued turn');
    assert.equal(dispatchedMessages[2].quote, undefined, 'feedbackQueue committed once on run.started without repeating');
    assert.equal(pendingFeedbackForSession(harness.ctx, 's1').length, 0);
    assert.equal(queuedMessagesForSession(harness.ctx, 's1').length, 0);
    assert.equal(harness.dom.composer.querySelector('[data-chat-queue]').hidden, true);
  } finally {
    globalThis.fetch = origFetch;
    dispose();
  }
});

test('V17-W02-3 (A02 Paste & Attachments): pasting image/file while run is active registers via U09 and binds cleanly to queued turn or releases on queue cancel', async () => {
  const releasedTokens = [];
  const committedTokens = [];
  const serverQueue = [];
  let tokenCounter = 0;
  let stagedItems = [];

  const harness = makeTestHarness({
    dispatchOverride: async (name, payload) => {
      if (name === 'attachments:image' || name === 'attachments:file') {
        const files = payload.files || [];
        stagedItems = files.map((f, i) => ({
          session_id: payload.session_id,
          request_key: `att-req-${i + 1}`,
          file: f,
          status: 'registered',
          material_ref: { blob_ref: `blob-${i + 1}`, sha256: 'a'.repeat(64), mime: f.type, size_bytes: f.size || 4, original_name: f.name },
        }));
        harness.ctx.emit('attachments:changed', { session_id: payload.session_id, attachments: stagedItems });
        return stagedItems;
      }
      if (name === 'attachments:prepare-send') {
        const tok = `mat-tok-${++tokenCounter}`;
        const files = stagedItems.filter(x => x.status === 'registered');
        files.forEach(x => { x.status = 'sending'; });
        return {
          token: tok,
          session_id: payload.session_id,
          attachments: files.map(x => ({ request_key: x.request_key, material_ref: x.material_ref })),
          quotes: [],
          text_suffix: '',
        };
      }
      if (name === 'attachments:release-send') {
        releasedTokens.push(payload);
        stagedItems.forEach(x => { x.status = 'registered'; });
        return {};
      }
      if (name === 'attachments:commit-send') {
        committedTokens.push(payload);
        stagedItems.forEach(x => { x.status = 'bound'; });
        return {};
      }
      return undefined;
    },
    httpHandler: async (path, options = {}) => {
      const method = (options.method || 'GET').toUpperCase();
      if (path.endsWith('/sessions')) return { data: [{ id: 's1', conversation_kind: 'ordinary' }] };
      if (path.endsWith('/targets')) return { version: 'v1', seats: [] };
      if (path.includes('/queue')) {
        if (method === 'GET') return { data: serverQueue.filter(x => x.status === 'queued') };
        if (method === 'POST') {
          const item = { queue_id: `q-att-${tokenCounter}`, session_id: 's1', ...options.body, status: 'queued' };
          serverQueue.push(item);
          return item;
        }
        if (method === 'DELETE') {
          const hit = serverQueue.find(x => x.queue_id === options.body?.queue_id);
          if (hit) hit.status = options.body?.status === 'dispatched' ? 'dispatched' : 'cancelled';
          return { queue_id: options.body?.queue_id, status: hit?.status || 'cancelled' };
        }
      }
      if (path.includes('/runs/')) return { run_id: path.split('/runs/')[1], session_id: 's1', status: 'completed' };
      if (path.includes('/messages')) {
        return {
          session_id: 's1',
          data: [
            {
              id: '501',
              session_id: 's1',
              role: 'user',
              content: 'check pasted diagram',
              native_message_identity: { native_identity: 'verified', role: 'user', origin_session_id: 's1', session_id: 's1', run_id: 'r-2', stream_message_id: 'u-2', message_id: '501' },
            },
          ],
        };
      }
      return {};
    },
  });

  const origFetch = globalThis.fetch;
  let run1 = null;
  let callIdx = 0;
  const outboundBodies = [];
  globalThis.fetch = async (_url, init) => {
    const body = JSON.parse(init.body);
    outboundBodies.push(body);
    callIdx++;
    if (callIdx === 1) {
      run1 = makeControllableSSE();
      run1.push('run.started', { session_id: 's1', run_id: 'r-1', seq: 1 });
      return run1.response;
    }
    const run2 = makeControllableSSE();
    run2.push('run.started', {
      session_id: 's1',
      run_id: 'r-2',
      seq: 1,
      native_user_message_identity: { native_identity: 'verified', role: 'user', origin_session_id: 's1', session_id: 's1', run_id: 'r-2', stream_message_id: 'u-2', message_id: '501' },
      user_message: { role: 'user', content: body.message },
    });
    run2.push('run.completed', { session_id: 's1', run_id: 'r-2', seq: 2 });
    run2.close();
    return run2.response;
  };

  const dispose = await targetRole.mount(harness.ctx);
  try {
    await targetRole.actions['chat:open']({ session_id: 's1', view: 'mimi' }, harness.ctx);
    const t1 = targetRole.actions['chat:send']({ value: 'initial turn', view: 'mimi' }, harness.ctx);
    await new Promise(r => setTimeout(r, 15));

    // Paste an image into #input while r-1 is running!
    const fakePng = new Blob([new Uint8Array([137, 80, 78, 71])], { type: 'image/png' });
    let prevented = false;
    harness.dom.input.dispatchEvent({
      type: 'paste',
      clipboardData: {
        files: [fakePng],
        items: [],
        getData: () => '',
      },
      preventDefault() { prevented = true; },
    });
    await new Promise(r => setTimeout(r, 15));
    assert.equal(prevented, true);
    assert.equal(harness.dom.comp.classList.contains('has-text'), true, 'pasted attachment enables send button even with empty text');

    // Queue first attempt and cancel it -> attachment token released back to registered
    const qCancelled = await targetRole.actions['chat:send']({ value: 'cancel me', view: 'mimi' }, harness.ctx);
    assert.equal(qCancelled.attachments.length, 1);
    await targetRole.actions['chat:queue-cancel']({ id: qCancelled.queue_id, view: 'mimi' }, harness.ctx);
    assert.ok(releasedTokens.some(r => r.token === 'mat-tok-2' && r.rejected === true));

    // Re-submit queued message with the restored attachment and let r-1 complete
    const qSent = await targetRole.actions['chat:send']({ value: 'check pasted diagram', view: 'mimi' }, harness.ctx);
    assert.equal(qSent.attachments.length, 1);

    run1.push('run.completed', { session_id: 's1', run_id: 'r-1', seq: 2 });
    run1.close();
    await t1;
    await new Promise(r => setTimeout(r, 35));

    assert.equal(outboundBodies.length, 2);
    assert.equal(outboundBodies[1].attachments.length, 1);
    assert.equal(outboundBodies[1].attachments[0].request_key, 'att-req-1');
    assert.ok(committedTokens.some(c => c.message_id === '501'));
  } finally {
    globalThis.fetch = origFetch;
    dispose();
  }
});

test('V17-W02-4 (A02 Interrupt): stops only current_turn run_id (never killing background workers) and dispatches next ONLY after authoritative terminal readback', async () => {
  const stopBodies = [];
  const chatStarts = [];
  const serverQueue = [];
  let r1Status = 'running';
  let allowR1Terminal = false;

  const harness = makeTestHarness({
    httpHandler: async (path, options = {}) => {
      const method = (options.method || 'GET').toUpperCase();
      if (path.endsWith('/sessions')) return { data: [{ id: 's1', conversation_kind: 'ordinary' }] };
      if (path.endsWith('/targets')) return { version: 'v1', seats: [] };
      if (path.includes('/queue')) {
        if (method === 'GET') return { data: serverQueue.filter(x => x.status === 'queued') };
        if (method === 'POST') {
          const item = { queue_id: 'q-int-1', session_id: 's1', ...options.body, status: 'queued' };
          serverQueue.push(item);
          return item;
        }
        if (method === 'DELETE') {
          const hit = serverQueue.find(x => x.queue_id === options.body?.queue_id);
          if (hit) hit.status = options.body?.status === 'dispatched' ? 'dispatched' : 'cancelled';
          return { queue_id: options.body?.queue_id, status: hit?.status || 'dispatched' };
        }
      }
      if (path.endsWith('/runs/r-int-1/stop')) {
        stopBodies.push(options.body);
        r1Status = 'stopping';
        return { run_id: 'r-int-1', session_id: 's1', scope: options.body.scope, status: 'stopping', terminal: false };
      }
      if (path.endsWith('/runs/r-int-1')) {
        if (allowR1Terminal) r1Status = 'cancelled';
        return { run_id: 'r-int-1', session_id: 's1', status: r1Status };
      }
      if (path.endsWith('/runs/r-int-2')) {
        return { run_id: 'r-int-2', session_id: 's1', status: 'completed' };
      }
      if (path.includes('/messages')) return { session_id: 's1', data: [] };
      return {};
    },
  });

  const origFetch = globalThis.fetch;
  let r1Stream = null;
  let turnIdx = 0;
  globalThis.fetch = async (_url, init) => {
    const body = JSON.parse(init.body);
    chatStarts.push({ message: body.message, atR1Status: r1Status });
    turnIdx++;
    if (turnIdx === 1) {
      r1Stream = makeControllableSSE();
      r1Stream.push('run.started', { session_id: 's1', run_id: 'r-int-1', seq: 1 });
      return r1Stream.response;
    }
    const r2 = makeControllableSSE();
    r2.push('run.started', { session_id: 's1', run_id: 'r-int-2', seq: 1 });
    r2.push('run.completed', { session_id: 's1', run_id: 'r-int-2', seq: 2 });
    r2.close();
    return r2.response;
  };

  const dispose = await targetRole.mount(harness.ctx);
  try {
    await targetRole.actions['chat:open']({ session_id: 's1', view: 'mimi' }, harness.ctx);
    const t1 = targetRole.actions['chat:send']({ value: 'old direction', view: 'mimi' }, harness.ctx);
    await new Promise(r => setTimeout(r, 15));

    // Trigger Interrupt while r-int-1 is still running
    const intPromise = targetRole.actions['chat:interrupt']({ value: 'pivot direction now', view: 'mimi' }, harness.ctx);
    await new Promise(r => setTimeout(r, 25));

    // Verify: while r-int-1 is still 'stopping' (not yet terminal), r-int-2 MUST NOT have started!
    assert.equal(stopBodies.length, 1);
    assert.equal(stopBodies[0].scope, 'current_turn', 'Interrupt must use current_turn scope, never killing background workers');
    assert.equal(chatStarts.length, 1, 'next message must NOT dispatch before terminal readback');

    // Now release terminal cancelled state for r-int-1
    allowR1Terminal = true;
    r1Stream.push('run.cancelled', { session_id: 's1', run_id: 'r-int-1', seq: 2 });
    r1Stream.close();

    const intResult = await intPromise;
    await t1;
    await new Promise(r => setTimeout(r, 30));

    assert.equal(intResult.interrupted.status, 'cancelled');
    assert.equal(intResult.interrupted.terminal, true);
    assert.equal(chatStarts.length, 2, 'next message dispatches after terminal readback');
    assert.equal(chatStarts[1].message, 'pivot direction now');
  } finally {
    globalThis.fetch = origFetch;
    dispose();
  }
});

test('V17-W02-5 (A02 Steer Honesty): never fakes steer via queue; rejects unconfirmed/unsupported steer preserving draft, and succeeds ONLY on confirmed steer receipt', async () => {
  assert.equal(isConfirmedSteerReceipt(null, 'r1'), false);
  assert.equal(isConfirmedSteerReceipt({ run_id: 'r1', queued: true, accepted: true }, 'r1'), false);
  assert.equal(isConfirmedSteerReceipt({ run_id: 'other', accepted: true }, 'r1'), false);
  assert.equal(isConfirmedSteerReceipt({ run_id: 'r1', accepted: true }, 'r1'), true);

  let queueCalls = 0;
  let steerMode = 'unsupported'; // 'unsupported' -> 'fake_unconfirmed' -> 'supported'
  const steerRequests = [];

  const harness = makeTestHarness({
    httpHandler: async (path, options = {}) => {
      if (path.endsWith('/sessions')) return { data: [{ id: 's1', conversation_kind: 'ordinary' }] };
      if (path.endsWith('/targets')) return { version: 'v1', seats: [] };
      if (path.includes('/queue')) {
        if ((options.method || 'GET').toUpperCase() === 'POST') queueCalls++;
        return { data: [] };
      }
      if (path.endsWith('/runs/r-steer/steer')) {
        steerRequests.push(options.body);
        if (steerMode === 'unsupported') {
          throw Object.assign(new Error('Steer not implemented'), { status: 501, code: 'STEER_UNSUPPORTED' });
        }
        if (steerMode === 'fake_unconfirmed') {
          return { run_id: 'r-steer', queued: true, status: 'queued' };
        }
        return { object: 'hermes.run.steer', run_id: 'r-steer', session_id: 's1', accepted: true };
      }
      if (path.endsWith('/runs/r-steer')) {
        return { run_id: 'r-steer', session_id: 's1', status: 'completed', pending_steer: 'undelivered tail guidance' };
      }
      if (path.includes('/messages')) return { session_id: 's1', data: [] };
      return {};
    },
  });

  const origFetch = globalThis.fetch;
  let stream = null;
  globalThis.fetch = async () => {
    stream = makeControllableSSE();
    stream.push('run.started', { session_id: 's1', run_id: 'r-steer', seq: 1 });
    return stream.response;
  };

  const dispose = await targetRole.mount(harness.ctx);
  try {
    await targetRole.actions['chat:open']({ session_id: 's1', view: 'mimi' }, harness.ctx);
    const turn = targetRole.actions['chat:send']({ value: 'research topic', view: 'mimi' }, harness.ctx);
    await new Promise(r => setTimeout(r, 15));

    // Before runtime confirms steer support, UI steer button is disabled and mode switch to steer is refused
    harness.dom.input.value = 'focus on primary sources';
    harness.dom.input.dispatchEvent({ type: 'input' });
    const steerBtn = harness.dom.composer.querySelector('[data-act="chat:steer"]');
    assert.ok(steerBtn);
    assert.equal(steerBtn.disabled, true, 'Steer button disabled until runtime confirms support');
    assert.throws(
      () => targetRole.actions['chat:send-mode']({ mode: 'steer' }, harness.ctx),
      err => err.code === 'STEER_UNSUPPORTED',
    );

    // 1. Direct chat:steer against 501 STEER_UNSUPPORTED must fail honestly, keep draft, and NEVER call /queue!
    await assert.rejects(
      targetRole.actions['chat:steer']({ value: 'focus on primary sources', view: 'mimi' }, harness.ctx),
      err => err.code === 'STEER_UNSUPPORTED',
    );
    assert.equal(queueCalls, 0, 'failed steer never falls back to queue');
    assert.equal(harness.dom.input.value, 'focus on primary sources', 'draft preserved on unsupported steer');
    assert.equal(steerCapabilityForSession(harness.ctx, 's1'), 'unsupported');

    // 2. Unconfirmed / fake-queued receipt is ALSO rejected without clearing draft!
    steerMode = 'fake_unconfirmed';
    await assert.rejects(
      targetRole.actions['chat:steer']({ value: 'focus on primary sources', view: 'mimi' }, harness.ctx),
      err => err.code === 'STEER_NOT_CONFIRMED',
    );
    assert.equal(queueCalls, 0);
    assert.equal(harness.dom.input.value, 'focus on primary sources');

    // 3. Runtime confirms steer_supported via event -> button enables -> confirmed steer receipt succeeds!
    steerMode = 'supported';
    stream.push('assistant.delta', { session_id: 's1', run_id: 'r-steer', message_id: 'm1', delta: 'thinking...', steer_supported: true, seq: 2 });
    await new Promise(r => setTimeout(r, 15));
    assert.equal(steerCapabilityForSession(harness.ctx, 's1'), 'supported');
    assert.equal(harness.dom.composer.querySelector('[data-act="chat:steer"]').disabled, false);

    const confirmed = await targetRole.actions['chat:steer']({ value: 'focus on primary sources', view: 'mimi' }, harness.ctx);
    assert.equal(confirmed.confirmed, true);
    assert.equal(confirmed.run_id, 'r-steer');
    assert.equal(queueCalls, 0);
    assert.equal(harness.dom.input.value, '', 'confirmed steer clears composer draft');

    // 4. Finish stream with pending_steer on terminal run -> undelivered steer is restored to empty composer!
    stream.push('run.completed', { session_id: 's1', run_id: 'r-steer', seq: 3 });
    stream.close();
    await turn;
    assert.equal(harness.dom.input.value, 'undelivered tail guidance', 'undelivered pending_steer restored so user input is not lost');
  } finally {
    globalThis.fetch = origFetch;
    dispose();
  }
});

test('V17-W02-6 (Unit + Runtime Routing): ChatSender worker-scoped stop, deferred submitting stop, unknown-run queue hold, and createRuntime action coexistence with U10 ASR', async () => {
  // 1. Standalone ChatSender: worker-scoped stop does not mark parent run stopping, and submitting stop defers until run.started
  const calls = [];
  let streamCtrl;
  const sender = new ChatSender({
    stopPollIntervalMs: 10,
    http: async (path, opts) => {
      calls.push([path, opts?.body]);
      if (path.endsWith('/stop')) {
        if (opts?.body?.scope === 'worker') {
          return { run_id: 'r-parent', session_id: 's1', scope: 'worker', target_id: opts.body.target_id, status: 'cancelled', terminal: true };
        }
        return { run_id: 'r-sub', session_id: 's1', scope: 'current_turn', status: 'cancelled', terminal: true };
      }
      if (path.includes('/runs/')) return { run_id: 'r-sub', session_id: 's1', status: 'cancelled' };
      return { session_id: 's1', data: [] };
    },
    fetch: async () => {
      streamCtrl = makeControllableSSE();
      return streamCtrl.response;
    },
  });

  // Request stop during 'submitting' BEFORE run.started arrives!
  const sendFlight = sender.send({ session_id: 's1', text: 'early stop' });
  await new Promise(r => setTimeout(r, 5));
  assert.equal(sender.get('s1').status, 'submitting');
  const deferredStop = sender.stop({ session_id: 's1', scope: 'current_turn', request_key: 'early-stop-key' });
  assert.equal(sender.get('s1').status, 'stopping');

  // Now run.started arrives -> ChatSender immediately fires /runs/r-sub/stop with 'early-stop-key'
  streamCtrl.push('run.started', { session_id: 's1', run_id: 'r-sub', seq: 1 });
  streamCtrl.push('run.cancelled', { session_id: 's1', run_id: 'r-sub', seq: 2 });
  streamCtrl.close();
  const stopReceipt = await deferredStop;
  await sendFlight;
  assert.equal(stopReceipt.run_id, 'r-sub');
  assert.equal(stopReceipt.status, 'cancelled');
  assert.ok(calls.some(([p, b]) => p.endsWith('/runs/r-sub/stop') && b?.request_key === 'early-stop-key'));

  // Worker-scoped stop leaves parent run status untouched
  const sParent = sender.get('s1');
  sParent.status = 'running';
  sParent.pending = true;
  sParent.run_id = 'r-parent';
  const workerReceipt = await sender.stop({ session_id: 's1', run_id: 'r-parent', scope: 'worker', target_id: 'wk-7' });
  assert.equal(workerReceipt.scope, 'worker');
  assert.equal(workerReceipt.target_id, 'wk-7');
  assert.equal(sParent.status, 'running', 'worker stop must not mark parent turn stopping/cancelled');

  // 2. Queue holds items safely when session status is unknown (never dispatches over unknown outcome)
  const q = createChatQueue();
  await q.enqueue({ session_id: 's1', text: 'hold while unknown', mode: 'queue' });
  let dispatchedCount = 0;
  await q.drain('s1', {
    getSession: () => ({ session_id: 's1', status: 'unknown', pending: true }),
    dispatchItem: async () => { dispatchedCount++; },
  });
  assert.equal(dispatchedCount, 0, 'queue must never auto-dispatch while session status is unknown');
  assert.equal(q.pending('s1').length, 1);

  // 3. Real createRuntime coexistence between target_role (chat:stop) and asr (stop-rec)
  const dom = createDom('zh-CN');
  const auth = { authenticated: true, principal: 'alice', profile: 'default', allowed_sessions: ['s1'], allowed_seats: [] };
  const rt = createRuntime({
    root: dom.root,
    fixture: false,
    auth,
    http: async path => {
      if (path === '/api/context') return { auth };
      if (path.endsWith('/sessions')) return { data: [{ id: 's1', conversation_kind: 'ordinary' }] };
      if (path.endsWith('/targets')) return { version: 'v1', seats: [] };
      if (path.includes('/asr/jobs')) return { jobs: [] };
      if (path.includes('/messages')) return { session_id: 's1', data: [] };
      return { data: [] };
    },
    ui: { toast() {}, refresh() {} },
  });
  const proto = { view: 'mimi', GROUPS: [], SIDES: [], BOTS: [], THREADS: {}, FEED: [], attached: [], input: dom.input, thread: dom.thread };
  rt.attachPrototype({
    get: k => proto[k],
    set: (k, v) => { proto[k] = v; },
    call: () => {},
  });
  try {
    await rt.mount(attachments, 'attachments');
    await rt.mount(targetRole, 'target_role');
    await rt.mount(asr, 'asr');

    // Both actions are distinct and mounted without duplicate-action conflict
    await assert.rejects(rt.ctx.dispatch('stop-rec', {}), /not_recording/, 'stop-rec routes exclusively to U10 ASR');
    await assert.rejects(rt.ctx.dispatch('chat:stop', {}), err => err.code === 'SESSION_REQUIRED', 'chat:stop routes exclusively to U01 target_role');
  } finally {
    rt.dispose();
  }
});
