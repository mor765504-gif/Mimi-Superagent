// V17P-W10 · Native GenUI Plugin Activity Projection (`mimi-ui/1` + `/api/features/plugins/events`)
// Strictly correlates to `(session_id, run_id, activity_id, plugin_id, version, tool_name, generation)`,
// supports cursor dedupe, out-of-order replay, cancellation, failure, `unknown` reconciliation,
// and guarantees zero endless spinners (`spinners === 0`) when terminal or disconnected states arrive.

import { UI_CONTRACT, translateMimiUiEvent } from '../../shared/chat/mimi-ui-events.js';
import {
  ACTIVITY_STATUSES,
  TERMINAL_ACTIVITY_STATUSES,
  createActivityProjector,
} from '../../shared/chat/activity-projector.js';
import { renderActivityGroup } from '../../shared/activity/index.js';
import { isSafeApiUrl } from '../../shared/workshop/artifacts.js';
import {
  HIDDEN_REASONING_KEYS,
  McpAppBridgeError,
  SECRET_FIELD_NAMES,
  redactBridgeValue,
  sanitizeBridgeMessage,
} from '../../shared/genui/artifacts/mcp-apps-bridge.js';

export const PLUGIN_EVENTS_ENDPOINT = '/api/features/plugins/events';

export const PLUGIN_UI_EVENT_TYPES = Object.freeze([
  'tool.status',
  'auth.required',
  'genui.block',
  'genui.state',
]);

export const PLUGIN_ACTIVITY_STATUSES = Object.freeze([
  'running',
  'ok',
  'partial',
  'empty',
  'failed',
  'cancelled',
  'needs_authorization',
  'unavailable',
  'unknown',
]);

const PLUGIN_EVENT_TYPE_SET = new Set(PLUGIN_UI_EVENT_TYPES);
const PLUGIN_ACTIVITY_STATUS_SET = new Set(PLUGIN_ACTIVITY_STATUSES);
const ACTIVITY_STATUS_SET = new Set(ACTIVITY_STATUSES);
const FORBIDDEN_PROTO_KEYS = new Set(['__proto__', 'constructor', 'prototype']);

const PLUGIN_ID_RE = /^[a-z0-9](?:[a-z0-9_-]{0,62}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9_-]{0,62}[a-z0-9])?)*$/;
const NUMERIC = '(?:0|[1-9]\\d*)';
const PRERELEASE_PART = `(?:${NUMERIC}|\\d*[a-zA-Z-][0-9a-zA-Z-]*)`;
const SEMVER_RE = new RegExp(
  `^${NUMERIC}\\.${NUMERIC}\\.${NUMERIC}(?:-${PRERELEASE_PART}(?:\\.${PRERELEASE_PART})*)?(?:\\+[0-9a-zA-Z-]+(?:\\.[0-9a-zA-Z-]+)*)?$`,
);
const RAW_CAPABILITY_NAME_RE = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/;

const RUN_CONTROL_EVENT_TYPES = new Set([
  'turn.completed',
  'run.completed',
  'turn.failed',
  'run.failed',
  'turn.cancelled',
  'run.cancelled',
  'run.interrupted',
  'done',
  'stream.disconnected',
  'plugin.revoked',
]);

function hasPathTraversal(value) {
  if (typeof value !== 'string') return true;
  if (value.includes('\x00') || value.includes('\\')) return true;
  return value.split('/').some(part => part === '..');
}

function checkPlainObject(value, path = '$') {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw new McpAppBridgeError('E_BAD_MANIFEST', 'Expected a JSON object', { path });
  }
  for (const k of Object.keys(value)) {
    if (FORBIDDEN_PROTO_KEYS.has(k)) {
      throw new McpAppBridgeError('E_BAD_MANIFEST', `Forbidden key ${JSON.stringify(k)}`, { path: `${path}.${k}` });
    }
  }
  return value;
}

function requireStr(value, path, maxLen = 128) {
  if (typeof value !== 'string' || !value.trim() || value.length > maxLen || value.includes('\x00')) {
    throw new McpAppBridgeError('E_BAD_MANIFEST', `Invalid string at ${path}`, { path });
  }
  return value;
}

function requireInt(value, path, min = 0) {
  if (typeof value !== 'number' || !Number.isInteger(value) || !Number.isSafeInteger(value) || value < min) {
    throw new McpAppBridgeError('E_BAD_MANIFEST', `Expected integer >= ${min} at ${path}`, { path });
  }
  return value;
}

/**
 * Browser-safe 1-to-1 validator matching W02 `validatePluginUiEvent` (`runtime/plugin-host/contracts/events.mjs`).
 */
