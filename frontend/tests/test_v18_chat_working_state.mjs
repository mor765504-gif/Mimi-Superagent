import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  renderActivityGroup,
  renderChatWorkingRow,
  CHAT_WORKING_MOTION,
} from '../web/shared/activity/index.js';
import {
  resetSiteFaviconClientCache,
} from '../web/shared/icons/site-favicon-client.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ACT_CSS_PATH = path.resolve(__dirname, '../web/shared/activity/activity.css');

function createMockDom({ reducedMotion = false, lang = 'zh-CN', theme = 'light', imageDecodeSucceeds = true } = {}) {
  class MockClassList {
    constructor(el) { this.el = el; this.set = new Set(); }
    add(...cls) { for (const c of cls) if (c) this.set.add(c); this.el.className = [...this.set].join(' '); }
    remove(...cls) { for (const c of cls) this.set.delete(c); this.el.className = [...this.set].join(' '); }
    contains(c) { return this.set.has(c); }
    syncFromString(str) { this.set = new Set(String(str || '').split(/\s+/).filter(Boolean)); }
  }

  class MockElement {
    constructor(tag, doc) {
      this.tagName = String(tag).toUpperCase();
      this.ownerDocument = doc;
      this.children = [];
      this.parentElement = null;
      this.attrs = new Map();
      this.dataset = {};
      this.style = {};
      this.listeners = new Map();
      this.hidden = false;
      this._textContent = '';
      this._innerHTML = '';
      this._className = '';
      this.classList = new MockClassList(this);
    }
    get className() { return this._className; }
    set className(v) { this._className = String(v || ''); this.classList.syncFromString(this._className); }
    get textContent() {
      if (this.children.length === 0) return this._textContent;
      return this.children.map(c => c.textContent).join('');
    }
    set textContent(v) { this.children = []; this._textContent = String(v ?? ''); this._innerHTML = ''; }
    get innerHTML() { return this._innerHTML; }
    set innerHTML(v) { this.children = []; this._textContent = ''; this._innerHTML = String(v ?? ''); }
    get firstChild() { return this.children[0] || null; }
    get isConnected() { return this.parentElement !== null; }
    setAttribute(k, v) {
      this.attrs.set(k, String(v));
      if (k.startsWith('data-')) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        this.dataset[camel] = String(v);
      }
    }
    getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
    removeAttribute(k) { this.attrs.delete(k); }
    append(...nodes) {
      for (const n of nodes) {
        if (!n) continue;
        if (n.parentElement) n.remove();
        n.parentElement = this;
        this.children.push(n);
      }
    }
    remove() {
      if (!this.parentElement) return;
      const idx = this.parentElement.children.indexOf(this);
      if (idx >= 0) this.parentElement.children.splice(idx, 1);
      this.parentElement = null;
    }
    addEventListener(ev, fn) {
      if (!this.listeners.has(ev)) this.listeners.set(ev, new Set());
      this.listeners.get(ev).add(fn);
    }
    removeEventListener(ev, fn) { this.listeners.get(ev)?.delete(fn); }
    click() {
      for (const fn of this.listeners.get('click') || []) fn({ target: this, preventDefault() {} });
    }
    querySelectorAll(sel) {
      const out = [];
      const matches = node => {
        if (sel.startsWith('.')) return node.classList.contains(sel.slice(1));
        if (sel === 'img') return node.tagName === 'IMG';
        if (sel === 'a') return node.tagName === 'A';
        if (sel === 'li') return node.tagName === 'LI';
        const attrMatch = sel.match(/^\[([^=\]]+)(?:="([^"]*)")?\]$/);
        if (attrMatch) {
          const val = node.getAttribute(attrMatch[1]);
          return attrMatch[2] === undefined ? val !== null : val === attrMatch[2];
        }
        return false;
      };
      const walk = node => {
        for (const c of node.children) {
          if (matches(c)) out.push(c);
          walk(c);
        }
      };
      walk(this);
      return out;
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  }

  let nowMs = 0;
  let nextTimerId = 1;
  const timers = new Map();

  const view = {
    performance: { now: () => nowMs },
    matchMedia: q => ({ matches: q.includes('reduce') ? reducedMotion : theme === 'dark' }),
    setTimeout: (fn, ms) => {
      const id = nextTimerId++;
      timers.set(id, { id, fn, at: nowMs + Math.max(0, Number(ms) || 0) });
      return id;
    },
    clearTimeout: id => { timers.delete(id); },
    Image: class MockImage {
      set src(val) {
        this._src = val;
        queueMicrotask(() => {
          const ok = typeof imageDecodeSucceeds === 'function' ? imageDecodeSucceeds(val) : Boolean(imageDecodeSucceeds);
          if (ok) this.onload?.();
          else this.onerror?.();
        });
      }
      decode() {
        const ok = typeof imageDecodeSucceeds === 'function' ? imageDecodeSucceeds(this._src) : Boolean(imageDecodeSucceeds);
        return ok ? Promise.resolve() : Promise.reject(new Error('decode_failed'));
      }
    },
  };

  const doc = {
    defaultView: view,
    documentElement: { lang, dataset: { theme } },
    createElement(tag) { return new MockElement(tag, doc); },
  };

  const advance = ms => {
    const target = nowMs + ms;
    while (true) {
      const due = [...timers.values()].filter(t => t.at <= target).sort((a, b) => a.at - b.at || a.id - b.id);
      if (!due.length) break;
      const next = due[0];
      timers.delete(next.id);
      nowMs = next.at;
      next.fn();
    }
    nowMs = target;
  };

  const root = doc.createElement('div');
  return { doc, view, root, advance, getNow: () => nowMs, pendingTimers: () => timers.size };
}

