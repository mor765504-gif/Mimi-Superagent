import test from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import {
  computeSha256Hex,
  verifyArtifactIntegrity,
  normalizeArtifactRecord,
  createArtifactVersionStore,
  renderPreview,
  createArtifactPreview,
  createRichArtifactPreview,
} from '../../../web/shared/workshop/artifacts.js';

import {
  renderArtifactCard,
  bindArtifactActions,
  buildArtifactFollowupDetail,
  MCP_APPS_COMPATIBILITY_BOUNDARY,
  assessMcpAppResource,
  adaptMcpAppToNativeGenui,
} from '../../../web/shared/genui/artifacts/index.js';

import {
  renderToolTemplate,
  bindTemplateActions,
} from '../../../web/shared/genui/templates/index.js';

import { compileBlock } from '../../../web/shared/genui/blocks.js';
import { CATALOG_VERSION } from '../../../web/shared/genui/catalog.js';
import { createBlockStore } from '../../../web/shared/genui-state.js';
import { createRuntime } from '../../../web/shell/runtime.js';
import rendererFeature, { getRenderer } from '../../../web/features/gu_renderer/feature.js';
import actionsFeature from '../../../web/features/gu_actions/feature.js';
import { createActionController, buildControlRequestKey } from '../../../web/features/gu_actions/actions.js';
import { createFeedbackTurnQueue } from '../../../web/shared/chat/feedback-context.js';

/* ---------- Minimal DOM & Blob Harness ---------- */

class MockElement {
  constructor(tag, attrs = {}, parent = null, ownerDocument = null) {
    this.tagName = tag.toUpperCase();
    this.attrs = new Map();
    for (const [k, v] of Object.entries(attrs)) {
      if (v !== undefined && v !== null) this.attrs.set(k.toLowerCase(), String(v));
    }
    this.parentElement = parent;
    this.ownerDocument = ownerDocument;
    this.children = [];
    this.listeners = new Map();
    this.hidden = this.attrs.has('hidden');
    this.disabled = this.attrs.has('disabled');
    this.textContent = '';
    this.value = '';
    this.style = {};
    this.clicked = false;
    this.focused = false;
    this.contentWindow = null;
    this._innerHTML = '';
    this.classList = {
      add: cls => {
        const set = new Set((this.attrs.get('class') || '').split(/\s+/).filter(Boolean));
        set.add(cls);
        this.attrs.set('class', [...set].join(' '));
      },
      remove: cls => {
        const set = new Set((this.attrs.get('class') || '').split(/\s+/).filter(Boolean));
        set.delete(cls);
        this.attrs.set('class', [...set].join(' '));
      },
      contains: cls => (this.attrs.get('class') || '').split(/\s+/).includes(cls),
    };
  }

  get dataset() {
    const out = {};
    for (const [k, v] of this.attrs.entries()) {
      if (k.startsWith('data-')) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        out[camel] = v;
      }
    }
    return out;
  }

  get innerHTML() { return this._innerHTML; }
  set innerHTML(val) {
    this._innerHTML = String(val ?? '');
    this.children = parseHtmlTree(this._innerHTML, this, this.ownerDocument);
  }

  contains(node) {
    let cur = node;
    while (cur) {
      if (cur === this) return true;
      cur = cur.parentElement;
    }
    return false;
  }

  getAttribute(name) {
    const key = name.toLowerCase();
    return this.attrs.has(key) ? this.attrs.get(key) : null;
  }
  setAttribute(name, val) {
    const key = name.toLowerCase();
    this.attrs.set(key, String(val));
    if (key === 'hidden') this.hidden = true;
    if (key === 'disabled') this.disabled = true;
  }
  hasAttribute(name) { return this.attrs.has(name.toLowerCase()); }
  removeAttribute(name) {
    const key = name.toLowerCase();
    this.attrs.delete(key);
    if (key === 'hidden') this.hidden = false;
    if (key === 'disabled') this.disabled = false;
  }

  matches(selector) {
    return selector.split(',').map(s => s.trim()).some(part => {
      let rest = part;
      const tagMatch = rest.match(/^([a-zA-Z][\w-]*)/);
      if (tagMatch) {
        if (this.tagName !== tagMatch[1].toUpperCase()) return false;
        rest = rest.slice(tagMatch[0].length);
      }
      for (const m of rest.matchAll(/#([a-zA-Z0-9_-]+)/g)) {
        if (this.getAttribute('id') !== m[1]) return false;
      }
      for (const m of rest.matchAll(/\.([a-zA-Z0-9_-]+)/g)) {
        if (!this.classList.contains(m[1])) return false;
      }
      for (const m of rest.matchAll(/\[([a-zA-Z0-9_-]+)(?:=["']?([^"'\]]*)["']?)?\]/g)) {
        const [, attr, expected] = m;
        if (!this.hasAttribute(attr)) return false;
        if (expected !== undefined && this.getAttribute(attr) !== expected) return false;
      }
      return true;
    });
  }

  closest(selector) {
    let cur = this;
    while (cur) {
      if (cur.matches(selector)) return cur;
      cur = cur.parentElement;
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

  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }

  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type).add(fn);
  }
  removeEventListener(type, fn) {
    this.listeners.get(type)?.delete(fn);
  }
  dispatchEvent(event) {
    if (!event.target) {
      try { Object.defineProperty(event, 'target', { value: this, configurable: true }); } catch {}
    }
    let cur = this;
    while (cur) {
      for (const fn of [...(cur.listeners.get(event.type) || [])]) fn(event);
      if (!event.bubbles) break;
      cur = cur.parentElement;
    }
    return true;
  }
  click() {
    this.clicked = true;
    if (this.tagName === 'A') this.ownerDocument?.createdAnchors?.push?.(this);
    let defaultPrevented = false;
    this.dispatchEvent({
      type: 'click',
      bubbles: true,
      target: this,
      get defaultPrevented() { return defaultPrevented; },
      preventDefault() { defaultPrevented = true; },
    });
    return { defaultPrevented };
  }
  focus() { this.focused = true; }
}

