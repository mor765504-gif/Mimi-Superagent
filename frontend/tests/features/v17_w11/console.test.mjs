import test from 'node:test';
import assert from 'node:assert/strict';

import {
  UNKNOWN,
  displayOrUnknown,
  projectRuntimeConsole,
  renderRuntimeConsole,
  overview,
  overviewHTML,
} from '../../../web/shared/workshop/monitor.js';
import { projectWorkers, workerDetail } from '../../../web/shared/workshop/workers.js';
import { projectTasks, taskDetail } from '../../../web/shared/workshop/tasks.js';
import { createRuntimeConsoleClient } from '../../../web/features/mimi_tasks/client.js';
import { renderTracking } from '../../../web/features/mimi_tasks/view.js';
import mimiTasksFeature from '../../../web/features/mimi_tasks/feature.js';

function makeSnapshot(overrides = {}) {
  return {
    repo_id: 'w11-repo',
    revision: 7,
    source: 'mimi_orchestration.store',
    observed_at: 1732620000,
    tasks: [
      {
        spec: { task_id: 't-root', repo_id: 'w11-repo', goal: 'Root <job>', dependencies: [] },
        current_attempt_id: 'att-root',
        state: 'NATIVE_OPEN',
        native_disposition: 'OPEN',
        waiting_reason: 'waiting_takeover',
        admission_held: false,
        hold_reason: null,
        stop_requested: false,
        parent_task_id: null,
        child_task_ids: ['t-child'],
        seat: 'seat-vm',
        environment_id: 'env:vm:ubuntu-1',
        node_id: 'node:mini-1',
        window_id: 'win:ego:4',
        locks: [{ owner_ref: 'att-root', task_id: 't-root', resource: 'vm-slot', units: 1, environment_id: 'env:vm:ubuntu-1', held: true }],
        activity: { attempt_id: 'att-root', phase: 'RUNNING', quiet: false, active: true, kind: 'waiting_takeover', tool: 'browser', summary: 'Awaiting 2FA <prompt>', observed_at: 1732620000 },
        takeover: { pending: true, kind: 'waiting_takeover', reason: 'Need login', prompt: 'Sign in <now>', attempt_id: 'att-root' },
        failure: null,
        cancellation: null,
        queued: false,
        log_refs: ['log:root-1'],
        result_links: [{ ref: 'mimi-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa:result', attempt_id: 'att-root', verification: 'unverified' }],
      },
      {
        spec: { task_id: 't-child', repo_id: 'w11-repo', goal: 'Child step', dependencies: ['t-root'] },
        current_attempt_id: null,
        state: 'NATIVE_OPEN',
        native_disposition: 'OPEN',
        waiting_reason: 'WAIT_DEPENDENCY',
        admission_held: false,
        hold_reason: null,
        stop_requested: false,
        parent_task_id: 't-root',
        child_task_ids: [],
        seat: null,
        environment_id: null,
        node_id: null,
        window_id: null,
        locks: [],
        activity: null,
        takeover: null,
        failure: null,
        cancellation: null,
        queued: true,
        log_refs: [],
        result_links: [],
      },
      {
        spec: { task_id: 't-sib', repo_id: 'w11-repo', goal: 'Sibling worker', dependencies: [] },
        current_attempt_id: 'att-sib',
        state: 'NATIVE_OPEN',
        native_disposition: 'OPEN',
        waiting_reason: null,
        admission_held: false,
        hold_reason: null,
        stop_requested: false,
        parent_task_id: null,
        child_task_ids: [],
        seat: 'seat-b',
        environment_id: 'env:host:local',
        node_id: null,
        window_id: null,
        locks: [{ owner_ref: 'att-sib', task_id: 't-sib', resource: 'cpu', units: 1, environment_id: 'env:host:local', held: true }],
        activity: { attempt_id: 'att-sib', phase: 'RUNNING', quiet: false, active: true, kind: 'execution_started', tool: null, summary: 'Running tests', observed_at: 1732620000 },
        takeover: null,
        failure: { kind: 'execution_error', error: 'Transient <err>', attempt_id: 'att-sib' },
        cancellation: null,
        queued: false,
        log_refs: ['log:sib-1'],
        result_links: [],
      },
    ],
    attempts: [
      { attempt_id: 'att-root', task_id: 't-root', generation: 1, runner_ref: 'seat-vm', state: 'RUNNING', quiet: false, environment_id: 'env:vm:ubuntu-1', node_id: 'node:mini-1', window_id: 'win:ego:4', result_refs: ['mimi-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa:result'] },
      { attempt_id: 'att-sib', task_id: 't-sib', generation: 1, runner_ref: 'seat-b', state: 'RUNNING', quiet: false, environment_id: 'env:host:local', node_id: null, window_id: null, result_refs: [] },
    ],
    claims: [
      { owner_ref: 'att-root', resource: 'vm-slot', units: 1 },
      { owner_ref: 'att-sib', resource: 'cpu', units: 1 },
    ],
    events: [
      { seq: 1, event_id: 'e1', event_type: 'waiting_takeover', attempt_id: 'att-root', task_id: 't-root', occurred_at: 1732620000, observed_at: 1732620000 },
    ],
    workers: [
      { attempt_id: 'att-root', task_id: 't-root', generation: 1, current: true, executor: 'seat-vm', seat: 'seat-vm', model: null, state: 'RUNNING', goal: 'Root <job>', environment_id: 'env:vm:ubuntu-1', node_id: 'node:mini-1', window_id: 'win:ego:4', quiet: false, stop_requested: false, input: null, output_refs: ['mimi-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa:result'], claims: [{ owner_ref: 'att-root', resource: 'vm-slot', units: 1 }], log_refs: ['log:root-1'], observed_at: 1732620000 },
      { attempt_id: 'att-sib', task_id: 't-sib', generation: 1, current: true, executor: 'seat-b', seat: 'seat-b', model: null, state: 'RUNNING', goal: 'Sibling worker', environment_id: 'env:host:local', node_id: null, window_id: null, quiet: false, stop_requested: false, input: null, output_refs: [], claims: [{ owner_ref: 'att-sib', resource: 'cpu', units: 1 }], log_refs: ['log:sib-1'], observed_at: 1732620000 },
    ],
    ...overrides,
  };
}

