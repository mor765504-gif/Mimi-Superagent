// SEAM-UI (V15-UI03): Live Activity Display Panel & UI01/UI02 Wiring Seam.
// Mounts canonical `ActivityItem` groups inside assistant messages and pending
// active runs while preserving `threadScroll`, `[data-chat-tool-activity]`,
// and zero-leak instance disposal across session/view transitions.

const panelRegistry = new WeakMap();

const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[c]));

const STATUS_LABELS = Object.freeze({
  running: ['运行中', 'Running'],
  completed: ['已完成', 'Completed'],
  failed: ['失败', 'Failed'],
  waiting_user: ['等待你操作', 'Waiting for you'],
  cancelled: ['已取消', 'Cancelled'],
  unknown: ['结果未知', 'Outcome unknown'],
});

const TYPE_LABELS = Object.freeze({
  reasoning: ['思考', 'Reasoning'],
  memory: ['记忆', 'Memory'],
  search: ['搜索', 'Search'],
  source_read: ['读取来源', 'Reading source'],
  mcp: ['MCP', 'MCP'],
  skill: ['技能', 'Skill'],
  tool: ['工具', 'Tool'],
  external_agent: ['外部协作', 'External agent'],
  auth_wait: ['授权等待', 'Authorization'],
  browser_handoff: ['浏览器接管', 'Browser handoff'],
  task_recovery: ['任务恢复', 'Task recovery'],
  generic: ['状态', 'Status'],
});

function isEnglishLocale(locale = '') {
  return String(locale || '').toLowerCase().startsWith('en');
}

function formatObservedDuration(startedAt, finishedAt, durationMs) {
  const toMs = v => {
    if (typeof v === 'number' && Number.isFinite(v)) return v > 1e11 ? v : (v > 1e9 ? v * 1000 : NaN);
    if (typeof v === 'string' && v.trim()) {
      const asNum = Number(v);
      if (Number.isFinite(asNum)) return asNum > 1e11 ? asNum : (asNum > 1e9 ? asNum * 1000 : NaN);
      const parsed = Date.parse(v);
      return Number.isFinite(parsed) ? parsed : NaN;
    }
    return NaN;
  };
  const start = toMs(startedAt);
  const end = toMs(finishedAt);
  let ms = NaN;
  if (Number.isFinite(start) && Number.isFinite(end) && end >= start) {
    ms = end - start;
  } else if (typeof durationMs === 'number' && Number.isFinite(durationMs) && durationMs >= 0) {
    ms = durationMs;
  }
  if (!Number.isFinite(ms)) return '';
  const seconds = ms / 1000;
  return seconds < 10 ? `${seconds.toFixed(1)}s` : `${Math.round(seconds)}s`;
}

function createIconNode(doc, resolveIcon, identity, options) {
  if (typeof resolveIcon !== 'function' || !doc?.createElement) return null;
  try {
    const resolved = resolveIcon(identity, options);
    if (!resolved || typeof resolved !== 'object') return null;
    if (typeof resolved.src === 'string' && resolved.src && !/^javascript:/i.test(resolved.src)) {
      const img = doc.createElement('img');
      img.className = 'mimi-activity-icon';
      img.setAttribute('src', resolved.src);
      img.setAttribute('alt', resolved.alt || '');
      img.setAttribute('aria-hidden', 'true');
      return img;
    }
  } catch {
    return null;
  }
  return null;
}

/**
 * Zero-dependency semantic DOM fallback implementing SEAM-UI's
 * `renderActivityGroup(activities, container, options)` contract prior to I0 wiring.
 */
