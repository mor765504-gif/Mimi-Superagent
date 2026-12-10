// Canonical client-side v17m-turn-context/1 builder & object chip helpers (S3 / W05).
// Strictly mirrors frontend/server/features/target_role/turn_context.py wire rules
// and consumes W07's read-only getBlockState / flushPendingControlState port.

import { chatError } from './session.js';
import { getRenderer } from '../../features/gu_renderer/feature.js';

export const TURN_CONTEXT_SCHEMA_VERSION = 'v17m-turn-context/1';
export const ALLOWED_TURN_MODES = new Set(['normal', 'brainstorm', 'study']);
export const ALLOWED_OBJECT_KINDS = new Set([
  'material',
  'artifact',
  'source',
  'control_state',
  'plugin_tool',
  'agent_result',
]);

const SHA256_RE = /^(?:sha256:)?([0-9a-fA-F]{64})$/;
const WIN_DRIVE_RE = /^[A-Za-z]:[/\\]/;
const TRAVERSAL_RE = /(?:^|[/\\])\.\.(?:[/\\]|$)/;
const MAX_OBJECTS = 64;

function hasControlChars(value) {
  for (let i = 0; i < value.length; i++) {
    const code = value.charCodeAt(i);
    if (code < 32 || code === 127) return true;
  }
  return false;
}

export function looksLikeHostPath(value) {
  if (typeof value !== 'string') return false;
  const trimmed = value.trim();
  if (!trimmed) return false;
  const lower = trimmed.toLowerCase();
  if (
    lower.startsWith('file://') ||
    lower.startsWith('file:/') ||
    lower.startsWith('javascript:') ||
    lower.startsWith('data:')
  ) {
    return true;
  }
  if (
    trimmed.startsWith('/') ||
    trimmed.startsWith('\\') ||
    trimmed.startsWith('~/') ||
    trimmed.startsWith('~\\') ||
    trimmed === '~'
  ) {
    return true;
  }
  if (WIN_DRIVE_RE.test(trimmed)) return true;
  if (TRAVERSAL_RE.test(trimmed)) return true;
  if (trimmed.includes('\0') || trimmed.includes('\\')) return true;
  return false;
}

export function normalizeChecksum(value) {
  if (value == null) return null;
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  if (!trimmed) return null;
  const m = trimmed.match(SHA256_RE);
  if (!m) return null;
  return `sha256:${m[1].toLowerCase()}`;
}

export function normalizeSourceUrl(value) {
  if (value == null) return null;
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  if (!trimmed || trimmed.length > 2048 || hasControlChars(trimmed) || looksLikeHostPath(trimmed)) {
    return null;
  }
  try {
    const parsed = new URL(trimmed);
    if ((parsed.protocol !== 'http:' && parsed.protocol !== 'https:') || !parsed.host || parsed.username || parsed.password) {
      return null;
    }
    return trimmed;
  } catch {
    return null;
  }
}

export function normalizeTurnMode(mode, { strict = false } = {}) {
  if (mode == null || mode === '') return 'normal';
  const cleaned = String(mode).trim().toLowerCase();
  if (ALLOWED_TURN_MODES.has(cleaned)) return cleaned;
  if (strict) {
    throw Object.assign(
      chatError('INVALID_TURN_MODE', `Unsupported turn mode: ${mode}`),
      { status: 400 },
    );
  }
  return 'normal';
}

function cleanOptionalString(value, { maxLen = 2048, forbidHostPath = true } = {}) {
  if (value == null) return null;
  const str = typeof value === 'number' && Number.isSafeInteger(value) ? String(value) : value;
  if (typeof str !== 'string') return null;
  const trimmed = str.trim();
  if (!trimmed || trimmed.length > maxLen || hasControlChars(trimmed)) return null;
  if (forbidHostPath && looksLikeHostPath(trimmed)) return null;
  return trimmed;
}

export function parseControlRef(refId) {
  if (typeof refId !== 'string') return null;
  const idx = refId.indexOf(':');
  if (idx <= 0 || idx >= refId.length - 1) return null;
  const message_id = refId.slice(0, idx).trim();
  const block_id = refId.slice(idx + 1).trim();
  if (!message_id || !block_id) return null;
  return { message_id, block_id };
}

