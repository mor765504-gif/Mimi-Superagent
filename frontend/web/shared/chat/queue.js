import {chatError, terminalStatuses} from './session.js';
import {snapshotTurnContext} from './turn-context.js';

const VALID_MODES = new Set(['queue', 'interrupt']);

function extractQueueArray(payload) {
  if (Array.isArray(payload)) return payload;
  if (!payload || typeof payload !== 'object') return null;
  if (Array.isArray(payload.items)) return payload.items;
  if (Array.isArray(payload.queue)) return payload.queue;
  if (Array.isArray(payload.data)) return payload.data;
  return null;
}

function extractSingleQueueItem(payload) {
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return null;
  if (payload.item && typeof payload.item === 'object' && !Array.isArray(payload.item)) return payload.item;
  if (typeof payload.queue_id === 'string' && payload.queue_id) return payload;
  const list = extractQueueArray(payload);
  return list && list.length ? list[list.length - 1] : null;
}

function isUnmountedQueueRouteError(error) {
  return (
    (error?.status === 503 && error?.code === 'FEATURE_UNAVAILABLE') ||
    (error?.status === 404 && error?.code === 'NOT_FOUND') ||
    (error?.status === 405 && error?.code === 'METHOD_NOT_ALLOWED')
  );
}

function cloneItem(item) {
  return {
    queue_id: item.queue_id,
    request_key: item.request_key,
    session_id: item.session_id,
    text: item.text,
    attachments: Array.isArray(item.attachments) ? structuredClone(item.attachments) : [],
    mode: item.mode,
    status: item.status,
    created_at: item.created_at,
    persistence: item.persistence,
    quote: item.quote || '',
    seat_id: item.seat_id ?? null,
    expected_version: item.expected_version,
    group_id: item.group_id,
    group_expected_version: item.group_expected_version,
    view: item.view,
    materialToken: item.materialToken ?? null,
    turn_context: item.turn_context ? snapshotTurnContext(item.turn_context) : null,
    run_id: item.run_id ?? null,
    error: item.error ?? null,
  };
}

