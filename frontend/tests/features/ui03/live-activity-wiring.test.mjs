import test from 'node:test';
import assert from 'node:assert/strict';

import {
  UI_CONTRACT,
  UI_EVENT_TYPES,
  stripSecrets,
  translateMimiUiEvent,
} from '../../../web/shared/chat/mimi-ui-events.js';
import {
  ACTIVITY_TYPES,
  ACTIVITY_STATUSES,
  createActivityProjector,
  extractObservedSources,
} from '../../../web/shared/chat/activity-projector.js';
import { ChatSession } from '../../../web/shared/chat/session.js';
import { ChatSender } from '../../../web/shared/chat/send.js';
import { createBlockStore } from '../../../web/shared/genui-state.js';
import { createThreadScroll } from '../../../web/shared/ui/thread-scroll.js';
import { createBrowserHandoffController } from '../../../web/shared/browser_runtime/handoff.js';
import targetRole, {
  activeActivitiesForSession,
  getActivityPanel,
  pendingFeedbackForSession,
  setActivityRenderer,
} from '../../../web/features/target_role/feature.js';

function makeUiEvent(type, payload = {}, overrides = {}) {
  return {
    contract: UI_CONTRACT,
    type,
    session_id: overrides.session_id || 'sess-1',
    message_id: overrides.message_id || 'msg-1',
    run_id: overrides.run_id || 'run-1',
    state_revision: String(overrides.state_revision ?? 1),
    ...(overrides.seq !== undefined ? { seq: overrides.seq } : {}),
    payload,
  };
}

function makeSseResponse(frames) {
  const body = frames
    .map(f => {
      if (f.contract === UI_CONTRACT) {
        return `event: ${f.type}\ndata: ${JSON.stringify(f)}\n\n`;
      }
      return `event: ${f.name}\ndata: ${JSON.stringify(f.data)}\n\n`;
    })
    .join('');
  return new Response(body, { headers: { 'Content-Type': 'text/event-stream' } });
}

