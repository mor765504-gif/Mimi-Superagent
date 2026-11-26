import test from 'node:test';
import assert from 'node:assert/strict';
import { ChatSession, sessionAPI } from '../../../web/shared/chat/session.js';
import {
  buildRunEventsUrl,
  normalizeStreamFrame,
  parseSSE,
  reconnectRunStream,
  runEventsStream,
} from '../../../web/shared/chat/stream.js';
import { UI_CONTRACT, translateMimiUiEvent } from '../../../web/shared/chat/mimi-ui-events.js';
import {
  conversationTarget,
  createConversationCoordinator,
} from '../../../web/features/target_role/conversations.js';

function sseResponse(frames, status = 200) {
  const body = frames.map(f => {
    if (typeof f === 'string') return f;
    const idLine = f.id !== undefined ? `id: ${f.id}\n` : '';
    const evLine = f.event ? `event: ${f.event}\n` : '';
    return `${idLine}${evLine}data: ${JSON.stringify(f.data)}\n\n`;
  }).join('');
  return new Response(body, {
    status,
    headers: { 'Content-Type': 'text/event-stream' },
  });
}

test('W03-1: identity isolation, monotonic seq dedup, out-of-order rejection, and terminal dominance', () => {
  const session = new ChatSession('sess-A');

  assert.equal(session.apply({
    name: 'run.started',
    payload: { session_id: 'sess-A', origin_session_id: 'sess-A', run_id: 'run-A', seq: 1 },
  }), true);

  // Cross-session frame MUST be rejected (no leak, no session_id mutation)
  assert.equal(session.apply({
    name: 'assistant.delta',
    payload: { session_id: 'sess-B', origin_session_id: 'sess-B', run_id: 'run-A', message_id: 'm1', delta: 'LEAK', seq: 2 },
  }), false);
  assert.equal(session.session_id, 'sess-A');
  assert.equal(session.messages.length, 0);

  // Foreign observeUiEvent MUST also be rejected
  assert.equal(session.observeUiEvent({
    name: 'mimi-ui:event',
    payload: {
      contract: UI_CONTRACT,
      type: 'tool.status',
      session_id: 'sess-B',
      origin_session_id: 'sess-B',
      run_id: 'run-B',
      payload: { tool: 'web_search', status: 'running' },
    },
  }), false);
  assert.equal(session.session_id, 'sess-A');

  // Foreign run.started cannot hijack an active non-terminal run
  assert.equal(session.apply({
    name: 'run.started',
    payload: { session_id: 'sess-A', origin_session_id: 'sess-A', run_id: 'run-hijack', seq: 1 },
  }), false);
  assert.equal(session.run_id, 'run-A');

  // Normal ordered deltas
  assert.equal(session.apply({
    name: 'assistant.delta',
    payload: { session_id: 'sess-A', origin_session_id: 'sess-A', run_id: 'run-A', message_id: 'm1', delta: 'Hello ', seq: 2 },
  }), true);
  assert.equal(session.apply({
    name: 'assistant.delta',
    payload: { session_id: 'sess-A', origin_session_id: 'sess-A', run_id: 'run-A', message_id: 'm1', delta: 'world', seq: 4 },
  }), true);

  // Duplicate seq (4), out-of-order seq (3), and negative seq (-1) rejected
  assert.equal(session.apply({
    name: 'assistant.delta',
    payload: { session_id: 'sess-A', origin_session_id: 'sess-A', run_id: 'run-A', message_id: 'm1', delta: 'DUP', seq: 4 },
  }), false);
  assert.equal(session.apply({
    name: 'assistant.delta',
    payload: { session_id: 'sess-A', origin_session_id: 'sess-A', run_id: 'run-A', message_id: 'm1', delta: 'OOO', seq: 3 },
  }), false);
  assert.equal(session.apply({
    name: 'assistant.delta',
    payload: { session_id: 'sess-A', origin_session_id: 'sess-A', run_id: 'run-A', message_id: 'm1', delta: 'NEG', seq: -1 },
  }), false);
  assert.equal(session.messages[0].content, 'Hello world');
  assert.equal(session.lastSeqFor('run-A'), 4);

  // Terminal dominance: run.cancelled settles the run permanently
  assert.equal(session.apply({
    name: 'run.cancelled',
    payload: { session_id: 'sess-A', origin_session_id: 'sess-A', run_id: 'run-A', seq: 5 },
  }), true);
  assert.equal(session.status, 'cancelled');

  // Late tool.status, assistant.delta, assistant.completed, or run.completed CANNOT reopen or flip cancelled
  assert.equal(session.apply({
    name: 'tool.status',
    payload: { session_id: 'sess-A', origin_session_id: 'sess-A', run_id: 'run-A', call_id: 'c1', tool: 'bash', status: 'running', seq: 6 },
  }), false);
  assert.equal(session.apply({
    name: 'assistant.delta',
    payload: { session_id: 'sess-A', origin_session_id: 'sess-A', run_id: 'run-A', message_id: 'm1', delta: 'LATE', seq: 7 },
  }), false);
  assert.equal(session.apply({
    name: 'run.completed',
    payload: { session_id: 'sess-A', origin_session_id: 'sess-A', run_id: 'run-A', seq: 8 },
  }), false);
  assert.equal(session.status, 'cancelled');
  assert.equal(session.messages[0].content, 'Hello world');
});