test('CSS tokens match approved chat working state spec (13/20, 3px dots, 1.55s/90ms, 16px/-4px, 90/110ms <=2px)', () => {
  const css = fs.readFileSync(ACT_CSS_PATH, 'utf8');
  assert.match(css, /\.cwr-root[\s\S]*font-size:\s*13px;[\s\S]*line-height:\s*20px;/);
  assert.match(css, /\.cwr-dots[\s\S]*gap:\s*3px;/);
  assert.match(css, /\.cwr-dot[\s\S]*width:\s*3px;[\s\S]*height:\s*3px;[\s\S]*animation:\s*cwr-breathe\s+1\.55s/);
  assert.match(css, /\.cwr-dot\[data-dot-index="1"\][\s\S]*animation-delay:\s*90ms;/);
  assert.match(css, /@keyframes\s+cwr-breathe[\s\S]*opacity:\s*0\.35;[\s\S]*opacity:\s*0\.85;/);
  // Zero transform/scale in breathing keyframes
  const breatheBlock = css.match(/@keyframes\s+cwr-breathe\s*\{[\s\S]*?\n\}/)?.[0] || '';
  assert.ok(breatheBlock.length > 0);
  assert.doesNotMatch(breatheBlock, /transform|scale|translate/);
  assert.match(css, /\.cwr-fav-slot[\s\S]*width:\s*16px;[\s\S]*height:\s*16px;/);
  assert.match(css, /\.cwr-fav-slot:not\(:first-child\)[\s\S]*margin-left:\s*-4px;/);
  assert.match(css, /cwr-fade\s+90ms/);
  assert.match(css, /cwr-swap\s+110ms/);
  assert.match(css, /translateY\(2px\)/);
  assert.match(css, /prefers-reduced-motion:\s*reduce[\s\S]*\.cwr-dot/);
  assert.match(css, /\[data-chat-toolbar\]:not\(\[data-diagnostics-visible="true"\]\)/);
});

test('180ms anti-flash: instant turn completing < 180ms never flashes working row', () => {
  const { doc, view, root, advance } = createMockDom();
  const handle = renderActivityGroup(
    [{ activity_id: 'a1', type: 'generic', status: 'running', title: 'Processing' }],
    root,
    {
      presentation: 'chat_working_row',
      document: doc,
      sessionStatus: 'running',
      setTimeoutFn: view.setTimeout,
      clearTimeoutFn: view.clearTimeout,
      nowFn: view.performance.now,
    },
  );

  // At t=0 and t=120ms, still hidden (no flash)
  assert.equal(handle.element.hidden, true);
  assert.equal(handle.getState().visible, false);
  advance(120);
  assert.equal(handle.element.hidden, true);

  // Completes at t=120ms before 180ms threshold
  handle.update(
    [{ activity_id: 'a1', type: 'generic', status: 'completed', title: 'Done' }],
    { sessionStatus: 'completed', hasVisibleBody: true },
  );
  advance(200);
  assert.equal(handle.element.hidden, true);
  assert.equal(handle.getState().visible, false);
  handle.destroy();
});

