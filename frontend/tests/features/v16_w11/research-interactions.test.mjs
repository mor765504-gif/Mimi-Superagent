import { describe, expect, test } from 'bun:test';

import {
  RESEARCH_EVENTS,
  bindResearchInteractions,
  openImageLightbox,
  renderInlineCite,
  renderSourcesPanel,
} from '../../../web/shared/genui/research/index.js';

// ---------- Lightweight Deterministic DOM Harness (Zero External Deps) ----------
function parseHtmlFragment(doc, html) {
  const root = doc.createElement('div');
  const stack = [root];
  const voidTags = new Set(['img', 'br', 'hr', 'input', 'meta', 'link', 'source']);
  const tagRe = /<!--[\s\S]*?-->|<\/([a-zA-Z][\w-]*)\s*>|<([a-zA-Z][\w-]*)((?:\s+[^<>]*?)?)\s*(\/?)>|([^<]+)/g;
  const decode = s => s
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&amp;/g, '&');

  let m;
  while ((m = tagRe.exec(html))) {
    if (m[1]) {
      const closeTag = m[1].toUpperCase();
      for (let i = stack.length - 1; i > 0; i -= 1) {
        if (stack[i].tagName === closeTag) {
          stack.length = i;
          break;
        }
      }
    } else if (m[2]) {
      const tag = m[2].toLowerCase();
      const attrStr = m[3] || '';
      const selfClose = m[4] === '/' || voidTags.has(tag);
      const el = doc.createElement(tag);
      const attrRe = /([a-zA-Z_:][\w:.-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;
      let am;
      while ((am = attrRe.exec(attrStr))) {
        const name = am[1];
        const val = am[2] ?? am[3] ?? am[4] ?? '';
        el.setAttribute(name, decode(val));
      }
      stack[stack.length - 1].append(el);
      if (!selfClose) stack.push(el);
    } else if (m[5]) {
      const text = decode(m[5]);
      if (text) stack[stack.length - 1]._textContent += text;
    }
  }
  return [...root.children];
}

function matchesSingleSelector(el, sel) {
  const s = sel.trim();
  if (!s) return false;
  // Support tag, .class, [attr], [attr="val"], :not(...)
  const notRe = /:not\(([^)]+)\)/g;
  let rest = s;
  let nm;
  while ((nm = notRe.exec(s))) {
    if (matchesSingleSelector(el, nm[1])) return false;
  }
  rest = rest.replace(notRe, '');

  const attrRe = /\[([^\]]+)\]/g;
  let am;
  while ((am = attrRe.exec(rest))) {
    const expr = am[1].trim();
    const eqIdx = expr.indexOf('=');
    if (eqIdx === -1) {
      if (!el.hasAttribute(expr)) return false;
    } else {
      const k = expr.slice(0, eqIdx).trim();
      const v = expr.slice(eqIdx + 1).trim().replace(/^["']|["']$/g, '');
      if (el.getAttribute(k) !== v) return false;
    }
  }
  rest = rest.replace(attrRe, '');

  const classes = [];
  rest = rest.replace(/\.([a-zA-Z0-9_-]+)/g, (_, cls) => {
    classes.push(cls);
    return '';
  });
  for (const cls of classes) {
    if (!el.classList.contains(cls)) return false;
  }

  const tag = rest.trim();
  if (tag && tag !== '*' && el.tagName !== tag.toUpperCase()) return false;
  return true;
}

function matchesSelector(el, selector) {
  return selector.split(',').some(part => {
    const tokens = part.trim().split(/\s+/);
    if (tokens.length === 1) return matchesSingleSelector(el, tokens[0]);
    if (!matchesSingleSelector(el, tokens[tokens.length - 1])) return false;
    let cur = el.parentNode;
    let idx = tokens.length - 2;
    while (cur && idx >= 0) {
      if (matchesSingleSelector(cur, tokens[idx])) idx -= 1;
      cur = cur.parentNode;
    }
    return idx < 0;
  });
}

class MiniClassList {
  constructor(el) { this.el = el; }
  _set() { return new Set(String(this.el.className || '').split(/\s+/).filter(Boolean)); }
  add(...names) { const s = this._set(); names.forEach(n => n && s.add(n)); this.el.className = [...s].join(' '); }
  remove(...names) { const s = this._set(); names.forEach(n => s.delete(n)); this.el.className = [...s].join(' '); }
  contains(name) { return this._set().has(name); }
}

class MiniElement {
  constructor(doc, tag) {
    this.ownerDocument = doc;
    this.tagName = String(tag || 'div').toUpperCase();
    this.className = '';
    this.classList = new MiniClassList(this);
    this.attrs = new Map();
    this.children = [];
    this.parentNode = null;
    this.listeners = new Map();
    this._textContent = '';
    this.hidden = false;
    this.disabled = false;
    this.isConnected = false;
    this.scrolledIntoView = false;
  }

  get textContent() {
    if (!this.children.length) return this._textContent;
    return this._textContent + this.children.map(c => c.textContent).join('');
  }
  set textContent(v) {
    this._textContent = String(v ?? '');
    this.children.forEach(c => { c.parentNode = null; c.isConnected = false; });
    this.children = [];
  }

  set innerHTML(html) {
    this._textContent = '';
    this.children.forEach(c => { c.parentNode = null; c.isConnected = false; });
    this.children = [];
    const nodes = parseHtmlFragment(this.ownerDocument, String(html ?? ''));
    for (const n of nodes) this.append(n);
  }

  setAttribute(k, v) {
    const val = String(v);
    this.attrs.set(k, val);
    if (k === 'class') this.className = val;
    if (k === 'hidden') this.hidden = true;
    if (k === 'disabled') this.disabled = true;
  }
  getAttribute(k) {
    if (k === 'class') return this.className;
    if (k === 'hidden') return this.hidden ? '' : (this.attrs.has(k) ? this.attrs.get(k) : null);
    if (k === 'disabled') return this.disabled ? '' : (this.attrs.has(k) ? this.attrs.get(k) : null);
    return this.attrs.has(k) ? this.attrs.get(k) : null;
  }
  hasAttribute(k) {
    if (k === 'hidden') return this.hidden || this.attrs.has('hidden');
    if (k === 'disabled') return this.disabled || this.attrs.has('disabled');
    return this.attrs.has(k);
  }
  removeAttribute(k) {
    this.attrs.delete(k);
    if (k === 'hidden') this.hidden = false;
    if (k === 'disabled') this.disabled = false;
  }

  _setConnected(flag) {
    this.isConnected = flag;
    for (const c of this.children) c._setConnected(flag);
  }

  append(...nodes) {
    for (const n of nodes) {
      if (!n) continue;
      if (n.parentNode) n.remove();
      n.parentNode = this;
      this.children.push(n);
      n._setConnected(this.isConnected);
    }
  }
  appendChild(n) { this.append(n); return n; }
  remove() {
    if (!this.parentNode) return;
    const idx = this.parentNode.children.indexOf(this);
    if (idx >= 0) this.parentNode.children.splice(idx, 1);
    this.parentNode = null;
    this._setConnected(false);
  }

  closest(selector) {
    let cur = this;
    while (cur && cur.tagName) {
      if (matchesSelector(cur, selector)) return cur;
      cur = cur.parentNode;
    }
    return null;
  }

  querySelectorAll(selector) {
    const out = [];
    const walk = node => {
      for (const child of node.children) {
        if (matchesSelector(child, selector)) out.push(child);
        walk(child);
      }
    };
    walk(this);
    return out;
  }
  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }

  focus() {
    this.ownerDocument.activeElement = this;
  }
  scrollIntoView() {
    this.scrolledIntoView = true;
  }

  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type).add(fn);
  }
  removeEventListener(type, fn) {
    this.listeners.get(type)?.delete(fn);
  }
  dispatchEvent(ev) {
    if (!ev.target) {
      try { Object.defineProperty(ev, 'target', { value: this, configurable: true }); } catch {}
    }
    let cur = this;
    while (cur) {
      const fns = cur.listeners?.get(ev.type);
      if (fns) {
        for (const fn of [...fns]) fn.call(cur, ev);
      }
      if (!ev.bubbles) break;
      cur = cur.parentNode;
    }
    return true;
  }
  click() {
    this.dispatchEvent({ type: 'click', bubbles: true, target: this, preventDefault() {} });
  }
}