test('missing console metrics render UNKNOWN and never invent demo numbers', () => {
  assert.equal(displayOrUnknown(null), UNKNOWN);
  assert.equal(displayOrUnknown(undefined), UNKNOWN);
  assert.equal(displayOrUnknown(''), UNKNOWN);
  assert.equal(displayOrUnknown(Number.NaN), UNKNOWN);

  const empty = projectRuntimeConsole(null);
  assert.equal(empty.available, false);
  assert.equal(empty.seat_occupancy.occupied, null);
  assert.equal(empty.seat_occupancy.capacity, null);
  assert.equal(empty.disconnect_policy, 'client_disconnect_preserves_workers');

  const collapsedHtml = renderRuntimeConsole(null);
  assert.match(collapsedHtml, /<details class="rt-console" data-runtime-console>/);
  assert.doesNotMatch(collapsedHtml, /<details class="rt-console" data-runtime-console open>/);
  assert.match(collapsedHtml, /UNKNOWN/);
});

test('runtime console projects task tree, env/node/window, activity, takeover, failures, queues, locks, and links with XSS escaping', () => {
  const snap = makeSnapshot();
  const c = projectRuntimeConsole(snap);
  assert.equal(c.available, true);
  assert.equal(c.seat_occupancy.occupied, 2);
  assert.equal(c.seat_occupancy.capacity, null); // capacity unconfigured -> UNKNOWN, never hardcoded
  assert.deepEqual(c.task_tree.map(n => [n.task_id, n.depth]), [
    ['t-root', 0],
    ['t-child', 1],
    ['t-sib', 0],
  ]);
  assert.equal(c.waiting_takeover.length, 1);
  assert.equal(c.failures.length, 1);
  assert.equal(c.queues.length, 1);
  assert.equal(c.locks.length, 2);
  assert.equal(c.links.logs.length, 2);
  assert.equal(c.links.results.length, 1);

  const html = renderRuntimeConsole(snap, { open: true, actionMode: 'console' });
  assert.match(html, /<details class="rt-console" data-runtime-console open>/);
  assert.match(html, /2 \/ UNKNOWN/);
  assert.match(html, /env:vm:ubuntu-1/);
  assert.match(html, /node:mini-1/);
  assert.match(html, /win:ego:4/);
  assert.match(html, /data-depth="1"/);
  assert.match(html, /log:root-1/);
  assert.match(html, /mimi-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa:result/);
  assert.match(html, /关闭页面或断开客户端不会终止后台 Worker/);
  // Escaped untrusted text
  assert.doesNotMatch(html, /<job>|<prompt>|<now>|<err>/);
  assert.match(html, /&lt;job&gt;/);
  assert.match(html, /&lt;now&gt;/);
  assert.match(html, /&lt;err&gt;/);
  // Targeted per-task / per-attempt buttons
  assert.match(html, /data-rt-act="stop" data-id="att-root" data-task-id="t-root" data-attempt-id="att-root"/);
  assert.match(html, /data-rt-act="hold" data-id="t-sib" data-task-id="t-sib"/);

  // overview() & overviewHTML() include seat counts and collapsed console by default
  const m = overview(snap);
  assert.equal(m.seats_occupied, 2);
  assert.equal(m.seats_capacity, null);
  assert.equal(m.waiting_takeover, 1);
  assert.equal(m.failed, 1);
  assert.equal(m.queued, 1);
  const ovHtml = overviewHTML(snap);
  assert.match(ovHtml, /<details class="rt-console" data-runtime-console>/);
  assert.doesNotMatch(ovHtml, /data-runtime-console open/);
});

