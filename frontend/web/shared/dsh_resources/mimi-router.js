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
  WorkspaceFileError,
  WorkspaceFilesClient,
  createWorkspaceChangeFeed,
} from './workspace-files.js';
import { ResourceRegistry, protocolOf } from './resources.js';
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
  const changeFeed = createWorkspaceChangeFeed(filesClient, { pollIntervalMs: options.pollIntervalMs ?? 0 });

  const artifactRegistry = new Map();
  const kindResolvers = new Map(Object.entries(options.resolvers || {}));
  const safeProtoView = () => {
    try { return ctx?.prototype?.get?.('view') || null; } catch { return null; }
  };
  let activeSessionId = options.sessionId || safeProtoView() || ctx?.auth?.allowed_sessions?.[0] || null;
  let hostSnapshotBeforeOpen = null;
  let panelPrevSnapshot = null;
  let navigatorOpen = false;
  let currentPreviewCleanup = null;
  let currentTabUnsub = null;
  let renderSeq = 0;
  let currentPreviewState = {
    viewMode: null,
    page: 1,
    zoom: 100,
    wrap: true,
    sheetIndex: 0,
    fullscreen: false,
  };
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
      const stat = await filesClient.stat(sid, parsed.path, { signal });
      if (signal.aborted) return;
      const payload = await loadFilePreviewPayload(sid, parsed.path, stat, { signal });
      if (signal.aborted) return;
      yield { ok: true, value: payload };

      // Subscribe to live version changes while resource is held open
      let pendingResolve = null;
      const queue = [];
      const stopWatch = changeFeed.watch(sid, parsed.path, (ev) => {
        queue.push(ev);
        if (pendingResolve) {
          const res = pendingResolve;
          pendingResolve = null;
          res();
        }
      });
      const onAbort = () => {
        stopWatch();
        if (pendingResolve) {
          const res = pendingResolve;
          pendingResolve = null;
          res();
        }
      };
      signal.addEventListener('abort', onAbort, { once: true });
      try {
        while (!signal.aborted) {
          if (!queue.length) {
            await new Promise((r) => { pendingResolve = r; });
          }
          if (signal.aborted) break;
          const ev = queue.shift();
          if (ev?.kind === 'deleted') {
            yield { ok: false, error: { code: 'workspace-file/not-found', message: 'File was removed' } };
            break;
          }
          if (ev?.kind === 'changed') {
            const nextPayload = await loadFilePreviewPayload(sid, parsed.path, ev.stat, { signal });
            if (!signal.aborted) yield { ok: true, value: nextPayload };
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
      async *open(address) {
        const parsed = parseMimiResourceUri(address);
        try {
          const data = await resolveNonFileResource(parsed);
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

  async function resolveNonFileResource(parsed) {
    const custom = kindResolvers.get(parsed.kind);
    if (typeof custom === 'function') {
      return await custom(parsed, { ctx, sessionId: activeSessionId });
    }
    if (parsed.kind === 'artifact') {
      const record = artifactRegistry.get(parsed.id);
      if (!record) throw new ResourceRoutingError('ARTIFACT_NOT_FOUND', 'Artifact not registered in this session', 404);
      authorizeSession(ctx, record.session_id || parsed.sessionId, activeSessionId);
      return { title: record.name || parsed.id, artifact: record };
    }
    if (parsed.kind === 'task') {
      const tasks = ctx?.prototype?.get?.('TASKS') || [];
      const found = tasks.find((t) => String(t.id) === String(parsed.id));
      return {
        title: found?.name || `Task ${parsed.id}`,
        task: found || { id: parsed.id, name: parsed.id, status: 'UNKNOWN' },
      };
    }
    if (parsed.kind === 'concept') {
      return {
        title: parsed.query.title || parsed.id,
        summary: parsed.query.summary || tr(doc, '受控知识概念卡（仅点击查看，不自动弹出）。', 'Controlled concept reference (opens only on explicit click).'),
        source_ref: parsed.query.source_ref || null,
      };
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
    if (parsed.kind === 'device' || parsed.kind === 'connector') {
      return {
        title: parsed.query.title || `${parsed.kind}:${parsed.id}`,
        status: parsed.query.status || 'UNKNOWN',
        readOnly: true,
        scopes: parsed.query.scopes ? parsed.query.scopes.split(',') : [],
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
  if (activeSessionId) sidebarRight.mountSession(activeSessionId);

  const navigator = createWorkspaceNavigator({
    filesClient,
    doc,
    onOpenResource: (address) => {
      navigatorOpen = false;
      void openResource(address);
    },
  });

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
    if (hostSnapshotBeforeOpen) {
      restoreHostViewState(root, hostSnapshotBeforeOpen);
      hostSnapshotBeforeOpen = null;
    }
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
        wrap: currentPreviewState.wrap,
        sheetIndex: currentPreviewState.sheetIndex,
      });
    }
    if (value.kind === 'task') {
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
    return Promise.resolve({
      category: value.kind,
      html:
        `<div class="dsh-entity-card" data-dsh-entity="${e(value.kind)}">` +
        `<h4>${e(value.title || value.kind)}</h4>` +
        (value.status ? `<div class="dsh-meta-row"><span class="dsh-pill">${e(value.status)}</span></div>` : '') +
        (value.summary ? `<p>${e(value.summary)}</p>` : '') +
        (Array.isArray(value.scopes) && value.scopes.length ? `<div class="dsh-meta-row">${value.scopes.map((s) => `<span class="dsh-pill">${e(s)}</span>`).join('')}</div>` : '') +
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
    ensureDetailVisible(true);
    if (pTitle) pTitle.textContent = activeTab.title || tr(doc, '资源预览', 'Resource preview');

    const occ = sidebarRight.tabDomain.occurrence(sessionId, activeTab.id);
    const nav = occ?.navigation.getSnapshot();
    const address = nav?.address || activeTab.contentId;
    const snap = resources.source(address).getSnapshot();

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

    // Preserve chat scrollTop / draft state when opening or switching tabs
    if (hostSnapshotBeforeOpen) {
      restoreHostViewState(root, hostSnapshotBeforeOpen);
    }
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
    if (!hostSnapshotBeforeOpen) {
      hostSnapshotBeforeOpen = captureHostViewState(root);
    }
    currentPreviewState = {
      ...currentPreviewState,
      viewMode: opts.viewMode || null,
      page: 1,
      sheetIndex: 0,
    };
    const canonicalUri = parsed.kind === 'file' && parsed.scope === 'session'
      ? sessionFileAddress(sid, parsed.path)
      : targetUri;

    currentTabUnsub?.();
    const source = resources.source(canonicalUri);
    currentTabUnsub = source.subscribe(() => {
      void renderViewport();
    });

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
        if (navigatorOpen && activeSessionId) {
          void navigator.openSession(activeSessionId).then(() => renderViewport());
        } else {
          void renderViewport();
        }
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
      currentPreviewState.zoom = Math.max(50, Math.min(300, currentPreviewState.zoom + delta));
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
