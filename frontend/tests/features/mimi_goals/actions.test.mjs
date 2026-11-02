import test from 'node:test';
import assert from 'node:assert/strict';
import feature from '../../../web/features/mimi_goals/feature.js';
import { createGoalsAdapter, advanceText } from '../../../web/features/mimi_goals/adapter.js';

// Native Session receipt fixture only, never a real chat claim.
const nativeReceipt = { session_id: 'session-fixture', message_id: 'msg_fixture', run_id: 'run_fixture' };
const fixtureGoal = { goal_id: 'stable-goal', owner: 'alice', profile: 'private', title: '论文', sub: '', version: 1,
  deleted_at: null, steps: [{ step_id: 'stable-step', title: '读文献', done: false, position: 0 }],
  progress: { completed: 0, total: 1, ratio: 0 } };

function context({ send = async () => nativeReceipt, storage = new Map(), current = fixtureGoal } = {}) {
  const events = [], sends = [], commands = [];
  const body = { querySelector: () => null, querySelectorAll: () => [], insertAdjacentHTML() {} };
  const ports = { GOALS: [], panelSub: null, view: 'mimi', showAllGoals: false,
    mimiPanel() {}, renderPanel() {}, isMimiView: () => true, todayHTML: () => '', esc: String };
  const ctx = {
    auth: { authenticated: true, principal: 'alice', profile: 'private', allowed_sessions: ['session-fixture'] },
    root: { querySelector: () => body, addEventListener() {}, removeEventListener() {},
      ownerDocument: { defaultView: { sessionStorage: {
        getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value),
      } } } },
    prototype: { get: name => ports[name], set: (name, value) => ports[name] = value,
      call: (name, ...args) => ports[name](...args) },
    on: () => () => {}, emit: (...args) => events.push(args), ui: { toast() {} },
    http: async (path, options) => {
      if (path.includes('/items')) return { goals: [current] };
      if (path.includes('/goal?')) return { goal: current };
      commands.push(options.body);
      throw new Error('No domain mutation permitted in this chat test');
    },
    dispatch: async (name, payload) => { assert.equal(name, 'chat:send'); sends.push(payload); return send(payload); },
  };
  return { ctx, ports, sends, commands, events, storage };
}

test('adapter retries an ambiguous write with the same request key, then gives the next command a new key', async () => {
  const bodies = [];
  let fail = true;
  const adapter = createGoalsAdapter({ http: async (path, options) => {
    bodies.push(options.body);
    if (fail) { fail = false; throw new Error('connection dropped after commit'); }
    return { applied: true, reason: null, goal: fixtureGoal };
  } });
  await assert.rejects(adapter.command('create_goal', { title: '论文' }));
  await adapter.command('create_goal', { title: '论文' });
  assert.equal(bodies[0].args.request_key, bodies[1].args.request_key);
  await adapter.command('create_goal', { title: '论文' });
  assert.notEqual(bodies[1].args.request_key, bodies[2].args.request_key);
});

test('adapter coalesces double-click mutations, not two writes', async () => {
  let resolve, calls = 0;
  const adapter = createGoalsAdapter({ http: () => { calls++; return new Promise(r => resolve = r); } });
  const a = adapter.command('append_step', { goal_id: 'g', title: 'X', expected_version: 1 });
  const b = adapter.command('append_step', { goal_id: 'g', title: 'X', expected_version: 1 });
  assert.equal(a, b);
  resolve({ applied: true, reason: null });
  await Promise.all([a, b]);
  assert.equal(calls, 1);
});

test('advance uses captured native chat port, goal snapshot, and no completion mutation', async () => {
  const t = context();
  const cleanup = await feature.mount(t.ctx);
  const p = { id: fixtureGoal.goal_id, session_id: 'session-fixture' };
  const [a, b] = await Promise.all([feature.actions['push-goal'](p, t.ctx), feature.actions['push-goal'](p, t.ctx)]);
  assert.deepEqual(a, nativeReceipt); assert.deepEqual(b, nativeReceipt);
  assert.equal(t.sends.length, 1);
  assert.equal(t.sends[0].view, 'mimi');
  assert.equal(t.sends[0].session_id, 'session-fixture');
  assert.equal(t.sends[0].value, advanceText(fixtureGoal));
  assert.deepEqual(t.sends[0].goal_context.steps, fixtureGoal.steps);
  assert.equal(t.commands.length, 0);
  assert.equal(t.ports.GOALS[0].steps[0][1], false);
  cleanup();
  // Reload preserves this logical advance's native receipt instead of POSTing again.
  const reloaded = context({ storage: t.storage });
  await feature.mount(reloaded.ctx);
  await feature.actions['push-goal'](p, reloaded.ctx);
  assert.equal(reloaded.sends.length, 0);
});

test('unknown send result is not retried, including after remount', async () => {
  const t = context({ send: async () => { throw new Error('lost receipt'); } });
  const cleanup = await feature.mount(t.ctx);
  await assert.rejects(feature.actions['push-goal']({ id: fixtureGoal.goal_id }, t.ctx), /lost receipt/);
  await assert.rejects(feature.actions['push-goal']({ id: fixtureGoal.goal_id }, t.ctx), /不会自动重复/);
  assert.equal(t.sends.length, 1);
  cleanup();
  const reloaded = context({ storage: t.storage });
  await feature.mount(reloaded.ctx);
  await assert.rejects(feature.actions['push-goal']({ id: fixtureGoal.goal_id }, reloaded.ctx), /不会自动重复/);
  assert.equal(reloaded.sends.length, 0);
});

