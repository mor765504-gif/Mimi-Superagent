/**
 * VNext18 Multi-Agent Collaboration Card (WP-2B).
 * Zero Node built-ins; safe for browser, Node, and Bun ES module runtimes.
 */

import { renderWanziAvatarHTML, resolveWanziExpression, syncWanziActivityTransitions } from '../avatar/wanzi.js';
import { resolveWanziStateFromTaskStatus } from '../workshop/workers.js';
import { triggerCollabBeamTransition } from '../workshop/beam.js';

export const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, ch =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));

export const CANONICAL_STATUS_META = Object.freeze({
  idle: Object.freeze({ label: '等待依赖', tone: 'queue' }),
  thinking: Object.freeze({ label: '运行中', tone: 'run' }),
  running: Object.freeze({ label: '运行中', tone: 'run' }),
  done: Object.freeze({ label: '已完成', tone: 'ok' }),
  blocked: Object.freeze({ label: '遇到阻塞', tone: 'bad' }),
  wait_auth: Object.freeze({ label: '等待授权', tone: 'wait' }),
  sleeping: Object.freeze({ label: '等待依赖', tone: 'rest' }),
  cancelled: Object.freeze({ label: '已停止', tone: 'rest' }),
});

const HEADER_STATUS_LABELS = Object.freeze({
  running: '正在协调任务',
  done: '已完成协同',
  blocked: '部分阻塞',
  cancelled: '已停止协同',
});

function normalizeStatusToken(rawStatus, fallback = 'idle') {
  if (typeof rawStatus !== 'string' || !rawStatus.trim()) return fallback;
  const token = rawStatus.trim().toLowerCase();
  if (Object.prototype.hasOwnProperty.call(CANONICAL_STATUS_META, token)) return token;
  if (['completed', 'ok', 'success', 'succeeded', 'satisfied', 'native_satisfied', 'accepted', 'exited'].includes(token)) {
    return 'done';
  }
  if (['failed', 'failed_acceptance', 'native_failed', 'error', 'errored', 'unknown', 'native_unknown', 'reconciling'].includes(token)) {
    return 'blocked';
  }
  if (['waiting_user', 'waiting_auth', 'auth_required', 'waiting_takeover', 'needs_authorization'].includes(token)) {
    return 'wait_auth';
  }
  if (['canceled', 'stopped', 'stopping', 'cancel_requested', 'native_cancelled'].includes(token)) {
    return 'cancelled';
  }
  if (['planned', 'ready', 'reserved', 'queued'].includes(token)) {
    return 'idle';
  }
  if (['bound', 'starting'].includes(token)) {
    return 'thinking';
  }
  if (['awaiting_quiet', 'native_awaiting_quiet', 'native_open', 'in_progress', 'active'].includes(token)) {
    return 'running';
  }
  return fallback;
}

function wanziStateForCanonical(canonicalStatus, taskObj) {
  if (canonicalStatus === 'cancelled' || canonicalStatus === 'sleeping') return 'sleeping';
  if (Object.prototype.hasOwnProperty.call(CANONICAL_STATUS_META, canonicalStatus)) {
    return canonicalStatus;
  }
  return resolveWanziStateFromTaskStatus(taskObj);
}