// Selector-capable lightweight DOM environment for testing `target_role`, `activity-panel`, `threadScroll`, and `handoff`.
function createTestDom({ lang = 'zh-CN' } = {}) {
  const docListeners = new Map();
  const rafQueue = [];

  class FakeElement {
    constructor(tagName) {
      this.tagName = String(tagName || 'div').toUpperCase();
      this.nodeType = 1;
      this._attrs = new Map();
      this.children = [];
      this.parentElement = null;
      this.parentNode = null;
      this.ownerDocument = doc;
      this.isConnected = false;
      this._text = '';
      this._html = '';
      this.open = false;
      this.hidden = false;
      this.value = '';
      this.placeholder = '';
      this.scrollTop = 0;
      this.scrollHeight = 400;
      this.clientHeight = 400;
      this._listeners = new Map();

      this.classList = {
        contains: cls => this.className.split(/\s+/).filter(Boolean).includes(cls),
        add: (...classes) => {
          const set = new Set(this.className.split(/\s+/).filter(Boolean));
          classes.forEach(c => set.add(c));
          this.setAttribute('class', [...set].join(' '));
        },
        remove: (...classes) => {
          const set = new Set(this.className.split(/\s+/).filter(Boolean));
          classes.forEach(c => set.delete(c));
          this.setAttribute('class', [...set].join(' '));
        },
        toggle: (cls, force) => {
          const has = this.classList.contains(cls);
          const next = force === undefined ? !has : Boolean(force);
          if (next) this.classList.add(cls);
          else this.classList.remove(cls);
          return next;
        },
      };

      this.dataset = new Proxy({}, {
        get: (_, prop) => {
          const attr = 'data-' + String(prop).replace(/[A-Z]/g, c => '-' + c.toLowerCase());
          return this._attrs.get(attr);
        },
        set: (_, prop, val) => {
          const attr = 'data-' + String(prop).replace(/[A-Z]/g, c => '-' + c.toLowerCase());
          this.setAttribute(attr, String(val));
          return true;
        },
        deleteProperty: (_, prop) => {
          const attr = 'data-' + String(prop).replace(/[A-Z]/g, c => '-' + c.toLowerCase());
          this.removeAttribute(attr);
          return true;
        },
      });
    }

    get className() {
      return this._attrs.get('class') || '';
    }
    set className(val) {
      this.setAttribute('class', String(val || ''));
    }

    get firstChild() {
      return this.children[0] || null;
    }

    get nextSibling() {
      if (!this.parentElement) return null;
      const idx = this.parentElement.children.indexOf(this);
      return this.parentElement.children[idx + 1] || null;
    }

    get textContent() {
      if (this.children.length) {
        return this.children.map(c => c.textContent).join('');
      }
      return this._text;
    }
    set textContent(val) {
      this.children.forEach(c => {
        c.parentElement = null;
        c.parentNode = null;
        c._setConnected(false);
      });
      this.children = [];
      this._html = '';
      this._text = String(val ?? '');
    }

    get innerHTML() {
      if (this._html) return this._html;
      return this.children.map(c => c.outerHTML).join('') || this._text;
    }
    set innerHTML(val) {
      this.replaceChildren();
      this._html = String(val ?? '');
      this._text = this._html.replace(/<[^>]+>/g, '');
    }

    get outerHTML() {
      const attrs = [...this._attrs.entries()].map(([k, v]) => `${k}="${v}"`).join(' ');
      const open = attrs ? `<${this.tagName.toLowerCase()} ${attrs}>` : `<${this.tagName.toLowerCase()}>`;
      return `${open}${this.innerHTML}</${this.tagName.toLowerCase()}>`;
    }

    _setConnected(flag) {
      this.isConnected = flag;
      for (const child of this.children) child._setConnected(flag);
    }

    setAttribute(name, value) {
      this._attrs.set(name, String(value));
    }
    getAttribute(name) {
      return this._attrs.has(name) ? this._attrs.get(name) : null;
    }
    hasAttribute(name) {
      return this._attrs.has(name);
    }
    removeAttribute(name) {
      this._attrs.delete(name);
    }

    append(...nodes) {
      for (const node of nodes) {
        if (!node || typeof node !== 'object') continue;
        if (node.parentElement) node.remove();
        node.parentElement = this;
        node.parentNode = this;
        node._setConnected(this.isConnected);
        this.children.push(node);
      }
    }

    prepend(...nodes) {
      for (let i = nodes.length - 1; i >= 0; i--) {
        const node = nodes[i];
        if (!node || typeof node !== 'object') continue;
        if (node.parentElement) node.remove();
        node.parentElement = this;
        node.parentNode = this;
        node._setConnected(this.isConnected);
        this.children.unshift(node);
      }
    }

    insertBefore(node, ref) {
      if (!node || typeof node !== 'object') return node;
      if (node.parentElement) node.remove();
      node.parentElement = this;
      node.parentNode = this;
      node._setConnected(this.isConnected);
      const idx = ref ? this.children.indexOf(ref) : -1;
      if (idx >= 0) this.children.splice(idx, 0, node);
      else this.children.push(node);
      return node;
    }

    replaceChildren(...nodes) {
      for (const c of this.children) {
        c.parentElement = null;
        c.parentNode = null;
        c._setConnected(false);
      }
      this.children = [];
      this._text = '';
      this._html = '';
      if (nodes.length) this.append(...nodes);
    }

    remove() {
      if (!this.parentElement) return;
      const idx = this.parentElement.children.indexOf(this);
      if (idx >= 0) this.parentElement.children.splice(idx, 1);
      this.parentElement = null;
      this.parentNode = null;
      this._setConnected(false);
    }

    contains(other) {
      let cur = other;
      while (cur) {
        if (cur === this) return true;
        cur = cur.parentElement;
      }
      return false;
    }

    addEventListener(type, fn) {
      const s = this._listeners.get(type) || new Set();
      s.add(fn);
      this._listeners.set(type, s);
    }
    removeEventListener(type, fn) {
      this._listeners.get(type)?.delete(fn);
    }
    focus() {}

    querySelectorAll(selectorList) {
      const results = [];
      const selectors = selectorList.split(',').map(s => s.trim()).filter(Boolean);
      const matchesSingle = (el, part) => {
        let rest = part.trim();
        const tagMatch = rest.match(/^[a-zA-Z0-9-]+/);
        if (tagMatch) {
          if (el.tagName !== tagMatch[0].toUpperCase()) return false;
          rest = rest.slice(tagMatch[0].length);
        }
        const attrRe = /\[([^=\]]+)(?:="([^"]*)")?\]/g;
        let m;
        while ((m = attrRe.exec(rest)) !== null) {
          const [, attrName, attrVal] = m;
          if (!el.hasAttribute(attrName)) return false;
          if (attrVal !== undefined && el.getAttribute(attrName) !== attrVal) return false;
        }
        rest = rest.replace(attrRe, '');
        const classes = rest.split('.').filter(Boolean);
        return classes.every(cls => el.classList.contains(cls));
      };

      const matchesChain = (el, sel) => {
        if (sel.startsWith(':scope >')) {
          const childPart = sel.slice(':scope >'.length).trim();
          return el.parentElement === this && matchesSingle(el, childPart);
        }
        const parts = sel.split(/\s+/).filter(Boolean);
        if (!matchesSingle(el, parts[parts.length - 1])) return false;
        let cur = el.parentElement;
        for (let i = parts.length - 2; i >= 0; i--) {
          while (cur && !matchesSingle(cur, parts[i])) cur = cur.parentElement;
          if (!cur) return false;
          cur = cur.parentElement;
        }
        return true;
      };

      const walk = node => {
        for (const child of node.children) {
          if (selectors.some(sel => matchesChain(child, sel))) results.push(child);
          walk(child);
        }
      };
      walk(this);
      return results;
    }

    querySelector(selector) {
      return this.querySelectorAll(selector)[0] || null;
    }
  }

  const storageMap = new Map();
  const sessionStorage = {
    getItem: k => (storageMap.has(k) ? storageMap.get(k) : null),
    setItem: (k, v) => { storageMap.set(k, String(v)); },
    removeItem: k => { storageMap.delete(k); },
  };

  const win = {
    sessionStorage,
    localStorage: sessionStorage,
    requestAnimationFrame: fn => {
      rafQueue.push(fn);
      return rafQueue.length;
    },
    cancelAnimationFrame: () => {},
    matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
  };

  const doc = {
    defaultView: win,
    documentElement: { lang, dataset: {} },
    head: null,
    body: null,
    getSelection: () => ({ isCollapsed: true }),
    createElement: tag => new FakeElement(tag),
    addEventListener(type, fn) {
      const s = docListeners.get(type) || new Set();
      s.add(fn);
      docListeners.set(type, s);
    },
    removeEventListener(type, fn) {
      docListeners.get(type)?.delete(fn);
    },
    emit(type) {
      for (const fn of [...(docListeners.get(type) || [])]) fn();
    },
  };

  const head = new FakeElement('head');
  head._setConnected(true);
  const body = new FakeElement('body');
  body._setConnected(true);
  doc.head = head;
  doc.body = body;

  const root = new FakeElement('div');
  root.setAttribute('id', 'app');
  body.append(root);

  const scroller = new FakeElement('div');
  scroller.setAttribute('id', 'scroll');
  const thread = new FakeElement('div');
  thread.setAttribute('id', 'thread');
  scroller.append(thread);
  root.append(scroller);

  const input = new FakeElement('textarea');
  root.append(input);

  function flushRaf() {
    while (rafQueue.length) {
      const fn = rafQueue.shift();
      fn(16);
    }
  }

  return { FakeElement, doc, win, root, scroller, thread, input, sessionStorage, flushRaf };
}

