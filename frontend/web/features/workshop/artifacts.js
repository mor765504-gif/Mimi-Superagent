// Workshop Artifact Follow-up Producer (V17M-W05).
// Converts verified Workshop / MaterialRef / ResultCapsule artifacts into
// canonical v17m-turn-context/1 objects (preserving real version & checksum),
// attaches removable composer chips without duplicating raw prompt_hint text,
// and submits genuine artifact follow-up turns through the unified send/queue path.

import {
  isRawHostPath,
  normalizeArtifactRecord,
  normalizeSha256Hex,
} from '../../shared/workshop/artifacts.js';
import {
  buildTurnContext,
  classifyTurnContextError,
  createComposerChip,
  looksLikeHostPath,
  normalizeChecksum,
  snapshotTurnContext,
} from '../../shared/chat/turn-context.js';
import { chatError } from '../../shared/chat/session.js';

function isEnglish(doc = globalThis.document) {
  return (doc?.documentElement?.lang || '').startsWith('en');
}

function tr(doc, zh, en) {
  return isEnglish(doc) ? en : zh;
}

function canonicalTurnVersion(meta, normalized) {
  const stripRevPrefix = value => {
    const text = String(value ?? '').trim();
    if (!text) return null;
    if (/^r(?:[0-9]+|[0-9a-f]{40}|[0-9a-f]{64})$/i.test(text)) {
      return text.slice(1);
    }
    return text;
  };
  if (meta?.version != null && String(meta.version).trim()) {
    const raw = String(meta.version).trim();
    if (meta?.material_ref?.revision != null && stripRevPrefix(raw) === String(meta.material_ref.revision).trim()) {
      return String(meta.material_ref.revision).trim();
    }
    return raw;
  }
  if (meta?.material_ref?.revision != null && String(meta.material_ref.revision).trim()) {
    return String(meta.material_ref.revision).trim();
  }
  if (meta?.revision != null && String(meta.revision).trim()) {
    return String(meta.revision).trim();
  }
  if (normalized?.material_ref?.revision != null && String(normalized.material_ref.revision).trim()) {
    return String(normalized.material_ref.revision).trim();
  }
  return stripRevPrefix(normalized?.version);
}

export function artifactToTurnObject(meta = {}, { strict = true } = {}) {
  if (!meta || typeof meta !== 'object') {
    if (strict) throw Object.assign(chatError('INVALID_TURN_CONTEXT', 'Artifact metadata is required'), { status: 400 });
    return null;
  }
  const rawName = meta.name || meta.title || meta.material_ref?.original_name || '';
  const rawRef = meta.output_ref || meta.ref || meta.ref_id || meta.material_id || meta.material_ref?.material_id || '';
  if (
    isRawHostPath(rawRef) ||
    looksLikeHostPath(rawRef) ||
    isRawHostPath(meta.path) ||
    isRawHostPath(meta.file_path)
  ) {
    if (strict) {
      throw Object.assign(
        chatError('TURN_CONTEXT_FORGED_PATH', 'Artifact reference cannot use a raw host filesystem path'),
        { status: 400 },
      );
    }
    return null;
  }

  const normalized = normalizeArtifactRecord(meta);
  if (strict && normalized.has_raw_host_path) {
    throw Object.assign(
      chatError('TURN_CONTEXT_FORGED_PATH', 'Artifact metadata contains a forbidden host path'),
      { status: 400 },
    );
  }
  if (strict && normalized.status === 'missing') {
    throw Object.assign(
      chatError('TURN_CONTEXT_OBJECT_NOT_FOUND', 'Artifact is missing or unavailable'),
      { status: 404 },
    );
  }

  const refId = String(
    normalized.output_ref || normalized.ref || normalized.material_id || rawRef || '',
  ).trim();
  if (!refId || looksLikeHostPath(refId)) {
    if (strict) {
      throw Object.assign(
        chatError('INVALID_TURN_CONTEXT', 'Artifact requires a canonical ref_id'),
        { status: 400 },
      );
    }
    return null;
  }

  const version = canonicalTurnVersion(meta, normalized);
  const shaHex = normalizeSha256Hex(meta.checksum ?? meta.sha256 ?? normalized.sha256 ?? null);
  const checksum = normalizeChecksum(shaHex);
  const title = String(normalized.name || rawName || '').trim() || null;

  return {
    kind: 'artifact',
    ref_id: refId,
    ...(version ? { version } : {}),
    ...(checksum ? { checksum } : {}),
    ...(title ? { title } : {}),
  };
}

export function buildArtifactFollowupDetail(meta = {}, { doc = globalThis.document, session_id = null, message_id = null, branch_path = null, request_key = null } = {}) {
  const turnObj = artifactToTurnObject(meta, { strict: true });
  const sid = String(meta.session_id || session_id || '').trim();
  const mid = meta.message_id != null ? String(meta.message_id) : (message_id != null ? String(message_id) : '');
  const reqKey = request_key || meta.request_key || JSON.stringify([
    sid,
    mid,
    turnObj.ref_id,
    turnObj.version || '',
    turnObj.checksum || '',
  ]);
  const title = turnObj.title || turnObj.ref_id;
  const verSuffix = turnObj.version ? ` @${turnObj.version}` : '';
  const defaultPrompt = tr(
    doc,
    `继续处理产物「${title}${verSuffix}」`,
    `Continue working with artifact "${title}${verSuffix}"`,
  );
  return {
    attach_chip_only: true,
    prompt_hint: '',
    default_message: defaultPrompt,
    selected_refs: [turnObj.ref_id],
    entity: title,
    request_key: reqKey,
    session_id: sid,
    message_id: mid,
    ...(branch_path || meta.branch_path ? { branch_path: String(branch_path || meta.branch_path) } : {}),
    turn_object: turnObj,
    artifact: {
      ref: meta.ref || turnObj.ref_id,
      output_ref: meta.output_ref || turnObj.ref_id,
      material_id: meta.material_id || null,
      name: title,
      version: turnObj.version || null,
      sha256: turnObj.checksum ? turnObj.checksum.replace(/^sha256:/, '') : null,
      checksum: turnObj.checksum || null,
      status: meta.status || 'verified',
    },
  };
}

