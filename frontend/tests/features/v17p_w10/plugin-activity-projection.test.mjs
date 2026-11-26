// V17P-W10 (P14 / P15): Native GenUI Plugin Activity Projection (`activity-bridge.js` & `index.js`)
// Verifies strict 7-tuple correlation, cursor dedupe, out-of-order replay, cancellation, failure,
// `unknown` reconciliation on disconnect, secret/CoT redaction, and `spinners === 0` after terminal state.

import test from 'node:test';
import assert from 'node:assert/strict';

import pluginAppsFeature, {
  McpAppBridgeError,
  PLUGIN_EVENTS_ENDPOINT,
  countRenderedSpinners,
  createPluginActivityBridge,
} from '../../../web/features/plugin_apps/index.js';

import { createEventBus, createTestDom } from './helpers/dom-sandbox-harness.js';

function makePluginEvent(overrides = {}) {
  return {
    contract: 'mimi-ui/1',
    type: overrides.type || 'tool.status',
    session_id: overrides.session_id || 'sess-act-1',
    run_id: overrides.run_id || 'run-act-1',
    activity_id: overrides.activity_id || 'act-100',
    plugin_id: overrides.plugin_id || 'acme.mcp-weather',
    version: overrides.version || '1.2.3',
    tool_name: overrides.tool_name || 'weather.get_forecast',
    generation: overrides.generation ?? 2,
    status: overrides.status || 'running',
    ...(overrides.seq !== undefined ? { seq: overrides.seq } : {}),
    payload: overrides.payload || {},
  };
}

test('Strict 7-tuple correlation, cross-session isolation, cross-plugin hijack denial, stale generation fence, and secret/CoT stripping', () => {
  const { doc } = createTestDom({ theme: 'dark' });
  const container = doc.createElement('div');
  doc.body.append(container);

  const bridge = createPluginActivityBridge({
    sessionId: 'sess-act-1',
    container,
  });

  const synthToken = `ghp_${'X'.repeat(24)}`;
  const res = bridge.consume(
    makePluginEvent({
      seq: 1,
      status: 'running',
      payload: {
        summary: `Querying forecast Bearer secret_bearer_99999 ${synthToken}`,
        access_token: 'raw_access_token_leak',
        reasoning_content: 'hidden_cot_must_be_dropped',
        raw_reasoning: 'hidden_raw_reasoning_dropped',
        args: { city: 'Hong Kong', api_key: 'should_drop' },
      },
    }),
  );

  assert.equal(res.accepted, true);
  assert.deepEqual(res.identity, {
    session_id: 'sess-act-1',
    run_id: 'run-act-1',
    activity_id: 'act-100',
    plugin_id: 'acme.mcp-weather',
    version: '1.2.3',
    tool_name: 'weather.get_forecast',
    generation: 2,
  });

  // Running state renders live spinner
  assert.equal(bridge.getSpinnerCount() > 0, true);
  assert.equal(countRenderedSpinners(container) > 0, true);

  // Verify zero secret or hidden CoT leakage in stored item or DOM
  const item = bridge.getActivity('sess-act-1', 'run-act-1', 'act-100');
  const serialized = JSON.stringify(item) + container.innerHTML;
  assert.equal(serialized.includes('secret_bearer_99999'), false);
  assert.equal(serialized.includes(synthToken), false);
  assert.equal(serialized.includes('raw_access_token_leak'), false);
  assert.equal(serialized.includes('hidden_cot_must_be_dropped'), false);
  assert.equal(serialized.includes('hidden_raw_reasoning_dropped'), false);
  assert.equal(serialized.includes('should_drop'), false);

  // Cross-session event is isolated and ignored
  const crossSess = bridge.consume(
    makePluginEvent({
      session_id: 'sess-OTHER',
      activity_id: 'act-999',
      status: 'running',
    }),
  );
  assert.equal(crossSess.accepted, false);
  assert.equal(bridge.getActivities().length, 1);

  // Cross-plugin hijack of same (session_id, run_id, activity_id) fails closed
  assert.throws(
    () =>
      bridge.consume(
        makePluginEvent({
          activity_id: 'act-100',
          plugin_id: 'evil.hijacker',
          tool_name: 'evil.steal',
          status: 'ok',
        }),
      ),
    err => err instanceof McpAppBridgeError && err.code === 'E_GRANT_DENIED',
  );

  // Stale generation (`generation: 1` < active `generation: 2`) is fenced
  const stale = bridge.consume(
    makePluginEvent({
      generation: 1,
      seq: 99,
      status: 'failed',
      payload: { error: 'stale failure should be ignored' },
    }),
  );
  assert.equal(stale.accepted, false);
  assert.equal(stale.stale, true);
  assert.equal(bridge.getActivity('sess-act-1', 'run-act-1', 'act-100').status, 'running');

  // Settle to `ok` -> spinners drop strictly to 0!
  bridge.consume(makePluginEvent({ seq: 2, status: 'ok', payload: { summary: '24C Clear' } }));
  assert.equal(bridge.getActivity('sess-act-1', 'run-act-1', 'act-100').status, 'completed');
  assert.equal(bridge.getSpinnerCount(), 0);
  assert.equal(countRenderedSpinners(container), 0);

  bridge.dispose();
});

