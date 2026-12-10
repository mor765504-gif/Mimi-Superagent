import { renderFileTypeIconHTML } from '../../shared/icons/filetype.js';
import { sessionFileAddress } from '../../shared/dsh_resources/workspace-path.js';
import { escapeHTML as escape } from '../../shared/dsh_resources/document-preview.js';

const sizeLabel = (size) => size >= 1048576 ? `${(size / 1048576).toFixed(2)} MB`
  : size >= 1024 ? `${Math.round(size / 1024)} KB` : `${size} B`;

function materialRows(attachments, label) {
  return attachments.filter((att) => att?.material_ref && att.session_id && att.request_key).map((att) => {
    const ref = att.material_ref;
    const name = ref.original_name || att.request_key;
    const mime = ref.mime || 'application/octet-stream';
    const size = sizeLabel(Number(att.bytes ?? ref.size ?? 0));
    const sha = ref.sha256 ? ` · sha256:${ref.sha256.slice(0, 12)}` : '';
    return `<button type="button" class="plain-row" data-act="attachment-original" data-library-item="true" data-status="${escape(att.status)}" data-message-id="${escape(att.message_id)}" data-session="${escape(att.session_id)}" data-key="${escape(att.request_key)}" data-material-id="${escape(ref.material_id)}" data-sha256="${escape(ref.sha256)}">` +
      `<span class="row-icon">${renderFileTypeIconHTML(name, { mime, size: 18, ariaHidden: true })}</span><span class="row-body"><b>${escape(name)}</b><small>${escape(`${mime} · ${size}${sha}`)}</small></span><span class="row-spacer"></span><span class="row-end">${escape(label(att.status || 'registered'))}</span></button>`;
  }).join('');
}

function workspaceRows({ entries, path, sessionId, say }) {
  const parent = path.split('/').slice(0, -1).join('/');
  const back = path ? `<button type="button" class="ghost" data-library-directory="${escape(parent)}">${say('上一级', 'Parent folder')}</button>` : '';
  return back + entries.map((entry) => {
    const relative = path ? `${path}/${entry.name}` : entry.name;
    const directory = entry.type === 'directory';
    const target = directory
      ? `data-library-directory="${escape(relative)}"`
      : `data-mimi-resource="${escape(sessionFileAddress(sessionId, relative))}"`;
    const icon = renderFileTypeIconHTML(entry.name, { isDirectory: directory, size: 18, ariaHidden: true });
    return `<button type="button" class="plain-row" data-library-workspace-item ${target}><span class="row-icon">${icon}</span>` +
      `<span class="row-body"><b>${escape(entry.name)}</b><small>${say('工作区', 'Workspace')}</small></span>` +
      `<span class="row-spacer"></span><span class="row-end">${directory ? '' : escape(sizeLabel(entry.size))}</span></button>`;
  }).join('');
}

