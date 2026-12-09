import test from 'node:test';
import assert from 'node:assert/strict';
import { createRuntime, resolveAction } from '../../../web/shell/runtime.js';
import { buildRegistry } from '../../../tools/build-feature-registry.mjs';
import { mkdtemp, mkdir, writeFile, readFile, rm } from 'node:fs/promises';
import path from 'node:path';
await mkdir('.local', { recursive: true });
const fakeRoot = { id: 'app', querySelectorAll: () => [] };
function runtime(fixture = false) {
  return createRuntime({ root: fakeRoot, fixture, auth: { authenticated: false }, http() {}, ui: { toast() {} } });
}

test('owner actions receive original payload, override fixture, and duplicate actions fail', async () => {
  const app = runtime(true), calls = [];
  await app.mount({ id: 'mimi_tasks', actions: { track: (payload, ctx) => calls.push([payload.id, ctx.fixture]) } }, 'mimi_tasks');
  assert.equal(await app.ctx.route('track', { id: 'real-123' }), true);
  assert.deepEqual(calls, [['real-123', true]]);
  await assert.rejects(app.mount({ id: 'other', actions: { track() {} } }, 'other'), /Duplicate action/);
  await assert.rejects(app.mount({ id: 'mimi_tasks' }, 'mimi_tasks'), /Duplicate feature/);
});

test('unmounted actions reject in normal and fixture mode without fake effects', async () => {
  const app = runtime();
  await assert.rejects(app.ctx.dispatch('track'), { code: 'FEATURE_UNAVAILABLE' });
  assert.equal(await app.ctx.route('track', {}), true);
  assert.equal(await app.ctx.route('panel', {}), false);
  assert.equal(await runtime(true).ctx.route('track', {}), true);
  assert.equal(await runtime(true).ctx.route('unmapped-action', {}), true);
  assert.throws(()=>{app.ctx.fixture=true},TypeError);
});

test('independent task owners mount original multiplexed buttons without collision', async () => {
  const app = runtime(), calls = [];
  for (const [id, action] of [['workshop_redo', 'task:redo'], ['workshop_accept', 'task:accept'], ['workshop_deliver', 'task:deliver']]) {
    await app.mount({ id, actions: { [action]: payload => calls.push([action, payload.id]) } }, id);
  }
  for (const v of ['redo', 'accept', 'deliver']) await app.ctx.route('task', { id: 'package-1', dataset: { v } });
  assert.deepEqual(calls.map(x => x[0]), ['task:redo', 'task:accept', 'task:deliver']);
  assert.equal(resolveAction('wcollect'), 'task:collect');
});

test('failed feature mount rolls back its handlers and events unsubscribe', async () => {
  const app = runtime(), calls = [];
  const off = app.ctx.on('fact', x => calls.push(x)); app.ctx.emit('fact', 1); off(); app.ctx.emit('fact', 2);
  assert.deepEqual(calls, [1]);
  await assert.rejects(app.mount({ id: 'bad', actions: { track() {} }, mount() { throw Error('upstream not ready'); } }, 'bad'));
  await assert.rejects(app.ctx.dispatch('track'), { code: 'FEATURE_UNAVAILABLE' });
  assert.equal(app.mounted.has('bad'), false);
});

test('failed async mount removes only its subscriptions, including a shared callback', async () => {
  const app = runtime(), calls = [], shared = () => calls.push('shared');
  app.ctx.on('shell:view', () => calls.push('shell'));
  await app.mount({ id: 'sibling', mount(ctx) {
    ctx.on('shell:view', shared);
    ctx.on('shell:view', () => calls.push('sibling'));
  } }, 'sibling');
  await assert.rejects(app.mount({ id: 'bad', actions: { track() {} }, async mount(ctx) {
    ctx.on('shell:view', shared);
    await Promise.resolve();
    ctx.on('shell:view', () => calls.push('failed'));
    throw Error('mount failed');
  } }, 'bad'), /mount failed/);
  app.ctx.emit('shell:view');
  assert.deepEqual(calls, ['shell', 'shared', 'sibling']);
  assert.equal(app.mounted.has('bad'), false);
  await assert.rejects(app.ctx.dispatch('track'), { code: 'FEATURE_UNAVAILABLE' });
  app.dispose(); calls.length = 0; app.ctx.emit('shell:view');
  assert.deepEqual(calls, ['shell'], 'shared shell bus remains usable after feature teardown');
});