class MiniDocument {
  constructor(lang = 'zh-CN') {
    this.documentElement = new MiniElement(this, 'html');
    this.documentElement.lang = lang;
    this.documentElement.isConnected = true;
    this.body = new MiniElement(this, 'body');
    this.documentElement.append(this.body);
    this.activeElement = null;
    this.listeners = new Map();
    this.defaultView = {
      CustomEvent: class MiniCustomEvent {
        constructor(type, init = {}) {
          this.type = type;
          this.bubbles = Boolean(init.bubbles);
          this.composed = Boolean(init.composed);
          this.detail = init.detail;
          this.defaultPrevented = false;
        }
        preventDefault() { this.defaultPrevented = true; }
      },
    };
  }
  createElement(tag) {
    return new MiniElement(this, tag);
  }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type).add(fn);
  }
  removeEventListener(type, fn) {
    this.listeners.get(type)?.delete(fn);
  }
  dispatchEvent(ev) {
    const fns = this.listeners.get(ev.type);
    if (fns) for (const fn of [...fns]) fn.call(this, ev);
    return true;
  }
}

function createEventBus() {
  const topics = new Map();
  return {
    on(name, fn) {
      if (!topics.has(name)) topics.set(name, new Set());
      topics.get(name).add(fn);
      return () => topics.get(name)?.delete(fn);
    },
    emit(name, payload) {
      const fns = topics.get(name);
      if (fns) for (const fn of [...fns]) fn(payload);
    },
    listenerCount(name) {
      return topics.get(name)?.size || 0;
    },
  };
}

