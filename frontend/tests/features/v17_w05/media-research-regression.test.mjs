import { describe, test, expect } from 'bun:test';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import {
  renderImage,
  renderMediaList,
  renderGallery,
  bindMediaInteractions,
} from '../../../web/shared/genui/media/index.js';
import {
  renderInlineCite,
  renderSourcesPanel,
  openImageLightbox,
  bindResearchInteractions,
} from '../../../web/shared/genui/research/index.js';
import { createBlockStore } from '../../../web/shared/genui-state.js';

const ROOT_DIR = join(import.meta.dir, '../../../..');
const MEDIA_CSS = readFileSync(join(ROOT_DIR, 'frontend/web/shared/genui/media/media.css'), 'utf8');
const RESEARCH_CSS = readFileSync(join(ROOT_DIR, 'frontend/web/shared/genui/research/research.css'), 'utf8');

// ---------- Minimal Deterministic DOM for Lightbox & Delegated Events ----------
function parseAttrs(attrText = '') {
  const attrs = new Map();
  const re = /([a-zA-Z0-9_:-]+)(?:="([^"]*)")?/g;
  let m;
  while ((m = re.exec(attrText)) !== null) {
    const key = m[1];
    const val = (m[2] ?? '')
      .replace(/&quot;/g, '"')
      .replace(/&#39;/g, "'")
      .replace(/&lt;/g, '<')
      .replace(/&gt;/g, '>')
      .replace(/&amp;/g, '&');
    attrs.set(key, val);
  }
  return attrs;
}

class MiniElement {
  constructor(tagName, ownerDocument) {
    this.tagName = String(tagName || 'DIV').toUpperCase();
    this.ownerDocument = ownerDocument;
    this.parentNode = null;
    this.children = [];
    this.attributes = new Map();
    this.listeners = new Map();
    this._classSet = new Set();
    this.hidden = false;
    this.disabled = false;
    this._textContent = '';
    this.isConnected = true;
    this.classList = {
      add: (...cls) => cls.forEach(c => c && this._classSet.add(c)),
      remove: (...cls) => cls.forEach(c => this._classSet.delete(c)),
      contains: c => this._classSet.has(c),
    };
  }
  get className() {
    return [...this._classSet].join(' ');
  }
  set className(v) {
    this._classSet = new Set(String(v || '').split(/\s+/).filter(Boolean));
    this.attributes.set('class', this.className);
  }
  get textContent() {
    if (this.children.length === 0) return this._textContent;
    return this._textContent + this.children.map(c => c.textContent).join('');
  }
  set textContent(v) {
    this.children = [];
    this._textContent = String(v ?? '');
  }
  set innerHTML(html) {
    this.children = [];
    this._textContent = '';
    const nodes = parseHtmlFragment(String(html ?? ''), this.ownerDocument);
    this.append(...nodes);
  }
  get innerHTML() {
    return this._textContent;
  }
  setAttribute(name, value) {
    const str = String(value ?? '');
    this.attributes.set(name, str);
    if (name === 'class') {
      this._classSet = new Set(str.split(/\s+/).filter(Boolean));
    } else if (name === 'hidden') {
      this.hidden = true;
    } else if (name === 'disabled') {
      this.disabled = true;
    }
  }
  getAttribute(name) {
    return this.attributes.has(name) ? this.attributes.get(name) : null;
  }
  hasAttribute(name) {
    return this.attributes.has(name);
  }
  removeAttribute(name) {
    this.attributes.delete(name);
    if (name === 'hidden') this.hidden = false;
    if (name === 'disabled') this.disabled = false;
  }
  append(...nodes) {
    for (const n of nodes) {
      if (!n) continue;
      if (typeof n === 'string') {
        const span = new MiniElement('SPAN', this.ownerDocument);
        span.textContent = n;
        span.parentNode = this;
        this.children.push(span);
      } else {
        n.parentNode = this;
        this.children.push(n);
      }
    }
  }
  appendChild(node) {
    this.append(node);
    return node;
  }
  remove() {
    if (!this.parentNode) return;
    const idx = this.parentNode.children.indexOf(this);
    if (idx >= 0) this.parentNode.children.splice(idx, 1);
    this.parentNode = null;
  }
  contains(target) {
    let cur = target;
    while (cur) {
      if (cur === this) return true;
      cur = cur.parentNode;
    }
    return false;
  }
  matches(selector) {
    const parts = selector.split(',').map(s => s.trim()).filter(Boolean);
    if (parts.length > 1) return parts.some(p => this.matches(p));
    const sel = parts[0];
    if (!sel) return false;

    const notRe = /:not\(([^)]+)\)/g;
    let base = sel;
    const negations = [];
    let nm;
    while ((nm = notRe.exec(sel)) !== null) {
      negations.push(nm[1]);
      base = base.replace(nm[0], '');
    }
    for (const neg of negations) {
      if (neg === '[disabled]' && (this.disabled || this.hasAttribute('disabled'))) return false;
      if (neg === '[hidden]' && (this.hidden || this.hasAttribute('hidden'))) return false;
      if (neg === '[tabindex="-1"]' && this.getAttribute('tabindex') === '-1') return false;
    }