function normalizeCollabTask(rawTask, defaultRunId = '') {
  if (!rawTask || typeof rawTask !== 'object') return null;
  const taskId = String(rawTask.task_id || rawTask.id || rawTask.activity_id || '').trim();
  if (!taskId) return null;

  const rawStatusToken = rawTask.collab_status || rawTask.status || rawTask.state;
  const status = normalizeStatusToken(
    typeof rawStatusToken === 'string' ? rawStatusToken : '',
    resolveWanziStateFromTaskStatus(rawTask),
  );
  const wanziState = wanziStateForCanonical(status, rawTask);

  const attemptId = rawTask.attempt_id ? String(rawTask.attempt_id).trim() : null;
  const runId = String(rawTask.run_id || defaultRunId || '').trim();
  const parentTaskId = rawTask.parent_task_id ? String(rawTask.parent_task_id).trim() : null;
  const agentId = rawTask.agent_id ? String(rawTask.agent_id).trim() : null;
  const seatId = String(rawTask.seat_id || rawTask.seat || rawTask.executor || '').trim() || null;
  const agentName = String(
    rawTask.agent_name || rawTask.seat_name || rawTask.name || seatId || agentId || 'Worker',
  ).trim();
  const model = rawTask.model ? String(rawTask.model).trim() : (rawTask.execution_binding?.model ? String(rawTask.execution_binding.model).trim() : null);
  const title = String(rawTask.title || rawTask.goal || agentName || taskId).trim();
  const summary = typeof rawTask.summary === 'string' && rawTask.summary.trim() ? rawTask.summary.trim() : null;
  const detail = typeof rawTask.detail === 'string' && rawTask.detail.trim()
    ? rawTask.detail.trim()
    : (typeof rawTask.error === 'string' && rawTask.error.trim() ? rawTask.error.trim() : null);
  const progress = typeof rawTask.progress === 'string' && rawTask.progress.trim() ? rawTask.progress.trim() : null;

  let logs = [];
  if (Array.isArray(rawTask.logs)) {
    logs = rawTask.logs.map(line => String(line ?? '').trim()).filter(Boolean);
  } else if (typeof rawTask.logs === 'string' && rawTask.logs.trim()) {
    logs = [rawTask.logs.trim()];
  } else if (typeof rawTask.output === 'string' && rawTask.output.trim()) {
    logs = [rawTask.output.trim()];
  } else if (summary) {
    logs = [summary];
  }

  const avatarSpec = rawTask.avatar_spec && typeof rawTask.avatar_spec === 'object' && !Array.isArray(rawTask.avatar_spec)
    ? { ...rawTask.avatar_spec }
    : (seatId || agentId || taskId);

  return {
    task_id: taskId,
    attempt_id: attemptId,
    run_id: runId,
    parent_task_id: parentTaskId,
    agent_id: agentId,
    seat_id: seatId,
    agent_name: agentName,
    model,
    status,
    wanziState,
    title,
    summary,
    detail,
    progress,
    logs,
    avatar_spec: avatarSpec,
    updated_at: rawTask.updated_at ?? null,
  };
}

/**
 * Project either an ActivityProjector collab plan, a persisted `collab_runs[runId]` record,
 * or an array of ActivityItems into a normalized Multi-Agent Card view-model.
 */
export function projectCollabTurn(projectedRunOrHistoryCollab) {
  if (!projectedRunOrHistoryCollab) {
    return {
      run_id: '',
      coordinator: '秘秘',
      headerLabel: `秘秘 · ${HEADER_STATUS_LABELS.running}`,
      status: 'running',
      title: '协同执行',
      summary: '',
      tasks: [],
      completedCount: 0,
      totalCount: 0,
      updatedAt: null,
    };
  }

  const isArray = Array.isArray(projectedRunOrHistoryCollab);
  const src = isArray ? { tasks: projectedRunOrHistoryCollab } : projectedRunOrHistoryCollab;
  const runId = String(src.run_id || '').trim();
  const rawList = Array.isArray(src.tasks)
    ? src.tasks
    : (Array.isArray(src.activities) ? src.activities.filter(a => a && a.type === 'external_agent') : []);

  const deduped = new Map();
  for (const item of rawList) {
    const normalized = normalizeCollabTask(item, runId);
    if (!normalized) continue;
    deduped.set(normalized.task_id, normalized);
  }
  const tasks = [...deduped.values()];

  const totalCount = tasks.length > 0
    ? tasks.length
    : (Number.isInteger(src.totalCount) ? src.totalCount : (Number.isInteger(src.total_count) ? src.total_count : 0));
  const completedCount = tasks.length > 0
    ? tasks.filter(t => t.status === 'done').length
    : (Number.isInteger(src.completedCount) ? src.completedCount : (Number.isInteger(src.completed_count) ? src.completed_count : 0));

  const hasRunning = tasks.some(t => t.status === 'running' || t.status === 'thinking');
  const hasBlocked = tasks.some(t => t.status === 'blocked' || t.status === 'wait_auth');
  const allCancelled = tasks.length > 0 && tasks.every(t => t.status === 'cancelled');

  let headerStatus = 'running';
  if (totalCount > 0 && completedCount === totalCount) {
    headerStatus = 'done';
  } else if (hasBlocked && !hasRunning) {
    headerStatus = 'blocked';
  } else if (allCancelled) {
    headerStatus = 'cancelled';
  } else if (typeof src.status === 'string') {
    const explicit = normalizeStatusToken(src.status, 'running');
    if (explicit === 'done' && (tasks.length === 0 || completedCount === totalCount)) headerStatus = 'done';
    else if (explicit === 'blocked' && !hasRunning) headerStatus = 'blocked';
    else if (explicit === 'cancelled' && !hasRunning) headerStatus = 'cancelled';
  }

  const headerStatusText = HEADER_STATUS_LABELS[headerStatus] || HEADER_STATUS_LABELS.running;
  const summary = typeof src.summary === 'string' && src.summary.trim()
    ? src.summary.trim()
    : (typeof src.strategy === 'string' && src.strategy.trim() ? src.strategy.trim() : '');

  return {
    run_id: runId || (tasks[0]?.run_id || ''),
    coordinator: '秘秘',
    headerLabel: `秘秘 · ${headerStatusText}`,
    status: headerStatus,
    title: typeof src.title === 'string' && src.title.trim() ? src.title.trim() : '协同执行计划',
    summary,
    tasks,
    completedCount,
    totalCount,
    updatedAt: src.updatedAt ?? src.updated_at ?? null,
  };
}

