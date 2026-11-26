import { describe, test, expect } from 'bun:test';
import attachmentFeature, {
  createAttachmentController,
  getAttachments,
} from '../../../web/features/attachments/feature.js';
import { createRuntime } from '../../../web/shell/runtime.js';
import { materialEnvelope } from '../../../web/shared/materials/client.js';

function makeRef({
  session_id = 'sess-a',
  request_key = 'req-1',
  sha256 = 'b'.repeat(64),
  mime = 'application/pdf',
  original_name = 'report.pdf',
} = {}) {
  return {
    source_ref: { surface: 'ui26-attachments', session_id, request_key },
    revision: request_key,
    sha256,
    mime,
    original_name,
    blob_ref: `blob:${sha256.slice(0, 12)}/original`,
    fetched_at: '2026-11-26T12:00:00Z',
    locators: [],
    kind: 'original',
  };
}

function createAttachDom() {
  const listeners = new Map();
  const docListeners = new Map();
  const chips = [];
  const historyNodes = [];

  function makeChipNode(labelText, idx) {
    const children = [];
    const dataset = {};
    const attrs = new Map();
    const unattachBtn = {
      dataset: { act: 'unattach', i: String(idx) },
      setAttribute(k, v) { attrs.set(`unattach:${k}`, v); },
      getAttribute(k) { return attrs.get(`unattach:${k}`) ?? null; },
    };
    const textNode = { nodeType: 3, data: labelText };
    return {
      dataset,
      childNodes: [textNode, unattachBtn],
      children,
      append(btn) { children.push(btn); },
      setAttribute(k, v) { attrs.set(k, v); },
      getAttribute(k) { return attrs.get(k) ?? null; },
      querySelector(sel) {
        if (sel === '[data-act="unattach"]') return unattachBtn;
        if (sel.includes('attachment-retry')) {
          return children.find(c => c.dataset?.act === 'attachment-retry' || c.dataset?.act === 'attachment-cancel') || null;
        }
        if (sel.includes('attachment-preview')) {
          return children.find(c => c.dataset?.act === 'attachment-preview') || null;
        }
        return null;
      },
    };
  }

  const ownerDocument = {
    createElement(tag) {
      return {
        tagName: String(tag).toUpperCase(),
        type: '',
        className: '',
        textContent: '',
        dataset: {},
        children: [],
        ownerDocument,
        append(child) {
          child.parent = this;
          this.children.push(child);
        },
        remove() {
          if (!this.parent) return;
          const idx = this.parent.children.indexOf(this);
          if (idx >= 0) this.parent.children.splice(idx, 1);
        },
        querySelector(sel) {
          if (sel === '[data-material-history]') {
            return this.children.find(c => c.dataset?.materialHistory != null) || null;
          }
          return null;
        },
        click() { this.clicked = true; },
        decode: async () => {},
        naturalWidth: 640,
        naturalHeight: 480,
      };
    },
    querySelectorAll() { return []; },
    addEventListener(t, fn) { docListeners.set(t, [...(docListeners.get(t) || []), fn]); },
    removeEventListener(t, fn) { docListeners.set(t, (docListeners.get(t) || []).filter(x => x !== fn)); },
  };

  const attachEl = {
    ownerDocument,
    querySelectorAll(sel) {
      return sel === '.chip' ? chips : [];
    },
  };

  const composerEl = {
    addEventListener(t, fn) { listeners.set(t, [...(listeners.get(t) || []), fn]); },
    removeEventListener(t, fn) { listeners.set(t, (listeners.get(t) || []).filter(x => x !== fn)); },
    dispatch(t, ev) {
      for (const fn of [...(listeners.get(t) || [])]) fn(ev);
    },
  };

  const root = {
    id: 'app',
    ownerDocument,
    querySelector(sel) {
      if (sel === '#attach') return attachEl;
      if (sel === '#composer') return composerEl;
      return null;
    },
    querySelectorAll(sel) {
      if (sel === '[data-session-id][data-message-id]') return historyNodes;
      return [];
    },
  };

  return {
    root,
    attachEl,
    composerEl,
    chips,
    historyNodes,
    composerListeners: listeners,
    syncChips(attached) {
      chips.length = 0;
      attached.forEach((entry, idx) => chips.push(makeChipNode(entry.name, idx)));
    },
    addHistoryMessageNode(sessionId, messageId) {
      const node = ownerDocument.createElement('div');
      node.isConnected = true;
      node.dataset = { sessionId, messageId: String(messageId) };
      historyNodes.push(node);
      return node;
    },
  };
}

