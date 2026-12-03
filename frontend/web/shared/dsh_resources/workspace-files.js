// Ported from @deepseek-ai/dsh-api-workspace-files (MIT License, Copyright (c) 2026 DeepSeek)
// Pinned upstream commit: 841f76d3c51966375ebed9b25512ebce4ac02079

import { resolveFileTypeIcon } from '../icons/filetype.js';

export function resolveWorkspaceEntryIcon(entry, options = {}) {
  if (!entry || typeof entry !== 'object') return resolveFileTypeIcon('', options);
  const isDirectory = entry.type === 'directory' || entry.kind === 'directory' || options.isDirectory === true;
  return resolveFileTypeIcon(entry.name || entry.path || '', {
    ...options,
    isDirectory,
    mime: entry.mime || options.mime,
  });
}

export function workspaceDescent(root, directory) {
  if (typeof root !== 'string' || typeof directory !== 'string') return undefined;
  const posix = root.startsWith('/');
  const winAbs = /^[A-Za-z]:[/\\]/.test(root) || root.startsWith('\\\\');
  if (!posix && !winAbs) return undefined;
  const separator = posix ? '/' : '\\';
  const base = root.replace(posix ? /\/+$/u : /\\+$/u, '');
  if (directory !== base && !directory.startsWith(`${base}${separator}`)) return undefined;
  const names = directory
    .slice(base.length)
    .split(posix ? '/' : /[\\/]/u)
    .filter((name) => name !== '' && name !== '.');
  return names.includes('..') ? undefined : names.join('/');
}

export class WorkspaceFileError extends Error {
  constructor(code, message, status = 400) {
    super(message || code);
    this.code = code;
    this.status = status;
  }
}

export class WorkspaceFilesClient {
  constructor(http, { basePath = '/api/features/attachments/workspace', fetchFn = globalThis.fetch } = {}) {
    this.http = http;
    this.basePath = basePath.replace(/\/+$/, '');
    this.fetchFn = typeof fetchFn === 'function' ? (...args) => fetchFn.apply(globalThis, args) : null;
  }

  _requireSession(sessionId) {
    if (typeof sessionId !== 'string' || !sessionId.trim()) {
      throw new WorkspaceFileError('workspace-file/session-required', 'session_id is required', 401);
    }
    return sessionId.trim();
  }

  _buildUrl(op, params) {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== null && v !== '') qs.set(k, String(v));
    }
    return `${this.basePath}/${op}?${qs.toString()}`;
  }

  async _json(op, params, { signal } = {}) {
    const url = this._buildUrl(op, params);
    if (typeof this.http === 'function') {
      try {
        return await this.http(url, { method: 'GET', signal });
      } catch (err) {
        throw new WorkspaceFileError(
          err?.code || 'workspace-file/unavailable',
          err?.message || 'Workspace file request failed',
          err?.status || 503,
        );
      }
    }
    if (typeof this.fetchFn !== 'function') {
      throw new WorkspaceFileError('workspace-file/unavailable', 'No HTTP client available', 503);
    }
    const resp = await this.fetchFn(url, { method: 'GET', credentials: 'same-origin', signal });
    const data = await resp.json().catch(() => null);
    if (!resp.ok) {
      throw new WorkspaceFileError(
        data?.error?.code || 'workspace-file/unavailable',
        data?.error?.message || `HTTP ${resp.status}`,
        resp.status,
      );
    }
    return data;
  }

  async list(sessionId, path = '', { signal } = {}) {
    const sid = this._requireSession(sessionId);
    const data = await this._json('list', { session_id: sid, path }, { signal });
    if (data && Array.isArray(data.entries)) {
      return {
        ...data,
        entries: data.entries.map((entry) =>
          entry && typeof entry === 'object' && !entry.icon
            ? { ...entry, icon: resolveWorkspaceEntryIcon(entry) }
            : entry,
        ),
      };
    }
    return data;
  }

  async stat(sessionId, path, { signal } = {}) {
    const sid = this._requireSession(sessionId);
    return this._json('stat', { session_id: sid, path }, { signal });
  }

  async read(sessionId, path, { offset = 1, limit = 400, signal } = {}) {
    const sid = this._requireSession(sessionId);
    return this._json('read', { session_id: sid, path, offset, limit }, { signal });
  }

  async meta(sessionId, path, { signal } = {}) {
    const sid = this._requireSession(sessionId);
    return this._json('meta', { session_id: sid, path }, { signal });
  }

  rawUrl(sessionId, path) {
    const sid = this._requireSession(sessionId);
    return this._buildUrl('raw', { session_id: sid, path });
  }

  async readBytes(sessionId, path, { signal } = {}) {
    const sid = this._requireSession(sessionId);
    const url = this.rawUrl(sid, path);
    if (typeof this.fetchFn === 'function') {
      const resp = await this.fetchFn(url, { method: 'GET', credentials: 'same-origin', signal });
      if (!resp.ok) {
        const data = await resp.json().catch(() => null);
        throw new WorkspaceFileError(
          data?.error?.code || 'workspace-file/unavailable',
          data?.error?.message || `HTTP ${resp.status}`,
          resp.status,
        );
      }
      const buf = await resp.arrayBuffer();
      return {
        bytes: new Uint8Array(buf),
        version: resp.headers?.get?.('X-Mimi-Resource-Version') || null,
        mime: resp.headers?.get?.('Content-Type')?.split(';', 1)[0]?.trim() || 'application/octet-stream',
        sha256: resp.headers?.get?.('X-Mimi-Resource-SHA256') || null,
      };
    }
    if (typeof this.http === 'function') {
      const res = await this.http(url, { method: 'GET', signal });
      if (res instanceof Uint8Array) return { bytes: res, version: null, mime: 'application/octet-stream', sha256: null };
      if (res && typeof res.content_base64 === 'string') {
        const raw = atob(res.content_base64);
        const bytes = Uint8Array.from(raw, (c) => c.charCodeAt(0));
        return { bytes, version: res.version || null, mime: res.mime || 'application/octet-stream', sha256: res.sha256 || null };
      }
    }
    throw new WorkspaceFileError('workspace-file/unavailable', 'No byte transport available', 503);
  }
}