test('UI03 Honesty & Projection: generic execution never fabricates stages, domains, durations, or tool outputs, and projects all canonical types', () => {
  assert.equal(UI_EVENT_TYPES.length, 9);
  assert.equal(ACTIVITY_TYPES.length, 12);
  assert.equal(ACTIVITY_STATUSES.length, 6);

  const projector = createActivityProjector({ sessionId: 's-honest' });

  // 1. Generic turn.started without optional fields -> ONLY required canonical fields!
  projector.consume(makeUiEvent('turn.started', {}, { session_id: 's-honest', run_id: 'r-generic' }));
  const genericItems = projector.getRunActivities('r-generic');
  assert.equal(genericItems.length, 1);
  assert.deepEqual(Object.keys(genericItems[0]).sort(), [
    'activity_id',
    'run_id',
    'session_id',
    'status',
    'title',
    'type',
  ]);
  assert.equal(genericItems[0].type, 'generic');
  assert.equal(genericItems[0].status, 'running');
  assert.equal('sources' in genericItems[0], false);
  assert.equal('started_at' in genericItems[0], false);
  assert.equal('finished_at' in genericItems[0], false);
  assert.equal('provider' in genericItems[0], false);
  assert.equal('summary' in genericItems[0], false);

  // 2. Rich observed events across reasoning, memory, mcp, skill, task_recovery
  const runId = 'r-rich';
  projector.consume(makeUiEvent('turn.started', {
    provider: 'deepseek',
    reasoning_summary: '先核对历史记忆，再调用 GitHub MCP 与格式技能。',
    started_at: 1732528800000,
  }, { session_id: 's-honest', run_id: runId }));

  projector.consume(makeUiEvent('tool.status', {
    tool: 'mimi_memory_recall',
    call_id: 'c-mem',
    status: 'ok',
    summary: '命中 2 条研究偏好记忆',
  }, { session_id: 's-honest', run_id: runId }));

  projector.consume(makeUiEvent('tool.status', {
    tool: 'mcp__github__list_issues',
    call_id: 'c-mcp',
    status: 'ok',
    started_at: 1732528801000,
    finished_at: 1732528802500,
  }, { session_id: 's-honest', run_id: runId }));

  projector.consume(makeUiEvent('tool.status', {
    tool: 'use_skill',
    skill_name: 'academic-citation',
    call_id: 'c-skill',
    status: 'ok',
  }, { session_id: 's-honest', run_id: runId }));

  projector.consume(makeUiEvent('tool.status', {
    tool: 'mimi_orchestration_resume_task',
    call_id: 'c-rec',
    status: 'ok',
  }, { session_id: 's-honest', run_id: runId }));

  // Streaming text delta settles running reasoning summary to completed
  projector.consume(makeUiEvent('text.delta', { delta: '已整理完毕。' }, { session_id: 's-honest', run_id: runId }));
  projector.consume(makeUiEvent('turn.completed', { status: 'ok', finished_at: 1732528803000 }, { session_id: 's-honest', run_id: runId }));

  const rich = projector.getRunActivities(runId);
  assert.deepEqual(rich.map(a => a.type), ['reasoning', 'memory', 'mcp', 'skill', 'task_recovery']);
  assert.equal(rich.every(a => a.status === 'completed'), true);
  assert.equal(rich[0].summary, '先核对历史记忆，再调用 GitHub MCP 与格式技能。');
  assert.equal(rich[2].provider, 'github');
  assert.equal(rich[2].started_at, 1732528801000);
  assert.equal(rich[2].finished_at, 1732528802500);
  assert.equal(rich[3].title, 'academic-citation');
});