describe('V17 W05 — Attachment upload, abort/cancel, dedup, failure readback, and submit binding', () => {
  test('1. Real upload: normalizes charset MIME, infers empty WKWebView MIME by extension, sanitizes unnamed paste files, and recovers active multi-session draft', async () => {
    const dom = createAttachDom();
    const uploadedBodies = [];
    const allowedMimes = ['application/pdf', 'image/png', 'image/jpeg', 'text/plain'];

    const prevDesc = Object.getOwnPropertyDescriptor(globalThis, 'sessionStorage');
    const storageMap = new Map([
      ['ui26-drafts:v1:["user-1","work"]', JSON.stringify({ active: 'sess-b', drafts: {} })],
    ]);
    Object.defineProperty(globalThis, 'sessionStorage', {
      value: {
        getItem: k => storageMap.get(k) ?? null,
        setItem: (k, v) => storageMap.set(k, String(v)),
        removeItem: k => storageMap.delete(k),
      },
      configurable: true,
      writable: true,
    });

    try {
      const proto = { view: 'mimi', attached: [], input: { focus() {} } };
      const runtime = createRuntime({
        root: dom.root,
        auth: {
          authenticated: true,
          principal: 'user-1',
          profile: 'work',
          allowed_sessions: ['sess-a', 'sess-b'],
        },
        ui: { toast() {} },
        http: async (route, options = {}) => {
          if (route.includes('/policy?')) {
            return { max_bytes: 4096, allowed_mimes: allowedMimes };
          }
          if (route.endsWith('/upload')) {
            uploadedBodies.push(options.body);
            const sha = String(uploadedBodies.length).padStart(64, 'a');
            return {
              ...options.body,
              status: 'registered',
              material_ref: makeRef({
                session_id: options.body.session_id,
                request_key: options.body.request_key,
                sha256: sha,
                mime: options.body.declared_mime,
                original_name: options.body.original_name,
              }),
            };
          }
          if (route.includes('/links/lookup')) return { receipts: [] };
          throw new Error(`Unexpected route: ${route}`);
        },
      });
      runtime.attachPrototype({
        get: k => proto[k],
        set: (k, v) => { proto[k] = v; },
        call: name => { if (name === 'renderAttach') dom.syncChips(proto.attached); },
      });

      await runtime.mount(attachmentFeature, 'attachments');
      const api = getAttachments(runtime.ctx);

      // Verify Bun's `text/plain;charset=utf-8`, WKWebView empty `type: ''` on `.md` & `.jpg`, and unnamed pasted PNG
      const txtFile = new File(['hello world'], 'notes.txt', { type: 'text/plain' });
      expect(txtFile.type).toContain('charset'); // Confirms real runtime charset parameter
      const mdNoMime = new File(['# Heading'], 'README.md', { type: '' }); // Falls back to text/plain per policy!
      const jpgAlias = new File(['jpeg-bytes'], 'photo.jpg', { type: 'IMAGE/JPG; param=1' });
      const pastedUnnamed = new File(['png-bytes'], '', { type: 'image/png' });

      await api.select([txtFile, mdNoMime, jpgAlias]);

      // Simulate clipboard paste on #composer
      let prevented = false;
      dom.composerEl.dispatch('paste', {
        clipboardData: {
          items: [{ kind: 'file', getAsFile: () => pastedUnnamed }],
        },
        preventDefault() { prevented = true; },
      });
      await new Promise(r => setTimeout(r, 20));

      expect(prevented).toBe(true);
      expect(uploadedBodies.length).toBe(4);
      // Session recovered from sessionStorage ('sess-b') even when view === 'mimi' and allowed_sessions has 2 entries
      expect(uploadedBodies.map(b => b.session_id)).toEqual(['sess-b', 'sess-b', 'sess-b', 'sess-b']);
      expect(uploadedBodies.map(b => b.declared_mime)).toEqual([
        'text/plain',
        'text/plain',
        'image/jpeg',
        'image/png',
      ]);
      expect(uploadedBodies.map(b => b.original_name)).toEqual([
        'notes.txt',
        'README.md',
        'photo.jpg',
        'pasted-image.png',
      ]);
      expect(api.items().map(i => i.status)).toEqual(['registered', 'registered', 'registered', 'registered']);

      runtime.dispose();
      expect(dom.composerListeners.get('paste')?.length || 0).toBe(0);
    } finally {
      if (prevDesc) {
        Object.defineProperty(globalThis, 'sessionStorage', prevDesc);
      } else {
        delete globalThis.sessionStorage;
      }
    }
  });

  test('2. Abort/cancel upload: aborts in-flight HTTP via AbortSignal, skips upload if cancelled during policy, prevents cancelled->registered race, and guards out-of-bounds remove', async () => {
    const dom = createAttachDom();
    let observedSignal = null;
    let uploadCalls = 0;
    let releasePolicy = null;

    const proto = { view: 'sess-a', attached: [] };
    const ctx = {
      auth: { authenticated: true, principal: 'p', profile: 't', allowed_sessions: ['sess-a'] },
      root: dom.root,
      ui: { toast() {} },
      emit() {},
      prototype: {
        get: k => proto[k],
        set: (k, v) => { proto[k] = v; },
        call: name => { if (name === 'renderAttach') dom.syncChips(proto.attached); },
      },
      http: async (route, options = {}) => {
        if (route.includes('/policy?')) {
          if (releasePolicy) await releasePolicy;
          return { max_bytes: 4096, allowed_mimes: ['application/pdf'] };
        }
        if (route.endsWith('/upload')) {
          uploadCalls += 1;
          observedSignal = options.signal;
          return await new Promise((resolve, reject) => {
            options.signal?.addEventListener('abort', () => {
              reject(new DOMException('The operation was aborted.', 'AbortError'));
            });
          });
        }
        if (route.includes('/lookup?')) {
          throw Object.assign(new Error('upload_not_found'), { status: 404, code: 'upload_not_found' });
        }
        if (route.includes('/links/lookup')) return { receipts: [] };
        throw new Error(`Unexpected route: ${route}`);
      },
    };

    const api = createAttachmentController(ctx);
    api.setSession('sess-a');

    // Case A: In-flight HTTP upload aborted via AbortSignal
    const f1 = new File(['%PDF-1.4\nin-flight'], 'inflight.pdf', { type: 'application/pdf' });
    const selectTask1 = api.select([f1]);
    await new Promise(r => setTimeout(r, 10));
    expect(uploadCalls).toBe(1);
    expect(observedSignal).not.toBeNull();
    expect(observedSignal.aborted).toBe(false);

    const item1 = api.items()[0];
    await api.cancel(item1);
    await selectTask1;

    expect(observedSignal.aborted).toBe(true);
    expect(item1.status).toBe('cancelled');
    expect(proto.attached.length).toBe(0);

    // Case B: Cancelled while policy() is still pending -> upload() is NEVER invoked!
    let finishPolicy;
    releasePolicy = new Promise(r => { finishPolicy = r; });
    const f2 = new File(['%PDF-1.4\nearly-cancel'], 'early.pdf', { type: 'application/pdf' });
    const selectTask2 = api.select([f2]);
    await new Promise(r => setTimeout(r, 5));
    const item2 = api.items()[1];
    const cancelTask2 = api.cancel(item2);
    finishPolicy();
    await selectTask2;
    await cancelTask2;

    expect(uploadCalls).toBe(1); // Still 1: second upload never hit network!
    expect(item2.status).toBe('cancelled');

    // Case C: Out-of-bounds remove(99) is a safe no-op (never throws TypeError)
    await expect(api.remove(99)).resolves.toBeNull();
    api.dispose();
  });

  test('3. Duplicate filename collision & dedup: disambiguates colliding names in active draft, frees cancelled slot, and deduplicates identical quotes', async () => {
    const dom = createAttachDom();
    const uploadedNames = [];
    const proto = { view: 'sess-a', attached: [], input: { focus() {} } };

    const client = {
      policy: async () => ({ max_bytes: 4096, allowed_mimes: ['application/pdf', 'application/gzip'] }),
      upload: async body => {
        uploadedNames.push(body.original_name);
        const sha = String(uploadedNames.length).padStart(64, 'c');
        return {
          ...body,
          status: 'registered',
          material_ref: makeRef({
            session_id: body.session_id,
            request_key: body.request_key,
            sha256: sha,
            mime: body.declared_mime,
            original_name: body.original_name,
          }),
        };
      },
      lookup: async () => { throw Object.assign(new Error('missing'), { status: 404 }); },
      cancel: async body => ({ ...body, status: 'cancelled' }),
      bind: async body => ({ ...body, attachments: body.request_keys.map(k => ({ request_key: k, status: 'bound' })) }),
      link: async () => ({ receipts: [] }),
    };

    const ctx = {
      auth: { authenticated: true, principal: 'p', profile: 't', allowed_sessions: ['sess-a'] },
      root: dom.root,
      ui: { toast() {} },
      emit() {},
      prototype: {
        get: k => proto[k],
        set: (k, v) => { proto[k] = v; },
        call: name => { if (name === 'renderAttach') dom.syncChips(proto.attached); },
      },
      http: async () => { throw new Error('unused'); },
    };

    const api = createAttachmentController(ctx, { client });
    api.setSession('sess-a');

    // Select two same-named PDFs at once, then a third with different casing
    await api.select([
      new File(['%PDF-v1'], 'report.pdf', { type: 'application/pdf' }),
      new File(['%PDF-v2'], 'report.pdf', { type: 'application/pdf' }),
    ]);
    await api.select([
      new File(['%PDF-v3'], 'Report.PDF', { type: 'application/pdf' }),
    ]);

    expect(uploadedNames).toEqual(['report.pdf', 'report (2).pdf', 'Report (3).PDF']);

    // Cancel 'report (2).pdf' by request_key, then add another 'report.pdf' -> reuses slot (2)
    const secondKey = api.items()[1].request_key;
    await api.remove(secondKey);
    expect(api.items()[1].status).toBe('cancelled');

    await api.select([new File(['%PDF-v4'], 'report.pdf', { type: 'application/pdf' })]);
    expect(uploadedNames.at(-1)).toBe('report (2).pdf');

    // Duplicate quote calls with same (content_id, message_id, text) are deduplicated
    api.quote({ name: 'Doc 1', text: 'Doc 1', content_id: 'cid-1' });
    api.quote({ name: 'Doc 1', text: 'Doc 1', content_id: 'cid-1' });
    const activeQuotes = api.items().filter(x => x.quote && x.status !== 'cancelled');
    expect(activeQuotes.length).toBe(1);

    const prepared = api.prepareSend();
    expect(prepared.attachments.map(a => a.material_ref.original_name)).toEqual([
      'report.pdf',
      'Report (3).PDF',
      'report (2).pdf',
    ]);
    expect(prepared.quotes.length).toBe(1);
    api.dispose();
  });

  test('4. Failure readback: HTTP 4xx and 404 lookup mark failed (not unknown), while 503 lookup marks unknown and retry adopts recovered Core receipt without re-uploading', async () => {
    const dom = createAttachDom();
    const proto = { view: 'sess-a', attached: [] };
    let mode = 'reject_415';
    let uploadCount = 0;
    let lookupCount = 0;

    const client = {
      policy: async () => ({ max_bytes: 4096, allowed_mimes: ['application/pdf'] }),
      upload: async body => {
        uploadCount += 1;
        if (mode === 'reject_415') {
          throw Object.assign(new Error('Unsupported media'), { status: 415, code: 'material_type_rejected' });
        }
        if (mode === 'drop_not_saved') {
          throw new Error('socket hang up');
        }
        if (mode === 'drop_but_saved') {
          throw new Error('response stream reset');
        }
        return { ...body, status: 'registered', material_ref: makeRef(body) };
      },
      lookup: async body => {
        lookupCount += 1;
        if (mode === 'drop_not_saved') {
          throw Object.assign(new Error('upload_not_found'), { status: 404, code: 'upload_not_found' });
        }
        if (mode === 'drop_but_saved') {
          throw Object.assign(new Error('materials_host_unavailable'), { status: 503, code: 'materials_host_unavailable' });
        }
        if (mode === 'recovered_on_lookup') {
          return {
            session_id: body.session_id,
            request_key: body.request_key,
            status: 'registered',
            material_ref: makeRef({ session_id: body.session_id, request_key: body.request_key }),
          };
        }
        throw Object.assign(new Error('missing'), { status: 404 });
      },
      cancel: async body => ({ ...body, status: 'cancelled' }),
      bind: async body => ({ ...body, attachments: [] }),
      link: async () => ({ receipts: [] }),
    };

    const ctx = {
      auth: { authenticated: true, principal: 'p', profile: 't', allowed_sessions: ['sess-a'] },
      root: dom.root,
      ui: { toast() {} },
      emit() {},
      prototype: {
        get: k => proto[k],
        set: (k, v) => { proto[k] = v; },
        call: name => { if (name === 'renderAttach') dom.syncChips(proto.attached); },
      },
      http: async () => { throw new Error('unused'); },
    };

    const api = createAttachmentController(ctx, { client });
    api.setSession('sess-a');

    // 1) Explicit HTTP 415 -> 'failed' immediately, NO lookup call!
    await api.select([new File(['%PDF-bad'], 'a.pdf', { type: 'application/pdf' })]);
    expect(api.items()[0].status).toBe('failed');
    expect(api.items()[0].error).toBe('material_type_rejected');
    expect(lookupCount).toBe(0);

    // 2) Network drop + lookup 404 -> definitively 'failed' (never stuck in 'unknown')
    mode = 'drop_not_saved';
    await api.select([new File(['%PDF-drop'], 'b.pdf', { type: 'application/pdf' })]);
    expect(api.items()[1].status).toBe('failed');
    expect(lookupCount).toBe(1);

    // 3) Network drop + lookup 503 -> 'unknown'; retry() queries lookup first and recovers WITHOUT re-uploading!
    mode = 'drop_but_saved';
    await api.select([new File(['%PDF-saved'], 'c.pdf', { type: 'application/pdf' })]);
    const unknownItem = api.items()[2];
    expect(unknownItem.status).toBe('unknown');
    const uploadsBeforeRetry = uploadCount;

    mode = 'recovered_on_lookup';
    await api.retry(unknownItem.request_key);
    expect(unknownItem.status).toBe('registered');
    expect(uploadCount).toBe(uploadsBeforeRetry); // Zero extra upload calls!
    api.dispose();
  });

  test('5. Submit binding: guards empty message_id, keeps commitSend idempotent, exposes binding_unknown retry, and auto-reconciles on verified chat:projection', async () => {
    const dom = createAttachDom();
    const msgNode = dom.addHistoryMessageNode('sess-a', 'msg-user-77');
    const proto = { view: 'sess-a', attached: [] };
    let bindFails = true;
    let boundInCore = false;
    let bindCalls = 0;

    const client = {
      policy: async () => ({ max_bytes: 4096, allowed_mimes: ['application/pdf'] }),
      upload: async body => ({
        ...body,
        status: 'registered',
        material_ref: makeRef({
          session_id: body.session_id,
          request_key: body.request_key,
          original_name: body.original_name,
        }),
      }),
      lookup: async () => { throw Object.assign(new Error('missing'), { status: 404 }); },
      cancel: async body => ({ ...body, status: 'cancelled' }),
      bind: async body => {
        bindCalls += 1;
        if (bindFails) throw Object.assign(new Error('materials_host_unavailable'), { status: 503, code: 'materials_host_unavailable' });
        boundInCore = true;
        return {
          session_id: body.session_id,
          message_id: body.message_id,
          attachments: body.request_keys.map(request_key => ({ request_key, status: 'bound' })),
        };
      },
      history: async ({ session_id, message_id }) => ({
        session_id,
        message_id,
        attachments: boundInCore
          ? [{
              session_id,
              message_id,
              request_key: api.items()[0].request_key,
              status: 'bound',
              material_ref: api.items()[0].material_ref,
            }]
          : [],
      }),
      link: async () => ({ receipts: [] }),
    };

    const ctx = {
      auth: { authenticated: true, principal: 'p', profile: 't', allowed_sessions: ['sess-a'] },
      root: dom.root,
      ui: { toast() {} },
      emit() {},
      prototype: {
        get: k => proto[k],
        set: (k, v) => { proto[k] = v; },
        call: name => { if (name === 'renderAttach') dom.syncChips(proto.attached); },
      },
      http: async () => { throw new Error('unused'); },
    };

    const api = createAttachmentController(ctx, { client });
    api.setSession('sess-a');

    await api.select([new File(['%PDF-bind'], 'contract.pdf', { type: 'application/pdf' })]);
    const item = api.items()[0];
    const prepared = api.prepareSend({ request_keys: [item.request_key] });

    // Empty message_id is rejected and transitions to binding_unknown without calling client.bind
    await expect(api.commitSend(prepared.token, '')).rejects.toThrow(/绑定回执不完整|incomplete/);
    expect(bindCalls).toBe(0);
    expect(item.status).toBe('binding_unknown');
    // Chip renders a retry/recover button for binding_unknown!
    expect(dom.chips[0].querySelector('[data-act="attachment-retry"]')).not.toBeNull();

    // First real commitSend fails transiently (503) -> records last_message_id and keeps binding_unknown
    await expect(api.commitSend(prepared.token, 'msg-user-77')).rejects.toThrow();
    expect(bindCalls).toBe(1);
    expect(item.status).toBe('binding_unknown');

    // Now service recovers: clicking chip's retry(key) recovers binding using recorded message_id even without caller's token!
    bindFails = false;
    const receipt = await api.retry(item.request_key);
    expect(item.status).toBe('bound');
    expect(bindCalls).toBe(2);

    // Repeat commitSend(token, 'msg-user-77') is idempotent via committedTokens
    const repeatReceipt = await api.commitSend(prepared.token, 'msg-user-77');
    expect(repeatReceipt).toEqual(receipt);
    expect(bindCalls).toBe(2);

    // Now test automatic reconciliation via chat:projection when stream drops before commitSend was ever called!
    boundInCore = false;
    await api.select([new File(['%PDF-stream-drop'], 'dropped.pdf', { type: 'application/pdf' })]);
    const item2 = api.items()[1];
    const prepared2 = api.prepareSend();
    expect(item2.status).toBe('sending');

    // Stream drops -> chat:recover -> chat:projection arrives with verified user message carrying mimi-materials
    await api.projectHistory({
      session_id: 'sess-a',
      status: 'idle',
      messages: [
        {
          message_id: 'msg-user-77',
          session_id: 'sess-a',
          role: 'user',
          native_identity: 'verified',
          content: `Please review${prepared2.text_suffix}`,
        },
      ],
    });

    expect(item2.status).toBe('bound');
    expect(msgNode.children.length).toBe(1);
    api.dispose();
  });
});
