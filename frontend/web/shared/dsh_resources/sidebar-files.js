// Ported from @deepseek-ai/dsh-client-ui-sidebar-files (MIT License, Copyright (c) 2026 DeepSeek)
// Pinned upstream commit: 841f76d3c51966375ebed9b25512ebce4ac02079

import { sessionFileAddress } from './workspace-path.js';
import { renderFileTypeIconHTML, resolveFileTypeIcon } from '../icons/filetype.js';

export function isHiddenEntry(entry) {
  return String(entry?.name || '').startsWith('.');
}

export function treeRootOf(root) {
  return String(root || '').replace(/[/\\]+$/, '');
}

export function childPath(parent, name) {
  const base = String(parent || '').replace(/[/\\]+$/, '');
  return base ? `${base}/${name}` : name;
}

export function parentOf(tree, path) {
  const idx = String(path || '').lastIndexOf('/');
  const parent = idx <= 0 ? '' : path.slice(0, idx);
  return parent === treeRootOf(tree.root) ? tree.root : parent;
}

export function failureLine(failure, lang = 'zh') {
  const en = String(lang).startsWith('en');
  switch (failure?.code) {
    case 'workspace-file/not-found':
      return en ? 'Directory not found.' : '目录不存在。';
    case 'workspace-file/outside-workspace':
    case 'outside_workspace':
    case 'symlink_escape_forbidden':
      return en ? 'Path outside authorized workspace.' : '路径超出授权工作区范围。';
    case 'workspace-file/not-directory':
      return en ? 'Not a directory.' : '不是有效目录。';
    default:
      return failure?.message || (en ? 'Workspace files unavailable.' : '工作区文件暂不可用。');
  }
}

export function workspaceEntries(levels, showHidden = false) {
  const ready = Object.entries(levels || {})
    .filter(([, level]) => level?.kind === 'ready')
    .map(([path, level]) => ({ path, level: level.level }));
  const hiddenPrefixes = showHidden
    ? []
    : ready.flatMap(({ path, level }) =>
        (level.entries || [])
          .filter((entry) => entry.type === 'directory' && isHiddenEntry(entry))
          .map((entry) => `${childPath(path, entry.name)}/`),
      );
  return ready
    .filter(({ path }) => !hiddenPrefixes.some((prefix) => `${path}/`.startsWith(prefix)))
    .flatMap(({ path, level }) =>
      (level.entries || [])
        .filter((entry) => showHidden || !isHiddenEntry(entry))
        .map((entry) => ({
          path: childPath(path, entry.name),
          name: entry.name,
          meta: { kind: entry.type, size: entry.size ?? null, mtime: entry.mtime ?? null },
        })),
    );
}

export function workspaceDirectoryStates(tree, showHidden = false, lang = 'zh') {
  const out = {};
  for (const [path, level] of Object.entries(tree.levels || {})) {
    if (level.kind === 'loading') {
      out[path] = { loading: true, error: null, emptyHiddenOnly: false };
    } else if (level.kind === 'error') {
      out[path] = { loading: false, error: failureLine(level.failure, lang), emptyHiddenOnly: false };
    } else {
      const entries = level.level?.entries || [];
      const visible = showHidden ? entries : entries.filter((e) => !isHiddenEntry(e));
      out[path] = {
        loading: false,
        error: null,
        truncated: Boolean(level.level?.truncated),
        emptyHiddenOnly: entries.length > 0 && visible.length === 0,
      };
    }
  }
  return out;
}

const escapeHTML = (s) =>
  String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