test('UI03 Parallel Tool Grouping, In-Place Deduplication & Replay/Reconnect Idempotency', () => {
  const session = new ChatSession('s-par');
  session.apply({ name: 'run.started', payload: { session_id: 's-par', run_id: 'r-par', seq: 1 } });
  assert.equal(session.activitiesForRun('r-par').length, 1);
  assert.equal(session.activitiesForRun('r-par')[0].type, 'generic');

  // Two parallel calls start -> generic placeholder retires, 2 parallel tool items appear
  session.apply({
    name: 'tool.status',
    payload: { session_id: 's-par', run_id: 'r-par', seq: 2, tool: 'search_sources', call_id: 'call-1', status: 'running' },
  });
  session.apply({
    name: 'tool.status',
    payload: { session_id: 's-par', run_id: 'r-par', seq: 3, tool: 'read_source', call_id: 'call-2', status: 'running' },
  });

  let items = session.activitiesForRun('r-par');
  assert.equal(items.length, 2);
  assert.deepEqual(items.map(i => [i.activity_id, i.type, i.status]), [
    ['tool:call-1', 'search', 'running'],
    ['tool:call-2', 'source_read', 'running'],
  ]);
  // No sources fabricated while search_sources is merely running!
  assert.equal('sources' in items[0], false);

  // call-1 completes in place while call-2 stays running
  session.apply({
    name: 'tool.status',
    payload: {
      session_id: 's-par',
      run_id: 'r-par',
      seq: 4,
      tool: 'search_sources',
      call_id: 'call-1',
      status: 'ok',
      result: {
        status: 'ok',
        data: {
          candidates: [
            { url: 'https://www.cuhk.edu.hk/english/index.html?utm_source=test', title: 'CUHK' },
            { url: 'https://api.openalex.org/works/W123', title: 'OpenAlex Work' },
          ],
        },
      },
    },
  });

  items = session.activitiesForRun('r-par');
  assert.equal(items.length, 2);
  assert.equal(items[0].activity_id, 'tool:call-1');
  assert.equal(items[0].status, 'completed');
  assert.deepEqual(items[0].sources.map(s => s.domain), ['www.cuhk.edu.hk', 'api.openalex.org']);
  assert.equal(items[0].sources[0].url, 'https://www.cuhk.edu.hk/english/index.html');
  assert.equal(items[1].status, 'running');

  // Replayed / duplicate earlier frames (seq <= 4 OR unsequenced reconnect frame) NEVER duplicate or regress completed -> running!
  assert.equal(session.apply({
    name: 'tool.status',
    payload: { session_id: 's-par', run_id: 'r-par', seq: 2, tool: 'search_sources', call_id: 'call-1', status: 'running' },
  }), false);

  session.activityProjector.consume(makeUiEvent('tool.status', {
    tool: 'search_sources',
    call_id: 'call-1',
    status: 'running',
  }, { session_id: 's-par', run_id: 'r-par' }));
  assert.equal(session.activitiesForRun('r-par')[0].status, 'completed');
  assert.equal(session.activitiesForRun('r-par').length, 2);

  // Session rotation s-par -> s-rotated updates canonical session_id without splitting run activities
  session.apply({
    name: 'assistant.completed',
    payload: { session_id: 's-rotated', run_id: 'r-par', seq: 5, message_id: 'm1', content: 'Done' },
  });
  session.apply({
    name: 'run.completed',
    payload: { session_id: 's-rotated', run_id: 'r-par', seq: 6, message_id: 'm1' },
  });
  items = session.activitiesForRun('r-par');
  assert.equal(items.every(i => i.session_id === 's-rotated' && i.status === 'completed'), true);
});

test('UI03 Real Producer Shapes: Search Evidence domains, OAR External Agent, auth.required (waiting_user), and browser.handoff (waiting_user)', () => {
  // 1. Search evidence real CapabilityResult extraction (search_sources, read_source, build_evidence)
  const sources = extractObservedSources(
    {
      status: 'ok',
      data: {
        candidates: [
          { url: 'https://user:pass@docs.qq.com/doc/DQ123?token=secret-tok&id=42', title: '腾讯文档方案' },
          { url: 'https://docs.qq.com/doc/DQ123?id=42', title: 'Duplicate URL deduped' },
        ],
      },
    },
    {
      status: 'ok',
      data: {
        material_ref: { source_ref: { url: 'https://scholar.google.com/scholar?q=doxa&api_key=leak' } },
      },
    },
  );
  assert.equal(sources.length, 2);
  assert.equal(sources[0].domain, 'docs.qq.com');
  assert.equal(sources[0].url, 'https://docs.qq.com/doc/DQ123?id=42');
  assert.equal(sources[1].domain, 'scholar.google.com');
  assert.equal(sources[1].url, 'https://scholar.google.com/scholar?q=doxa');

  // 2. OAR External Agent real lifecycle (BOUND -> WAIT_AUTH -> COMPLETED with result_capsule & UNKNOWN quota intact)
  const projector = createActivityProjector({ sessionId: 's-oar' });
  projector.consume(makeUiEvent('tool.status', {
    tool: 'submit_plan',
    call_id: 'oar-call-1',
    status: 'running',
    oar: {
      attempt_id: 'att-1',
      status: 'BOUND',
      native_ref: { version: 1, backend_kind: 'oar', execution_id: 'oar-exec-1', runtime: 'claude_code' },
      quota: 'UNKNOWN',
    },
  }, { session_id: 's-oar', run_id: 'r-oar' }));

  let oarItem = projector.getRunActivities('r-oar')[0];
  assert.equal(oarItem.type, 'external_agent');
  assert.equal(oarItem.provider, 'oar');
  assert.equal(oarItem.agent_id, 'claude_code');
  assert.equal(oarItem.status, 'running');

  // OAR returnsneeds_authorization / auth.required -> waiting_user
  projector.consume(makeUiEvent('tool.status', {
    tool: 'submit_plan',
    call_id: 'oar-call-1',
    status: 'ok',
    result: {
      status: 'WAIT_AUTH',
      auth_required: true,
      auth_state: 'auth.required',
      login_prompt: 'Sign in via official claude_code client, then retry.',
      native_ref: { version: 1, backend_kind: 'oar', execution_id: 'oar-exec-1', runtime: 'claude_code' },
      quota: 'UNKNOWN',
    },
  }, { session_id: 's-oar', run_id: 'r-oar' }));

  oarItem = projector.getRunActivities('r-oar')[0];
  assert.equal(oarItem.status, 'waiting_user');
  assert.match(oarItem.summary, /claude_code/);
  assert.equal(oarItem.raw_record.result.quota, 'UNKNOWN');

  // 3. auth.required & browser.handoff preserve waiting_user across unknown stream end
  projector.consume(makeUiEvent('auth.required', {
    provider_id: 'tencent_docs',
    auth_mode: 'oauth',
    reason: 'AUTH_REQUIRED',
  }, { session_id: 's-oar', run_id: 'r-oar' }));

  projector.consume(makeUiEvent('browser.handoff', {
    handoff_id: 'hoff_99',
    browser_app: 'mimi_browser',
    session_id: 's-oar',
    reason: 'mfa',
    target_url_origin: 'https://wx.mail.qq.com/login?sid=secret_sid',
    status: 'waiting_user',
  }, { session_id: 's-oar', run_id: 'r-oar' }));

  // Stream disconnects while paused waiting for user -> settleRunningAsUnknown preserves waiting_user!
  projector.settleRunningAsUnknown('r-oar');
  const waitingItems = projector.getRunActivities('r-oar');
  assert.equal(waitingItems.every(i => i.status === 'waiting_user'), true);
  assert.equal(waitingItems.some(i => i.status === 'running'), false);

  // Explicit user resume settles browser_handoff to completed
  projector.consume({ name: 'browser:handoff-resumed', payload: { handoff_id: 'hoff_99', session_id: 's-oar' } });
  const handoffItem = projector.getRunActivities('r-oar').find(i => i.type === 'browser_handoff');
  assert.equal(handoffItem.status, 'completed');
  assert.equal(handoffItem.summary, 'mfa · https://wx.mail.qq.com');
});

