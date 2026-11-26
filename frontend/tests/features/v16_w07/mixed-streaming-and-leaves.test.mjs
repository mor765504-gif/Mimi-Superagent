import test from 'node:test';
import assert from 'node:assert/strict';
import { GU_CAT, CATALOG_VERSION } from '../../../web/shared/genui/catalog.js';
import { createBlockStore } from '../../../web/shared/genui-state.js';
import { compileBlock } from '../../../web/shared/genui/blocks.js';
import {
  V16_FALLBACK_TAGS,
  setGenuiLeaves,
  guMorph,
  guMorphWork,
} from '../../../web/shared/genui/renderer.js';
import guRenderer, { getRenderer } from '../../../web/features/gu_renderer/feature.js';

const V16_REFS = {
  'img:aaa111bbb222': {
    ref: 'img:aaa111bbb222',
    image_url: 'https://cdn.example.com/hotel-full.jpg',
    thumbnail_url: 'https://cdn.example.com/hotel-thumb.jpg',
    alt: 'Hotel Exterior',
    caption: 'South facade at dusk',
    title: 'Grand Hotel',
    source_ref: 'src:ccc333ddd444',
    source_url: 'https://hotel.example.com/gallery',
    width: 1200,
    height: 800,
    status: 'active',
  },
  'src:ccc333ddd444': {
    ref: 'src:ccc333ddd444',
    title: 'Hotel Official Site',
    source_url: 'https://hotel.example.com/gallery',
    read_depth: 'extracted',
    status: 'active',
  },
};

function completeMixed(store, content, extra = {}) {
  let seq = 0;
  const send = (name, payload = {}) => store.consume({
    name,
    payload: {
      session_id: 's1',
      origin_session_id: 's1',
      run_id: 'r1',
      message_id: 'm1',
      native_message_id: 'm1',
      native_identity: 'verified',
      seq: ++seq,
      ...extra,
      ...payload,
    },
  });
  send('assistant.completed', { content });
  send('run.completed');
  return store.snapshot('s1', 'm1');
}

