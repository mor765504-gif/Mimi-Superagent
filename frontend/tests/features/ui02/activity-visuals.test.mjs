import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  ACTIVITY_STATUSES,
  MOTION_DEFAULTS,
  applyGenuiCardTransition,
  getStatusLabel,
  normalizeStatus,
  renderActivity,
  renderActivityGroup,
} from '../../../web/shared/activity/index.js';
import { sanitizeInlineSvg, sanitizeUrl } from '../../../web/shared/activity/sanitize.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ACTIVITY_DIR = path.resolve(__dirname, '../../../web/shared/activity');

// ---------- Lightweight Deterministic DOM & Timer Harness ----------
class FakeClassList {
  constructor(el) {
    this.el = el;
  }
  _set() {
    return new Set(String(this.el.className || '').split(/\s+/).filter(Boolean));
  }
  add(...names) {
    const s = this._set();
    for (const n of names) if (n) s.add(n);
    this.el.className = [...s].join(' ');
  }
  remove(...names) {
    const s = this._set();
    for (const n of names) s.delete(n);
    this.el.className = [...s].join(' ');
  }
  contains(name) {
    return this._set().has(name);
  }
}

class FakeStyle {
  constructor() {
    this._props = new Map();
  }
  setProperty(k, v) {
    this._props.set(k, String(v));
  }
  getPropertyValue(k) {
    return this._props.get(k) || '';
  }
}

class FakeElement {
  constructor(doc, tagName) {
    this.ownerDocument = doc;
    this.tagName = String(tagName || 'div').toUpperCase();
    this.nodeType = 1;
    this.className = '';
    this.classList = new FakeClassList(this);
    this.style = new FakeStyle();
    this.attrs = new Map();
    this.children = [];
    this.parentNode = null;
    this.listeners = new Map();
    this._textContent = '';
    this._innerHTML = '';
  }

  get id() {
    return this.getAttribute('id') || '';
  }
  set id(v) {
    this.setAttribute('id', v);
  }

  get textContent() {
    if (this.children.length === 0) return this._textContent;
    return this._textContent + this.children.map(c => c.textContent).join('');
  }
  set textContent(v) {
    this._textContent = String(v ?? '');
    this._innerHTML = '';
    for (const c of this.children) c.parentNode = null;
    this.children = [];
  }

  get innerHTML() {
    if (this._innerHTML) return this._innerHTML;
    return this.children.map(c => c.outerHTML).join('') || this._textContent;
  }
  set innerHTML(v) {
    this._innerHTML = String(v ?? '');
    this._textContent = '';
    for (const c of this.children) c.parentNode = null;
    this.children = [];
  }

  get outerHTML() {
    const tag = this.tagName.toLowerCase();
    const attrPairs = [];
    if (this.className) attrPairs.push(`class="${this.className}"`);
    for (const [k, v] of this.attrs) attrPairs.push(`${k}="${v}"`);
    const attrsStr = attrPairs.length ? ' ' + attrPairs.join(' ') : '';
    return `<${tag}${attrsStr}>${this.innerHTML}</${tag}>`;
  }

  setAttribute(k, v) {
    if (k === 'class') this.className = String(v);
    this.attrs.set(k, String(v));
  }
  getAttribute(k) {
    if (k === 'class') return this.className;
    return this.attrs.has(k) ? this.attrs.get(k) : null;
  }
  hasAttribute(k) {
    return this.attrs.has(k);
  }
  removeAttribute(k) {
    this.attrs.delete(k);
  }

  append(...nodes) {
    for (const node of nodes) {
      if (!node) continue;
      if (node.parentNode) node.remove();
      node.parentNode = this;
      this.children.push(node);
    }
  }

  insertBefore(newNode, refNode) {
    if (!newNode) return newNode;
    if (newNode.parentNode) newNode.remove();
    const idx = this.children.indexOf(refNode);
    newNode.parentNode = this;
    if (idx === -1) this.children.push(newNode);
    else this.children.splice(idx, 0, newNode);
    return newNode;
  }