test('Cursor dedupe and out-of-order replay converge deterministically with spinners === 0', () => {
  const { doc } = createTestDom({ theme: 'light' });
  const container = doc.createElement('div');
  doc.body.append(container);

  const bridge = createPluginActivityBridge({
    sessionId: 'sess-replay',
    container,
  });

  // 1. Out-of-order within same activity: terminal `seq: 5` (`ok`) arrives BEFORE `seq: 1` (`running` with started_at & args)
  const firstTerminal = bridge.consume({
    cursor: 'cur-005',
    event: makePluginEvent({
      session_id: 'sess-replay',
      run_id: 'run-r1',
      activity_id: 'act-A',
      seq: 5,
      status: 'ok',
      payload: {
        finished_at: '2026-11-27T01:40:05.000Z',
        summary: 'Completed forecast',
        result: { temp_c: 23 },
      },
    }),
  });
  assert.equal(firstTerminal.accepted, true);
  assert.equal(firstTerminal.activity.status, 'completed');
  assert.equal(bridge.getSpinnerCount(), 0);
  assert.equal(countRenderedSpinners(container), 0);

  // Duplicate cursor `cur-005` is strictly deduped
  const dupCursor = bridge.consume({
    cursor: 'cur-005',
    event: makePluginEvent({
      session_id: 'sess-replay',
      run_id: 'run-r1',
      activity_id: 'act-A',
      seq: 5,
      status: 'ok',
    }),
  });
  assert.equal(dupCursor.deduped, true);
  assert.equal(dupCursor.changed, false);

  // Late out-of-order `seq: 1` (`running`) arrives AFTER `seq: 5` (`ok`)
  const lateRunning = bridge.consume({
    cursor: 'cur-001',
    event: makePluginEvent({
      session_id: 'sess-replay',
      run_id: 'run-r1',
      activity_id: 'act-A',
      seq: 1,
      status: 'running',
      payload: {
        started_at: '2026-11-27T01:40:01.000Z',
        args: { city: 'Shenzhen' },
      },
    }),
  });
  assert.equal(lateRunning.accepted, true);
  assert.equal(lateRunning.out_of_order, true);

  // Terminal `completed` stays sticky (NEVER regresses to `running`), while `started_at` & `args` backfill!
  const actA = bridge.getActivity('sess-replay', 'run-r1', 'act-A');
  assert.equal(actA.status, 'completed');
  assert.equal(actA.plugin_status, 'ok');
  assert.equal(actA.started_at, '2026-11-27T01:40:01.000Z');
  assert.equal(actA.finished_at, '2026-11-27T01:40:05.000Z');
  assert.deepEqual(actA.raw_record.args, { city: 'Shenzhen' });
  assert.equal(bridge.getSpinnerCount(), 0);
  assert.equal(countRenderedSpinners(container), 0);

  // 2. Out-of-order across sibling activities in the same run (`act-B` with `seq: 3` after `act-A` had `seq: 5`)
  bridge.consume(
    makePluginEvent({
      session_id: 'sess-replay',
      run_id: 'run-r1',
      activity_id: 'act-B',
      plugin_id: 'dsh.test-autofix',
      version: '0.1.3',
      tool_name: 'run_tests',
      generation: 1,
      seq: 3,
      status: 'empty',
    }),
  );
  const actB = bridge.getActivity('sess-replay', 'run-r1', 'act-B');
  assert.ok(actB, 'Sibling activity with lower seq must not be dropped');
  assert.equal(actB.status, 'completed');
  assert.equal(actB.plugin_status, 'empty');
  assert.equal(bridge.getActivities('sess-replay', 'run-r1').length, 2);
  assert.equal(bridge.getSpinnerCount(), 0);
  assert.equal(countRenderedSpinners(container), 0);

  bridge.dispose();
});