test('runtimeKey shares frozen identity across base and sibling contexts, isolated per runtime', async () => {
  const app = runtime(), other = runtime(), contexts = [], actionContexts = [];
  for (const id of ['first', 'sibling']) {
    await app.mount({ id, mount(ctx) { contexts.push(ctx); }, actions: {
      [id]: (_payload, ctx) => { actionContexts.push(ctx); },
    } }, id);
  }
  let otherCtx;
  await other.mount({ id: 'first', mount(ctx) { otherCtx = ctx; } }, 'first');
  assert.equal(typeof app.ctx.runtimeKey, 'object');
  assert.notEqual(app.ctx.runtimeKey, null);
  assert.equal(Object.isFrozen(app.ctx.runtimeKey), true);
  assert.deepEqual(Reflect.ownKeys(app.ctx.runtimeKey), [], 'runtime key contains no data');
  assert.notEqual(app.ctx.runtimeKey, other.ctx.runtimeKey);
  assert.equal(otherCtx.runtimeKey, other.ctx.runtimeKey);
  assert.equal(Object.isFrozen(other.ctx.runtimeKey), true);
  assert.notEqual(contexts[0], app.ctx);
  assert.notEqual(contexts[0], contexts[1]);
  for (const ctx of [app.ctx, ...contexts]) {
    assert.equal(ctx.runtimeKey, app.ctx.runtimeKey);
    assert.equal(Object.isFrozen(ctx), true);
    assert.throws(() => { ctx.runtimeKey = {}; }, TypeError);
    assert.throws(() => { ctx.runtimeKey.extra = true; }, TypeError);
  }
  await app.ctx.dispatch('first');
  await app.ctx.dispatch('sibling');
  assert.deepEqual(actionContexts, contexts);
  assert.equal(actionContexts[0], contexts[0]);
  assert.equal(actionContexts[1], contexts[1]);
  app.dispose(); other.dispose();
});

test('mount and actions share a scoped context; dispose releases subscriptions even if cleanup throws', async () => {
  const app = runtime(), calls = []; let mountedCtx, actionCtx, cleanupCalls = 0;
  await app.mount({ id: 'good', mount(ctx) {
    mountedCtx = ctx; ctx.on('fact', () => calls.push('mount'));
    return () => { cleanupCalls++; };
  }, actions: { track(_payload, ctx) {
    actionCtx = ctx; ctx.on('fact', () => calls.push('action'));
  } } }, 'good');
  await app.mount({ id: 'throws', mount(ctx) {
    ctx.on('fact', () => calls.push('throws'));
    return () => { throw Error('cleanup failed'); };
  } }, 'throws');
  await app.ctx.dispatch('track'); assert.equal(actionCtx, mountedCtx);
  app.ctx.emit('fact'); assert.deepEqual(calls, ['mount', 'throws', 'action']);
  assert.throws(() => app.dispose(), /cleanup/i);
  calls.length = 0; app.ctx.emit('fact'); assert.deepEqual(calls, []);
  assert.equal(cleanupCalls, 1); assert.equal(app.mounted.size, 0);
  await assert.rejects(app.ctx.dispatch('track'), { code: 'FEATURE_UNAVAILABLE' });
  app.dispose(); assert.equal(cleanupCalls, 1);
});

test('registry preserves declared order including explicit server-only descriptors', async () => {
  const temp = await mkdtemp(path.resolve('.local/registry-'));
  try {
    for (const dir of ['contracts/common', 'docs/worklines', 'web/shell', 'web/features/second', 'web/features/first', 'web/features/rogue']) await mkdir(path.join(temp, dir), { recursive: true });
    await writeFile(path.join(temp, 'docs/worklines/index.json'), JSON.stringify({ lines: [{ id: 'U01', feature_id: 'first' }, { id: 'U02', feature_id: 'absent' }, { id: 'U03', feature_id: 'second' }] }));
    await writeFile(path.join(temp, 'contracts/common/feature-lifecycle.json'), JSON.stringify({bootstrap:['first'],features:[{id:'first',owner:'U01',aliases:[],dependencies:[],actions:[],views:['first'],lifetime:'session',declaration:'browser'},{id:'absent',owner:'U02',aliases:[],dependencies:[],actions:[],views:[],lifetime:'session',declaration:'server-only'},{id:'second',owner:'U03',aliases:[],dependencies:[],actions:[],views:['second'],lifetime:'view',declaration:'browser'}]}));
    for (const name of ['first', 'second', 'rogue']) await writeFile(path.join(temp, `web/features/${name}/feature.js`), 'export default {}');
    assert.deepEqual((await buildRegistry(temp)).map(x => x.id), ['first', 'absent', 'second']);
    const generated = await readFile(path.join(temp, 'web/shell/feature-registry.generated.js'), 'utf8');
    assert.ok(generated.includes('import("/web/features/first/feature.js")'));
    assert.ok(!generated.includes('rogue'));
  } finally { await rm(temp, { recursive: true }); }
});


test('throwing prototype cleanup still releases features and handlers exactly once', async () => {
  const app=runtime(); let prototypeCalls=0, featureCalls=0, events=0;
  app.attachPrototype({dispose(){prototypeCalls++;throw Error('prototype cleanup failed');}});
  await app.mount({id:'mimi_tasks',mount(ctx){ctx.on('fact',()=>events++);return ()=>featureCalls++;},actions:{track(){}}},'mimi_tasks');
  app.ctx.emit('fact'); assert.equal(events,1);
  assert.throws(()=>app.dispose(),error=>error instanceof AggregateError && error.errors.some(e=>e.message==='prototype cleanup failed'));
  assert.equal(featureCalls,1); assert.equal(app.mounted.size,0);
  app.ctx.emit('fact'); assert.equal(events,1);
  await assert.rejects(app.ctx.dispatch('track'),{code:'FEATURE_UNAVAILABLE'});
  app.dispose(); assert.equal(prototypeCalls,1);assert.equal(featureCalls,1);
});
