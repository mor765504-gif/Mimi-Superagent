import test from 'node:test';
import assert from 'node:assert/strict';
import feature, { createController } from '../../../web/features/workshop_hold_stop/feature.js';
import { projectWorkers, workerDetail } from '../../../web/shared/workshop/workers.js';
import { overview } from '../../../web/shared/workshop/monitor.js';

const snapshot = (state = 'RUNNING', id = 'attempt-a', revision = 4) => ({repo_id: 'r', revision,
  tasks: [{spec: {task_id: 'task', goal: 'Real goal'}, current_attempt_id: id, state: 'RUNNING'}],
  attempts: [{attempt_id: id, task_id: 'task', state}], claims: [{owner_ref: id}], holds: [],
  source: 'ControlClient.snapshot', observed_at: 100,
  workers: [{attempt_id: id, task_id: 'task', generation: 1, state, model: null, executor: 'runner',
    current: true, goal: 'Real goal', input: {goal: '<unsafe>'}, output_refs: [], claims: [{}], observed_at: 100}]});
function harness(post) {
  const requests = [], draws = [], emissions = [];
  let current = snapshot();
  const ctx = {http: async (path, options) => {
    requests.push({path, options});
    if (!options) return path.includes('/events?') ? {events: []} : current;
    return post(path, options, value => {current = value;});
  }, prototype: {set() {}}, emit: (...args) => emissions.push(args)};
  const controller = createController(ctx, {repoId: 'r', render: state => draws.push(
    [...state.pending.entries()].map(([id, value]) => ({id, ...value})))});
  return {controller, draws, requests, emissions};
}

test('native exports, state and unknown values remain truthful', () => {
  assert.equal(feature.id, 'workshop_hold_stop');
  assert.equal(typeof feature.actions.hold, 'function');
  assert.equal(typeof feature.actions.wstop, 'function');
  const snap = snapshot('UNKNOWN'), workers = projectWorkers(snap);
  assert.equal(workers[0].model, '模型未知');
  assert.equal(workers[0].st, 'unknown');
  assert.equal(overview(snap).unknown, 1);
  const detail = workerDetail(workers[0], snap, {state: 'CANCEL_REQUESTED'});
  assert.match(detail, /UNKNOWN · 仍占资源/);
  assert.match(detail, /继续查询/);
  assert.match(detail, /&lt;unsafe&gt;/);
  assert.doesNotMatch(detail, /释放已退出资源|已停 · 退出已确认/);
  assert.match(workerDetail(workers[0], snap, {error: '查询未获确认'}), /UNKNOWN · 仍占资源/);
});

test('native terminal, quiet and stop intent remain distinct',()=>{
  const terminal=snapshot('TERMINAL'); terminal.workers[0].quiet=false;
  assert.equal(projectWorkers(terminal)[0].st,'wait');
  terminal.workers[0].stop_requested=true;
  assert.equal(projectWorkers(terminal)[0].st,'cancel');
  terminal.workers[0].quiet=true;
  const worker=projectWorkers(terminal)[0];assert.equal(worker.st,'done');
  assert.match(workerDetail(worker,terminal),/停止请求已记录 · 静默已确认/);
  assert.doesNotMatch(workerDetail(worker,terminal),/已停 · 退出已确认/);
});

test('stop paints request pending then CANCEL_REQUESTED and pins original attempt across navigation', async () => {
  let resolve;
  const gate = new Promise(r => {resolve = r;});
  const h = harness(async (path, options, set) => {
    await gate;
    set(snapshot('CANCEL_REQUESTED'));
    return {state: 'CANCEL_REQUESTED', confirmed: false};
  });
  await h.controller.refresh();
  const stopping = h.controller.operate('stop', {id: 'attempt-a'});
  assert.equal(h.draws.at(-1)[0].phase, 'preparing');
  // A read for another UI selection completes before the original mutation.
  await h.controller.refresh();
  resolve(); await stopping;
  assert.ok(h.draws.some(draw => draw.some(item => item.phase === 'sending')));
  const mutation = h.requests.find(r => r.options);
  assert.equal(mutation.options.body.attempt_id, 'attempt-a');
  assert.equal(mutation.options.body.expected_revision, 4);
  assert.equal(h.controller.state().pending.get('attempt-a').state, 'CANCEL_REQUESTED');
  assert.match(workerDetail(h.controller.state().workers[0], h.controller.state().snapshot,
    h.controller.state().pending.get('attempt-a')), /CANCEL_REQUESTED/);
  assert.doesNotMatch(workerDetail(h.controller.state().workers[0], h.controller.state().snapshot,
    h.controller.state().pending.get('attempt-a')), /已停 · 退出已确认/);
});

