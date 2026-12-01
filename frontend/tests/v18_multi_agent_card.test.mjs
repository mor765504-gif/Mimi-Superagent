import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  UI_CONTRACT,
  UI_EVENT_TYPES,
  COLLAB_UI_EVENT_TYPES,
  ALL_UI_EVENT_TYPES,
  isMimiUiEvent,
  translateMimiUiEvent,
} from '../web/shared/chat/mimi-ui-events.js';
import {
  classifyActivityType,
  createActivityProjector,
  normalizeCollabStatus,
} from '../web/shared/chat/activity-projector.js';
import { ChatSession } from '../web/shared/chat/session.js';
import {
  projectWorkers,
  resolveWanziStateFromTaskStatus,
} from '../web/shared/workshop/workers.js';
import { projectTasks } from '../web/shared/workshop/tasks.js';
import {
  triggerCollabBeamTransition,
  resetCollabBeamHistory,
} from '../web/shared/workshop/beam.js';
import {
  CANONICAL_STATUS_META,
  projectCollabTurn,
  renderMultiAgentCardHTML,
  mountMultiAgentCard,
} from '../web/shared/chat/multi-agent-card.js';

const FRONTEND_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

function makeUiEvent(type, payload = {}, overrides = {}) {
  return {
    contract: UI_CONTRACT,
    type,
    session_id: overrides.session_id || 'sess-collab-1',
    origin_session_id: overrides.origin_session_id || 'sess-collab-1',
    message_id: overrides.message_id || 'msg-collab-1',
    run_id: overrides.run_id || 'run-collab-1',
    state_revision: String(overrides.state_revision ?? 1),
    ...(overrides.seq !== undefined ? { seq: overrides.seq } : {}),
    payload,
  };
}