export function normalizeTurnObject(raw, { strict = false } = {}) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    if (strict) throw Object.assign(chatError('INVALID_TURN_CONTEXT', 'Turn object must be an object'), { status: 400 });
    return null;
  }
  const kind = typeof raw.kind === 'string' ? raw.kind.trim() : '';
  if (!ALLOWED_OBJECT_KINDS.has(kind)) {
    if (strict) throw Object.assign(chatError('INVALID_TURN_CONTEXT', `Invalid turn object kind: ${kind}`), { status: 400 });
    return null;
  }
  const rawRef = raw.ref_id ?? raw.ref ?? raw.output_ref ?? raw.request_key ?? raw.material_id ?? raw.id;
  if (typeof rawRef === 'string' && looksLikeHostPath(rawRef)) {
    if (strict) {
      throw Object.assign(
        chatError('TURN_CONTEXT_FORGED_PATH', 'Object reference cannot be a host filesystem path'),
        { status: 400 },
      );
    }
    return null;
  }
  const ref_id = cleanOptionalString(rawRef, { maxLen: 2048, forbidHostPath: true });
  if (!ref_id) {
    if (strict) throw Object.assign(chatError('INVALID_TURN_CONTEXT', 'Turn object requires a valid ref_id'), { status: 400 });
    return null;
  }

  const out = { kind, ref_id };

  const rawVer = raw.version ?? raw.revision;
  if (rawVer != null && rawVer !== '') {
    if (typeof rawVer === 'string' && looksLikeHostPath(rawVer)) {
      if (strict) {
        throw Object.assign(
          chatError('TURN_CONTEXT_FORGED_PATH', 'Object version cannot contain a host filesystem path'),
          { status: 400 },
        );
      }
    } else {
      const ver = cleanOptionalString(rawVer, { maxLen: 256, forbidHostPath: true });
      if (ver) {
        if (kind === 'control_state' && !/^(?:0|[1-9][0-9]*)$/.test(ver)) {
          if (strict) {
            throw Object.assign(
              chatError('INVALID_TURN_CONTEXT', 'control_state version must be a non-negative integer string'),
              { status: 400 },
            );
          }
        } else {
          out.version = ver;
        }
      }
    }
  }

  const checksum = normalizeChecksum(raw.checksum ?? raw.sha256);
  if (checksum) out.checksum = checksum;

  const title = cleanOptionalString(raw.title ?? raw.name ?? raw.original_name ?? raw.label, {
    maxLen: 512,
    forbidHostPath: false,
  });
  if (title) out.title = title;

  const rawUrl = raw.source_url ?? raw.url;
  if (rawUrl != null && String(rawUrl).trim() !== '') {
    if (typeof rawUrl === 'string' && looksLikeHostPath(rawUrl) && strict) {
      throw Object.assign(
        chatError('TURN_CONTEXT_FORGED_PATH', 'source_url cannot reference a local host path'),
        { status: 400 },
      );
    }
    const source_url = normalizeSourceUrl(rawUrl);
    if (source_url) out.source_url = source_url;
    else if (strict) {
      throw Object.assign(
        chatError('INVALID_TURN_CONTEXT', 'source_url must be a valid http(s) URL'),
        { status: 400 },
      );
    }
  }

  return out;
}

export function chipIdFor(obj) {
  if (!obj) return '';
  const kind = obj.kind || 'object';
  const ref = obj.ref_id || '';
  const ver = obj.version ? `@${obj.version}` : '';
  return `${kind}:${ref}${ver}`;
}