const REGISTRY = new Map([
  ['src:1111111111aa', {
    ref: 'src:1111111111aa',
    kind: 'source',
    read_depth: 'verified',
    title: 'CUHK Shenzhen Dorms',
    source_url: 'https://www.cuhk.edu.cn/dorms',
    caption: 'Muse College and Shaw College rooms',
    entity: 'Muse College',
    provider: 'parallel',
    scope: { session_id: 'sess-1' },
  }],
  ['evd:2222222222bb', {
    ref: 'evd:2222222222bb',
    kind: 'evidence',
    read_depth: 'extracted',
    title: 'Meal Plan Fee Schedule',
    source_url: 'https://www.cuhk.edu.cn/dining',
    excerpt: 'Canteen pricing details',
    entity: 'Muse College',
    provider: 'page_extract',
    scope: { session_id: 'sess-1' },
  }],
  ['img:3333333333cc', {
    ref: 'img:3333333333cc',
    kind: 'image',
    read_depth: 'verified',
    title: 'Muse College Exterior',
    source_url: 'https://www.cuhk.edu.cn/gallery/muse',
    image_url: 'https://cdn.cuhk.edu.cn/muse-full.jpg',
    thumbnail_url: 'https://cdn.cuhk.edu.cn/muse-thumb.jpg',
    caption: 'South courtyard exterior view',
    entity: 'Muse College',
    provider: 'searxng_images',
    engine: 'wikimedia',
    license: 'CC-BY-SA-4.0',
    source_ref: 'src:1111111111aa',
    scope: { session_id: 'sess-1' },
  }],
  ['img:4444444444dd', {
    ref: 'img:4444444444dd',
    kind: 'image',
    read_depth: 'extracted',
    title: 'Muse College Study Lounge',
    source_url: 'https://www.cuhk.edu.cn/gallery/lounge',
    image_url: 'https://cdn.cuhk.edu.cn/lounge-full.jpg',
    thumbnail_url: 'https://cdn.cuhk.edu.cn/lounge-thumb.jpg',
    caption: 'Common study lounge on 2F',
    entity: 'Muse College',
    provider: 'page_extract',
    source_ref: 'evd:2222222222bb',
    scope: { session_id: 'sess-1' },
  }],
  ['src:5555555555ee', {
    ref: 'src:5555555555ee',
    kind: 'source',
    read_depth: 'discovered',
    title: 'Candidate Forum Post',
    source_url: 'https://forum.example.org/post/1',
    scope: { session_id: 'sess-1' },
  }],
  ['img:9999999999ff', {
    ref: 'img:9999999999ff',
    kind: 'image',
    read_depth: 'verified',
    title: 'Session 2 Private Photo',
    source_url: 'https://other.example.org/p2',
    image_url: 'https://other.example.org/p2.jpg',
    scope: { session_id: 'sess-2' },
  }],
]);