export function validatePluginUiEvent(payload) {
  const obj = checkPlainObject(payload, '$');
  const allowed = new Set([
    'contract',
    'type',
    'session_id',
    'run_id',
    'activity_id',
    'plugin_id',
    'version',
    'tool_name',
    'generation',
    'status',
    'payload',
    'seq',
  ]);
  const unknown = Object.keys(obj).filter(k => !allowed.has(k));
  if (unknown.length > 0) {
    throw new McpAppBridgeError(
      'E_BAD_MANIFEST',
      `Unknown PluginUiEvent fields: ${unknown.sort().join(', ')}`,
      { path: '$' },
    );
  }
  if (obj.contract !== UI_CONTRACT) {
    throw new McpAppBridgeError(
      'E_UNSUPPORTED',
      `contract must be ${JSON.stringify(UI_CONTRACT)}`,
      { path: '$.contract' },
    );
  }
  if (typeof obj.type !== 'string' || !PLUGIN_EVENT_TYPE_SET.has(obj.type)) {
    throw new McpAppBridgeError(
      'E_UNSUPPORTED',
      `Unsupported mimi-ui/1 plugin event type ${JSON.stringify(obj.type)}`,
      { path: '$.type' },
    );
  }

  const sessionId = requireStr(obj.session_id, '$.session_id', 128);
  const runId = requireStr(obj.run_id, '$.run_id', 128);
  const activityId = requireStr(obj.activity_id, '$.activity_id', 128);
  const pluginId = requireStr(obj.plugin_id, '$.plugin_id', 128);
  if (hasPathTraversal(pluginId) || !PLUGIN_ID_RE.test(pluginId)) {
    throw new McpAppBridgeError('E_BAD_MANIFEST', 'Invalid plugin_id', { path: '$.plugin_id' });
  }
  const version = requireStr(obj.version, '$.version', 128);
  if (!SEMVER_RE.test(version)) {
    throw new McpAppBridgeError('E_BAD_MANIFEST', 'Expected exact SemVer 2.0.0 version', { path: '$.version' });
  }
  const toolName = requireStr(obj.tool_name, '$.tool_name', 128);
  if (!RAW_CAPABILITY_NAME_RE.test(toolName) || hasPathTraversal(toolName)) {
    throw new McpAppBridgeError('E_BAD_MANIFEST', 'Invalid tool_name', { path: '$.tool_name' });
  }
  const generation = requireInt(obj.generation, '$.generation', 1);
  if (typeof obj.status !== 'string' || !PLUGIN_ACTIVITY_STATUS_SET.has(obj.status)) {
    throw new McpAppBridgeError(
      'E_BAD_MANIFEST',
      `Unsupported plugin activity status ${JSON.stringify(obj.status)}`,
      { path: '$.status' },
    );
  }

  const rawInner = checkPlainObject(obj.payload ?? {}, '$.payload');
  const dropKeys = new Set([...SECRET_FIELD_NAMES, ...HIDDEN_REASONING_KEYS]);
  const safeInner = redactBridgeValue(rawInner, {
    dropKeys,
    stripHostBindings: false,
    stripHiddenReasoning: true,
  });

  const out = {
    contract: UI_CONTRACT,
    type: obj.type,
    session_id: sessionId,
    run_id: runId,
    activity_id: activityId,
    plugin_id: pluginId,
    version,
    tool_name: toolName,
    generation,
    status: obj.status,
    payload: {
      ...safeInner,
      activity_id: activityId,
      plugin_id: pluginId,
      version,
      tool: toolName,
      tool_name: toolName,
      generation,
      status: obj.status,
    },
  };
  if (obj.seq !== undefined && obj.seq !== null) {
    out.seq = requireInt(obj.seq, '$.seq', 0);
  }
  return out;
}

/**
 * Map a `capability/v1` / `PluginUiEvent` status onto canonical `ActivityItem.status`
 * (`running | completed | failed | waiting_user | cancelled | unknown`).
 * Spinner renders ONLY when the returned status is `'running'`.
 */
export function mapPluginStatusToUiStatus(pluginStatus, payload = {}) {
  if (payload?.transport_ok === false && (pluginStatus === 'ok' || pluginStatus === 'empty' || pluginStatus === 'partial')) {
    return 'failed';
  }
  switch (pluginStatus) {
    case 'running':
      return 'running';
    case 'ok':
    case 'empty':
      return 'completed';
    case 'partial':
      return payload?.failed === true || Boolean(payload?.error) ? 'failed' : 'completed';
    case 'needs_authorization':
      return 'waiting_user';
    case 'cancelled':
      return 'cancelled';
    case 'failed':
      return 'failed';
    case 'unavailable':
    case 'unknown':
    default:
      return 'unknown';
  }
}