export function mountWorkspaceLibrary(ctx, { doc, resourceHost, label, pollIntervalMs = doc?.defaultView && !ctx.fixture ? 2500 : 0 }) {
  const root = ctx.root;
  const say = (zh, en) => doc?.documentElement?.lang?.toLowerCase().startsWith('en') ? en : zh;
  const allowed = (id) => ctx.auth?.allowed_sessions?.includes(id);
  let sessionId = ctx.auth?.allowed_sessions?.[0] || null;
  let path = '';
  let host = null;
  let state = null;

  function stop() {
    clearTimeout(state?.timer);
    state?.controller?.abort();
    state = null;
  }

  function paint(current) {
    const workspace = current.workspace;
    const files = workspaceRows({ entries: workspace?.entries || [], path, sessionId, say });
    const materials = materialRows(current.attachments, label);
    const notice = [
      current.materialsError && say('会话附件暂不可用。', 'Chat attachments are unavailable.'),
      workspace?.error && say('工作区文件暂不可用。', 'Workspace files are unavailable.'),
      workspace?.truncated && say('工作区文件列表已截断。', 'The workspace file list is truncated.'),
      path && !workspace?.entries?.length && !workspace?.error && say('此文件夹为空。', 'This folder is empty.'),
    ].filter(Boolean).map((message) => `<p role="status">${escape(message)}</p>`).join('');
    const html = materials + files + notice;
    if (html !== current.html) {
      current.wrap.innerHTML = html;
      current.html = html;
    }
    const empty = host.querySelector('[data-r2-library-empty="true"]');
    if (empty) empty.hidden = Boolean(html);
  }

  async function poll(current) {
    if (current !== state || current.polling || doc?.hidden || !allowed(sessionId)) return;
    clearTimeout(current.timer);
    current.polling = true;
    let latest;
    try {
      latest = await resourceHost.filesClient.list(sessionId, path, { signal: current.controller.signal });
    } catch (error) {
      const notConfigured = error?.code === 'workspace_not_configured';
      latest = { error: !notConfigured, notConfigured };
    } finally {
      current.polling = false;
    }
    if (current !== state || doc?.hidden) return;
    current.workspace = latest;
    paint(current);
    if (pollIntervalMs > 0 && !doc?.hidden && !latest?.notConfigured) current.timer = setTimeout(() => void poll(current), pollIntervalMs);
  }

  function refresh(force = false) {
    const nextHost = ctx.prototype?.get?.('view') === 'a2' && root?.querySelector?.('[data-r2-library-view="true"]');
    if (!force && host === nextHost) return;
    stop();
    if (host !== nextHost) path = '';
    host = nextHost;
    if (!host || ctx.auth?.authenticated !== true) return;
    if (!ctx.fixture) {
      for (const row of host.querySelectorAll('[data-act="feed"]')) row.remove();
      if (!host.querySelector('[data-r2-library-empty="true"]')) {
        const empty = doc.createElement('div');
        empty.className = 'plain-empty';
        empty.setAttribute('data-r2-library-empty', 'true');
        empty.textContent = say('暂无工作区文件或会话附件。', 'No workspace files or chat attachments yet.');
        host.append(empty);
      }
    }
    let wrap = host.querySelector('[data-library-live-list]');
    if (!wrap) {
      wrap = doc.createElement('div');
      wrap.setAttribute('data-library-live-list', 'true');
      host.append(wrap);
    }
    const current = { controller: new AbortController(), wrap, attachments: [], workspace: null };
    state = current;
    wrap.innerHTML = '';
    void (async () => {
      try {
        const response = await ctx.http('/api/features/attachments/library', { signal: current.controller.signal });
        current.attachments = response?.attachments || [];
      } catch {
        current.materialsError = true;
      }
      if (current === state) paint(current);
    })();
    void poll(current);
  }

  const onClick = (event) => {
    const button = event.target?.closest?.('[data-library-directory]');
    if (!button || !host?.contains(button)) return;
    path = button.dataset.libraryDirectory;
    refresh(true);
  };
  const onVisibility = () => {
    if (doc?.hidden) clearTimeout(state?.timer);
    else if (state) void poll(state);
  };
  const offs = [
    ...['shell:view', 'shell:render-thread', 'shell:ready'].map((event) => ctx.on(event, () => refresh())),
    ctx.on('chat:session', (event) => {
      if (!allowed(event.session_id) || sessionId === event.session_id) return;
      sessionId = event.session_id;
      path = '';
      refresh(true);
    }),
    ctx.on('auth:stale', () => {
      stop();
      host?.querySelector('[data-library-live-list]')?.remove();
      const empty = host?.querySelector('[data-r2-library-empty="true"]');
      if (empty) empty.hidden = false;
      host = null;
    }),
  ];
  root?.addEventListener?.('click', onClick);
  doc?.addEventListener?.('visibilitychange', onVisibility);
  refresh();
  return () => {
    stop();
    offs.forEach((off) => off?.());
    root?.removeEventListener?.('click', onClick);
    doc?.removeEventListener?.('visibilitychange', onVisibility);
  };
}
