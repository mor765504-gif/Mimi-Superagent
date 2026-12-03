import { describe, test, expect } from 'bun:test';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  renderImage,
  renderMediaList,
  renderGallery,
  bindMediaInteractions,
  resolveMediaItem,
  sanitizeMediaUrl,
  resolveAspectMetrics,
} from '../../../web/shared/genui/media/index.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const MEDIA_DIR = path.resolve(__dirname, '../../../web/shared/genui/media');

// ---------- Zero-Dependency Real-HTML DOM Test Harness ----------
const VOID_TAGS = new Set(['img', 'br', 'hr', 'input', 'meta', 'link', 'source']);

function decodeHtmlEntities(str) {
  return String(str)
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&amp;/g, '&');
}

class MiniClassList {
  constructor(el) {
    this.el = el;
  }
  _set() {
    return new Set(String(this.el.getAttribute('class') || '').split(/\s+/).filter(Boolean));
  }
  add(...tokens) {
    const s = this._set();
    for (const t of tokens) if (t) s.add(t);
    this.el.setAttribute('class', [...s].join(' '));
  }
  remove(...tokens) {
    const s = this._set();
    for (const t of tokens) s.delete(t);
    this.el.setAttribute('class', [...s].join(' '));
  }
  contains(token) {
    return this._set().has(token);
  }
}

class MiniElement {
  constructor(doc, tagName) {
    this.ownerDocument = doc;
    this.tagName = String(tagName || 'div').toUpperCase();
    this.nodeType = 1;
    this.attrs = new Map();
    this.children = [];
    this.textParts = [];
    this.parentNode = null;
    this.listeners = new Map();
    this.classList = new MiniClassList(this);
    this.scrollLeft = 0;
    this.scrollCalls = [];
    this.offsetWidth = 240;
    this.complete = undefined;
    this.naturalWidth = undefined;
  }

  get hidden() {
    return this.attrs.has('hidden');
  }
  set hidden(val) {
    if (val) this.attrs.set('hidden', '');
    else this.attrs.delete('hidden');
  }

  get disabled() {
    return this.attrs.has('disabled');
  }
  set disabled(val) {
    if (val) this.attrs.set('disabled', '');
    else this.attrs.delete('disabled');
  }

  get src() {
    return this.getAttribute('src') || '';
  }
  set src(val) {
    this.setAttribute('src', String(val));
  }

  get textContent() {
    let out = this.textParts.join('');
    for (const child of this.children) {
      out += child.textContent;
    }
    return out;
  }

  setAttribute(name, value) {
    this.attrs.set(String(name).toLowerCase(), String(value));
  }

  getAttribute(name) {
    const key = String(name).toLowerCase();
    return this.attrs.has(key) ? this.attrs.get(key) : null;
  }

  hasAttribute(name) {
    return this.attrs.has(String(name).toLowerCase());
  }

  removeAttribute(name) {
    this.attrs.delete(String(name).toLowerCase());
  }

  appendChild(child) {
    child.parentNode = this;
    this.children.push(child);
    return child;
  }

  contains(node) {
    let cur = node;
    while (cur) {
      if (cur === this) return true;
      cur = cur.parentNode;
    }
    return false;
  }

  matches(selector) {
    return selector.split(',').some(part => matchSimpleSelector(this, part.trim()));
  }

  closest(selector) {
    let cur = this;
    while (cur) {
      if (cur.matches(selector)) return cur;
      cur = cur.parentNode;
    }
    return null;
  }

  querySelectorAll(selector) {
    const parts = selector.split(',').map(s => s.trim()).filter(Boolean);
    const out = [];
    const walk = node => {
      for (const child of node.children) {
        if (parts.some(p => matchCompoundSelector(child, p))) out.push(child);
        walk(child);
      }
    };
    walk(this);
    return out;
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }

  addEventListener(type, fn, capture = false) {
    const cap = typeof capture === 'boolean' ? capture : Boolean(capture?.capture);
    const list = this.listeners.get(type) || [];
    list.push({ fn, cap });
    this.listeners.set(type, list);
  }

  removeEventListener(type, fn, capture = false) {
    const cap = typeof capture === 'boolean' ? capture : Boolean(capture?.capture);
    const list = this.listeners.get(type) || [];
    this.listeners.set(
      type,
      list.filter(entry => !(entry.fn === fn && entry.cap === cap))
    );
  }