function resolveStatusPill(status) {
  return CANONICAL_STATUS_META[status] || CANONICAL_STATUS_META.idle;
}

export function renderMultiAgentCardHTML(cardData, { assetBase = '/web/assets/wanzi', expandedTaskIds = [] } = {}) {
  const card = cardData && typeof cardData === 'object' && Array.isArray(cardData.tasks)
    ? cardData
    : projectCollabTurn(cardData);
  const expandedSet = expandedTaskIds instanceof Set ? expandedTaskIds : new Set(expandedTaskIds || []);
  const esc = escapeHTML;

  const headerTone = card.status === 'done' ? 'ok' : (card.status === 'blocked' ? 'bad' : (card.status === 'cancelled' ? 'rest' : 'run'));
  const summaryHTML = card.summary ? `<p class="mac-summary">${esc(card.summary)}</p>` : '';

  const rowsHTML = card.tasks.map(task => {
    const isExpanded = expandedSet.has(task.task_id);
    const pill = resolveStatusPill(task.status);
    const expr = resolveWanziExpression(task.wanziState, task.avatar_spec);
    const avatarHTML = renderWanziAvatarHTML(expr, {
      size: 32,
      assetBase,
      label: `${task.agent_name} (${task.status})`,
      avatarId: `mac-task:${task.task_id}`,
    });
    const logsText = task.logs.length ? task.logs.join('\n') : (task.detail || '暂无实时输出');
    const detailLine = [task.progress, task.detail].filter(Boolean).join(' · ');

    return (
      `<div class="mac-row mac-row-${esc(pill.tone)}" data-mac-task-id="${esc(task.task_id)}" data-mac-attempt-id="${esc(task.attempt_id || '')}" data-mac-status="${esc(task.status)}">` +
        `<button type="button" class="mac-row-head" data-mac-expand="${esc(task.task_id)}" aria-expanded="${isExpanded ? 'true' : 'false'}">` +
          `<span class="mac-avatar">${avatarHTML}</span>` +
          `<span class="mac-row-main">` +
            `<b class="mac-task-title">${esc(task.title)}</b>` +
            `<span class="mac-task-sub">${esc(task.agent_name)} · ${esc(task.model || '—')}</span>` +
          `</span>` +
          `<span class="mac-pill mac-pill-${esc(pill.tone)}" data-mac-status-pill="${esc(task.status)}">${esc(pill.label)}</span>` +
        `</button>` +
        `<div class="mac-drawer" data-mac-drawer="${esc(task.task_id)}"${isExpanded ? '' : ' hidden'}>` +
          (detailLine ? `<div class="mac-drawer-meta">${esc(detailLine)}</div>` : '') +
          `<pre class="mac-logs" data-mac-logs="${esc(task.task_id)}">${esc(logsText)}</pre>` +
          `<div class="mac-controls">` +
            `<input type="text" class="mac-steer-input" data-mac-steer-input="${esc(task.task_id)}" placeholder="运行中引导…" aria-label="${esc(`引导 ${task.title}`)}" />` +
            `<button type="button" class="mac-btn mac-btn-steer" data-mac-steer="${esc(task.task_id)}" data-task-id="${esc(task.task_id)}" data-attempt-id="${esc(task.attempt_id || '')}">引导</button>` +
            `<button type="button" class="mac-btn mac-btn-stop" data-mac-stop="${esc(task.task_id)}" data-task-id="${esc(task.task_id)}" data-attempt-id="${esc(task.attempt_id || '')}">停止</button>` +
            `<button type="button" class="mac-btn mac-btn-resume" data-mac-resume="${esc(task.task_id)}" data-task-id="${esc(task.task_id)}" data-attempt-id="${esc(task.attempt_id || '')}">恢复</button>` +
          `</div>` +
        `</div>` +
      `</div>`
    );
  }).join('');

  return (
    `<section class="mac-card mac-status-${esc(headerTone)}" data-mac-card="true" data-mac-run-id="${esc(card.run_id)}">` +
      `<header class="mac-header" data-mac-coordinator="true">` +
        `<div class="mac-header-top">` +
          `<span class="mac-t0-badge" aria-hidden="true">T0</span>` +
          `<strong class="mac-header-title">${esc(card.headerLabel)}</strong>` +
          `<span class="mac-header-count">${card.completedCount}/${card.totalCount}</span>` +
        `</div>` +
        summaryHTML +
      `</header>` +
      `<div class="mac-list" role="list">${rowsHTML}</div>` +
      `<footer class="mac-footer">` +
        `<span class="mac-footer-count">${card.totalCount} 项任务 · ${card.completedCount} 项已完成</span>` +
        `<button type="button" class="mac-workshop-btn" data-mac-open-workshop="true" data-act="view" data-id="c0">工坊详情</button>` +
      `</footer>` +
    `</section>`
  );
}

