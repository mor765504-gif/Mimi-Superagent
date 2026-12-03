// Ported from @deepseek-ai/dsh-util-workspace-path (MIT License, Copyright (c) 2026 DeepSeek)
// Pinned upstream commit: 841f76d3c51966375ebed9b25512ebce4ac02079

export const MIMI_FILE_ADDRESS_PREFIX = 'mimi-resource://file/';
export const DSH_FILE_ADDRESS_PREFIX = 'dsh-resource://file/';

function isWindowsStylePath(value) {
  return /^[A-Za-z]:[/\\]/.test(value) || value.startsWith('\\\\');
}

export function isAbsoluteWorkspacePath(path) {
  if (typeof path !== 'string') return false;
  return path.startsWith('/') || isWindowsStylePath(path);
}

export function resolveWorkspacePath(cwd, path) {
  if (isAbsoluteWorkspacePath(path)) return path;
  if (cwd === undefined || cwd === '') return path;
  const separator = isWindowsStylePath(cwd) && cwd.includes('\\') ? '\\' : '/';
  const base = cwd.replace(/[/\\]+$/, '');
  const relative = path.replace(/^(?:\.?[/\\])+/, '');
  return `${base}${separator}${relative}`;
}

export function abbreviateHomePath(path, home) {
  if (home === undefined || home === '') return path;
  if (isWindowsStylePath(path) || isWindowsStylePath(home)) return path;
  const root = home.replace(/\/+$/, '');
  if (root === '' || root === '/') return path;
  if (path.replace(/\/+$/, '') === root) return '~';
  if (path.startsWith(`${root}/`)) return `~${path.slice(root.length)}`;
  return path;
}

export function workspaceTitleOf(path) {
  const trimmed = String(path || '').replace(/[/\\]+$/, '');
  const separator = Math.max(trimmed.lastIndexOf('/'), trimmed.lastIndexOf('\\'));
  return trimmed.slice(separator + 1);
}

export function pathPartsOf(path) {
  const raw = String(path || '');
  const trimmed = raw.replace(/[/\\]+$/, '');
  if (trimmed === '') return { directory: '', name: raw };
  const cut = Math.max(trimmed.lastIndexOf('/'), trimmed.lastIndexOf('\\')) + 1;
  return { directory: trimmed.slice(0, cut), name: trimmed.slice(cut) };
}

function encodeSegment(segment) {
  return encodeURIComponent(segment).replace(/%3A/gi, ':');
}

function encodePath(path) {
  return String(path || '').split('/').map(encodeSegment).join('/');
}

function isDriveSegment(segment) {
  return segment !== undefined && /^[A-Za-z]:$/.test(segment);
}

export function sessionFileAddress(sessionId, path, { scheme = 'mimi-resource' } = {}) {
  const normalized = String(path || '').replace(/\\/g, '/').replace(/^(?:\.\/)+/, '');
  const prefix = scheme === 'dsh-resource' ? DSH_FILE_ADDRESS_PREFIX : MIMI_FILE_ADDRESS_PREFIX;
  return `${prefix}session/${encodeSegment(sessionId)}/${encodePath(normalized)}`;
}

export function absoluteFileAddress(path, { scheme = 'mimi-resource' } = {}) {
  const normalized = String(path || '').replace(/\\/g, '/');
  const unc = normalized.startsWith('//');
  const absolute = normalized.replace(/^\/+/, '');
  const prefix = scheme === 'dsh-resource' ? DSH_FILE_ADDRESS_PREFIX : MIMI_FILE_ADDRESS_PREFIX;
  return `${prefix}absolute/${unc ? '/' : ''}${encodePath(absolute)}`;
}

export function parseFileAddress(address) {
  if (typeof address !== 'string') return undefined;
  let prefix = null;
  if (address.startsWith(MIMI_FILE_ADDRESS_PREFIX)) prefix = MIMI_FILE_ADDRESS_PREFIX;
  else if (address.startsWith(DSH_FILE_ADDRESS_PREFIX)) prefix = DSH_FILE_ADDRESS_PREFIX;
  if (!prefix) return undefined;
  try {
    const end = address.search(/[?#]/);
    const body = address.slice(prefix.length, end === -1 ? undefined : end);
    const [scope, ...rest] = body.split('/');
    if (scope === 'session') {
      const [id, ...segments] = rest;
      if (id === undefined || id === '' || segments.length === 0) return undefined;
      return {
        scope,
        sessionId: decodeURIComponent(id),
        path: segments.map(decodeURIComponent).join('/'),
      };
    }
    if (scope === 'absolute') {
      const unc = rest[0] === '' && rest.length > 1;
      const segments = (unc ? rest.slice(1) : rest).map(decodeURIComponent);
      if (segments.length === 0 || segments[0] === '') return undefined;
      if (unc) return { scope, path: `//${segments.join('/')}` };
      return {
        scope,
        path: isDriveSegment(segments[0]) ? segments.join('/') : `/${segments.join('/')}`,
      };
    }
    if (scope === 'artifact') {
      const [id, ...segments] = rest;
      if (!id) return undefined;
      return {
        scope: 'artifact',
        artifactId: decodeURIComponent(id),
        path: segments.map(decodeURIComponent).join('/'),
      };
    }
    return undefined;
  } catch {
    return undefined;
  }
}

export function fileAddressFor(sessionId, cwd, path) {
  return sessionFileAddress(sessionId, resolveWorkspacePath(cwd, path));
}

export function relativizeToCwd(text, cwd) {
  if (cwd === undefined || cwd === '') return text;
  const root = cwd.replace(/[/\\]+$/, '');
  if (text.startsWith(`${root}/`) || text.startsWith(`${root}\\`)) return text.slice(root.length + 1);
  return text;
}