  dispatchEvent(event) {
    const chain = [];
    let cur = this;
    while (cur) {
      chain.push(cur);
      cur = cur.parentNode;
    }
    const ev = event && typeof event === 'object' ? event : { type: String(event) };
    Object.defineProperty(ev, 'target', { value: this, configurable: true });
    if (typeof ev.preventDefault !== 'function') {
      ev.defaultPrevented = false;
      ev.preventDefault = () => { ev.defaultPrevented = true; };
    }
    // Capture phase (root -> target)
    for (let i = chain.length - 1; i >= 0; i--) {
      const node = chain[i];
      const list = [...(node.listeners.get(ev.type) || [])];
      for (const { fn, cap } of list) {
        if (cap) fn.call(node, ev);
      }
    }
    // Bubble phase (target -> root)
    const bubbles = ev.bubbles !== false;
    const stopIdx = bubbles ? chain.length : 1;
    for (let i = 0; i < stopIdx; i++) {
      const node = chain[i];
      const list = [...(node.listeners.get(ev.type) || [])];
      for (const { fn, cap } of list) {
        if (!cap) fn.call(node, ev);
      }
    }
    return !ev.defaultPrevented;
  }

  scrollBy(opts) {
    this.scrollCalls.push(opts);
    if (typeof opts?.left === 'number') {
      this.scrollLeft = Math.max(0, this.scrollLeft + opts.left);
    }
  }
}