export function createComposerChip(raw, { session_id = null, branch_path = null, strict = false } = {}) {
  const wire = normalizeTurnObject(raw, { strict });
  if (!wire) return null;
  const parsedCtrl = wire.kind === 'control_state' ? parseControlRef(wire.ref_id) : null;
  const chip = {
    ...wire,
    chip_id: raw.chip_id || chipIdFor(wire),
    removable: raw.removable !== false,
    ...(session_id || raw.session_id ? { session_id: String(raw.session_id || session_id) } : {}),
    ...(branch_path || raw.branch_path ? { branch_path: String(raw.branch_path || branch_path) } : {}),
    ...(raw.source_origin ? { source_origin: String(raw.source_origin) } : {}),
  };
  if (wire.kind === 'control_state') {
    const mid = raw.message_id ?? parsedCtrl?.message_id ?? null;
    const bid = raw.block_id ?? parsedCtrl?.block_id ?? null;
    if (mid != null) chip.message_id = String(mid);
    if (bid != null) chip.block_id = String(bid);
    if (Number.isInteger(raw.state_revision) && raw.state_revision >= 0) {
      chip.state_revision = raw.state_revision;
    } else if (wire.version != null && /^\d+$/.test(wire.version)) {
      chip.state_revision = Number(wire.version);
    }
    if (Number.isInteger(raw.content_generation) && raw.content_generation >= 0) {
      chip.content_generation = raw.content_generation;
    }
    if (typeof raw.pending === 'boolean') chip.pending = raw.pending;
    if (raw.summary_text) chip.summary_text = String(raw.summary_text);
  }
  return chip;
}

export function chipToWireObject(chip) {
  return normalizeTurnObject(chip, { strict: false });
}

export function extractObjectsFromFollowup(detail, { session_id = null, branch_path = null } = {}) {
  if (!detail || typeof detail !== 'object') return [];
  const sid = detail.session_id || session_id || null;
  const branch = detail.branch_path || branch_path || null;
  const out = [];
  const seen = new Set();

  const pushChip = raw => {
    const chip = createComposerChip(raw, { session_id: sid, branch_path: branch });
    if (!chip) return;
    if (seen.has(chip.chip_id)) return;
    seen.add(chip.chip_id);
    out.push(chip);
  };

  if (Array.isArray(detail.objects)) {
    for (const item of detail.objects) pushChip(item);
  }
  if (detail.turn_object && typeof detail.turn_object === 'object') {
    pushChip(detail.turn_object);
  }
  if (detail.artifact && typeof detail.artifact === 'object') {
    const a = detail.artifact;
    const refId = a.output_ref || a.ref || a.material_id || a.ref_id || detail.selected_refs?.[0] || null;
    if (refId) {
      pushChip({
        kind: 'artifact',
        ref_id: refId,
        version: a.version ?? null,
        checksum: a.checksum ?? a.sha256 ?? null,
        title: a.title || a.name || detail.entity || null,
        session_id: a.session_id || sid,
        branch_path: a.branch_path || branch,
        source_origin: 'artifact_followup',
      });
    }
  }
  if (detail.material && typeof detail.material === 'object') {
    const m = detail.material;
    const matRef = m.material_ref || {};
    const refId = m.ref_id || m.request_key || m.material_id || matRef.material_id || null;
    if (refId) {
      pushChip({
        kind: 'material',
        ref_id: refId,
        version: m.version ?? matRef.revision ?? null,
        checksum: m.checksum ?? m.sha256 ?? matRef.sha256 ?? null,
        title: m.title || m.name || matRef.original_name || detail.entity || null,
        session_id: m.session_id || sid,
        branch_path: m.branch_path || branch,
        source_origin: 'material_followup',
      });
    }
  }
  if (detail.agent_result && typeof detail.agent_result === 'object') {
    const ar = detail.agent_result;
    const refId = ar.ref_id || ar.result_ref || ar.execution_id || ar.run_id || null;
    if (refId) {
      pushChip({
        kind: 'agent_result',
        ref_id: refId,
        version: ar.version ?? null,
        checksum: ar.checksum ?? ar.sha256 ?? null,
        title: ar.title || ar.summary || detail.entity || null,
        session_id: ar.session_id || sid,
        branch_path: ar.branch_path || branch,
        source_origin: 'agent_result_followup',
      });
    }
  }
  if (detail.control_state && typeof detail.control_state === 'object') {
    const cs = detail.control_state;
    const refId = cs.ref_id || (cs.message_id && cs.block_id ? `${cs.message_id}:${cs.block_id}` : null);
    if (refId) {
      pushChip({
        kind: 'control_state',
        ref_id: refId,
        version: cs.version ?? cs.state_revision ?? null,
        title: cs.title || null,
        message_id: cs.message_id,
        block_id: cs.block_id,
        state_revision: cs.state_revision,
        content_generation: cs.content_generation,
        session_id: cs.session_id || sid,
        branch_path: cs.branch_path || branch,
        source_origin: 'control_followup',
      });
    }
  }
  if (Array.isArray(detail.sources)) {
    for (const src of detail.sources) {
      if (!src || typeof src !== 'object') continue;
      const refId = src.ref_id || src.ref || src.id || null;
      if (!refId) continue;
      pushChip({
        kind: 'source',
        ref_id: refId,
        title: src.title || src.name || detail.entity || refId,
        source_url: src.source_url || src.url || null,
        session_id: src.session_id || sid,
        branch_path: src.branch_path || branch,
        source_origin: 'source_followup',
      });
    }
  } else if (detail.source && typeof detail.source === 'object') {
    const src = detail.source;
    const refId = src.ref_id || src.ref || src.id || null;
    if (refId) {
      pushChip({
        kind: 'source',
        ref_id: refId,
        title: src.title || src.name || detail.entity || refId,
        source_url: src.source_url || src.url || null,
        session_id: src.session_id || sid,
        branch_path: src.branch_path || branch,
        source_origin: 'source_followup',
      });
    }
  } else if (!detail.artifact && !detail.material && Array.isArray(detail.selected_refs) && detail.selected_refs.length) {
    for (const ref of detail.selected_refs) {
      if (typeof ref !== 'string' || !ref.trim()) continue;
      pushChip({
        kind: 'source',
        ref_id: ref.trim(),
        title: detail.title || detail.entity || ref.trim(),
        source_url: detail.source_url || detail.url || null,
        session_id: sid,
        branch_path: branch,
        source_origin: 'evidence_followup',
      });
    }
  }

  return out;
}