export function isTerminalPluginUiStatus(uiStatus) {
  return TERMINAL_ACTIVITY_STATUSES.has(uiStatus);
}

/**
 * Count active spinner elements rendered inside a DOM container.
 */
export function countRenderedSpinners(container) {
  if (!container || typeof container.querySelectorAll !== 'function') return 0;
  const matches = container.querySelectorAll(
    '.act-spinner, .mimi-activity-spinner, [data-activity-spinner], .plugin-app-spinner',
  );
  return Array.isArray(matches) ? matches.length : Number(matches?.length || 0);
}

function unwrapTransportFrame(rawFrame) {
  if (!rawFrame || typeof rawFrame !== 'object' || Array.isArray(rawFrame)) {
    throw new McpAppBridgeError('E_BAD_MANIFEST', 'Event frame must be an object');
  }
  const cursor = rawFrame.cursor ?? rawFrame.event_id ?? rawFrame.id ?? null;
  const inner = rawFrame.event && typeof rawFrame.event === 'object' && !Array.isArray(rawFrame.event)
    ? rawFrame.event
    : rawFrame.data && typeof rawFrame.data === 'object' && !Array.isArray(rawFrame.data) && rawFrame.data.contract
      ? rawFrame.data
      : (() => {
          if (cursor !== null && !Object.prototype.hasOwnProperty.call(rawFrame, 'contract')) {
            return rawFrame;
          }
          if (Object.prototype.hasOwnProperty.call(rawFrame, 'cursor') || Object.prototype.hasOwnProperty.call(rawFrame, 'event_id')) {
            const copy = { ...rawFrame };
            delete copy.cursor;
            delete copy.event_id;
            return copy;
          }
          return rawFrame;
        })();
  return {
    cursor: cursor !== null && cursor !== undefined && String(cursor).trim() !== '' ? String(cursor).trim() : null,
    inner,
  };
}

function buildCorrelationKey(ev) {
  return JSON.stringify([ev.session_id, ev.run_id, ev.activity_id]);
}

function buildStrictIdentityTuple(rec) {
  return Object.freeze({
    session_id: rec.session_id,
    run_id: rec.run_id,
    activity_id: rec.activity_id,
    plugin_id: rec.plugin_id,
    version: rec.version,
    tool_name: rec.tool_name,
    generation: rec.generation,
  });
}

function cloneActivityRecord(rec) {
  return {
    session_id: rec.session_id,
    run_id: rec.run_id,
    activity_id: rec.activity_id,
    plugin_id: rec.plugin_id,
    version: rec.version,
    tool_name: rec.tool_name,
    generation: rec.generation,
    type: rec.type,
    title: rec.title,
    status: rec.status,
    plugin_status: rec.plugin_status,
    ...(rec.summary ? { summary: rec.summary } : {}),
    ...(rec.provider ? { provider: rec.provider } : {}),
    ...(rec.started_at !== undefined ? { started_at: rec.started_at } : {}),
    ...(rec.finished_at !== undefined ? { finished_at: rec.finished_at } : {}),
    ...(rec.duration_ms !== undefined ? { duration_ms: rec.duration_ms } : {}),
    ...(rec.error ? { error: rec.error } : {}),
    ...(Array.isArray(rec.gaps) && rec.gaps.length ? { gaps: [...rec.gaps] } : {}),
    ...(Array.isArray(rec.sources) && rec.sources.length ? { sources: rec.sources.map(s => ({ ...s })) } : {}),
    ...(rec.raw_record ? { raw_record: { ...rec.raw_record } } : {}),
  };
}

/**
 * Create a PluginActivityBridge instance that consumes `PluginUiEvent` frames,
 * enforces 7-tuple correlation, deduplicates cursors/seqs, handles out-of-order replay,
 * reconciles terminal/disconnected states, and drives native GenUI activity rendering.
 */