test('>=180ms shows single breathing row, distinguishes thinking/reading, 4 parallel domains (3 + "+1") with 1 icon decode failure', async () => {
  resetSiteFaviconClientCache();
  const calls = [];
  const validPng = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==';
  const brokenPng = '/cache/site-icons/' + 'b'.repeat(64) + '.png';

  const { doc, view, root, advance } = createMockDom({
    imageDecodeSucceeds: src => src !== brokenPng,
  });

  const fetchFn = async (url, init) => {
    calls.push({ url, init });
    const body = JSON.parse(init.body);
    const items = body.items.map(it => {
      const host = new URL(it.source_url).hostname;
      if (host === 'broken.example.org') {
        return { source_url: it.source_url, favicon_host: host, cached_favicon_url: brokenPng };
      }
      return { source_url: it.source_url, favicon_host: host, cached_favicon_url: validPng };
    });
    return { ok: true, json: async () => ({ items }) };
  };

  const handle = renderChatWorkingRow(
    [{ activity_id: 'r1', type: 'reasoning', status: 'running', title: 'Reasoning', private_reasoning: 'SECRET_CHAIN' }],
    root,
    {
      document: doc,
      sessionStatus: 'running',
      sessionId: 'sess-1',
      fetchFn,
      setTimeoutFn: view.setTimeout,
      clearTimeoutFn: view.clearTimeout,
      nowFn: view.performance.now,
    },
  );

  // Advance past 180ms -> visible with "正在思考" and NEVER exposes private reasoning
  advance(185);
  assert.equal(handle.element.hidden, false);
  assert.equal(handle.getState().label, '正在思考');
  assert.ok(!handle.element.textContent.includes('SECRET_CHAIN'));

  // Rapid burst of 4 parallel distinct domains (coalesced within 80ms)
  const sources = [
    { url: 'https://github.com/org/repo', title: 'Repo' },
    { url: 'https://docs.python.org/3/library/asyncio.html', title: 'Asyncio' },
    { url: 'https://broken.example.org/spec', title: 'Broken Icon Site' },
    { url: 'https://developer.mozilla.org/en-US/docs/Web', title: 'MDN Web' },
    { url: 'https://github.com/org/repo/issues/1', title: 'Issue 1' }, // duplicate domain, distinct link!
  ];
  handle.update(
    [
      { activity_id: 'r1', type: 'reasoning', status: 'completed', summary: 'Public summary line' },
      { activity_id: 's1', type: 'source_read', status: 'running', sources },
    ],
    { sessionStatus: 'running', hasVisibleBody: true }, // Answer already streaming while tools still running!
  );

  // Within 80ms coalesce window, update is batched; allow async favicon fetch + decode microtasks to settle
  advance(85);
  for (let i = 0; i < 10; i += 1) await Promise.resolve();

  // Still visible even though answer body already started streaming
  assert.equal(handle.element.hidden, false);
  assert.equal(handle.getState().label, '正在读 GitHub');
  // 4 unique domains -> max 3 icons + "+1" overflow
  assert.equal(handle.getState().visibleIconCount, 3);
  assert.equal(handle.getState().overflowCount, 1);
  assert.deepEqual(handle.getState().resourceKeys, [
    'host:github.com',
    'host:docs.python.org',
    'host:broken.example.org',
    'host:developer.mozilla.org',
  ]);
  // Only same-origin protected backend endpoint was called (zero third-party frontend URLs, credentials: same-origin)
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/features/site_icons/resolve');
  assert.equal(calls[0].init.credentials, 'same-origin');

  // Verify broken.example.org stayed on fixed placeholder (decode failed), while github.com & docs.python.org got bitmaps
  const slots = handle.element.querySelectorAll('.cwr-fav-slot');
  assert.equal(slots.length, 3);
  assert.equal(slots[0].getAttribute('data-icon-source'), 'cached_favicon');
  assert.equal(slots[1].getAttribute('data-icon-source'), 'cached_favicon');
  assert.equal(slots[2].getAttribute('data-icon-source'), 'placeholder');
  assert.equal(slots[2].getAttribute('data-cwr-decode-failed'), 'true');

  // Expand drawer -> ALL 5 links preserved (including both github.com links) + public summary visible
  const expandBtn = handle.element.querySelector('.cwr-expand-btn');
  expandBtn.click();
  const links = handle.element.querySelectorAll('.cwr-source-link');
  assert.equal(links.length, 5);
  assert.equal(handle.element.querySelector('.cwr-public-summary').textContent, 'Public summary line');

  // All work finishes -> breathing dots hide, sources remain accessible
  handle.update(
    [
      { activity_id: 'r1', type: 'reasoning', status: 'completed', summary: 'Public summary line' },
      { activity_id: 's1', type: 'source_read', status: 'completed', sources },
    ],
    { sessionStatus: 'completed', hasVisibleBody: true },
  );
  advance(95);
  assert.equal(handle.element.querySelector('.cwr-dots').hidden, true);
  assert.equal(handle.element.querySelectorAll('.cwr-source-link').length, 5);
  handle.destroy();
});