export function renderFallbackActivityGroup(initialActivities, container, options = {}) {
  const doc = container?.ownerDocument || globalThis.document;
  const en = () => isEnglishLocale(options.locale || doc?.documentElement?.lang || 'zh-CN');
  let destroyed = false;
  let currentActivities = [];

  const root = doc.createElement('section');
  root.className = 'mimi-activity-group';
  root.dataset.activityGroup = '';
  root.setAttribute('role', 'status');
  root.setAttribute('aria-live', 'polite');
  container.append(root);

  const rowMap = new Map(); // activity_id -> { el, signature, openSummary, openSources }

  function renderItemContent(el, item) {
    const langIdx = en() ? 1 : 0;
    const statusText = (STATUS_LABELS[item.status] || [item.status, item.status])[langIdx];
    const typeText = (TYPE_LABELS[item.type] || TYPE_LABELS.generic)[langIdx];

    const prevSummaryOpen = el.querySelector?.('[data-activity-summary-details]')?.open || false;
    const prevSourcesOpen = el.querySelector?.('[data-activity-sources]')?.open || false;

    if (typeof el.replaceChildren === 'function') el.replaceChildren();
    else el.innerHTML = '';

    el.className = `mimi-activity-item is-${item.status}`;
    el.dataset.activityId = item.activity_id;
    el.dataset.activityType = item.type;
    el.dataset.activityStatus = item.status;

    const head = doc.createElement('div');
    head.className = 'mimi-activity-head';

    // Spinner is rendered ONLY when status === 'running'. Settled items NEVER retain a spinner.
    if (item.status === 'running') {
      const spinner = doc.createElement('span');
      spinner.className = 'mimi-activity-spinner';
      spinner.dataset.activitySpinner = '';
      spinner.setAttribute('aria-hidden', 'true');
      head.append(spinner);
    } else {
      const dot = doc.createElement('span');
      dot.className = 'mimi-activity-dot';
      dot.dataset.activityIndicator = item.status;
      dot.setAttribute('aria-hidden', 'true');
      head.append(dot);
    }

    const iconNode = createIconNode(
      doc,
      options.resolveIcon,
      {
        id: item.provider || item.agent_id || item.tool_name || item.type,
        name: item.title,
        kind: item.type,
        domain: item.sources?.[0]?.domain,
      },
      { size: 16, theme: options.theme || 'light', allowRemote: false },
    );
    if (iconNode) head.append(iconNode);

    const kindBadge = doc.createElement('span');
    kindBadge.className = 'mimi-activity-kind';
    kindBadge.textContent = typeText;
    head.append(kindBadge);

    const title = doc.createElement('strong');
    title.className = 'mimi-activity-title';
    title.dataset.activityTitle = '';
    title.textContent = item.title;
    head.append(title);

    if (item.provider) {
      const prov = doc.createElement('span');
      prov.className = 'mimi-activity-meta';
      prov.dataset.activityProvider = item.provider;
      prov.textContent = item.provider;
      head.append(prov);
    }

    if (item.agent_id && item.agent_id !== item.provider) {
      const agent = doc.createElement('span');
      agent.className = 'mimi-activity-meta';
      agent.dataset.activityAgent = item.agent_id;
      agent.textContent = item.agent_id;
      head.append(agent);
    }

    const duration = formatObservedDuration(item.started_at, item.finished_at, item.duration_ms);
    if (duration) {
      const dur = doc.createElement('time');
      dur.className = 'mimi-activity-duration';
      dur.dataset.activityDuration = duration;
      dur.textContent = duration;
      head.append(dur);
    }

    const badge = doc.createElement('span');
    badge.className = 'mimi-activity-badge';
    badge.dataset.activityBadge = item.status;
    badge.textContent = statusText;
    head.append(badge);

    el.append(head);

    if (item.summary) {
      if (item.type === 'reasoning') {
        const details = doc.createElement('details');
        details.className = 'mimi-activity-reasoning';
        details.dataset.activitySummaryDetails = '';
        details.open = prevSummaryOpen || item.status === 'running';
        const sumEl = doc.createElement('summary');
        sumEl.textContent = en() ? 'View reasoning summary' : '展开思考摘要';
        const body = doc.createElement('p');
        body.dataset.activitySummary = '';
        body.textContent = item.summary;
        details.append(sumEl, body);
        el.append(details);
      } else {
        const summary = doc.createElement('p');
        summary.className = 'mimi-activity-summary';
        summary.dataset.activitySummary = '';
        summary.textContent = item.summary;
        el.append(summary);
      }
    }

    if (Array.isArray(item.sources) && item.sources.length > 0) {
      const pills = doc.createElement('div');
      pills.className = 'mimi-activity-source-pills';
      const uniqueDomains = [...new Set(item.sources.map(s => s.domain).filter(Boolean))];
      for (const domain of uniqueDomains) {
        const pill = doc.createElement('span');
        pill.className = 'mimi-source-pill';
        pill.dataset.sourceDomain = domain;
        pill.textContent = domain;
        pills.append(pill);
      }
      el.append(pills);

      const details = doc.createElement('details');
      details.className = 'mimi-activity-sources';
      details.dataset.activitySources = '';
      details.open = prevSourcesOpen;
      const summary = doc.createElement('summary');
      summary.textContent = en()
        ? `${item.sources.length} source${item.sources.length === 1 ? '' : 's'}`
        : `来源 (${item.sources.length})`;
      const list = doc.createElement('ul');
      for (const src of item.sources) {
        const li = doc.createElement('li');
        li.dataset.sourceDomain = src.domain;
        if (src.url && /^https?:\/\//i.test(src.url)) {
          const link = doc.createElement('a');
          link.setAttribute('href', src.url);
          link.setAttribute('target', '_blank');
          link.setAttribute('rel', 'noopener noreferrer');
          link.textContent = src.title ? `${src.title} (${src.domain})` : src.domain;
          li.append(link);
        } else {
          li.textContent = src.title ? `${src.title} (${src.domain})` : src.domain;
        }
        list.append(li);
      }
      details.append(summary, list);
      el.append(details);
    }

    if (item.error) {
      const err = doc.createElement('p');
      err.className = 'mimi-activity-error';
      err.dataset.activityError = '';
      err.textContent = item.error;
      el.append(err);
    }

    if (item.status === 'waiting_user' && item.approval_id && typeof options.onAction === 'function') {
      const actions = doc.createElement('div');
      actions.className = 'mimi-activity-approval-acts';
      actions.dataset.approvalId = String(item.approval_id);
      for (const [choice, zh, english] of [
        ['once', '允许本次', 'Allow once'],
        ['deny', '拒绝', 'Deny'],
      ]) {
        const btn = doc.createElement('button');
        btn.type = 'button';
        btn.className = choice === 'once' ? 'mini on' : 'mini';
        btn.dataset.approvalDecision = choice;
        btn.dataset.approvalId = String(item.approval_id);
        btn.textContent = en() ? english : zh;
        btn.addEventListener('click', () => {
          btn.disabled = true;
          options.onAction(item, { type: 'approval_decision', approval_id: item.approval_id, decision: choice });
        });
        actions.append(btn);
      }
      el.append(actions);
    }
  }

  function rowKeyOf(item, index = 0) {
    const rid = item?.run_id != null ? String(item.run_id) : '';
    const aid = item?.activity_id != null ? String(item.activity_id) : `idx-${index}`;
    return rid ? `${rid}::${aid}` : aid;
  }

  function update(nextActivities = []) {
    if (destroyed) return;
    currentActivities = Array.isArray(nextActivities)
      ? nextActivities.map(a => ({ ...a, ...(a.sources ? { sources: a.sources.map(s => ({ ...s })) } : {}) }))
      : [];

    const keepIds = new Set(currentActivities.map((a, idx) => rowKeyOf(a, idx)));
    for (const [rKey, record] of rowMap.entries()) {
      if (!keepIds.has(rKey)) {
        record.el.remove?.();
        rowMap.delete(rKey);
      }
    }

    for (let idx = 0; idx < currentActivities.length; idx += 1) {
      const item = currentActivities[idx];
      const rKey = rowKeyOf(item, idx);
      const sig = JSON.stringify([en(), item]);
      let record = rowMap.get(rKey);
      if (!record) {
        const itemEl = doc.createElement('div');
        renderItemContent(itemEl, item);
        root.append(itemEl);
        record = { el: itemEl, signature: sig };
        rowMap.set(rKey, record);
      } else {
        if (record.signature !== sig) {
          renderItemContent(record.el, item);
          record.signature = sig;
        }
        if (record.el.parentElement !== root) {
          root.append(record.el);
        }
      }
    }
  }

  update(initialActivities);

  return {
    element: root,
    update,
    getState() {
      return {
        destroyed,
        count: currentActivities.length,
        statuses: currentActivities.map(a => a.status),
        activities: currentActivities,
      };
    },
    destroy() {
      if (destroyed) return;
      destroyed = true;
      rowMap.clear();
      root.remove?.();
    },
  };
}

