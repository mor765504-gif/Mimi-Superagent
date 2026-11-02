import test from 'node:test';
import assert from 'node:assert/strict';
import {webcrypto} from 'node:crypto';
import feature, {connect, load, present, SOURCE_ROWS} from '../../../web/features/connections/feature.js';
globalThis.crypto ||= webcrypto;

function harness() {
  let statuses = Object.values(SOURCE_ROWS).map(source => ({source, configured: true, healthy: true,
    enabled: false, full_ready: false, version: 0, actions: ['connect', 'disconnect']}));
  const calls = [], rows = Object.keys(SOURCE_ROWS).map(id => ({id, on: true}));
  let original = () => {}, renderer = original, readError = null, post = null;
  const ctx = {
    auth: Object.freeze({authenticated: true, principal: 'trusted-alice', profile: 'private'}),
    root: {querySelector() {return null}},
    prototype: {get(name) {return name === 'CONNECT' ? rows : renderer},
      set(_name, value) {renderer = value}, call() {}},
    emit() {}, on() {return () => calls.push('unsubscribe')}, ui: {toast() {}},
    async http(path, options) {
      if (!options) {if (readError) throw readError; return {sources: structuredClone(statuses)}}
      calls.push(structuredClone(options.body));
      if (post) return post(options.body);
      const index = statuses.findIndex(row => row.source === options.body.source);
      const current = statuses[index] = {...statuses[index], version: statuses[index].version + 1,
        enabled: options.body.operation === 'connect', full_ready: options.body.operation === 'connect'};
      return {status: 'PASS', current: structuredClone(current)};
    },
  };
  return {ctx, calls, rows, get renderer() {return renderer}, original,
    failReads(value) {readError = value}, post(fn) {post = fn},
    status(source, patch) {Object.assign(statuses.find(row => row.source === source), patch)}};
}

test('five original actions send real requests with no identity or credential payload', async () => {
  const h = harness();
  const dispose = await feature.mount(h.ctx);
  try {
    assert.notEqual(h.renderer, h.original);
    for (const id of Object.keys(SOURCE_ROWS)) {
      const result = await connect({id, owner: 'forged', profile: 'forged', credentials: 'forged'}, h.ctx);
      assert.equal(result.status, 'PASS');
      assert.equal(h.rows.find(row => row.id === id).on, true);
    }
    for (const body of h.calls) {
      assert.deepEqual(Object.keys(body).sort(), ['expected_version', 'operation', 'request_key', 'source']);
      assert.equal(body.expected_version, 0);
    }
    await connect({id: 'c2'}, h.ctx);
    assert.equal(h.calls.at(-1).operation, 'disconnect');
    assert.equal(h.rows.find(row => row.id === 'c2').on, false);
  } finally {dispose()}
  assert.equal(h.renderer, h.original);
});

test('concurrent clicks issue one operation and transport retry retains its original key', async () => {
  const h = harness();
  await load(h.ctx);
  let reject;
  h.post(() => new Promise((_resolve, no) => {reject = no}));
  const first = connect({id: 'c3'}, h.ctx), second = connect({id: 'c3'}, h.ctx);
  assert.equal(h.calls.length, 1);
  reject(new Error('network interrupted'));
  await Promise.all([assert.rejects(first), assert.rejects(second)]);
  const body = h.calls[0];
  // The server may already have applied connect; a refresh sees it enabled.
  h.status('bilibili', {enabled: true, full_ready: true, version: 1});
  await load(h.ctx);
  h.post(async () => ({status: 'PASS', current: {source: 'bilibili', enabled: true, version: 1}}));
  await connect({id: 'c3'}, h.ctx);
  assert.equal(h.calls[1].request_key, body.request_key);
  assert.equal(h.calls[1].expected_version, 0);
  assert.equal(h.calls[1].operation, 'connect');
});

test('provider rejection has readback and does not flip prototype on', async () => {
  const h = harness();
  await load(h.ctx);
  h.post(async () => {throw Object.assign(new Error('expired'), {status: 409, code: 'AUTH_EXPIRED',
    details: {status: 'FAIL', reason: 'AUTH_EXPIRED', current: {source: 'gmail', version: 0, enabled: false}}})});
  await assert.rejects(connect({id: 'c4'}, h.ctx), /expired/);
  assert.equal(h.rows.find(row => row.id === 'c4').on, false);
  assert.equal(h.calls.length, 1);
});

test('failed read invalidates cached green; unavailable service keeps actions mounted', async () => {
  const h = harness();
  h.status('gmail', {enabled: true, full_ready: true});
  await load(h.ctx);
  assert.equal(h.rows.find(row => row.id === 'c4').on, true);
  h.failReads(Object.assign(new Error('host absent'), {code: 'CONNECTIONS_UNAVAILABLE'}));
  await assert.rejects(load(h.ctx), /host absent/);
  assert.ok(h.rows.every(row => row.on === false));
  const dispose = await feature.mount(h.ctx);
  assert.notEqual(h.renderer, h.original);
  assert.equal(typeof feature.actions.connect, 'function');
  dispose();
});

test('four status dimensions stay separate and forbidden source cannot post', async () => {
  assert.equal(present({configured:true, healthy:false, enabled:true, full_ready:false}),
    'configured: 是 · healthy: 否 · enabled: 是 · full_ready: 否');
  const h = harness();
  h.status('zotero', {actions: [], version: null, reason: 'source_permission_denied'});
  await load(h.ctx);
  await assert.rejects(connect({id:'c2'}, h.ctx), /source_permission_denied/);
  await assert.rejects(connect({id:'no-such-source'}, h.ctx), /未知连接来源/);
  assert.equal(h.calls.length, 0);
});