function deepFreeze(value) {
  if (value && typeof value === 'object' && !Object.isFrozen(value)) {
    Object.values(value).forEach(deepFreeze);
    Object.freeze(value);
  }
  return value;
}

export function snapshotTurnContext(tc) {
  if (!tc || typeof tc !== 'object') return null;
  return deepFreeze(structuredClone(tc));
}

export function resolveControlPort(ctx, explicitPort = null) {
  if (explicitPort && typeof explicitPort.getBlockState === 'function') {
    return {
      getBlockState: (mid, bid, opts) => explicitPort.getBlockState(mid, bid, opts),
      flushPendingControlState: typeof explicitPort.flushPendingControlState === 'function'
        ? (mid, bid, opts) => explicitPort.flushPendingControlState(mid, bid, opts)
        : async (mid, bid, opts) => explicitPort.getBlockState(mid, bid, opts),
      store: explicitPort.store || explicitPort,
    };
  }
  const protoGet = ctx?.prototype?.get?.('getBlockState');
  const protoFlush = ctx?.prototype?.get?.('flushPendingControlState');
  const mountedStore = ctx ? getRenderer(ctx) : null;
  if (mountedStore && typeof mountedStore.getBlockState === 'function') {
    return {
      getBlockState: (mid, bid, opts) => mountedStore.getBlockState(mid, bid, opts),
      flushPendingControlState: typeof mountedStore.flushPendingControlState === 'function'
        ? (mid, bid, opts) => mountedStore.flushPendingControlState(mid, bid, opts)
        : async (mid, bid, opts) => mountedStore.getBlockState(mid, bid, opts),
      store: mountedStore,
    };
  }
  if (typeof protoGet === 'function') {
    return {
      getBlockState: (mid, bid, opts) => protoGet(mid, bid, opts),
      flushPendingControlState: typeof protoFlush === 'function'
        ? (mid, bid, opts) => protoFlush(mid, bid, opts)
        : async (mid, bid, opts) => protoGet(mid, bid, opts),
      store: null,
    };
  }
  return null;
}