function adaptSingleActivityRenderer(renderActivity) {
  return function renderGroupFromSingle(initialActivities, container, options = {}) {
    const doc = container?.ownerDocument || globalThis.document;
    const groupEl = doc.createElement('div');
    groupEl.className = 'mimi-activity-group';
    groupEl.dataset.activityGroup = '';
    container.append(groupEl);

    const children = new Map(); // activity_id -> { slot, instance }
    let destroyed = false;
    let current = [];

    function update(nextActivities = []) {
      if (destroyed) return;
      current = Array.isArray(nextActivities) ? nextActivities : [];
      const keep = new Set(current.map(a => a.activity_id));
      for (const [aid, child] of children.entries()) {
        if (!keep.has(aid)) {
          child.instance?.destroy?.();
          child.slot.remove?.();
          children.delete(aid);
        }
      }
      for (const item of current) {
        const existing = children.get(item.activity_id);
        if (existing) {
          existing.instance?.update?.(item);
        } else {
          const slot = doc.createElement('div');
          groupEl.append(slot);
          const instance = renderActivity(item, slot, options);
          children.set(item.activity_id, { slot, instance });
        }
      }
    }

    update(initialActivities);

    return {
      element: groupEl,
      update,
      getState: () => ({ destroyed, count: current.length, activities: current }),
      destroy() {
        if (destroyed) return;
        destroyed = true;
        for (const child of children.values()) {
          child.instance?.destroy?.();
          child.slot.remove?.();
        }
        children.clear();
        groupEl.remove?.();
      },
    };
  };
}

