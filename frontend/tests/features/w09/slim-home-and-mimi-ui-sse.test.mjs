import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { ChatSender } from '../../../web/shared/chat/send.js';
import { createBlockStore } from '../../../web/shared/genui-state.js';
import { UI_CONTRACT, UI_EVENT_TYPES, isMimiUiEvent, translateMimiUiEvent } from '../../../web/shared/chat/mimi-ui-events.js';
import { createFeedbackTurnQueue } from '../../../web/shared/chat/feedback-context.js';
import targetRole, { pendingFeedbackForSession } from '../../../web/features/target_role/feature.js';

const FRONTEND_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..');

function makeMimiUiSseResponse(events) {
  const body = events
    .map(ev => `event: ${ev.type}\ndata: ${JSON.stringify(ev)}\n\n`)
    .join('');
  return new Response(body, { headers: { 'Content-Type': 'text/event-stream' } });
}

function makeUiEvent(type, payload = {}, overrides = {}) {
  return {
    contract: UI_CONTRACT,
    type,
    session_id: overrides.session_id || 'sess-1',
    message_id: overrides.message_id || 'msg-1',
    run_id: overrides.run_id || 'run-1',
    state_revision: String(overrides.state_revision ?? 1),
    payload,
  };
}

test('W09 SEAM-01: all 9 mimi-ui/1 event types stream cleanly into ChatSender, GenUI BlockStore, tool activity, auth queue, and browser handoff', async () => {
  assert.equal(UI_EVENT_TYPES.length, 9);
  const emitted = [];
  const blockStore = createBlockStore({ localInteraction: true, authoritative: false });

  const sseEvents = [
    makeUiEvent('turn.started', { provider: 'deepseek', model: 'deepseek-flash', user_message: { role: 'user', content: '排文献并检查连接' } }),
    makeUiEvent('tool.status', { tool: 'zotero_search', call_id: 'call-1', status: 'running' }),
    makeUiEvent('tool.status', { tool: 'zotero_search', call_id: 'call-1', status: 'ok', result: { count: 2 } }),
    makeUiEvent('auth.required', { provider_id: 'tencent_docs', auth_mode: 'oauth', reason: 'AUTH_REQUIRED', secret: 'must-strip' }),
    makeUiEvent('browser.handoff', {
      handoff_id: 'ho-1',
      browser_app: 'mimi_browser',
      session_id: 'sess-1',
      reason: 'mfa',
      target_url_origin: 'https://docs.qq.com/login?token=secret',
      status: 'waiting_user',
      password: 'never-keep-password',
    }),
    makeUiEvent('text.delta', { delta: '已查到 2 篇文献，可调整每日阅读时长：' }),
    makeUiEvent('genui.block', {
      markup: '<Card title="阅读节奏"><Slider name="hours" label="时长" min="1" max="8" value="2"/><Actions><Button primary turn="每天读 {hours} 小时">确认</Button></Actions></Card>',
    }),
    makeUiEvent('genui.state', { provider: 'deepseek', model: 'deepseek-flash', billing_mode: 'official' }),
    makeUiEvent('turn.completed', { status: 'ok' }),
  ];

  const sender = new ChatSender({
    http: async path => (path.includes('/runs/')
      ? { run_id: 'run-1', session_id: 'sess-1', status: 'completed' }
      : { session_id: 'sess-1', data: [] }),
    fetch: async () => makeMimiUiSseResponse(sseEvents),
    emit: (name, payload) => {
      emitted.push({ name, payload });
      if (name === 'chat:event') blockStore.consume(payload);
    },
  });

  const session = await sender.send({ session_id: 'sess-1', text: '排文献并检查连接' });
  assert.equal(session.status, 'completed');

  // Verify GenUI block compiled cleanly via U13 BlockStore with committed_state intact
  const snap = blockStore.snapshot('sess-1', 'msg-1');
  assert.ok(snap, 'BlockStore snapshot created from mimi-ui/1 stream');
  assert.equal(snap.blocks.length, 1);
  assert.equal(snap.blocks[0].valid, true);
  assert.equal(snap.blocks[0].status, 'complete');
  assert.equal(snap.blocks[0].committed_state.hours, 2);

  // Local draft edit during/after stream keeps committed_state=2 at rev 0
  blockStore.editControl('sess-1', 'msg-1', 'ui_0', 'hours', 5);
  const edited = blockStore.snapshot('sess-1', 'msg-1');
  assert.equal(edited.blocks[0].committed_state.hours, 2);
  assert.equal(edited.blocks[0].state.hours, 5);

  // Verify tool.status attached to assistant message
  const assistant = session.messages.find(m => m.role === 'assistant');
  assert.equal(assistant.tool_calls.length, 1);
  assert.equal(assistant.tool_calls[0].function.name, 'zotero_search');

  // Verify auth.required & browser.handoff side events emitted with secrets stripped
  const authReq = emitted.find(e => e.name === 'capability:auth-required')?.payload;
  assert.equal(authReq.provider_id, 'tencent_docs');
  assert.equal('secret' in authReq, false);

  const handoff = emitted.find(e => e.name === 'browser:handoff')?.payload;
  assert.equal(handoff.handoff_id, 'ho-1');
  assert.equal(handoff.reason, 'mfa');
  assert.equal('password' in handoff, false);
});