test('actual terminal snapshot alone enables confirmed stopped label and release', async () => {
  const h = harness(async (path, options, set) => {
    set(snapshot('CANCELLED', 'attempt-a', 6)); return snapshot('CANCELLED');
  });
  await h.controller.refresh(); await h.controller.operate('inspect', {id: 'attempt-a'});
  const state = h.controller.state();
  const html = workerDetail(state.workers[0], state.snapshot, state.pending.get('attempt-a'));
  assert.match(html, /已停 · 退出已确认/); assert.match(html, /释放已退出资源/);
});

test('failed cancel remains visible, never emits successful receipt', async () => {
  const h = harness(async () => {throw new Error('control denied');});
  await h.controller.refresh();
  await assert.rejects(h.controller.operate('stop', {id: 'attempt-a'}), /control denied/);
  assert.equal(h.controller.state().snapshot.workers[0].state, 'RUNNING');
  assert.equal(h.controller.state().pending.get('attempt-a').phase, 'error');
  assert.equal(h.emissions.filter(([name]) => name === 'workshop:receipt').length, 0);
});

test('unknown stop is resolved by same-key status read, never blind repost',async()=>{
  let posts=0,statusKey=null;
  const ctx={auth:{authenticated:true,principal:'p',profile:'default'},http:async(path,options)=>{
    if(path.includes('/request-status?')){statusKey=new URL('http://local'+path).searchParams.get('request_key');return {status:'acknowledged'};}
    if(!options)return path.includes('/events?')?{events:[]}:snapshot();
    posts++;throw Object.assign(new Error('lost'),{status:503});
  },prototype:{set(){}},emit(){}};
  const c=createController(ctx,{repoId:'r'});await c.refresh();
  await assert.rejects(c.operate('stop',{id:'attempt-a'}),/lost/);
  const recovered=await c.operate('stop',{id:'attempt-a'});
  assert.equal(recovered.state,'STOP_REQUESTED');assert.ok(statusKey);assert.equal(posts,1);
});

test('hold sends real task id, reason, resume rule and observed revision', async () => {
  const h = harness(async () => ({status: 'ok'}));
  await h.controller.refresh();
  await h.controller.operate('hold', {id: 'task', reason: '等待新证据'});
  const body = h.requests.find(r => r.options).options.body;
  assert.equal(body.task_id, 'task'); assert.equal(body.reason, '等待新证据');
  assert.equal(body.resume_rule, 'manual_after_terminal_and_claims_released');
  assert.equal(body.expected_revision, 4); assert.ok(body.request_key);
  assert.equal(body.attempt_id, undefined); assert.equal(body.process_ref, undefined);
});

test('failed, blocked, and waiting_reason workers project into stuck filter instead of done/unknown', () => {
  const failedSnap = snapshot('FAILED');
  failedSnap.workers[0].quiet = true;
  assert.equal(projectWorkers(failedSnap)[0].st, 'stuck');
  const blockedSnap = snapshot('BLOCKED');
  assert.equal(projectWorkers(blockedSnap)[0].st, 'stuck');
  const waitEnvSnap = snapshot('RESERVED');
  waitEnvSnap.tasks[0].waiting_reason = 'WAIT_ENVIRONMENT';
  assert.equal(projectWorkers(waitEnvSnap)[0].st, 'stuck');
});