export function setActivityRenderer(ctx, renderer) {
  const panel = panelRegistry.get(ctx);
  if (panel) {
    panel.setRenderer(renderer);
    return true;
  }
  if (ctx && typeof ctx === 'object') {
    if (ctx.ui && typeof ctx.ui === 'object') ctx.ui.activityRenderer = renderer;
    else ctx.activityRenderer = renderer;
  }
  return false;
}

export function getActivityPanel(ctx) {
  return panelRegistry.get(ctx) || null;
}

export function createActivityPanel(ctx, { onAction } = {}) {
  const entries = new Map(); // slotKey -> { key, parent, host, instance, rendererFn, resolveIconFn, signature }
  let explicitRenderer = null;
  let disposed = false;

  function resolveRendererConfig() {
    const candidate = explicitRenderer
      || ctx?.ui?.activityRenderer
      || ctx?.activityRenderer
      || (typeof ctx?.prototype?.get === 'function' ? ctx.prototype.get('activityRenderer') : null)
      || null;

    const renderGroup = typeof candidate === 'function'
      ? candidate
      : typeof candidate?.renderActivityGroup === 'function'
        ? candidate.renderActivityGroup
        : typeof ctx?.ui?.renderActivityGroup === 'function'
          ? ctx.ui.renderActivityGroup
          : (typeof ctx?.prototype?.get === 'function' && typeof ctx.prototype.get('renderActivityGroup') === 'function'
            ? ctx.prototype.get('renderActivityGroup')
            : null);

    const renderSingle = !renderGroup
      ? (typeof candidate?.renderActivity === 'function'
        ? candidate.renderActivity
        : typeof ctx?.ui?.renderActivity === 'function'
          ? ctx.ui.renderActivity
          : (typeof ctx?.prototype?.get === 'function' && typeof ctx.prototype.get('renderActivity') === 'function'
            ? ctx.prototype.get('renderActivity')
            : null))
      : null;

    const resolveIcon = typeof candidate?.resolveIcon === 'function'
      ? candidate.resolveIcon
      : typeof ctx?.ui?.resolveIcon === 'function'
        ? ctx.ui.resolveIcon
        : (typeof ctx?.prototype?.get === 'function' && typeof ctx.prototype.get('resolveIcon') === 'function'
          ? ctx.prototype.get('resolveIcon')
          : undefined);

    return {
      renderGroup: renderGroup || (renderSingle ? adaptSingleActivityRenderer(renderSingle) : renderFallbackActivityGroup),
      rawKey: renderGroup || renderSingle || renderFallbackActivityGroup,
      resolveIcon,
    };
  }

  function destroyEntry(key) {
    const entry = entries.get(key);
    if (!entry) return;
    entries.delete(key);
    try {
      entry.instance?.destroy?.();
    } finally {
      entry.host?.remove?.();
    }
  }

  function clearAll() {
    for (const key of [...entries.keys()]) {
      destroyEntry(key);
    }
  }

  function mountOrUpdateSlot(slotKey, parentNode, activities, { sessionId, runId, isRunPending = false, sessionStatus = 'idle', hasVisibleBody = false } = {}) {
    const doc = parentNode?.ownerDocument || ctx?.root?.ownerDocument || globalThis.document;
    if (!doc?.createElement || (!parentNode?.append && !parentNode?.insertBefore)) return;

    const { renderGroup, rawKey, resolveIcon } = resolveRendererConfig();
    const locale = doc?.documentElement?.lang || 'zh-CN';
    const win = doc?.defaultView || globalThis;
    const theme = doc?.documentElement?.dataset?.theme
      || (win?.matchMedia?.('(prefers-color-scheme: dark)')?.matches ? 'dark' : 'light');

    let entry = entries.get(slotKey);
    if (
      entry
      && (entry.parent !== parentNode
        || entry.host.parentElement !== parentNode
        || (entry.host.isConnected === false && parentNode.isConnected === true)
        || entry.rawKey !== rawKey
        || entry.resolveIcon !== resolveIcon)
    ) {
      destroyEntry(slotKey);
      entry = null;
    }

    const signature = JSON.stringify([locale, theme, sessionStatus, hasVisibleBody, activities]);
    if (entry && entry.signature === signature) {
      return;
    }

    if (!entry) {
      // Remove any orphan host left on this parent from an earlier DOM rebuild.
      const staleSelector = isRunPending ? '[data-chat-run-activity]' : '[data-chat-activity]';
      const stale = parentNode.querySelector?.(staleSelector);
      if (stale && stale.parentElement === parentNode) stale.remove?.();

      const host = doc.createElement('div');
      host.className = isRunPending ? 'mimi-activity-host mimi-activity-run-pending' : 'mimi-activity-host';
      host.dataset.chatActivity = '';
      if (isRunPending) host.dataset.chatRunActivity = '';
      if (sessionId) host.dataset.sessionId = String(sessionId);
      if (runId) host.dataset.runId = String(runId);

      if (isRunPending) {
        parentNode.append(host);
      } else if (parentNode.firstChild && typeof parentNode.insertBefore === 'function') {
        parentNode.insertBefore(host, parentNode.firstChild);
      } else {
        parentNode.append(host);
      }

      const instance = renderGroup(activities, host, {
        presentation: 'chat_working_row',
        resolveIcon,
        locale,
        theme,
        sessionId,
        sessionStatus,
        hasVisibleBody,
        onAction,
      });

      entries.set(slotKey, {
        key: slotKey,
        parent: parentNode,
        host,
        instance,
        rawKey,
        resolveIcon,
        signature,
      });
    } else {
      if (runId && entry.host.dataset) entry.host.dataset.runId = String(runId);
      entry.instance?.update?.(activities, { sessionStatus, hasVisibleBody });
      entry.signature = signature;
    }
  }

  function hasRealVisibleReasoningSummary(item) {
    if (typeof item?.summary === 'string' && item.summary.trim()) return true;
    if (Array.isArray(item?.summary_blocks) && item.summary_blocks.some(b => typeof b === 'string' ? b.trim() : Boolean(b?.text?.trim?.()))) {
      return true;
    }
    return false;
  }

  function scopeActivitiesToSession(activities, session, message = null) {
    if (!Array.isArray(activities) || !activities.length) return [];
    const sid = session?.session_id ? String(session.session_id) : '';
    const originSid = session?.origin_session_id ? String(session.origin_session_id) : '';
    const msgSid = message?.session_id ? String(message.session_id) : '';
    return activities.filter(a => {
      if (!a || typeof a !== 'object') return false;
      if (a.session_id) {
        const itemSid = String(a.session_id);
        if (sid && itemSid !== sid && itemSid !== originSid && itemSid !== msgSid) {
          return false;
        }
      }
      // Never expose private reasoning text; keep active running reasoning so working row displays "正在思考".
      if (a.type === 'reasoning' && a.status !== 'running' && !hasRealVisibleReasoningSummary(a)) {
        return false;
      }
      return true;
    });
  }

  function filterDisplayableActivities(activities, message, session = null) {
    const scoped = scopeActivitiesToSession(activities, session, message);
    if (!scoped.length) return [];
    const content = message?.ui?.record?.text ?? message?.content;
    const hasVisibleBody = Boolean(
      (typeof content === 'string' && content.trim())
      || (Array.isArray(message?.ui?.record?.blocks) && message.ui.record.blocks.length > 0),
    );
    // Once a plain-text/GenUI turn completes with zero specific tools/reasoning/search/auth/handoff,
    // retire the transient generic running indicator cleanly without leaving an empty completed box.
    const onlyCompletedGeneric = hasVisibleBody
      && scoped.every(a => a.type === 'generic' && a.status === 'completed' && (!Array.isArray(a.steps) || a.steps.length === 0));
    return onlyCompletedGeneric ? [] : scoped;
  }

  function adoptPendingSlotIfMatching(pendingKey, targetSlotKey, parentNode, { rawKey, resolveIcon }) {
    const pendingEntry = entries.get(pendingKey);
    if (!pendingEntry || entries.has(targetSlotKey)) return false;
    if (pendingEntry.rawKey !== rawKey || pendingEntry.resolveIcon !== resolveIcon) return false;
    entries.delete(pendingKey);
    pendingEntry.host.className = 'mimi-activity-host';
    if (pendingEntry.host.dataset) {
      delete pendingEntry.host.dataset.chatRunActivity;
    } else {
      pendingEntry.host.removeAttribute?.('data-chat-run-activity');
    }
    const stale = parentNode.querySelector?.('[data-chat-activity]');
    if (stale && stale !== pendingEntry.host && stale.parentElement === parentNode) stale.remove?.();
    if (parentNode.firstChild && typeof parentNode.insertBefore === 'function') {
      parentNode.insertBefore(pendingEntry.host, parentNode.firstChild);
    } else {
      parentNode.append?.(pendingEntry.host);
    }
    pendingEntry.key = targetSlotKey;
    pendingEntry.parent = parentNode;
    pendingEntry.signature = '';
    entries.set(targetSlotKey, pendingEntry);
    return true;
  }

  function syncSession({ thread, session, projected = [], nodes = [], effectiveStatus = null }) {
    if (disposed || !session) return;
    const visitedKeys = new Set();
    const coveredRuns = new Set();
    const { rawKey, resolveIcon } = resolveRendererConfig();
    const sessionStatus = effectiveStatus || session.status || 'idle';

    projected.forEach((m, index) => {
      if (!m || m.role !== 'assistant') return;
      if (m.run_id) coveredRuns.add(String(m.run_id));
      const node = nodes[index];
      if (!node) return;

      const rawActivities = session.activitiesForMessage(m, projected);
      const visible = filterDisplayableActivities(rawActivities, m, session);
      const slotKey = `msg:${session.session_id}:${m.presentation_key || m.local_key || index}`;
      const content = m?.ui?.record?.text ?? m?.content;
      const hasVisibleBody = Boolean(
        (typeof content === 'string' && content.trim())
        || (Array.isArray(m?.ui?.record?.blocks) && m.ui.record.blocks.length > 0),
      );
      const isActiveForMsg = Boolean(
        m.run_id && session.run_id && String(m.run_id) === String(session.run_id)
        && (sessionStatus === 'submitting' || sessionStatus === 'running' || sessionStatus === 'stopping' || sessionStatus === 'stopped' || sessionStatus === 'cancelled'),
      );
      const msgStatus = isActiveForMsg ? sessionStatus : (m.status || 'completed');

      if (!visible.length && !isActiveForMsg) {
        if (entries.has(slotKey)) destroyEntry(slotKey);
        else {
          const orphan = node.querySelector?.('[data-chat-activity]');
          if (orphan) orphan.remove?.();
        }
        return;
      }

      if (m.run_id) {
        const pendingKey = `run:${session.session_id}:${m.run_id}`;
        adoptPendingSlotIfMatching(pendingKey, slotKey, node, { rawKey, resolveIcon });
      }

      visitedKeys.add(slotKey);
      mountOrUpdateSlot(slotKey, node, visible, {
        sessionId: session.session_id,
        runId: m.run_id || visible[0]?.run_id,
        isRunPending: false,
        sessionStatus: msgStatus,
        hasVisibleBody,
      });
    });

    // When a run has live/waiting/failed/unknown activities or is actively running/stopping
    // BEFORE any assistant bubble exists in `projected`, render a run-pending activity host in `thread`.
    const activeRunId = session.run_id ? String(session.run_id) : null;
    const runKeyId = activeRunId || (sessionStatus === 'submitting' || sessionStatus === 'running' || sessionStatus === 'stopping' ? '__pending__' : null);
    if (runKeyId && (!activeRunId || !coveredRuns.has(activeRunId)) && thread) {
      const runActivities = activeRunId ? scopeActivitiesToSession(session.activitiesForRun(activeRunId), session) : [];
      const onlyCompletedGeneric = runActivities.length > 0
        && runActivities.every(a => a.type === 'generic' && a.status === 'completed' && (!Array.isArray(a.steps) || a.steps.length === 0));
      const isPendingActive = sessionStatus === 'submitting' || sessionStatus === 'running' || sessionStatus === 'stopping' || sessionStatus === 'stopped' || sessionStatus === 'cancelled';
      if ((runActivities.length > 0 && !onlyCompletedGeneric) || isPendingActive) {
        const pendingKey = `run:${session.session_id}:${runKeyId}`;
        visitedKeys.add(pendingKey);
        mountOrUpdateSlot(pendingKey, thread, runActivities, {
          sessionId: session.session_id,
          runId: activeRunId,
          isRunPending: true,
          sessionStatus,
          hasVisibleBody: false,
        });
      }
    }

    for (const key of [...entries.keys()]) {
      if (!visitedKeys.has(key)) {
        destroyEntry(key);
      }
    }
  }

  const api = {
    syncSession,
    clearAll,
    setRenderer(nextRenderer) {
      explicitRenderer = nextRenderer || null;
      for (const entry of entries.values()) {
        entry.signature = '';
      }
    },
    activeCount: () => entries.size,
    inspect: () => [...entries.values()].map(e => ({
      key: e.key,
      connected: e.host?.isConnected !== false,
      state: e.instance?.getState?.() || null,
    })),
    dispose() {
      if (disposed) return;
      disposed = true;
      clearAll();
      panelRegistry.delete(ctx);
    },
  };

  if (ctx && typeof ctx === 'object') {
    panelRegistry.set(ctx, api);
  }
  return api;
}