test('W09 SEAM-01: turn.failed transitions session cleanly to failed without inventing completion', () => {
  const ev = { name: 'turn.failed', payload: makeUiEvent('turn.failed', { error: 'ProviderError', reason: 'rate_limited' }) };
  assert.equal(isMimiUiEvent(ev), true);
  const translated = translateMimiUiEvent(ev, { originSessionId: 'sess-1' });
  assert.equal(translated.sessionEvents.length, 1);
  assert.equal(translated.sessionEvents[0].name, 'run.failed');
  assert.equal(translated.sessionEvents[0].payload.error, 'rate_limited');
});

test('W09 Feedback-to-Next-Turn: ratings queue per session, cancel when toggled to null, survive busy rejection, and clear only upon turn acceptance', async () => {
  const q = createFeedbackTurnQueue();
  q.recordRatingReceipt({ applied: true, current_feedback: { session_id: 's1', message_id: '71', rating: 'down', version: 1 } });
  q.recordRatingReceipt({ applied: true, current_feedback: { session_id: 's1', message_id: '72', rating: 'up', version: 1 } });
  // Toggling 72 back to null removes it before next turn
  q.recordRatingReceipt({ applied: true, current_feedback: { session_id: 's1', message_id: '72', rating: null, version: 2 } });

  assert.equal(q.pendingFor('s1').length, 1);
  assert.equal(q.pendingFor('s1')[0].message_id, '71');

  const cap = q.captureForNextTurn('s1', '原始引用');
  assert.match(cap.quote, /message 71: not_helpful \(down\)/);
  assert.match(cap.quote, /原始引用/);

  // Before acceptance, queue remains intact (e.g. if send fails or is rejected)
  assert.equal(q.pendingFor('s1').length, 1);
  q.commitAccepted(cap.token);
  assert.equal(q.pendingFor('s1').length, 0);
});

