import test from 'node:test';
import {panelFixture} from './panel-fixture.mjs';
import assert from 'node:assert/strict';
import { projectTasks, laneOf, tasksHTML, taskSummary } from '../../../web/shared/workshop/tasks.js';

const task = (id, state, attempt) => ({spec:{task_id:id, goal:`<${id}>`}, state, current_attempt_id: attempt ? `${id}-a` : null});
const attempt = (id, state) => ({task_id:id, attempt_id:`${id}-a`, generation:1, state, runner_ref:'sol', result_refs:[]});
const snapshot = rows => ({revision:3,
  tasks: rows.map(([id, s, a]) => task(id, s, a)),
  attempts: rows.filter(([, , a]) => a).map(([id, , a]) => attempt(id, a)),
  events: rows.map(([id], i) => ({task_id:id, seq:i, event_type:'transition', observed_at:1730000000 + i, occurred_at:null}))});

test('lane position follows the authoritative task and current attempt state', () => {
  const cases = [
    ['PLANNED', null, -1, 'queue'], ['READY', null, -1, 'queue'],
    ['RUNNING', 'STARTING', 0, 'run'], ['RUNNING', 'RUNNING', 1, 'run'],
    ['RUNNING', 'EXITED', 2, 'wait'], ['RUNNING', 'FAILED', 1, 'bad'], ['RUNNING', 'UNKNOWN', 1, 'bad'],
    ['REVIEW_READY', 'EXITED', 3, 'run'], ['INTEGRATION_READY', 'EXITED', 3, 'run'],
    ['ACCEPTED', 'EXITED', 4, 'done'],
    ['BLOCKED', 'EXITED', 2, 'bad'], ['BLOCKED', 'FAILED', 1, 'bad'], ['BLOCKED', null, 0, 'bad'],
    ['CANCELLED', 'CANCELLED', 1, 'hold']];
  const tasks = projectTasks(snapshot(cases.map(([s, a], i) => [`t${i}`, s, a])));
  tasks.forEach((t, i) => {
    const [state, att, at, kind] = cases[i];
    assert.deepEqual([laneOf(t).at, laneOf(t).kind], [at, kind], `${state}/${att}`);
  });
});

test('accepted work never claims delivery; projection still carries no stage number', () => {
  const [t] = projectTasks(snapshot([['x', 'ACCEPTED', 'EXITED']]));
  assert.equal(t.at, undefined);
  const html = tasksHTML([t]);
  assert.match(html, /class="nd ok"/);
  assert.doesNotMatch(html, /data-ok-stage="delivered"|data-stage-at="5"|·\s*<span[^>]*>已交付<\/span>/);
  assert.equal(html.match(/class="nd ok"/g).length, 1);
});

test('lanes escape names, keep the raw state visible and preserve stable trunk order', () => {
  const tasks = projectTasks(snapshot([['done', 'ACCEPTED', 'EXITED'], ['run', 'RUNNING', 'RUNNING'],
    ['gap', 'RUNNING', 'EXITED'], ['stuck', 'BLOCKED', 'FAILED']]));
  const html = tasksHTML(tasks);
  assert.doesNotMatch(html, /<stuck>/); assert.match(html, /&lt;stuck&gt;/);
  assert.match(html, /title="BLOCKED · FAILED"/);
  const order = [...html.matchAll(/<div class="lane [^"]*"[^>]*\bdata-id="([^"]+)"/g)].map(m => m[1]);
  assert.deepEqual(order, ['done', 'run', 'gap', 'stuck']);
  assert.doesNotMatch(html, /aria-label="[^"]*&lt;span/);
  assert.doesNotMatch(html, /aria-label="[^"]*data-workshop-copy/);
  assert.match(html, /派出 4 包/);
  assert.equal(taskSummary(tasks), '4 包：1 包等你定，1 包写完没人收，1 包在做，1 包已收口');
  assert.equal(tasksHTML([]), '<p class="ro">没有任务记录。</p>');
});

test('an advancing lane grows once and a new task grows out of the trunk', async () => {
  // A fresh module instance: what was already drawn is module state, and the first draw animates nothing.
  const { projectTasks, tasksHTML } = await import('../../../web/shared/workshop/tasks.js?grow');
  const first = projectTasks(snapshot([['g1', 'RUNNING', 'RUNNING']]));
  assert.doesNotMatch(tasksHTML(first), /fresh|data-born/);
  const later = projectTasks(snapshot([['g1', 'RUNNING', 'EXITED'], ['g2', 'RUNNING', 'STARTING']]));
  const html = tasksHTML(later);
  assert.match(html, /data-id="g1"[^>]*>.*class="sg done fresh"/s);
  assert.match(html, /class="lane st-run" style="--bd:-?\d+ms" data-born="1"(?: role="button" tabindex="0")? data-act="tdetail" data-id="g2"/);
});

test('the task list follows the host: polls while shown, redraws only on a new revision', async t => {
  t.mock.timers.enable({apis: ['setInterval']});
  const { default: feature } = await import('../../../web/features/workshop_redo/feature.js');
  let current = snapshot([['p', 'RUNNING', 'RUNNING']]), reads = 0;
  const ports = {TASKS: [], WORKERS: [], panelSub: null, view: 'c0'};
  const body = panelFixture(), flush = () => new Promise(r => setImmediate(r));
  const ctx = {auth: {authenticated: true, principal: 'p'}, http: async () => { reads++; return current; },
    prototype: {get: k => ports[k], set: (k, v) => ports[k] = v}, slots: {'p-body': body, 'p-title': {}},
    ui: {toast() {}, refresh() {}}, emit() {}, on: () => () => {}};
  const cleanup = await feature.mount(ctx);
  body.innerHTML = 'drawn';
  t.mock.timers.tick(4000); await flush();
  assert.equal(reads, 2); assert.equal(body.innerHTML, 'drawn');
  current = {...snapshot([['p', 'RUNNING', 'EXITED']]), revision: 4};
  t.mock.timers.tick(4000); await flush();
  assert.match(body.innerHTML, /写完了，等总控收结果/);
  ports.panelSub = 'tk:p';
  t.mock.timers.tick(4000); await flush();
  assert.equal(reads, 4);
  cleanup();
  ports.panelSub = null;
  t.mock.timers.tick(8000); await flush();
  assert.equal(reads, 4);
});