export const FALLBACK_ACTIVITY_CSS = [
  '[data-chat-activity]{display:block;margin:0 0 8px;font-size:13px;line-height:1.45;color:var(--ink-2);max-width:100%}',
  '[data-chat-run-activity]{margin:8px 0 12px}',
  '.mimi-activity-group{display:flex;flex-direction:column;gap:6px}',
  '.mimi-activity-item{padding:7px 10px;border-radius:12px;background:var(--mist,rgba(127,127,127,.08));border:1px solid var(--line,rgba(127,127,127,.16))}',
  '.mimi-activity-head{display:flex;align-items:center;flex-wrap:wrap;gap:6px}',
  '.mimi-activity-spinner{width:12px;height:12px;border-radius:50%;border:2px solid currentColor;border-right-color:transparent;display:inline-block;animation:ui03-spin 0.95s linear infinite}',
  '@media (prefers-reduced-motion: reduce){.mimi-activity-spinner{animation:none;border-right-color:currentColor;opacity:.75}}',
  '@keyframes ui03-spin{to{transform:rotate(360deg)}}',
  '.mimi-activity-dot{width:8px;height:8px;border-radius:50%;display:inline-block;background:var(--ink-3,#888)}',
  '.mimi-activity-item.is-completed .mimi-activity-dot{background:var(--ok,#24A56C)}',
  '.mimi-activity-item.is-failed .mimi-activity-dot{background:var(--bad,#D93025)}',
  '.mimi-activity-item.is-waiting_user .mimi-activity-dot{background:var(--cuhk-purple,#6A1B9A)}',
  '.mimi-activity-icon{width:15px;height:15px;object-fit:contain;flex:none}',
  '.mimi-activity-kind,.mimi-activity-meta,.mimi-activity-duration,.mimi-activity-badge{font-size:11.5px;color:var(--ink-3,#777)}',
  '.mimi-activity-badge{margin-left:auto}',
  '.mimi-activity-title{font-weight:600;color:var(--ink,#222)}',
  '.mimi-activity-summary,.mimi-activity-reasoning p{margin:5px 0 0;color:var(--ink-2);white-space:pre-wrap;overflow-wrap:anywhere}',
  '.mimi-activity-reasoning{margin-top:4px}',
  '.mimi-activity-reasoning summary,.mimi-activity-sources summary{cursor:pointer;font-size:12px;color:var(--ink-3)}',
  '.mimi-activity-source-pills{display:flex;flex-wrap:wrap;gap:4px;margin-top:6px}',
  '.mimi-source-pill{font-size:11.5px;padding:1px 7px;border-radius:999px;background:var(--sheet,rgba(255,255,255,.7));border:1px solid var(--line,rgba(127,127,127,.2))}',
  '.mimi-activity-sources{margin-top:4px}',
  '.mimi-activity-sources ul{margin:4px 0 0;padding-left:18px}',
  '.mimi-activity-error{margin:5px 0 0;color:var(--bad,#D93025);font-size:12px;overflow-wrap:anywhere}',
].join('');