export function createWorkspaceChangeFeed(client, { pollIntervalMs = 2500, doc } = {}) {
  const watchers = new Map();
  let disposed = false;

  function schedule(entry) {
    if (entry.timer !== null || entry.controller || !entry.listeners.size || doc?.hidden) return;
    entry.timer = setTimeout(() => {
      entry.timer = null;
      void poll(entry);
    }, pollIntervalMs);
  }

  async function poll(entry) {
    if (doc?.hidden || !entry.listeners.size) return;
    const { sessionId, path, directory, listeners } = entry;
    const controller = new AbortController();
    entry.controller = controller;
    try {
      const operation = directory ? client.list : client.stat;
      const stat = await operation.call(client, sessionId, path, { signal: controller.signal });
      if (controller.signal.aborted || doc?.hidden) return;
      const version = entry.versionOf(stat);
      if (version != null && version !== entry.version) {
        const kind = entry.version == null ? 'created' : 'changed';
        entry.version = version;
        for (const fn of [...listeners]) {
          try { fn({ kind, stat }); } catch {}
        }
      }
    } catch (err) {
      if (controller.signal.aborted || doc?.hidden) return;
      if ((err?.code === 'workspace-file/not-found' || err?.status === 404) && entry.version != null) {
        entry.version = null;
        for (const fn of [...listeners]) {
          try { fn({ kind: 'deleted', error: err }); } catch {}
        }
      }
    } finally {
      entry.controller = null;
      schedule(entry);
    }
  }

  function watch(sessionId, path, listener, { initial, directory = false } = {}) {
    if (disposed || !(pollIntervalMs > 0) || !Number.isFinite(pollIntervalMs)) return () => {};
    const key = JSON.stringify([sessionId, path, directory]);
    let entry = watchers.get(key);
    if (!entry) {
      const versionOf = directory
        ? (listing) => Array.isArray(listing?.entries) ? JSON.stringify([listing.entries, listing.truncated]) : null
        : (stat) => stat?.version ?? null;
      entry = { sessionId, path, directory, versionOf, version: versionOf(initial),
        listeners: new Set(), timer: null, controller: null };
      watchers.set(key, entry);
    }
    entry.listeners.add(listener);
    schedule(entry);
    return () => {
      if (!entry.listeners.delete(listener)) return;
      if (!entry.listeners.size) {
        stop(entry);
        watchers.delete(key);
      }
    };
  }

  function stop(entry) {
    clearTimeout(entry.timer);
    entry.timer = null;
    entry.controller?.abort();
  }

  function onVisibility() {
    for (const entry of watchers.values()) {
      if (doc.hidden) stop(entry);
      else schedule(entry);
    }
  }

  if (pollIntervalMs > 0) doc?.addEventListener?.('visibilitychange', onVisibility);

  function dispose() {
    disposed = true;
    doc?.removeEventListener?.('visibilitychange', onVisibility);
    for (const entry of watchers.values()) {
      entry.listeners.clear();
      stop(entry);
    }
    watchers.clear();
  }

  return { watch, dispose };
}