test('W03-2: mimi-ui/1 carries origin_session_id, SSE id seq, turn.completed terminal flags, and idempotent replay', () => {
  const session = new ChatSession('orig-1');
  const started = translateMimiUiEvent({
    id: '1',
    name: 'turn.started',
    payload: {
      contract: UI_CONTRACT,
      type: 'turn.started',
      session_id: 'orig-1',
      run_id: 'r-ui',
      message_id: 'm-ui',
      payload: { user_message: { role: 'user', content: 'hi' } },
    },
  }, { originSessionId: 'orig-1' });
  assert.equal(started.canonical.origin_session_id, 'orig-1');
  assert.equal(started.canonical.seq, 1);
  assert.equal(started.sessionEvents[0].payload.origin_session_id, 'orig-1');
  for (const ev of started.sessionEvents) assert.equal(session.apply(ev), true);

  const delta = translateMimiUiEvent({
    id: '2',
    name: 'text.delta',
    payload: {
      contract: UI_CONTRACT,
      type: 'text.delta',
      session_id: 'rot-1',
      origin_session_id: 'orig-1',
      run_id: 'r-ui',
      message_id: 'm-ui',
      payload: { delta: 'partial answer' },
    },
  }, { originSessionId: 'orig-1' });
  for (const ev of delta.sessionEvents) assert.equal(session.apply(ev), true);

  // turn.completed with cancelled=true and seq=3 settles both assistant.completed & run.completed atomically
  const completed = translateMimiUiEvent({
    id: '3',
    name: 'turn.completed',
    payload: {
      contract: UI_CONTRACT,
      type: 'turn.completed',
      session_id: 'rot-1',
      origin_session_id: 'orig-1',
      run_id: 'r-ui',
      message_id: 'm-ui',
      seq: 3,
      payload: { content: 'partial answer', cancelled: true },
    },
  }, { originSessionId: 'orig-1' });

  assert.equal(completed.sessionEvents.length, 2);
  assert.equal(completed.sessionEvents[0].name, 'assistant.completed');
  assert.equal(completed.sessionEvents[1].name, 'run.completed');
  assert.equal(completed.sessionEvents[1].payload.cancelled, true);
  assert.equal(completed.sessionEvents[1].payload.origin_session_id, 'orig-1');

  for (const ev of completed.sessionEvents) assert.equal(session.apply(ev), true);
  assert.equal(session.status, 'cancelled');
  assert.equal(session.lastSeqFor('r-ui'), 3);

  // Replaying turn.completed with same seq=3 is strictly rejected
  for (const ev of completed.sessionEvents) assert.equal(session.apply(ev), false);
});