test('workers.js and tasks.js project environment/node/window/parent/activity/takeover/locks with UNKNOWN fallbacks', () => {
  const snap = makeSnapshot();
  const workers = projectWorkers(snap);
  assert.equal(workers[0].environment_id, 'env:vm:ubuntu-1');
  assert.equal(workers[0].node_id, 'node:mini-1');
  assert.equal(workers[0].window_id, 'win:ego:4');
  assert.equal(workers[1].node_id, null);

  const wHtml0 = workerDetail(workers[0], snap);
  assert.match(wHtml0, /env:vm:ubuntu-1/);
  assert.match(wHtml0, /node:mini-1/);
  assert.match(wHtml0, /win:ego:4/);
  assert.match(wHtml0, /log:root-1/);
  const wHtml1 = workerDetail(workers[1], snap);
  assert.match(wHtml1, /<b>node_id<\/b> UNKNOWN/);
  assert.match(wHtml1, /<b>window<\/b> UNKNOWN/);

  const tasks = projectTasks(snap);
  assert.equal(tasks[0].at, undefined); // never stores stage number
  assert.deepEqual(tasks[0].child_task_ids, ['t-child']);
  assert.equal(tasks[1].parent_task_id, 't-root');
  const tHtml = taskDetail(tasks[0]);
  assert.match(tHtml, /env:vm:ubuntu-1/);
  assert.match(tHtml, /t-child/);
  assert.match(tHtml, /log:root-1/);
});

test('createRuntimeConsoleClient targets only one worker for hold/resume/stop and dispose never stops workers', async () => {
  const calls = [];
  const snap = makeSnapshot();
  const client = createRuntimeConsoleClient(async (path, options) => {
    calls.push({ path, method: options?.method || 'GET', body: options?.body });
    if (!options) return { configured: true, repo_id: 'w11-repo', revision: 7, snapshot: snap };
    if (path.endsWith('/hold')) return { state: 'ADMISSION_HELD', admission_held: true, task_id: options.body.task_id };
    if (path.endsWith('/resume')) return { state: 'ADMISSION_RELEASED', admission_held: false, task_id: options.body.task_id };
    if (path.endsWith('/stop')) return { state: 'STOP_REQUESTED', confirmed: false, attempt_id: options.body.attempt_id };
    throw new Error('unexpected ' + path);
  }, { key: () => 'rk-fixed' });

  await client.refresh();
  // Reject wildcard / missing target
  await assert.rejects(client.intervene('stop', { taskId: '*', attemptId: 'att-root' }), /Explicit task_id required/);
  await assert.rejects(client.intervene('stop', { taskId: 't-root', attemptId: '' }), /Explicit attempt_id required/);
  await assert.rejects(client.intervene('hold', { taskId: 'all' }), /Explicit task_id required/);

  // Targeted hold/resume/stop on t-root / att-root
  await client.intervene('hold', { taskId: 't-root', reason: 'Inspecting login' });
  await client.intervene('resume', { taskId: 't-root' });
  await client.intervene('stop', { taskId: 't-root', attemptId: 'att-root' });

  const posts = calls.filter(c => c.method === 'POST');
  assert.equal(posts.length, 3);
  assert.equal(posts[0].path, '/api/features/workshop_hold_stop/hold');
  assert.equal(posts[0].body.task_id, 't-root');
  assert.equal(posts[0].body.reason, 'Inspecting login');
  assert.equal(posts[0].body.resume_rule, 'manual_after_terminal_and_claims_released');
  assert.equal(posts[1].path, '/api/features/workshop_hold_stop/resume');
  assert.equal(posts[1].body.task_id, 't-root');
  assert.equal(posts[2].path, '/api/features/workshop_hold_stop/stop');
  assert.equal(posts[2].body.task_id, 't-root');
  assert.equal(posts[2].body.attempt_id, 'att-root');
  // Sibling t-sib / att-sib was NEVER targeted
  assert.equal(posts.some(p => p.body.task_id === 't-sib' || p.body.attempt_id === 'att-sib'), false);

  // Client close / dispose MUST NOT emit any stop or cancel request
  const beforeDispose = calls.length;
  client.dispose();
  assert.equal(calls.length, beforeDispose);
});