export function createPluginActivityBridge({
  sessionId = '',
  projector = null,
  container = null,
  renderOptions = {},
  eventsEndpoint = PLUGIN_EVENTS_ENDPOINT,
  onUpdate = null,
} = {}) {
  let activeSessionId = sessionId ? String(sessionId) : '';
  let lastCursor = null;
  let mountedGroup = null;
  let mountedContainer = container || null;
  let disposed = false;

  const internalProjector = projector || createActivityProjector({ sessionId: activeSessionId });
  const records = new Map(); // correlationKey `(session_id, run_id, activity_id)` -> internal mutable state
  const runTerminals = new Map(); // `${session_id}::${run_id}` -> terminal uiStatus
  const seenCursors = new Set();

  function syncDom() {
    const snapshot = getActivities(activeSessionId || undefined);
    if (mountedContainer) {
      if (!mountedGroup) {
        mountedGroup = renderActivityGroup(snapshot, mountedContainer, renderOptions);
      } else {
        mountedGroup.update(snapshot);
      }
    }
    if (typeof onUpdate === 'function') {
      onUpdate(snapshot);
    }
  }

  function forwardToCanonicalProjector(pluginEv, effectiveUiStatus) {
    try {
      const normalizedFrame = {
        ...pluginEv,
        status: effectiveUiStatus === 'completed' ? 'ok' : effectiveUiStatus,
        payload: {
          ...pluginEv.payload,
          status: effectiveUiStatus,
        },
      };
      // Strip `seq` when forwarding out-of-order backfills so ActivityProjector's global per-run `lastSeq` never drops sibling plugin activities.
      const withoutSeq = { ...normalizedFrame };
      delete withoutSeq.seq;
      const translated = translateMimiUiEvent({ name: withoutSeq.type, payload: withoutSeq });
      if (translated.recognized) {
        for (const se of translated.sessionEvents) {
          internalProjector.consume(se, { sessionId: pluginEv.session_id });
        }
        for (const side of translated.sideEvents) {
          if (side.name === 'capability:auth-required' || side.name === 'mimi-ui:state') {
            internalProjector.consume(side, { sessionId: pluginEv.session_id });
          }
        }
      }
    } catch {
      // Canonical projector sync is defense-in-depth alongside exact 7-tuple correlation store.
    }
  }

  function consumeControlEvent(raw, cursorKey) {
    const type = String(raw.type || raw.event || raw.name || '').trim();
    const sid = String(raw.session_id || raw.payload?.session_id || activeSessionId || '').trim();
    const rid = String(raw.run_id || raw.payload?.run_id || '').trim();
    if (activeSessionId && sid && sid !== activeSessionId) {
      return { accepted: false, reason: 'SESSION_SCOPE_MISMATCH', changed: false };
    }
    if (cursorKey) {
      seenCursors.add(cursorKey);
      lastCursor = cursorKey;
    }

    if (type === 'plugin.revoked') {
      const pid = String(raw.plugin_id || raw.payload?.plugin_id || '').trim();
      const changed = revokePlugin(pid, {
        sessionId: sid || undefined,
        reason: raw.reason || raw.payload?.reason || 'Capability grant revoked',
      });
      return { accepted: true, control: type, changed };
    }
    if (type === 'stream.disconnected') {
      const changed = handleDisconnect({
        sessionId: sid || undefined,
        runId: rid || undefined,
        reason: raw.reason || raw.payload?.reason || 'Event stream disconnected',
      });
      return { accepted: true, control: type, changed };
    }
    if (type === 'turn.cancelled' || type === 'run.cancelled' || type === 'run.interrupted') {
      const changed = cancelRun(rid, {
        sessionId: sid || undefined,
        reason: raw.reason || raw.payload?.reason || 'Cancelled',
      });
      return { accepted: true, control: type, changed };
    }
    if (type === 'turn.failed' || type === 'run.failed') {
      const changed = failRun(rid, {
        sessionId: sid || undefined,
        error: raw.error || raw.reason || raw.payload?.error || raw.payload?.reason || 'Run failed',
      });
      return { accepted: true, control: type, changed };
    }
    if (type === 'turn.completed' || type === 'run.completed') {
      const inner = raw.payload && typeof raw.payload === 'object' ? raw.payload : raw;
      if (inner.cancelled || inner.interrupted || inner.status === 'cancelled') {
        const changed = cancelRun(rid, { sessionId: sid || undefined, reason: inner.reason });
        return { accepted: true, control: type, changed };
      }
      if (inner.failed || inner.unfinished || inner.error || inner.status === 'failed') {
        const changed = failRun(rid, { sessionId: sid || undefined, error: inner.error || inner.reason || 'Turn incomplete' });
        return { accepted: true, control: type, changed };
      }
      const changed = completeRun(rid, { sessionId: sid || undefined, finishedAt: inner.finished_at });
      return { accepted: true, control: type, changed };
    }
    if (type === 'done') {
      const runKey = `${sid}::${rid}`;
      if (!runTerminals.has(runKey)) {
        const changed = reconcileUnknown(rid, {
          sessionId: sid || undefined,
          reason: 'Stream ended without terminal completion proof',
        });
        return { accepted: true, control: type, changed };
      }
      return { accepted: true, control: type, changed: false };
    }
    return { accepted: false, reason: 'UNRECOGNIZED_CONTROL_EVENT', changed: false };
  }

  /**
   * Consume a single `PluginUiEvent` (or transport cursor wrapper / terminal run frame).
   */
  function consume(rawFrame) {
    if (disposed) {
      return { accepted: false, reason: 'BRIDGE_DISPOSED', changed: false };
    }

    const { cursor, inner } = unwrapTransportFrame(rawFrame);
    if (cursor && seenCursors.has(cursor)) {
      return { accepted: true, deduped: true, cursor, changed: false };
    }

    const candidateType = String(inner?.type || inner?.event || inner?.name || '').trim();
    if (RUN_CONTROL_EVENT_TYPES.has(candidateType)) {
      return consumeControlEvent(inner, cursor);
    }

    const ev = validatePluginUiEvent(inner);

    // Strict session isolation
    if (activeSessionId && ev.session_id !== activeSessionId) {
      return {
        accepted: false,
        reason: 'SESSION_SCOPE_MISMATCH',
        changed: false,
      };
    }

    const corrKey = buildCorrelationKey(ev);
    const existing = records.get(corrKey);

    if (existing) {
      // Prevent cross-plugin / cross-tool activity_id hijacking within the same (session_id, run_id)
      if (existing.plugin_id !== ev.plugin_id || existing.tool_name !== ev.tool_name) {
        throw new McpAppBridgeError(
          'E_GRANT_DENIED',
          `Activity ${JSON.stringify(ev.activity_id)} is bound to ${existing.plugin_id}/${existing.tool_name}; cross-plugin hijack denied`,
          { path: '$.activity_id' },
        );
      }
      // ABA / stale generation fence
      if (ev.generation < existing.generation) {
        if (cursor) {
          seenCursors.add(cursor);
          lastCursor = cursor;
        }
        return {
          accepted: false,
          stale: true,
          reason: 'E_STALE_GENERATION',
          changed: false,
        };
      }
    }

    const frameSignature = ev.seq !== undefined
      ? `gen:${ev.generation}:seq:${ev.seq}`
      : `gen:${ev.generation}:sig:${ev.type}:${ev.status}:${JSON.stringify(ev.payload)}`;

    if (existing && existing.seenFrames.has(frameSignature)) {
      if (cursor) {
        seenCursors.add(cursor);
        lastCursor = cursor;
      }
      return {
        accepted: true,
        deduped: true,
        cursor,
        changed: false,
        identity: buildStrictIdentityTuple(existing),
      };
    }

    if (cursor) {
      seenCursors.add(cursor);
      lastCursor = cursor;
    }

    const runKey = `${ev.session_id}::${ev.run_id}`;
    const runTerminalStatus = runTerminals.get(runKey) || null;
    const incomingUiStatus = mapPluginStatusToUiStatus(ev.status, ev.payload);
    const isIncomingTerminal = isTerminalPluginUiStatus(incomingUiStatus);
    const incomingSeq = ev.seq !== undefined ? ev.seq : null;

    // Out-of-order & sticky terminal resolution
    let nextStatus = incomingUiStatus;
    let nextPluginStatus = ev.status;

    const generationUpgraded = existing ? ev.generation > existing.generation : false;
    const isOlderOutOfOrder = Boolean(
      existing &&
      !generationUpgraded &&
      incomingSeq !== null &&
      existing.highestSeq !== null &&
      incomingSeq < existing.highestSeq,
    );

    if (runTerminalStatus && nextStatus === 'running') {
      // Run already settled (cancelled/failed/completed/unknown): never reopen a spinner!
      nextStatus = existing && isTerminalPluginUiStatus(existing.status)
        ? existing.status
        : runTerminalStatus;
      nextPluginStatus = existing && isTerminalPluginUiStatus(existing.status)
        ? existing.plugin_status
        : (runTerminalStatus === 'completed' ? 'ok' : runTerminalStatus);
    } else if (existing && !generationUpgraded) {
      if (isTerminalPluginUiStatus(existing.status) && !isIncomingTerminal) {
        // Terminal state is sticky against late/out-of-order `running` or `waiting_user` frames!
        nextStatus = existing.status;
        nextPluginStatus = existing.plugin_status;
      } else if (isOlderOutOfOrder) {
        // Older out-of-order frame cannot overwrite newer observed status
        nextStatus = existing.status;
        nextPluginStatus = existing.plugin_status;
      }
    }

    const innerPayload = ev.payload || {};
    const provider = typeof innerPayload.mcp_server === 'string' && innerPayload.mcp_server.trim()
      ? innerPayload.mcp_server.trim()
      : typeof innerPayload.provider === 'string' && innerPayload.provider.trim()
        ? innerPayload.provider.trim()
        : ev.plugin_id;

    const activityType = ev.type === 'auth.required' || nextStatus === 'waiting_user'
      ? 'auth_wait'
      : 'mcp';

    const defaultTitle = activityType === 'auth_wait'
      ? `授权等待 · ${ev.plugin_id}`
      : `${ev.tool_name} (${ev.plugin_id}@${ev.version})`;

    const candidateSummary = typeof innerPayload.summary === 'string' && innerPayload.summary.trim()
      ? sanitizeBridgeMessage(innerPayload.summary, { maxLen: 512 })
      : Array.isArray(innerPayload.gaps) && innerPayload.gaps.length > 0
        ? sanitizeBridgeMessage(innerPayload.gaps.join('; '), { maxLen: 512 })
        : undefined;

    const candidateError = typeof innerPayload.error === 'string' && innerPayload.error.trim()
      ? sanitizeBridgeMessage(innerPayload.error, { maxLen: 512 })
      : innerPayload.error && typeof innerPayload.error === 'object' && typeof innerPayload.error.message === 'string'
        ? sanitizeBridgeMessage(innerPayload.error.message, { maxLen: 512 })
        : undefined;

    const startedAt = existing?.started_at !== undefined
      ? existing.started_at
      : (innerPayload.started_at !== undefined ? innerPayload.started_at : undefined);
    const finishedAt = isOlderOutOfOrder
      ? (existing?.finished_at ?? innerPayload.finished_at)
      : (innerPayload.finished_at !== undefined ? innerPayload.finished_at : existing?.finished_at);
    const durationMs = typeof innerPayload.duration_ms === 'number' && Number.isFinite(innerPayload.duration_ms) && innerPayload.duration_ms >= 0
      ? Math.round(innerPayload.duration_ms)
      : existing?.duration_ms;

    const mergedRawRecord = {
      ...(existing?.raw_record || {}),
      ...(isOlderOutOfOrder
        ? {
            ...(innerPayload.args !== undefined && existing?.raw_record?.args === undefined ? { args: innerPayload.args } : {}),
            ...(innerPayload.arguments !== undefined && existing?.raw_record?.arguments === undefined ? { arguments: innerPayload.arguments } : {}),
          }
        : {
            ...(innerPayload.args !== undefined ? { args: innerPayload.args } : {}),
            ...(innerPayload.arguments !== undefined ? { arguments: innerPayload.arguments } : {}),
            ...(innerPayload.result !== undefined ? { result: innerPayload.result } : {}),
            ...(innerPayload.data !== undefined ? { data: innerPayload.data } : {}),
          }),
      plugin_id: ev.plugin_id,
      version: generationUpgraded || !isOlderOutOfOrder ? ev.version : existing.version,
      tool: ev.tool_name,
      generation: generationUpgraded ? ev.generation : (existing ? Math.max(existing.generation, ev.generation) : ev.generation),
      plugin_status: nextPluginStatus,
    };

    const nextEntry = {
      session_id: ev.session_id,
      run_id: ev.run_id,
      activity_id: ev.activity_id,
      plugin_id: ev.plugin_id,
      version: generationUpgraded || !isOlderOutOfOrder ? ev.version : existing.version,
      tool_name: ev.tool_name,
      generation: generationUpgraded ? ev.generation : (existing ? Math.max(existing.generation, ev.generation) : ev.generation),
      type: activityType,
      title: (!isOlderOutOfOrder && typeof innerPayload.title === 'string' && innerPayload.title.trim())
        ? sanitizeBridgeMessage(innerPayload.title, { maxLen: 160 })
        : (existing?.title || defaultTitle),
      status: ACTIVITY_STATUS_SET.has(nextStatus) ? nextStatus : 'unknown',
      plugin_status: nextPluginStatus,
      summary: isOlderOutOfOrder ? (existing?.summary || candidateSummary) : (candidateSummary || existing?.summary),
      provider,
      started_at: startedAt,
      finished_at: finishedAt,
      duration_ms: durationMs,
      error: nextStatus === 'completed'
        ? undefined
        : (isOlderOutOfOrder ? (existing?.error || candidateError) : (candidateError || existing?.error)),
      gaps: Array.isArray(innerPayload.gaps)
        ? innerPayload.gaps.map(g => sanitizeBridgeMessage(String(g)))
        : existing?.gaps,
      raw_record: mergedRawRecord,
      highestSeq: incomingSeq !== null
        ? (existing?.highestSeq !== null && existing?.highestSeq !== undefined && !generationUpgraded
          ? Math.max(existing.highestSeq, incomingSeq)
          : incomingSeq)
        : (existing?.highestSeq ?? null),
      seenFrames: existing && !generationUpgraded ? existing.seenFrames : new Set(),
    };
    nextEntry.seenFrames.add(frameSignature);

    const prevPublic = existing ? JSON.stringify(cloneActivityRecord(existing)) : '';
    const nextPublic = JSON.stringify(cloneActivityRecord(nextEntry));
    records.set(corrKey, nextEntry);

    const changed = prevPublic !== nextPublic;
    if (changed) {
      forwardToCanonicalProjector(ev, nextEntry.status);
      syncDom();
    }

    return {
      accepted: true,
      deduped: false,
      out_of_order: isOlderOutOfOrder,
      cursor,
      changed,
      identity: buildStrictIdentityTuple(nextEntry),
      activity: cloneActivityRecord(nextEntry),
    };
  }

  /**
   * Replay a batch of frames (including duplicates and out-of-order frames).
   */
  function replay(frames = []) {
    if (!Array.isArray(frames)) return [];
    return frames.map(f => consume(f));
  }

  function settleMatching(predicate, targetUiStatus, targetPluginStatus, { error, summary, finishedAt } = {}) {
    let changed = false;
    for (const [key, entry] of records.entries()) {
      if (!predicate(entry)) continue;
      if (entry.status === 'running' || (entry.status === 'waiting_user' && targetUiStatus !== 'unknown')) {
        const updated = {
          ...entry,
          status: targetUiStatus,
          plugin_status: targetPluginStatus,
          ...(finishedAt !== undefined && entry.started_at !== undefined ? { finished_at: finishedAt } : {}),
          ...(error && !entry.error ? { error: sanitizeBridgeMessage(String(error)) } : {}),
          ...(summary && !entry.summary ? { summary: sanitizeBridgeMessage(String(summary)) } : {}),
          raw_record: {
            ...(entry.raw_record || {}),
            plugin_status: targetPluginStatus,
          },
        };
        records.set(key, updated);
        changed = true;
      }
    }
    if (changed) syncDom();
    return changed;
  }

  function cancelRun(runId, { sessionId = activeSessionId, reason = 'Operation cancelled', finishedAt } = {}) {
    if (!runId) return false;
    const rid = String(runId);
    const sid = sessionId ? String(sessionId) : '';
    if (sid) runTerminals.set(`${sid}::${rid}`, 'cancelled');
    internalProjector.settleRun(rid, 'cancelled', { sessionId: sid || undefined, error: reason, finishedAt });
    return settleMatching(
      entry => entry.run_id === rid && (!sid || entry.session_id === sid),
      'cancelled',
      'cancelled',
      { summary: reason, finishedAt },
    );
  }

  function failRun(runId, { sessionId = activeSessionId, error = 'Plugin execution failed', finishedAt } = {}) {
    if (!runId) return false;
    const rid = String(runId);
    const sid = sessionId ? String(sessionId) : '';
    if (sid) runTerminals.set(`${sid}::${rid}`, 'failed');
    internalProjector.settleRun(rid, 'failed', { sessionId: sid || undefined, error, finishedAt });
    return settleMatching(
      entry => entry.run_id === rid && (!sid || entry.session_id === sid),
      'failed',
      'failed',
      { error, finishedAt },
    );
  }

  function completeRun(runId, { sessionId = activeSessionId, finishedAt } = {}) {
    if (!runId) return false;
    const rid = String(runId);
    const sid = sessionId ? String(sessionId) : '';
    if (sid) runTerminals.set(`${sid}::${rid}`, 'completed');
    internalProjector.settleRun(rid, 'completed', { sessionId: sid || undefined, finishedAt });
    return settleMatching(
      entry => entry.run_id === rid && (!sid || entry.session_id === sid),
      'completed',
      'ok',
      { finishedAt },
    );
  }

  function reconcileUnknown(runId = '', { sessionId = activeSessionId, reason = 'Outcome unknown; awaiting reconciliation' } = {}) {
    const rid = runId ? String(runId) : '';
    const sid = sessionId ? String(sessionId) : '';
    if (rid && sid) {
      if (!runTerminals.has(`${sid}::${rid}`)) {
        runTerminals.set(`${sid}::${rid}`, 'unknown');
      }
    }
    internalProjector.settleRunningAsUnknown(rid || undefined, { sessionId: sid || undefined });
    return settleMatching(
      entry => (!rid || entry.run_id === rid) && (!sid || entry.session_id === sid),
      'unknown',
      'unknown',
      { summary: reason },
    );
  }

  function handleDisconnect({ sessionId = activeSessionId, runId = '', reason = 'Plugin event stream disconnected' } = {}) {
    return reconcileUnknown(runId, { sessionId, reason });
  }

  function revokePlugin(pluginId, { sessionId = activeSessionId, reason = 'Capability grant revoked' } = {}) {
    if (!pluginId) return false;
    const pid = String(pluginId);
    const sid = sessionId ? String(sessionId) : '';
    return settleMatching(
      entry => entry.plugin_id === pid && (!sid || entry.session_id === sid),
      'cancelled',
      'cancelled',
      { error: reason, summary: reason },
    );
  }

  async function pollEvents(httpClient, { sessionId = activeSessionId, runId = '', reconcileOnDisconnect = true } = {}) {
    if (typeof httpClient !== 'function') {
      throw new McpAppBridgeError('E_TRANSPORT_FAILURE', 'HTTP client required for pollEvents');
    }
    if (!isSafeApiUrl(eventsEndpoint)) {
      throw new McpAppBridgeError('E_BAD_MANIFEST', 'Plugin events endpoint must be a safe /api/ URL');
    }
    const params = new URLSearchParams();
    if (sessionId) params.set('session_id', String(sessionId));
    if (runId) params.set('run_id', String(runId));
    if (lastCursor) params.set('cursor', lastCursor);
    const url = params.toString() ? `${eventsEndpoint}?${params.toString()}` : eventsEndpoint;

    try {
      const response = await httpClient(url, { method: 'GET' });
      const frames = Array.isArray(response)
        ? response
        : Array.isArray(response?.events)
          ? response.events
          : Array.isArray(response?.items)
            ? response.items
            : [];
      const results = replay(frames);
      if (typeof response?.next_cursor === 'string' && response.next_cursor.trim()) {
        lastCursor = response.next_cursor.trim();
        seenCursors.add(lastCursor);
      } else if (typeof response?.cursor === 'string' && response.cursor.trim()) {
        lastCursor = response.cursor.trim();
        seenCursors.add(lastCursor);
      }
      if (response?.disconnected === true && reconcileOnDisconnect) {
        handleDisconnect({ sessionId, runId });
      }
      return { ok: true, cursor: lastCursor, results };
    } catch (err) {
      if (reconcileOnDisconnect) {
        handleDisconnect({
          sessionId,
          runId,
          reason: sanitizeBridgeMessage(err?.message || 'Event poll failed'),
        });
      }
      throw err;
    }
  }

  function getActivities(filterSessionId = activeSessionId, filterRunId = '') {
    const sid = filterSessionId ? String(filterSessionId) : '';
    const rid = filterRunId ? String(filterRunId) : '';
    const out = [];
    for (const entry of records.values()) {
      if (sid && entry.session_id !== sid) continue;
      if (rid && entry.run_id !== rid) continue;
      out.push(cloneActivityRecord(entry));
    }
    return out;
  }

  function getActivity(sessionIdArg, runIdArg, activityIdArg) {
    const key = JSON.stringify([String(sessionIdArg || ''), String(runIdArg || ''), String(activityIdArg || '')]);
    const entry = records.get(key);
    return entry ? cloneActivityRecord(entry) : null;
  }

  function getSpinnerCount() {
    const logicalRunning = [...records.values()].filter(
      entry => (!activeSessionId || entry.session_id === activeSessionId) && entry.status === 'running',
    ).length;
    if (mountedContainer) {
      return Math.max(logicalRunning, countRenderedSpinners(mountedContainer));
    }
    return logicalRunning;
  }

  function mount(nextContainer, nextRenderOptions = renderOptions) {
    if (mountedGroup) {
      try { mountedGroup.destroy?.(); } catch {}
      mountedGroup = null;
    }
    mountedContainer = nextContainer;
    if (mountedContainer) {
      mountedGroup = renderActivityGroup(getActivities(activeSessionId || undefined), mountedContainer, nextRenderOptions);
    }
    return () => {
      if (mountedGroup) {
        try { mountedGroup.destroy?.(); } catch {}
        mountedGroup = null;
      }
      mountedContainer = null;
    };
  }

  function setSessionId(nextSid) {
    activeSessionId = nextSid ? String(nextSid) : '';
    if (activeSessionId) internalProjector.setSessionId(activeSessionId);
    syncDom();
  }

  function dispose() {
    disposed = true;
    if (mountedGroup) {
      try { mountedGroup.destroy?.(); } catch {}
      mountedGroup = null;
    }
    mountedContainer = null;
    records.clear();
    runTerminals.clear();
    seenCursors.clear();
  }

  // Initial DOM sync if container was passed at creation
  if (mountedContainer) {
    mountedGroup = renderActivityGroup([], mountedContainer, renderOptions);
  }

  return {
    get cursor() { return lastCursor; },
    get sessionId() { return activeSessionId; },
    get projector() { return internalProjector; },
    setSessionId,
    consume,
    replay,
    pollEvents,
    cancelRun,
    failRun,
    completeRun,
    reconcileUnknown,
    handleDisconnect,
    revokePlugin,
    getActivities,
    getActivity,
    getSpinnerCount,
    mount,
    dispose,
  };
}
