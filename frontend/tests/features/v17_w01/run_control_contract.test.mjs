import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { dirname, join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const PYTHON = process.env.V17_PYTHON || '/Users/jeonchoi/Dev/vnext15-runtime/venv-py312/bin/python';
const FIXTURE = join(HERE, 'fixture_server.py');

function parseSSE(text) {
  const out = [];
  let name = '';
  let data = [];
  for (const line of text.split(/\r?\n/)) {
    if (line.startsWith('event:')) name = line.slice(6).trim();
    else if (line.startsWith('data:')) data.push(line.slice(5).trim());
    else if (!line.trim()) {
      if (data.length) out.push({ name, payload: JSON.parse(data.join('\n')) });
      name = '';
      data = [];
    }
  }
  return out;
}

async function startFixture() {
  const proc = spawn(PYTHON, ['-u', FIXTURE], {
    env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let stderr = '';
  proc.stderr.on('data', chunk => { stderr += chunk.toString(); });
  const port = await new Promise((resolve, reject) => {
    let buf = '';
    const timer = setTimeout(() => reject(new Error(`fixture timeout: ${stderr}`)), 10000);
    proc.stdout.on('data', chunk => {
      buf += chunk.toString();
      const idx = buf.indexOf('\n');
      if (idx >= 0) {
        clearTimeout(timer);
        try {
          resolve(JSON.parse(buf.slice(0, idx)).port);
        } catch (err) {
          reject(err);
        }
      }
    });
    proc.on('exit', code => {
      clearTimeout(timer);
      reject(new Error(`fixture exited ${code}: ${stderr}`));
    });
  });
  const base = `http://127.0.0.1:${port}/api/features/target_role`;
  const ctrl = `http://127.0.0.1:${port}/api/features/_test_control`;
  return {
    base,
    ctrl,
    close: () => new Promise(resolve => {
      proc.once('exit', () => resolve());
      proc.kill('SIGTERM');
    }),
  };
}

test('Seam-1 JS HTTP contract: SSE detach != stop, multi-client replay, stop, queue, steer', async () => {
  const srv = await startFixture();
  try {
    // 1. Start stream and abort Client 1 via AbortController after first chunk
    const ac = new AbortController();
    const res1 = await fetch(`${srv.base}/sessions/s1/chat/stream`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message: 'first-turn' }),
      signal: ac.signal,
    });
    assert.equal(res1.status, 200);
    const reader = res1.body.getReader();
    const first = await reader.read();
    assert.ok(new TextDecoder().decode(first.value).includes('run.started'));
    ac.abort();
    await reader.cancel().catch(() => {});

    // Verify backend run kept running (SSE detach != stop)
    await new Promise(r => setTimeout(r, 120));
    const state1 = await (await fetch(`${srv.ctrl}/state`)).json();
    assert.equal(state1.upstream_interrupted_on_disconnect, false);
    assert.equal(state1.runs['run-1'].status, 'running');

    // 2. While busy, enqueue two messages and cancel the first
    const q1Res = await fetch(`${srv.base}/sessions/s1/queue`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: 'queued-a', mode: 'queue', request_key: 'js-q1' }),
    });
    assert.equal(q1Res.status, 201);
    const q1 = (await q1Res.json()).item;

    const q2Res = await fetch(`${srv.base}/sessions/s1/queue`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: 'queued-b', mode: 'queue' }),
    });
    assert.equal(q2Res.status, 201);

    const delRes = await fetch(`${srv.base}/sessions/s1/queue/${encodeURIComponent(q1.queue_id)}`, {
      method: 'DELETE',
    });
    assert.equal(delRes.status, 200);
    assert.equal((await delRes.json()).item.status, 'cancelled');

    // 3. Steer confirmed vs honest 501 STEER_UNSUPPORTED
    const steerOk = await fetch(`${srv.base}/sessions/s1/runs/run-1/steer`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: 'keep concise', request_key: 'js-steer-1' }),
    });
    assert.equal(steerOk.status, 200);
    assert.equal((await steerOk.json()).confirmed, true);

    await fetch(`${srv.ctrl}/mode`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ steer_mode: 'no_steer_attr_409', auto_complete: true }),
    });
    const steerUnsupported = await fetch(`${srv.base}/sessions/s1/runs/run-1/steer`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: 'should fail honestly' }),
    });
    assert.equal(steerUnsupported.status, 501);
    assert.equal((await steerUnsupported.json()).error.code, 'STEER_UNSUPPORTED');

    // 4. Secondary client subscribes via /events?after_seq=1 and observes explicit stop -> cancelled
    const eventsPromise = fetch(`${srv.base}/sessions/s1/runs/run-1/events?after_seq=1`).then(r => r.text());
    await new Promise(r => setTimeout(r, 80));

    const stopRes = await fetch(`${srv.base}/sessions/s1/runs/run-1/stop`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ scope: 'current_turn', request_key: 'js-stop-1' }),
    });
    assert.equal(stopRes.status, 200);
    const stopBody = await stopRes.json();
    assert.ok(['stopping', 'cancelled'].includes(stopBody.status));

    const events = parseSSE(await eventsPromise);
    assert.ok(!events.some(e => e.name === 'run.started'), 'after_seq=1 should skip seq=1');
    assert.ok(events.some(e => e.name === 'run.steered'), 'should observe confirmed steer event');
    assert.ok(events.some(e => e.name === 'run.cancelled'), 'should observe authoritative terminal cancel');

    // 5. After run-1 settles as cancelled, queued-b auto-drains as run-2
    let finalState = null;
    for (let i = 0; i < 40; i += 1) {
      finalState = await (await fetch(`${srv.ctrl}/state`)).json();
      if (finalState.runs['run-2']?.status === 'completed') break;
      await new Promise(r => setTimeout(r, 50));
    }
    assert.deepEqual(finalState.posts, ['first-turn', 'queued-b']);
    assert.equal(finalState.runs['run-1'].status, 'cancelled');
    assert.equal(finalState.runs['run-2'].status, 'completed');
  } finally {
    await srv.close();
  }
});