export async function buildTurnContext({
  ctx = null,
  session = null,
  session_id = null,
  branch_path = null,
  mode = 'normal',
  request_key = null,
  objects = [],
  controlTargets = [],
  origin = null,
  port = null,
  flushControls = true,
  strictObjects = false,
} = {}) {
  const sid = cleanOptionalString(session_id || origin?.session_id || session?.session_id, {
    maxLen: 2048,
    forbidHostPath: true,
  });
  const activeBranch = cleanOptionalString(
    branch_path || origin?.branch_path || session?.active_branch_id || 'main',
    { maxLen: 512, forbidHostPath: true },
  );
  const normalizedMode = normalizeTurnMode(mode);
  const controlPort = resolveControlPort(ctx, port);

  // Separate explicit non-control objects from control_state targets.
  const wireObjects = [];
  const seenObjects = new Set();
  const controlTargetMap = new Map(); // "mid:bid" -> { message_id, block_id, title, content_generation, expected_state_revision, explicit }

  const registerControlTarget = (entry) => {
    if (!entry?.message_id || !entry?.block_id) return;
    const mid = String(entry.message_id).trim();
    const bid = String(entry.block_id).trim();
    if (!mid || !bid) return;
    const k = `${mid}:${bid}`;
    const prev = controlTargetMap.get(k);
    controlTargetMap.set(k, {
      message_id: mid,
      block_id: bid,
      title: entry.title || prev?.title || null,
      content_generation: Number.isInteger(entry.content_generation)
        ? entry.content_generation
        : (prev?.content_generation ?? null),
      expected_state_revision: Number.isInteger(entry.expected_state_revision)
        ? entry.expected_state_revision
        : (prev?.expected_state_revision ?? null),
      explicit: Boolean(entry.explicit || prev?.explicit),
    });
  };

  if (origin?.message_id != null && origin?.block_id != null) {
    registerControlTarget({
      message_id: origin.message_id,
      block_id: origin.block_id,
      content_generation: origin.content_generation,
      expected_state_revision: origin.expected_state_revision,
      explicit: true,
    });
  }

  for (const item of objects || []) {
    const norm = normalizeTurnObject(item, { strict: strictObjects });
    if (!norm) continue;
    if (norm.kind === 'control_state') {
      const parsed = parseControlRef(norm.ref_id) || (
        item?.message_id && item?.block_id
          ? { message_id: String(item.message_id), block_id: String(item.block_id) }
          : null
      );
      if (parsed) {
        registerControlTarget({
          message_id: parsed.message_id,
          block_id: parsed.block_id,
          title: norm.title || null,
          content_generation: item?.content_generation,
          expected_state_revision: norm.version != null && /^\d+$/.test(norm.version)
            ? Number(norm.version)
            : item?.state_revision,
          explicit: true,
        });
      }
      continue;
    }
    const dedupe = chipIdFor(norm);
    if (seenObjects.has(dedupe)) continue;
    if (wireObjects.length >= MAX_OBJECTS) break;
    seenObjects.add(dedupe);
    wireObjects.push(norm);
  }

  for (const target of controlTargets || []) {
    registerControlTarget(target);
  }

  // Resolve and flush targeted controls via W07's read-only port.
  const resolvedControls = [];
  for (const target of controlTargetMap.values()) {
    let blockState = null;
    if (controlPort) {
      const portOpts = sid ? { session_id: sid } : {};
      blockState = controlPort.getBlockState(target.message_id, target.block_id, portOpts);
      if (blockState && flushControls && blockState.pending && blockState.draft_state != null) {
        blockState = await controlPort.flushPendingControlState(target.message_id, target.block_id, {
          ...portOpts,
          throwOnError: true,
        });
      }
      if (!blockState && flushControls) {
        // Fallback if message was indexed under a slightly different alias before flush.
        blockState = controlPort.getBlockState(target.message_id, target.block_id, portOpts);
      }
    }
    if (!blockState) {
      // If caller explicitly passed an origin or control_state without a mounted W07 store,
      // preserve only what was explicitly provided (never invent confirmed_state).
      if (target.explicit && target.expected_state_revision != null) {
        resolvedControls.push({
          message_id: target.message_id,
          block_id: target.block_id,
          state_revision: target.expected_state_revision,
          content_generation: target.content_generation,
          title: target.title,
          confirmed_state: null,
          draft_state: null,
        });
      }
      continue;
    }
    const snap = controlPort?.store?.snapshot?.(sid, blockState.message_id || target.message_id);
    const contentGen = Number.isInteger(target.content_generation)
      ? target.content_generation
      : (Number.isInteger(snap?.content_generation) ? snap.content_generation : null);
    resolvedControls.push({
      message_id: String(blockState.message_id || target.message_id),
      block_id: String(blockState.block_id || target.block_id),
      state_revision: Number.isInteger(blockState.state_revision) ? blockState.state_revision : 0,
      content_generation: contentGen,
      title: target.title,
      confirmed_state: structuredClone(blockState.confirmed_state || {}),
      draft_state: blockState.draft_state ? structuredClone(blockState.draft_state) : null,
      pending: Boolean(blockState.pending),
    });
  }

  for (const ctrl of resolvedControls) {
    const ctrlObj = {
      kind: 'control_state',
      ref_id: `${ctrl.message_id}:${ctrl.block_id}`,
      version: String(ctrl.state_revision),
      ...(ctrl.title ? { title: ctrl.title } : {}),
    };
    const dedupe = chipIdFor(ctrlObj);
    if (!seenObjects.has(dedupe) && wireObjects.length < MAX_OBJECTS) {
      seenObjects.add(dedupe);
      wireObjects.push(ctrlObj);
    }
  }

  const outOrigin = {};
  if (sid) outOrigin.session_id = sid;
  if (activeBranch) outOrigin.branch_path = activeBranch;
  const cleanReqKey = cleanOptionalString(request_key || origin?.request_key, {
    maxLen: 256,
    forbidHostPath: true,
  });
  if (cleanReqKey) outOrigin.request_key = cleanReqKey;

  let confirmed_state = {};
  let draft_state = null;

  const primaryCtrl = (origin?.message_id != null && origin?.block_id != null)
    ? resolvedControls.find(
      c => c.message_id === String(origin.message_id) && c.block_id === String(origin.block_id),
    ) || resolvedControls[0]
    : (resolvedControls.length === 1 ? resolvedControls[0] : null);

  if (primaryCtrl) {
    outOrigin.message_id = primaryCtrl.message_id;
    outOrigin.block_id = primaryCtrl.block_id;
    outOrigin.expected_state_revision = primaryCtrl.state_revision;
    if (Number.isInteger(primaryCtrl.content_generation) && primaryCtrl.content_generation >= 0) {
      outOrigin.content_generation = primaryCtrl.content_generation;
    }
    if (primaryCtrl.confirmed_state && typeof primaryCtrl.confirmed_state === 'object') {
      confirmed_state = structuredClone(primaryCtrl.confirmed_state);
    }
    if (primaryCtrl.draft_state && typeof primaryCtrl.draft_state === 'object') {
      draft_state = structuredClone(primaryCtrl.draft_state);
    }
  } else if (resolvedControls.length > 1) {
    const multiConfirmed = {};
    const multiDraft = {};
    let hasDraft = false;
    for (const ctrl of resolvedControls) {
      const refId = `${ctrl.message_id}:${ctrl.block_id}`;
      if (ctrl.confirmed_state && typeof ctrl.confirmed_state === 'object') {
        multiConfirmed[refId] = structuredClone(ctrl.confirmed_state);
      }
      if (ctrl.draft_state && typeof ctrl.draft_state === 'object') {
        multiDraft[refId] = structuredClone(ctrl.draft_state);
        hasDraft = true;
      }
    }
    confirmed_state = multiConfirmed;
    draft_state = hasDraft ? multiDraft : null;
  }

  return {
    schema_version: TURN_CONTEXT_SCHEMA_VERSION,
    mode: normalizedMode,
    origin: outOrigin,
    objects: wireObjects,
    confirmed_state,
    draft_state,
  };
}