test('UI03 Security Boundary: strips secrets, tokens, passwords, and hidden CoT from all projected records and events', () => {
  const rawEvent = {
    name: 'tool.status',
    payload: makeUiEvent('tool.status', {
      tool: 'mcp__wecom__send',
      call_id: 'sec-1',
      status: 'failed',
      password: 'my-super-secret-password',
      access_token: 'tok_live_secret_999',
      headers: { Authorization: 'Bearer tok_live_secret_999', Cookie: 'sid=cookie_secret' },
      reasoning_content: 'INTERNAL_HIDDEN_COT_NEVER_SHOW_THIS',
      chain_of_thought: 'RAW_COT_TRACE_12345',
      reasoning_summary: '公开展示的模型摘要',
      error: 'Auth failed with Bearer sk-proj1234567890abcdef and api_key=leak_key_999',
      sources: ['https://admin:hunter2@exmail.qq.com/cgi-bin/loginpage?token=secret_q&page=1'],
    }),
  };

  const translated = translateMimiUiEvent(rawEvent, { originSessionId: 'sess-1' });
  const projector = createActivityProjector({ sessionId: 'sess-1' });
  for (const ev of translated.sessionEvents) projector.consume(ev);

  const serialized = JSON.stringify({
    translated,
    activities: projector.getSessionActivities('sess-1'),
  });

  for (const forbidden of [
    'my-super-secret-password',
    'tok_live_secret_999',
    'cookie_secret',
    'INTERNAL_HIDDEN_COT_NEVER_SHOW_THIS',
    'RAW_COT_TRACE_12345',
    'sk-proj1234567890abcdef',
    'leak_key_999',
    'hunter2',
    'secret_q',
  ]) {
    assert.equal(serialized.includes(forbidden), false, `Forbidden value leaked: ${forbidden}`);
  }
  assert.equal(serialized.includes('公开展示的模型摘要'), true);
  const toolAct = projector.getRunActivities('run-1').find(a => a.type === 'mcp');
  assert.equal(toolAct.sources[0].url, 'https://exmail.qq.com/cgi-bin/loginpage?page=1');
  assert.equal(stripSecrets({ cot: 'hidden', token: 'x', ok: 1 }).cot, undefined);
});