test('W03-3: SSE cursor reconnect (/runs/{rid}/events?after_seq=...) resumes without re-POSTing user message and handles unnamed Hermes run frames', async () => {
  const session = new ChatSession('sess-rec');
  session.apply({
    name: 'run.started',
    payload: { session_id: 'sess-rec', origin_session_id: 'sess-rec', run_id: 'run-9', seq: 1, user_message: { role: 'user', content: 'long task' } },
  });
  session.apply({
    name: 'assistant.delta',
    payload: { session_id: 'sess-rec', origin_session_id: 'sess-rec', run_id: 'run-9', message_id: 'run-9:assistant', delta: 'part 1 ', seq: 2 },
  });
  const origKey = session.messages.find(m => m.role === 'assistant').presentation_key;

  const requests = [];
  const fakeFetch = async (url, opts) => {
    requests.push({ url, method: opts.method, headers: opts.headers });
    // Replays seq=2 (must dedup!) then delivers seq=3 (unnamed Hermes message.delta) and seq=4 (run.completed)
    return sseResponse([
      { id: '2', data: { event: 'message.delta', run_id: 'run-9', delta: 'part 1 ', seq: 2 } },
      { id: '3', data: { event: 'message.delta', run_id: 'run-9', delta: 'part 2', seq: 3 } },
      { id: '4', data: { event: 'run.completed', run_id: 'run-9', seq: 4 } },
    ]);
  };

  const apiCalls = [];
  const api = sessionAPI(async path => {
    apiCalls.push(path);
    if (path.includes('/runs/')) {
      return {
        run_id: 'run-9',
        session_id: 'sess-rec',
        status: 'completed',
        native_message_identity: {
          origin_session_id: 'sess-rec',
          session_id: 'sess-rec',
          run_id: 'run-9',
          stream_message_id: 'run-9:assistant',
          message_id: 501,
          native_identity: 'verified',
          role: 'assistant',
        },
      };
    }
    return {
      session_id: 'sess-rec',
      data: [
        { id: 500, session_id: 'sess-rec', role: 'user', content: 'long task' },
        {
          id: 501,
          session_id: 'sess-rec',
          role: 'assistant',
          content: 'part 1 part 2',
          native_message_identity: {
            origin_session_id: 'sess-rec',
            session_id: 'sess-rec',
            run_id: 'run-9',
            stream_message_id: 'run-9:assistant',
            message_id: 501,
            native_identity: 'verified',
            role: 'assistant',
          },
          display_metadata: {
            mimi_media_evidence_v1: {
              scope: { session_id: 'sess-rec' },
              bindings: { 'img:aabbccddeeff': { ref: 'img:aabbccddeeff', session_id: 'sess-rec', image_url: 'https://example.edu/a.jpg' } },
            },
          },
        },
      ],
    };
  });

  const receipt = await reconnectRunStream({
    session,
    sessionId: 'sess-rec',
    runId: 'run-9',
    api,
    fetch: fakeFetch,
  });

  assert.equal(requests.length, 1);
  assert.equal(requests[0].method, 'GET');
  assert.equal(requests[0].url, buildRunEventsUrl('sess-rec', 'run-9', { afterSeq: 2 }));
  assert.equal(requests[0].headers['Last-Event-ID'], '2');
  assert.equal(receipt.mode, 'sse');
  assert.equal(receipt.replay_complete, true);
  assert.equal(receipt.after_seq, 2);
  assert.equal(receipt.last_seq, 4);
  assert.equal(receipt.applied_events, 2); // seq 2 deduped, seq 3 & 4 applied
  assert.equal(receipt.resent_user_message, false);
  assert.equal(session.status, 'completed');

  const assistant = session.messages.find(m => m.role === 'assistant');
  assert.equal(assistant.content, 'part 1 part 2');
  assert.equal(assistant.message_id, '501');
  assert.equal(assistant.presentation_key, origKey, 'DOM presentation_key remains stable across reconnect + restore');
  assert.equal(assistant.refs['img:aabbccddeeff'].image_url, 'https://example.edu/a.jpg', 'V16 mimi_media_evidence_v1 restore intact');
  assert.equal(apiCalls.some(c => c.includes('/chat/stream')), false);
});

