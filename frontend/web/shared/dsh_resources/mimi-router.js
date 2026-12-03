// Unified mimi-resource:// Navigation & Host Controller
// Wires DSH ResourceRegistry, SidebarRightController, DocumentPreview, and WorkspaceNavigator into Mimi.

import {
  DSH_FILE_ADDRESS_PREFIX,
  MIMI_FILE_ADDRESS_PREFIX,
  parseFileAddress,
  pathPartsOf,
  sessionFileAddress,
} from './workspace-path.js';
import {
  WorkspaceFilesClient,
  createWorkspaceChangeFeed,
} from './workspace-files.js';
import { ResourceRegistry } from './resources.js';
import {
  SidebarRightController,
  SidebarRightTabRegistry,
  captureHostViewState,
  restoreHostViewState,
} from './sidebar-right.js';
import { createWorkspaceNavigator } from './sidebar-files.js';
import {
  createBuiltinDocumentPreviewRegistry,
  escapeHTML,
  renderDocumentPreview,
} from './document-preview.js';

const e = escapeHTML;
const tr = (doc, zh, en) => ((doc?.documentElement?.lang || '').toLowerCase().startsWith('en') ? en : zh);

export const MIMI_RESOURCE_KINDS = Object.freeze([
  'file',
  'concept',
  'paper',
  'task',
  'device',
  'connector',
  'artifact',
  'web',
]);

const RAW_HOST_PATH_RE = /^(?:file:\/\/\/?|~\/|[A-Za-z]:\\|\\\\[^\\]+\\|\/(?:Users|home|private|tmp|var|etc|opt|usr|System|Library|Volumes|root|mnt|srv|proc)\/)/i;

export function isSafeWebUrl(rawUrl) {
  if (typeof rawUrl !== 'string') return false;
  const trimmed = rawUrl.trim();
  if (!trimmed || /[\u0000-\u001f\u007f]/.test(trimmed) || RAW_HOST_PATH_RE.test(trimmed)) return false;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return false;
    const host = parsed.hostname.toLowerCase();
    return Boolean(host)
      && host !== 'localhost'
      && !host.endsWith('.localhost')
      && host !== '127.0.0.1'
      && !host.startsWith('127.')
      && !host.startsWith('169.254.')
      && host !== '[::1]'
      && host !== '::1'
      && host !== '0.0.0.0';
  } catch {
    return false;
  }
}

export function webResourceAddress(rawUrl, title = '') {
  if (!isSafeWebUrl(rawUrl)) {
    throw new ResourceRoutingError('RESOURCE_URL_FORBIDDEN', 'Unsafe or unsupported web URL', 403);
  }
  const parsed = new URL(rawUrl.trim());
  const params = new URLSearchParams();
  params.set('url', parsed.toString());
  if (typeof title === 'string' && title.trim()) {
    params.set('title', title.trim().slice(0, 120));
  }
  return `mimi-resource://web/${encodeURIComponent(parsed.hostname)}?${params.toString()}`;
}

export class ResourceRoutingError extends Error {
  constructor(code, message, status = 403) {
    super(message || code);
    this.code = code;
    this.status = status;
  }
}

/**
 * Parse any `mimi-resource://` (or compat `dsh-resource://file/`) URI into a normalized descriptor.
 */
export function parseMimiResourceUri(rawUri) {
  if (typeof rawUri !== 'string' || !rawUri.trim()) {
    throw new ResourceRoutingError('RESOURCE_URI_INVALID', 'Empty resource URI', 400);
  }
  const trimmed = rawUri.trim();
  let url;
  try {
    url = new URL(trimmed);
  } catch {
    throw new ResourceRoutingError('RESOURCE_URI_INVALID', 'Malformed resource URI', 400);
  }
  const scheme = url.protocol.replace(/:$/, '').toLowerCase();
  if (scheme !== 'mimi-resource' && scheme !== 'dsh-resource') {
    throw new ResourceRoutingError('RESOURCE_SCHEME_FORBIDDEN', `Unsupported scheme: ${scheme}`, 403);
  }
  const kind = url.hostname.toLowerCase();
  if (!MIMI_RESOURCE_KINDS.includes(kind)) {
    throw new ResourceRoutingError('RESOURCE_KIND_UNKNOWN', `Unsupported resource kind: ${kind}`, 400);
  }

  const hash = url.hash ? url.hash.slice(1) : '';
  let line = null;
  let anchor = null;
  const lineQuery = url.searchParams.get('line');
  if (lineQuery && /^\d+$/.test(lineQuery)) {
    line = Math.max(1, Number.parseInt(lineQuery, 10));
  } else if (hash) {
    const lineMatch = hash.match(/^L(\d+)(?:-L?\d+)?$/i);
    if (lineMatch) line = Math.max(1, Number.parseInt(lineMatch[1], 10));
    else anchor = decodeURIComponent(hash);
  }
  const sessionParam = url.searchParams.get('session_id') || null;
  const rawPath = url.pathname.replace(/^\/+/, '');
  const segments = rawPath ? rawPath.split('/').map((s) => decodeURIComponent(s)) : [];

  if (segments.some((seg) => seg === '..' || seg.includes('\0') || /[\u0000-\u001f\u007f]/.test(seg))) {
    throw new ResourceRoutingError('RESOURCE_PATH_TRAVERSAL', 'Path traversal or control character rejected', 403);
  }

  if (kind === 'file') {
    const fileAddr = parseFileAddress(trimmed);
    if (!fileAddr) {
      throw new ResourceRoutingError('RESOURCE_FILE_INVALID', 'Invalid mimi-resource://file address', 400);
    }
    if (fileAddr.scope === 'absolute') {
      throw new ResourceRoutingError('RESOURCE_RAW_HOST_PATH_FORBIDDEN', 'Bare absolute host file addresses require a session workspace scope', 403);
    }
    if (fileAddr.scope === 'session') {
      if (RAW_HOST_PATH_RE.test(fileAddr.path) || fileAddr.path.startsWith('/')) {
        throw new ResourceRoutingError('RESOURCE_RAW_HOST_PATH_FORBIDDEN', 'Raw host path inside session file URI rejected', 403);
      }
      if (fileAddr.path.split('/').some((seg) => seg === '..')) {
        throw new ResourceRoutingError('RESOURCE_PATH_TRAVERSAL', 'Path traversal rejected', 403);
      }
    }
    return {
      uri: trimmed,
      kind: 'file',
      scope: fileAddr.scope,
      sessionId: fileAddr.sessionId || sessionParam,
      artifactId: fileAddr.artifactId || null,
      path: fileAddr.path,
      line,
      anchor,
      query: Object.fromEntries(url.searchParams.entries()),
    };
  }

  const id = segments.join('/');
  if (!id) {
    throw new ResourceRoutingError('RESOURCE_ID_MISSING', `Resource ${kind} requires an identifier`, 400);
  }
  return {
    uri: trimmed,
    kind,
    id,
    segments,
    sessionId: sessionParam,
    line,
    anchor,
    query: Object.fromEntries(url.searchParams.entries()),
  };
}