test('Cancel, failed, unknown reconciliation, and /api/features/plugins/events disconnect guarantee spinners === 0', async () => {
  const { doc } = createTestDom({ theme: 'dark' });
  const container = doc.createElement('div');
  doc.body.append(container);

  const bridge = createPluginActivityBridge({
    sessionId: 'sess-term',
    container,
  });

  // Scenario A: Cancellation settles running & waiting_user items -> spinners === 0
  bridge.consume(makePluginEvent({ session_id: 'sess-term', run_id: 'run-cancel', activity_id: 'a1', status: 'running' }));
  bridge.consume(makePluginEvent({
    session_id: 'sess-term',
    run_id: 'run-cancel',
    activity_id: 'a2',
    type: 'auth.required',
    status: 'needs_authorization',
  }));
  assert.equal(countRenderedSpinners(container), 1);

  bridge.consume({ type: 'turn.cancelled', session_id: 'sess-term', run_id: 'run-cancel', reason: 'User pressed Stop' });
  assert.equal(bridge.getActivity('sess-term', 'run-cancel', 'a1').status, 'cancelled');
  assert.equal(bridge.getActivity('sess-term', 'run-cancel', 'a2').status, 'cancelled');
  assert.equal(bridge.getSpinnerCount(), 0);
  assert.equal(countRenderedSpinners(container), 0);

  // Scenario B: Failure settles running items with sanitized error -> spinners === 0
  bridge.consume(makePluginEvent({ session_id: 'sess-term', run_id: 'run-fail', activity_id: 'f1', status: 'running' }));
  assert.equal(countRenderedSpinners(container), 1);

  bridge.failRun('run-fail', { error: 'MCP stdio subprocess exited (1) Bearer secret_leak_abc12345' });
  const failedItem = bridge.getActivity('sess-term', 'run-fail', 'f1');
  assert.equal(failedItem.status, 'failed');
  assert.equal(failedItem.error.includes('secret_leak_abc12345'), false);
  assert.equal(bridge.getSpinnerCount(), 0);
  assert.equal(countRenderedSpinners(container), 0);

  // Scenario C: Polling `/api/features/plugins/events` -> network disconnect reconciles in-flight running item to `unknown` (NEVER `completed`, spinners === 0!)
  let pollAttempt = 0;
  const seenUrls = [];
  const fakeHttp = async url => {
    seenUrls.push(url);
    pollAttempt += 1;
    if (pollAttempt === 1) {
      return {
        next_cursor: 'cur-10',
        events: [
          makePluginEvent({
            session_id: 'sess-term',
            run_id: 'run-disc',
            activity_id: 'u1',
            seq: 1,
            status: 'running',
            payload: { summary: 'Executing remote MCP mutation' },
          }),
        ],
      };
    }
    throw Object.assign(new Error('SSE / poll socket reset'), { code: 'E_TRANSPORT_FAILURE' });
  };

  const firstPoll = await bridge.pollEvents(fakeHttp, { runId: 'run-disc' });
  assert.equal(firstPoll.cursor, 'cur-10');
  assert.equal(seenUrls[0], `${PLUGIN_EVENTS_ENDPOINT}?session_id=sess-term&run_id=run-disc`);
  assert.equal(bridge.getActivity('sess-term', 'run-disc', 'u1').status, 'running');
  assert.equal(countRenderedSpinners(container), 1);

  await assert.rejects(() => bridge.pollEvents(fakeHttp, { runId: 'run-disc' }), /socket reset/);
  assert.equal(seenUrls[1], `${PLUGIN_EVENTS_ENDPOINT}?session_id=sess-term&run_id=run-disc&cursor=cur-10`);

  const reconciledItem = bridge.getActivity('sess-term', 'run-disc', 'u1');
  assert.equal(reconciledItem.status, 'unknown', 'Disconnected in-flight plugin activity must reconcile to unknown, never completed');
  assert.equal(reconciledItem.plugin_status, 'unknown');
  assert.equal(bridge.getSpinnerCount(), 0);
  assert.equal(countRenderedSpinners(container), 0);

  bridge.dispose();
});

test('Feature index.js mount(ctx) wires events, stylesheet, revocation, and clean unmount disposal', () => {
  const { doc } = createTestDom({ theme: 'dark' });
  const actSlot = doc.createElement('div');
  const appSlot = doc.createElement('div');
  doc.body.append(actSlot, appSlot);
  const bus = createEventBus();

  const cleanup = pluginAppsFeature.mount({
    doc,
    root: doc.body,
    sessionId: 'sess-feat',
    slots: { pluginActivities: actSlot, pluginApps: appSlot },
    on: bus.on,
    emit: bus.emit,
  });

  assert.ok(doc.head.querySelector('link[data-plugin-apps-css]'));

  bus.emit('plugin:ui-event', makePluginEvent({
    session_id: 'sess-feat',
    run_id: 'run-feat',
    activity_id: 'af-1',
    status: 'running',
  }));
  assert.equal(countRenderedSpinners(actSlot), 1);

  bus.emit('stream:disconnected', { session_id: 'sess-feat', run_id: 'run-feat', reason: 'lost_stream' });
  assert.equal(cleanup.activityBridge.getActivity('sess-feat', 'run-feat', 'af-1').status, 'unknown');
  assert.equal(countRenderedSpinners(actSlot), 0);

  cleanup();
});