function makeFixture(sessionId = 'sess-1') {
  const doc = new MiniDocument('zh-CN');
  const root = doc.createElement('div');
  doc.body.append(root);
  const bus = createEventBus();
  const emitted = [];
  const ctx = {
    document: doc,
    root,
    locale: 'zh-CN',
    session_id: sessionId,
    message_id: 'msg-101',
    resolveRef: (ref) => REGISTRY.get(ref) || null,
    on: bus.on,
    emit(name, detail) {
      emitted.push({ name, detail });
      bus.emit(name, detail);
    },
  };
  return { doc, root, bus, emitted, ctx };
}

describe('W11 · Inline Citations & Expandable Sources Panel Interaction', () => {
  test('clicking inline cite emits mimi:sources-open, expands panel, and focuses matching source', () => {
    const { root, emitted, ctx } = makeFixture('sess-1');
    root.innerHTML = [
      renderInlineCite({ ref: 'evd:2222222222bb', label: '2', refs: 'src:1111111111aa,evd:2222222222bb' }, ctx),
      renderInlineCite({ ref: 'src:deadbeef0000', label: 'bad' }, ctx),
      renderSourcesPanel({ refs: 'src:1111111111aa,evd:2222222222bb,img:3333333333cc,src:5555555555ee' }, ctx),
    ].join('');

    const ctrl = bindResearchInteractions(root, ctx);
    const panel = root.querySelector('[data-research-sources]');
    expect(panel.getAttribute('data-state')).toBe('closed');

    // Clicking unverified cite does nothing
    const badCite = root.querySelector('[data-research-cite="unverified"]');
    badCite.click();
    expect(panel.getAttribute('data-state')).toBe('closed');
    expect(emitted.length).toBe(0);

    // Clicking valid resolved cite expands panel and highlights evd:2222222222bb
    const goodCite = root.querySelector('[data-research-cite="resolved"]');
    goodCite.click();

    expect(panel.getAttribute('data-state')).toBe('open');
    const focusedItem = panel.querySelector('[data-research-item][data-ref="evd:2222222222bb"]');
    expect(focusedItem.classList.contains('is-focused')).toBe(true);
    expect(focusedItem.scrolledIntoView).toBe(true);

    const openEvt = emitted.find(e => e.name === RESEARCH_EVENTS.SOURCES_OPEN);
    expect(openEvt).toBeTruthy();
    expect(openEvt.detail.focus_ref).toBe('evd:2222222222bb');
    expect(openEvt.detail.session_id).toBe('sess-1');
    expect(openEvt.detail.message_id).toBe('msg-101');

    // Toggle candidates sub-panel independently
    const candSection = panel.querySelector('[data-research-section="supplementary"]');
    const candToggle = candSection.querySelector('[data-research-candidates-toggle]');
    expect(candSection.getAttribute('data-state')).toBe('closed');
    candToggle.click();
    expect(candSection.getAttribute('data-state')).toBe('open');
    expect(candToggle.getAttribute('aria-expanded')).toBe('true');

    // Toggle main sources panel closed and back open via header toggle
    const headerToggle = panel.querySelector('[data-research-sources-toggle]');
    headerToggle.click();
    expect(panel.getAttribute('data-state')).toBe('closed');
    expect(headerToggle.getAttribute('aria-expanded')).toBe('false');
    headerToggle.click();
    expect(panel.getAttribute('data-state')).toBe('open');
    expect(headerToggle.getAttribute('aria-expanded')).toBe('true');

    ctrl.dispose();
  });

  test('multi-selecting refs and one-click item follow-up emit scoped mimi:evidence-followup', () => {
    const { root, emitted, ctx } = makeFixture('sess-1');
    root.innerHTML = renderSourcesPanel(
      { refs: 'src:1111111111aa,evd:2222222222bb,src:5555555555ee', expanded: true },
      ctx,
    );

    const domFollowups = [];
    root.addEventListener(RESEARCH_EVENTS.EVIDENCE_FOLLOWUP, ev => domFollowups.push(ev.detail));

    const ctrl = bindResearchInteractions(root, ctx);
    const selectBtns = root.querySelectorAll('[data-research-select-ref]');
    expect(selectBtns.length).toBe(2); // process candidate has NO selection button

    selectBtns[0].click();
    selectBtns[1].click();
    expect(ctrl.getState().selectedRefs).toEqual(['src:1111111111aa', 'evd:2222222222bb']);
    expect(ctrl.getState().selectedEntity).toBe('Muse College');

    const bar = root.querySelector('[data-research-followup-bar]');
    expect(bar.hidden).toBe(false);

    const followBtn = root.querySelector('[data-research-followup]');
    followBtn.click();

    expect(domFollowups.length).toBe(1);
    expect(domFollowups[0]).toMatchObject({
      selected_refs: ['src:1111111111aa', 'evd:2222222222bb'],
      entity: 'Muse College',
      session_id: 'sess-1',
      message_id: 'msg-101',
    });
    expect(domFollowups[0].prompt_hint).toContain('Muse College');
    expect(emitted.some(e => e.name === RESEARCH_EVENTS.EVIDENCE_FOLLOWUP)).toBe(true);

    // Clear selection resets bar and state
    root.querySelector('[data-research-clear-selection]').click();
    expect(ctrl.getState().selectedRefs).toEqual([]);
    expect(bar.hidden).toBe(true);

    // One-click follow-up on single source item
    root.querySelector('[data-research-followup-item]').click();
    expect(domFollowups.length).toBe(2);
    expect(domFollowups[1].selected_refs).toEqual(['src:1111111111aa']);

    ctrl.dispose();
  });
});

