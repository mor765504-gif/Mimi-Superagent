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

test('unmounted normal actions reject; explicit fixture permits original behavior', async () => {
  const app = runtime();
  await assert.rejects(app.ctx.dispatch('track'), { code: 'FEATURE_UNAVAILABLE' });
  assert.equal(await app.ctx.route('track', {}), true);
  assert.equal(await app.ctx.route('panel', {}), false);
  assert.equal(await runtime(true).ctx.route('track', {}), false);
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

test('registry discovers existing feature.js only in declared workline order', async () => {
  const temp = await mkdtemp(path.resolve('.local/registry-'));
  try {
    for (const dir of ['docs/worklines', 'web/shell', 'web/features/second', 'web/features/first', 'web/features/rogue']) await mkdir(path.join(temp, dir), { recursive: true });
    await writeFile(path.join(temp, 'docs/worklines/index.json'), JSON.stringify({ lines: [{ id: 'U01', feature_id: 'first' }, { id: 'U02', feature_id: 'absent' }, { id: 'U03', feature_id: 'second' }] }));
    for (const name of ['first', 'second', 'rogue']) await writeFile(path.join(temp, `web/features/${name}/feature.js`), 'export default {}');
    assert.deepEqual((await buildRegistry(temp)).map(x => x.id), ['first', 'second']);
    const generated = await readFile(path.join(temp, 'web/shell/feature-registry.generated.js'), 'utf8');
    assert.ok(generated.includes('import("/web/features/first/feature.js")'));
    assert.ok(!generated.includes('rogue'));
  } finally { await rm(temp, { recursive: true }); }
});