  remove() {
    if (!this.parentNode) return;
    const idx = this.parentNode.children.indexOf(this);
    if (idx !== -1) this.parentNode.children.splice(idx, 1);
    this.parentNode = null;
  }

  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type).add(fn);
  }

  removeEventListener(type, fn) {
    this.listeners.get(type)?.delete(fn);
  }

  dispatchEvent(event) {
    const evt = typeof event === 'string' ? { type: event, target: this } : { target: this, ...event };
    const handlers = this.listeners.get(evt.type);
    if (!handlers) return true;
    for (const fn of [...handlers]) fn(evt);
    return true;
  }

  click() {
    this.dispatchEvent({ type: 'click', target: this, preventDefault() {} });
  }

  matches(selector) {
    const sel = selector.trim();
    if (sel.startsWith('.')) {
      const cls = sel.slice(1);
      return this.classList.contains(cls);
    }
    const attrMatch = sel.match(/^\[([^=\]]+)(?:="([^"]*)")?\]$/);
    if (attrMatch) {
      const [, attr, val] = attrMatch;
      if (val === undefined) return this.hasAttribute(attr);
      return this.getAttribute(attr) === val;
    }
    if (/^[a-z0-9-]+$/i.test(sel)) {
      return this.tagName === sel.toUpperCase();
    }
    // Tag + class e.g. a.act-source-pill
    const combo = sel.match(/^([a-z0-9-]+)\.([a-z0-9_-]+)$/i);
    if (combo) {
      return this.tagName === combo[1].toUpperCase() && this.classList.contains(combo[2]);
    }
    return false;
  }

  querySelectorAll(selector) {
    const results = [];
    const walk = node => {
      for (const child of node.children) {
        if (child.matches(selector)) results.push(child);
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

function createHarness({ lang = 'zh-CN', reducedMotion = false, initialNow = 1_700_000_000_000 } = {}) {
  let now = initialNow;
  let nextTimerId = 1;
  const intervals = new Map();
  const timeouts = new Map();

  const view = {
    matchMedia(query) {
      return {
        media: query,
        matches: query.includes('prefers-reduced-motion') ? reducedMotion : false,
        addEventListener() {},
        removeEventListener() {},
      };
    },
    setInterval(fn, ms) {
      const id = nextTimerId++;
      intervals.set(id, { fn, ms });
      return id;
    },
    clearInterval(id) {
      intervals.delete(id);
    },
    setTimeout(fn, ms) {
      const id = nextTimerId++;
      timeouts.set(id, { fn, ms });
      return id;
    },
    clearTimeout(id) {
      timeouts.delete(id);
    },
  };

  const doc = {
    documentElement: { lang },
    defaultView: view,
    createElement(tag) {
      return new FakeElement(doc, tag);
    },
  };

  const container = doc.createElement('div');

  return {
    doc,
    view,
    container,
    intervals,
    timeouts,
    now: () => now,
    advanceMs(ms) {
      now += ms;
      for (const entry of [...intervals.values()]) entry.fn();
    },
    flushTimeouts() {
      for (const [id, entry] of [...timeouts.entries()]) {
        timeouts.delete(id);
        entry.fn();
      }
    },
  };
}

function hasSpinnerMarkup(rootEl) {
  return rootEl.outerHTML.includes('act-spinner');
}

// ---------- Tests ----------

test('renderActivity: create, in-place update preserving expanded state & identity, click + Enter/Space toggle, and destroy cleanup', () => {
  const h = createHarness();
  const handle = renderActivity(
    {
      session_id: 's1',
      run_id: 'r1',
      activity_id: 'tool-1',
      type: 'tool',
      title: '读取课程表',
      tool_name: 'calendar.list',
      status: 'running',
      input: { range: 'week' },
    },
    h.container,
    { now: h.now }
  );

  assert.equal(h.container.children.length, 1);
  const originalEl = handle.element;
  assert.equal(originalEl.getAttribute('data-status'), 'running');
  assert.equal(handle.getState().expanded, false);

  const trigger = originalEl.querySelector('.act-trigger');
  const panel = originalEl.querySelector('.act-panel-wrap');
  assert.equal(trigger.getAttribute('aria-expanded'), 'false');
  assert.equal(trigger.getAttribute('aria-controls'), panel.getAttribute('id'));
  assert.equal(panel.getAttribute('data-state'), 'closed');

  // Toggle open via click
  trigger.click();
  assert.equal(handle.getState().expanded, true);
  assert.equal(trigger.getAttribute('aria-expanded'), 'true');
  assert.equal(panel.getAttribute('data-state'), 'open');

  // Update in place: DOM identity and expanded state MUST be preserved
  handle.update({
    session_id: 's1',
    run_id: 'r1',
    activity_id: 'tool-1',
    type: 'tool',
    title: '读取课程表',
    tool_name: 'calendar.list',
    status: 'completed',
    input: { range: 'week' },
    output: { count: 3 },
  });
  assert.equal(handle.element, originalEl);
  assert.equal(handle.getState().expanded, true);
  assert.equal(handle.getState().status, 'completed');
  assert.equal(hasSpinnerMarkup(originalEl), false);

  // Toggle via keyboard Enter & Space
  let prevented = 0;
  trigger.dispatchEvent({ type: 'keydown', key: 'Enter', preventDefault() { prevented++; } });
  assert.equal(handle.getState().expanded, false);
  assert.equal(prevented, 1);

  trigger.dispatchEvent({ type: 'keydown', key: ' ', preventDefault() { prevented++; } });
  assert.equal(handle.getState().expanded, true);
  assert.equal(prevented, 2);

  // Explicit setExpanded
  handle.setExpanded(false);
  assert.equal(handle.getState().expanded, false);

  // Destroy removes DOM node and clears timers
  handle.destroy();
  assert.equal(handle.getState().destroyed, true);
  assert.equal(h.container.children.length, 0);
  assert.equal(h.intervals.size, 0);
});

test('all 6 statuses render distinct readable labels (zh-CN & en) and spinners/shimmer/timers exist ONLY while running', () => {
  const expectedStatuses = ['running', 'completed', 'failed', 'waiting_user', 'cancelled', 'unknown'];
  assert.deepEqual([...ACTIVITY_STATUSES], expectedStatuses);

  const zhLabels = new Set();
  const enLabels = new Set();

  for (const status of expectedStatuses) {
    zhLabels.add(getStatusLabel(status, 'zh'));
    enLabels.add(getStatusLabel(status, 'en'));

    const h = createHarness({ lang: 'zh-CN' });
    const inst = renderActivity(
      {
        activity_id: `st-${status}`,
        type: 'mcp',
        title: 'WeCom MCP',
        status,
        started_at: h.now() - 2000,
      },
      h.container,
      { now: h.now }
    );

    const titleEl = inst.element.querySelector('.act-title');
    const pillEl = inst.element.querySelector('.act-status-pill');
    assert.equal(pillEl.getAttribute('data-status'), status);
    assert.equal(pillEl.querySelector('.act-status-label').textContent, getStatusLabel(status, 'zh'));

    if (status === 'running') {
      assert.equal(hasSpinnerMarkup(inst.element), true, 'running MUST render SVG spinner');
      assert.equal(titleEl.getAttribute('data-shimmer'), 'active', 'running MUST activate shimmer');
      assert.equal(titleEl.classList.contains('act-shimmer'), true);
      assert.equal(h.intervals.size, 1, 'running with started_at starts live timer');
    } else {
      assert.equal(hasSpinnerMarkup(inst.element), false, `${status} MUST NOT render SVG spinner`);
      assert.equal(titleEl.hasAttribute('data-shimmer'), false, `${status} MUST NOT shimmer`);
      assert.equal(titleEl.classList.contains('act-shimmer'), false);
      assert.equal(h.intervals.size, 0, `${status} MUST NOT create timer`);
    }

    inst.destroy();
    assert.equal(h.intervals.size, 0);
  }

  // All 6 labels are distinct and non-empty
  assert.equal(zhLabels.size, 6);
  assert.equal(enLabels.size, 6);

  // Unknown / invalid status NEVER coerced to completed
  assert.equal(normalizeStatus(undefined), 'unknown');
  assert.equal(normalizeStatus('weird_state'), 'unknown');
});

test('reasoning component: real elapsed timer starts on running and clears immediately on terminal/unknown/waiting_user/destroy', () => {
  const nonRunningTargets = ['completed', 'failed', 'cancelled', 'unknown', 'waiting_user'];

  for (const targetStatus of nonRunningTargets) {
    const h = createHarness({ lang: 'en', initialNow: 1_700_000_010_000 });
    const inst = renderActivity(
      {
        activity_id: `reason-${targetStatus}`,
        type: 'reasoning',
        status: 'running',
        started_at: 1_700_000_008_000, // 2s ago
        summary: 'Checking syllabus constraints...',
      },
      h.container,
      { locale: 'en', now: h.now }
    );

    assert.equal(h.intervals.size, 1);
    assert.equal(inst.getState().timerActive, true);
    assert.equal(hasSpinnerMarkup(inst.element), true);
    assert.equal(inst.element.querySelector('.act-elapsed').textContent, '2s');

    // Advance clock 3 seconds -> ticks to 5s
    h.advanceMs(3000);
    assert.equal(inst.element.querySelector('.act-elapsed').textContent, '5s');

    // Transition out of running -> timer, spinner, shimmer MUST stop immediately
    inst.update({
      activity_id: `reason-${targetStatus}`,
      type: 'reasoning',
      status: targetStatus,
      started_at: 1_700_000_008_000,
      finished_at: 1_700_000_013_000,
      summary: 'Checked syllabus constraints.',
    });

    assert.equal(h.intervals.size, 0, `interval leaked after transition to ${targetStatus}`);
    assert.equal(inst.getState().timerActive, false);
    assert.equal(hasSpinnerMarkup(inst.element), false);
    assert.equal(inst.element.querySelector('.act-title').classList.contains('act-shimmer'), false);
    assert.equal(inst.element.querySelector('.act-elapsed').textContent, '5s');

    inst.destroy();
  }

  // Destroy while still running also clears interval cleanly
  const h2 = createHarness({ lang: 'zh-CN' });
  const runningReason = renderActivity(
    { activity_id: 'r-destroy', type: 'reasoning', status: 'running' },
    h2.container,
    { now: h2.now }
  );
  assert.equal(h2.intervals.size, 1);
  runningReason.destroy();
  assert.equal(h2.intervals.size, 0);
  assert.equal(runningReason.getState().timerActive, false);

  // Never fabricates duration when created already terminal with no timestamps
  const h3 = createHarness({ lang: 'en' });
  const noTimeReason = renderActivity(
    { activity_id: 'r-notime', type: 'reasoning', status: 'completed', summary: 'Done.' },
    h3.container,
    { locale: 'en', now: h3.now }
  );
  assert.equal(h3.intervals.size, 0);
  assert.equal(noTimeReason.element.querySelector('.act-elapsed').textContent, '');
  noTimeReason.destroy();
});

test('chain of thought: renders steps with status markers, preserves step nodes on update, stops step spinners when finished', () => {
  const h = createHarness({ lang: 'zh-CN' });
  const inst = renderActivity(
    {
      activity_id: 'cot-1',
      type: 'chain_of_thought',
      title: '多步分析',
      status: 'running',
      steps: [
        { id: 's1', label: '检索课程通知', status: 'completed', description: '命中 2 条记录' },
        { id: 's2', label: '比对截止日期', status: 'running' },
      ],
    },
    h.container,
    { defaultOpen: true, now: h.now }
  );

  const stepsBefore = inst.element.querySelectorAll('.act-cot-step');
  assert.equal(stepsBefore.length, 2);
  const firstStepNode = stepsBefore[0];
  assert.equal(stepsBefore[0].getAttribute('data-step-status'), 'completed');
  assert.equal(stepsBefore[1].getAttribute('data-step-status'), 'running');
  assert.equal(hasSpinnerMarkup(stepsBefore[1]), true);

  // Update step 2 to completed and add step 3
  inst.update({
    activity_id: 'cot-1',
    type: 'chain_of_thought',
    title: '多步分析',
    status: 'completed',
    steps: [
      { id: 's1', label: '检索课程通知', status: 'completed', description: '命中 2 条记录' },
      { id: 's2', label: '比对截止日期', status: 'completed' },
      { id: 's3', label: '生成日程建议', status: 'completed' },
    ],
  });

  const stepsAfter = inst.element.querySelectorAll('.act-cot-step');
  assert.equal(stepsAfter.length, 3);
  assert.equal(stepsAfter[0], firstStepNode, 'existing step DOM node preserved in-place');
  assert.equal(hasSpinnerMarkup(inst.element), false, 'no spinners remain once completed');
  inst.destroy();
});

test('sources component: staggered domain pills (--stagger-i), safe URL sanitization (rejects javascript:), expandable full list', () => {
  const h = createHarness({ lang: 'en' });
  const inst = renderActivity(
    {
      activity_id: 'src-1',
      type: 'search',
      title: 'Web Search',
      status: 'completed',
      sources: [
        { title: 'CUHK Portal', url: 'https://www.cuhk.edu.hk/english/index.html', snippet: 'Official portal' },
        { title: 'Malicious Link', url: 'javascript:alert(1)', domain: 'evil.example' },
        { title: 'Data HTML Attack', url: 'data:text/html,<script>alert(1)</script>', domain: 'bad.example' },
        { title: 'ArXiv Paper', url: 'https://arxiv.org/abs/2501.00001' },
      ],
    },
    h.container,
    { locale: 'en', now: h.now }
  );

  // Pills bar renders staggered indices
  const pills = inst.element.querySelectorAll('.act-source-pill');
  assert.equal(pills.length, 4);
  assert.equal(pills[0].style.getPropertyValue('--stagger-i'), '0');
  assert.equal(pills[1].style.getPropertyValue('--stagger-i'), '1');
  assert.equal(pills[2].style.getPropertyValue('--stagger-i'), '2');
  assert.equal(pills[3].style.getPropertyValue('--stagger-i'), '3');

  // Safe URLs are <a> with target=_blank and rel=noopener noreferrer
  assert.equal(pills[0].tagName, 'A');
  assert.equal(pills[0].getAttribute('href'), 'https://www.cuhk.edu.hk/english/index.html');
  assert.equal(pills[0].getAttribute('rel'), 'noopener noreferrer');

  // Unsafe URLs are downgraded to <span> with NO href
  assert.equal(pills[1].tagName, 'SPAN');
  assert.equal(pills[1].hasAttribute('href'), false);
  assert.equal(pills[2].tagName, 'SPAN');
  assert.equal(pills[2].hasAttribute('href'), false);

  // Full list inside collapsible panel has all 4 sources and zero javascript:/data: hrefs
  const links = inst.element.querySelectorAll('.act-source-link');
  assert.equal(links.length, 4);
  assert.equal(inst.element.outerHTML.includes('javascript:'), false);
  assert.equal(inst.element.outerHTML.includes('data:text/html'), false);

  // Direct sanitizer unit assertions
  assert.equal(sanitizeUrl('https://example.com/a?b=1'), 'https://example.com/a?b=1');
  assert.equal(sanitizeUrl('http://localhost:8080/x'), 'http://localhost:8080/x');
  assert.equal(sanitizeUrl('javascript:void(0)'), null);
  assert.equal(sanitizeUrl('vbscript:msgbox(1)'), null);
  assert.equal(sanitizeUrl('data:text/html;base64,PHNjcmlwdD4='), null);

  inst.destroy();
});

test('tool / mcp / skill & external_agent: resolveIcon integration, XSS-safe payload & SVG sanitization, action callback', () => {
  const h = createHarness({ lang: 'zh-CN' });
  const iconCalls = [];
  const actionsTriggered = [];

  const mockResolveIcon = (identity, opts) => {
    iconCalls.push({ identity, opts });
    if (identity.id === 'github') {
      return {
        id: 'github',
        inlineSvg: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/></svg>',
        source: 'brand_local',
        brandColorPreserved: true,
      };
    }
    if (identity.id === 'evil_mcp') {
      // Malicious SVG MUST be rejected by defensive sanitizer
      return {
        id: 'evil_mcp',
        inlineSvg: '<svg onload="alert(1)"><script>evil()</script></svg>',
        source: 'mcp_metadata',
      };
    }
    return {
      id: identity.id,
      src: '/web/assets/icons/brand/agent.svg',
      source: 'brand_local',
      brandColorPreserved: true,
    };
  };

  // 1. Safe brand icon + XSS payload in input/output/error
  const toolInst = renderActivity(
    {
      activity_id: 'mcp-1',
      type: 'mcp',
      provider: 'github',
      title: 'GitHub PR Check',
      status: 'waiting_user',
      input: { query: '<img src=x onerror=alert(1)>' },
      error: '<script>steal()</script>',
      action: { id: 'approve', label: '继续授权' },
    },
    h.container,
    {
      resolveIcon: mockResolveIcon,
      theme: 'dark',
      onAction: (act, action) => actionsTriggered.push({ id: act.activity_id, action: action.id }),
    }
  );

  assert.equal(iconCalls[0].identity.id, 'github');
  assert.equal(iconCalls[0].opts.theme, 'dark');
  const iconSlot = toolInst.element.querySelector('.act-icon');
  assert.equal(iconSlot.getAttribute('data-icon-source'), 'brand_local');
  assert.equal(iconSlot.getAttribute('data-brand-color'), 'true');
  assert.equal(toolInst.element.querySelector('.act-code').textContent.includes('<img src=x onerror=alert(1)>'), true);
  // Error text stored via textContent, NOT parsed as <script> element
  assert.equal(toolInst.element.querySelectorAll('script').length, 0);

  // Action callback fires
  toolInst.element.querySelector('.act-action-btn').click();
  assert.deepEqual(actionsTriggered, [{ id: 'mcp-1', action: 'approve' }]);
  toolInst.destroy();

  // 2. Malicious SVG rejected -> falls back safely to system_fallback
  assert.equal(sanitizeInlineSvg('<svg onload="alert(1)"></svg>'), null);
  assert.equal(sanitizeInlineSvg('<svg><script>x</script></svg>'), null);
  assert.equal(sanitizeInlineSvg('<svg><foreignObject></foreignObject></svg>'), null);

  const evilInst = renderActivity(
    { activity_id: 'mcp-evil', type: 'mcp', provider: 'evil_mcp', title: 'Untrusted MCP', status: 'completed' },
    h.container,
    { resolveIcon: mockResolveIcon }
  );
  assert.equal(evilInst.element.querySelector('.act-icon').getAttribute('data-icon-source'), 'system_fallback');
  assert.equal(evilInst.element.outerHTML.includes('onload='), false);
  evilInst.destroy();

  // 3. External Agent card with badge, dual-ring spinner while running, stops on completion
  const agentInst = renderActivity(
    {
      activity_id: 'ag-1',
      type: 'external_agent',
      agent_id: 'claude_code',
      agent_name: 'Claude Code',
      title: '重构单元测试',
      progress: '2/3 files',
      status: 'running',
      started_at: h.now() - 1000,
    },
    h.container,
    { resolveIcon: mockResolveIcon, now: h.now }
  );

  assert.equal(agentInst.element.getAttribute('data-activity-kind'), 'external_agent');
  assert.equal(agentInst.element.querySelector('.act-agent-badge').textContent, 'Claude Code');
  assert.equal(agentInst.element.querySelector('.act-icon-img').getAttribute('src'), '/web/assets/icons/brand/agent.svg');
  assert.equal(agentInst.element.outerHTML.includes('act-spinner-dual'), true);
  assert.equal(h.intervals.size, 1);

  agentInst.update({
    activity_id: 'ag-1',
    type: 'external_agent',
    agent_id: 'claude_code',
    agent_name: 'Claude Code',
    title: '重构单元测试',
    status: 'completed',
    output: 'All 12 tests passed',
  });
  assert.equal(hasSpinnerMarkup(agentInst.element), false);
  assert.equal(h.intervals.size, 0);
  agentInst.destroy();
});

test('renderActivityGroup: reconciles in-place preserving expanded state & identity, deduplicates, cleans up removed timers', () => {
  const h = createHarness({ lang: 'zh-CN' });
  const group = renderActivityGroup(
    [
      { session_id: 's1', run_id: 'r1', activity_id: 'a1', type: 'reasoning', status: 'running' },
      { session_id: 's1', run_id: 'r1', activity_id: 'a2', type: 'tool', title: 'Search', status: 'running' },
    ],
    h.container,
    { now: h.now }
  );

  assert.equal(group.getState().count, 2);
  assert.equal(group.getState().runningCount, 2);
  assert.equal(h.intervals.size, 1); // reasoning has live timer

  // Expand card a2 via click
  const cardA1Before = group.element.children[0];
  const cardA2Before = group.element.children[1];
  cardA2Before.querySelector('.act-trigger').click();
  assert.equal(cardA2Before.getAttribute('data-state'), 'open');

  // Update group: a1 completes, a2 updates in-place (plus duplicate a2 entry deduplicated), a3 added
  group.update([
    { session_id: 's1', run_id: 'r1', activity_id: 'a1', type: 'reasoning', status: 'completed' },
    { session_id: 's1', run_id: 'r1', activity_id: 'a2', type: 'tool', title: 'Search v2', status: 'completed' },
    { session_id: 's1', run_id: 'r1', activity_id: 'a2', type: 'tool', title: 'Search v3', status: 'completed' },
    { session_id: 's1', run_id: 'r1', activity_id: 'a3', type: 'reasoning', status: 'running' },
  ]);

  assert.equal(group.getState().count, 3);
  assert.equal(group.getState().runningCount, 1);
  assert.equal(group.element.children[0], cardA1Before);
  assert.equal(group.element.children[1], cardA2Before);
  assert.equal(cardA2Before.getAttribute('data-state'), 'open', 'expanded state preserved across group update');
  assert.equal(cardA2Before.querySelector('.act-title').textContent, 'Search v3');
  assert.equal(h.intervals.size, 1, 'a1 timer stopped, only a3 running timer active');

  // Removing a3 MUST destroy its timer immediately
  group.update([
    { session_id: 's1', run_id: 'r1', activity_id: 'a2', type: 'tool', title: 'Search v3', status: 'completed' },
  ]);
  assert.equal(group.getState().count, 1);
  assert.equal(h.intervals.size, 0, 'removed running activity timer destroyed immediately');

  // Group destroy removes element and cleans up all state
  group.destroy();
  assert.equal(group.getState().destroyed, true);
  assert.equal(h.container.children.length, 0);
  assert.equal(h.intervals.size, 0);
});

test('applyGenuiCardTransition: enter/update cleanup via event & fallback timeout, rapid re-trigger cancels prior timer, honors reduced motion', () => {
  const h = createHarness({ reducedMotion: false });
  const card = h.doc.createElement('div');
  card.className = 'gu-card';

  const cancelEnter = applyGenuiCardTransition(card, 'enter');
  assert.equal(card.classList.contains('act-genui-enter'), true);
  assert.equal(card.getAttribute('data-act-transition'), 'enter');
  assert.equal(h.timeouts.size, 1);

  // Rapid second transition cancels first cleanly (no stacked timers or leftover enter class)
  applyGenuiCardTransition(card, 'update');
  assert.equal(card.classList.contains('act-genui-enter'), false);
  assert.equal(card.classList.contains('act-genui-update'), true);
  assert.equal(card.getAttribute('data-act-transition'), 'update');
  assert.equal(h.timeouts.size, 1);

  // Animationend cleans up class & timer
  card.dispatchEvent({ type: 'animationend', target: card });
  assert.equal(card.classList.contains('act-genui-update'), false);
  assert.equal(card.hasAttribute('data-act-transition'), false);
  assert.equal(h.timeouts.size, 0);
  assert.equal(typeof cancelEnter, 'function');

  // Fallback timeout cleans up if animationend never fires
  applyGenuiCardTransition(card, 'exit');
  assert.equal(card.classList.contains('act-genui-exit'), true);
  assert.equal(h.timeouts.size, 1);
  h.flushTimeouts();
  assert.equal(card.classList.contains('act-genui-exit'), false);
  assert.equal(card.hasAttribute('data-act-transition'), false);
  assert.equal(h.timeouts.size, 0);

  // Under prefers-reduced-motion: reduce -> zero animation class, zero timers
  const hReduced = createHarness({ reducedMotion: true });
  const reducedCard = hReduced.doc.createElement('div');
  applyGenuiCardTransition(reducedCard, 'enter');
  assert.equal(reducedCard.classList.contains('act-genui-enter'), false);
  assert.equal(hReduced.timeouts.size, 0);
});

test('CSS & module hygiene: light/dark vars, reduced motion, timing bounds, zero React/fetch/SSE/ChatSession imports, pinned NOTICE.md', () => {
  const css = fs.readFileSync(path.join(ACTIVITY_DIR, 'activity.css'), 'utf8');
  const indexJs = fs.readFileSync(path.join(ACTIVITY_DIR, 'index.js'), 'utf8');
  const spinnersJs = fs.readFileSync(path.join(ACTIVITY_DIR, 'spinners.js'), 'utf8');
  const sanitizeJs = fs.readFileSync(path.join(ACTIVITY_DIR, 'sanitize.js'), 'utf8');
  const noticeMd = fs.readFileSync(path.join(ACTIVITY_DIR, 'NOTICE.md'), 'utf8');

  // Light & Dark CSS variables compatible with base.css
  assert.ok(css.includes(':root[data-theme="dark"]'), 'dark theme selector present');
  for (const token of ['--sheet', '--mist', '--ink', '--ink-2', '--ink-3', '--line', '--ok', '--busy', '--bad', '--cuhk-purple']) {
    assert.ok(css.includes(token), `CSS references base token ${token}`);
  }
  assert.ok(css.includes(':focus-visible'), 'keyboard focus ring defined');
  assert.ok(css.includes('@media (prefers-reduced-motion: reduce)'), 'prefers-reduced-motion media query defined');

  // Timing bounds check (JS constants & CSS variables)
  assert.ok(MOTION_DEFAULTS.clickMs >= 120 && MOTION_DEFAULTS.clickMs <= 180);
  assert.ok(MOTION_DEFAULTS.expandMs >= 180 && MOTION_DEFAULTS.expandMs <= 250);
  assert.ok(MOTION_DEFAULTS.fadeInMs >= 150 && MOTION_DEFAULTS.fadeInMs <= 200);
  assert.ok(MOTION_DEFAULTS.shimmerMs >= 1800 && MOTION_DEFAULTS.shimmerMs <= 2400);
  assert.ok(MOTION_DEFAULTS.spinnerMs >= 900 && MOTION_DEFAULTS.spinnerMs <= 1200);

  const readCssMs = name => {
    const m = css.match(new RegExp(`${name}:\\s*([0-9.]+)(ms|s)\\s*;`));
    assert.ok(m, `CSS variable ${name} defined`);
    return m[2] === 's' ? Number(m[1]) * 1000 : Number(m[1]);
  };
  assert.ok(readCssMs('--act-dur-click') >= 120 && readCssMs('--act-dur-click') <= 180);
  assert.ok(readCssMs('--act-dur-expand') >= 180 && readCssMs('--act-dur-expand') <= 250);
  assert.ok(readCssMs('--act-dur-fade') >= 150 && readCssMs('--act-dur-fade') <= 200);
  assert.ok(readCssMs('--act-dur-shimmer') >= 1800 && readCssMs('--act-dur-shimmer') <= 2400);
  assert.ok(readCssMs('--act-dur-spinner') >= 900 && readCssMs('--act-dur-spinner') <= 1200);
  assert.ok(readCssMs('--act-dur-spinner-dots') >= 900 && readCssMs('--act-dur-spinner-dots') <= 1200);
  assert.ok(readCssMs('--act-dur-spinner-resize') >= 900 && readCssMs('--act-dur-spinner-resize') <= 1200);

  // Pure presentation guarantee: zero React, ChatSession, fetch, or EventSource in module sources
  const combinedJs = `${indexJs}\n${spinnersJs}\n${sanitizeJs}`;
  const codeWithoutComments = combinedJs.replace(/\/\*[\s\S]*?\*\/|\/\/[^\n]*/g, '');
  assert.equal(/\bfrom\s+['"]react['"]|\bReact\b/.test(codeWithoutComments), false, 'zero React imports');
  assert.equal(/\bChatSession\b/.test(codeWithoutComments), false, 'zero ChatSession references');
  assert.equal(/\bfetch\s*\(/.test(codeWithoutComments), false, 'zero fetch() calls');
  assert.equal(/\bEventSource\b/.test(codeWithoutComments), false, 'zero SSE/EventSource references');

  // NOTICE.md pinned SHAs and licenses
  assert.ok(noticeMd.includes('ca8be600bfd01b3131f9bf6134b51602a71f4374'), 'vercel/ai-elements pinned SHA recorded');
  assert.ok(noticeMd.includes('Apache-2.0'), 'Apache-2.0 license recorded');
  assert.ok(noticeMd.includes('abfa05c49acf005b8b1e0ef8eb25a67a7057eb20'), 'n3r4zzurr0/svg-spinners pinned SHA recorded');
  assert.ok(noticeMd.includes('MIT'), 'MIT license recorded');
});
