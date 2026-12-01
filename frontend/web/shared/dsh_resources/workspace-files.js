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

export function createWorkspaceChangeFeed(client, { pollIntervalMs = 2500 } = {}) {
  const watchers = new Map();

  function watch(sessionId, path, listener) {
    const key = JSON.stringify([sessionId, path]);
    let entry = watchers.get(key);
    if (!entry) {
      entry = { sessionId, path, listeners: new Set(), lastVersion: null, timer: null, stopped: false };
      watchers.set(key, entry);
      const poll = async () => {
        if (entry.stopped || entry.listeners.size === 0) return;
        try {
          const info = await client.stat(sessionId, path);
          if (entry.stopped) return;
          if (entry.lastVersion !== null && info?.version && info.version !== entry.lastVersion) {
            for (const fn of [...entry.listeners]) {
              try { fn({ kind: 'changed', sessionId, path, version: info.version, stat: info }); } catch {}
            }
          }
          if (info?.version) entry.lastVersion = info.version;
        } catch (err) {
          if (err?.code === 'workspace-file/not-found' && entry.lastVersion !== null) {
            entry.lastVersion = null;
            for (const fn of [...entry.listeners]) {
              try { fn({ kind: 'deleted', sessionId, path }); } catch {}
            }
          }
        }
        if (!entry.stopped && entry.listeners.size > 0 && pollIntervalMs > 0) {
          entry.timer = setTimeout(poll, pollIntervalMs);
        }
      };
      void poll();
    }
    entry.listeners.add(listener);
    return () => {
      entry.listeners.delete(listener);
      if (entry.listeners.size === 0) {
        entry.stopped = true;
        clearTimeout(entry.timer);
        watchers.delete(key);
      }
    };
  }

  function dispose() {
    for (const entry of watchers.values()) {
      entry.stopped = true;
      clearTimeout(entry.timer);
      entry.listeners.clear();
    }
    watchers.clear();
  }

  return { watch, dispose };
}