describe('W11 · Image Lightbox (mimi:media-open, Navigation, Keyboard, Touch, Fallback, Follow-Up)', () => {
  test('opens via mimi:media-open from W08, supports Prev/Next, keyboard, touch swipe, and Escape/backdrop close', () => {
    const { doc, root, ctx } = makeFixture('sess-1');
    const triggerBtn = doc.createElement('button');
    root.append(triggerBtn);
    triggerBtn.focus();

    const ctrl = bindResearchInteractions(root, ctx);
    const CustomEv = doc.defaultView.CustomEvent;
    root.dispatchEvent(new CustomEv(RESEARCH_EVENTS.MEDIA_OPEN, {
      bubbles: true,
      detail: {
        ref: 'img:3333333333cc',
        session_id: 'sess-1',
        message_id: 'msg-101',
        index: 0,
        items: [
          { ref: 'img:3333333333cc', session_id: 'sess-1', message_id: 'msg-101' },
          { ref: 'img:4444444444dd', session_id: 'sess-1', message_id: 'msg-101' },
        ],
      },
    }));

    expect(ctrl.getState().lightboxOpen).toBe(true);
    let lb = doc.body.querySelector('[data-research-lightbox="open"]');
    expect(lb).toBeTruthy();
    expect(lb.querySelector('[data-lightbox-counter]').textContent).toBe('1 / 2');
    expect(lb.querySelector('[data-lightbox-img]').getAttribute('src')).toBe('https://cdn.cuhk.edu.cn/muse-full.jpg');
    expect(lb.querySelector('[data-lightbox-original-link]').getAttribute('href')).toBe('https://cdn.cuhk.edu.cn/muse-full.jpg');
    expect(lb.querySelector('[data-lightbox-source-link]').getAttribute('href')).toBe('https://www.cuhk.edu.cn/gallery/muse');

    // Next via button
    lb.querySelector('[data-lightbox-next]').click();
    expect(ctrl.getState().lightboxState.index).toBe(1);
    expect(lb.querySelector('[data-lightbox-counter]').textContent).toBe('2 / 2');
    expect(lb.querySelector('[data-lightbox-img]').getAttribute('src')).toBe('https://cdn.cuhk.edu.cn/lounge-full.jpg');
    expect(lb.querySelector('[data-lightbox-next]').disabled).toBe(true);

    // Prev via ArrowLeft keyboard
    doc.dispatchEvent({ type: 'keydown', key: 'ArrowLeft', preventDefault() {} });
    expect(ctrl.getState().lightboxState.index).toBe(0);
    expect(lb.querySelector('[data-lightbox-prev]').disabled).toBe(true);

    // Touch swipe left -> Next
    const stage = lb.querySelector('[data-lightbox-stage]');
    stage.dispatchEvent({ type: 'touchstart', touches: [{ clientX: 260, clientY: 120 }] });
    stage.dispatchEvent({ type: 'touchend', changedTouches: [{ clientX: 160, clientY: 125 }] });
    expect(ctrl.getState().lightboxState.index).toBe(1);

    // Touch swipe right -> Prev
    stage.dispatchEvent({ type: 'touchstart', touches: [{ clientX: 120, clientY: 120 }] });
    stage.dispatchEvent({ type: 'touchend', changedTouches: [{ clientX: 230, clientY: 118 }] });
    expect(ctrl.getState().lightboxState.index).toBe(0);

    // End / Home keyboard navigation
    doc.dispatchEvent({ type: 'keydown', key: 'End', preventDefault() {} });
    expect(ctrl.getState().lightboxState.index).toBe(1);
    doc.dispatchEvent({ type: 'keydown', key: 'Home', preventDefault() {} });
    expect(ctrl.getState().lightboxState.index).toBe(0);

    // Tab focus trap wraps within dialog controls
    const closeBtn = lb.querySelector('[data-lightbox-close]');
    closeBtn.focus();
    doc.dispatchEvent({ type: 'keydown', key: 'Tab', shiftKey: true, preventDefault() {} });
    expect(doc.activeElement).not.toBe(closeBtn);
    expect(lb.querySelector('[data-lightbox-followup]')).toBe(doc.activeElement);

    // Escape closes and restores focus to triggerBtn
    doc.dispatchEvent({ type: 'keydown', key: 'Escape', preventDefault() {} });
    expect(ctrl.getState().lightboxOpen).toBe(false);
    expect(doc.body.querySelector('[data-research-lightbox="open"]')).toBeNull();
    expect(doc.activeElement).toBe(triggerBtn);

    // Reopen and close via backdrop click
    ctrl.openLightbox({ ref: 'img:3333333333cc', session_id: 'sess-1' });
    lb = doc.body.querySelector('[data-research-lightbox="open"]');
    expect(lb).toBeTruthy();
    lb.querySelector('[data-lightbox-backdrop]').click();
    expect(ctrl.getState().lightboxOpen).toBe(false);

    ctrl.dispose();
  });

  test('emits mimi:evidence-followup from Lightbox with img & source_ref and closes viewer', () => {
    const { doc, root, emitted, ctx } = makeFixture('sess-1');
    const lb = openImageLightbox({ ref: 'img:3333333333cc', session_id: 'sess-1', message_id: 'msg-101' }, ctx);
    expect(lb).toBeTruthy();

    const followBtn = lb.element.querySelector('[data-lightbox-followup]');
    expect(followBtn).toBeTruthy();
    followBtn.click();

    const evt = emitted.find(e => e.name === RESEARCH_EVENTS.EVIDENCE_FOLLOWUP);
    expect(evt).toBeTruthy();
    expect(evt.detail.selected_refs).toEqual(['img:3333333333cc', 'src:1111111111aa']);
    expect(evt.detail.entity).toBe('Muse College');
    expect(evt.detail.session_id).toBe('sess-1');
    expect(lb.getState().open).toBe(false);
    expect(doc.body.querySelector('[data-research-lightbox="open"]')).toBeNull();
  });

  test('falls back honestly on image error (thumb -> unavailable) and rejects unsafe URLs / cross-scope refs', () => {
    const { ctx } = makeFixture('sess-1');

    // Cross-session ref must NEVER open
    const cross = openImageLightbox({ ref: 'img:9999999999ff', session_id: 'sess-1' }, ctx);
    expect(cross).toBeNull();

    // Unsafe javascript: URLs degrade safely with zero executable href/src
    const unsafe = openImageLightbox(
      {
        src: 'javascript:alert(1)',
        source_url: 'javascript:alert(2)',
        title: 'Blocked Unsafe Media',
        caption: 'Caption preserved safely',
      },
      ctx,
    );
    expect(unsafe.element.querySelector('[data-lightbox-fallback]')).toBeTruthy();
    expect(unsafe.element.querySelector('[data-lightbox-original-link]')).toBeNull();
    expect(unsafe.element.querySelector('[data-lightbox-source-link]')).toBeNull();
    unsafe.close();

    // Real image load error falls back to thumb, then to unavailable placeholder without swapping to another image
    const lb = openImageLightbox({ ref: 'img:3333333333cc', session_id: 'sess-1' }, ctx);
    const imgEl = lb.element.querySelector('[data-lightbox-img]');
    expect(imgEl.getAttribute('src')).toBe('https://cdn.cuhk.edu.cn/muse-full.jpg');
    imgEl.dispatchEvent({ type: 'error', bubbles: false });
    expect(imgEl.getAttribute('src')).toBe('https://cdn.cuhk.edu.cn/muse-thumb.jpg');
    imgEl.dispatchEvent({ type: 'error', bubbles: false });
    expect(lb.element.querySelector('[data-lightbox-fallback]')).toBeTruthy();
    expect(lb.element.querySelector('[data-lightbox-source-link]').getAttribute('href')).toBe('https://www.cuhk.edu.cn/gallery/muse');
    lb.close();
  });
});