test('mimi_tasks keeps normal chat clean, starts console collapsed without eager HTTP call, and unmount never stops workers', async () => {
  // Check renderTracking renders collapsed Runtime Console by default
  const html = renderTracking(
    { items: [], asOf: '2026-11-26', isPending: () => false },
    { expanded: false, loaded: true, drafts: {} },
  );
  assert.match(html, /data-runtime-console/);
  assert.doesNotMatch(html, /data-runtime-console open/);

  // Verify mount in side panel does NOT touch #thread, does NOT eagerly fetch /runtime-console, and cleanup does NOT stop workers
  const requests = [];
  const listeners = new Map();
  let sectionHTML = '';
  const fakeSection = {
    setAttribute() {},
    get innerHTML() { return sectionHTML; },
    set innerHTML(v) { sectionHTML = v; },
    previousElementSibling: null,
  };
  const fakeThread = { innerHTML: '<div class="msg">Normal chat stays clean</div>' };
  const fakeBody = {
    ownerDocument: {
      head: { append() {} },
      querySelector() { return null; },
      createElement(tag) { return tag === 'link' ? { dataset: {}, setAttribute() {} } : fakeSection; },
      addEventListener() {},
      removeEventListener() {},
    },
    querySelector(sel) { return sel === '[data-mimi-tasks]' ? fakeSection : null; },
    querySelectorAll() { return []; },
    append() {},
  };
  const ctx = {
    root: {
      ownerDocument: fakeBody.ownerDocument,
      querySelector(sel) { return sel === '#p-body' ? fakeBody : sel === '#thread' ? fakeThread : null; },
      contains() { return true; },
      addEventListener(type, fn) { listeners.set(type, fn); },
      removeEventListener(type) { listeners.delete(type); },
    },
    slots: { 'p-body': fakeBody, thread: fakeThread },
    auth: { authenticated: true, principal: 'owner', profile: 'default', allowed_sessions: [] },
    fixture: false,
    http: async (path, options) => {
      requests.push({ path, method: options?.method || 'GET' });
      if (path === '/api/features/mimi_tasks/items') return { items: [], as_of: '2026-11-26' };
      if (path === '/api/features/mimi_tasks/runtime-console') return { configured: true, repo_id: 'w11-repo', revision: 7, snapshot: makeSnapshot() };
      throw new Error('Unexpected ' + path);
    },
    prototype: {
      call(name) { return name === 'isMimiView' ? true : undefined; },
      get() { return null; },
      set() {},
    },
    ui: { toast() {} },
    emit() {},
    on() { return () => {}; },
  };

  const cleanup = await mimiTasksFeature.mount(ctx);
  // Normal chat untouched!
  assert.equal(fakeThread.innerHTML, '<div class="msg">Normal chat stays clean</div>');
  // Collapsed by default and did NOT eagerly fetch /runtime-console
  assert.deepEqual(requests.map(r => r.path), ['/api/features/mimi_tasks/items']);
  assert.match(sectionHTML, /data-runtime-console/);
  assert.doesNotMatch(sectionHTML, /data-runtime-console open/);

  // Expanding triggers lazy read of /runtime-console
  const toggleHandler = listeners.get('toggle');
  assert.equal(typeof toggleHandler, 'function');
  const fakeDetails = { open: true, closest(sel) { return sel === 'details[data-runtime-console]' ? this : null; } };
  toggleHandler({ target: fakeDetails });
  await new Promise(r => setImmediate(r));
  assert.ok(requests.some(r => r.path === '/api/features/mimi_tasks/runtime-console'));
  assert.match(sectionHTML, /env:vm:ubuntu-1/);

  // Unmounting / closing client NEVER posts stop or cancel
  const countBeforeClose = requests.length;
  cleanup();
  assert.equal(requests.length, countBeforeClose);
  assert.equal(requests.some(r => r.method === 'POST'), false);
});