function findAttrTarget(startEl, attrName, boundaryEl) {
  let cur = startEl;
  while (cur && cur !== boundaryEl) {
    if (typeof cur.getAttribute === 'function' && cur.getAttribute(attrName) != null) {
      return cur;
    }
    cur = cur.parentElement || cur.parentNode || null;
  }
  return null;
}

function findDescendantByAttr(rootEl, attrName, expectedValue) {
  if (!rootEl) return null;
  if (typeof rootEl.querySelectorAll === 'function') {
    const matches = rootEl.querySelectorAll(`[${attrName}]`);
    for (const el of matches) {
      if (el?.getAttribute?.(attrName) === expectedValue) return el;
    }
  }
  return null;
}

export function mountMultiAgentCard(container, opts = {}) {
  if (!container) return null;
  const {
    http = null,
    proto = null,
    onAction = null,
    initialData = null,
    assetBase = '/web/assets/wanzi',
    steerEndpoint = '/api/features/workshop_hold_stop/append_context',
    stopEndpoint = '/api/features/workshop_hold_stop/stop',
    resumeEndpoint = '/api/features/workshop_hold_stop/resume',
    triggerBeam = true,
  } = opts;

  let currentCard = projectCollabTurn(initialData);
  const expandedTaskIds = new Set();
  const prevStatuses = new Map(currentCard.tasks.map(t => [t.task_id, t.status]));
  const steerDrafts = new Map();
  let destroyed = false;

  const paint = () => {
    if (destroyed) return;
    container.innerHTML = renderMultiAgentCardHTML(currentCard, { assetBase, expandedTaskIds });
    for (const [taskId, draft] of steerDrafts.entries()) {
      const inputEl = findDescendantByAttr(container, 'data-mac-steer-input', taskId);
      if (inputEl && draft) inputEl.value = draft;
    }
  };

  const dispatchAction = async (type, payload) => {
    if (typeof onAction === 'function') {
      await onAction({ type, ...payload });
    }
    if (typeof http === 'function') {
      if (type === 'steer') {
        await http(steerEndpoint, { method: 'POST', body: payload });
      } else if (type === 'stop') {
        await http(stopEndpoint, { method: 'POST', body: payload });
      } else if (type === 'resume') {
        await http(resumeEndpoint, { method: 'POST', body: payload });
      }
    }
  };

  const onClick = async (event) => {
    if (destroyed) return;
    const target = event?.target;
    if (!target) return;

    const expandEl = findAttrTarget(target, 'data-mac-expand', container);
    if (expandEl) {
      const taskId = expandEl.getAttribute('data-mac-expand');
      if (expandedTaskIds.has(taskId)) expandedTaskIds.delete(taskId);
      else expandedTaskIds.add(taskId);
      paint();
      return;
    }

    const steerBtn = findAttrTarget(target, 'data-mac-steer', container);
    if (steerBtn) {
      const taskId = steerBtn.getAttribute('data-mac-steer');
      const attemptId = steerBtn.getAttribute('data-attempt-id') || null;
      const inputEl = findDescendantByAttr(container, 'data-mac-steer-input', taskId);
      const context = String(inputEl?.value ?? steerDrafts.get(taskId) ?? '').trim();
      if (!context) return;
      steerDrafts.delete(taskId);
      if (inputEl) inputEl.value = '';
      await dispatchAction('steer', {
        task_id: taskId,
        attempt_id: attemptId,
        run_id: currentCard.run_id,
        context,
      });
      return;
    }

    const stopBtn = findAttrTarget(target, 'data-mac-stop', container);
    if (stopBtn) {
      const taskId = stopBtn.getAttribute('data-mac-stop');
      const attemptId = stopBtn.getAttribute('data-attempt-id') || null;
      await dispatchAction('stop', {
        task_id: taskId,
        attempt_id: attemptId,
        run_id: currentCard.run_id,
      });
      return;
    }

    const resumeBtn = findAttrTarget(target, 'data-mac-resume', container);
    if (resumeBtn) {
      const taskId = resumeBtn.getAttribute('data-mac-resume');
      const attemptId = resumeBtn.getAttribute('data-attempt-id') || null;
      await dispatchAction('resume', {
        task_id: taskId,
        attempt_id: attemptId,
        run_id: currentCard.run_id,
      });
      return;
    }

    const workshopBtn = findAttrTarget(target, 'data-mac-open-workshop', container);
    if (workshopBtn) {
      if (typeof proto?.click === 'function') {
        proto.click(workshopBtn);
      } else if (typeof proto?.set === 'function') {
        proto.set('view', 'c0');
      }
      if (typeof onAction === 'function') {
        await onAction({ type: 'open_workshop', target: 'c0', run_id: currentCard.run_id });
      }
    }
  };

  const onInput = (event) => {
    const target = event?.target;
    const taskId = target?.getAttribute?.('data-mac-steer-input');
    if (taskId) {
      steerDrafts.set(taskId, String(target.value ?? ''));
    }
  };

  container.addEventListener?.('click', onClick);
  container.addEventListener?.('input', onInput);
  paint();
  syncWanziActivityTransitions(container);

  return {
    getCardData() {
      return currentCard;
    },
    getExpandedTaskIds() {
      return [...expandedTaskIds];
    },
    update(nextData, updateOpts = {}) {
      if (destroyed) return null;
      const nextCard = projectCollabTurn(nextData);
      const transitions = [];
      for (const task of nextCard.tasks) {
        const prevStatus = prevStatuses.get(task.task_id) ?? null;
        if (prevStatus !== task.status && (task.status === 'running' || task.status === 'done')) {
          transitions.push({ task, prevStatus });
        }
      }
      currentCard = nextCard;
      paint();
      syncWanziActivityTransitions(container);

      const beamResults = [];
      if (triggerBeam && updateOpts.coldLoad !== true && updateOpts.triggerBeam !== false) {
        for (const { task, prevStatus } of transitions) {
          const res = triggerCollabBeamTransition(
            {
              task_id: task.task_id,
              attempt_id: task.attempt_id,
              run_id: nextCard.run_id,
              status: task.status,
              prevStatus,
            },
            {
              container,
              onEmit: updateOpts.onBeamEmit || opts.onBeamEmit,
              coldLoad: updateOpts.coldLoad === true,
              signal: updateOpts.signal,
            },
          );
          if (res?.triggered) beamResults.push(res);
        }
      }

      prevStatuses.clear();
      for (const task of nextCard.tasks) {
        prevStatuses.set(task.task_id, task.status);
      }
      return { card: currentCard, beamResults };
    },
    destroy() {
      destroyed = true;
      container.removeEventListener?.('click', onClick);
      container.removeEventListener?.('input', onInput);
      steerDrafts.clear();
      expandedTaskIds.clear();
      prevStatuses.clear();
    },
  };
}