export async function buildArtifactFollowupContext(meta, ctx = null, {
  session = null,
  session_id = null,
  branch_path = null,
  mode = null,
  request_key = null,
  extraObjects = [],
  controlTargets = [],
  origin = null,
  port = null,
  flushControls = true,
} = {}) {
  const artifactObj = artifactToTurnObject(meta, { strict: true });
  const sid = session_id || meta?.session_id || session?.session_id || null;
  const effectiveMode = mode || 'normal';
  const objects = [artifactObj, ...(Array.isArray(extraObjects) ? extraObjects : [])];
  return buildTurnContext({
    ctx,
    session,
    session_id: sid,
    branch_path: branch_path || meta?.branch_path || session?.active_branch_id || null,
    mode: effectiveMode,
    request_key,
    objects,
    controlTargets,
    origin,
    port,
    flushControls,
    strictObjects: true,
  });
}

export async function attachArtifactFollowup(ctx, meta, {
  session_id = null,
  branch_path = null,
  request_key = null,
} = {}) {
  const doc = ctx?.root?.ownerDocument || globalThis.document;
  const detail = buildArtifactFollowupDetail(meta, { doc, session_id, branch_path, request_key });
  const chip = createComposerChip(detail.turn_object, {
    session_id: detail.session_id || null,
    branch_path: detail.branch_path || null,
    strict: true,
  });
  if (typeof ctx?.dispatch === 'function') {
    try {
      const attached = await ctx.dispatch('chat:attach-object', {
        session_id: detail.session_id || undefined,
        branch_path: detail.branch_path || undefined,
        object: chip,
        request_key: detail.request_key,
      });
      return { attached: true, chip: attached?.chip || chip, detail };
    } catch (error) {
      if (error?.code !== 'FEATURE_UNAVAILABLE') {
        const classified = classifyTurnContextError(error, doc);
        ctx?.ui?.toast?.(classified.message);
        throw error;
      }
    }
  }
  ctx?.emit?.('mimi:evidence-followup', detail);
  return { attached: true, chip, detail };
}

export async function submitArtifactFollowup(ctx, meta, {
  text = '',
  mode = null,
  turn_mode = null,
  view = null,
  session_id = null,
  branch_path = null,
  request_key = null,
  extraObjects = [],
  port = null,
} = {}) {
  const doc = ctx?.root?.ownerDocument || globalThis.document;
  const detail = buildArtifactFollowupDetail(meta, { doc, session_id, branch_path, request_key });
  const messageText = String(text || '').trim() || detail.default_message;
  const extra = [detail.turn_object, ...(Array.isArray(extraObjects) ? extraObjects : [])];
  const action = mode === 'interrupt' ? 'chat:interrupt' : mode === 'steer' ? 'chat:steer' : 'chat:send';

  if (typeof ctx?.dispatch !== 'function') {
    const tc = await buildArtifactFollowupContext(meta, ctx, {
      session_id: detail.session_id || null,
      branch_path: detail.branch_path || null,
      mode: turn_mode || 'normal',
      request_key: detail.request_key,
      extraObjects,
      port,
    });
    return {
      status: 'prepared',
      message: messageText,
      turn_context: snapshotTurnContext(tc),
      detail,
    };
  }

  try {
    return await ctx.dispatch(action, {
      ...(view ? { view } : {}),
      value: messageText,
      ...(mode ? { mode } : {}),
      ...(turn_mode ? { turn_mode } : {}),
      ...(detail.branch_path ? { branch_path: detail.branch_path } : {}),
      request_key: detail.request_key,
      objects: extra,
      from_artifact_followup: true,
    });
  } catch (error) {
    const classified = classifyTurnContextError(error, doc);
    ctx?.ui?.toast?.(classified.message);
    throw error;
  }
}

export function createWorkshopArtifactFollowup(ctx) {
  const seenKeys = new Set();
  return {
    artifactToTurnObject,
    buildDetail: (meta, opts = {}) =>
      buildArtifactFollowupDetail(meta, { doc: ctx?.root?.ownerDocument, ...opts }),
    buildContext: (meta, opts = {}) => buildArtifactFollowupContext(meta, ctx, opts),
    attach: (meta, opts = {}) => attachArtifactFollowup(ctx, meta, opts),
    submit: async (meta, opts = {}) => {
      const detail = buildArtifactFollowupDetail(meta, {
        doc: ctx?.root?.ownerDocument,
        session_id: opts.session_id,
        branch_path: opts.branch_path,
        request_key: opts.request_key,
      });
      const dedupeKey = JSON.stringify([detail.session_id, detail.request_key, opts.text || '']);
      if (seenKeys.has(dedupeKey)) {
        return { deduplicated: true, request_key: detail.request_key, detail };
      }
      seenKeys.add(dedupeKey);
      try {
        return await submitArtifactFollowup(ctx, meta, { ...opts, request_key: detail.request_key });
      } catch (error) {
        seenKeys.delete(dedupeKey);
        throw error;
      }
    },
    clearDedupe: () => seenKeys.clear(),
  };
}