test('Thinking switches to a tool call and collapses within 100ms after completion', () => {
  const { doc, view, root, advance } = createMockDom();
  const handle = renderChatWorkingRow(
    [{ activity_id: 'r1', type: 'reasoning', status: 'running' }],
    root,
    {
      document: doc,
      sessionStatus: 'running',
      setTimeoutFn: view.setTimeout,
      clearTimeoutFn: view.clearTimeout,
      nowFn: view.performance.now,
    },
  );
  advance(200);
  const dots = handle.element.querySelector('.cwr-dots');
  assert.equal(handle.getState().label, '正在思考');
  assert.equal(dots.hidden, false);

  const tool = { activity_id: 't1', type: 'tool', tool_name: 'Calendar', status: 'running' };
  handle.update([
    { activity_id: 'r1', type: 'reasoning', status: 'completed' },
    tool,
  ], { sessionStatus: 'running', hasVisibleBody: true });
  advance(80);
  assert.equal(handle.element.hidden, false);
  assert.equal(handle.getState().label, '正在调用 Calendar');
  assert.equal(dots.hidden, false);

  handle.update(
    [{ ...tool, status: 'completed' }],
    { sessionStatus: 'completed', hasVisibleBody: true },
  );
  advance(85); // coalesce
  assert.equal(handle.element.getAttribute('data-state'), 'collapsing');
  assert.equal(dots.hidden, true);
  advance(100); // collapse <= 100ms
  assert.equal(handle.element.hidden, true);
  assert.equal(handle.getState().visible, false);
  handle.destroy();
});

test('Stop lifecycle waits for real cancel receipt ("正在停止" -> "已停止") and reduced-motion honors preference', () => {
  const { doc, view, root, advance } = createMockDom({ reducedMotion: true });
  const handle = renderChatWorkingRow(
    [{ activity_id: 't1', type: 'tool', tool_name: 'mcp_search', status: 'running' }],
    root,
    {
      document: doc,
      sessionStatus: 'running',
      setTimeoutFn: view.setTimeout,
      clearTimeoutFn: view.clearTimeout,
      nowFn: view.performance.now,
    },
  );
  advance(200);
  assert.equal(handle.getState().reducedMotion, true);
  assert.equal(handle.getState().label, '正在调用 mcp_search');

  // Stop clicked -> immediately transitions to "正在停止" without waiting for 80ms coalesce
  handle.update(
    [{ activity_id: 't1', type: 'tool', tool_name: 'mcp_search', status: 'running' }],
    { sessionStatus: 'stopping', hasVisibleBody: true },
  );
  assert.equal(handle.getState().state, 'stopping');
  assert.equal(handle.getState().label, '正在停止');

  // Real cancel receipt arrives -> transitions to "已停止", dots stopped, row cleanly settled
  handle.update(
    [{ activity_id: 't1', type: 'tool', tool_name: 'mcp_search', status: 'cancelled' }],
    { sessionStatus: 'stopped', hasVisibleBody: true },
  );
  assert.equal(handle.getState().state, 'stopped');
  assert.equal(handle.getState().label, '已停止');
  assert.equal(handle.element.querySelector('.cwr-dots').hidden, true);
  handle.destroy();
});