function createFakeContainer() {
  const listeners = new Map();
  const elements = new Map();
  let html = '';

  const container = {
    get innerHTML() { return html; },
    set innerHTML(v) {
      html = String(v ?? '');
      elements.clear();
      // Index interactive elements by attribute for lightweight DOM delegation tests
      const attrMatches = html.matchAll(/<([a-z0-9]+)([^>]*)>/gi);
      for (const m of attrMatches) {
        const tag = m[1].toLowerCase();
        const rawAttrs = m[2];
        const attrs = new Map();
        for (const am of rawAttrs.matchAll(/([a-z0-9_-]+)="([^"]*)"/gi)) {
          attrs.set(am[1], am[2]);
        }
        const fakeEl = {
          tagName: tag.toUpperCase(),
          value: '',
          parentElement: container,
          getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
          hasAttribute(k) { return attrs.has(k); },
          dataset: new Proxy({}, {
            get(_, prop) {
              const attr = 'data-' + String(prop).replace(/[A-Z]/g, c => '-' + c.toLowerCase());
              return attrs.get(attr);
            },
          }),
        };
        for (const [k, val] of attrs.entries()) {
          if (!elements.has(k)) elements.set(k, []);
          elements.get(k).push(fakeEl);
        }
      }
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      listeners.get(type)?.delete(fn);
    },
    querySelector(sel) {
      const m = sel.match(/\[([a-z0-9_-]+)(?:="([^"]*)")?\]/i);
      if (!m) return null;
      const list = elements.get(m[1]) || [];
      if (m[2] !== undefined) return list.find(el => el.getAttribute(m[1]) === m[2]) || null;
      return list[0] || null;
    },
    querySelectorAll(sel) {
      const m = sel.match(/\[([a-z0-9_-]+)(?:="([^"]*)")?\]/i);
      if (!m) return [];
      const list = elements.get(m[1]) || [];
      if (m[2] !== undefined) return list.filter(el => el.getAttribute(m[1]) === m[2]);
      return list;
    },
    async clickAttr(attrName, attrVal) {
      const list = elements.get(attrName) || [];
      const el = attrVal !== undefined ? list.find(x => x.getAttribute(attrName) === attrVal) : list[0];
      if (!el) throw new Error(`Missing element [${attrName}="${attrVal}"]`);
      for (const fn of [...(listeners.get('click') || [])]) {
        await fn({ target: el });
      }
      return el;
    },
    setInput(attrName, attrVal, value) {
      const el = this.querySelector(`[${attrName}="${attrVal}"]`);
      if (!el) throw new Error(`Missing input [${attrName}="${attrVal}"]`);
      el.value = value;
      for (const fn of [...(listeners.get('input') || [])]) {
        fn({ target: el });
      }
      return el;
    },
  };
  return container;
}

test('WP-2B 1: classifyActivityType routes mimi_<method> orchestration tools and mimi_mcp_app_read accurately', () => {
  for (const tool of [
    'mimi_submit_plan',
    'mimi_amend_task',
    'mimi_append_context',
    'mimi_stop_task',
    'mimi_status',
    'mimi_list_tasks',
    'mimi_orchestration_submit_plan',
    'mimi_orchestration_amend_task',
    'mimi_orchestration_append_context',
    'mimi_orchestration_stop_task',
    'mimi_orchestration_status',
    'mimi_orchestration_list_tasks',
  ]) {
    assert.equal(classifyActivityType({ tool }), 'external_agent', `${tool} must classify as external_agent`);
  }

  assert.equal(classifyActivityType({ tool: 'mimi_resume_task' }), 'task_recovery');
  assert.equal(classifyActivityType({ tool: 'mimi_orchestration_resume_task' }), 'task_recovery');
  assert.equal(classifyActivityType({ tool: 'mimi_mcp_app_read' }), 'mcp');
  assert.notEqual(classifyActivityType({ tool: 'mimi_mcp_app_read' }), 'tool');
});

test('WP-2B 2: mimi-ui-events preserves UI_EVENT_TYPES=9 while recognizing & sanitizing all 4 collab.* events', () => {
  assert.equal(UI_EVENT_TYPES.length, 9);
  assert.deepEqual(COLLAB_UI_EVENT_TYPES, [
    'collab.plan',
    'collab.task.updated',
    'collab.worker.status',
    'collab.completed',
  ]);
  assert.equal(ALL_UI_EVENT_TYPES.length, 13);

  const planFrame = {
    name: 'collab.plan',
    payload: makeUiEvent('collab.plan', {
      title: '文献与财务协同分析',
      summary: '并行检索文献并汇总季度财务数据',
      total_count: 2,
      completed_count: 0,
      api_key: 'sk-secret-must-strip',
      tasks: [
        {
          task_id: 'task-lit',
          attempt_id: null,
          parent_task_id: 'task-root',
          seat_id: 'lit',
          agent_id: 'agent-lit',
          agent_name: '文献检索员',
          model: 'deepseek-chat',
          status: 'idle',
          title: '检索最新论文',
          avatar_spec: { kind: 'seat', id: 'lit', palette: 'lavender', expression: 'idle', state: 'idle' },
        },
      ],
    }, { seq: 1 }),
  };

  assert.equal(isMimiUiEvent(planFrame), true);
  const translated = translateMimiUiEvent(planFrame, { originSessionId: 'sess-collab-1' });
  assert.equal(translated.recognized, true);
  assert.equal(translated.sessionEvents.length, 0);
  assert.equal(translated.sideEvents.some(s => s.name === 'mimi-ui:event'), true);
  assert.equal(translated.sideEvents.some(s => s.name === 'collab:plan'), true);
  assert.equal('api_key' in translated.canonical.payload, false);
  assert.equal(translated.canonical.payload.tasks[0].seat_id, 'lit');
});

test('WP-2B 3: ActivityProjector preserves canonical identity fields, deduplicates task updates, and hydrates collab_runs', () => {
  const projector = createActivityProjector({ sessionId: 'sess-collab-1' });
  const session = new ChatSession('sess-collab-1');

  const planEv = makeUiEvent('collab.plan', {
    title: '并行研究计划',
    summary: '拆分为检索与撰写两个阶段',
    total_count: 2,
    completed_count: 0,
    tasks: [
      {
        task_id: 't1',
        attempt_id: null,
        parent_task_id: 't-root',
        seat_id: 'research',
        agent_id: 'worker-research',
        agent_name: '深度研究席位',
        model: 'deepseek-reasoner',
        status: 'idle',
        title: '检索一手资料',
        avatar_spec: { kind: 'seat', id: 'research', palette: 'sky', icon_id: 'i-dept-research' },
      },
      {
        task_id: 't2',
        attempt_id: null,
        parent_task_id: 't-root',
        seat_id: 'report',
        agent_id: 'worker-report',
        agent_name: '报告撰写席位',
        model: null,
        status: 'idle',
        title: '汇总对比结论',
      },
    ],
  }, { seq: 1 });

  assert.equal(projector.consume(planEv), true);
  assert.equal(session.observeUiEvent(planEv), true);
  assert.equal(session.activityProjector.getCollabPlan('run-collab-1').tasks.length, 2);

  // Update t1 with attempt_id & running status -> zero duplicate rows!
  const updEv = makeUiEvent('collab.task.updated', {
    task_id: 't1',
    attempt_id: 'att-t1-1',
    parent_task_id: 't-root',
    seat_id: 'research',
    agent_id: 'worker-research',
    agent_name: '深度研究席位',
    model: 'deepseek-reasoner',
    status: 'running',
    summary: '正在抓取 arXiv 摘要',
    output_delta: 'Fetched 12 abstracts',
  }, { seq: 2 });
  assert.equal(projector.consume(updEv), true);

  // Worker telemetry update -> still single row for t1
  const workerEv = makeUiEvent('collab.worker.status', {
    task_id: 't1',
    attempt_id: 'att-t1-1',
    seat_id: 'research',
    agent_id: 'worker-research',
    model: 'deepseek-reasoner',
    status: 'done',
    progress: '1/1',
    summary: '已整理 12 篇核心论文',
  }, { seq: 3 });
  assert.equal(projector.consume(workerEv), true);

  // Late stale running delta for t1 MUST NOT regress `done` back to `running`!
  const lateStale = makeUiEvent('collab.task.updated', {
    task_id: 't1',
    attempt_id: 'att-t1-1',
    status: 'running',
  }, { seq: 4 });
  projector.consume(lateStale);

  const activities = projector.getRunActivities('run-collab-1');
  assert.equal(activities.length, 2);
  const t1Act = activities.find(a => a.task_id === 't1');
  assert.ok(t1Act);
  assert.equal(t1Act.attempt_id, 'att-t1-1');
  assert.equal(t1Act.parent_task_id, 't-root');
  assert.equal(t1Act.seat_id, 'research');
  assert.equal(t1Act.agent_id, 'worker-research');
  assert.equal(t1Act.agent_name, '深度研究席位');
  assert.equal(t1Act.model, 'deepseek-reasoner');
  assert.equal(t1Act.avatar_spec.palette, 'sky');
  assert.equal(t1Act.status, 'completed');
  assert.equal(t1Act.collab_status, 'done');

  const plan = projector.getCollabPlan('run-collab-1');
  assert.equal(plan.completedCount, 1);
  assert.equal(plan.totalCount, 2);
  assert.equal(plan.tasks[0].status, 'done');
  assert.deepEqual(plan.tasks[0].logs, ['Fetched 12 abstracts']);

  // Complete collab plan -> settles remaining idle t2
  projector.consume(makeUiEvent('collab.completed', {
    status: 'done',
    summary: '全部协同任务已完成',
  }, { seq: 5 }));
  const settledPlan = projector.getCollabPlan('run-collab-1');
  assert.equal(settledPlan.status, 'done');
  assert.equal(settledPlan.completedCount, 2);

  // History restore with collab_runs hydrates cleanly without re-execution
  const coldProjector = createActivityProjector({ sessionId: 'sess-hist' });
  coldProjector.restore({
    session_id: 'sess-hist',
    collab_runs: {
      'run-hist-1': {
        run_id: 'run-hist-1',
        session_id: 'sess-hist',
        title: '历史协同任务',
        status: 'running',
        tasks: [
          { task_id: 'ht-1', attempt_id: 'ha-1', seat_id: 'sec', agent_name: '安全审查', model: 'deepseek-chat', status: 'running' },
        ],
      },
    },
    data: [],
  }, null, { sessionId: 'sess-hist' });
  const restored = coldProjector.getCollabPlan('run-hist-1');
  assert.equal(restored.tasks.length, 1);
  assert.equal(restored.tasks[0].status, 'running');
  assert.equal(restored.tasks[0].seat_id, 'sec');
});

test('WP-2B 4: workers.js and tasks.js expose canonical aliases and fail-closed resolveWanziStateFromTaskStatus', () => {
  assert.equal(resolveWanziStateFromTaskStatus('idle'), 'idle');
  assert.equal(resolveWanziStateFromTaskStatus('thinking'), 'thinking');
  assert.equal(resolveWanziStateFromTaskStatus('running'), 'running');
  assert.equal(resolveWanziStateFromTaskStatus('done'), 'done');
  assert.equal(resolveWanziStateFromTaskStatus('blocked'), 'blocked');
  assert.equal(resolveWanziStateFromTaskStatus('wait_auth'), 'wait_auth');
  assert.equal(resolveWanziStateFromTaskStatus('sleeping'), 'sleeping');
  assert.equal(resolveWanziStateFromTaskStatus('cancelled'), 'sleeping');

  // Fail-closed rule: UNKNOWN, RECONCILING, and TERMINAL with quiet=false NEVER map to idle or done!
  for (const state of ['UNKNOWN', 'RECONCILING', 'NATIVE_UNKNOWN']) {
    const resolved = resolveWanziStateFromTaskStatus(state);
    assert.notEqual(resolved, 'idle');
    assert.notEqual(resolved, 'done');
    assert.equal(resolved, 'blocked');
  }
  const awaitingQuiet = resolveWanziStateFromTaskStatus({ state: 'TERMINAL', quiet: false });
  assert.notEqual(awaitingQuiet, 'idle');
  assert.notEqual(awaitingQuiet, 'done');
  assert.equal(awaitingQuiet, 'running');

  const snapshot = {
    revision: 3,
    tasks: [
      {
        spec: { task_id: 'tk-1', goal: '核对合同条款', dependencies: [] },
        current_attempt_id: 'att-1',
        parent_task_id: 'tk-root',
        state: 'RUNNING',
        seat_id: 'law',
        agent_name: '法务审查',
      },
    ],
    attempts: [
      { attempt_id: 'att-1', task_id: 'tk-1', generation: 1, state: 'RUNNING', runner_ref: 'law', model: 'deepseek-chat' },
    ],
    workers: [
      {
        attempt_id: 'att-1',
        task_id: 'tk-1',
        state: 'RUNNING',
        quiet: false,
        observed_at: 1764592100,
        input: {},
        claims: [],
        output_refs: [],
      },
    ],
    events: [],
  };

  const workers = projectWorkers(snapshot);
  assert.equal(workers[0].task_id, 'tk-1');
  assert.equal(workers[0].attempt_id, 'att-1');
  assert.equal(workers[0].seat_id, 'law');
  assert.equal(workers[0].wanziState, 'running');

  const tasks = projectTasks(snapshot);
  assert.equal(tasks[0].task_id, 'tk-1');
  assert.equal(tasks[0].attempt_id, 'att-1');
  assert.equal(tasks[0].seat_id, 'law');
  assert.equal(tasks[0].model, 'deepseek-chat');
  assert.equal(tasks[0].wanziState, 'running');
});

test('WP-2B 5: multi-agent-card renders Wanzi avatars, 6 status pills, XSS escaping, controls, and beam transitions', async () => {
  const cardSource = await readFile(path.join(FRONTEND_DIR, 'web/shared/chat/multi-agent-card.js'), 'utf8');
  assert.equal(/\bnode:/.test(cardSource), false, 'multi-agent-card.js must contain zero Node built-ins');

  const cssSource = await readFile(path.join(FRONTEND_DIR, 'web/styles/multi-agent-card.css'), 'utf8');
  assert.match(cssSource, /:root\[data-theme="dark"\]/);
  assert.match(cssSource, /#0d1016/i);
  assert.match(cssSource, /@media\s*\(max-width:\s*480px\)/);

  const projected = projectCollabTurn({
    run_id: 'run-card-1',
    summary: '优先完成文献检索 <script>alert(1)</script>',
    tasks: [
      { task_id: 't-done', attempt_id: 'a1', title: '<b>检索</b>', agent_name: '文献席', model: 'deepseek-chat', status: 'done', avatar_spec: { palette: 'mint' } },
      { task_id: 't-run', attempt_id: 'a2', title: '核对数据', agent_name: '财务席', model: null, status: 'running', logs: ['step 1 <img onerror=alert(1)>'] },
      { task_id: 't-idle', title: '排版报告', agent_name: '报告席', status: 'idle' },
      { task_id: 't-blk', title: '风控复核', agent_name: '风控席', status: 'blocked' },
      { task_id: 't-auth', title: '登录知网', agent_name: '浏览器席', status: 'wait_auth' },
      { task_id: 't-stop', title: '归档附件', agent_name: '归档席', status: 'cancelled' },
    ],
  });

  assert.equal(projected.completedCount, 1);
  assert.equal(projected.totalCount, 6);
  assert.equal(projected.headerLabel, '秘秘 · 正在协调任务');

  const html = renderMultiAgentCardHTML(projected, { expandedTaskIds: ['t-run'] });
  assert.equal(html.includes('<script>alert(1)</script>'), false);
  assert.equal(html.includes('&lt;script&gt;alert(1)&lt;/script&gt;'), true);
  assert.equal(html.includes('<b>检索</b>'), false);
  assert.equal(html.includes('&lt;b&gt;检索&lt;/b&gt;'), true);
  assert.equal(html.includes('<img onerror=alert(1)>'), false);

  // Verify Wanzi avatar + status pills + footer Workshop jump
  assert.match(html, /class="mac-avatar"><span class="wanzi-avatar/);
  assert.match(html, /财务席 · —/);
  assert.match(html, /已完成/);
  assert.match(html, /运行中/);
  assert.match(html, /等待依赖/);
  assert.match(html, /遇到阻塞/);
  assert.match(html, /等待授权/);
  assert.match(html, /已停止/);
  assert.match(html, /6 项任务 · 1 项已完成/);
  assert.match(html, /data-mac-open-workshop="true"[^>]*data-act="view"[^>]*data-id="g1"/);

  // Mount & test interactive drawer, steer/stop/resume, Workshop click, and beam transitions
  resetCollabBeamHistory();
  const container = createFakeContainer();
  const httpCalls = [];
  const actions = [];
  const protoClicks = [];
  const beamTelemetry = [];

  const mounted = mountMultiAgentCard(container, {
    initialData: {
      run_id: 'run-int-1',
      summary: '协同启动',
      tasks: [
        { task_id: 'tk-a', attempt_id: 'att-a1', title: '任务A', agent_name: '研究席', model: 'deepseek-chat', status: 'idle' },
      ],
    },
    http: async (url, req) => { httpCalls.push({ url, req }); return { ok: true }; },
    proto: { click: el => protoClicks.push(el.getAttribute('data-id')) },
    onAction: act => actions.push(act),
    onBeamEmit: tel => beamTelemetry.push(tel),
  });

  // Expand drawer
  await container.clickAttr('data-mac-expand', 'tk-a');
  assert.deepEqual(mounted.getExpandedTaskIds(), ['tk-a']);
  assert.equal(container.querySelector('[data-mac-drawer="tk-a"]').hasAttribute('hidden'), false);

  // Steer, Stop, Resume, Workshop
  container.setInput('data-mac-steer-input', 'tk-a', '请补充2025年数据');
  await container.clickAttr('data-mac-steer', 'tk-a');
  await container.clickAttr('data-mac-stop', 'tk-a');
  await container.clickAttr('data-mac-resume', 'tk-a');
  await container.clickAttr('data-mac-open-workshop', 'true');

  assert.equal(httpCalls.length, 3);
  assert.equal(httpCalls[0].url, '/api/features/workshop_hold_stop/append_context');
  assert.equal(httpCalls[0].req.body.context, '请补充2025年数据');
  assert.equal(httpCalls[1].url, '/api/features/workshop_hold_stop/stop');
  assert.equal(httpCalls[2].url, '/api/features/workshop_hold_stop/resume');
  assert.deepEqual(protoClicks, ['g1']);
  assert.equal(actions.map(a => a.type).join(','), 'steer,stop,resume,open_workshop');

  // Beam transitions: idle -> running (dispatch), running -> done (recycle), coldLoad=true suppressed
  mounted.update({
    run_id: 'run-int-1',
    tasks: [{ task_id: 'tk-a', attempt_id: 'att-a1', title: '任务A', agent_name: '研究席', status: 'running' }],
  });
  mounted.update({
    run_id: 'run-int-1',
    tasks: [{ task_id: 'tk-a', attempt_id: 'att-a1', title: '任务A', agent_name: '研究席', status: 'done' }],
  });
  mounted.update({
    run_id: 'run-int-1',
    tasks: [{ task_id: 'tk-b', attempt_id: 'att-b1', title: '任务B', agent_name: '报告席', status: 'running' }],
  }, { coldLoad: true });

  assert.equal(beamTelemetry.length, 2);
  assert.equal(beamTelemetry[0].direction, 'dispatch');
  assert.equal(beamTelemetry[1].direction, 'recycle');

  const directBeam = triggerCollabBeamTransition(
    { task_id: 'tk-c', attempt_id: 'att-c1', run_id: 'run-int-2', status: 'running', prevStatus: 'idle' },
    { onEmit: tel => beamTelemetry.push(tel) },
  );
  assert.equal(directBeam.triggered, true);
  assert.equal(directBeam.direction, 'dispatch');
  assert.equal(beamTelemetry.length, 3);

  mounted.destroy();
  assert.equal(CANONICAL_STATUS_META.done.label, '已完成');
});