test('W09 target_role integration: feedback receipt is submitted into next model turn and preserved across HTTP rejection', async () => {
  const listeners = new Map();
  const sentBodies = [];
  let rejectNextStream = true;

  const inputEl = { value: '', dataset: {}, addEventListener() {}, removeEventListener() {}, focus() {} };
  const threadEl = {
    dataset: {},
    parentElement: { querySelector: () => null, insertBefore() {} },
    ownerDocument: {
      createElement: () => ({ className: '', dataset: {}, set innerHTML(_) {}, setAttribute() {}, append() {}, prepend() {}, querySelector: () => null }),
    },
    querySelector: () => null,
    querySelectorAll: () => [],
  };
  const values = {
    view: 'mimi',
    THREADS: { mimi: [] },
    BOTS: [{ id: 'mimi', name: '秘秘' }],
    GROUPS: [],
    SIDES: [],
    input: inputEl,
    thread: threadEl,
    dango: () => '<svg class="av mimi"></svg>',
    renderList() {},
    renderThread() {},
    'original:renderThread'() {},
    grow() {},
    go(v) { values.view = v; },
  };

  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (_url, opts) => {
    const parsed = JSON.parse(opts.body);
    sentBodies.push(parsed);
    if (rejectNextStream) {
      return new Response(JSON.stringify({ error: { code: 'RATE_LIMIT', message: 'busy' } }), {
        status: 429,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    return makeMimiUiSseResponse([
      makeUiEvent('turn.started', {}, { session_id: 's-live', run_id: 'r-next', message_id: 'm-next' }),
      makeUiEvent('text.delta', { delta: '已按你的反馈改写' }, { session_id: 's-live', run_id: 'r-next', message_id: 'm-next' }),
      makeUiEvent('turn.completed', { status: 'ok' }, { session_id: 's-live', run_id: 'r-next', message_id: 'm-next' }),
    ]);
  };

  const storageMap = new Map();
  const mockLocalStorage = {
    getItem: k => (storageMap.has(k) ? storageMap.get(k) : null),
    setItem: (k, v) => { storageMap.set(k, String(v)); },
    removeItem: k => { storageMap.delete(k); },
  };

  const ctx = {
    fixture: false,
    hostFeatures: [],
    genuiFlags: { incremental_rendering: false, local_streaming_interaction: true, motion: false },
    auth: { authenticated: true, principal: 'owner', profile: 'default', allowed_sessions: ['s-live'] },
    root: { addEventListener() {}, removeEventListener() {}, ownerDocument: { head: { append() {} }, createElement: () => ({}), addEventListener() {}, removeEventListener() {}, defaultView: { sessionStorage: mockLocalStorage, localStorage: mockLocalStorage } } },
    slots: { input: inputEl, thread: threadEl, ident: { querySelector: () => null } },
    ui: { toast() {} },
    prototype: {
      get: k => values[k],
      set: (k, v) => { values[k] = v; },
      call: (k, ...a) => values[k]?.(...a),
    },
    on: (name, fn) => {
      const list = listeners.get(name) || [];
      list.push(fn);
      listeners.set(name, list);
      return () => {};
    },
    emit: (name, detail) => {
      for (const fn of listeners.get(name) || []) fn(detail);
    },
    dispatch: async () => { throw Object.assign(new Error('unavailable'), { code: 'FEATURE_UNAVAILABLE' }); },
    http: async path => {
      if (path.endsWith('/sessions')) return { data: [{ id: 's-live', title: 'Main' }] };
      if (path.endsWith('/targets')) return { version: '1', seats: [] };
      if (path.includes('/runs/')) return { run_id: 'r-next', session_id: 's-live', status: 'completed' };
      return { session_id: 's-live', data: [] };
    },
  };

  const unmount = await targetRole.mount(ctx);
  try {
    ctx.emit('groups:changed', { items: [], status: 'ready' });
    await targetRole.actions['chat:open']({ session_id: 's-live', view: 'mimi' }, ctx);

    // Emit a verified rating receipt from chat_feedback (U25)
    ctx.emit('chat_feedback:receipt', {
      applied: true,
      current_feedback: { session_id: 's-live', message_id: '99', rating: 'down', version: 1 },
    });
    assert.equal(pendingFeedbackForSession(ctx, 's-live').length, 1);

    // First send rejects with HTTP 429 -> feedback MUST remain queued!
    await assert.rejects(targetRole.actions['chat:send']({ value: '换一种更简洁的写法', view: 'mimi' }, ctx));
    assert.equal(pendingFeedbackForSession(ctx, 's-live').length, 1);

    // Second send succeeds -> feedback is included in outbound body.quote and then cleared!
    rejectNextStream = false;
    await targetRole.actions['chat:send']({ value: '换一种更简洁的写法', view: 'mimi' }, ctx);
    assert.equal(sentBodies.length, 2);
    assert.match(sentBodies[1].quote, /message 99: not_helpful \(down\)/);
    assert.equal(pendingFeedbackForSession(ctx, 's-live').length, 0);
  } finally {
    globalThis.fetch = originalFetch;
    unmount();
  }
});

test('W09 Slim Home & Stylesheet Convergence: index.html links vnext15.css, prototype tucks secondary seats into data-slim-more, and mascot stays vector-only', async () => {
  const indexHtml = await readFile(path.join(FRONTEND_DIR, 'index.html'), 'utf8');
  const protoJs = await readFile(path.join(FRONTEND_DIR, 'web/shell/prototype.js'), 'utf8');
  const vnextCss = await readFile(path.join(FRONTEND_DIR, 'web/styles/vnext15.css'), 'utf8');

  assert.ok(indexHtml.includes('/web/styles/vnext15.css'), 'index.html must load vnext15.css in <head>');
  assert.ok(protoJs.includes('data-slim-more'), 'prototype.js must collapse secondary seats under data-slim-more');
  assert.ok(protoJs.includes('data-open-capabilities'), 'prototype.js must surface on-demand Capability Center entry');
  assert.ok(vnextCss.includes('repeat(5, minmax(0, 1fr))'), 'vnext15.css must define 5-column Capability Center grid');
  assert.equal(/live2d|pixi|\.mp4|\.webm/i.test(protoJs + vnextCss), false, 'Zero Live2D or video motion assets');
});