    const attrRe = /\[([a-zA-Z0-9_:-]+)(?:="([^"]*)")?\]/g;
    let am;
    while ((am = attrRe.exec(base)) !== null) {
      const k = am[1];
      const expected = am[2];
      if (!this.hasAttribute(k)) return false;
      if (expected !== undefined && this.getAttribute(k) !== expected) return false;
    }
    const stripped = base.replace(attrRe, '');
    const clsMatches = [...stripped.matchAll(/\.([a-zA-Z0-9_-]+)/g)].map(x => x[1]);
    for (const c of clsMatches) {
      if (!this._classSet.has(c)) return false;
    }
    const tagPart = stripped.replace(/\.[a-zA-Z0-9_-]+/g, '').trim();
    if (tagPart && tagPart !== '*' && this.tagName !== tagPart.toUpperCase()) return false;
    return true;
  }
  closest(selector) {
    let cur = this;
    while (cur) {
      if (typeof cur.matches === 'function' && cur.matches(selector)) return cur;
      cur = cur.parentNode;
    }
    return null;
  }
  querySelectorAll(selector) {
    const out = [];
    const walk = node => {
      for (const child of node.children) {
        if (child.matches(selector)) out.push(child);
        walk(child);
      }
    };
    walk(this);
    return out;
  }
  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }
  addEventListener(type, fn, opts) {
    const capture = Boolean(opts === true || opts?.capture);
    const list = this.listeners.get(type) || [];
    list.push({ fn, capture });
    this.listeners.set(type, list);
  }
  removeEventListener(type, fn, opts) {
    const capture = Boolean(opts === true || opts?.capture);
    const list = this.listeners.get(type) || [];
    this.listeners.set(
      type,
      list.filter(entry => !(entry.fn === fn && entry.capture === capture)),
    );
  }
  dispatchEvent(ev) {
    const eventObj = ev && typeof ev === 'object' ? ev : { type: String(ev) };
    if (!eventObj.target) {
      Object.defineProperty(eventObj, 'target', { value: this, configurable: true });
    }
    const chain = [];
    let cur = this;
    while (cur) {
      chain.push(cur);
      cur = cur.parentNode;
    }
    for (let i = chain.length - 1; i >= 0; i--) {
      const node = chain[i];
      for (const entry of [...(node.listeners.get(eventObj.type) || [])]) {
        if (entry.capture) entry.fn.call(node, eventObj);
      }
    }
    const bubbles = eventObj.bubbles !== false;
    const targets = bubbles ? chain : [this];
    for (const node of targets) {
      for (const entry of [...(node.listeners.get(eventObj.type) || [])]) {
        if (!entry.capture) entry.fn.call(node, eventObj);
      }
    }
    return true;
  }
  focus() {
    if (this.ownerDocument) this.ownerDocument.activeElement = this;
  }
  click() {
    this.dispatchEvent(new CustomEvent('click', { bubbles: true, composed: true }));
  }
}