function authorizeSession(ctx, requestedSessionId, activeSessionId) {
  const auth = ctx?.auth;
  if (!ctx?.fixture && (!auth || auth.authenticated !== true)) {
    throw new ResourceRoutingError('AUTH_REQUIRED', 'Authenticated host identity required', 401);
  }
  const sid = requestedSessionId || activeSessionId || null;
  if (sid && Array.isArray(auth?.allowed_sessions) && !auth.allowed_sessions.includes(sid)) {
    throw new ResourceRoutingError('SESSION_SCOPE_MISMATCH', `Session ${sid} is not authorized`, 403);
  }
  if (typeof ctx?.authorize === 'function' && sid && !ctx.authorize(sid)) {
    throw new ResourceRoutingError('SESSION_SCOPE_MISMATCH', `Session ${sid} denied by host authorizer`, 403);
  }
  return sid;
}

const controllersByRuntime = new WeakMap();

export function getMimiResourceController(ctx) {
  return controllersByRuntime.get(ctx?.runtimeKey ?? ctx) || null;
}

/**
 * Mount the unified DSH resource controller on a Mimi runtime `ctx`.
 * Single authority for: `mimi-resource://`, Artifacts, Sources, Citations, Media, and Attachments.
 */
export function mountMimiResourceHost(ctx, options = {}) {
  const key = ctx?.runtimeKey ?? ctx;
  if (key && controllersByRuntime.has(key)) {
    return controllersByRuntime.get(key);
  }

  const doc = options.doc || ctx?.doc || ctx?.root?.ownerDocument || globalThis.document;
  const root = options.root || ctx?.root || doc?.querySelector?.('#app') || null;
  const resources = new ResourceRegistry();
  const tabRegistry = new SidebarRightTabRegistry();
  const previewRegistry = createBuiltinDocumentPreviewRegistry();
  const filesClient = options.filesClient || new WorkspaceFilesClient(ctx?.http, { fetchFn: options.fetchFn || globalThis.fetch });
  const pollIntervalMs = options.pollIntervalMs ?? (doc?.defaultView && !ctx?.fixture ? 2500 : 0);
  const changeFeed = createWorkspaceChangeFeed(filesClient, { doc, pollIntervalMs });

  const artifactRegistry = new Map();
  const kindResolvers = new Map(Object.entries(options.resolvers || {}));
  const safeProtoView = () => {
    try { return ctx?.prototype?.get?.('view') || null; } catch { return null; }
  };
  const initialView = safeProtoView();
  const allowedSessions = ctx?.auth?.allowed_sessions;
  let activeSessionId = options.sessionId
    || (Array.isArray(allowedSessions) && !allowedSessions.includes(initialView) ? allowedSessions[0] : initialView)
    || null;
  let panelPrevSnapshot = null;
  let navigatorOpen = false;
  let currentPreviewCleanup = null;
  let currentTabUnsub = null;
  let renderSeq = 0;
  let currentTabAddress = null;
  let previewAddress = null;
  const initialPreviewState = {
    viewMode: null,
    page: 1,
    zoom: null,
    fitScale: 100,
    wrap: true,
    sheetIndex: 0,
    fullscreen: false,
  };
  let currentPreviewState = { ...initialPreviewState };
  let disposed = false;

  // Register unified resource tab types on SidebarRightTabRegistry
  tabRegistry.register({
    kind: 'dsh-document',
    band: 'builtin',
    patterns: ['mimi-resource://file/**', 'dsh-resource://file/**'],
    canOpen: (addr) => Boolean(parseFileAddress(addr)),
    title: (addr) => {
      const parsed = parseFileAddress(addr);
      return pathPartsOf(parsed?.path || addr).name || 'Document';
    },
  });
  tabRegistry.register({
    kind: 'dsh-web',
    band: 'builtin',
    patterns: ['mimi-resource://web/**'],
    title: (addr) => {
      try {
        const parsed = parseMimiResourceUri(addr);
        return parsed.query.title || parsed.id || 'Web';
      } catch {
        return 'Web';
      }
    },
  });
  tabRegistry.register({
    kind: 'dsh-entity',
    band: 'builtin',
    patterns: [
      'mimi-resource://concept/**',
      'mimi-resource://paper/**',
      'mimi-resource://task/**',
      'mimi-resource://device/**',
      'mimi-resource://connector/**',
      'mimi-resource://artifact/**',
    ],
    title: (addr) => {
      try {
        const parsed = parseMimiResourceUri(addr);
        if (parsed.kind === 'artifact') {
          return artifactRegistry.get(parsed.id)?.name || parsed.id;
        }
        return `${parsed.kind}: ${parsed.id}`;
      } catch {
        return addr;
      }
    },
  });

  // Register file protocol provider on ResourceRegistry with live change subscription
  resources.register({
    protocol: 'file',
    async *open(address, { signal }) {
      const parsed = parseMimiResourceUri(address);
      if (parsed.scope === 'artifact') {
        const entry = artifactRegistry.get(parsed.artifactId);
        if (!entry) {
          yield { ok: false, error: { code: 'ARTIFACT_NOT_FOUND', message: 'Artifact not found' } };
          return;
        }
        yield { ok: true, value: { kind: 'artifact-file', ...entry } };
        return;
      }
      const sid = authorizeSession(ctx, parsed.sessionId, activeSessionId);
      let stat;
      let initialFrame;
      try {
        stat = await filesClient.stat(sid, parsed.path, { signal });
        if (signal.aborted) return;
        const payload = await loadFilePreviewPayload(sid, parsed.path, stat, { signal });
        initialFrame = { ok: true, value: payload };
      } catch (error) {
        if (error?.code !== 'workspace-file/not-found' && error?.status !== 404) throw error;
        initialFrame = { ok: false, error };
      }
      if (signal.aborted) return;
      if (!(pollIntervalMs > 0)) {
        yield initialFrame;
        return;
      }

      // Seed with the open's stat so a change before the first tick is observable.
      let wake;
      let pending;
      const stopWatch = changeFeed.watch(sid, parsed.path, (event) => {
        pending = event;
        wake?.();
      }, { initial: stat });
      const onAbort = () => { stopWatch(); wake?.(); };
      signal.addEventListener('abort', onAbort, { once: true });
      try {
        yield initialFrame;
        while (!signal.aborted) {
          if (!pending) await new Promise((resolve) => { wake = resolve; });
          wake = null;
          if (signal.aborted) break;
          const event = pending;
          pending = null;
          if (event.kind === 'deleted') {
            yield { ok: false, error: { code: 'workspace-file/not-found', message: 'File was removed' } };
            continue;
          }
          try {
            const value = await loadFilePreviewPayload(sid, parsed.path, event.stat, { signal });
            if (!signal.aborted) yield { ok: true, value };
          } catch (error) {
            if (!signal.aborted) yield { ok: false, error };
          }
        }
      } finally {
        stopWatch();
        signal.removeEventListener('abort', onAbort);
      }
    },
  });

  // Register non-file mimi-resource:// protocol providers
  for (const kind of ['concept', 'paper', 'task', 'device', 'connector', 'artifact', 'web']) {
    resources.register({
      protocol: kind,
      async *open(address, { signal }) {
        const parsed = parseMimiResourceUri(address);
        try {
          const data = await resolveNonFileResource(parsed, signal);
          yield { ok: true, value: { kind, parsed, ...data } };
        } catch (err) {
          yield { ok: false, error: { code: err?.code || 'RESOURCE_UNAVAILABLE', message: err?.message || 'Unavailable' } };
        }
      },
    });
  }

  async function loadFilePreviewPayload(sessionId, filePath, stat, { signal }) {
    const ext = (filePath.split('.').pop() || '').toLowerCase();
    const isTextLike = !stat?.binary && (stat?.size ?? 0) <= 2 * 1024 * 1024;
    let text = null;
    let bytes = null;
    let meta = null;
    if (isTextLike && !['pdf', 'docx', 'pptx', 'xlsx', 'xls', 'doc', 'ppt', 'zip', 'tar', 'tgz', 'epub', 'ttf', 'otf', 'woff', 'woff2'].includes(ext)) {
      const readRes = await filesClient.read(sessionId, filePath, { offset: 1, limit: 2000, signal });
      text = readRes.text ?? '';
      return {
        kind: 'file',
        sessionId,
        path: filePath,
        name: stat?.name || pathPartsOf(filePath).name,
        mime: stat?.mime || readRes.mime || 'text/plain',
        size: stat?.size ?? text.length,
        version: readRes.version || stat?.version || '1',
        text,
        bytes: null,
        url: filesClient.rawUrl(sessionId, filePath),
        meta: null,
      };
    }
    const rawRes = await filesClient.readBytes(sessionId, filePath, { signal });
    bytes = rawRes.bytes;
    try {
      meta = await filesClient.meta(sessionId, filePath, { signal });
    } catch {
      meta = null;
    }
    return {
      kind: 'file',
      sessionId,
      path: filePath,
      name: stat?.name || pathPartsOf(filePath).name,
      mime: stat?.mime || meta?.mime || 'application/octet-stream',
      size: stat?.size ?? bytes?.length ?? 0,
      version: stat?.version || meta?.version || '1',
      text,
      bytes,
      url: filesClient.rawUrl(sessionId, filePath),
      meta,
    };
  }

  const label = (zh, en) => tr(doc, zh, en);
  const linkedResource = (kind, id) => ({ uri: `mimi-resource://${kind}/${encodeURIComponent(id)}`, label: id });

  async function readEntityList(path, key, signal) {
    if (typeof ctx?.http !== 'function') {
      throw new ResourceRoutingError('RESOURCE_UNAVAILABLE', label('资源服务不可用', 'Resource service unavailable'), 503);
    }
    const response = await ctx.http(path, { method: 'GET', signal });
    if (!Array.isArray(response?.[key])) {
      throw new ResourceRoutingError('RESOURCE_RESPONSE_INVALID', label('资源服务返回了无效响应', 'Invalid response from the resource service'), 502);
    }
    return response;
  }

  function notFound(id) {
    throw new ResourceRoutingError('RESOURCE_NOT_FOUND', label(`找不到资源 ${id}`, `Resource ${id} was not found`), 404);
  }

  async function resolveConcept({ id, query }, signal) {
    const base = '/api/features/mimi_memory';
    const scopes = query.scope ? [query.scope] : (await readEntityList(`${base}/scopes`, 'scopes', signal))
      .scopes.filter((grant) => grant?.read === true).map((grant) => grant.scope);
    const snapshots = await Promise.allSettled(scopes.map((scope) =>
      readEntityList(`${base}/snapshot?${new URLSearchParams({ scope })}`, 'facts', signal)));
    const facts = snapshots.flatMap((result) => result.status === 'fulfilled' ? result.value.facts : [])
      .filter((fact) => fact && fact.lifecycle !== 'withdrawn');
    let record = facts.find((fact) => fact.context_id === id);
    if (!record) {
      const failure = snapshots.find((result) => result.status === 'rejected');
      if (failure) throw failure.reason;
      const matches = facts.filter((fact) => fact.subject_key === id);
      if (matches.length > 1) {
        throw new ResourceRoutingError('RESOURCE_ID_AMBIGUOUS',
          label('多个记忆范围包含此主题，请指定范围', 'This subject is present in multiple memory scopes. Specify a scope.'), 409);
      }
      [record] = matches;
    }
    if (!record) notFound(id);
    return {
      title: record.subject_key,
      status: record.lifecycle,
      summary: record.summary,
      details: [
        [label('记忆范围', 'Memory scope'), record.scope],
        [label('类别', 'Domain'), record.domain],
        [label('版本', 'Version'), record.version],
        [label('更新时间', 'Updated'), record.updated_at],
      ],
      openMemory: true,
    };
  }

  async function resolveTask({ id }, signal) {
    const snapshot = await readEntityList('/api/features/workshop_redo/tasks', 'tasks', signal);
    const task = snapshot.tasks.find((row) => (row?.task_id || row?.spec?.task_id) === id);
    if (!task) notFound(id);
    if (task.session_id) authorizeSession(ctx, task.session_id, activeSessionId);
    const attemptId = task.attempt_id || task.current_attempt_id;
    const attempt = snapshot.attempts?.find((row) => row?.attempt_id === attemptId);
    const dependencies = (task.spec?.dependencies || []).map((dep) => linkedResource('task', dep));
    const results = (task.result_links || []).map((link) => ({ uri: link.ref, label: link.ref }));
    return {
      title: task.spec?.goal || id,
      status: task.state,
      details: [
        [label('阶段', 'Stage'), task.stage],
        [label('执行者', 'Runner'), attempt?.runner_ref],
        [label('尝试', 'Attempt'), attemptId],
        [label('修订', 'Revision'), task.revision],
        [label('验收', 'Acceptance'), task.acceptance_proof?.state],
      ],
      links: [...dependencies, ...results],
    };
  }

  async function resolveDevice({ id }, signal) {
    const state = await readEntityList('/api/features/environments', 'environments', signal);
    const paired = state.paired_devices?.find((row) => row?.device_id === id
      && (!row.principal || row.principal === ctx.auth?.principal)
      && (!row.profile || row.profile === ctx.auth?.profile));
    if (paired) {
      return {
        title: paired.label || id,
        status: paired.revoked === true ? label('已撤销', 'Revoked') : label('已配对', 'Paired'),
        details: [
          [label('工作区', 'Workspace'), paired.workspace_id],
          [label('设备密钥', 'Key backing'), paired.key_backing],
          [label('上次验证', 'Last verified'), paired.last_verified_at],
          [label('撤销原因', 'Revocation reason'), paired.revocation_reason],
        ],
      };
    }
    const env = state.environments.find((row) => row?.env_id === id);
    if (!env) notFound(id);
    return {
      title: env.label || id,
      status: env.status,
      details: [
        [label('类型', 'Kind'), env.kind],
        [label('操作系统', 'OS'), env.os_name],
        [label('架构', 'Architecture'), env.arch],
        [label('安全层级', 'Security tier'), env.security_tier?.confidential_tier],
        [label('当前环境', 'Active environment'), state.active_environment_id === id ? label('是', 'Yes') : null],
      ],
      links: env.paired_device_id ? [linkedResource('device', env.paired_device_id)] : [],
    };
  }

  async function resolveConnector({ id }, signal) {
    let sourceFailure;
    let sources;
    try {
      ({ sources } = await readEntityList('/api/features/connections/sources', 'sources', signal));
    } catch (error) {
      if (signal.aborted || error?.status === 401 || error?.status === 403) throw error;
      sourceFailure = error;
    }
    const source = sources?.find((row) => row?.source === id);
    if (source) {
      return {
        title: source.display_name || source.source,
        status: source.full_ready === true ? label('已授权', 'Authorized') : source.reason,
        details: [
          [label('上次验证', 'Last verified'), source.last_verified],
          [label('可用性原因', 'Availability reason'), source.full_ready === true ? source.reason : null],
          [label('授权范围', 'Activation scope'), source.activation_scope],
          [label('下一步', 'Next action'), source.next_action],
        ],
        openCapabilities: true,
      };
    }
    const { plugins } = await readEntityList('/api/features/plugins/status', 'plugins', signal);
    const plugin = plugins.find((row) => row?.plugin_id === id);
    if (!plugin) {
      if (sourceFailure) throw sourceFailure;
      notFound(id);
    }
    const grants = plugin.active_grant === true
      ? (plugin.grants || []).filter((grant) => !grant.revoked
        && (grant.generation == null || grant.generation === plugin.generation)
        && (!grant.expires_at || Date.parse(grant.expires_at) > Date.now()))
      : [];
    return {
      title: plugin.name || id,
      status: plugin.runtime_state,
      details: [
        [label('组件状态', 'Package state'), plugin.package_state],
        [label('运行时', 'Runtime'), plugin.runtime_kind],
        [label('版本', 'Version'), plugin.version],
      ],
      scopes: [...new Set(grants.flatMap((grant) => grant.scopes || []))],
      openCapabilities: true,
    };
  }

  const backendResolvers = { concept: resolveConcept, task: resolveTask, device: resolveDevice, connector: resolveConnector };

  async function resolveNonFileResource(parsed, signal) {
    const custom = kindResolvers.get(parsed.kind);
    if (typeof custom === 'function') {
      return await custom(parsed, { ctx, sessionId: activeSessionId, signal });
    }
    if (parsed.kind === 'artifact') {
      const record = artifactRegistry.get(parsed.id);
      if (!record) throw new ResourceRoutingError('ARTIFACT_NOT_FOUND', 'Artifact not registered in this session', 404);
      authorizeSession(ctx, record.session_id || parsed.sessionId, activeSessionId);
      return { title: record.name || parsed.id, artifact: record };
    }
    const resolve = backendResolvers[parsed.kind];
    if (resolve) {
      authorizeSession(ctx, parsed.sessionId, activeSessionId);
      return resolve(parsed, signal);
    }
    if (parsed.kind === 'paper') {
      return {
        title: parsed.query.title || parsed.id,
        authors: parsed.query.authors || '',
        year: parsed.query.year || '',
        doi: parsed.query.doi || '',
        abstract: parsed.query.abstract || '',
        fileUri: parsed.query.file || null,
      };
    }
    if (parsed.kind === 'web') {
      const rawWebUrl = parsed.query.url || '';
      if (!isSafeWebUrl(rawWebUrl)) {
        throw new ResourceRoutingError('RESOURCE_URL_FORBIDDEN', 'Unsafe or unsupported web URL', 403);
      }
      const parsedWeb = new URL(rawWebUrl);
      return {
        title: parsed.query.title || parsedWeb.hostname,
        url: parsedWeb.toString(),
        host: parsedWeb.hostname,
      };
    }
    return { title: parsed.id };
  }

  const sidebarRight = new SidebarRightController(tabRegistry, {
    pin: (addr, sig) => resources.pin(addr, sig),
    onSurfaceChange: () => { void renderViewport(); },
  });

  const navigator = createWorkspaceNavigator({
    filesClient,
    changeFeed,
    doc,
    onChange: () => {
      const list = root?.querySelector?.('[data-dsh-navigator] .dsh-nav-list');
      if (list) list.innerHTML = navigator.renderListHTML();
    },
    onOpenResource: (address) => {
      navigatorOpen = false;
      void openResource(address);
    },
  });

  if (activeSessionId) sidebarRight.mountSession(activeSessionId);

  function ensureDetailVisible(expanded) {
    if (!root) return;
    const isNarrow = typeof globalThis.innerWidth === 'number' && globalThis.innerWidth < 1100;
    if (expanded) {
      root.classList?.add?.('today-open');
      root.classList?.remove?.('no-panel', 'calm');
      root.dataset.dshResourceOpen = 'true';
      root.dataset.backstageEmpty = 'false';
      root.dataset.desktopBackstageAutoHidden = 'false';
      if (currentPreviewState.fullscreen) root.dataset.dshResourceFullscreen = 'true';
      else delete root.dataset.dshResourceFullscreen;
    } else {
      delete root.dataset.dshResourceOpen;
      delete root.dataset.dshResourceFullscreen;
      if (isNarrow) {
        root.classList?.remove?.('today-open');
      } else if (panelPrevSnapshot === null) {
        root.classList?.remove?.('today-open');
      }
    }
  }

  function restoreHostPanelAndChat() {
    const hostState = captureHostViewState(root);
    const pBody = root?.querySelector?.('#p-body');
    const pTitle = root?.querySelector?.('#p-title');
    if (panelPrevSnapshot && pBody) {
      pBody.innerHTML = panelPrevSnapshot.html;
      if (pTitle) pTitle.textContent = panelPrevSnapshot.title;
      if (root?.classList) {
        if (panelPrevSnapshot.hadTodayOpen) root.classList.add('today-open');
        else root.classList.remove('today-open');
        if (panelPrevSnapshot.hadNoPanel) root.classList.add('no-panel');
        else root.classList.remove('no-panel');
        if (panelPrevSnapshot.hadCalm) root.classList.add('calm');
        else root.classList.remove('calm');
      }
      delete root.dataset?.dshResourceOpen;
      delete root.dataset?.dshResourceFullscreen;
      panelPrevSnapshot = null;
    } else {
      ensureDetailVisible(false);
    }
    if (typeof ctx?.prototype?.get === 'function' && typeof ctx.prototype.get('applyCalm') === 'function') {
      try { ctx.prototype.call('applyCalm'); } catch {}
    }
    restoreHostViewState(root, hostState);
  }

  function decodeBase64ToBytes(b64) {
    if (typeof b64 !== 'string' || !b64) return null;
    try {
      const raw = atob(b64);
      return Uint8Array.from(raw, (c) => c.charCodeAt(0));
    } catch {
      return null;
    }
  }

  function renderEntityBody(value) {
    if (value.kind === 'web' && value.url) {
      const safeUrl = isSafeWebUrl(value.url) ? value.url : '';
      if (!safeUrl) {
        return Promise.resolve({
          category: 'web',
          html: `<div class="dsh-notice is-error" role="alert">${e(tr(doc, '网页地址不受支持或存在风险', 'Unsupported or unsafe web URL'))}</div>`,
          mount: () => () => {},
          dispose: () => {},
        });
      }
      const hostLabel = value.host || new URL(safeUrl).hostname;
      return Promise.resolve({
        category: 'web',
        html:
          `<div class="dsh-web-card" data-dsh-entity="web" data-dsh-web-url="${e(safeUrl)}">` +
          `<div class="dsh-web-header">` +
          `<div class="dsh-web-meta"><strong class="dsh-web-title">${e(value.title || hostLabel)}</strong><span class="dsh-web-host">${e(hostLabel)}</span></div>` +
          `<div class="dsh-web-actions">` +
          `<button type="button" class="dsh-btn-sm" data-dsh-act="open-mimi-browser" data-url="${e(safeUrl)}">${e(tr(doc, '内置浏览器', 'Mimi Browser'))}</button>` +
          `<a class="dsh-btn-sm" href="${e(safeUrl)}" target="_blank" rel="noopener noreferrer" data-dsh-open-external="true">${e(tr(doc, '外部打开', 'Open externally'))}</a>` +
          `</div>` +
          `</div>` +
          `<iframe class="dsh-web-frame" src="${e(safeUrl)}" title="${e(value.title || hostLabel)}" sandbox="allow-scripts allow-forms" referrerpolicy="no-referrer" loading="lazy"></iframe>` +
          `</div>`,
        mount: () => () => {},
        dispose: () => {},
      });
    }
    if (value.kind === 'artifact' && value.artifact) {
      const artBytes = value.artifact.bytesData || decodeBase64ToBytes(value.artifact.content_base64);
      return renderDocumentPreview({
        doc,
        name: value.artifact.name || value.artifact.material_ref?.original_name || 'artifact',
        mime: value.artifact.mime || value.artifact.material_ref?.mime,
        text: value.artifact.content ?? value.artifact.text ?? value.artifact.result_capsule?.body ?? null,
        bytes: artBytes,
        url: value.artifact.preview_url || value.artifact.url || null,
        viewMode: currentPreviewState.viewMode,
        page: currentPreviewState.page,
        zoom: currentPreviewState.zoom,
        fitScale: currentPreviewState.fitScale,
        wrap: currentPreviewState.wrap,
        sheetIndex: currentPreviewState.sheetIndex,
      });
    }
    if (value.kind === 'task' && value.task) {
      const t = value.task || {};
      return Promise.resolve({
        category: 'task',
        html:
          `<div class="dsh-entity-card" data-dsh-entity="task">` +
          `<h4>${e(t.name || value.title)}</h4>` +
          `<div class="dsh-meta-row"><span class="dsh-pill">${e(t.status || t.owner || 'TASK')}</span></div>` +
          (t.why ? `<p>${e(t.why)}</p>` : '') +
          (Array.isArray(t.arts) && t.arts.length
            ? `<div class="dsh-entity-links">${t.arts.map((a) => `<span class="dsh-pill">${e(a)}</span>`).join('')}</div>`
            : '') +
          `</div>`,
        mount: () => () => {},
        dispose: () => {},
      });
    }
    if (value.kind === 'paper') {
      return Promise.resolve({
        category: 'paper',
        html:
          `<div class="dsh-entity-card" data-dsh-entity="paper">` +
          `<h4>${e(value.title)}</h4>` +
          `<div class="dsh-meta-row">${value.authors ? `<span>${e(value.authors)}</span>` : ''}${value.year ? `<span>${e(value.year)}</span>` : ''}${value.doi ? `<span class="dsh-mono">${e(value.doi)}</span>` : ''}</div>` +
          (value.abstract ? `<p>${e(value.abstract)}</p>` : '') +
          (value.fileUri ? `<button type="button" class="dsh-btn" data-mimi-resource="${e(value.fileUri)}">${e(tr(doc, '打开论文全文', 'Open paper PDF'))}</button>` : '') +
          `</div>`,
        mount: () => () => {},
        dispose: () => {},
      });
    }
    const details = (value.details || []).filter(([, val]) =>
      (typeof val === 'string' && val.trim()) || typeof val === 'number');
    const links = (value.links || []).filter(({ uri }) => typeof uri === 'string' && uri).map(({ uri, label }) => {
      if (isSafeWebUrl(uri)) return `<a class="dsh-btn-sm" href="${e(uri)}">${e(label)}</a>`;
      try {
        parseMimiResourceUri(uri);
        return `<button type="button" class="dsh-btn-sm" data-mimi-resource="${e(uri)}">${e(label)}</button>`;
      } catch {
        return `<span class="dsh-pill">${e(label)}</span>`;
      }
    });
    if (value.openMemory && ctx?.dispatch) {
      links.push(`<button type="button" class="dsh-btn-sm" data-dsh-act="open-memory">${e(label('记忆管理', 'Memory management'))}</button>`);
    }
    if (value.openCapabilities) {
      links.push(`<button type="button" class="dsh-btn-sm" data-open-capabilities>${e(label('能力中心', 'Capability Center'))}</button>`);
    }
    return Promise.resolve({
      category: value.kind,
      html:
        `<div class="dsh-entity-card" data-dsh-entity="${e(value.kind)}">` +
        `<h4>${e(value.title || value.kind)}</h4>` +
        (value.status ? `<div class="dsh-meta-row"><span class="dsh-pill">${e(value.status)}</span></div>` : '') +
        (value.summary ? `<p>${e(value.summary)}</p>` : '') +
        (details.length ? `<dl class="dsh-entity-details">${details.map(([key, val]) => `<dt>${e(key)}</dt><dd>${e(val)}</dd>`).join('')}</dl>` : '') +
        (Array.isArray(value.scopes) && value.scopes.length ? `<div class="dsh-meta-row">${value.scopes.map((s) => `<span class="dsh-pill">${e(s)}</span>`).join('')}</div>` : '') +
        (links.length ? `<div class="dsh-entity-links">${links.join('')}</div>` : '') +
        `</div>`,
      mount: () => () => {},
      dispose: () => {},
    });
  }

  async function renderViewport() {
    if (disposed || !root) return;
    const seq = ++renderSeq;
    const pBody = root.querySelector?.('#p-body');
    const pTitle = root.querySelector?.('#p-title');
    if (!pBody) return;

    const sessionId = sidebarRight.mounted.getSnapshot();
    const surface = sidebarRight.surfaceOf(sessionId);
    const expanded = Boolean(surface?.layout?.expanded);
    const tabs = sidebarRight.tabsIn(sessionId);
    const activeTab = sidebarRight.active(sessionId);

    if (!expanded || !activeTab) {
      navigator.setVisible(false);
      currentTabUnsub?.();
      currentTabUnsub = null;
      currentTabAddress = null;
      currentPreviewCleanup?.();
      currentPreviewCleanup = null;
      restoreHostPanelAndChat();
      return;
    }

    if (panelPrevSnapshot === null) {
      panelPrevSnapshot = {
        html: pBody.innerHTML,
        title: pTitle?.textContent || '',
        hadTodayOpen: root.classList?.contains('today-open') ?? false,
        hadNoPanel: root.classList?.contains('no-panel') ?? false,
        hadCalm: root.classList?.contains('calm') ?? false,
      };
    }
    if (pTitle) pTitle.textContent = activeTab.title || tr(doc, '资源预览', 'Resource preview');

    const occ = sidebarRight.tabDomain.occurrence(sessionId, activeTab.id);
    const nav = occ?.navigation.getSnapshot();
    const address = nav?.address || activeTab.contentId;
    const source = resources.source(address);
    if (currentTabAddress !== address) {
      currentTabUnsub?.();
      currentTabAddress = address;
      currentTabUnsub = source.subscribe(() => { void renderViewport(); });
    }
    if (previewAddress !== address) {
      previewAddress = address;
      currentPreviewState = { ...initialPreviewState, fullscreen: currentPreviewState.fullscreen };
    }
    navigator.setVisible(navigatorOpen);
    if (navigatorOpen && navigator.getState().sessionId !== sessionId) {
      void navigator.openSession(sessionId);
    }
    const snap = source.getSnapshot();

    const tabsHtml =
      `<div class="dsh-tab-strip" role="tablist">${tabs
        .map(
          (tab) =>
            `<div class="dsh-tab${tab.id === activeTab.id ? ' is-active' : ''}" data-dsh-tab-id="${e(tab.id)}">` +
            `<button type="button" role="tab" aria-selected="${tab.id === activeTab.id}" data-dsh-act="focus-tab" data-tab-id="${e(tab.id)}">${e(tab.title)}</button>` +
            `<button type="button" class="dsh-tab-close" aria-label="${e(tr(doc, '关闭', 'Close'))}" data-dsh-act="close-tab" data-tab-id="${e(tab.id)}">×</button>` +
            `</div>`,
        )
        .join('')}</div>`;

    let bodyHtml = '';
    let rendered = null;
    if (snap.status === 'loading') {
      bodyHtml = `<div class="dsh-loading" role="status">${e(tr(doc, '加载资源中…', 'Loading resource…'))}</div>`;
    } else if (snap.status === 'failed') {
      bodyHtml =
        `<div class="dsh-notice is-error" role="alert">` +
        `<strong>${e(snap.failure?.code || 'ERROR')}</strong>: ${e(snap.failure?.message || tr(doc, '资源加载失败', 'Failed to load resource'))}` +
        `<button type="button" class="dsh-btn-sm" data-dsh-act="reload">${e(tr(doc, '重试', 'Retry'))}</button>` +
        `</div>`;
    } else if (snap.status === 'live' && snap.value) {
      if (snap.value.kind === 'file' || snap.value.kind === 'artifact-file') {
        rendered = await renderDocumentPreview({
          doc,
          name: snap.value.name,
          mime: snap.value.mime,
          path: snap.value.path,
          bytes: snap.value.bytes,
          text: snap.value.text,
          url: snap.value.url,
          meta: snap.value.meta,
          viewMode: currentPreviewState.viewMode,
          page: currentPreviewState.page,
          zoom: currentPreviewState.zoom,
          fitScale: currentPreviewState.fitScale,
          line: nav?.params?.line ?? null,
          anchor: nav?.params?.anchor ?? null,
          wrap: currentPreviewState.wrap,
          sheetIndex: currentPreviewState.sheetIndex,
        });
      } else {
        rendered = await renderEntityBody(snap.value);
      }
      bodyHtml = rendered.html;
    }
    if (disposed || seq !== renderSeq) {
      rendered?.dispose?.();
      return;
    }

    const modeButtons = rendered?.modes?.length
      ? `<div class="dsh-mode-switch">${rendered.modes
          .map(
            (m) =>
              `<button type="button" class="dsh-btn-sm${rendered.activeMode === m ? ' is-active' : ''}" data-dsh-act="set-mode" data-mode="${e(m)}">${e(m)}</button>`,
          )
          .join('')}</div>`
      : '';

    const quickLookBtn = rendered?.supportsQuickLook || snap.value?.kind === 'file'
      ? `<button type="button" class="dsh-btn-sm" data-dsh-act="quicklook">${e(tr(doc, '快速查看', 'Quick Look'))}</button>`
      : '';

    const wrapBtn = rendered?.supportsWrap
      ? `<button type="button" class="dsh-btn-sm${currentPreviewState.wrap ? ' is-active' : ''}" data-dsh-act="toggle-wrap">${e(tr(doc, '换行', 'Wrap'))}</button>`
      : '';

    const toolbarHtml =
      `<div class="dsh-doc-toolbar">` +
      `<span class="dsh-path-label" title="${e(address)}">${e(snap.value?.path || snap.value?.url || address)}</span>` +
      `<div class="dsh-toolbar-actions">` +
      modeButtons +
      wrapBtn +
      quickLookBtn +
      `<button type="button" class="dsh-btn-sm${navigatorOpen ? ' is-active' : ''}" data-dsh-act="toggle-nav">${e(tr(doc, '文件树', 'Files'))}</button>` +
      `<button type="button" class="dsh-btn-sm" data-dsh-act="reload">${e(tr(doc, '刷新', 'Reload'))}</button>` +
      `<button type="button" class="dsh-btn-sm" data-dsh-act="fullscreen">${e(currentPreviewState.fullscreen ? tr(doc, '退出全屏', 'Exit') : tr(doc, '全屏', 'Expand'))}</button>` +
      `<button type="button" class="dsh-btn-sm" data-dsh-act="close-all">${e(tr(doc, '关闭', 'Close'))}</button>` +
      `</div></div>`;

    const navHtml = navigatorOpen ? navigator.renderHTML() : '';

    currentPreviewCleanup?.();
    currentPreviewCleanup = null;

    const hostState = captureHostViewState(root);
    ensureDetailVisible(true);
    pBody.innerHTML =
      `<section class="dsh-viewport" data-dsh-viewport data-dsh-address="${e(address)}" data-dsh-version="${e(snap.value?.version || '')}">` +
      tabsHtml +
      toolbarHtml +
      `<div class="dsh-content-row">${navHtml}<div class="dsh-doc-body" data-dsh-doc-body>${bodyHtml}</div></div>` +
      `</section>`;

    const bodyEl = pBody.querySelector?.('[data-dsh-doc-body]');
    const mountCleanup = rendered?.mount?.(bodyEl);
    currentPreviewCleanup = () => {
      try { mountCleanup?.(); } catch {}
      try { rendered?.dispose?.(); } catch {}
    };

    restoreHostViewState(root, hostState);
  }

  async function openResource(rawUri, opts = {}) {
    const targetUri = typeof rawUri === 'string' && /^https?:\/\//i.test(rawUri.trim())
      ? webResourceAddress(rawUri.trim(), opts.title || '')
      : rawUri;
    const parsed = parseMimiResourceUri(targetUri);
    const sid = authorizeSession(ctx, parsed.sessionId || opts.sessionId, activeSessionId);
    if (sid && sidebarRight.mounted.getSnapshot() !== sid) {
      sidebarRight.mountSession(sid);
    }
    const canonicalUri = parsed.kind === 'file' && parsed.scope === 'session'
      ? sessionFileAddress(sid, parsed.path)
      : targetUri;
    previewAddress = canonicalUri;
    currentPreviewState = {
      ...initialPreviewState,
      fullscreen: currentPreviewState.fullscreen,
      wrap: currentPreviewState.wrap,
      viewMode: opts.viewMode || null,
    };

    const tabId = sidebarRight.openResource(canonicalUri, {
      sessionId: sid,
      destination: opts.destination,
      params: { line: parsed.line, anchor: parsed.anchor },
    });
    await renderViewport();
    ctx?.emit?.('mimi:resource-opened', { uri: canonicalUri, kind: parsed.kind, session_id: sid, tabId });
    return { uri: canonicalUri, parsed, tabId };
  }

  function registerArtifact(record) {
    if (!record || typeof record !== 'object') return null;
    const id = String(record.id || record.ref || record.material_id || record.output_ref || record.name || `art-${Date.now()}`);
    artifactRegistry.set(id, { ...record, id });
    return `mimi-resource://artifact/${encodeURIComponent(id)}`;
  }

  function triggerQuickLook(address) {
    const snap = resources.source(address).getSnapshot();
    const payload = {
      uri: address,
      session_id: snap.value?.sessionId || activeSessionId || '',
      path: snap.value?.path || '',
      name: snap.value?.name || '',
      mime: snap.value?.mime || '',
      url: snap.value?.url || '',
    };
    const qlHandler = globalThis.window?.webkit?.messageHandlers?.mimiQuickLook;
    if (qlHandler && typeof qlHandler.postMessage === 'function') {
      qlHandler.postMessage({ op: 'preview', ...payload });
      return { native: true, dispatched: true };
    }
    if (typeof globalThis.__mimiHost?.openQuickLook === 'function') {
      globalThis.__mimiHost.openQuickLook(payload);
      return { native: true, dispatched: true };
    }
    ctx?.ui?.toast?.(tr(doc, '当前为 Web 环境，已提供内置预览与授权原件下载。', 'Running in Web mode; using built-in preview and authorized download.'));
    return { native: false, dispatched: false };
  }

  // Delegated UI event listeners (explicit clicks only!)
  const onClick = (ev) => {
    if (disposed) return;
    const target = ev?.target;
    if (!target || typeof target.closest !== 'function') return;

    const actBtn = target.closest('[data-dsh-act]');
    if (actBtn) {
      const act = actBtn.dataset.dshAct;
      const vp = actBtn.closest('[data-dsh-viewport]');
      const address = vp?.dataset?.dshAddress;
      if (act === 'focus-tab') sidebarRight.focus(actBtn.dataset.tabId);
      else if (act === 'close-tab') sidebarRight.close(actBtn.dataset.tabId);
      else if (act === 'close-all') closeAll();
      else if (act === 'reload' && address) resources.reload(address);
      else if (act === 'set-mode') { currentPreviewState.viewMode = actBtn.dataset.mode; void renderViewport(); }
      else if (act === 'toggle-wrap') { currentPreviewState.wrap = !currentPreviewState.wrap; void renderViewport(); }
      else if (act === 'fullscreen') { currentPreviewState.fullscreen = !currentPreviewState.fullscreen; void renderViewport(); }
      else if (act === 'pdf-actual-size' || act === 'pdf-fit-width') {
        currentPreviewState.zoom = act === 'pdf-actual-size' ? 100 : null;
        currentPreviewState.fitScale = 100;
        void renderViewport();
      }
      else if (act === 'open-memory') {
        void closeAll().then(() => ctx.dispatch('memory')).catch((err) => ctx?.ui?.toast?.(err.message));
      }
      else if (act === 'quicklook' && address) triggerQuickLook(address);
      else if (act === 'open-mimi-browser' && isSafeWebUrl(actBtn.dataset.url)) {
        ctx?.emit?.('browser:action-receipt', {
          action: 'map_open_browser',
          url: actBtn.dataset.url,
          session_id: activeSessionId || '',
        });
      }
      else if (act === 'toggle-nav') {
        navigatorOpen = !navigatorOpen;
        void renderViewport();
      }
      return;
    }

    const pageBtn = target.closest('[data-dsh-pdf-page]');
    if (pageBtn && !pageBtn.disabled) {
      currentPreviewState.page = Math.max(1, Number.parseInt(pageBtn.dataset.dshPdfPage, 10) || 1);
      void renderViewport();
      return;
    }

    const zoomBtn = target.closest('[data-dsh-zoom-delta]');
    if (zoomBtn) {
      const delta = Number.parseInt(zoomBtn.dataset.dshZoomDelta, 10) || 0;
      if (currentPreviewState.zoom == null && zoomBtn.closest('[data-dsh-doc-body]')
        ?.querySelector('[data-dsh-pdf-frame-wrap]')) {
        currentPreviewState.fitScale = Math.max(25, Math.min(300, currentPreviewState.fitScale + delta));
      } else {
        currentPreviewState.zoom = Math.max(50, Math.min(300, (currentPreviewState.zoom ?? 100) + delta));
      }
      void renderViewport();
      return;
    }

    const sheetBtn = target.closest('[data-dsh-sheet-idx]');
    if (sheetBtn) {
      currentPreviewState.sheetIndex = Number.parseInt(sheetBtn.dataset.dshSheetIdx, 10) || 0;
      void renderViewport();
      return;
    }

    const treeBtn = target.closest('[data-dsh-tree-path]');
    if (treeBtn) {
      void navigator.handleAction(treeBtn.dataset.dshTreePath, treeBtn.dataset.dshTreeKind).then(() => renderViewport());
      return;
    }

    const hiddenBtn = target.closest('[data-dsh-nav-hidden]');
    if (hiddenBtn) {
      navigator.toggleHidden();
      void renderViewport();
      return;
    }

    // Explicit mimi-resource:// click interception (never auto-pop!)
    const resLink = target.closest('[data-mimi-resource], [data-mimi-resource-uri], a[href^="mimi-resource://"], a[href^="dsh-resource://"]');
    if (resLink) {
      const href = resLink.getAttribute('data-mimi-resource') || resLink.getAttribute('data-mimi-resource-uri') || resLink.getAttribute('href');
      if (href && (href.startsWith('mimi-resource://') || href.startsWith('dsh-resource://'))) {
        ev.preventDefault?.();
        void openResource(href).catch((err) => {
          ctx?.ui?.toast?.(err.message);
        });
        return;
      }
    }

    // Intercept web links inside chat or detail panel so they open in DSH right pane alongside chat
    // instead of spawning an external browser window by default.
    const webAnchor = target.closest('a[href]');
    if (
      webAnchor
      && !ev.metaKey && !ev.ctrlKey && !ev.shiftKey && !ev.altKey
      && !webAnchor.hasAttribute('download')
      && !webAnchor.closest('dialog, [data-dsh-open-external], [data-map-deep-link], [data-delivery-source-link], [data-cloud-referral-link], [data-auth-external]')
      && !webAnchor.hasAttribute('data-dsh-open-external')
      && !webAnchor.hasAttribute('data-map-deep-link')
      && !webAnchor.hasAttribute('data-delivery-source-link')
      && !webAnchor.hasAttribute('data-cloud-referral-link')
      && !webAnchor.hasAttribute('data-auth-external')
      && webAnchor.closest('#thread, #p-body')
    ) {
      const href = webAnchor.getAttribute('href') || '';
      if (isSafeWebUrl(href)) {
        ev.preventDefault?.();
        void openResource(href, { title: webAnchor.textContent?.trim() || '' }).catch((err) => {
          ctx?.ui?.toast?.(err.message);
        });
      }
    }
  };

  const onInput = (ev) => {
    const searchEl = ev?.target?.closest?.('[data-dsh-nav-search]');
    if (!searchEl) return;
    navigator.setQuery(searchEl.value);
    void renderViewport();
  };

  root?.addEventListener?.('click', onClick);
  root?.addEventListener?.('input', onInput);

  const onWindowResize = () => {
    if (disposed || !sidebarRight.isExpanded()) return;
    setTimeout(() => {
      if (!disposed && sidebarRight.isExpanded()) {
        void renderViewport();
      }
    }, 0);
  };
  globalThis.addEventListener?.('resize', onWindowResize);

  // Listen to unified preview/source/media events so there is NO second competing preview authority
  const unsubs = [];
  if (typeof ctx?.on === 'function') {
    unsubs.push(ctx.on('chat:session', (ev) => {
      if (ev?.session_id) {
        activeSessionId = ev.session_id;
        sidebarRight.mountSession(ev.session_id);
      }
    }));
    unsubs.push(ctx.on('mimi:resource-open', (detail) => {
      if (detail?.uri) void openResource(detail.uri, detail).catch((err) => ctx?.ui?.toast?.(err.message));
    }));
    unsubs.push(ctx.on('mimi:artifact-preview', (detail) => {
      if (!detail || detail.inlineOnly) return;
      const uri = registerArtifact(detail);
      const shouldOpen = detail.openInSidebar !== false && Boolean(root?.querySelector?.('#p-body'));
      if (uri && shouldOpen) void openResource(uri, { sessionId: detail.session_id }).catch(() => {});
    }));
    unsubs.push(ctx.on('mimi:sources-open', (detail) => {
      if (!detail) return;
      const ref = detail.focus_ref || detail.refs?.[0] || '';
      const candidateUrl = detail.url || detail.source_url || (typeof ref === 'string' && /^https?:\/\//i.test(ref) ? ref : '');
      if (typeof ref === 'string' && (ref.startsWith('mimi-resource://') || ref.startsWith('dsh-resource://'))) {
        void openResource(ref, { sessionId: detail.session_id }).catch((err) => ctx?.ui?.toast?.(err.message));
      } else if (isSafeWebUrl(candidateUrl)) {
        void openResource(candidateUrl, { sessionId: detail.session_id, title: detail.title || '' }).catch((err) => ctx?.ui?.toast?.(err.message));
      }
    }));
  }

  async function closeAll() {
    const sid = sidebarRight.mounted.getSnapshot();
    for (const tab of sidebarRight.tabsIn(sid)) {
      sidebarRight.close(tab.id, sid);
    }
    currentTabUnsub?.();
    currentTabUnsub = null;
    sidebarRight.hideAll(sid);
    await renderViewport();
  }

  function dispose() {
    if (disposed) return;
    disposed = true;
    currentPreviewCleanup?.();
    currentTabUnsub?.();
    root?.removeEventListener?.('click', onClick);
    root?.removeEventListener?.('input', onInput);
    globalThis.removeEventListener?.('resize', onWindowResize);
    for (const fn of unsubs) {
      try { fn?.(); } catch {}
    }
    navigator.setVisible(false);
    changeFeed.dispose();
    resources.dispose();
    if (key) controllersByRuntime.delete(key);
  }

  const controller = {
    resources,
    tabRegistry,
    previewRegistry,
    sidebarRight,
    filesClient,
    navigator,
    parseMimiResourceUri,
    openResource,
    registerArtifact,
    closeAll,
    triggerQuickLook,
    setSession(sessionId) {
      activeSessionId = sessionId;
      sidebarRight.mountSession(sessionId);
    },
    getActiveAddress() {
      const tab = sidebarRight.active();
      if (!tab) return null;
      return sidebarRight.tabDomain.occurrence(sidebarRight.mounted.getSnapshot(), tab.id)?.navigation.getSnapshot().address || tab.contentId;
    },
    dispose,
  };

  if (key) controllersByRuntime.set(key, controller);
  return controller;
}