export function createWorkspaceNavigator({ filesClient, onOpenResource, doc = globalThis.document }) {
  let state = {
    sessionId: null,
    root: '',
    expandedDirs: new Set(['']),
    levels: {},
    query: '',
    showHidden: false,
    selectedPath: null,
  };

  async function loadDir(dirPath = '') {
    if (!state.sessionId || !filesClient) return;
    state.levels[dirPath] = { kind: 'loading' };
    try {
      const res = await filesClient.list(state.sessionId, dirPath);
      state.root = res.root || state.root || '';
      state.levels[dirPath] = { kind: 'ready', level: { entries: res.entries || [], truncated: Boolean(res.truncated) } };
    } catch (err) {
      state.levels[dirPath] = { kind: 'error', failure: err };
    }
  }

  function filteredEntries() {
    const entries = workspaceEntries(state.levels, state.showHidden);
    const q = state.query.trim().toLowerCase();
    if (!q) return entries;
    return entries.filter((entry) => entry.name.toLowerCase().includes(q) || entry.path.toLowerCase().includes(q));
  }

  function renderHTML() {
    const en = (doc?.documentElement?.lang || '').startsWith('en');
    const entries = filteredEntries();
    const rootState = workspaceDirectoryStates(state, state.showHidden, en ? 'en' : 'zh')[''];
    const listHtml = rootState?.error
      ? `<p class="dsh-nav-error" role="status">${escapeHTML(rootState.error)}</p>`
      : entries.length === 0
        ? `<p class="dsh-nav-empty">${escapeHTML(rootState?.loading ? (en ? 'Loading workspace…' : '加载工作区中…') : (en ? 'No matching files.' : '暂无匹配文件。'))}</p>`
        : `<ul class="dsh-tree" role="tree">${entries
            .map((entry) => {
              const depth = entry.path.split('/').length - 1;
              const isDir = entry.meta.kind === 'directory';
              const active = state.selectedPath === entry.path ? ' is-selected' : '';
              const expanded = state.expandedDirs.has(entry.path);
              const ft = resolveFileTypeIcon(entry.name, { isDirectory: isDir, open: expanded, mime: entry.meta.mime });
              const iconHtml = renderFileTypeIconHTML(entry.name, { isDirectory: isDir, open: expanded, mime: entry.meta.mime, size: 15, ariaHidden: true });
              return (
                `<li role="treeitem" aria-level="${depth + 1}"${isDir ? ` aria-expanded="${expanded ? 'true' : 'false'}"` : ''}>` +
                `<button type="button" class="dsh-tree-item${active}" style="--dsh-depth:${depth}" data-dsh-tree-path="${escapeHTML(entry.path)}" data-dsh-tree-kind="${escapeHTML(entry.meta.kind)}" data-dsh-filetype="${escapeHTML(ft.id)}">` +
                `<span class="dsh-tree-icon" aria-hidden="true">${isDir ? `<span class="dsh-tree-chevron">${expanded ? '▾' : '▸'}</span>` : ''}${iconHtml}</span>` +
                `<span class="dsh-tree-name">${escapeHTML(entry.name)}</span>` +
                `</button></li>`
              );
            })
            .join('')}</ul>`;

    return (
      `<div class="dsh-navigator" data-dsh-navigator>` +
      `<div class="dsh-nav-controls">` +
      `<input type="search" class="dsh-nav-search" data-dsh-nav-search value="${escapeHTML(state.query)}" placeholder="${escapeHTML(en ? 'Filter files…' : '筛选文件…')}">` +
      `<button type="button" class="dsh-btn-sm" data-dsh-nav-hidden aria-pressed="${state.showHidden ? 'true' : 'false'}">${escapeHTML(en ? 'Hidden' : '隐藏项')}</button>` +
      `</div>` +
      `<div class="dsh-nav-list">${listHtml}</div>` +
      `</div>`
    );
  }

  async function openSession(sessionId) {
    if (state.sessionId !== sessionId) {
      state = {
        sessionId,
        root: '',
        expandedDirs: new Set(['']),
        levels: {},
        query: '',
        showHidden: false,
        selectedPath: null,
      };
    }
    await loadDir('');
  }

  async function toggleDir(dirPath) {
    if (state.expandedDirs.has(dirPath)) {
      state.expandedDirs.delete(dirPath);
      return;
    }
    state.expandedDirs.add(dirPath);
    if (!state.levels[dirPath]) await loadDir(dirPath);
  }

  async function handleAction(targetPath, kind) {
    if (kind === 'directory') {
      await toggleDir(targetPath);
      return null;
    }
    state.selectedPath = targetPath;
    if (state.sessionId && typeof onOpenResource === 'function') {
      const address = sessionFileAddress(state.sessionId, targetPath);
      onOpenResource(address, { path: targetPath, sessionId: state.sessionId });
      return address;
    }
    return null;
  }

  return {
    getState: () => state,
    openSession,
    loadDir,
    toggleDir,
    setQuery(q) { state.query = String(q || ''); },
    toggleHidden() { state.showHidden = !state.showHidden; },
    setSelectedPath(p) { state.selectedPath = p; },
    handleAction,
    renderHTML,
  };
}