describe('W11 · Strict Session Switch & Cancel Cleanup (Zero Cross-Session Leaks)', () => {
  test('switching sessions closes active lightbox, clears selected refs, and rejects stale session events', () => {
    const { doc, root, bus, ctx } = makeFixture('sess-1');
    root.innerHTML = renderSourcesPanel(
      { refs: 'src:1111111111aa,img:3333333333cc', expanded: true },
      ctx,
    );
    const ctrl = bindResearchInteractions(root, ctx);

    // Select a ref and open lightbox in sess-1
    root.querySelector('[data-research-select-ref="src:1111111111aa"]').click();
    root.querySelector('[data-research-open-image]').click();

    expect(ctrl.getState().selectedRefs).toEqual(['src:1111111111aa']);
    expect(ctrl.getState().lightboxOpen).toBe(true);

    // Switch session via chat:session event
    bus.emit('chat:session', { view: 'main', session_id: 'sess-2' });

    expect(ctrl.getState().sessionId).toBe('sess-2');
    expect(ctrl.getState().lightboxOpen).toBe(false);
    expect(ctrl.getState().selectedRefs).toEqual([]);
    expect(ctrl.getState().selectedEntity).toBeNull();
    expect(doc.body.querySelector('[data-research-lightbox="open"]')).toBeNull();
    expect(root.querySelector('[data-research-select-ref="src:1111111111aa"]').getAttribute('aria-pressed')).toBe('false');
    expect(root.querySelector('[data-research-followup-bar]').hidden).toBe(true);

    // Stale sess-1 DOM events MUST be ignored now that active session is sess-2
    const CustomEv = doc.defaultView.CustomEvent;
    root.dispatchEvent(new CustomEv(RESEARCH_EVENTS.MEDIA_OPEN, {
      bubbles: true,
      detail: { ref: 'img:3333333333cc', session_id: 'sess-1' },
    }));
    expect(ctrl.getState().lightboxOpen).toBe(false);

    // Clicking stale sess-1 select button MUST NOT select anything in sess-2
    root.querySelector('[data-research-select-ref="src:1111111111aa"]').click();
    expect(ctrl.getState().selectedRefs).toEqual([]);

    ctrl.dispose();
  });

  test('cancelling run or auth:retired clears lightbox and selected refs cleanly', () => {
    const { doc, root, bus, ctx } = makeFixture('sess-1');
    root.innerHTML = renderSourcesPanel(
      { refs: 'src:1111111111aa,img:3333333333cc', expanded: true },
      ctx,
    );
    const ctrl = bindResearchInteractions(root, ctx);

    root.querySelector('[data-research-select-ref="src:1111111111aa"]').click();
    ctrl.openLightbox({ ref: 'img:3333333333cc', session_id: 'sess-1' });
    expect(ctrl.getState().lightboxOpen).toBe(true);
    expect(ctrl.getState().selectedRefs.length).toBe(1);

    // Cancel via run.cancelled
    bus.emit('run.cancelled', { session_id: 'sess-1' });
    expect(ctrl.getState().lightboxOpen).toBe(false);
    expect(ctrl.getState().selectedRefs).toEqual([]);
    expect(doc.body.querySelector('[data-research-lightbox="open"]')).toBeNull();

    // Cancel via DOM event mimi:run-cancel
    root.querySelector('[data-research-select-ref="src:1111111111aa"]').click();
    ctrl.openLightbox({ ref: 'img:3333333333cc', session_id: 'sess-1' });
    root.dispatchEvent(new doc.defaultView.CustomEvent(RESEARCH_EVENTS.RUN_CANCEL, {
      bubbles: true,
      detail: { session_id: 'sess-1' },
    }));
    expect(ctrl.getState().lightboxOpen).toBe(false);
    expect(ctrl.getState().selectedRefs).toEqual([]);

    // Dispose unsubscribes all bus listeners
    ctrl.dispose();
    expect(ctrl.getState().disposed).toBe(true);
    expect(bus.listenerCount('chat:session')).toBe(0);
    expect(bus.listenerCount('run.cancelled')).toBe(0);
    expect(bus.listenerCount('auth:retired')).toBe(0);
  });
});