test('definite unsent refusal permits retry; unavailable port never reports success', async () => {
  let ready = false;
  const t = context({ send: async () => {
    if (!ready) throw Object.assign(new Error('not mounted'), { code: 'FEATURE_UNAVAILABLE' });
    return nativeReceipt;
  } });
  await feature.mount(t.ctx);
  const p = { id: fixtureGoal.goal_id };
  await assert.rejects(feature.actions['push-goal'](p, t.ctx), /not mounted/);
  ready = true;
  assert.deepEqual(await feature.actions['push-goal'](p, t.ctx), nativeReceipt);
  assert.equal(t.sends.length, 2);
  assert.equal(t.commands.length, 0);
});

test('advance refuses stale goal version and unauthorized explicit session', async () => {
  const t = context({ current: { ...fixtureGoal, version: 2 } });
  await feature.mount(t.ctx);
  const stale = await feature.actions['push-goal']({ id: fixtureGoal.goal_id, expected_version: 1 }, t.ctx);
  assert.equal(stale.reason, 'version_conflict');
  await assert.rejects(feature.actions['push-goal']({ id: fixtureGoal.goal_id, session_id: 'foreign' }, t.ctx), /无权/);
  assert.equal(t.sends.length, 0);
});

test('step action sends stable identity and explicit state, never UI array position', async () => {
  const t = context();
  await feature.mount(t.ctx);
  assert.throws(() => feature.actions.step({ id: fixtureGoal.goal_id, dataset: { i: '0' } }, t.ctx), /步骤已更新/);
  await assert.rejects(feature.actions.step({ id: fixtureGoal.goal_id,
    dataset: { stepId: 'stable-step', version: '1', done: 'false' } }, t.ctx));
  assert.equal(t.commands.length, 1);
  assert.deepEqual({ ...t.commands[0].args, request_key: 'ignored' }, {
    goal_id: 'stable-goal', step_id: 'stable-step', done: true, expected_version: 1, request_key: 'ignored',
  });
});

test('ambiguous mutation retries retain their request key across browser reload', async () => {
  const storage = new Map(), bodies = [];
  const t = context({ storage });
  t.ctx.http = async (_, options) => { bodies.push(options.body); throw new Error('lost receipt'); };
  const first = createGoalsAdapter(t.ctx);
  await assert.rejects(first.command('create_goal', { title: '论文' }));
  const reloaded = createGoalsAdapter(t.ctx);
  await assert.rejects(reloaded.command('create_goal', { title: '论文' }));
  assert.equal(bodies[0].args.request_key, bodies[1].args.request_key);
});

test('storage failure before dispatch never sends an unjournaled mutation', () => {
  let calls = 0;
  const t = context();
  t.ctx.root.ownerDocument.defaultView.sessionStorage.setItem = () => { throw new Error('quota'); };
  t.ctx.http = async () => { calls++; };
  const adapter = createGoalsAdapter(t.ctx);
  assert.throws(() => adapter.command('create_goal', { title: '论文' }), /quota/);
  assert.throws(() => adapter.command('create_goal', { title: '论文' }), /quota/);
  assert.equal(calls, 0);
});

test('refused/failed native chat receipts are not presented as a successful turn', async () => {
  for (const receipt of [{ ...nativeReceipt, accepted: false }, { ...nativeReceipt, status: 'failed' }]) {
    const t = context({ send: async () => receipt });
    await feature.mount(t.ctx);
    await assert.rejects(feature.actions['push-goal']({ id: fixtureGoal.goal_id }, t.ctx));
    assert.equal(t.events.filter(([name]) => name === 'goals:advanced').length, 0);
    assert.equal(t.commands.length, 0);
  }
});

test('replayed append conflict preserves the step draft instead of applying success cleanup', async () => {
  const t = context();
  await feature.mount(t.ctx);
  t.ports.panelSub = 'goal:stable-goal';
  const input = { value: 'retry draft' };
  const form = { dataset: { goal: 'stable-goal' }, querySelector: () => input };
  const body = { querySelector: selector => selector === '.addstep' ? form : null,
    querySelectorAll: () => [], insertAdjacentHTML() {} };
  t.ctx.root.querySelector = () => body;
  const current = { ...fixtureGoal, version: 2 };
  t.ctx.http = async path => path.includes('/command') ?
    { applied: false, replayed: true, reason: 'version_conflict', goal: current } : { goals: [current] };
  const result = await feature.actions['goal:add-step']({ id: fixtureGoal.goal_id,
    value: input.value, expected_version: 1 }, t.ctx);
  assert.equal(result.reason, 'version_conflict');
  // Simulate the native renderer recreating the input; decoration restores the
  // captured user draft. A success callback here would have discarded it.
  input.value = '';
  t.ports.mimiPanel(body);
  assert.equal(input.value, 'retry draft');
  assert.equal(form.dataset.version, '2');
});