const TURN_CONTEXT_ERROR_CODES = new Set([
  'INVALID_TURN_CONTEXT',
  'INVALID_TURN_MODE',
  'TURN_CONTEXT_FORGED_PATH',
  'TURN_CONTEXT_FORBIDDEN_FIELD',
  'TURN_CONTEXT_SESSION_MISMATCH',
  'TURN_CONTEXT_BRANCH_MISMATCH',
  'TURN_CONTEXT_BRANCH_FORBIDDEN',
  'TURN_CONTEXT_BRANCH_UNAVAILABLE',
  'TURN_CONTEXT_STALE_REVISION',
  'TURN_CONTEXT_STALE_GENERATION',
  'TURN_CONTEXT_STATE_MISMATCH',
  'TURN_CONTEXT_BLOCK_NOT_FOUND',
  'TURN_CONTEXT_BLOCK_INERT',
  'TURN_CONTEXT_OBJECT_FORBIDDEN',
  'TURN_CONTEXT_OBJECT_NOT_FOUND',
  'TURN_CONTEXT_OBJECT_UNAVAILABLE',
  'TURN_CONTEXT_CHECKSUM_MISMATCH',
  'TURN_CONTEXT_AUTHORITY_UNAVAILABLE',
  'TURN_CONTEXT_SNAPSHOT_CORRUPT',
  'UNVERIFIED_CONFIRMED_STATE',
  'VERSION_CONFLICT',
  'ORIGIN_MISMATCH',
  'SESSION_FORBIDDEN',
]);