test('catalog.js carries all 16 original + 9 additive V16 tags cleanly (25 total)', () => {
  assert.equal(Object.keys(GU_CAT).length, 25);
  assert.equal(CATALOG_VERSION, 'mimi-ui/1');
  assert.deepEqual(
    Object.keys(V16_FALLBACK_TAGS).sort(),
    ['Artifact', 'Cite', 'Gallery', 'GithubCard', 'Image', 'MediaItem', 'MediaList', 'Sources', 'ToolCard']
  );

  const markup = [
    '<Card title="V16 Showcase">',
    '  <Image ref="img:aaa111bbb222" caption="Facade" align="center" />',
    '  <MediaList title="Photos">',
    '    <MediaItem ref="img:aaa111bbb222" title="Exterior" source="Official" />',
    '  </MediaList>',
    '  <Gallery title="Grid" layout="grid" cols="2">',
    '    <MediaItem ref="img:aaa111bbb222" title="Shot 1" />',
    '  </Gallery>',
    '  <Cite ref="src:ccc333ddd444" label="Source 1" />',
    '  <Sources title="References" refs="src:ccc333ddd444" />',
    '  <Artifact name="report.pdf" mime="application/pdf" status="ready" version="v1" bytes="2048" preview_url="/api/materials/mat1/preview" />',
    '  <GithubCard kind="pr" repo="org/repo" number="42" title="Fix streaming" status="open" branch="feat/w07" url="https://github.com/org/repo/pull/42" summary="Safe markdown + leaves" />',
    '  <ToolCard template="metrics" title="Latency" status="ok" data=\'{"p50":"12ms","p95":"28ms"}\' />',
    '</Card>',
  ].join('\n');

  const compiled = compileBlock(
    {
      raw_markup: markup,
      session_id: 's1',
      message_id: 'm1',
      block_id: 'ui_0',
      state_revision: 0,
      catalog_version: CATALOG_VERSION,
      status: 'complete',
      closed: true,
      native_identity: 'verified',
    },
    null,
    { resolveRef: ref => V16_REFS[ref] || null }
  );

  assert.equal(compiled.valid, true, compiled.diagnostics.join('; '));
  assert.equal(compiled.actions_enabled, true);
  assert.deepEqual(compiled.diagnostics, []);
  assert.match(compiled.html, /class="gu-image"/);
  assert.match(compiled.html, /class="gu-media-list"/);
  assert.match(compiled.html, /class="gu-gallery"/);
  assert.match(compiled.html, /class="gu-cite"/);
  assert.match(compiled.html, /class="gu-sources"/);
  assert.match(compiled.html, /class="gu-artifact"/);
  assert.match(compiled.html, /class="gu-github-card"/);
  assert.match(compiled.html, /class="gu-tool-card"/);
  assert.match(compiled.html, /2\.0 KB/);
  assert.match(compiled.html, /p50/);

  // Plain-text fallback stays readable for enterprise channels.
  assert.match(compiled.plain_text, /\[图片\]/);
  assert.match(compiled.plain_text, /\[文件\] report\.pdf/);
  assert.match(compiled.plain_text, /\[GitHub pr\] org\/repo#42 Fix streaming/);
  assert.match(compiled.plain_text, /\[Latency · ok\]/);
});

test('custom catalog injection and injectable leaves work via ctx/options and setGenuiLeaves without mutating catalog.js', () => {
  const calls = [];
  const leaves = {
    media: {
      renderImage: (props) => { calls.push(['media.renderImage', props.ref]); return `<figure class="custom-w08">${props.alt}</figure>`; },
      renderMediaList: (items, props) => { calls.push(['media.renderMediaList', items.length]); return `<div class="custom-w08-list">${props.title}</div>`; },
      renderGallery: (items, props) => { calls.push(['media.renderGallery', items.length, props.layout]); return `<div class="custom-w08-gallery">${props.title}</div>`; },
    },
    artifacts: {
      renderArtifactCard: (props) => { calls.push(['artifacts.renderArtifactCard', props.name]); return `<div class="custom-w09-art">${props.name}</div>`; },
      renderGithubCard: (props) => { calls.push(['artifacts.renderGithubCard', props.repo]); return `<div class="custom-w09-gh">${props.title}</div>`; },
    },
    templates: {
      renderToolTemplate: (props) => { calls.push(['templates.renderToolTemplate', props.template]); return `<div class="custom-w10-tool">${props.title}</div>`; },
    },
    research: {
      renderInlineCite: (props) => { calls.push(['research.renderInlineCite', props.ref]); return `<button class="custom-w11-cite">${props.label}</button>`; },
      renderSourcesPanel: (props) => { calls.push(['research.renderSourcesPanel', props.refs.length]); return `<aside class="custom-w11-sources">${props.title}</aside>`; },
    },
  };

  setGenuiLeaves(leaves, ref => V16_REFS[ref] || null);
  try {
    const store = createBlockStore();
    const content = [
      '```mimi-ui',
      '<Card>',
      '<Image ref="img:aaa111bbb222" />',
      '<MediaList title="ML"><MediaItem ref="img:aaa111bbb222" /></MediaList>',
      '<Gallery title="GAL" layout="carousel"><MediaItem ref="img:aaa111bbb222" /></Gallery>',
      '<Cite ref="src:ccc333ddd444" label="C1" />',
      '<Sources title="SRC" refs="src:ccc333ddd444" />',
      '<Artifact name="spec.md" />',
      '<GithubCard kind="repo" repo="a/b" title="Repo" />',
      '<ToolCard template="inbox" title="Inbox" />',
      '</Card>',
      '```',
    ].join('\n');

    const record = completeMixed(store, content);
    const html = record.blocks[0].html;
    assert.match(html, /custom-w08/);
    assert.match(html, /custom-w08-list/);
    assert.match(html, /custom-w08-gallery/);
    assert.match(html, /custom-w09-art/);
    assert.match(html, /custom-w09-gh/);
    assert.match(html, /custom-w10-tool/);
    assert.match(html, /custom-w11-cite/);
    assert.match(html, /custom-w11-sources/);
    assert.equal(calls.length >= 8, true);
  } finally {
    setGenuiLeaves({}, null);
  }

  // Verify degraded rendering works cleanly once leaves are cleared.
  const store2 = createBlockStore({ resolveRef: ref => V16_REFS[ref] || null });
  const degraded = completeMixed(store2, '```mimi-ui\n<Image ref="img:aaa111bbb222" />\n```');
  assert.match(degraded.blocks[0].html, /class="gu-image"/);
  assert.doesNotMatch(degraded.blocks[0].html, /custom-w08/);
});

test('scoped ref binding enforces session isolation and unverified refs never trust model URLs', () => {
  const store = createBlockStore();
  // Model tries to pass an untrusted src URL for an unbound ref.
  const content = '```mimi-ui\n<Image ref="img:unverified999" src="https://evil.example/track.png" alt="Evil" />\n```';
  const rec = completeMixed(store, content);
  assert.match(rec.blocks[0].html, /data-ref-status="unverified"/);
  assert.doesNotMatch(rec.blocks[0].html, /evil\.example/, 'model-supplied URL must never render when ref is unverified');

  // Bind a ref strictly to session s1 / message m1.
  store.bindRefs('s1', 'm1', { 'img:aaa111bbb222': V16_REFS['img:aaa111bbb222'] });
  assert.ok(store.resolveRef('img:aaa111bbb222', { session_id: 's1', message_id: 'm1' }));
  assert.equal(store.resolveRef('img:aaa111bbb222', { session_id: 's2', message_id: 'm1' }), null, 'cross-session ref must not resolve');

  store.invalidateAuthority();
  assert.equal(store.resolveRef('img:aaa111bbb222', { session_id: 's1', message_id: 'm1' }), null, 'retired authority clears refs');
});

test('preserves exact source-order interleaving across arbitrary streaming chunk sizes', () => {
  const mixed = [
    '# Heading Before',
    '',
    'Lead paragraph with [cite:src:ccc333ddd444] and **bold**.',
    '',
    '```mimi-ui',
    '<Card title="Card A"><Stat label="Score" value="98" /></Card>',
    '```',
    '',
    'Middle text with [img:img:aaa111bbb222] and `code`.',
    '',
    '```mimi-ui',
    '<Card title="Card B"><Slider name="days" value="3" /><Actions><Button turn="Plan {days} days">Go</Button></Actions></Card>',
    '```',
    '',
    'Closing summary.',
  ].join('\n');

  const fullStore = createBlockStore({ resolveRef: ref => V16_REFS[ref] || null });
  const full = completeMixed(fullStore, mixed);
  assert.deepEqual(full.segments.map(s => s.kind), ['text', 'ui', 'text', 'ui', 'text']);

  for (const chunkSize of [1, 5, 19]) {
    const s = createBlockStore({ resolveRef: ref => V16_REFS[ref] || null });
    let seq = 0;
    for (let i = 0; i < mixed.length; i += chunkSize) {
      s.consume({
        name: 'assistant.delta',
        payload: { session_id: 's1', run_id: 'r1', message_id: 'm1', seq: ++seq, delta: mixed.slice(i, i + chunkSize) },
      });
    }
    s.consume({
      name: 'assistant.completed',
      payload: { session_id: 's1', run_id: 'r1', message_id: 'm1', native_message_id: 'm1', native_identity: 'verified', seq: ++seq, content: mixed },
    });
    s.consume({ name: 'run.completed', payload: { session_id: 's1', run_id: 'r1', message_id: 'm1', seq: ++seq } });
    const streamed = s.snapshot('s1', 'm1');
    assert.deepEqual(streamed.segments, full.segments);
    assert.deepEqual(streamed.blocks, full.blocks);
  }
});

// Minimal interactive DOM tree for guMorphWork, async media slot updates, and event delegation tests.
class MockNode {
  constructor(tag, attrs = {}, children = []) {
    this.tagName = tag.toUpperCase();
    this.nodeType = 1;
    this._attrs = new Map(Object.entries(attrs));
    this.childNodes = [];
    this.parentElement = null;
    this.ownerDocument = null;
    this.isConnected = true;
    this.hidden = this._attrs.has('hidden');
    this.value = attrs.value ?? '';
    this.checked = false;
    this._listeners = new Map();
    this.classList = {
      contains: c => (this._attrs.get('class') || '').split(/\s+/).includes(c),
      add: c => {
        const set = new Set((this._attrs.get('class') || '').split(/\s+/).filter(Boolean));
        set.add(c);
        this._attrs.set('class', [...set].join(' '));
      },
    };
    this.dataset = new Proxy({}, {
      get: (_, prop) => this._attrs.get('data-' + String(prop).replace(/[A-Z]/g, c => '-' + c.toLowerCase())),
      set: (_, prop, val) => {
        this._attrs.set('data-' + String(prop).replace(/[A-Z]/g, c => '-' + c.toLowerCase()), String(val));
        return true;
      },
    });
    for (const ch of children) this.appendChild(ch);
  }
  get attributes() { return [...this._attrs].map(([name, value]) => ({ name, value })); }
  hasAttribute(n) { return this._attrs.has(n); }
  getAttribute(n) { return this._attrs.get(n) ?? null; }
  setAttribute(n, v) { this._attrs.set(n, String(v)); if (n === 'hidden') this.hidden = true; }
  removeAttribute(n) { this._attrs.delete(n); if (n === 'hidden') this.hidden = false; }
  appendChild(node) { node.parentElement = this; this.childNodes.push(node); return node; }
  prepend(node) { node.parentElement = this; this.childNodes.unshift(node); }
  insertBefore(node, ref) {
    if (node.parentElement) {
      const oldIdx = node.parentElement.childNodes.indexOf(node);
      if (oldIdx >= 0) node.parentElement.childNodes.splice(oldIdx, 1);
    }
    node.parentElement = this;
    const idx = ref ? this.childNodes.indexOf(ref) : -1;
    if (idx >= 0) this.childNodes.splice(idx, 0, node);
    else this.childNodes.push(node);
  }
  remove() {
    if (!this.parentElement) return;
    const idx = this.parentElement.childNodes.indexOf(this);
    if (idx >= 0) this.parentElement.childNodes.splice(idx, 1);
    this.parentElement = null;
  }
  get nextSibling() {
    if (!this.parentElement) return null;
    const idx = this.parentElement.childNodes.indexOf(this);
    return this.parentElement.childNodes[idx + 1] || null;
  }
  addEventListener(type, fn, capture = false) {
    const k = `${type}:${Boolean(capture)}`;
    const set = this._listeners.get(k) || new Set();
    set.add(fn);
    this._listeners.set(k, set);
  }
  removeEventListener(type, fn, capture = false) {
    this._listeners.get(`${type}:${Boolean(capture)}`)?.delete(fn);
  }
  trigger(type, event, capture = false) {
    const k = `${type}:${Boolean(capture)}`;
    for (const fn of this._listeners.get(k) || []) fn(event);
  }
  dispatchEvent(ev) {
    this._dispatched ||= [];
    this._dispatched.push(ev);
    return true;
  }
  matches(sel) {
    if (sel === '[data-media-slot="true"]') return this.getAttribute('data-media-slot') === 'true';
    if (sel === '[data-mimi-media-open]') return this.hasAttribute('data-mimi-media-open');
    if (sel === '[data-mimi-sources-open]') return this.hasAttribute('data-mimi-sources-open');
    if (sel === '[data-mimi-evidence-followup]') return this.hasAttribute('data-mimi-evidence-followup');
    if (sel === '[data-genui-slot]') return this.hasAttribute('data-genui-slot');
    if (sel === '[data-render-key]') return this.hasAttribute('data-render-key');
    if (sel === 'img[data-gu-media-img]') return this.tagName === 'IMG' && this.hasAttribute('data-gu-media-img');
    if (sel === '.gu-img-err-msg') return this.classList.contains('gu-img-err-msg');
    if (sel.includes('.gu-gallery')) return this.classList.contains('gu-gallery') || this.classList.contains('gu-media-list') || this.hasAttribute('data-genui-slot');
    return false;
  }
  closest(sel) {
    let cur = this;
    while (cur) {
      if (cur.matches?.(sel)) return cur;
      cur = cur.parentElement;
    }
    return null;
  }
  querySelectorAll(sel) {
    const out = [];
    const walk = n => {
      for (const ch of n.childNodes || []) {
        if (ch.nodeType === 1) {
          if (ch.matches(sel)) out.push(ch);
          walk(ch);
        }
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

test('guMorphWork preserves async loaded media slot state and focused inputs across streaming morphs', () => {
  const imgA = new MockNode('img', { 'data-render-key': 'k:img', 'data-gu-media-img': 'true', src: 'https://cdn.example.com/thumb.jpg' });
  const slotA = new MockNode('figure', {
    'data-render-key': 'k:slot',
    'data-media-slot': 'true',
    'data-ref': 'img:aaa111bbb222',
    'data-media-state': 'loaded',
    'data-media-loaded': 'true',
  }, [imgA]);
  const inputA = new MockNode('input', { 'data-render-key': 'k:slider', value: '5' });
  const doc = { activeElement: inputA };
  inputA.ownerDocument = doc;
  const rootA = new MockNode('div', {}, [slotA, inputA]);

  // Next streaming frame arrives with initial 'loading' state on desired HTML and stale value '2' on slider.
  const imgB = new MockNode('img', { 'data-render-key': 'k:img', 'data-gu-media-img': 'true', src: 'https://cdn.example.com/thumb.jpg' });
  const slotB = new MockNode('figure', {
    'data-render-key': 'k:slot',
    'data-media-slot': 'true',
    'data-ref': 'img:aaa111bbb222',
    'data-media-state': 'loading',
  }, [imgB]);
  const inputB = new MockNode('input', { 'data-render-key': 'k:slider', value: '2' });
  const paraB = new MockNode('p', { 'data-render-key': 'k:p2' });
  const rootB = new MockNode('div', {}, [slotB, inputB, paraB]);

  const ops = {};
  guMorph(rootA, rootB, ops);

  assert.equal(rootA.childNodes[0], slotA, 'media slot DOM node is preserved in place');
  assert.equal(slotA.childNodes[0], imgA, '<img> node is not recreated');
  assert.equal(slotA.getAttribute('data-media-state'), 'loaded', 'loaded state is preserved across streaming morph');
  assert.equal(slotA.getAttribute('data-media-loaded'), 'true');
  assert.equal(inputA.value, '5', 'focused input value is protected during morph');
  assert.equal(rootA.childNodes.length, 3, 'appended streaming paragraph added incrementally');
});

test('mounted gu_renderer streams first-text immediately, isolates async image load/error with zero renderThread repaints, and emits SEAM-V16 events', async () => {
  const emitted = [];
  let renderThreadCalls = 0;
  const frames = [];
  const win = {
    requestAnimationFrame: fn => { frames.push(fn); return frames.length; },
    cancelAnimationFrame() {},
    setTimeout: (fn) => { fn(); return 1; },
    clearTimeout() {},
    CustomEvent: class CustomEvent { constructor(type, init) { this.type = type; this.detail = init?.detail; } },
  };
  const doc = { defaultView: win, hidden: false, addEventListener() {}, removeEventListener() {}, createElement: tag => new MockNode(tag) };

  const errMsg = new MockNode('span', { class: 'gu-img-err-msg', hidden: '' });
  const imgEl = new MockNode('img', { 'data-gu-media-img': 'true', src: 'https://cdn.example.com/hotel-thumb.jpg' });
  const triggerBtn = new MockNode('button', {
    'data-mimi-media-open': 'true',
    'data-ref': 'img:aaa111bbb222',
    'data-src': 'https://cdn.example.com/hotel-full.jpg',
    'data-thumb': 'https://cdn.example.com/hotel-thumb.jpg',
    'data-caption': 'South facade',
    'data-title': 'Grand Hotel',
    'data-source-ref': 'src:ccc333ddd444',
    'data-source-url': 'https://hotel.example.com/gallery',
    'data-session-id': 's1',
    'data-message-id': 'm1',
  }, [imgEl]);
  const mediaSlot = new MockNode('figure', {
    'data-media-slot': 'true',
    'data-ref': 'img:aaa111bbb222',
    'data-media-state': 'loading',
  }, [triggerBtn, errMsg]);
  const citeBtn = new MockNode('button', {
    'data-mimi-sources-open': 'true',
    'data-ref': 'src:ccc333ddd444',
    'data-session-id': 's1',
    'data-message-id': 'm1',
  });
  const followBtn = new MockNode('button', {
    'data-mimi-evidence-followup': 'true',
    'data-refs': 'img:aaa111bbb222,src:ccc333ddd444',
    'data-entity': 'Grand Hotel',
    'data-prompt-hint': 'Show room rates',
    'data-session-id': 's1',
    'data-message-id': 'm1',
  });
  const root = new MockNode('div', { id: 'app' }, [mediaSlot, citeBtn, followBtn]);
  root.ownerDocument = doc;

  const listeners = new Map();
  const values = {
    THREADS: { mimi: [] },
    guHTML: () => '',
    guSrcHTML: () => '',
    guPlainText: () => '',
    renderThread: () => { renderThreadCalls++; },
  };
  const lightboxOpened = [];
  const ctx = {
    root,
    genuiFlags: { incremental_rendering: true, local_streaming_interaction: true },
    resolveRef: ref => V16_REFS[ref] || null,
    leaves: {
      research: { openImageLightbox: detail => lightboxOpened.push(detail) },
    },
    http: async () => ({ records: [] }),
    ui: { toast() {} },
    prototype: { get: k => values[k], set: (k, v) => { values[k] = v; }, call: (k, ...a) => values[k]?.(...a) },
    on: (n, fn) => { listeners.set(n, fn); return () => listeners.delete(n); },
    emit: (n, p) => { emitted.push({ name: n, payload: p }); listeners.get(n)?.(p); },
  };

  const unmount = guRenderer.mount(ctx);
  try {
    const store = getRenderer(ctx);

    // 1. Stream first text immediately before any image fetch or closing fence.
    store.consume({
      name: 'assistant.delta',
      payload: { session_id: 's1', run_id: 'r1', message_id: 'wire-1', seq: 1, delta: '## Fast First Text\n\nStreaming now [img:img:aaa111bbb222]' },
    });
    const streamingRecord = store.snapshot('s1', 'wire-1');
    const html = values.guHTML({ ui: { record: streamingRecord } });
    assert.match(html, /<h2 class="md-h md-h2"[^>]*>Fast First Text<\/h2>/);
    assert.match(html, /data-media-slot="true" data-ref="img:aaa111bbb222"/);
    assert.equal(renderThreadCalls, 0);

    // 2. Async image load updates ONLY its target media slot -> zero renderThread() repaints!
    root.trigger('load', { target: imgEl }, true);
    assert.equal(mediaSlot.getAttribute('data-media-state'), 'loaded');
    assert.equal(mediaSlot.getAttribute('data-media-loaded'), 'true');
    assert.equal(renderThreadCalls, 0);

    // 3. Async image error degrades ONLY its target media slot -> zero renderThread() repaints!
    root.trigger('error', { target: imgEl }, true);
    assert.equal(mediaSlot.getAttribute('data-media-state'), 'error');
    assert.equal(mediaSlot.getAttribute('data-media-error'), 'true');
    assert.equal(imgEl.hidden, true);
    assert.equal(errMsg.hidden, false);
    assert.equal(renderThreadCalls, 0);

    // 4. Delegated viewer & follow-up clicks emit SEAM-V16 events.
    root.trigger('click', { target: imgEl }, false);
    assert.equal(lightboxOpened.length, 1);
    assert.equal(lightboxOpened[0].ref, 'img:aaa111bbb222');
    const mediaEvent = emitted.find(e => e.name === 'mimi:media-open');
    assert.ok(mediaEvent);
    assert.equal(mediaEvent.payload.src, 'https://cdn.example.com/hotel-full.jpg');
    assert.equal(mediaEvent.payload.thumb, 'https://cdn.example.com/hotel-thumb.jpg');
    assert.equal(mediaEvent.payload.source_ref, 'src:ccc333ddd444');
    assert.equal(mediaEvent.payload.items.length, 1);
    assert.equal(mediaEvent.payload.index, 0);

    root.trigger('click', { target: citeBtn }, false);
    const sourcesEvent = emitted.find(e => e.name === 'mimi:sources-open');
    assert.deepEqual(sourcesEvent.payload, {
      refs: ['src:ccc333ddd444'],
      session_id: 's1',
      message_id: 'm1',
      focus_ref: 'src:ccc333ddd444',
    });

    root.trigger('click', { target: followBtn }, false);
    const followEvent = emitted.find(e => e.name === 'mimi:evidence-followup');
    assert.deepEqual(followEvent.payload, {
      prompt_hint: 'Show room rates',
      selected_refs: ['img:aaa111bbb222', 'src:ccc333ddd444'],
      entity: 'Grand Hotel',
      session_id: 's1',
      message_id: 'm1',
    });

    assert.equal(renderThreadCalls, 0, 'none of streaming, async media load/error, or viewer events called renderThread()');
  } finally {
    unmount();
  }
});

test('preserves assistant.completed gate, native_identity gate, and App sandbox isolation alongside V16 tags', () => {
  const store = createBlockStore({ resolveRef: ref => V16_REFS[ref] || null, authoritative: false });
  const content = [
    'Report with [cite:src:ccc333ddd444]',
    '```mimi-ui',
    '<Card title="Safe"><Image ref="img:aaa111bbb222" /><Actions><Button turn="confirm">Confirm</Button></Actions><App height="120"><p>hi</p></App></Card>',
    '```',
  ].join('\n');

  // assistant.completed alone (without run.completed or verified identity or core readback) must keep actions/App inert.
  store.consume({
    name: 'assistant.completed',
    payload: { session_id: 's1', run_id: 'r1', message_id: 'wire-1', seq: 1, content },
  });
  let snap = store.snapshot('s1', 'wire-1');
  assert.equal(snap.blocks[0].actions_enabled, false);
  assert.doesNotMatch(snap.blocks[0].html, /<iframe\b/);

  // run.completed + verified identity still requires Core readback when authoritative=false.
  store.consume({ name: 'run.completed', payload: { session_id: 's1', run_id: 'r1', message_id: 'wire-1', seq: 2 } });
  store.bindIdentity({ session_id: 's1', origin_session_id: 's1', run_id: 'r1', stream_message_id: 'wire-1', message_id: 'm1', native_identity: 'verified' });
  snap = store.snapshot('s1', 'm1');
  assert.equal(snap.blocks[0].actions_enabled, false);
  assert.doesNotMatch(snap.blocks[0].html, /<iframe\b/);

  // Only after Core provenance restore are actions enabled and sandboxed App mounted.
  store.restore(snap, { provenance: 'core' });
  snap = store.snapshot('s1', 'm1');
  assert.equal(snap.blocks[0].actions_enabled, true);
  assert.match(snap.blocks[0].html, /<iframe\b[^>]*class="gu-app"[^>]*sandbox="allow-scripts" referrerpolicy="no-referrer"/);
  assert.match(snap.blocks[0].html, /default-src &#39;none&#39;/);
});