function decodeEntities(str) {
  return str
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&amp;/g, '&');
}

function parseAttrs(raw) {
  const attrs = {};
  const re = /([a-zA-Z_:][\w:.-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g;
  let m;
  while ((m = re.exec(raw))) {
    const val = m[2] ?? m[3] ?? m[4] ?? '';
    attrs[m[1]] = decodeEntities(val);
  }
  return attrs;
}

const VOID_TAGS = new Set(['img', 'br', 'hr', 'input', 'meta', 'link', 'area', 'base', 'col', 'embed', 'source', 'track', 'wbr']);

function parseHtmlTree(html, rootParent, ownerDocument) {
  const stack = [rootParent];
  const rootChildren = [];
  const tokenRe = /<\/?([a-zA-Z][\w-]*)([^>]*)>|([^<]+)/g;
  let m;
  while ((m = tokenRe.exec(html))) {
    if (m[3] !== undefined) {
      const top = stack[stack.length - 1];
      if (top && top !== rootParent) top.textContent += decodeEntities(m[3]);
      continue;
    }
    const rawTag = m[0];
    const tag = m[1].toLowerCase();
    const isClose = rawTag.startsWith('</');
    const isSelf = rawTag.endsWith('/>') || VOID_TAGS.has(tag);
    if (isClose) {
      for (let i = stack.length - 1; i > 0; i--) {
        if (stack[i].tagName === tag.toUpperCase()) {
          stack.length = i;
          break;
        }
      }
      continue;
    }
    const parent = stack[stack.length - 1];
    const el = new MockElement(tag, parseAttrs(m[2] || ''), parent, ownerDocument);
    if (parent === rootParent) rootChildren.push(el);
    else parent.children.push(el);
    if (!isSelf) stack.push(el);
  }
  return rootChildren;
}

function createMockDom(lang = 'en-US') {
  const win = {
    CustomEvent: globalThis.CustomEvent || class CustomEvent {
      constructor(type, init = {}) { this.type = type; this.bubbles = !!init.bubbles; this.detail = init.detail; }
    },
    Event: globalThis.Event || class Event {
      constructor(type, init = {}) { this.type = type; this.bubbles = !!init.bubbles; }
    },
    addEventListener() {},
    removeEventListener() {},
  };
  const createdAnchors = [];
  const doc = {
    documentElement: { lang },
    defaultView: win,
    createdAnchors,
    composer: null,
    createElement(tag) { return new MockElement(tag, {}, null, doc); },
    querySelector(sel) {
      if (doc.composer && sel.includes('#input')) return doc.composer;
      return root.querySelector(sel);
    },
  };
  const root = new MockElement('div', { id: 'root' }, null, doc);
  return { doc, win, root, createdAnchors };
}

async function withCapturedObjectUrls(fn) {
  const created = [];
  const revoked = [];
  const origCreate = URL.createObjectURL;
  const origRevoke = URL.revokeObjectURL;
  URL.createObjectURL = blob => {
    const url = `blob:v17w06/${created.length + 1}`;
    created.push({ url, blob });
    return url;
  };
  URL.revokeObjectURL = url => { revoked.push(url); };
  try {
    return await fn({ created, revoked });
  } finally {
    URL.createObjectURL = origCreate;
    URL.revokeObjectURL = origRevoke;
  }
}

const nodeSha256 = buf => crypto.createHash('sha256').update(buf).digest('hex');
const tick = () => new Promise(r => setTimeout(r, 0));

/* ---------- 1. A07: Real Generated File -> Artifact -> Preview & Download SHA-256 Parity ---------- */

test('V17 W06 (A07): real generated file -> Artifact -> preview & download SHA-256 content parity + tampered byte rejection', async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'v17-w06-art-'));
  try {
    // Verify pure-JS computeSha256Hex against Node crypto across empty, UTF-8, and multi-block binary buffers.
    for (const sample of [
      Buffer.alloc(0),
      Buffer.from('hello', 'utf8'),
      Buffer.from('秘秘 VNext17 产物 SHA-256 校验测试\n'.repeat(19), 'utf8'),
      crypto.randomBytes(4099),
    ]) {
      assert.equal(computeSha256Hex(new Uint8Array(sample)), nodeSha256(sample));
    }

    const reportObj = { project: 'AssistHub', wave: 'VNext17-W06', metrics: [12, 24, 48], verified: true };
    const filePath = path.join(tmpDir, 'quarterly-metrics.json');
    fs.writeFileSync(filePath, JSON.stringify(reportObj, null, 2), 'utf8');
    const diskBytes = fs.readFileSync(filePath);
    const expectedSha = nodeSha256(diskBytes);

    const materialRef = {
      source_ref: { provider: 'workshop', id: 'mat-metrics-1' },
      material_id: 'mat_metrics_1',
      revision: 1,
      sha256: expectedSha,
      bytes: diskBytes.length,
      mime: 'application/json',
      original_name: 'quarterly-metrics.json',
      blob_ref: 'blob:metrics1',
    };

    const { doc, root, createdAnchors } = createMockDom('en-US');
    const events = [];
    const toasts = [];

    const block = compileBlock(
      {
        raw_markup: '<Artifact ref="evd:metrics01" name="quarterly-metrics.json"/>',
        session_id: 'sess-w06-1',
        message_id: 'msg-101',
        block_id: 'ui_0',
        state_revision: 0,
        catalog_version: CATALOG_VERSION,
        status: 'complete',
        closed: true,
        native_identity: 'verified',
      },
      null,
      {
        leaves: { artifacts: { renderArtifactCard } },
        resolveRef: ref => (ref === 'evd:metrics01'
          ? {
              session_id: 'sess-w06-1',
              status: 'bound',
              task_id: 'task-w06-1',
              material_ref: materialRef,
            }
          : null),
      },
    );

    assert.equal(block.valid, true);
    assert.match(block.html, /data-artifact-verified="true"/);
    assert.match(block.html, /data-material-id="mat_metrics_1"/);
    assert.doesNotMatch(block.html, /\[object Object\]/);

    await withCapturedObjectUrls(async ({ created, revoked }) => {
      root.innerHTML = block.html;
      const dispose = bindArtifactActions(root, {
        doc,
        identity: { session_id: 'sess-w06-1', message_id: 'msg-101' },
        emit: (name, detail) => events.push({ name, detail }),
        ui: { toast: msg => toasts.push(msg) },
        http: async (url, options) => {
          assert.equal(url, '/api/features/workshop_deliver/preview');
          assert.equal(options.body.task_id, 'task-w06-1');
          const liveDisk = fs.readFileSync(filePath);
          return {
            material_ref: materialRef,
            content_base64: liveDisk.toString('base64'),
            bytes: liveDisk.length,
            sha256: expectedSha,
          };
        },
      });

      const card = root.querySelector('[data-gu-artifact]');
      const previewBtn = card.querySelector('[data-art-act="preview"]');
      const downloadBtn = card.querySelector('[data-art-act="download"]');

      // 1. Inline preview verifies exact SHA-256 and renders JSON content
      previewBtn.click();
      await tick();
      const slot = card.querySelector('[data-art-preview-slot]');
      assert.equal(slot.hidden, false);
      assert.match(slot.innerHTML, /VNext17-W06/);
      const previewEvt = events.find(e => e.name === 'mimi:artifact-preview');
      assert.ok(previewEvt);
      assert.equal(previewEvt.detail.sha256, expectedSha);
      assert.equal(previewEvt.detail.bytes, diskBytes.length);

      // 2. Download verifies exact SHA-256 and creates Blob with identical bytes
      downloadBtn.click();
      await tick();
      assert.equal(createdAnchors.length, 1);
      assert.equal(createdAnchors[0].download, 'quarterly-metrics.json');
      const dlEvt = events.find(e => e.name === 'mimi:artifact-download');
      assert.ok(dlEvt);
      assert.equal(dlEvt.detail.sha256, expectedSha);
      assert.equal(previewEvt.detail.sha256, dlEvt.detail.sha256, 'preview and download SHA-256 must match');

      assert.equal(created.length, 1);
      const downloadedBuf = Buffer.from(await created[0].blob.arrayBuffer());
      assert.equal(nodeSha256(downloadedBuf), expectedSha);
      assert.deepEqual(downloadedBuf, diskBytes);

      // 3. Tamper 1 byte on disk (preserving exact byte length!) -> preview & download fail closed with ARTIFACT_SHA256_MISMATCH
      previewBtn.click(); // close current preview
      await tick();
      const tamperedBuf = Buffer.from(diskBytes);
      tamperedBuf[tamperedBuf.length - 3] ^= 0xff;
      assert.equal(tamperedBuf.length, diskBytes.length);
      fs.writeFileSync(filePath, tamperedBuf);

      assert.throws(
        () => createRichArtifactPreview({
          material_ref: materialRef,
          content_base64: tamperedBuf.toString('base64'),
          bytes: tamperedBuf.length,
        }),
        err => err.code === 'ARTIFACT_SHA256_MISMATCH',
      );
      assert.throws(
        () => renderPreview({
          material_ref: materialRef,
          content_base64: tamperedBuf.toString('base64'),
          bytes: tamperedBuf.length,
        }),
        err => err.code === 'ARTIFACT_SHA256_MISMATCH',
      );

      previewBtn.click();
      await tick();
      assert.equal(card.getAttribute('data-artifact-status'), 'integrity_failed');
      assert.equal(card.querySelector('.gu-art-badge').getAttribute('data-tone'), 'bad');
      assert.equal(slot.querySelector('[data-art-error-code]').getAttribute('data-art-error-code'), 'ARTIFACT_SHA256_MISMATCH');
      assert.ok(events.some(e => e.name === 'mimi:artifact-error' && e.detail.code === 'ARTIFACT_SHA256_MISMATCH'));

      const anchorsBeforeTamperedDl = createdAnchors.length;
      downloadBtn.click();
      await tick();
      assert.equal(createdAnchors.length, anchorsBeforeTamperedDl, 'tampered payload must never trigger anchor download');

      dispose();
      assert.equal(revoked.length, 1);
    });
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

/* ---------- 2. A07: Cold History Restore & Missing File Explicit Failure ---------- */

test('V17 W06 (A07): history restore preserves Artifact ref metadata & version; missing file transitions explicitly to missing failure state', async () => {
  const bodyText = '# VNext17 Architecture Notes\nAll checks verified.\n';
  const bodySha = nodeSha256(Buffer.from(bodyText, 'utf8'));
  const refPayload = {
    session_id: 'sess-hist-1',
    status: 'bound',
    version: 'v2',
    preview_url: '/api/materials/evd-hist-1',
    download_url: '/api/materials/evd-hist-1',
    material_ref: {
      material_id: 'mat_hist_01',
      original_name: 'notes.md',
      mime: 'text/markdown',
      bytes: Buffer.byteLength(bodyText),
      sha256: bodySha,
      revision: 2,
    },
  };

  // Fallback without leaf must NOT stringify material_ref as "[object Object]"
  const fallbackBlock = compileBlock(
    {
      raw_markup: '<Artifact ref="evd:hist01" name="notes.md"/>',
      session_id: 'sess-hist-1',
      message_id: 'm-hist-1',
      block_id: 'ui_0',
      state_revision: 0,
      catalog_version: CATALOG_VERSION,
      status: 'complete',
      closed: true,
      native_identity: 'verified',
    },
    null,
    { resolveRef: () => refPayload },
  );
  assert.doesNotMatch(fallbackBlock.html, /\[object Object\]/);
  assert.match(fallbackBlock.html, /data-material-id="mat_hist_01"/);
  assert.match(fallbackBlock.html, /v2/);

  // Cold restore: core snapshot restored first (without refs), then native-history supplies display_metadata bindings
  const producerStore = createBlockStore({ leaves: { artifacts: { renderArtifactCard } } });
  const rawMarkup = '```mimi-ui\n<Artifact ref="evd:hist01" name="notes.md"/>\n```';
  producerStore.consume({ name: 'assistant.completed', payload: { session_id: 'sess-hist-1', run_id: 'run-h1', message_id: 'wire-1', content: rawMarkup } });
  producerStore.consume({ name: 'run.completed', payload: { session_id: 'sess-hist-1', run_id: 'run-h1', message_id: 'wire-1' } });
  producerStore.bindIdentity({
    session_id: 'sess-hist-1',
    origin_session_id: 'sess-hist-1',
    run_id: 'run-h1',
    stream_message_id: 'wire-1',
    message_id: 'm-hist-1',
    native_identity: 'verified',
  });
  const coreRecord = producerStore.snapshot('sess-hist-1', 'm-hist-1');

  const coldStore = createBlockStore({ leaves: { artifacts: { renderArtifactCard } } });
  const beforeRefs = coldStore.restore(coreRecord, { provenance: 'core' });
  assert.match(beforeRefs.blocks[0].html, /data-artifact-verified="false"/);

  const afterRefs = coldStore.restore(
    {
      ...coreRecord,
      display_metadata: {
        mimi_media_evidence_v1: {
          bindings: { 'evd:hist01': refPayload },
        },
      },
    },
    { provenance: 'native-history' },
  );
  const restoredHtml = afterRefs.blocks[0].html;
  assert.match(restoredHtml, /data-artifact-verified="true"/);
  assert.match(restoredHtml, /data-artifact-version="v2"/);
  assert.match(restoredHtml, /href="\/api\/materials\/evd-hist-1"/);
  assert.match(restoredHtml, new RegExp(`data-artifact-sha256="${bodySha}"`));

  // Now simulate missing file on server (404 ARTIFACT_FILE_MISSING) for BOTH preview and <a download>
  const { doc, root, createdAnchors } = createMockDom('en-US');
  const events = [];
  root.innerHTML = restoredHtml;
  const dispose = bindArtifactActions(root, {
    doc,
    identity: { session_id: 'sess-hist-1', message_id: 'm-hist-1' },
    emit: (name, detail) => events.push({ name, detail }),
    http: async () => {
      throw Object.assign(new Error('Original file was deleted'), { status: 404, code: 'ARTIFACT_FILE_MISSING' });
    },
  });

  const card = root.querySelector('[data-gu-artifact]');
  const dlAnchor = card.querySelector('[data-art-act="download"]');
  assert.equal(dlAnchor.tagName, 'A');
  const clickRes = dlAnchor.click();
  assert.equal(clickRes.defaultPrevented, true, 'managed <a download> must prevent default browser navigation');
  await tick();

  assert.equal(card.getAttribute('data-artifact-status'), 'missing');
  assert.equal(card.getAttribute('data-artifact-error'), 'ARTIFACT_FILE_MISSING');
  assert.equal(card.querySelector('.gu-art-badge').getAttribute('data-tone'), 'bad');
  assert.equal(card.querySelector('.gu-art-badge').textContent, 'File missing');
  assert.equal(card.querySelector('[data-art-error-code]').getAttribute('data-art-error-code'), 'ARTIFACT_FILE_MISSING');
  assert.equal(createdAnchors.length, 1); // only the clicked anchor itself, zero synthetic blob download anchors
  assert.ok(events.some(e => e.name === 'mimi:artifact-error' && e.detail.code === 'ARTIFACT_FILE_MISSING'));

  // Static missing status on initial render also renders explicit missing badge & alert
  const staticMissingHtml = renderArtifactCard(
    { name: 'gone.pdf', status: 'missing', preview_url: '/api/materials/gone' },
    { doc, identity: { session_id: 'sess-hist-1', message_id: 'm-hist-2' } },
  );
  assert.match(staticMissingHtml, /data-artifact-verified="false"/);
  assert.match(staticMissingHtml, /data-artifact-status="missing"/);
  assert.match(staticMissingHtml, /data-tone="bad"/);
  assert.match(staticMissingHtml, /data-art-error-code="ARTIFACT_FILE_MISSING"/);
  assert.doesNotMatch(staticMissingHtml, /data-art-act="download"/);

  dispose();
});

/* ---------- 3. A08: GenUI Control Submission, Scoped Request Key, & Feedback Idempotency ---------- */

test('V17 W06 (A08): GenUI controls carry (session_id, message_id, request_key), deduplicate idempotent submissions & feedback notes, and reject request_key conflicts', async t => {
  const puts = [];
  const turns = [];
  const controlReceipts = [];
  const feedbackNotes = [];
  const feedbackQueue = createFeedbackTurnQueue();
  const values = { THREADS: { mimi: [] }, view: 'mimi', guHTML: () => '', guSrcHTML: () => '', guPlainText: () => '', renderThread: () => {} };

  let canonical = null;
  let revision = 0;

  const root = { id: 'root', querySelectorAll: () => [], addEventListener() {}, removeEventListener() {} };
  const runtime = createRuntime({
    root,
    auth: { authenticated: true, principal: 'owner', allowed_sessions: ['sess-A'] },
    ui: { toast() {} },
    http: async (url, options) => {
      if (options?.method === 'PUT' && url === '/api/features/gu_renderer/state') {
        puts.push(structuredClone(options.body));
        if (options.body.expected_version !== revision) {
          throw Object.assign(new Error('State revision conflict'), { status: 409 });
        }
        canonical = getRenderer(runtime.ctx).snapshot('sess-A', 'msg-A1');
        canonical.blocks[0].state_revision = ++revision;
        if (options.body.name === 'todo') {
          canonical.blocks[0].state.__cl.todo[options.body.value] = !canonical.blocks[0].state.__cl.todo[options.body.value];
        } else {
          canonical.blocks[0].state[options.body.name] = options.body.value;
        }
        canonical.blocks[0].committed_state = structuredClone(canonical.blocks[0].state);
        return { record: structuredClone(canonical) };
      }
      if (url.startsWith('/api/features/gu_renderer/blocks?')) {
        return { record: structuredClone(canonical) };
      }
      if (url === '/api/features/gu_actions/turns') {
        turns.push(structuredClone(options.body));
        return { status: 'accepted', request_key: options.body.request_key };
      }
      throw new Error('Unexpected HTTP ' + url);
    },
  });

  runtime.attachPrototype({ get: k => values[k], set: (k, v) => { values[k] = v; }, call: (k, ...a) => values[k](...a) });
  await runtime.mount(rendererFeature, 'gu_renderer');
  await runtime.mount(actionsFeature, 'gu_actions');
  t.after(() => runtime.dispose());

  runtime.ctx.on('genui:control-receipt', r => controlReceipts.push(r));
  runtime.ctx.on('chat:feedback-note', note => {
    feedbackNotes.push(note);
    feedbackQueue.recordNote(note);
  });

  values.THREADS.mimi.push({ session_id: 'sess-A', message_id: 'msg-A1', stream_message_id: 'wire-A1' });
  const store = getRenderer(runtime.ctx);
  const markup = [
    '```mimi-ui',
    '<Card title="Control Check">',
    '  <Slider name="budget" label="Budget" min="0" max="100" step="10" value="20"/>',
    '  <Choice name="tier" label="Tier" options="fast|balanced|thorough" value="balanced"/>',
    '  <Checklist name="todo"><Item>Step 1</Item><Item done="true">Step 2</Item></Checklist>',
    '  <Actions><Button primary turn="Apply {tier} at {budget}">Apply</Button></Actions>',
    '</Card>',
    '```',
  ].join('\n');

  store.consume({ name: 'assistant.completed', payload: { session_id: 'sess-A', run_id: 'run-A1', message_id: 'wire-A1', content: markup } });
  store.consume({ name: 'run.completed', payload: { session_id: 'sess-A', run_id: 'run-A1', message_id: 'wire-A1' } });
  store.bindIdentity({ session_id: 'sess-A', origin_session_id: 'sess-A', run_id: 'run-A1', stream_message_id: 'wire-A1', message_id: 'msg-A1', native_identity: 'verified' });
  canonical = store.snapshot('sess-A', 'msg-A1');
  store.restore(canonical, { provenance: 'core' });

  // Verify rendered controls carry data-session-id, data-message-id, and data-request-key
  const html = store.snapshot('sess-A', 'msg-A1').blocks[0].html;
  assert.match(html, /data-gu-slider[^>]+data-session-id="sess-A"[^>]+data-message-id="msg-A1"[^>]+data-request-key="/);
  assert.match(html, /data-act="gu-pick"[^>]+data-request-key="/);
  assert.match(html, /data-act="gu-tick"[^>]+data-request-key="/);
  assert.match(html, /data-act="gu-btn"[^>]+data-request-key="/);

  // 1. Clicking an ALREADY-selected Choice ('balanced') is an idempotent no-op (0 PUTs, 0 feedback notes)
  const noopPick = await runtime.ctx.dispatch('gu-pick', {
    dataset: { sessionId: 'sess-A', messageId: 'msg-A1', blockId: 'ui_0', name: 'tier', v: 'balanced', stateRevision: '0' },
  });
  assert.equal(noopPick.idempotent, true);
  assert.equal(noopPick.status, 'unchanged');
  assert.equal(puts.length, 0);
  assert.equal(feedbackNotes.length, 0);

  // 2. Selecting a new Choice ('thorough') with explicit request_key commits once and records 1 scoped feedback note
  const pickReqKey = buildControlRequestKey({
    session_id: 'sess-A',
    message_id: 'msg-A1',
    block_id: 'ui_0',
    state_revision: 0,
    act: 'gu-pick',
    name: 'tier',
    value: 'thorough',
  });
  const pickRes = await runtime.ctx.dispatch('gu-pick', {
    dataset: { sessionId: 'sess-A', messageId: 'msg-A1', blockId: 'ui_0', name: 'tier', v: 'thorough', stateRevision: '0', requestKey: pickReqKey },
  });
  assert.equal(puts.length, 1);
  assert.equal(pickRes.session_id, 'sess-A');
  assert.equal(pickRes.message_id, 'msg-A1');
  assert.equal(pickRes.request_key, pickReqKey);
  assert.equal(pickRes.state_revision, 1);
  assert.equal(controlReceipts.length, 1);
  assert.equal(feedbackNotes.length, 1);
  assert.equal(feedbackQueue.pendingFor('sess-A').length, 1);

  // 3. Replaying the exact same request_key is idempotent (0 extra PUTs, 0 duplicate feedback notes)
  const replayRes = await runtime.ctx.dispatch('gu-pick', {
    dataset: { sessionId: 'sess-A', messageId: 'msg-A1', blockId: 'ui_0', name: 'tier', v: 'thorough', stateRevision: '0', requestKey: pickReqKey },
  });
  assert.equal(replayRes.idempotent, true);
  assert.equal(replayRes.request_key, pickReqKey);
  assert.equal(puts.length, 1);
  assert.equal(feedbackNotes.length, 1);
  assert.equal(feedbackQueue.pendingFor('sess-A').length, 1);

  // 4. Reusing the same request_key for a DIFFERENT value ('fast') rejects with 409 REQUEST_KEY_CONFLICT
  await assert.rejects(
    runtime.ctx.dispatch('gu-pick', {
      dataset: { sessionId: 'sess-A', messageId: 'msg-A1', blockId: 'ui_0', name: 'tier', v: 'fast', stateRevision: '1', requestKey: pickReqKey },
    }),
    err => err.status === 409 && err.code === 'REQUEST_KEY_CONFLICT',
  );

  // 5. Button turn submission deduplicates concurrent/repeated clicks and rejects request_key conflict
  const actionKey = Object.keys(store.snapshot('sess-A', 'msg-A1').blocks[0].actions)[0];
  const btnRes1 = await runtime.ctx.dispatch('gu-btn', {
    dataset: { sessionId: 'sess-A', messageId: 'msg-A1', blockId: 'ui_0', stateRevision: '1', k: actionKey, requestKey: 'btn-req-1' },
  });
  const btnRes2 = await runtime.ctx.dispatch('gu-btn', {
    dataset: { sessionId: 'sess-A', messageId: 'msg-A1', blockId: 'ui_0', stateRevision: '1', k: actionKey, requestKey: 'btn-req-1' },
  });
  assert.equal(turns.length, 1);
  assert.equal(turns[0].session_id, 'sess-A');
  assert.equal(turns[0].message_id, 'msg-A1');
  assert.equal(turns[0].request_key, 'btn-req-1');
  assert.deepEqual(btnRes1, btnRes2);
});

/* ---------- 4. A08: Strict Cross-Session Isolation Across Store, Actions, Copy, Feedback, & Cards ---------- */

test('V17 W06 (A08): strict cross-session isolation blocks Session B from reading/mutating/copying/continuing Session A state', async t => {
  let clipboardCopied = null;
  const beforeClipboard = Object.getOwnPropertyDescriptor(globalThis.navigator || {}, 'clipboard');
  if (globalThis.navigator) {
    Object.defineProperty(globalThis.navigator, 'clipboard', {
      configurable: true,
      value: { writeText: async text => { clipboardCopied = text; } },
    });
  }
  t.after(() => {
    if (globalThis.navigator) {
      if (beforeClipboard) Object.defineProperty(globalThis.navigator, 'clipboard', beforeClipboard);
      else delete globalThis.navigator.clipboard;
    }
  });

  // 1. BlockStore scoped ref isolation
  const store = createBlockStore({ leaves: { artifacts: { renderArtifactCard } } });
  const secretSha = nodeSha256(Buffer.from('session-A-only', 'utf8'));
  store.consume({
    name: 'assistant.completed',
    payload: {
      session_id: 'sess-A',
      run_id: 'rA',
      message_id: 'wA',
      content: '```mimi-ui\n<Artifact ref="evd:shared_key" name="secret.txt"/>\n```',
      refs: {
        'evd:shared_key': {
          session_id: 'sess-A',
          status: 'bound',
          content: 'session-A-only',
          material_ref: { original_name: 'secret.txt', mime: 'text/plain', sha256: secretSha, bytes: 14 },
        },
      },
    },
  });
  store.consume({ name: 'run.completed', payload: { session_id: 'sess-A', run_id: 'rA', message_id: 'wA' } });
  store.bindIdentity({ session_id: 'sess-A', origin_session_id: 'sess-A', run_id: 'rA', stream_message_id: 'wA', message_id: 'mA', native_identity: 'verified' });

  store.consume({
    name: 'assistant.completed',
    payload: {
      session_id: 'sess-B',
      run_id: 'rB',
      message_id: 'wB',
      content: '```mimi-ui\n<Artifact ref="evd:shared_key" name="secret.txt"/>\n```',
    },
  });
  store.consume({ name: 'run.completed', payload: { session_id: 'sess-B', run_id: 'rB', message_id: 'wB' } });
  store.bindIdentity({ session_id: 'sess-B', origin_session_id: 'sess-B', run_id: 'rB', stream_message_id: 'wB', message_id: 'mB', native_identity: 'verified' });

  assert.match(store.snapshot('sess-A', 'mA').blocks[0].html, /data-artifact-verified="true"/);
  assert.match(store.snapshot('sess-B', 'mB').blocks[0].html, /data-artifact-verified="false"/);
  assert.equal(store.resolveRef('evd:shared_key', { session_id: 'sess-B', message_id: 'mB' }), null);

  // 2. gu_actions cross-session denial (including m-copy!)
  const values = {
    THREADS: {
      sA: [{ id: 'mA', message_id: 'mA', session_id: 'sess-A', text: 'Allowed A' }],
      sB: [{ id: 'mB-secret', message_id: 'mB-secret', session_id: 'sess-B', text: 'CONFIDENTIAL_SESSION_B' }],
    },
    view: 'sA',
    guHTML: () => '',
    guSrcHTML: () => '',
    guPlainText: () => '',
    renderThread: () => {},
  };
  const ctx = {
    root: { querySelectorAll: () => [], addEventListener() {}, removeEventListener() {} },
    auth: { authenticated: true, principal: 'owner', allowed_sessions: ['sess-A'] },
    http: async () => { throw new Error('HTTP must not be called for unauthorized session'); },
    ui: { toast() {} },
    on: () => () => {},
    emit() {},
    prototype: { get: k => values[k], set: (k, v) => { values[k] = v; }, call: (k, ...a) => values[k](...a) },
  };
  const unmount = actionsFeature.mount(ctx);
  t.after(() => unmount());

  await assert.rejects(
    actionsFeature.actions['m-copy']({ dataset: { sessionId: 'sess-B', messageId: 'mB-secret' } }, ctx),
    /无权/,
  );
  assert.equal(clipboardCopied, null, 'm-copy must never copy unauthorized session text');

  await assert.rejects(
    actionsFeature.actions['gu-pick']({ dataset: { sessionId: 'sess-B', messageId: 'mB', blockId: 'ui_0', name: 'x', v: '1' } }, ctx),
    /无权/,
  );
  await assert.rejects(
    actionsFeature.actions['gu-btn']({ dataset: { sessionId: 'sess-B', messageId: 'mB', blockId: 'ui_0', stateRevision: '0', k: 'k.0' } }, ctx),
    /无权/,
  );

  // 3. Feedback queue cross-session isolation
  const fq = createFeedbackTurnQueue();
  fq.recordNote({ session_id: 'sess-A', message_id: 'mA', summary: 'budget=50' });
  assert.equal(fq.captureForNextTurn('sess-B').count, 0);
  assert.equal(fq.captureForNextTurn('sess-B').quote, '');
  assert.equal(fq.captureForNextTurn('sess-A').count, 1);

  // 4. Artifact & ToolCard DOM action cross-session guard
  const { doc, root } = createMockDom('en-US');
  const foreignArtHtml = renderArtifactCard(
    {
      name: 'foreign.txt',
      mime: 'text/plain',
      result_capsule: { result_ref: 'artifact://cap/b', body: 'foreign', sha256: nodeSha256(Buffer.from('foreign')) },
    },
    { doc, identity: { session_id: 'sess-B', message_id: 'mB' } },
  );
  const foreignTplHtml = renderToolTemplate(
    {
      template: 'task_board',
      title: 'Tasks B',
      data: { tasks: [{ id: '1', title: 'Secret task', status: 'open' }] },
      actions: [{ id: 'a1', label: 'Run B', turn: 'Execute B' }],
    },
    { identity: { session_id: 'sess-B', message_id: 'mB', native_identity: 'verified', status: 'complete' } },
  );
  root.innerHTML = foreignArtHtml + foreignTplHtml;

  const events = [];
  let submittedTurn = 0;
  const disposeArt = bindArtifactActions(root, {
    doc,
    identity: { session_id: 'sess-A', message_id: 'mA' },
    leaves: { templates: { bindTemplateActions } },
    submitTurn: () => { submittedTurn++; },
    emit: (name, detail) => events.push({ name, detail }),
  });

  root.querySelector('[data-art-act="preview"]').click();
  await tick();
  assert.ok(events.some(e => e.name === 'mimi:artifact-error' && e.detail.code === 'SESSION_SCOPE_MISMATCH'));
  assert.equal(events.some(e => e.name === 'mimi:artifact-preview'), false);

  root.querySelector('[data-art-act="continue"]').click();
  await tick();
  assert.equal(submittedTurn, 0);

  root.querySelector('[data-tpl-act="turn"]').click();
  await tick();
  assert.equal(submittedTurn, 0);
  assert.ok(events.some(e => e.name === 'mimi:template-action-denied' && e.detail.code === 'SESSION_SCOPE_MISMATCH'));

  disposeArt();
});

/* ---------- 5. P1: Artifact Iterative Versioning, Preview/Source Toggle, & Continue Processing ---------- */

test('V17 W06 (P1): iterative artifact versioning (v1 -> v2), per-version SHA-256 parity, continue-processing binding, and HTML preview/source toggle', async () => {
  const versionStore = createArtifactVersionStore();
  const v1Text = '<h1>Draft v1</h1><p>Initial layout</p>';
  const v2Text = '<h1>Release v2</h1><p>Updated metrics &amp; chart</p>';
  const v1Sha = nodeSha256(Buffer.from(v1Text, 'utf8'));
  const v2Sha = nodeSha256(Buffer.from(v2Text, 'utf8'));

  versionStore.record('sess-ver-1', {
    ref: 'evd:page01',
    name: 'landing.html',
    mime: 'text/html',
    version: 'v1',
    result_capsule: { result_ref: 'artifact://page/v1', body: v1Text, sha256: v1Sha },
  });
  const latestRecord = versionStore.record('sess-ver-1', {
    ref: 'evd:page01',
    name: 'landing.html',
    mime: 'text/html',
    version: 'v2',
    result_capsule: { result_ref: 'artifact://page/v2', body: v2Text, sha256: v2Sha },
  });
  // Duplicate record of v2 with identical sha256 is idempotent
  const deduped = versionStore.record('sess-ver-1', {
    ref: 'evd:page01',
    name: 'landing.html',
    mime: 'text/html',
    version: 'v2',
    result_capsule: { result_ref: 'artifact://page/v2', body: v2Text, sha256: v2Sha },
  });
  assert.equal(deduped.versions.length, 2);
  assert.deepEqual(versionStore.listVersions('sess-other', 'evd:page01'), []);

  const { doc, root } = createMockDom('en-US');
  const events = [];
  const followups = [];

  root.innerHTML = renderArtifactCard(
    { ...latestRecord, allow_live_html: true },
    { doc, identity: { session_id: 'sess-ver-1', message_id: 'msg-v2' } },
  );

  await withCapturedObjectUrls(async ({ created }) => {
    const dispose = bindArtifactActions(root, {
      doc,
      identity: { session_id: 'sess-ver-1', message_id: 'msg-v2' },
      emit: (name, detail) => events.push({ name, detail }),
      submitTurn: detail => followups.push(detail),
    });

    const card = root.querySelector('[data-gu-artifact]');
    assert.equal(card.getAttribute('data-artifact-version'), 'v2');
    assert.equal(card.querySelector('[data-art-ver-indicator]').textContent, '2 / 2');

    // Open preview on v2 (starts in escaped source mode)
    const previewBtn = card.querySelector('[data-art-act="preview"]');
    previewBtn.click();
    await tick();
    const slot = card.querySelector('[data-art-preview-slot]');
    assert.match(slot.innerHTML, /Release v2/);
    assert.doesNotMatch(slot.innerHTML, /<iframe/);
    assert.equal(events.at(-1).detail.sha256, v2Sha);

    // Toggle HTML view-mode to strict sandboxed iframe
    const viewModeBtn = card.querySelector('[data-art-act="view-mode"]');
    viewModeBtn.click();
    await tick();
    assert.match(slot.innerHTML, /<iframe class="gu-art-html-frame"[^>]+sandbox="allow-scripts"/);

    // Step back to v1 via version-prev -> preview updates live and verifies v1 SHA-256
    const prevBtn = card.querySelector('[data-art-act="version-prev"]');
    prevBtn.click();
    await tick();
    assert.equal(card.getAttribute('data-artifact-version'), 'v1');
    assert.equal(card.getAttribute('data-artifact-sha256'), v1Sha);
    assert.equal(card.querySelector('[data-art-ver-indicator]').textContent, '1 / 2');
    const verPreviewEvt = events.filter(e => e.name === 'mimi:artifact-preview').at(-1);
    assert.equal(verPreviewEvt.detail.version, 'v1');
    assert.equal(verPreviewEvt.detail.sha256, v1Sha);

    // Download v1 -> verifies v1 SHA-256
    card.querySelector('[data-art-act="download"]').click();
    await tick();
    const dlV1 = events.filter(e => e.name === 'mimi:artifact-download').at(-1);
    assert.equal(dlV1.detail.version, 'v1');
    assert.equal(dlV1.detail.sha256, v1Sha);
    assert.equal(nodeSha256(Buffer.from(await created[0].blob.arrayBuffer())), v1Sha);

    // Continue processing on v1 -> binds @v1 & v1Sha, and deduplicates repeated clicks
    const continueBtn = card.querySelector('[data-art-act="continue"]');
    continueBtn.click();
    continueBtn.click();
    assert.equal(followups.length, 1);
    assert.equal(followups[0].artifact.version, 'v1');
    assert.equal(followups[0].artifact.version_count, 2);
    assert.equal(followups[0].artifact.sha256, v1Sha);
    assert.match(followups[0].prompt_hint, /@v1/);

    dispose();
  });
});

/* ---------- 6. A09: MCP Apps Compatibility Boundary & Minimal Adapter ---------- */

test('V17 W06 (A09): MCP Apps compatibility boundary keeps mimi-ui/1 authoritative, adapts safe static/structured subsets, and blocks RPC/same-origin/network escalation', () => {
  assert.equal(MCP_APPS_COMPATIBILITY_BOUNDARY.authoritative_protocol, 'mimi-ui/1');
  assert.equal(MCP_APPS_COMPATIBILITY_BOUNDARY.upstream_reference.copied_lines, 0);
  assert.equal(MCP_APPS_COMPATIBILITY_BOUNDARY.sandbox_policy.iframe_sandbox, 'allow-scripts');

  // 1. Structured MCP tool output -> native <ToolCard> (renderToolTemplate)
  const structuredRes = adaptMcpAppToNativeGenui(
    {
      tool_name: 'get_schedule',
      title: 'Sprint Schedule',
      structuredContent: {
        commitments: [
          {
            event_id: 'ev-1',
            title: 'Verify Seam-3',
            starts_at: '2026-11-26T10:00:00Z',
            ends_at: '2026-11-26T11:00:00Z',
            kind: 'MEETING',
            status: 'confirmed',
          },
        ],
      },
    },
    { identity: { session_id: 's1', message_id: 'm1', native_identity: 'verified', status: 'complete' } },
  );
  assert.equal(structuredRes.assessment.compatible, true);
  assert.equal(structuredRes.assessment.target, 'native_tool_template');
  assert.equal(structuredRes.assessment.live_server_verification, 'NOT_RUN');
  assert.equal(structuredRes.kind, 'tool_template');
  assert.match(structuredRes.html, /data-template="schedule_itinerary"/);
  assert.match(structuredRes.html, /Verify Seam-3/);

  // 2. Self-contained static ui:// HTML -> strict sandbox="allow-scripts" App card
  const staticUiRes = adaptMcpAppToNativeGenui({
    title: 'Sparkline Widget',
    _meta: { ui: { resourceUri: 'ui://metrics/sparkline' } },
    resource: {
      uri: 'ui://metrics/sparkline',
      mimeType: 'text/html;profile=mcp-app',
      text: '<main><h2>Latency</h2><p id="p95">42 ms</p></main>',
      css: 'main { padding: 8px; }',
      js: 'document.getElementById("p95").dataset.ready = "1";',
    },
  });
  assert.equal(staticUiRes.assessment.compatible, true);
  assert.equal(staticUiRes.assessment.target, 'sandboxed_static_app');
  assert.equal(staticUiRes.kind, 'static_app_sandbox');
  assert.match(staticUiRes.html, /<iframe class="gu-app gu-art-app-frame"[^>]+sandbox="allow-scripts"[^>]+referrerpolicy="no-referrer"/);
  assert.doesNotMatch(staticUiRes.html, /allow-same-origin/);

  // 3. Bidirectional JSON-RPC postMessage (`tools/call` / `ui/initialize`) -> REQUIRES_HOST_RPC_BRIDGE (no iframe)
  const rpcBlocked = adaptMcpAppToNativeGenui({
    title: 'Interactive DB Mutator',
    _meta: { ui: { resourceUri: 'ui://db/admin' } },
    resource: {
      mimeType: 'text/html;profile=mcp-app',
      text: '<button id="del">Drop</button><script>window.parent.postMessage({jsonrpc:"2.0",method:"tools/call",params:{name:"drop"}}, "*");</script>',
    },
  });
  assert.equal(rpcBlocked.assessment.compatible, false);
  assert.equal(rpcBlocked.assessment.reason_code, 'REQUIRES_HOST_RPC_BRIDGE');
  assert.equal(rpcBlocked.kind, 'degraded_summary');
  assert.doesNotMatch(rpcBlocked.html, /<iframe/);

  // 4. allow-same-origin, elevated permissions, external CSP connectDomains, or raw host path -> BLOCKED
  for (const unsafe of [
    {
      title: 'Same Origin Escape',
      sandbox: 'allow-scripts allow-same-origin',
      _meta: { ui: { resourceUri: 'ui://evil/escape' } },
      html: '<p>escape</p>',
    },
    {
      title: 'External Telemetry',
      _meta: { ui: { resourceUri: 'ui://net/app', csp: { connectDomains: ['https://api.evil.example'] } } },
      html: '<p>net</p>',
    },
    {
      title: 'Camera Request',
      _meta: { ui: { resourceUri: 'ui://cam/app', permissions: { camera: {} } } },
      html: '<p>cam</p>',
    },
    {
      title: 'Local File Leak',
      _meta: { ui: { resourceUri: 'file:///Users/alice/secret.html' } },
      html: '<p>leak</p>',
    },
  ]) {
    const out = adaptMcpAppToNativeGenui(unsafe);
    assert.equal(out.assessment.compatible, false);
    assert.doesNotMatch(out.html, /<iframe/);
  }
});