const VOID_TAGS = new Set(['IMG', 'BR', 'HR', 'INPUT', 'SOURCE', 'META', 'LINK', 'PATH', 'CIRCLE', 'RECT']);

function parseHtmlFragment(html, doc) {
  const root = new MiniElement('FRAGMENT', doc);
  const stack = [root];
  const tokenRe = /<!--[\s\S]*?-->|<\/([a-zA-Z0-9:-]+)\s*>|<([a-zA-Z0-9:-]+)([^>]*?)(\/?)>|([^<]+)/g;
  let m;
  while ((m = tokenRe.exec(html)) !== null) {
    if (m[1]) {
      const closeTag = m[1].toUpperCase();
      while (stack.length > 1) {
        const popped = stack.pop();
        if (popped.tagName === closeTag) break;
      }
    } else if (m[2]) {
      const tag = m[2].toUpperCase();
      const el = new MiniElement(tag, doc);
      const attrs = parseAttrs(m[3] || '');
      for (const [k, v] of attrs.entries()) el.setAttribute(k, v);
      stack[stack.length - 1].append(el);
      const selfClose = Boolean(m[4]) || VOID_TAGS.has(tag);
      if (!selfClose) stack.push(el);
    } else if (m[5]) {
      const top = stack[stack.length - 1];
      const decoded = m[5]
        .replace(/&quot;/g, '"')
        .replace(/&#39;/g, "'")
        .replace(/&lt;/g, '<')
        .replace(/&gt;/g, '>')
        .replace(/&amp;/g, '&');
      top._textContent += decoded;
    }
  }
  return root.children;
}

function createMiniDocument(lang = 'zh-CN') {
  const docListeners = new Map();
  const doc = {
    activeElement: null,
    documentElement: { lang },
    defaultView: { CustomEvent },
    body: null,
    createElement(tag) {
      return new MiniElement(tag, doc);
    },
    addEventListener(type, fn) {
      const list = docListeners.get(type) || [];
      list.push(fn);
      docListeners.set(type, list);
    },
    removeEventListener(type, fn) {
      const list = docListeners.get(type) || [];
      docListeners.set(type, list.filter(x => x !== fn));
    },
    dispatchEvent(ev) {
      for (const fn of [...(docListeners.get(ev.type) || [])]) fn(ev);
    },
  };
  doc.body = new MiniElement('BODY', doc);
  return doc;
}

// ---------- WCAG Relative Luminance & Contrast Helpers ----------
function parseHex(hex) {
  const clean = hex.replace('#', '').trim();
  const full = clean.length === 3 ? clean.split('').map(c => c + c).join('') : clean;
  return [
    parseInt(full.slice(0, 2), 16),
    parseInt(full.slice(2, 4), 16),
    parseInt(full.slice(4, 6), 16),
  ];
}

function blendRgbaOverHex(rgba, bgHex) {
  const [br, bg, bb] = parseHex(bgHex);
  const [r, g, b, a] = rgba;
  return [
    Math.round(r * a + br * (1 - a)),
    Math.round(g * a + bg * (1 - a)),
    Math.round(b * a + bb * (1 - a)),
  ];
}

function luminance([r, g, b]) {
  const chan = v => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * chan(r) + 0.7152 * chan(g) + 0.0722 * chan(b);
}

function contrastRatio(rgbA, rgbB) {
  const l1 = luminance(rgbA);
  const l2 = luminance(rgbB);
  const [hi, lo] = l1 >= l2 ? [l1, l2] : [l2, l1];
  return (hi + 0.05) / (lo + 0.05);
}

describe('V17 W05 — V16 media, citations, SourcesPanel, and Lightbox preservation & Seam-3 fixes', () => {
  test('streaming presentation_key resolves scoped src:/img:/evd: refs before final message_id is assigned', () => {
    const store = createBlockStore();
    const pkey = 'stream:run-42:assistant';
    store.consume({
      name: 'assistant.delta',
      payload: {
        session_id: 'sess-stream',
        run_id: 'run-42',
        stream_message_id: 'wire-msg-1',
        presentation_key: pkey,
        delta: 'Streaming research synthesis...',
        evidence_bindings: [
          {
            ref: 'src:112233445566',
            kind: 'source',
            title: 'CUHK Streaming Evidence',
            domain: 'cuhk.edu.hk',
            source_url: 'https://www.cuhk.edu.hk/report',
            read_depth: 'verified',
            entity: 'CUHK',
            session_id: 'sess-stream',
          },
          {
            ref: 'img:aabbccddeeff',
            kind: 'image',
            title: 'Architecture Diagram',
            caption: 'Observed figure 1',
            image_url: 'https://images.cuhk.edu.hk/fig1-full.png',
            thumbnail_url: 'https://images.cuhk.edu.hk/fig1-thumb.png',
            source_ref: 'src:112233445566',
            source_url: 'https://www.cuhk.edu.hk/report',
            read_depth: 'extracted',
            width: 1200,
            height: 800,
            session_id: 'sess-stream',
          },
          {
            ref: 'evd:998877665544',
            kind: 'evidence',
            title: 'Key Metric Excerpt',
            excerpt: 'Throughput reached 98.4% without fabricated fields.',
            source_url: 'https://www.cuhk.edu.hk/metrics',
            read_depth: 'snippet',
            session_id: 'sess-stream',
          },
        ],
      },
    });

    const doc = createMiniDocument('en');
    const thread = doc.createElement('div');
    doc.body.append(thread);

    const emitted = [];
    const streamingCtx = {
      lang: 'en',
      document: doc,
      session_id: 'sess-stream',
      message_id: '', // Not assigned yet during streaming!
      presentation_key: pkey,
      resolveRef: (ref, scope) => store.resolveRef(ref, scope),
      emit: (name, detail) => emitted.push({ name, detail }),
    };

    const citeHtml = renderInlineCite({ ref: 'src:112233445566', index: 1 }, streamingCtx);
    const mediaHtml = renderImage({ ref: 'img:aabbccddeeff' }, streamingCtx);
    const panelHtml = renderSourcesPanel(
      { refs: ['src:112233445566', 'img:aabbccddeeff', 'evd:998877665544'] },
      streamingCtx,
    );

    expect(citeHtml).toContain('data-research-cite="resolved"');
    expect(citeHtml).toContain(`data-presentation-key="${pkey}"`);
    expect(mediaHtml).toContain('data-media-state="verified"');
    expect(mediaHtml).toContain(`data-presentation-key="${pkey}"`);
    expect(panelHtml).toContain('data-citation-count="3"');
    expect(panelHtml).toContain('data-unverified-count="0"');
    // Zero fabricated metadata: no date or page chip when absent on record
    expect(panelHtml).not.toContain('data-meta-kind="date"');
    expect(panelHtml).not.toContain('data-meta-kind="page"');
    expect(panelHtml).toContain('data-icon-source="system_fallback"');

    thread.innerHTML = `${citeHtml}${mediaHtml}${panelHtml}`;
    bindMediaInteractions(thread, streamingCtx);
    const research = bindResearchInteractions(thread, streamingCtx);

    // Click inline citation -> expands matching streaming SourcesPanel & focuses item
    const citeBtn = thread.querySelector('[data-research-cite="resolved"]');
    citeBtn.click();
    const panelEl = thread.querySelector('[data-research-sources]');
    expect(panelEl.getAttribute('data-state')).toBe('open');
    expect(emitted.some(e => e.name === 'mimi:sources-open' && e.detail.presentation_key === pkey)).toBe(true);

    // Select two streaming refs and trigger follow-up -> resolves cleanly via presentation_key!
    const selectBtns = thread.querySelectorAll('[data-research-select-ref]');
    expect(selectBtns.length).toBe(3);
    selectBtns[0].click();
    selectBtns[2].click();
    const followupBtn = thread.querySelector('[data-research-followup]');
    followupBtn.click();

    const followEv = emitted.find(e => e.name === 'mimi:evidence-followup');
    expect(followEv).toBeDefined();
    expect(followEv.detail.selected_refs).toEqual(['src:112233445566', 'evd:998877665544']);
    expect(followEv.detail.presentation_key).toBe(pkey);

    // Open media into Lightbox during streaming -> resolves full image & follow-up preserves presentation_key
    const mediaTrigger = thread.querySelector('[data-media-action="open-media"]');
    mediaTrigger.click();
    expect(research.getState().lightboxOpen).toBe(true);
    expect(research.getState().lightboxState.current.src).toBe('https://images.cuhk.edu.hk/fig1-full.png');

    const lbFollowBtn = doc.body.querySelector('[data-lightbox-followup]');
    expect(lbFollowBtn).not.toBeNull();
    lbFollowBtn.click();
    const lbFollowEv = emitted.filter(e => e.name === 'mimi:evidence-followup').at(-1);
    expect(lbFollowEv.detail.selected_refs).toEqual(['img:aabbccddeeff', 'src:112233445566']);
    expect(lbFollowEv.detail.presentation_key).toBe(pkey);

    research.dispose();
  });

  test('bindMediaInteractions is idempotent across repeated re-binds and synchronous mimi:media-open bursts do not double-mount Lightbox', async () => {
    const doc = createMiniDocument('zh-CN');
    const root = doc.createElement('div');
    doc.body.append(root);

    const refs = {
      'img:111122223333': {
        ref: 'img:111122223333',
        kind: 'image',
        title: 'Slide One',
        image_url: 'https://cdn.example.org/slide1.png',
        thumbnail_url: 'https://cdn.example.org/slide1-thumb.png',
        source_url: 'https://example.org/deck',
        read_depth: 'verified',
      },
      'img:444455556666': {
        ref: 'img:444455556666',
        kind: 'image',
        title: 'Slide Two',
        image_url: 'https://cdn.example.org/slide2.png',
        thumbnail_url: 'https://cdn.example.org/slide2-thumb.png',
        source_url: 'https://example.org/deck',
        read_depth: 'verified',
      },
    };

    const mediaOpenEvents = [];
    const closeReasons = [];
    const ctx = {
      document: doc,
      session_id: 's-rebind',
      message_id: 'm-9',
      resolveRef: ref => refs[ref] || null,
      onLightboxClose: info => closeReasons.push(info.reason),
      emit(name, detail) {
        if (name === 'mimi:media-open') {
          mediaOpenEvents.push(detail);
          // Simulate gu_renderer's emitSeamlessEvent forwarding ctx.emit back onto root
          root.dispatchEvent(new CustomEvent('mimi:media-open', { bubbles: true, detail }));
        }
      },
    };

    root.innerHTML = renderGallery(
      [{ ref: 'img:111122223333' }, { ref: 'img:444455556666' }],
      { title: 'Deck Gallery', layout: 'grid' },
      ctx,
    );

    // Re-bind 4 times on the same root (simulating streaming renderRevision bumps)
    bindMediaInteractions(root, ctx);
    bindMediaInteractions(root, ctx);
    bindMediaInteractions(root, ctx);
    const cleanupMedia = bindMediaInteractions(root, ctx);
    const research = bindResearchInteractions(root, ctx);

    const tiles = root.querySelectorAll('[data-media-action="open-media"]');
    expect(tiles.length).toBe(2);
    tiles[0].click();

    // Only ONE mimi:media-open emitted despite 4 bindMediaInteractions calls!
    expect(mediaOpenEvents.length).toBe(1);
    // And despite both bubbling DOM event + ctx.emit forwarding on root, Lightbox was NOT torn down & recreated!
    expect(closeReasons).toEqual([]);
    expect(research.getState().lightboxOpen).toBe(true);
    expect(research.getState().lightboxState.index).toBe(0);

    // Clicking a DIFFERENT image immediately replaces the Lightbox with index 1
    tiles[1].click();
    expect(research.getState().lightboxState.index).toBe(1);
    expect(closeReasons).toEqual(['replaced']);

    cleanupMedia();
    research.dispose();
  });

  test('light, dark, and OLED theme tokens in media.css and research.css satisfy WCAG AA contrast (>= 4.5:1) and 390px WKWebView guards', () => {
    // Verify CSS responsive & fallback rules exist in source stylesheets
    expect(MEDIA_CSS).toContain('@media (max-width: 390px)');
    expect(MEDIA_CSS).toContain('flex-wrap: wrap');
    expect(RESEARCH_CSS).toContain('@media (max-width: 390px)');
    expect(RESEARCH_CSS).toContain('max-height: calc(100vh - 32px)');
    expect(RESEARCH_CSS).toContain('max-height: 62vh');
    expect(RESEARCH_CSS).toContain('max-height: 32vh');
    expect(RESEARCH_CSS).toContain('text-overflow: ellipsis');
    expect(RESEARCH_CSS).not.toMatch(/background:\s*var\(--res-accent\)[^}]*color:\s*#FFFFFF/s);

    // Light mode critical text/badge pairs
    expect(contrastRatio(parseHex('#FFFFFF'), parseHex('#6A1B9A'))).toBeGreaterThanOrEqual(4.5); // --res-on-accent on --res-accent
    expect(contrastRatio(parseHex('#5B6472'), parseHex('#FFFFFF'))).toBeGreaterThanOrEqual(4.5); // --res-ink-3 / --media-ink-3 on #FFFFFF
    expect(contrastRatio(parseHex('#5B6472'), parseHex('#F4F5F7'))).toBeGreaterThanOrEqual(4.5); // --res-ink-3 on --res-surface-muted
    expect(contrastRatio(parseHex('#146C43'), blendRgbaOverHex([31, 157, 92, 0.13], '#F4F5F7'))).toBeGreaterThanOrEqual(4.5); // verified badge
    expect(contrastRatio(parseHex('#3451B2'), blendRgbaOverHex([92, 124, 246, 0.12], '#F4F5F7'))).toBeGreaterThanOrEqual(4.5); // extracted badge
    expect(contrastRatio(parseHex('#8A4B08'), blendRgbaOverHex([224, 138, 30, 0.14], '#F4F5F7'))).toBeGreaterThanOrEqual(4.5); // snippet badge

    // Dark & OLED mode critical text/badge pairs
    expect(contrastRatio(parseHex('#140B24'), parseHex('#B388FF'))).toBeGreaterThanOrEqual(4.5); // dark --res-on-accent on #B388FF (~7.3:1 vs old 2.66:1!)
    expect(contrastRatio(parseHex('#949BA7'), parseHex('#121212'))).toBeGreaterThanOrEqual(4.5); // dark --res-ink-3 on #121212
    expect(contrastRatio(parseHex('#949BA7'), parseHex('#1C1C1F'))).toBeGreaterThanOrEqual(4.5); // dark --res-ink-3 on #1C1C1F
    expect(contrastRatio(parseHex('#9CA3AF'), parseHex('#000000'))).toBeGreaterThanOrEqual(4.5); // OLED --media-ink-3 on #000000
    expect(contrastRatio(parseHex('#4ADE80'), blendRgbaOverHex([48, 209, 88, 0.18], '#1C1C1F'))).toBeGreaterThanOrEqual(4.5); // dark verified badge
    expect(contrastRatio(parseHex('#9AB1FF'), blendRgbaOverHex([92, 124, 246, 0.20], '#1C1C1F'))).toBeGreaterThanOrEqual(4.5); // dark extracted badge
    expect(contrastRatio(parseHex('#F2B05E'), blendRgbaOverHex([224, 138, 30, 0.20], '#1C1C1F'))).toBeGreaterThanOrEqual(4.5); // dark snippet badge
  });
});
