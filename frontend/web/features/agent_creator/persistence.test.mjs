import assert from 'node:assert/strict';
import test from 'node:test';
import { customAgentsAPI, STORAGE_KEY } from './feature.js';

test('uses authenticated requests for list, create, edit, pause, resume and delete', async () => {
  const calls = [];
  const api = customAgentsAPI(async (path, options) => {
    calls.push([path, options]);
    return { agents: [], agent: { id: 'agent-1' } };
  });
  const base = '/api/features/custom_agents';
  assert.deepEqual(await api.list(), []);
  assert.equal((await api.save({ name: 'Notes' })).id, 'agent-1');
  await api.save({ role: 'Research' }, 'agent-1');
  await api.save({ status: 'paused' }, 'agent-1');
  await api.save({ status: 'active' }, 'agent-1');
  await api.remove('agent-1');
  assert.deepEqual(calls, [
    [base, undefined],
    [base, { method: 'POST', body: { name: 'Notes' } }],
    [base + '/agent-1', { method: 'PATCH', body: { role: 'Research' } }],
    [base + '/agent-1', { method: 'PATCH', body: { status: 'paused' } }],
    [base + '/agent-1', { method: 'PATCH', body: { status: 'active' } }],
    [base + '/agent-1', { method: 'DELETE' }],
  ]);
});

test('legacy drafts survive a failed acknowledgement and clear only on acknowledged import', async () => {
  const agents = [{ id: 'old', name: 'Legacy', model: 'gpt-old' }];
  const storage = new Map([[STORAGE_KEY, JSON.stringify(agents)]]);
  storage.getItem = storage.get.bind(storage);
  storage.removeItem = storage.delete.bind(storage);
  let available = false;
  const api = customAgentsAPI(async (path, request) => {
    assert.equal(path, '/api/features/custom_agents/migrate');
    assert.deepEqual(request, { method: 'POST', body: { agents } });
    if (!available) throw new Error('Unavailable');
    return { imported: 1 };
  }, storage);
  await assert.rejects(api.importDrafts(), /Unavailable/);
  assert.ok(storage.has(STORAGE_KEY));
  available = true;
  await api.importDrafts();
  assert.ok(!storage.has(STORAGE_KEY));
});