test('UI03 Terminal Settlement, Unknown Recovery & History Restore: zero residual running items and never coerces unknown to completed', async () => {
  // 1. Truncated stream where backend /runs/ still reports `running` (or fails) -> settles to `unknown`, NEVER `completed` or `running`!
  const sender = new ChatSender({
    http: async path => {
      if (path.includes('/runs/')) return { run_id: 'r-trunc', session_id: 's-trunc', status: 'running' };
      return { session_id: 's-trunc', data: [] };
    },
    fetch: async () => makeSseResponse([
      makeUiEvent('turn.started', {}, { session_id: 's-trunc', run_id: 'r-trunc' }),
      makeUiEvent('tool.status', { tool: 'zotero_search', call_id: 'done-call', status: 'ok', result: { count: 1 } }, { session_id: 's-trunc', run_id: 'r-trunc' }),
      makeUiEvent('tool.status', { tool: 'read_source', call_id: 'inflight-call', status: 'running' }, { session_id: 's-trunc', run_id: 'r-trunc' }),
      // Stream ends without turn.completed!
    ]),
  });

  const stateAfterTrunc = await sender.send({ session_id: 's-trunc', text: '读文献' });
  const truncActivities = stateAfterTrunc.activitiesForRun('r-trunc');
  assert.equal(truncActivities.some(a => a.status === 'running'), false, 'Zero running activities after truncated stream');
  assert.equal(truncActivities.find(a => a.activity_id === 'tool:done-call').status, 'completed');
  assert.equal(truncActivities.find(a => a.activity_id === 'tool:inflight-call').status, 'unknown');

  // 2. Cancellation settles running activities to `cancelled`
  const cancelSession = new ChatSession('s-cancel');
  cancelSession.apply({ name: 'run.started', payload: { session_id: 's-cancel', run_id: 'r-cancel' } });
  cancelSession.apply({ name: 'tool.status', payload: { session_id: 's-cancel', run_id: 'r-cancel', tool: 'web_search', call_id: 'c1', status: 'running' } });
  cancelSession.apply({ name: 'run.cancelled', payload: { session_id: 's-cancel', run_id: 'r-cancel' } });
  assert.equal(cancelSession.activitiesForRun('r-cancel')[0].status, 'cancelled');
  assert.equal(cancelSession.activitiesForRun('r-cancel').some(a => a.status === 'running'), false);

  // 3. Cold history restore: matched tool result -> completed with domains; unmatched tool call -> unknown (never completed!)
  const coldSession = new ChatSession('s-cold');
  coldSession.restore({
    session_id: 's-cold',
    data: [
      {
        id: 101,
        session_id: 's-cold',
        role: 'assistant',
        content: '',
        tool_calls: [
          { id: 'hist-ok', function: { name: 'search_sources', arguments: '{"query":"Mimi"}' } },
          { id: 'hist-unmatched', function: { name: 'read_source', arguments: '{"ref":"https://example.org/paper"}' } },
        ],
      },
      {
        id: 102,
        session_id: 's-cold',
        role: 'tool',
        tool_call_id: 'hist-ok',
        name: 'search_sources',
        content: JSON.stringify({ status: 'ok', data: { candidates: [{ url: 'https://example.edu/paper', title: 'Paper' }] } }),
      },
    ],
  });

  const restoredActs = coldSession.activities;
  assert.equal(restoredActs.length, 2);
  assert.equal(restoredActs.some(a => a.status === 'running'), false);
  const histOk = restoredActs.find(a => a.activity_id === 'tool:hist-ok');
  const histUnmatched = restoredActs.find(a => a.activity_id === 'tool:hist-unmatched');
  assert.equal(histOk.status, 'completed');
  assert.equal(histOk.sources[0].domain, 'example.edu');
  assert.equal(histUnmatched.status, 'unknown', 'Unmatched historical tool call without completion proof must stay unknown');
});