test('W03-4: snapshot/history fallback preserves incomplete streaming text and restores V16 media evidence when SSE replay is unavailable', async () => {
  const session = new ChatSession('sess-snap');
  session.apply({
    name: 'run.started',
    payload: { session_id: 'sess-snap', origin_session_id: 'sess-snap', run_id: 'r-snap', seq: 1 },
  });
  session.apply({
    name: 'assistant.delta',
    payload: { session_id: 'sess-snap', origin_session_id: 'sess-snap', run_id: 'r-snap', message_id: 'm-snap', delta: 'still streaming text...', seq: 2 },
  });
  const streamKey = session.messages[0].presentation_key;

  const unavailableFetch = async () => new Response(JSON.stringify({ error: { code: 'RUN_NOT_FOUND', message: 'gone' } }), {
    status: 404,
    headers: { 'Content-Type': 'application/json' },
  });

  // Case A: run is still running and run.output is empty string "" -> MUST preserve incomplete streaming text!
  const apiRunning = {
    run: async () => ({ run_id: 'r-snap', session_id: 'sess-snap', status: 'running', output: '' }),
    history: async () => ({
      session_id: 'sess-snap',
      data: [
        {
          id: 10,
          session_id: 'sess-snap',
          role: 'assistant',
          content: 'earlier completed answer',
          display_metadata: JSON.stringify({
            mimi_media_evidence_v1: {
              bindings: { 'src:112233445566': { ref: 'src:112233445566', session_id: 'sess-snap', url: 'https://example.edu/doc' } },
            },
          }),
        },
      ],
    }),
  };

  const receipt = await reconnectRunStream({
    session,
    sessionId: 'sess-snap',
    runId: 'r-snap',
    api: apiRunning,
    fetch: unavailableFetch,
  });

  assert.equal(receipt.mode, 'snapshot_fallback');
  assert.equal(receipt.replay_complete, false);
  assert.equal(receipt.fallback_reason, 'RUN_NOT_FOUND');
  assert.equal(receipt.resent_user_message, false);
  assert.equal(session.status, 'running');

  const inProgress = session.messages.find(m => m.presentation_key === streamKey);
  assert.ok(inProgress, 'Incomplete streaming message retained');
  assert.equal(inProgress.content, 'still streaming text...', 'Empty run.output must never wipe incomplete streaming text');

  const older = session.messages.find(m => m.message_id === '10');
  assert.equal(older.refs['src:112233445566'].url, 'https://example.edu/doc', 'JSON-serialized mimi_media_evidence_v1 restored');

  // Case B: stale non-terminal snapshot cannot regress a settled terminal run
  session.apply({
    name: 'run.completed',
    payload: { session_id: 'sess-snap', origin_session_id: 'sess-snap', run_id: 'r-snap', seq: 3 },
  });
  assert.equal(session.status, 'completed');
  session.restore({ session_id: 'sess-snap', data: [] }, { run_id: 'r-snap', status: 'running', output: '', seq: 2 });
  assert.equal(session.status, 'completed');
  assert.equal(session.lastSeqFor('r-snap'), 3);
});

