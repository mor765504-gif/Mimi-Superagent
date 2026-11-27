// VNext17-W04 (Seam-2 / A04-A06): Activity Truth, Event Coverage Matrix,
// Parallel `(run_id, activity_id)` Deduplication, Cross-Session Isolation,
// Visible-Only Reasoning Summaries, and Terminal/History Spinner & Timer Freeze.

import test from 'node:test';
import assert from 'node:assert/strict';

import { UI_CONTRACT } from '../../../web/shared/chat/mimi-ui-events.js';
import {
  ACTIVITY_EVENT_COVERAGE,
  ACTIVITY_STATUSES,
  ACTIVITY_TYPES,
  createActivityProjector,
  extractVisibleReasoningSummary,
} from '../../../web/shared/chat/activity-projector.js';
import { ChatSession } from '../../../web/shared/chat/session.js';
import {
  extractVisibleSummaryText,
  renderActivity,
  renderActivityGroup,
} from '../../../web/shared/activity/index.js';
import { resolveIcon } from '../../../web/shared/icons/resolve.js';
import {
  createActivityPanel,
  renderFallbackActivityGroup,
} from '../../../web/features/target_role/activity-panel.js';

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

function createDomAndClock({ lang = 'zh-CN', initialNow = 1_732_620_000_000 } = {}) {
  let now = initialNow;
  let nextId = 1;
  const intervals = new Map();
  const timeouts = new Map();

  class FakeEl {
    constructor(tag = 'div') {
      this.ownerDocument = doc;
      this.tagName = String(tag).toUpperCase();
      this.nodeType = 1;
      this._attrs = new Map();
      this.children = [];
      this.parentElement = null;
      this.parentNode = null;
      this.isConnected = true;
      this._text = '';
      this._html = '';
      this.open = false;
      this.style = {
        _map: new Map(),
        setProperty(k, v) { this._map.set(k, String(v)); },
        getPropertyValue(k) { return this._map.get(k) || ''; },
      };
      this.listeners = new Map();
      this.classList = {
        contains: cls => this.className.split(/\s+/).filter(Boolean).includes(cls),
        add: (...names) => {
          const s = new Set(this.className.split(/\s+/).filter(Boolean));
          names.forEach(n => { if (n) s.add(n); });
          this.setAttribute('class', [...s].join(' '));
        },
        remove: (...names) => {
          const s = new Set(this.className.split(/\s+/).filter(Boolean));
          names.forEach(n => s.delete(n));
          this.setAttribute('class', [...s].join(' '));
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

    get className() { return this._attrs.get('class') || ''; }
    set className(v) { this.setAttribute('class', String(v || '')); }
    get firstChild() { return this.children[0] || null; }

    get textContent() {
      if (this.children.length) return this.children.map(c => c.textContent).join('');
      return this._text;
    }
    set textContent(v) {
      this.replaceChildren();
      this._html = '';
      this._text = String(v ?? '');
    }

    get innerHTML() {
      if (this._html) return this._html;
      return this.children.map(c => c.outerHTML).join('') || this._text;
    }
    set innerHTML(v) {
      this.replaceChildren();
      this._html = String(v ?? '');
      this._text = this._html.replace(/<[^>]+>/g, '');
    }

    get outerHTML() {
      const attrs = [...this._attrs.entries()].map(([k, v]) => `${k}="${v}"`).join(' ');
      const head = attrs ? `<${this.tagName.toLowerCase()} ${attrs}>` : `<${this.tagName.toLowerCase()}>`;
      return `${head}${this.innerHTML}</${this.tagName.toLowerCase()}>`;
    }

    setAttribute(k, v) { this._attrs.set(k, String(v)); }
    getAttribute(k) { return this._attrs.has(k) ? this._attrs.get(k) : null; }
    hasAttribute(k) { return this._attrs.has(k); }
    removeAttribute(k) { this._attrs.delete(k); }

    append(...nodes) {
      for (const n of nodes) {
        if (!n || typeof n !== 'object') continue;
        if (n.parentElement) n.remove();
        n.parentElement = this;
        n.parentNode = this;
        n.isConnected = this.isConnected;
        this.children.push(n);
      }
    }

    insertBefore(node, ref) {
      if (!node || typeof node !== 'object') return node;
      if (node.parentElement) node.remove();
      node.parentElement = this;
      node.parentNode = this;
      node.isConnected = this.isConnected;
      const idx = ref ? this.children.indexOf(ref) : -1;
      if (idx >= 0) this.children.splice(idx, 0, node);
      else this.children.push(node);
      return node;
    }

    replaceChildren(...nodes) {
      for (const c of this.children) {
        c.parentElement = null;
        c.parentNode = null;
        c.isConnected = false;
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
      this.isConnected = false;
    }

    addEventListener(type, fn) {
      if (!this.listeners.has(type)) this.listeners.set(type, new Set());
      this.listeners.get(type).add(fn);
    }
    removeEventListener(type, fn) {
      this.listeners.get(type)?.delete(fn);
    }
    click() {
      for (const fn of [...(this.listeners.get('click') || [])]) {
        fn({ type: 'click', target: this, preventDefault() {} });
      }
    }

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
      const walk = node => {
        for (const child of node.children) {
          if (selectors.some(sel => matchesSingle(child, sel))) results.push(child);
          walk(child);
        }
      };
      walk(this);
      return results;
    }

    querySelector(sel) {
      return this.querySelectorAll(sel)[0] || null;
    }
  }

  const win = {
    matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
    setInterval(fn, ms) {
      const id = nextId++;
      intervals.set(id, { fn, ms });
      return id;
    },
    clearInterval(id) {
      intervals.delete(id);
    },
    setTimeout(fn, ms) {
      const id = nextId++;
      timeouts.set(id, { fn, ms });
      return id;
    },
    clearTimeout(id) {
      timeouts.delete(id);
    },
  };

  const doc = {
    documentElement: { lang, dataset: { theme: 'dark' } },
    defaultView: win,
    createElement: tag => new FakeEl(tag),
  };

  const root = doc.createElement('div');
  const thread = doc.createElement('div');
  root.append(thread);

  return {
    doc,
    win,
    root,
    thread,
    intervals,
    timeouts,
    now: () => now,
    advanceMs(ms) {
      now += ms;
      for (const entry of [...intervals.values()]) entry.fn();
    },
  };
}

test('V17-W04 Event Coverage Matrix: covers all 9 AG-UI & runtime event classes while preserving mimi-ui/1 contract', () => {
  assert.equal(UI_CONTRACT, 'mimi-ui/1');
  assert.equal(ACTIVITY_TYPES.length, 12);
  assert.equal(ACTIVITY_STATUSES.length, 6);

  const classes = ACTIVITY_EVENT_COVERAGE.map(row => row.event_class);
  assert.deepEqual(classes, [
    'run',
    'text',
    'tool',
    'state',
    'activity',
    'subagent',
    'waiting_approval_takeover',
    'cancelled_failed_unknown',
    'completed',
  ]);

  const projector = createActivityProjector({ sessionId: 's-matrix' });

  // 1. Run + Step (`/v1/runs` `{ event, run_id, timestamp }` envelope + `runtime.provider`)
  projector.consume({
    event: 'run.started',
    run_id: 'r-mat',
    session_id: 's-matrix',
    timestamp: 1732620000.0,
    runtime: { provider: 'deepseek', model: 'deepseek-reasoner' },
  });
  assert.equal(projector.getRunActivities('r-mat')[0].provider, 'deepseek');

  projector.consume({
    event: 'step.started',
    run_id: 'r-mat',
    session_id: 's-matrix',
    step_id: 'st-1',
    label: '核对检索策略',
    timestamp: 1732620000.5,
  });
  projector.consume({
    event: 'step.completed',
    run_id: 'r-mat',
    session_id: 's-matrix',
    step_id: 'st-1',
    label: '核对检索策略',
    timestamp: 1732620001.0,
  });

  // 2. Streaming visible reasoning summary + `/v1/runs` `message.delta` settlement
  projector.consume({
    name: 'response.reasoning_summary_text.delta',
    payload: { session_id: 's-matrix', run_id: 'r-mat', item_id: 'rs-1', delta: '第一步：检索多源图片证据；', ts: 1732620001.2 },
  });
  projector.consume({
    name: 'response.reasoning_summary_text.delta',
    payload: { session_id: 's-matrix', run_id: 'r-mat', item_id: 'rs-1', delta: '第二步：绑定引用并核验权限。', ts: 1732620001.5 },
  });
  assert.equal(projector.getRunActivities('r-mat').find(a => a.activity_id === 'rs-1').status, 'running');

  // 3. Tool (`image_search` -> `search`, `resolve_media_ref` -> `source_read`, `/v1/runs` `tool.started` + `tool.completed` with `duration`)
  projector.consume({
    event: 'tool.started',
    run_id: 'r-mat',
    session_id: 's-matrix',
    tool: 'image_search',
    preview: 'CUHK campus architecture',
    timestamp: 1732620002.0,
  });
  projector.consume({
    event: 'tool.completed',
    run_id: 'r-mat',
    session_id: 's-matrix',
    tool: 'image_search',
    duration: 1.4,
    error: false,
    preview: JSON.stringify({
      images: [{ source_url: 'https://www.cuhk.edu.hk/campus.jpg', title: 'CUHK Campus' }],
    }),
    timestamp: 1732620003.4,
  });

  // 4 & 5. State (`state.delta`) + Activity (`activity.snapshot` / `activity.completed`)
  projector.consume({
    name: 'state.delta',
    payload: {
      session_id: 's-matrix',
      run_id: 'r-mat',
      memory: { id: 'mem-1', title: '工作空间偏好', status: 'ok', summary: '深色模式 · 中文优先' },
    },
  });
  projector.consume({
    name: 'activity.snapshot',
    payload: {
      session_id: 's-matrix',
      run_id: 'r-mat',
      activity_id: 'act-mcp-1',
      activityType: 'mcp',
      content: { title: 'Notion 知识库', provider: 'notion', status: 'running', started_at: 1732620003.5 },
    },
  });
  projector.consume({
    name: 'activity.completed',
    payload: {
      session_id: 's-matrix',
      run_id: 'r-mat',
      activity_id: 'act-mcp-1',
      finished_at: 1732620004.5,
    },
  });

  // 6. Subagent (`subagent.start` -> `subagent.progress` -> `subagent.complete`)
  projector.consume({
    event: 'subagent.start',
    run_id: 'r-mat',
    session_id: 's-matrix',
    subagent_id: 'sub-worker-1',
    goal: '核验桌面窗口树',
    task_index: 0,
    task_count: 2,
    timestamp: 1732620004.6,
  });
  projector.consume({
    event: 'subagent.complete',
    run_id: 'r-mat',
    session_id: 's-matrix',
    subagent_id: 'sub-worker-1',
    status: 'completed',
    summary: '已读取 2 个窗口快照',
    duration_seconds: 2.3,
    tool_count: 3,
    timestamp: 1732620006.9,
  });

  // 7. Waiting-approval / Takeover (`approval.request` -> `approval.responded`, `desktop.takeover` -> `takeover.resumed`)
  projector.consume({
    event: 'approval.request',
    run_id: 'r-mat',
    session_id: 's-matrix',
    request_id: 'req-app-1',
    command: 'rm -rf ./tmp-cache',
    summary: '清理临时缓存目录',
    timestamp: 1732620007.0,
  });
  assert.equal(projector.getRunActivities('r-mat').find(a => a.activity_id === 'approval:req-app-1').status, 'waiting_user');
  projector.consume({
    event: 'approval.responded',
    run_id: 'r-mat',
    session_id: 's-matrix',
    request_id: 'req-app-1',
    choice: 'once',
    timestamp: 1732620008.0,
  });
  assert.equal(projector.getRunActivities('r-mat').find(a => a.activity_id === 'approval:req-app-1').status, 'completed');

  projector.consume({
    name: 'desktop.takeover',
    payload: {
      session_id: 's-matrix',
      run_id: 'r-mat',
      takeover_id: 'tk-gui-1',
      reason: 'macOS 系统权限弹窗需前台点击确认',
      started_at: 1732620008.2,
    },
  });
  assert.equal(projector.getRunActivities('r-mat').find(a => a.activity_id === 'takeover:tk-gui-1').status, 'waiting_user');
  projector.consume({
    name: 'takeover.resumed',
    payload: { session_id: 's-matrix', run_id: 'r-mat', takeover_id: 'tk-gui-1', finished_at: 1732620009.2 },
  });
  assert.equal(projector.getRunActivities('r-mat').find(a => a.activity_id === 'takeover:tk-gui-1').status, 'completed');

  // Stream `message.delta` settles in-flight reasoning summary to `completed`, then `run.completed` closes the run!
  projector.consume({
    event: 'message.delta',
    run_id: 'r-mat',
    session_id: 's-matrix',
    delta: '全部核验已完成。',
    timestamp: 1732620009.5,
  });
  assert.equal(projector.getRunActivities('r-mat').find(a => a.activity_id === 'rs-1').status, 'completed');

  projector.consume({
    event: 'run.completed',
    run_id: 'r-mat',
    session_id: 's-matrix',
    completed: true,
    partial: false,
    interrupted: false,
    timestamp: 1732620010.0,
  });

  const finalItems = projector.getRunActivities('r-mat');
  assert.equal(finalItems.some(a => a.status === 'running'), false);
  const imgSearch = finalItems.find(a => a.tool_name === 'image_search');
  assert.equal(imgSearch.type, 'search');
  assert.equal(imgSearch.duration_ms, 1400);
  assert.equal(imgSearch.sources[0].domain, 'www.cuhk.edu.hk');
  const subWorker = finalItems.find(a => a.activity_id === 'subagent:sub-worker-1');
  assert.equal(subWorker.type, 'external_agent');
  assert.equal(subWorker.duration_ms, 2300);
  assert.match(subWorker.progress, /3 tools/);

  // 8. `run.completed` carrying Hermes `partial: true` settles running items to `failed` (never `completed`!)
  projector.consume({ event: 'run.started', run_id: 'r-partial', session_id: 's-matrix' });
  projector.consume({
    event: 'run.completed',
    run_id: 'r-partial',
    session_id: 's-matrix',
    completed: false,
    partial: true,
    turn_exit_reason: 'max_iterations_exceeded',
  });
  const partialItems = projector.getRunActivities('r-partial');
  assert.equal(partialItems[0].status, 'failed');
  assert.equal(partialItems[0].title, '执行失败');
  assert.match(partialItems[0].error, /max_iterations_exceeded/);
});

test('V17-W04 Parallel Activities & Session Isolation: updates original card by (run_id, activity_id), zero duplicate cards on unkeyed->restore, zero cross-session bleed', () => {
  // 1. Parallel subagents + parallel tools with `call_id` / `tool_call_id` + unkeyed Hermes `tool.started` -> `restore()`
  const sessionA = new ChatSession('sess-alpha');
  const sessionB = new ChatSession('sess-beta');

  sessionA.apply({ name: 'run.started', payload: { session_id: 'sess-alpha', run_id: 'run-shared', seq: 1 } });
  sessionB.apply({ name: 'run.started', payload: { session_id: 'sess-beta', run_id: 'run-shared', seq: 1 } });

  // Parallel tools in sessionA: one keyed via `call_id`, one keyed via `tool_call_id`, two unkeyed parallel `search_sources`
  sessionA.activityProjector.consume({
    name: 'tool.status',
    payload: { session_id: 'sess-alpha', run_id: 'run-shared', seq: 2, tool: 'mcp__github__get_pr', call_id: 'call-gh-1', status: 'running' },
  }, { sessionId: 'sess-alpha', originSessionId: 'sess-alpha' });

  sessionA.activityProjector.consume({
    name: 'tool.started',
    payload: { session_id: 'sess-alpha', run_id: 'run-shared', seq: 3, tool_name: 'search_sources', args: { query: 'Cua Driver ABI' }, ts: 1732620100.0 },
  }, { sessionId: 'sess-alpha', originSessionId: 'sess-alpha' });

  sessionA.activityProjector.consume({
    name: 'tool.started',
    payload: { session_id: 'sess-alpha', run_id: 'run-shared', seq: 4, tool_name: 'search_sources', args: { query: 'EgoLite Handoff' }, ts: 1732620100.2 },
  }, { sessionId: 'sess-alpha', originSessionId: 'sess-alpha' });

  // Parallel subagents in sessionA
  sessionA.activityProjector.consume({
    event: 'subagent.start',
    session_id: 'sess-alpha',
    run_id: 'run-shared',
    seq: 5,
    delegation_id: 'del-9',
    task_index: 0,
    task_count: 2,
    goal: '审计 VM 生命周期',
  }, { sessionId: 'sess-alpha', originSessionId: 'sess-alpha' });

  sessionA.activityProjector.consume({
    event: 'subagent.start',
    session_id: 'sess-alpha',
    run_id: 'run-shared',
    seq: 6,
    delegation_id: 'del-9',
    task_index: 1,
    task_count: 2,
    goal: '审计 Cua 权限门禁',
  }, { sessionId: 'sess-alpha', originSessionId: 'sess-alpha' });

  assert.equal(sessionA.activitiesForRun('run-shared').length, 5);

  // Update keyed tool using `tool_call_id` (instead of `call_id`) -> MUST update `tool:call-gh-1` in place, NOT duplicate!
  sessionA.activityProjector.consume({
    name: 'tool.output_risk',
    payload: { session_id: 'sess-alpha', run_id: 'run-shared', seq: 7, tool_name: 'mcp__github__get_pr', tool_call_id: 'call-gh-1', risk_metadata: { risk: 'medium' } },
  }, { sessionId: 'sess-alpha', originSessionId: 'sess-alpha' });
  sessionA.activityProjector.consume({
    name: 'tool.status',
    payload: { session_id: 'sess-alpha', run_id: 'run-shared', seq: 8, tool: 'mcp__github__get_pr', tool_call_id: 'call-gh-1', status: 'ok', result: { number: 42 } },
  }, { sessionId: 'sess-alpha', originSessionId: 'sess-alpha' });

  // Subagent #2 finishes BEFORE Subagent #1 -> updates only `subagent:del-9:1` in place!
  sessionA.activityProjector.consume({
    event: 'subagent.complete',
    session_id: 'sess-alpha',
    run_id: 'run-shared',
    seq: 9,
    delegation_id: 'del-9',
    task_index: 1,
    task_count: 2,
    status: 'timed_out',
    failure_reason: 'Subagent timed out after 30s',
  }, { sessionId: 'sess-alpha', originSessionId: 'sess-alpha' });

  const afterSub2 = sessionA.activitiesForRun('run-shared');
  assert.equal(afterSub2.length, 5, 'Zero duplicate cards created during parallel tool & subagent updates');
  assert.equal(afterSub2.find(a => a.activity_id === 'tool:call-gh-1').status, 'completed');
  assert.equal(afterSub2.find(a => a.activity_id === 'subagent:del-9:0').status, 'running');
  assert.equal(afterSub2.find(a => a.activity_id === 'subagent:del-9:1').status, 'failed');

  // Complete unkeyed `search_sources` calls, then run `restore(history, run)` with persisted `tool_calls` IDs:
  // Unkeyed live items MUST reconcile into `tool:persisted-s1` and `tool:persisted-s2` with ZERO leftover duplicates!
  sessionA.activityProjector.consume({
    name: 'tool.completed',
    payload: { session_id: 'sess-alpha', run_id: 'run-shared', seq: 10, tool_name: 'search_sources', duration: 0.8, ts: 1732620100.8 },
  }, { sessionId: 'sess-alpha', originSessionId: 'sess-alpha' });
  sessionA.activityProjector.consume({
    name: 'tool.completed',
    payload: { session_id: 'sess-alpha', run_id: 'run-shared', seq: 11, tool_name: 'search_sources', duration: 1.1, ts: 1732620101.3 },
  }, { sessionId: 'sess-alpha', originSessionId: 'sess-alpha' });

  sessionA.restore(
    {
      session_id: 'sess-alpha',
      data: [
        {
          id: 501,
          session_id: 'sess-alpha',
          role: 'assistant',
          content: '检索完成。',
          run_id: 'run-shared',
          tool_calls: [
            { id: 'call-gh-1', function: { name: 'mcp__github__get_pr', arguments: '{}' } },
            { id: 'persisted-s1', function: { name: 'search_sources', arguments: '{"query":"Cua Driver ABI"}' } },
            { id: 'persisted-s2', function: { name: 'search_sources', arguments: '{"query":"EgoLite Handoff"}' } },
          ],
        },
        { id: 502, session_id: 'sess-alpha', role: 'tool', tool_call_id: 'call-gh-1', content: '{"number":42}' },
        { id: 503, session_id: 'sess-alpha', role: 'tool', tool_call_id: 'persisted-s1', content: '{"status":"ok"}' },
        { id: 504, session_id: 'sess-alpha', role: 'tool', tool_call_id: 'persisted-s2', content: '{"status":"ok"}' },
      ],
    },
    { run_id: 'run-shared', session_id: 'sess-alpha', status: 'completed' },
  );

  const reconciledA = sessionA.activitiesForRun('run-shared');
  const searchCardsA = reconciledA.filter(a => a.tool_name === 'search_sources');
  assert.equal(searchCardsA.length, 2, 'Unkeyed live tool.started items reconciled cleanly into 2 persisted tool_calls with zero duplicates');
  assert.deepEqual(searchCardsA.map(a => a.activity_id), ['tool:persisted-s1', 'tool:persisted-s2']);
  assert.equal(searchCardsA[0].duration_ms, 800);
  assert.equal(searchCardsA[1].duration_ms, 1100);

  // 2. Foreign session event rejected on scoped projector & shared projector isolates colliding run_ids
  const rejectedForeign = sessionA.activityProjector.consume(
    makeUiEvent('tool.status', { tool: 'web_search', call_id: 'foreign-leak', status: 'running' }, {
      session_id: 'sess-beta',
      run_id: 'run-shared',
    }),
    { sessionId: 'sess-alpha', originSessionId: 'sess-alpha' },
  );
  assert.equal(rejectedForeign, false, 'Foreign session frame rejected by session-scoped projector');
  assert.equal(sessionA.activities.some(a => a.activity_id === 'tool:foreign-leak'), false);

  // Shared unscoped projector with two concurrent sessions using identical `run_id` ('r-same')
  const sharedProjector = createActivityProjector();
  sharedProjector.consume(makeUiEvent('tool.status', { tool: 'web_search', call_id: 'c1', status: 'running' }, {
    session_id: 'sess-1',
    run_id: 'r-same',
  }));
  sharedProjector.consume(makeUiEvent('tool.status', { tool: 'read_source', call_id: 'c1', status: 'ok' }, {
    session_id: 'sess-2',
    run_id: 'r-same',
  }));
  assert.equal(sharedProjector.getSessionActivities('sess-1').length, 1);
  assert.equal(sharedProjector.getSessionActivities('sess-1')[0].status, 'running');
  assert.equal(sharedProjector.getSessionActivities('sess-2').length, 1);
  assert.equal(sharedProjector.getSessionActivities('sess-2')[0].status, 'completed');
  assert.equal(sharedProjector.getRunActivities('r-same', 'sess-1')[0].type, 'search');
  assert.equal(sharedProjector.getRunActivities('r-same', 'sess-2')[0].type, 'source_read');

  // 3. UI02 DOM card identity & expanded state preserved across parallel updates; panel blocks foreign session items
  const env = createDomAndClock();
  const panel = createActivityPanel({
    root: env.root,
    ui: { activityRenderer: { renderActivityGroup, resolveIcon } },
  });
  const bub = env.doc.createElement('div');
  bub.className = 'bub';
  env.thread.append(bub);

  // Inject a rogue foreign-session item into raw message lookup and verify panel strips it
  const mockSession = {
    session_id: 'sess-alpha',
    origin_session_id: 'sess-alpha',
    run_id: 'run-shared',
    activitiesForMessage: () => [
      { session_id: 'sess-alpha', run_id: 'run-shared', activity_id: 'tool:1', type: 'tool', title: 'Tool One', status: 'running' },
      { session_id: 'sess-alpha', run_id: 'run-shared', activity_id: 'tool:2', type: 'mcp', title: 'Tool Two', provider: 'github', status: 'running' },
      { session_id: 'sess-INTRUDER', run_id: 'run-shared', activity_id: 'tool:evil', type: 'tool', title: 'Leaked Cross-Session Card', status: 'running' },
    ],
    activitiesForRun: () => [],
  };
  const projected = [{ role: 'assistant', session_id: 'sess-alpha', run_id: 'run-shared', presentation_key: 'msg-a1', content: 'Working...' }];

  panel.syncSession({ thread: env.thread, session: mockSession, projected, nodes: [bub] });
  let cards = bub.querySelectorAll('[data-activity-card="true"]');
  assert.equal(cards.length, 2, 'Foreign-session activity blocked from mounting in sess-alpha bubble');
  const card1Before = cards[0];
  const card2Before = cards[1];
  card2Before.querySelector('.act-trigger').click();
  assert.equal(card2Before.getAttribute('data-state'), 'open');

  // Parallel update settles tool:2 while tool:1 stays running -> exact same DOM nodes & expanded state preserved!
  mockSession.activitiesForMessage = () => [
    { session_id: 'sess-alpha', run_id: 'run-shared', activity_id: 'tool:1', type: 'tool', title: 'Tool One', status: 'running' },
    { session_id: 'sess-alpha', run_id: 'run-shared', activity_id: 'tool:2', type: 'mcp', title: 'Tool Two', provider: 'github', status: 'completed', result: { ok: true } },
  ];
  panel.syncSession({ thread: env.thread, session: mockSession, projected, nodes: [bub] });
  cards = bub.querySelectorAll('[data-activity-card="true"]');
  assert.equal(cards.length, 2);
  assert.equal(cards[0], card1Before, 'Card 1 DOM node preserved');
  assert.equal(cards[1], card2Before, 'Card 2 DOM node preserved');
  assert.equal(cards[1].getAttribute('data-state'), 'open', 'Expanded state preserved on parallel card completion');
  assert.equal(cards[1].getAttribute('data-status'), 'completed');
  panel.dispose();
});

test('V17-W04 Reasoning Summary Truth: displays ONLY real visible summary text/blocks and never exposes or fabricates hidden CoT', () => {
  const projector = createActivityProjector({ sessionId: 's-cot' });

  // 1. All hidden CoT / empty summary shapes MUST produce ZERO reasoning cards!
  projector.consume(makeUiEvent('turn.started', {
    reasoning_content: 'SECRET_DEEPSEEK_COT_LINE_1',
    reasoning_details: [{ type: 'reasoning.text', text: 'OPENROUTER_RAW_COT' }],
    encrypted_content: 'gAAAAABnEncryptedOpenAICoTBlob',
    reasoning_encrypted_value: 'enc_blob_999',
    reasoning: 'RAW_PROVIDER_REASONING_ECHO_STRING',
    thinking_blocks: [{ type: 'thinking', thinking: 'ANTHROPIC_HIDDEN_THINKING', signature: 'sig_123' }],
    blocks: [
      { type: 'thinking', text: 'HIDDEN_BLOCK_COT' },
      { type: 'redacted_thinking', data: 'REDACTED_BLOB' },
    ],
    reasoning_summary: '   ',
  }, { session_id: 's-cot', run_id: 'r-hidden' }));

  // OpenAI Responses `output_item.added` with empty `summary: []`
  projector.consume({
    name: 'response.output_item.added',
    payload: {
      session_id: 's-cot',
      run_id: 'r-hidden',
      item: { id: 'rs_empty', type: 'reasoning', status: 'in_progress', summary: [] },
    },
  });

  // Object `reasoning_summary` with status/title ONLY and no visible text
  projector.consume(makeUiEvent('genui.state', {
    reasoning_summary: { id: 'rs_notext', title: 'Thinking...', status: 'running', encrypted_content: 'enc_only' },
  }, { session_id: 's-cot', run_id: 'r-hidden' }));

  // Hermes raw scratchpad / child thinking progress callbacks
  projector.consume({
    name: 'tool.progress',
    payload: { session_id: 's-cot', run_id: 'r-hidden', tool_name: '_thinking', delta: 'RAW_SCRATCHPAD_DELTA' },
  });
  projector.consume({
    event: 'reasoning.available',
    session_id: 's-cot',
    run_id: 'r-hidden',
    text: '<REASONING_SCRATCHPAD>SECRET_SCRATCHPAD</REASONING_SCRATCHPAD>',
  });
  projector.consume({
    event: 'subagent.thinking',
    session_id: 's-cot',
    run_id: 'r-hidden',
    preview: 'CHILD_SUBAGENT_HIDDEN_COT',
  });
  // `reasoning_summary` containing ONLY `<think>...</think>` or `<REASONING_SCRATCHPAD>` tags
  projector.consume(makeUiEvent('genui.state', {
    reasoning_summary: '<think>hidden internal monologue</think><REASONING_SCRATCHPAD>draft</REASONING_SCRATCHPAD>',
  }, { session_id: 's-cot', run_id: 'r-hidden' }));

  const hiddenRunItems = projector.getRunActivities('r-hidden');
  assert.equal(hiddenRunItems.some(a => a.type === 'reasoning'), false, 'Zero reasoning cards fabricated when no visible summary exists');
  const dump = JSON.stringify(hiddenRunItems);
  for (const secretCot of [
    'SECRET_DEEPSEEK_COT_LINE_1',
    'OPENROUTER_RAW_COT',
    'gAAAAABnEncryptedOpenAICoTBlob',
    'enc_blob_999',
    'RAW_PROVIDER_REASONING_ECHO_STRING',
    'ANTHROPIC_HIDDEN_THINKING',
    'HIDDEN_BLOCK_COT',
    'RAW_SCRATCHPAD_DELTA',
    'SECRET_SCRATCHPAD',
    'CHILD_SUBAGENT_HIDDEN_COT',
    'hidden internal monologue',
  ]) {
    assert.equal(dump.includes(secretCot), false, `Hidden CoT leaked: ${secretCot}`);
  }

  // 2. Real visible `reasoning.summary` blocks (`summary_text`) DO render cleanly!
  projector.consume(makeUiEvent('turn.started', {
    reasoning: {
      id: 'rs-vis-1',
      status: 'in_progress',
      summary: [
        { type: 'thinking', text: 'NEVER_RENDER_THIS_BLOCK' },
        { type: 'summary_text', text: '对比本地与 VM 执行环境租约' },
        { type: 'summary_text', text: '验证 Cua Driver 屏幕录制权限状态' },
      ],
    },
    started_at: 1732620200000,
  }, { session_id: 's-cot', run_id: 'r-visible' }));

  const visItems = projector.getRunActivities('r-visible');
  assert.equal(visItems.length, 1);
  assert.equal(visItems[0].type, 'reasoning');
  assert.equal(visItems[0].summary, '对比本地与 VM 执行环境租约\n\n验证 Cua Driver 屏幕录制权限状态');
  assert.equal(visItems[0].summary.includes('NEVER_RENDER_THIS_BLOCK'), false);

  // 3. UI02 `extractVisibleSummaryText` & `activity-panel.js` reject summary-less reasoning cards
  assert.equal(
    extractVisibleSummaryText({
      type: 'reasoning',
      reasoning_content: 'HIDDEN_COT',
      summary: [{ type: 'thinking', text: 'HIDDEN' }, { type: 'summary_text', text: '真实可见摘要段落' }],
    }),
    '真实可见摘要段落',
  );
  assert.equal(
    extractVisibleReasoningSummary({ reasoning: { status: 'in_progress', summary: [] } })?.summary,
    undefined,
  );

  const env = createDomAndClock();
  const panel = createActivityPanel({
    root: env.root,
    ui: { activityRenderer: { renderActivityGroup, resolveIcon } },
  });
  const bub = env.doc.createElement('div');
  env.thread.append(bub);
  panel.syncSession({
    thread: env.thread,
    session: {
      session_id: 's-cot',
      origin_session_id: 's-cot',
      run_id: 'r-empty-reason',
      activitiesForMessage: () => [
        { session_id: 's-cot', run_id: 'r-empty-reason', activity_id: 'r0', type: 'reasoning', status: 'running' },
      ],
      activitiesForRun: () => [],
    },
    projected: [{ role: 'assistant', session_id: 's-cot', run_id: 'r-empty-reason', presentation_key: 'm-cot', content: '答案正文' }],
    nodes: [bub],
  });
  assert.equal(bub.querySelectorAll('[data-activity-card="true"]').length, 0, 'Summary-less reasoning card never mounted in chat panel');
  panel.dispose();
});

test('V17-W04 Terminal States, History Restore & Pending->Bubble Reparent: zero residual spinners and frozen real elapsed time (no fake timers)', () => {
  // 1. Untimed running tool NEVER fabricates `<1s` / `0s` duration while running or after completion!
  const envUntimed = createDomAndClock();
  const untimedCard = renderActivity(
    { activity_id: 'tool-notime', type: 'tool', title: '无时间戳工具', status: 'running' },
    envUntimed.container || envUntimed.thread,
    { now: envUntimed.now },
  );
  assert.equal(envUntimed.intervals.size, 0, 'Untimed tool starts zero timers');
  assert.equal(untimedCard.element.querySelector('.act-elapsed').textContent, '', 'No fake <1s duration while running without started_at');
  untimedCard.update({ activity_id: 'tool-notime', type: 'tool', title: '无时间戳工具', status: 'completed' });
  assert.equal(untimedCard.element.querySelector('.act-elapsed').textContent, '', 'No fake duration after completion without timestamps');
  assert.equal(untimedCard.element.outerHTML.includes('act-spinner'), false);
  untimedCard.destroy();

  // 2. All 4 terminal states (`completed`, `failed`, `cancelled`, `unknown`) immediately clear spinners, stop intervals, and freeze elapsed time across +60s clock advances
  for (const terminal of ['completed', 'failed', 'cancelled', 'unknown']) {
    const env = createDomAndClock({ lang: 'en', initialNow: 1_732_620_010_000 });
    const session = new ChatSession(`s-${terminal}`);
    const panel = createActivityPanel({
      root: env.root,
      ui: {
        activityRenderer: {
          resolveIcon,
          renderActivityGroup: (acts, container, opts) => renderActivityGroup(acts, container, { ...opts, now: env.now }),
        },
      },
    });

    // Start run with reasoning summary BEFORE assistant bubble exists (`run-pending` host)
    session.observeUiEvent(makeUiEvent('turn.started', {
      reasoning_summary: 'Checking environment lease...',
      started_at: 1_732_620_007_000, // 3s ago
    }, { session_id: `s-${terminal}`, run_id: `r-${terminal}`, seq: 1 }));

    panel.syncSession({ thread: env.thread, session, projected: [], nodes: [] });
    const pendingHost = env.thread.querySelector('[data-chat-run-activity]');
    assert.ok(pendingHost, 'Pending run activity host mounted');
    const reasoningCardBefore = pendingHost.querySelector('[data-activity-card="true"]');
    reasoningCardBefore.querySelector('.act-trigger').click();
    assert.equal(reasoningCardBefore.getAttribute('data-state'), 'open');
    assert.equal(env.intervals.size, 1);
    assert.equal(reasoningCardBefore.querySelector('.act-elapsed').textContent, '3s');

    // Advance 2s -> 5s, then assistant bubble appears (`reparent` from `run:` -> `msg:`!)
    env.advanceMs(2000);
    assert.equal(reasoningCardBefore.querySelector('.act-elapsed').textContent, '5s');

    session.apply({
      name: 'tool.status',
      payload: {
        session_id: `s-${terminal}`,
        run_id: `r-${terminal}`,
        seq: 2,
        tool: 'computer_use',
        call_id: 'c-gui',
        status: 'running',
        started_at: 1_732_620_011_000, // 1s ago at now=12_000
      },
    });
    const bub = env.doc.createElement('div');
    bub.className = 'bub';
    env.thread.append(bub);
    const projected = [{
      role: 'assistant',
      session_id: `s-${terminal}`,
      run_id: `r-${terminal}`,
      presentation_key: `r-${terminal}:assistant`,
      content: '',
    }];
    panel.syncSession({ thread: env.thread, session, projected, nodes: [bub] });

    // Pending host was adopted into `bub` preserving exact card DOM node & open state!
    assert.equal(env.thread.querySelectorAll('[data-chat-run-activity]').length, 0);
    const cardsMid = bub.querySelectorAll('[data-activity-card="true"]');
    assert.equal(cardsMid[0], reasoningCardBefore, 'Pending-run card DOM node reparented seamlessly into assistant bubble');
    assert.equal(cardsMid[0].getAttribute('data-state'), 'open');
    assert.equal(env.intervals.size, 2, 'Both running cards with started_at tick live');

    // Settle run to `terminal` WITHOUT explicit finished_at on tool -> freezes at observed transition time!
    env.advanceMs(3000); // now = 15_000 (reasoning = 8s, tool = 4s)
    if (terminal === 'completed') {
      session.apply({ name: 'run.completed', payload: { session_id: `s-${terminal}`, run_id: `r-${terminal}`, seq: 3 } });
    } else if (terminal === 'failed') {
      session.apply({ name: 'run.failed', payload: { session_id: `s-${terminal}`, run_id: `r-${terminal}`, seq: 3, error: 'Driver disconnected' } });
    } else if (terminal === 'cancelled') {
      session.apply({ name: 'run.cancelled', payload: { session_id: `s-${terminal}`, run_id: `r-${terminal}`, seq: 3 } });
    } else {
      session.activityProjector.consume({ name: 'done', payload: { session_id: `s-${terminal}`, run_id: `r-${terminal}`, seq: 3 } });
    }

    // Late delta after strict terminal MUST be ignored!
    if (terminal !== 'unknown') {
      assert.equal(
        session.activityProjector.consume(makeUiEvent('tool.status', {
          tool: 'ghost_tool',
          call_id: 'ghost-1',
          status: 'running',
        }, { session_id: `s-${terminal}`, run_id: `r-${terminal}`, seq: 99 })),
        false,
        `Late tool frame after ${terminal} blocked`,
      );
    }

    panel.syncSession({ thread: env.thread, session, projected, nodes: [bub] });

    assert.equal(env.intervals.size, 0, `All intervals cleared immediately on ${terminal}`);
    assert.equal(bub.outerHTML.includes('act-spinner'), false, `Zero spinners remain on ${terminal}`);
    assert.equal(bub.querySelectorAll('.act-shimmer').length, 0, `Zero shimmer remains on ${terminal}`);

    const frozenReasonElapsed = cardsMid[0].querySelector('.act-elapsed').textContent;
    const frozenToolElapsed = cardsMid[1].querySelector('.act-elapsed').textContent;
    assert.equal(frozenReasonElapsed, '8s');
    assert.equal(frozenToolElapsed, '4s');

    // Advance wall clock by +60 seconds -> frozen durations MUST NOT move!
    env.advanceMs(60_000);
    panel.syncSession({ thread: env.thread, session, projected, nodes: [bub] });
    assert.equal(cardsMid[0].querySelector('.act-elapsed').textContent, '8s', `Elapsed stayed frozen at 8s on ${terminal}`);
    assert.equal(cardsMid[1].querySelector('.act-elapsed').textContent, '4s', `Elapsed stayed frozen at 4s on ${terminal}`);

    panel.dispose();
  }

  // 3. Cold History Restore: preserves cancelled/unknown/waiting_user tool statuses, restores waiting_for_approval, never starts timers or fabricates elapsed from lone started_at
  const envCold = createDomAndClock({ lang: 'en', initialNow: 1_732_630_000_000 });
  const coldSession = new ChatSession('s-hist');
  coldSession.restore(
    {
      session_id: 's-hist',
      data: [
        {
          id: 901,
          session_id: 's-hist',
          role: 'assistant',
          run_id: 'r-hist-1',
          content: 'Partial run history.',
          reasoning_content: 'HIDDEN_HISTORICAL_COT_DO_NOT_EXPOSE',
          display_metadata: {
            mimi_reasoning_summary_v1: 'Visible persisted reasoning summary',
          },
          tool_calls: [
            { id: 'tc-done', started_at: 1_732_620_000_000, function: { name: 'search_sources', arguments: '{"query":"Mimi"}' } },
            { id: 'tc-cancelled', started_at: 1_732_620_000_000, function: { name: 'computer_use', arguments: '{"action":"click"}' } },
            { id: 'tc-unknown', function: { name: 'mcp__wecom__send', arguments: '{}' } },
            { id: 'tc-orphan-start', started_at: 1_732_620_000_000, function: { name: 'read_source', arguments: '{}' } },
          ],
        },
        {
          id: 902,
          session_id: 's-hist',
          role: 'tool',
          tool_call_id: 'tc-done',
          finished_at: 1_732_620_002_500,
          content: '{"status":"ok"}',
        },
        {
          id: 903,
          session_id: 's-hist',
          role: 'tool',
          tool_call_id: 'tc-cancelled',
          content: '{"status":"cancelled","reason":"user_stopped"}',
        },
        {
          id: 904,
          session_id: 's-hist',
          role: 'tool',
          tool_call_id: 'tc-unknown',
          content: '{"status":"unknown"}',
        },
      ],
    },
    {
      run_id: 'r-hist-approval',
      session_id: 's-hist',
      status: 'waiting_for_approval',
      approval: {
        request_id: 'req-cold-1',
        summary: 'Confirm destructive shell command',
      },
    },
  );

  const hist1 = coldSession.activitiesForRun('r-hist-1');
  assert.equal(JSON.stringify(hist1).includes('HIDDEN_HISTORICAL_COT_DO_NOT_EXPOSE'), false);
  assert.equal(hist1.find(a => a.type === 'reasoning').summary, 'Visible persisted reasoning summary');
  assert.equal(hist1.find(a => a.activity_id === 'tool:tc-done').status, 'completed');
  assert.equal(hist1.find(a => a.activity_id === 'tool:tc-cancelled').status, 'cancelled', 'Cancelled tool result preserved on restore');
  assert.equal(hist1.find(a => a.activity_id === 'tool:tc-unknown').status, 'unknown', 'Unknown tool result preserved on restore');
  assert.equal(hist1.find(a => a.activity_id === 'tool:tc-orphan-start').status, 'unknown');

  const histApproval = coldSession.activitiesForRun('r-hist-approval');
  assert.equal(histApproval.length, 1);
  assert.equal(histApproval[0].type, 'auth_wait');
  assert.equal(histApproval[0].status, 'waiting_user');

  // Mount restored items into both UI02 `renderActivityGroup` and `renderFallbackActivityGroup`:
  // ZERO intervals, ZERO spinners, real `(started_at, finished_at)` shows `2s`, lone `started_at` shows `''` (never `now - started_at`!)
  const ui02Group = renderActivityGroup([...hist1, ...histApproval], envCold.thread, { locale: 'en', now: envCold.now });
  assert.equal(envCold.intervals.size, 0, 'Cold history restore starts zero timers');
  assert.equal(ui02Group.element.outerHTML.includes('act-spinner'), false, 'Cold history restore renders zero spinners');
  const coldCards = ui02Group.element.querySelectorAll('[data-activity-card="true"]');
  const doneCard = coldCards.find(c => c.getAttribute('data-activity-id') === 'tool:tc-done');
  const orphanStartCard = coldCards.find(c => c.getAttribute('data-activity-id') === 'tool:tc-orphan-start');
  assert.equal(doneCard.querySelector('.act-elapsed').textContent, '2s');
  assert.equal(orphanStartCard.querySelector('.act-elapsed').textContent, '', 'Lone started_at without finished_at never fabricates huge elapsed duration');

  const fallbackHost = envCold.doc.createElement('div');
  const fbGroup = renderFallbackActivityGroup([...hist1, {
    session_id: 's-hist',
    run_id: 'r-hist-1',
    activity_id: 'subagent:s1',
    type: 'external_agent',
    title: 'Subagent',
    status: 'completed',
    duration_ms: 3400,
  }], fallbackHost, { locale: 'en' });
  assert.equal(fallbackHost.querySelectorAll('[data-activity-spinner]').length, 0, 'Fallback group renders zero spinners for restored items');
  const subItemEl = fallbackHost.querySelector('[data-activity-id="subagent:s1"]');
  const subDur = subItemEl?.querySelector('[data-activity-duration]');
  assert.equal(subDur.textContent, '3.4s', 'Fallback group renders real duration_ms');

  ui02Group.destroy();
  fbGroup.destroy();
});