function matchSimpleSelector(el, sel) {
  if (!sel) return false;
  let rest = sel;
  const tagMatch = rest.match(/^([a-zA-Z][a-zA-Z0-9-]*)/);
  if (tagMatch) {
    if (el.tagName !== tagMatch[1].toUpperCase()) return false;
    rest = rest.slice(tagMatch[0].length);
  }
  while (rest.length) {
    const classMatch = rest.match(/^\.([a-zA-Z0-9_-]+)/);
    if (classMatch) {
      if (!el.classList.contains(classMatch[1])) return false;
      rest = rest.slice(classMatch[0].length);
      continue;
    }
    const attrMatch = rest.match(/^\[([a-zA-Z0-9_-]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\]/);
    if (attrMatch) {
      const attrName = attrMatch[1];
      const expected = attrMatch[2] ?? attrMatch[3] ?? attrMatch[4];
      if (expected === undefined) {
        if (!el.hasAttribute(attrName)) return false;
      } else if (el.getAttribute(attrName) !== expected) {
        return false;
      }
      rest = rest.slice(attrMatch[0].length);
      continue;
    }
    return false;
  }
  return true;
}

function matchCompoundSelector(el, sel) {
  const parts = sel.split(/\s+/).filter(Boolean);
  if (parts.length === 1) return matchSimpleSelector(el, parts[0]);
  if (!matchSimpleSelector(el, parts[parts.length - 1])) return false;
  let idx = parts.length - 2;
  let cur = el.parentNode;
  while (cur && idx >= 0) {
    if (matchSimpleSelector(cur, parts[idx])) idx--;
    cur = cur.parentNode;
  }
  return idx < 0;
}

function mountHtml(html, { reducedMotion = false } = {}) {
  const doc = {
    defaultView: {
      CustomEvent: globalThis.CustomEvent,
      matchMedia: query => ({
        matches: reducedMotion && query.includes('prefers-reduced-motion'),
      }),
    },
  };
  const root = new MiniElement(doc, 'div');
  const stack = [root];
  const tokenRe = /<(\/?)([a-zA-Z][a-zA-Z0-9-]*)([^>]*)>|([^<]+)/g;
  let m;
  while ((m = tokenRe.exec(html))) {
    if (m[4] !== undefined) {
      stack[stack.length - 1].textParts.push(decodeHtmlEntities(m[4]));
      continue;
    }
    const isClose = m[1] === '/';
    const tag = m[2].toLowerCase();
    const rawAttrs = m[3] || '';
    if (isClose) {
      for (let i = stack.length - 1; i > 0; i--) {
        if (stack[i].tagName === tag.toUpperCase()) {
          stack.length = i;
          break;
        }
      }
      continue;
    }
    const selfClosing = rawAttrs.trimEnd().endsWith('/') || VOID_TAGS.has(tag);
    const el = new MiniElement(doc, tag);
    const attrRe = /([a-zA-Z_:][a-zA-Z0-9_.:-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;
    let am;
    const cleanedAttrs = rawAttrs.replace(/\/\s*$/, '');
    while ((am = attrRe.exec(cleanedAttrs))) {
      const name = am[1];
      const value = am[2] !== undefined ? decodeHtmlEntities(am[2])
        : am[3] !== undefined ? decodeHtmlEntities(am[3])
        : am[4] !== undefined ? decodeHtmlEntities(am[4])
        : '';
      el.setAttribute(name, value);
    }
    stack[stack.length - 1].appendChild(el);
    if (!selfClosing) {
      stack.push(el);
    }
  }
  return { root, doc };
}

function makeTestResolver(map) {
  const calls = [];
  const resolveRef = ref => {
    calls.push(ref);
    return Object.prototype.hasOwnProperty.call(map, ref) ? map[ref] : null;
  };
  return { resolveRef, calls };
}

const SAMPLE_REFS = {
  'img:a1b2c3d4e5f6': {
    ref: 'img:a1b2c3d4e5f6',
    status: 'active',
    image_url: 'https://cdn.example.org/photos/campus-full.jpg',
    thumbnail_url: 'https://cdn.example.org/photos/campus-thumb.jpg',
    source_url: 'https://www.example.org/campus/tour',
    source_ref: 'src:111122223333',
    title: 'CUHK Gate',
    caption: 'Main campus entrance view',
    alt: 'Main campus entrance',
    width: 1200,
    height: 800,
    visual_category: 'exterior',
    license: 'CC BY 4.0',
  },
  'img:b2c3d4e5f601': {
    ref: 'img:b2c3d4e5f601',
    status: 'active',
    image_url: 'https://cdn.example.org/photos/library-full.jpg',
    thumbnail_url: 'https://cdn.example.org/photos/library-thumb.jpg',
    source_url: 'https://library.example.org/interior',
    source_ref: 'src:222233334444',
    title: 'Library Atrium',
    caption: 'Reading hall with daylight',
    width: 1600,
    height: 900,
    visual_category: 'interior',
  },
  'img:c3d4e5f60102': {
    ref: 'img:c3d4e5f60102',
    status: 'active',
    image_url: 'https://cdn.example.org/photos/lab-full.png',
    source_url: 'https://lab.example.org/equipment',
    source_ref: 'src:333344445555',
    title: 'Robotics Lab',
    caption: 'Autonomous test bench',
    width: 800,
    height: 800,
  },
  'img:unverified001': {
    ref: 'img:unverified001',
    verified: false,
    status: 'unverified',
    image_url: 'https://cdn.example.org/should-not-render.jpg',
    source_url: 'https://example.org/unverified',
  },
  'img:crossscope01': {
    ref: 'img:crossscope01',
    status: 'cross_scope',
    image_url: 'https://cdn.example.org/cross-scope.jpg',
  },
  'img:remote404001': {
    ref: 'img:remote404001',
    status: 'remote_unavailable',
    image_url: 'https://cdn.example.org/gone.jpg',
    source_url: 'https://archive.example.org/article',
    source_ref: 'src:444455556666',
    title: 'Archived Photo',
    caption: 'Original remote asset expired',
  },
  'img:unsafejs0001': {
    ref: 'img:unsafejs0001',
    status: 'active',
    image_url: 'javascript:alert(1)',
    source_url: 'https://example.org/safe-host',
    source_ref: 'src:555566667777',
  },
  'img:unsafedata01': {
    ref: 'img:unsafedata01',
    status: 'active',
    image_url: 'data:image/svg+xml,<svg onload=alert(1)>',
  },
  'img:unsafesrc001': {
    ref: 'img:unsafesrc001',
    status: 'active',
    image_url: 'https://cdn.example.org/valid.jpg',
    source_url: 'javascript:alert(2)',
  },
  'src:111122223333': {
    ref: 'src:111122223333',
    status: 'active',
    source_url: 'https://www.example.org/campus/tour',
    title: 'Example University Tour',
  },
};

// ---------- 1. Trust & Security Invariants ----------
describe('VNext16 W08 · Trust, URL Sanitization & Security Invariants', () => {
  test('sanitizeMediaUrl strictly allows only http(s) URLs and rejects all dangerous/relative schemes', () => {
    expect(sanitizeMediaUrl('https://cdn.example.com/a.jpg')).toBe('https://cdn.example.com/a.jpg');
    expect(sanitizeMediaUrl('http://cdn.example.com/a.png?v=1')).toBe('http://cdn.example.com/a.png?v=1');
    for (const bad of [
      '',
      '   ',
      null,
      undefined,
      'javascript:alert(1)',
      'JAVASCRIPT:alert(1)',
      'data:image/png;base64,AAAA',
      'data:text/html,<script>alert(1)</script>',
      'blob:https://example.com/123',
      'file:///etc/passwd',
      'vbscript:msgbox(1)',
      'ftp://example.com/a.jpg',
      '//cdn.example.com/protocol-relative.jpg',
      '/relative/local.jpg',
      'https://example.com/\u0000null',
    ]) {
      expect(sanitizeMediaUrl(bad)).toBeNull();
    }
  });

  test('always resolves props.ref via ctx.resolveRef and never renders raw model-invented URLs', () => {
    const { resolveRef, calls } = makeTestResolver(SAMPLE_REFS);
    const html = renderImage(
      {
        ref: 'img:unknown999999',
        src: 'https://evil.example/model-invented.jpg',
        thumb: 'https://evil.example/model-thumb.jpg',
        source_url: 'https://evil.example/fake-source',
        caption: 'Model claimed caption',
      },
      { resolveRef, session_id: 's1', message_id: 'm1' }
    );
    expect(calls).toEqual(['img:unknown999999']);
    expect(html).not.toContain('<img');
    expect(html).not.toContain('evil.example');
    expect(html).toContain('data-media-state="unresolved"');
    expect(html).toContain('Model claimed caption');
  });

  test('missing resolveRef or throwing resolveRef degrades honestly without throwing', () => {
    const noResolverHtml = renderImage(
      { ref: 'img:a1b2c3d4e5f6', src: 'https://evil.example/bypass.jpg' },
      {}
    );
    expect(noResolverHtml).not.toContain('<img');
    expect(noResolverHtml).not.toContain('evil.example');
    expect(noResolverHtml).toContain('data-media-state="unresolved"');

    const throwingHtml = renderImage(
      { ref: 'img:a1b2c3d4e5f6', src: 'https://evil.example/bypass.jpg' },
      { resolveRef: () => { throw new Error('boom'); } }
    );
    expect(throwingHtml).not.toContain('<img');
    expect(throwingHtml).toContain('data-media-state="unresolved"');
  });

  test('unverified, cross-scope, unsafe-url, and remote_unavailable refs degrade honestly', () => {
    const { resolveRef } = makeTestResolver(SAMPLE_REFS);

    const unverified = renderImage({ ref: 'img:unverified001' }, { resolveRef });
    expect(unverified).not.toContain('<img');
    expect(unverified).toContain('data-media-state="unverified"');

    const crossScope = renderImage({ ref: 'img:crossscope01' }, { resolveRef });
    expect(crossScope).not.toContain('<img');
    expect(crossScope).toContain('data-media-state="unverified"');

    const jsUrl = renderImage({ ref: 'img:unsafejs0001' }, { resolveRef });
    expect(jsUrl).not.toContain('<img');
    expect(jsUrl).not.toContain('javascript:');
    expect(jsUrl).toContain('data-media-state="unsafe-url"');

    const dataUrl = renderImage({ ref: 'img:unsafedata01' }, { resolveRef });
    expect(dataUrl).not.toContain('<img');
    expect(dataUrl).toContain('data-media-state="unsafe-url"');

    const remoteGone = renderImage({ ref: 'img:remote404001' }, { resolveRef });
    expect(remoteGone).not.toContain('<img');
    expect(remoteGone).toContain('data-media-state="remote-unavailable"');
    expect(remoteGone).toContain('Archived Photo');
    expect(remoteGone).toContain('https://archive.example.org/article');
    expect(remoteGone).toContain('data-media-action="open-sources"');
  });

  test('host-bound URLs always take precedence over model-supplied props.src / props.source_url and unsafe source_url is stripped', () => {
    const { resolveRef } = makeTestResolver(SAMPLE_REFS);
    const html = renderImage(
      {
        ref: 'img:a1b2c3d4e5f6',
        src: 'https://spoof.attacker.test/hijack.jpg',
        thumb: 'https://spoof.attacker.test/hijack-thumb.jpg',
        source_url: 'https://spoof.attacker.test/hijack-page',
      },
      { resolveRef }
    );
    expect(html).not.toContain('spoof.attacker.test');
    expect(html).toContain('https://cdn.example.org/photos/campus-full.jpg');
    expect(html).toContain('https://www.example.org/campus/tour');

    const badSourceUrlHtml = renderImage({ ref: 'img:unsafesrc001' }, { resolveRef });
    expect(badSourceUrlHtml).toContain('https://cdn.example.org/valid.jpg');
    expect(badSourceUrlHtml).not.toContain('javascript:alert(2)');
    expect(badSourceUrlHtml).not.toContain('<a ');
  });

  test('escapes XSS payloads in title, caption, alt, aspect, align, and triggers zero network calls on render', () => {
    const { resolveRef } = makeTestResolver(SAMPLE_REFS);
    const originalFetch = globalThis.fetch;
    let fetchCalls = 0;
    globalThis.fetch = () => {
      fetchCalls += 1;
      throw new Error('network forbidden during render');
    };
    try {
      const html = renderImage(
        {
          ref: 'img:a1b2c3d4e5f6',
          title: '<img src=x onerror=alert(1)>',
          caption: '"><script>evil()</script>',
          alt: '" onclick="evil()',
          aspect: '16/9;background:url(javascript:alert(1))',
          align: 'full" onload="evil()',
        },
        { resolveRef }
      );
      expect(fetchCalls).toBe(0);
      expect(html).not.toContain('<script>');
      expect(html).not.toContain('<img src=x');
      expect(html).not.toContain('javascript:');
      expect(html).toContain('&lt;img src=x onerror=alert(1)&gt;');
      expect(html).toContain('&lt;script&gt;evil()&lt;/script&gt;');
      expect(html).toContain('gu-media-align-inline');
      const { root } = mountHtml(html);
      expect(root.querySelectorAll('img').length).toBe(1);
      expect(root.querySelectorAll('script').length).toBe(0);
      expect(root.querySelector('img').hasAttribute('onclick')).toBe(false);
      expect(root.querySelector('img').hasAttribute('onerror')).toBe(false);
      expect(root.querySelector('figure').hasAttribute('onload')).toBe(false);
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});

// ---------- 2. Four UX Modes & Layout Stability ----------
describe('VNext16 W08 · Four UX Modes, Aspect-Ratio Placeholders & Thumb-First Loading', () => {
  test('Mode 1 (renderImage): inline article image with fixed aspect-ratio, lazy/async, align variants & source/lightbox triggers', () => {
    const { resolveRef } = makeTestResolver(SAMPLE_REFS);
    const html = renderImage(
      { ref: 'img:a1b2c3d4e5f6', align: 'center', aspect: '16/9', key: 'k.0' },
      { resolveRef, session_id: 'sess-1', message_id: 'msg-7', mid: 'm7' }
    );
    const { root } = mountHtml(html);
    const fig = root.querySelector('figure.gu-media-image');
    expect(fig).not.toBeNull();
    expect(fig.classList.contains('gu-media-align-center')).toBe(true);
    expect(fig.getAttribute('data-render-key')).toBe('m7:k.0');
    expect(fig.getAttribute('data-k')).toBe('k.0');

    const frame = root.querySelector('[data-media-frame="true"]');
    expect(frame.getAttribute('style')).toContain('aspect-ratio:16 / 9');

    const img = root.querySelector('img[data-media-img="true"]');
    expect(img).not.toBeNull();
    expect(img.getAttribute('src')).toBe('https://cdn.example.org/photos/campus-full.jpg');
    expect(img.getAttribute('loading')).toBe('lazy');
    expect(img.getAttribute('decoding')).toBe('async');
    expect(img.getAttribute('width')).toBe('1200');
    expect(img.getAttribute('height')).toBe('800');

    expect(root.querySelector('[data-media-action="open-media"]')).not.toBeNull();
    expect(root.querySelector('[data-media-action="open-sources"]')).not.toBeNull();
    expect(root.querySelector('a.gu-media-source-link').getAttribute('rel')).toBe('noopener noreferrer');
  });

  test('Mode 2 (renderMediaList): left image / right text + clear source badge, prefers thumb for thumbnail and keeps src for full view', () => {
    const { resolveRef } = makeTestResolver(SAMPLE_REFS);
    const html = renderMediaList(
      [
        { ref: 'img:a1b2c3d4e5f6' },
        { ref: 'img:b2c3d4e5f601', category: 'interior' },
        { ref: 'img:missing_item', title: 'Missing Ref Item', src: 'https://evil.example/x.jpg' },
      ],
      { title: '校园建筑参考' },
      { resolveRef, session_id: 'sess-2', message_id: 'msg-8' }
    );
    const { root } = mountHtml(html);
    const listItems = root.querySelectorAll('li.gu-media-list-item');
    expect(listItems.length).toBe(3);

    // Item 0 uses thumb for <img> while keeping full src in data-media-src
    const img0 = listItems[0].querySelector('img[data-media-img="true"]');
    expect(img0.getAttribute('src')).toBe('https://cdn.example.org/photos/campus-thumb.jpg');
    expect(img0.getAttribute('loading')).toBe('lazy');
    expect(img0.getAttribute('decoding')).toBe('async');
    expect(listItems[0].getAttribute('data-media-src')).toBe('https://cdn.example.org/photos/campus-full.jpg');
    expect(listItems[0].querySelector('.gu-media-source-btn')).not.toBeNull();
    expect(listItems[0].querySelector('.gu-media-list-thumb')).not.toBeNull();
    expect(listItems[0].querySelector('.gu-media-list-body')).not.toBeNull();

    // Item 2 (unresolved) renders honest degraded thumbnail with zero <img>
    expect(listItems[2].querySelector('img')).toBeNull();
    expect(listItems[2].getAttribute('data-media-state')).toBe('unresolved');
    expect(html).not.toContain('evil.example');

    // Header has sources trigger collecting all verified refs
    const headerSources = root.querySelector('.gu-media-sources-trigger');
    expect(headerSources).not.toBeNull();
    const refs = JSON.parse(headerSources.getAttribute('data-source-refs'));
    expect(refs).toEqual(['img:a1b2c3d4e5f6', 'src:111122223333', 'img:b2c3d4e5f601', 'src:222233334444']);
  });

  test('Mode 3 (renderGallery): supports both grid and carousel layouts, thumb-first tiles & fixed aspect ratio', () => {
    const { resolveRef } = makeTestResolver(SAMPLE_REFS);
    const items = [
      { ref: 'img:a1b2c3d4e5f6' },
      { ref: 'img:b2c3d4e5f601' },
      { ref: 'img:c3d4e5f60102' },
    ];

    const gridHtml = renderGallery(items, { layout: 'grid', cols: 2, title: 'Grid View' }, { resolveRef, lang: 'en' });
    const { root: gridRoot } = mountHtml(gridHtml);
    expect(gridRoot.querySelector('.gu-media-gallery-grid')).not.toBeNull();
    expect(gridRoot.querySelector('.gu-media-grid').getAttribute('style')).toBe('--media-cols:2');
    const gridImgs = gridRoot.querySelectorAll('img[data-media-img="true"]');
    expect(gridImgs.length).toBe(3);
    expect(gridImgs[0].getAttribute('src')).toBe('https://cdn.example.org/photos/campus-thumb.jpg');
    // Item 2 has no thumbnail_url -> falls back cleanly to its verified image_url
    expect(gridImgs[2].getAttribute('src')).toBe('https://cdn.example.org/photos/lab-full.png');

    const carouselHtml = renderGallery(items, { layout: 'carousel', title: 'Carousel View' }, { resolveRef, lang: 'en' });
    const { root: carRoot } = mountHtml(carouselHtml);
    expect(carRoot.querySelector('.gu-media-gallery-carousel')).not.toBeNull();
    expect(carRoot.querySelector('[data-media-carousel-track="true"]')).not.toBeNull();
    expect(carRoot.querySelector('[data-media-action="carousel-prev"]')).not.toBeNull();
    expect(carRoot.querySelector('[data-media-action="carousel-next"]')).not.toBeNull();
  });

  test('resolveAspectMetrics clamps extreme ratios and rejects malformed CSS', () => {
    expect(resolveAspectMetrics({ aspect: '16:9' }).cssAspect).toBe('16 / 9');
    expect(resolveAspectMetrics({ width: 1200, height: 600 }).cssAspect).toBe('1200 / 600');
    expect(resolveAspectMetrics({ aspect: 'bad;color:red' }).cssAspect).toBe('16 / 10');
    const extreme = resolveAspectMetrics({ width: 5000, height: 10 });
    expect(Number(extreme.cssAspect)).toBe(4);
  });
});

// ---------- 3. Interactions, CustomEvents, Keyboard & Graceful onerror ----------
describe('VNext16 W08 · Interactions, SEAM-V16 S3 Events & Graceful Degradation', () => {
  test('click and keyboard Enter/Space dispatch mimi:media-open and mimi:sources-open with exact S3 payloads', () => {
    const { resolveRef } = makeTestResolver(SAMPLE_REFS);
    const html = renderGallery(
      [{ ref: 'img:a1b2c3d4e5f6' }, { ref: 'img:b2c3d4e5f601' }],
      { layout: 'grid', title: 'Campus' },
      { resolveRef, session_id: 's-42', message_id: 'm-99' }
    );
    const { root } = mountHtml(html);

    const domMediaEvents = [];
    const domSourceEvents = [];
    const emitted = [];

    root.addEventListener('mimi:media-open', ev => domMediaEvents.push(ev.detail));
    root.addEventListener('mimi:sources-open', ev => domSourceEvents.push(ev.detail));

    const unbind = bindMediaInteractions(root, {
      emit: (name, detail) => emitted.push({ name, detail }),
    });

    // Click second tile -> index 1 with full src and both verified items
    const triggers = root.querySelectorAll('[data-media-action="open-media"]');
    expect(triggers.length).toBe(2);
    triggers[1].dispatchEvent({ type: 'click', bubbles: true });

    expect(domMediaEvents.length).toBe(1);
    expect(domMediaEvents[0]).toEqual({
      ref: 'img:b2c3d4e5f601',
      src: 'https://cdn.example.org/photos/library-full.jpg',
      thumb: 'https://cdn.example.org/photos/library-thumb.jpg',
      caption: 'Reading hall with daylight',
      title: 'Library Atrium',
      source_ref: 'src:222233334444',
      source_url: 'https://library.example.org/interior',
      session_id: 's-42',
      message_id: 'm-99',
      index: 1,
      items: [
        {
          ref: 'img:a1b2c3d4e5f6',
          src: 'https://cdn.example.org/photos/campus-full.jpg',
          thumb: 'https://cdn.example.org/photos/campus-thumb.jpg',
          caption: 'Main campus entrance view',
          title: 'CUHK Gate',
          source_ref: 'src:111122223333',
          source_url: 'https://www.example.org/campus/tour',
        },
        {
          ref: 'img:b2c3d4e5f601',
          src: 'https://cdn.example.org/photos/library-full.jpg',
          thumb: 'https://cdn.example.org/photos/library-thumb.jpg',
          caption: 'Reading hall with daylight',
          title: 'Library Atrium',
          source_ref: 'src:222233334444',
          source_url: 'https://library.example.org/interior',
        },
      ],
    });
    expect(emitted[0]).toEqual({ name: 'mimi:media-open', detail: domMediaEvents[0] });

    // Keyboard Enter on tile 0 trigger
    let enterPrevented = false;
    triggers[0].dispatchEvent({
      type: 'keydown',
      key: 'Enter',
      bubbles: true,
      preventDefault: () => { enterPrevented = true; },
    });
    expect(enterPrevented).toBe(true);
    expect(domMediaEvents.length).toBe(2);
    expect(domMediaEvents[1].index).toBe(0);
    expect(domMediaEvents[1].ref).toBe('img:a1b2c3d4e5f6');

    // Keyboard Space on source badge button
    const sourceBtn = root.querySelectorAll('[data-media-action="open-sources"]')[1];
    let spacePrevented = false;
    sourceBtn.dispatchEvent({
      type: 'keydown',
      key: ' ',
      bubbles: true,
      preventDefault: () => { spacePrevented = true; },
    });
    expect(spacePrevented).toBe(true);
    expect(domSourceEvents.length).toBe(1);
    expect(domSourceEvents[0]).toEqual({
      refs: ['img:a1b2c3d4e5f6', 'src:111122223333'],
      session_id: 's-42',
      message_id: 'm-99',
      focus_ref: 'src:111122223333',
    });

    // Unbind stops all future dispatches
    unbind();
    triggers[0].dispatchEvent({ type: 'click', bubbles: true });
    expect(domMediaEvents.length).toBe(2);
  });

  test('graceful onerror degradation preserves caption & source link, never swaps img.src, and disables broken lightbox', () => {
    const { resolveRef } = makeTestResolver(SAMPLE_REFS);
    const html = renderImage(
      { ref: 'img:a1b2c3d4e5f6' },
      { resolveRef, session_id: 's-err', message_id: 'm-err' }
    );
    const { root } = mountHtml(html);

    const mediaOpened = [];
    const sourcesOpened = [];
    root.addEventListener('mimi:media-open', ev => mediaOpened.push(ev.detail));
    root.addEventListener('mimi:sources-open', ev => sourcesOpened.push(ev.detail));

    bindMediaInteractions(root, {});

    const img = root.querySelector('img[data-media-img="true"]');
    const originalSrc = img.getAttribute('src');
    const frame = root.querySelector('[data-media-frame="true"]');
    const errorSlot = root.querySelector('[data-media-error-slot="true"]');
    const trigger = root.querySelector('[data-media-action="open-media"]');

    expect(errorSlot.hidden).toBe(true);

    // Simulate non-bubbling <img> error event (caught via capture listener)
    img.dispatchEvent({ type: 'error', bubbles: false });

    // Image src NEVER silently swapped
    expect(img.getAttribute('src')).toBe(originalSrc);
    expect(img.hidden).toBe(true);
    expect(frame.getAttribute('data-media-state')).toBe('load-error');
    expect(frame.classList.contains('is-degraded')).toBe(true);
    // Aspect-ratio preserved -> zero layout shift
    expect(frame.getAttribute('style')).toContain('aspect-ratio:1200 / 800');
    expect(errorSlot.hidden).toBe(false);
    expect(trigger.disabled).toBe(true);

    // Clicking disabled trigger does not emit mimi:media-open
    trigger.dispatchEvent({ type: 'click', bubbles: true });
    expect(mediaOpened.length).toBe(0);

    // Caption & verified source link + source panel trigger remain intact and working
    expect(root.querySelector('.gu-media-caption').textContent).toBe('Main campus entrance view');
    const sourceLink = root.querySelector('a.gu-media-source-link');
    expect(sourceLink).not.toBeNull();
    expect(sourceLink.getAttribute('href')).toBe('https://www.example.org/campus/tour');

    const sourceBtn = root.querySelector('[data-media-action="open-sources"]');
    sourceBtn.dispatchEvent({ type: 'click', bubbles: true });
    expect(sourcesOpened.length).toBe(1);
    expect(sourcesOpened[0].focus_ref).toBe('src:111122223333');
  });

  test('reconciles pre-failed and pre-loaded images on bind and supports carousel navigation with reduced-motion', () => {
    const { resolveRef } = makeTestResolver(SAMPLE_REFS);
    const html = renderGallery(
      [{ ref: 'img:a1b2c3d4e5f6' }, { ref: 'img:b2c3d4e5f601' }],
      { layout: 'carousel' },
      { resolveRef }
    );
    const { root } = mountHtml(html, { reducedMotion: true });
    const imgs = root.querySelectorAll('img[data-media-img="true"]');
    // Simulate first image already failed before bind, second already loaded
    imgs[0].complete = true;
    imgs[0].naturalWidth = 0;
    imgs[1].complete = true;
    imgs[1].naturalWidth = 640;

    bindMediaInteractions(root, {});

    const frames = root.querySelectorAll('[data-media-frame="true"]');
    expect(frames[0].getAttribute('data-media-state')).toBe('load-error');
    expect(frames[1].getAttribute('data-media-loaded')).toBe('true');

    // Carousel next button & ArrowRight respect prefers-reduced-motion ('auto')
    const track = root.querySelector('[data-media-carousel-track="true"]');
    const nextBtn = root.querySelector('[data-media-action="carousel-next"]');
    nextBtn.dispatchEvent({ type: 'click', bubbles: true });
    expect(track.scrollCalls.length).toBe(1);
    expect(track.scrollCalls[0].behavior).toBe('auto');
    expect(track.scrollCalls[0].left).toBeGreaterThan(0);

    track.dispatchEvent({ type: 'keydown', key: 'ArrowLeft', bubbles: true });
    expect(track.scrollCalls.length).toBe(2);
    expect(track.scrollCalls[1].left).toBeLessThan(0);
  });
});

// ---------- 4. CSS Visual Baseline & NOTICE Verification ----------
describe('VNext16 W08 · Stylesheet (Liquid Glass, OLED Dark, 390/520px, Reduced Motion) & NOTICE', () => {
  test('media.css supports Liquid Glass, OLED pure black dark mode, 520px/390px narrow viewports, focus-visible & reduced-motion', () => {
    const css = fs.readFileSync(path.join(MEDIA_DIR, 'media.css'), 'utf8');
    expect(css).toContain('backdrop-filter');
    expect(css).toContain('-webkit-backdrop-filter');
    expect(css).toContain(':root[data-theme="dark"]');
    expect(css).toContain('#000000');
    expect(css).toContain('@media (prefers-color-scheme: dark)');
    expect(css).toContain('@media (max-width: 520px)');
    expect(css).toContain('@media (max-width: 390px)');
    expect(css).toContain('@media (prefers-reduced-motion: reduce)');
    expect(css).toContain(':focus-visible');
    expect(css).toContain('@media (pointer: coarse)');
    expect(css).toContain('aspect-ratio:');
    expect(css).toContain('scroll-snap-type: x mandatory');
  });

  test('NOTICE.md documents upstream design inspiration and zero copied runtime code', () => {
    const notice = fs.readFileSync(path.join(MEDIA_DIR, 'NOTICE.md'), 'utf8');
    expect(notice).toMatch(/tool-ui/i);
    expect(notice).toMatch(/open-intelligent-ui/i);
    expect(notice).toMatch(/zero|none/i);
  });
});