export function createChatQueue({
  api,
  emit = () => {},
  key = () => globalThis.crypto.randomUUID(),
  now = () => new Date().toISOString(),
  requireServerQueue = false,
} = {}) {
  const buckets = new Map();

  function bucket(sessionId) {
    const sid = String(sessionId || '').trim();
    if (!sid) throw chatError('SESSION_REQUIRED', 'Session ID required for chat queue');
    if (!buckets.has(sid)) {
      buckets.set(sid, {
        items: [],
        settled: new Map(),
        serverAvailable: null,
        draining: null,
      });
    }
    return buckets.get(sid);
  }

  function pendingForBucket(b) {
    return b.items
      .filter(x => x.status === 'queued' || x.status === 'dispatching')
      .map(cloneItem);
  }

  function notify(sessionId) {
    const b = bucket(sessionId);
    emit('chat:queue-changed', {
      session_id: sessionId,
      items: pendingForBucket(b),
      server_synced: b.serverAvailable === true,
    });
  }

  function mergeServerRows(sessionId, b, serverRows) {
    const existingByQueueId = new Map(b.items.map(x => [x.queue_id, x]));
    const existingByReqKey = new Map(b.items.filter(x => x.request_key).map(x => [x.request_key, x]));
    const merged = [];
    const seenQueueIds = new Set();

    for (const raw of serverRows) {
      if (!raw || typeof raw !== 'object' || !raw.queue_id) continue;
      const qid = String(raw.queue_id);
      if (seenQueueIds.has(qid)) continue;
      seenQueueIds.add(qid);
      const local = existingByQueueId.get(qid) || (raw.request_key ? existingByReqKey.get(String(raw.request_key)) : null);
      const mode = VALID_MODES.has(raw.mode) ? raw.mode : (local?.mode || 'queue');
      let status = ['queued', 'dispatched', 'cancelled', 'failed'].includes(raw.status)
        ? raw.status
        : (local?.status || 'queued');
      const settledStatus = b.settled.get(qid);
      if (settledStatus && status === 'queued') {
        status = settledStatus;
      } else if (local?.status === 'dispatching' && status === 'queued') {
        status = 'dispatching';
      } else if ((local?.status === 'dispatched' || local?.status === 'cancelled') && status === 'queued') {
        status = local.status;
      }
      if (status === 'dispatched' || status === 'cancelled') {
        b.settled.set(qid, status);
      }
      merged.push({
        queue_id: qid,
        request_key: String(raw.request_key || local?.request_key || qid),
        session_id: String(raw.session_id || sessionId),
        text: typeof raw.text === 'string' ? raw.text : (local?.text || ''),
        attachments: Array.isArray(raw.attachments) ? raw.attachments : (local?.attachments || []),
        mode,
        status,
        created_at: raw.created_at || local?.created_at || now(),
        persistence: 'server',
        quote: raw.quote ?? local?.quote ?? '',
        seat_id: raw.seat_id ?? local?.seat_id ?? null,
        expected_version: raw.expected_version ?? local?.expected_version,
        group_id: raw.group_id ?? local?.group_id,
        group_expected_version: raw.group_expected_version ?? local?.group_expected_version,
        view: local?.view,
        materialToken: local?.materialToken ?? null,
        turn_context: (raw.turn_context_snapshot || raw.turn_context)
          ? snapshotTurnContext(raw.turn_context_snapshot || raw.turn_context)
          : (local?.turn_context ? snapshotTurnContext(local.turn_context) : null),
        run_id: raw.run_id ?? local?.run_id ?? null,
        error: raw.error ?? local?.error ?? null,
      });
    }

    for (const local of b.items) {
      if ((local.persistence === 'local_ephemeral' || local.status === 'dispatching') &&
          (local.status === 'queued' || local.status === 'dispatching')) {
        if (!seenQueueIds.has(local.queue_id)) merged.push(local);
      }
    }

    b.items = merged;
  }

  async function sync(sessionId) {
    const b = bucket(sessionId);
    if (!api?.queueList) return pendingForBucket(b);
    try {
      const response = await api.queueList(sessionId);
      const rows = extractQueueArray(response);
      if (rows !== null) {
        b.serverAvailable = true;
        mergeServerRows(sessionId, b, rows);
        notify(sessionId);
      }
      return pendingForBucket(b);
    } catch (error) {
      if (!requireServerQueue && isUnmountedQueueRouteError(error)) {
        b.serverAvailable = false;
        return pendingForBucket(b);
      }
      throw error;
    }
  }

  async function enqueue({
    session_id,
    text = '',
    attachments = [],
    mode = 'queue',
    quote = '',
    seat_id = null,
    expected_version,
    group_id,
    group_expected_version,
    view,
    materialToken = null,
    turn_context = null,
    request_key = null,
  } = {}) {
    if (!VALID_MODES.has(mode)) {
      throw chatError('INVALID_QUEUE_MODE', `Queue only accepts 'queue' or 'interrupt' (got '${mode}')`);
    }
    const normalizedAttachments = Array.isArray(attachments) ? structuredClone(attachments) : [];
    const frozenTurnContext = turn_context ? snapshotTurnContext(turn_context) : null;
    if (!String(text || '').trim() && !normalizedAttachments.length) {
      throw chatError('EMPTY_MESSAGE', '请输入消息');
    }
    const b = bucket(session_id);
    const reqKey = request_key || key();
    const duplicate = b.items.find(x => x.request_key === reqKey && x.status !== 'cancelled');
    if (duplicate) return cloneItem(duplicate);

    const requestBody = {
      text: String(text ?? ''),
      attachments: normalizedAttachments,
      mode,
      request_key: reqKey,
      ...(quote ? {quote} : {}),
      ...(seat_id ? {seat_id, expected_version} : {}),
      ...(group_id ? {group_id, group_expected_version} : {}),
      ...(frozenTurnContext ? {turn_context: structuredClone(frozenTurnContext)} : {}),
    };

    let serverItem = null;
    let persistence = 'local_ephemeral';
    if (api?.queueAdd) {
      try {
        const res = await api.queueAdd(session_id, requestBody);
        const rows = extractQueueArray(res);
        serverItem = extractSingleQueueItem(res);
        if (serverItem) {
          b.serverAvailable = true;
          persistence = 'server';
          if (rows) mergeServerRows(session_id, b, rows);
        } else if (requireServerQueue) {
          throw chatError('QUEUE_RECEIPT_INVALID', '后端未返回有效的队列身份 queue_id');
        }
      } catch (error) {
        if (requireServerQueue || !isUnmountedQueueRouteError(error)) {
          throw error;
        }
        b.serverAvailable = false;
      }
    } else if (requireServerQueue) {
      throw chatError('QUEUE_UNAVAILABLE', '服务端队列接口未挂载');
    }

    const qid = serverItem?.queue_id ? String(serverItem.queue_id) : `local:${reqKey}`;
    let record = b.items.find(x => x.queue_id === qid);
    const serverSnapshot = serverItem?.turn_context_snapshot || serverItem?.turn_context || null;
    const fields = {
      queue_id: qid,
      request_key: reqKey,
      session_id: String(serverItem?.session_id || session_id),
      text: typeof serverItem?.text === 'string' ? serverItem.text : String(text ?? ''),
      attachments: Array.isArray(serverItem?.attachments) ? serverItem.attachments : normalizedAttachments,
      mode: VALID_MODES.has(serverItem?.mode) ? serverItem.mode : mode,
      status: ['queued', 'dispatched', 'cancelled'].includes(serverItem?.status) ? serverItem.status : 'queued',
      created_at: serverItem?.created_at || now(),
      persistence,
      quote: quote || '',
      seat_id: seat_id ?? null,
      expected_version,
      group_id,
      group_expected_version,
      view,
      materialToken,
      turn_context: frozenTurnContext || (serverSnapshot ? snapshotTurnContext(serverSnapshot) : null),
      run_id: null,
      error: null,
    };

    if (record) {
      Object.assign(record, fields);
    } else {
      record = fields;
      b.items.push(record);
    }
    notify(session_id);
    return cloneItem(record);
  }

  function promoteToInterrupt(sessionId, queueId) {
    const b = bucket(sessionId);
    const item = b.items.find(x => x.queue_id === String(queueId));
    if (!item) throw chatError('QUEUE_ITEM_NOT_FOUND', '待发送消息不存在');
    if (item.status !== 'queued') {
      throw chatError('QUEUE_ALREADY_DISPATCHED', '该消息已开始发送或已取消');
    }
    item.mode = 'interrupt';
    const idx = b.items.indexOf(item);
    if (idx > 0) {
      b.items.splice(idx, 1);
      const firstQueuedIdx = b.items.findIndex(x => x.status === 'queued');
      if (firstQueuedIdx < 0) b.items.push(item);
      else b.items.splice(firstQueuedIdx, 0, item);
    }
    notify(sessionId);
    return cloneItem(item);
  }

  async function cancel(sessionId, queueId, {request_key = null} = {}) {
    const b = bucket(sessionId);
    const item = b.items.find(x => x.queue_id === String(queueId));
    if (!item) throw chatError('QUEUE_ITEM_NOT_FOUND', '待发送消息不存在');
    if (item.status === 'cancelled') return cloneItem(item);
    if (item.status === 'dispatching' || item.status === 'dispatched') {
      throw chatError('QUEUE_ALREADY_DISPATCHED', '该消息已进入发送，请使用停止生成按钮');
    }
    if (item.persistence === 'server' && api?.queueRemove) {
      try {
        const res = await api.queueRemove(sessionId, item.queue_id, {
          request_key: request_key || item.request_key,
          reason: 'cancelled',
        });
        if (res?.status === 'dispatched') {
          item.status = 'dispatched';
          notify(sessionId);
          throw chatError('QUEUE_ALREADY_DISPATCHED', '服务端已派发该消息，无法作为待发项撤销');
        }
      } catch (error) {
        if (error?.code === 'QUEUE_ALREADY_DISPATCHED') throw error;
        if (error?.status === 409 && /dispatch/i.test(String(error?.message || ''))) {
          item.status = 'dispatched';
          notify(sessionId);
          throw chatError('QUEUE_ALREADY_DISPATCHED', error.message);
        }
        if (requireServerQueue || !isUnmountedQueueRouteError(error)) {
          throw error;
        }
      }
    }
    item.status = 'cancelled';
    b.settled.set(item.queue_id, 'cancelled');
    notify(sessionId);
    return cloneItem(item);
  }

  function markDispatching(sessionId, queueId) {
    const b = bucket(sessionId);
    const item = b.items.find(x => x.queue_id === String(queueId));
    if (!item || item.status !== 'queued') return null;
    item.status = 'dispatching';
    notify(sessionId);
    return cloneItem(item);
  }

  async function markDispatched(sessionId, queueId, runId = null) {
    const b = bucket(sessionId);
    const item = b.items.find(x => x.queue_id === String(queueId));
    b.settled.set(String(queueId), 'dispatched');
    if (!item) return null;
    item.status = 'dispatched';
    if (runId) item.run_id = runId;
    notify(sessionId);
    if (item.persistence === 'server' && api?.queueRemove) {
      await api.queueRemove(sessionId, item.queue_id, {
        request_key: item.request_key,
        status: 'dispatched',
        ...(runId ? {run_id: runId} : {}),
      }).catch(() => {});
    }
    return cloneItem(item);
  }

  function markFailed(sessionId, queueId, error) {
    const b = bucket(sessionId);
    const item = b.items.find(x => x.queue_id === String(queueId));
    if (!item) return null;
    item.status = 'failed';
    item.error = error?.message || String(error || 'Queue dispatch failed');
    notify(sessionId);
    return cloneItem(item);
  }

  function canSessionAcceptNext(session) {
    if (!session || session.pending) return false;
    return session.status === 'idle' || terminalStatuses.has(session.status);
  }

  async function drain(sessionId, {getSession, dispatchItem, onItemClaimed, onIdle}) {
    const b = bucket(sessionId);
    if (b.draining) {
      onIdle?.();
      return b.draining;
    }
    const loop = (async () => {
      const results = [];
      while (true) {
        const session = getSession(sessionId);
        if (!canSessionAcceptNext(session)) {
          onIdle?.();
          break;
        }
        if (b.serverAvailable !== false && b.items.some(x => x.persistence === 'server' && x.status === 'queued')) {
          await sync(sessionId).catch(() => {});
          if (!canSessionAcceptNext(getSession(sessionId))) {
            onIdle?.();
            break;
          }
        }
        const next = b.items.find(x => x.status === 'queued');
        if (!next) {
          onIdle?.();
          break;
        }
        const claimed = markDispatching(sessionId, next.queue_id);
        if (!claimed) continue;
        const turnFlight = Promise.resolve().then(() => dispatchItem(claimed));
        onItemClaimed?.(claimed);
        try {
          const out = await turnFlight;
          if (b.items.find(x => x.queue_id === claimed.queue_id)?.status === 'dispatching') {
            await markDispatched(sessionId, claimed.queue_id, out?.run_id || null);
          }
          results.push(out);
        } catch (error) {
          markFailed(sessionId, claimed.queue_id, error);
          break;
        }
      }
      return results;
    })().finally(() => {
      if (b.draining === loop) b.draining = null;
    });
    b.draining = loop;
    return loop;
  }

  function clear(sessionId = null) {
    if (sessionId != null) {
      buckets.delete(String(sessionId));
      return;
    }
    buckets.clear();
  }

  return {
    pending: sessionId => (buckets.has(String(sessionId)) ? pendingForBucket(buckets.get(String(sessionId))) : []),
    all: sessionId => (buckets.has(String(sessionId)) ? buckets.get(String(sessionId)).items.map(cloneItem) : []),
    isServerSynced: sessionId => buckets.get(String(sessionId))?.serverAvailable === true,
    sync,
    enqueue,
    promoteToInterrupt,
    cancel,
    markDispatching,
    markDispatched,
    markFailed,
    canSessionAcceptNext,
    drain,
    clear,
  };
}