export function isTurnContextError(error) {
  if (!error) return false;
  const code = String(error.code || '').trim().toUpperCase();
  return TURN_CONTEXT_ERROR_CODES.has(code) || code.startsWith('TURN_CONTEXT_');
}

export function classifyTurnContextError(error, doc = globalThis.document) {
  const en = (doc?.documentElement?.lang || '').startsWith('en');
  const t = (zh, enText) => (en ? enText : zh);
  const code = String(error?.code || '').trim().toUpperCase() || 'TURN_CONTEXT_ERROR';
  const status = Number(error?.status || 0) || null;
  const rawMessage = String(error?.message || '');

  if (code === 'TURN_CONTEXT_BRANCH_MISMATCH' || code === 'TURN_CONTEXT_BRANCH_FORBIDDEN') {
    return {
      code,
      status,
      recoverable: true,
      recoveryAction: 'recover',
      title: t('分支已变更或无权访问', 'Branch mismatch or not authorized'),
      message: t(
        '当前消息上下文所属分支与服务端活动分支不一致，已保留草稿。请刷新同步当前分支后重试。',
        'This turn context belongs to a different or unauthorized branch. Your draft is preserved—refresh to sync the active branch and retry.',
      ),
      rawMessage,
    };
  }
  if (
    code === 'TURN_CONTEXT_STALE_REVISION' ||
    code === 'TURN_CONTEXT_STALE_GENERATION' ||
    code === 'TURN_CONTEXT_STATE_MISMATCH' ||
    code === 'VERSION_CONFLICT'
  ) {
    return {
      code,
      status,
      recoverable: true,
      recoveryAction: 'recover',
      title: t('控件或上下文版本已更新', 'Control state or revision changed'),
      message: t(
        '界面控件状态已被更新，已保留当前草稿。请回读最新状态后重新发送。',
        'Control state revision changed on Core. Your draft is preserved—refresh the latest state and retry.',
      ),
      rawMessage,
    };
  }
  if (
    code === 'TURN_CONTEXT_OBJECT_FORBIDDEN' ||
    code === 'TURN_CONTEXT_OBJECT_NOT_FOUND' ||
    code === 'TURN_CONTEXT_OBJECT_UNAVAILABLE' ||
    code === 'TURN_CONTEXT_CHECKSUM_MISMATCH' ||
    code === 'TURN_CONTEXT_SESSION_MISMATCH' ||
    code === 'SESSION_FORBIDDEN'
  ) {
    return {
      code,
      status,
      recoverable: true,
      recoveryAction: 'remove_objects',
      title: t('附带对象未获授权或已失效', 'Attached object denied or unavailable'),
      message: t(
        '部分附带材料、产物或会话对象无权在当前会话使用或校验不匹配，已保留草稿。请移除无效对象或回读后重试。',
        'One or more attached objects are unauthorized, missing, or mismatched for this session. Your draft is preserved—remove invalid chips or refresh and retry.',
      ),
      rawMessage,
    };
  }
  if (code === 'TURN_CONTEXT_FORGED_PATH' || code === 'TURN_CONTEXT_FORBIDDEN_FIELD') {
    return {
      code,
      status,
      recoverable: true,
      recoveryAction: 'remove_objects',
      title: t('上下文对象格式受限', 'Invalid turn context object'),
      message: t(
        '上下文包含非法路径或受限字段，已被安全拦截；请移除异常对象后重试。',
        'Turn context contained a forbidden path or authority field and was rejected. Remove the invalid object and retry.',
      ),
      rawMessage,
    };
  }
  return {
    code,
    status,
    recoverable: true,
    recoveryAction: 'recover',
    title: t('发送上下文校验未通过', 'Turn context check failed'),
    message: rawMessage || t('请刷新会话状态后重试。', 'Refresh session state and retry.'),
    rawMessage,
  };
}