test('UI03 End-to-End Wiring: activity-panel fallback & UI01/UI02 renderer seam, session/view switch disposal, threadScroll, drafts, GenUI committed_state, feedbackQueue, and browser.handoff', async () => {
  const dom = createTestDom();
  const listeners = new Map();
  const blockStore = createBlockStore({ localInteraction: true, authoritative: false });
  const threadScroll = createThreadScroll(dom.scroller, dom.thread, { enabled: () => true });

  // Simulate initial bottom dimensions; we will scroll up in s1 once s1 is opened.
  dom.scroller.scrollHeight = 1000;
  dom.scroller.clientHeight = 400;
  dom.scroller.scrollTop = 600;

  const rowNodes = new Map();
  function reconcileThreadMessages(messages) {
    threadScroll.beforeChange();
    const keep = new Set(messages.map(m => m.presentation_key));
    for (const [k, entry] of rowNodes.entries()) {
      if (!keep.has(k)) {
        entry.container.remove();
        rowNodes.delete(k);
      }
    }
    for (const m of messages) {
      const key = m.presentation_key;
      if (!rowNodes.has(key)) {
        const container = dom.doc.createElement('div');
        if (m.me) {
          container.className = 'mine';
          const txt = dom.doc.createElement('span');
          txt.dataset.chatText = '';
          container.append(txt);
          dom.thread.append(container);
          rowNodes.set(key, { container, bubble: container });
        } else {
          container.className = 'grp';
          const bubble = dom.doc.createElement('div');
          bubble.className = 'bub mb';
          const txt = dom.doc.createElement('span');
          txt.dataset.chatText = '';
          const macts = dom.doc.createElement('span');
          macts.className = 'macts';
          bubble.append(txt, macts);
          container.append(bubble);
          dom.thread.append(container);
          rowNodes.set(key, { container, bubble });
        }
      }
    }
    threadScroll.changed();
  }

  const values = {
    view: 'mimi',
    THREADS: { mimi: [], side: [] },
    BOTS: [{ id: 'mimi', name: '秘秘' }],
    GROUPS: [],
    SIDES: [],
    input: dom.input,
    thread: dom.thread,
    threadScroll,
    reconcileThreadMessages,
    patchMessage: () => false,
    dango: () => '',
    renderList() {},
    renderThread() { reconcileThreadMessages(values.THREADS[values.view] || []); },
    'original:renderThread'() { reconcileThreadMessages(values.THREADS[values.view] || []); },
    grow() {},
    go(v) { values.view = v; ctx.emit('shell:view', { id: v }); },
  };

  let streamGateRelease;
  const streamGate = new Promise(r => { streamGateRelease = r; });
  const sentBodies = [];
  const originalFetch = globalThis.fetch;

  globalThis.fetch = async (_url, opts) => {
    sentBodies.push(JSON.parse(opts.body));
    const encoder = new TextEncoder();
    const firstChunk = [
      makeUiEvent('turn.started', {
        provider: 'deepseek',
        reasoning_summary: '先检索文献并打开认证门禁检查',
      }, { session_id: 's1', run_id: 'r1', message_id: 'm1' }),
      makeUiEvent('tool.status', {
        tool: 'search_sources',
        call_id: 'c-search',
        status: 'running',
      }, { session_id: 's1', run_id: 'r1', message_id: 'm1' }),
    ]
      .map(ev => `event: ${ev.type}\ndata: ${JSON.stringify(ev)}\n\n`)
      .join('');

    const secondChunk = [
      makeUiEvent('tool.status', {
        tool: 'search_sources',
        call_id: 'c-search',
        status: 'ok',
        result: {
          status: 'ok',
          data: { candidates: [{ url: 'https://www.cuhk.edu.hk/research', title: 'CUHK Research' }] },
        },
      }, { session_id: 's1', run_id: 'r1', message_id: 'm1' }),
      makeUiEvent('browser.handoff', {
        handoff_id: 'ho-live',
        browser_app: 'mimi_browser',
        session_id: 's1',
        reason: 'login',
        target_url_origin: 'https://docs.qq.com/desktop?secret=strip-me',
        status: 'waiting_user',
      }, { session_id: 's1', run_id: 'r1', message_id: 'm1' }),
      makeUiEvent('text.delta', { delta: '请确认阅读参数：' }, { session_id: 's1', run_id: 'r1', message_id: 'm1' }),
      makeUiEvent('genui.block', {
        markup: '<Card title="计划"><Slider name="days" label="天数" min="1" max="7" value="3"/></Card>',
      }, { session_id: 's1', run_id: 'r1', message_id: 'm1' }),
      makeUiEvent('turn.completed', { status: 'ok' }, { session_id: 's1', run_id: 'r1', message_id: 'm1' }),
    ]
      .map(ev => `event: ${ev.type}\ndata: ${JSON.stringify(ev)}\n\n`)
      .join('');

    const stream = new ReadableStream({
      async start(controller) {
        controller.enqueue(encoder.encode(firstChunk));
        await streamGate;
        controller.enqueue(encoder.encode(secondChunk));
        controller.close();
      },
    });
    return new Response(stream, { headers: { 'Content-Type': 'text/event-stream' } });
  };

  const ctx = {
    fixture: false,
    hostFeatures: [],
    genuiFlags: { incremental_rendering: true, local_streaming_interaction: true, motion: false },
    auth: { authenticated: true, principal: 'owner', profile: 'default', allowed_sessions: ['s1', 's2'] },
    root: dom.root,
    slots: { input: dom.input, thread: dom.thread, ident: { querySelector: () => null } },
    ui: { toast() {} },
    prototype: {
      get: k => values[k],
      set: (k, v) => { values[k] = v; },
      call: (k, ...a) => values[k]?.(...a),
    },
    on: (name, fn) => {
      const arr = listeners.get(name) || [];
      arr.push(fn);
      listeners.set(name, arr);
      return () => {
        const idx = arr.indexOf(fn);
        if (idx >= 0) arr.splice(idx, 1);
      };
    },
    emit: (name, detail) => {
      if (name === 'chat:event') blockStore.consume(detail);
      for (const fn of [...(listeners.get(name) || [])]) fn(detail);
    },
    dispatch: async () => { throw Object.assign(new Error('unavailable'), { code: 'FEATURE_UNAVAILABLE' }); },
    http: async path => {
      if (path.endsWith('/sessions')) return { data: [{ id: 's1', title: 'S1' }, { id: 's2', title: 'S2' }] };
      if (path.endsWith('/targets')) return { version: '1', seats: [] };
      if (path.includes('/runs/')) return { run_id: 'r1', session_id: 's1', status: 'completed' };
      if (path.includes('/sessions/s2/messages')) return { session_id: 's2', data: [{ id: 201, session_id: 's2', role: 'assistant', content: 'S2 message' }] };
      return { session_id: 's1', data: [] };
    },
  };

  const handoffController = createBrowserHandoffController(ctx);
  const offHandoff = ctx.on('browser:handoff', p => handoffController.requestHandoff(p));
  const unmount = await targetRole.mount(ctx);

  try {
    ctx.emit('groups:changed', { items: [], status: 'ready' });

    // Save a draft on s2 first to verify per-session draft preservation across switches
    await targetRole.actions['chat:open']({ session_id: 's2', view: 'mimi' }, ctx);
    dom.input.value = 's2 未发送草稿';
    for (const fn of dom.input._listeners.get('input') || []) fn();

    // Switch to s1 -> s2 draft stored, s1 starts clean
    await targetRole.actions['chat:open']({ session_id: 's1', view: 'mimi' }, ctx);
    dom.flushRaf();
    assert.equal(dom.input.value, '');

    // User scrolls up off the bottom in s1 (scrollHeight=1000, clientHeight=400, scrollTop=120 -> following=false)
    dom.scroller.scrollHeight = 1000;
    dom.scroller.clientHeight = 400;
    dom.scroller.scrollTop = 120;
    threadScroll.beforeChange();

    // Queue a feedback rating on s1
    ctx.emit('chat_feedback:receipt', {
      applied: true,
      current_feedback: { session_id: 's1', message_id: '55', rating: 'up', version: 1 },
    });
    assert.equal(pendingFeedbackForSession(ctx, 's1').length, 1);

    // Start streaming turn on s1 (using standalone semantic DOM fallback first!)
    const sendPromise = targetRole.actions['chat:send']({ value: '查 CUHK 研究并排计划', view: 'mimi' }, ctx);
    await new Promise(r => setTimeout(r, 20));
    dom.flushRaf();

    // Mid-stream: fallback activity group renders running spinner & reasoning summary!
    assert.ok(dom.thread.querySelectorAll('[data-chat-activity]').length >= 1);
    assert.ok(dom.thread.querySelectorAll('[data-activity-spinner]').length >= 1, 'Running spinner shown mid-stream');
    // User scrolled-up position (120) was NOT yanked to bottom (1000)!
    assert.equal(dom.scroller.scrollTop, 120, 'threadScroll user scroll position preserved during live activity mount');

    // Now hot-wire UI01 + UI02 custom renderer contract via setActivityRenderer!
    const customLifecycle = { mounts: 0, updates: 0, destroys: 0, iconCalls: 0, lastActivities: [] };
    setActivityRenderer(ctx, {
      resolveIcon(identity) {
        customLifecycle.iconCalls++;
        return { id: identity.id, src: `/web/assets/icons/system/tool.svg`, alt: '', source: 'system_fallback' };
      },
      renderActivityGroup(activities, container, options) {
        customLifecycle.mounts++;
        customLifecycle.lastActivities = activities;
        options.resolveIcon?.({ id: 'search' });
        const el = container.ownerDocument.createElement('div');
        el.dataset.ui02Group = 'mounted';
        container.append(el);
        return {
          element: el,
          update(next) {
            customLifecycle.updates++;
            customLifecycle.lastActivities = next;
          },
          getState: () => ({ count: customLifecycle.lastActivities.length }),
          destroy() {
            customLifecycle.destroys++;
            el.remove();
          },
        };
      },
    });

    // Finish stream
    streamGateRelease();
    await sendPromise;
    dom.flushRaf();

    // Verify feedback was sent & cleared, GenUI committed_state intact, browser.handoff recorded, and zero running activities remain!
    assert.match(sentBodies[0].quote, /message 55: helpful \(up\)/);
    assert.equal(pendingFeedbackForSession(ctx, 's1').length, 0);

    const genuiSnap = blockStore.snapshot('s1', 'm1');
    assert.equal(genuiSnap.blocks[0].committed_state.days, 3);
    blockStore.editControl('s1', 'm1', 'ui_0', 'days', 6);
    assert.equal(blockStore.snapshot('s1', 'm1').blocks[0].committed_state.days, 3);
    assert.equal(blockStore.snapshot('s1', 'm1').blocks[0].state.days, 6);

    assert.equal(handoffController.snapshot('ho-live').status, 'waiting_user');
    assert.equal(handoffController.snapshot('ho-live').target_url_origin, 'https://docs.qq.com');

    const s1Activities = activeActivitiesForSession(ctx, 's1');
    assert.equal(s1Activities.some(a => a.status === 'running'), false, 'Zero running activities after turn completion');
    assert.equal(s1Activities.find(a => a.type === 'search').sources[0].domain, 'www.cuhk.edu.hk');
    assert.equal(dom.thread.querySelectorAll('[data-activity-spinner]').length, 0, 'Zero spinners in DOM');
    assert.ok(dom.thread.querySelector('[data-chat-tool-activity]'), 'Legacy [data-chat-tool-activity] preserved');
    assert.equal(customLifecycle.mounts, 1);
    assert.ok(customLifecycle.iconCalls >= 1);
    assert.equal(dom.scroller.scrollTop, 120, 'threadScroll still preserved at 120');

    // Switch back to s2 -> s1's UI02 activity group instance MUST be destroyed immediately, and s2 draft restored!
    await targetRole.actions['chat:open']({ session_id: 's2', view: 'mimi' }, ctx);
    assert.equal(customLifecycle.destroys, 1, 'Switching sessions disposes active UI02 display instance cleanly');
    assert.equal(getActivityPanel(ctx).activeCount(), 0);
    assert.equal(dom.input.value, 's2 未发送草稿', 'Per-session composer draft preserved across session switches');

    // Switch back to s1 -> re-mounts cleanly, then switch view to unbound `org` -> destroys cleanly!
    await targetRole.actions['chat:open']({ session_id: 's1', view: 'mimi' }, ctx);
    assert.equal(getActivityPanel(ctx).activeCount(), 1);
    values.go('org');
    assert.equal(getActivityPanel(ctx).activeCount(), 0, 'Switching to unbound view disposes active display instances');
  } finally {
    globalThis.fetch = originalFetch;
    offHandoff();
    handoffController.dispose();
    threadScroll.dispose();
    unmount();
  }
});