test('W03-5: multi-session concurrency, rotation aliasing, draft & scroll preservation, and cross-session isolation', () => {
  const coord = createConversationCoordinator();

  // Start two concurrent sessions with distinct drafts and scroll states
  const sA = coord.get('sess-A');
  const sB = coord.get('sess-B');

  assert.equal(coord.routeEvent({
    name: 'run.started',
    payload: { session_id: 'sess-A', origin_session_id: 'sess-A', run_id: 'run-A', seq: 1 },
  }).applied, true);
  assert.equal(coord.routeEvent({
    name: 'run.started',
    payload: { session_id: 'sess-B', origin_session_id: 'sess-B', run_id: 'run-B', seq: 1 },
  }).applied, true);

  assert.equal(coord.hasActiveRun('sess-A'), true);
  assert.equal(coord.hasActiveRun('sess-B'), true);

  // Interleaved deltas across both sessions, plus session A rotation to sess-A-rot
  coord.routeEvent({
    name: 'assistant.delta',
    payload: { session_id: 'sess-A-rot', origin_session_id: 'sess-A', run_id: 'run-A', message_id: 'mA', delta: 'Alpha ', seq: 2 },
  });
  coord.routeEvent({
    name: 'assistant.delta',
    payload: { session_id: 'sess-B', origin_session_id: 'sess-B', run_id: 'run-B', message_id: 'mB', delta: 'Beta ', seq: 2 },
  });

  // Rotated alias resolves to the exact same ChatSession instance
  assert.equal(coord.get('sess-A-rot'), sA);

  // Cross-session conflicting frame (origin=sess-A, session=sess-B) is rejected
  assert.equal(coord.routeEvent({
    name: 'assistant.delta',
    payload: { session_id: 'sess-B', origin_session_id: 'sess-A', run_id: 'run-A', message_id: 'mA', delta: 'POISON', seq: 3 },
  }).applied, false);

  // Switch A -> B -> A preserving drafts, scroll positions, incomplete streaming text, and presentation_key
  const keyA = sA.messages[0].presentation_key;
  coord.switchTo('sess-A');
  coord.setDraft('sess-A', 'follow-up draft for A');
  coord.switchTo('sess-B', {
    saveDraft: 'follow-up draft for A (edited)',
    saveScroll: { scrollTop: 320, scrollHeight: 900, following: false },
  });
  coord.setDraft('sess-B', 'draft for B');

  // While viewing B, A receives another streaming chunk
  coord.routeEvent({
    name: 'assistant.delta',
    payload: { session_id: 'sess-A-rot', origin_session_id: 'sess-A', run_id: 'run-A', message_id: 'mA', delta: 'continues', seq: 3 },
  });

  const backToA = coord.switchTo('sess-A', {
    saveDraft: 'draft for B',
    saveScroll: { scrollTop: 120, scrollHeight: 400, following: true },
  });
  assert.equal(backToA.session, sA);
  assert.equal(backToA.draft, 'follow-up draft for A (edited)');
  assert.deepEqual(backToA.scroll_state, { scrollTop: 320, scrollHeight: 900, following: false });
  assert.equal(backToA.messages[0].presentation_key, keyA);
  assert.equal(backToA.messages[0].content, 'Alpha continues');
  assert.equal(sB.messages[0].content, 'Beta ');

  // conversationTarget resolves rotated lineage cleanly while staying fail-closed
  const items = [{ session_id: 'sess-G', origin_session_id: 'sess-G-orig', resource_id: 'group-1', kind: 'group' }];
  const rows = [{ id: 'sess-A-rot', origin_session_id: 'sess-A', conversation_kind: 'ordinary' }];
  assert.equal(conversationTarget('sess-G-orig', items, 'ready', rows).view, 'group-1');
  assert.equal(conversationTarget('sess-A', items, 'loading', rows).view, 'mimi');
  assert.throws(() => conversationTarget('', items, 'ready', rows), { code: 'SESSION_REQUIRED' });
});

test('W03-6: normalizeStreamFrame & runEventsStream enforce GET + SSE content-type', async () => {
  const normalized = normalizeStreamFrame(
    { name: 'message', id: '7', payload: { event: 'tool.completed', run_id: 'r7', tool: 'search', preview: 'ok' } },
    { sessionId: 's7', originSessionId: 's7', runId: 'r7' },
  );
  assert.equal(normalized.name, 'tool.status');
  assert.equal(normalized.payload.status, 'ok');
  assert.equal(normalized.payload.seq, 7);
  assert.equal(normalized.payload.origin_session_id, 's7');

  await assert.rejects(
    runEventsStream('/api/features/target_role/sessions/s7/runs/r7/events', {
      afterSeq: 7,
      fetch: async () => new Response('not-sse', { status: 200, headers: { 'Content-Type': 'application/json' } }),
    }),
    e => e.code === 'INVALID_SSE_CONTENT_TYPE',
  );

  // Verify BOM stripping in parseSSE
  const bomResp = new Response('\uFEFFevent: run.started\ndata: {"session_id":"s1","run_id":"r1","seq":1}\n\n', {
    headers: { 'Content-Type': 'text/event-stream' },
  });
  const parsed = [];
  for await (const ev of parseSSE(bomResp)) parsed.push(ev);
  assert.equal(parsed.length, 1);
  assert.equal(parsed[0].name, 'run.started');
});
