const english = doc => (doc?.documentElement?.lang || globalThis.document?.documentElement?.lang || '').startsWith('en');
const copy = (doc, zh, en) => (english(doc) ? en : zh);

const KIND_LABELS = {
  material: ['材料', 'Material'],
  artifact: ['产物', 'Artifact'],
  source: ['来源', 'Source'],
  control_state: ['控件', 'Control'],
  plugin_tool: ['工具', 'Tool'],
  agent_result: ['结果', 'Result'],
};

function shortChecksum(checksum) {
  if (typeof checksum !== 'string') return '';
  const cleaned = checksum.trim();
  const hex = cleaned.replace(/^sha256:/i, '');
  if (!hex) return '';
  return `sha256:${hex.slice(0, 8)}`;
}

function displayHost(url) {
  if (typeof url !== 'string' || !url.trim()) return '';
  try {
    const parsed = new URL(url);
    return parsed.hostname + (parsed.pathname && parsed.pathname !== '/' ? parsed.pathname.slice(0, 24) : '');
  } catch {
    return url.slice(0, 32);
  }
}

export const COMPOSER_CONTROL_CSS = `
.round.stop-gen[hidden],
.chat-queue-tray[hidden],
.composer-busy-actions[hidden],
.composer-objects-tray[hidden],
.composer-turn-error[hidden],
.comp.recording [data-act="chat:stop"] {
  display: none !important;
}
.round.stop-gen {
  color: var(--on-solid, #fff);
  background: var(--solid, radial-gradient(120% 120% at 30% 20%, #5A606E, #1A1C22));
}
.round.stop-gen .stopsq {
  width: 13px;
  height: 13px;
  border-radius: 3.5px;
  background: currentColor;
}
.round.stop-gen[data-stop-state="stopping"] {
  opacity: 0.58;
  cursor: progress;
}
.chat-queue-tray {
  max-width: 760px;
  margin: 0 auto 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.chat-queue-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink-2);
  padding: 0 10px;
}
.chat-queue-row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 36px;
  padding: 4px 8px 4px 12px;
  border-radius: 14px;
  background: var(--sheet);
  box-shadow: var(--hi), 0 0 0 1px var(--line), var(--shadow-1);
  font-size: 13px;
}
.chat-queue-idx {
  font-size: 11px;
  font-weight: 700;
  color: var(--ink-3);
  font-variant-numeric: tabular-nums;
}
.chat-queue-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--mist);
  color: var(--ink-2);
}
.chat-queue-text {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--ink);
}
.chat-queue-acts {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.chat-queue-acts button,
.composer-busy-actions button,
.composer-turn-error-acts button {
  height: 26px;
  padding: 0 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  background: var(--mist);
  color: var(--ink-2);
}
.chat-queue-acts button:hover,
.composer-busy-actions button:hover:not(:disabled),
.composer-turn-error-acts button:hover {
  background: var(--mist-2);
  color: var(--ink);
}
.composer-busy-actions {
  max-width: 760px;
  margin: 0 auto 6px;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding: 0 8px;
}
.composer-busy-actions button[aria-pressed="true"] {
  background: var(--solid, #1A1C22);
  color: var(--on-solid, #fff);
}
.composer-busy-actions button:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.composer-objects-tray {
  max-width: 760px;
  margin: 0 auto 6px;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding: 0 8px;
}
.composer-obj-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  min-height: 28px;
  padding: 2px 6px 2px 9px;
  border-radius: 999px;
  background: var(--sheet);
  box-shadow: var(--hi), 0 0 0 1px var(--line);
  font-size: 12px;
  color: var(--ink);
}
.composer-obj-kind {
  font-size: 10px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--mist);
  color: var(--ink-2);
  flex-shrink: 0;
}
.composer-obj-title {
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 500;
}
.composer-obj-link {
  color: var(--ink-2);
  text-decoration: underline;
  font-size: 11px;
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.composer-obj-ver,
.composer-obj-sha,
.composer-obj-pending {
  font-size: 11px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  color: var(--ink-3);
  flex-shrink: 0;
}
.composer-obj-rm {
  width: 20px;
  height: 20px;
  border-radius: 999px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 13px;
  line-height: 1;
  background: transparent;
  color: var(--ink-3);
}
.composer-obj-rm:hover {
  background: var(--mist);
  color: var(--ink);
}
.composer-turn-error {
  max-width: 760px;
  margin: 0 auto 8px;
  padding: 8px 12px;
  border-radius: 14px;
  background: var(--sheet);
  box-shadow: var(--hi), 0 0 0 1px rgba(217, 68, 68, 0.45), var(--shadow-1);
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  color: var(--ink);
}
.composer-turn-error-copy {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 1;
}
.composer-turn-error-copy strong {
  font-size: 12px;
  font-weight: 700;
}
.composer-turn-error-copy span {
  color: var(--ink-2);
}
.composer-turn-error-acts {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}
`;

function extractPastedFiles(clipboardData) {
  if (!clipboardData) return [];
  const direct = [...(clipboardData.files || [])].filter(Boolean);
  const rawFiles = direct.length
    ? direct
    : [...(clipboardData.items || [])]
        .filter(item => item && item.kind === 'file' && typeof item.getAsFile === 'function')
        .map(item => item.getAsFile())
        .filter(Boolean);
  return rawFiles.map((file, idx) => {
    if (file.name && String(file.name).trim()) return file;
    const ext = (String(file.type || '').split('/')[1] || 'bin').replace(/[^a-z0-9]/gi, '') || 'bin';
    if (typeof File === 'function' && file instanceof Blob) {
      return new File([file], `pasted-${idx + 1}.${ext}`, {type: file.type || 'application/octet-stream'});
    }
    return file;
  });
}

export function deriveRunPhase(session, isStopping = false) {
  if (!session) return 'idle';
  if (isStopping || session.status === 'stopping') return 'stopping';
  if (session.status === 'submitting' || session.status === 'running') return 'running';
  return 'idle';
}

export function createComposerControl(ctx, {
  getActiveSessionId,
  getSession,
  isStopping,
  getQueueItems,
  getSteerCapability,
  hasStagedAttachments,
  getComposerObjects,
  getTurnError,
  onPasteError,
} = {}) {
  const doc = ctx.root?.ownerDocument || globalThis.document;
  const composer = ctx.slots?.composer || ctx.root?.querySelector?.('#composer') || null;
  const comp = ctx.slots?.comp || ctx.root?.querySelector?.('#comp') || null;
  const inputEl = ctx.slots?.input || ctx.root?.querySelector?.('#input') || null;
  const sendBtn = comp?.querySelector?.('.round.send') || null;
  const recBtn = comp?.querySelector?.('[data-act="stop-rec"]') || null;

  const submitModes = new Map();
  let createdStopBtn = false;
  let createdQueueTray = false;
  let createdBusyBar = false;
  let createdObjectsTray = false;
  let createdErrorBanner = false;
  let stopBtn = comp?.querySelector?.('[data-act="chat:stop"]') || null;
  let queueTray = composer?.querySelector?.('[data-chat-queue]') || null;
  let busyBar = composer?.querySelector?.('[data-composer-busy-actions]') || null;
  let objectsTray = composer?.querySelector?.('[data-composer-objects]') || null;
  let errorBanner = composer?.querySelector?.('[data-composer-turn-error]') || null;

  if (!stopBtn && comp && doc?.createElement) {
    stopBtn = doc.createElement('button');
    stopBtn.className = 'round stop-gen';
    stopBtn.type = 'button';
    stopBtn.dataset.act = 'chat:stop';
    stopBtn.hidden = true;
    const sq = doc.createElement('span');
    sq.className = 'stopsq';
    sq.setAttribute('aria-hidden', 'true');
    stopBtn.append(sq);
    if (recBtn && recBtn.parentElement === comp) {
      comp.insertBefore(stopBtn, recBtn);
    } else {
      comp.append(stopBtn);
    }
    createdStopBtn = true;
  }

  if (!queueTray && composer && doc?.createElement) {
    queueTray = doc.createElement('div');
    queueTray.className = 'chat-queue-tray';
    queueTray.dataset.chatQueue = '';
    queueTray.setAttribute('aria-live', 'polite');
    queueTray.hidden = true;
    if (comp && comp.parentElement === composer) {
      composer.insertBefore(queueTray, comp);
    } else {
      composer.prepend?.(queueTray);
    }
    createdQueueTray = true;
  }

  if (!errorBanner && composer && doc?.createElement) {
    errorBanner = doc.createElement('div');
    errorBanner.className = 'composer-turn-error';
    errorBanner.dataset.composerTurnError = '';
    errorBanner.setAttribute('role', 'alert');
    errorBanner.hidden = true;
    if (comp && comp.parentElement === composer) {
      composer.insertBefore(errorBanner, comp);
    } else {
      composer.append(errorBanner);
    }
    createdErrorBanner = true;
  }

  if (!objectsTray && composer && doc?.createElement) {
    objectsTray = doc.createElement('div');
    objectsTray.className = 'composer-objects-tray';
    objectsTray.dataset.composerObjects = '';
    objectsTray.setAttribute('role', 'list');
    objectsTray.setAttribute('aria-label', copy(doc, '本轮附带对象', 'Attached turn objects'));
    objectsTray.hidden = true;
    if (comp && comp.parentElement === composer) {
      composer.insertBefore(objectsTray, comp);
    } else {
      composer.append(objectsTray);
    }
    createdObjectsTray = true;
  }

  if (!busyBar && composer && doc?.createElement) {
    busyBar = doc.createElement('div');
    busyBar.className = 'composer-busy-actions';
    busyBar.dataset.composerBusyActions = '';
    busyBar.hidden = true;
    if (comp && comp.parentElement === composer) {
      composer.insertBefore(busyBar, comp);
    } else {
      composer.append(busyBar);
    }
    createdBusyBar = true;
  }

  function getSubmitMode(sessionId) {
    return submitModes.get(sessionId) || 'queue';
  }

  function setSubmitMode(sessionId, mode) {
    if (!sessionId) return 'queue';
    if (!['queue', 'interrupt', 'steer'].includes(mode)) return getSubmitMode(sessionId);
    submitModes.set(sessionId, mode);
    sync();
    return mode;
  }

  function resetSubmitMode(sessionId) {
    if (sessionId) submitModes.set(sessionId, 'queue');
  }

  function syncHasText(sessionId) {
    if (!comp || !inputEl) return false;
    const objects = sessionId ? (getComposerObjects?.(sessionId) || []) : [];
    const hasExplicitObj = objects.some(o => o && o.kind !== 'control_state');
    const hasText = Boolean(String(inputEl.value || '').trim()) || Boolean(hasStagedAttachments?.(sessionId)) || hasExplicitObj;
    comp.classList?.toggle?.('has-text', hasText);
    return hasText;
  }

  function renderObjectsTray(sessionId, objects) {
    if (!objectsTray || !doc?.createElement) return;
    const list = Array.isArray(objects) ? objects : [];
    const signature = JSON.stringify([
      english(doc),
      sessionId || '',
      list.map(o => [o.chip_id, o.kind, o.ref_id, o.version, o.checksum, o.title, o.source_url, o.pending, o.removable]),
    ]);
    if (objectsTray.dataset.signature === signature) return;
    objectsTray.dataset.signature = signature;
    objectsTray.replaceChildren?.();
    if (!list.length) {
      objectsTray.hidden = true;
      return;
    }
    objectsTray.hidden = false;
    objectsTray.setAttribute('aria-label', copy(doc, '本轮附带对象', 'Attached turn objects'));

    for (const item of list) {
      const chip = doc.createElement('span');
      chip.className = 'composer-obj-chip';
      chip.setAttribute('role', 'listitem');
      chip.dataset.composerObject = '';
      chip.dataset.chipId = String(item.chip_id || '');
      chip.dataset.objectKind = String(item.kind || '');
      chip.dataset.refId = String(item.ref_id || '');
      if (item.version != null && item.version !== '') chip.dataset.version = String(item.version);
      if (item.checksum) chip.dataset.checksum = String(item.checksum);
      if (item.source_url) chip.dataset.sourceUrl = String(item.source_url);
      if (item.pending) chip.dataset.pending = 'true';

      const kindEl = doc.createElement('span');
      kindEl.className = 'composer-obj-kind';
      const [zhKind, enKind] = KIND_LABELS[item.kind] || [item.kind || '对象', item.kind || 'Object'];
      kindEl.textContent = copy(doc, zhKind, enKind);
      chip.append(kindEl);

      const labelText = item.title || item.summary_text || item.ref_id;
      const titleEl = doc.createElement('span');
      titleEl.className = 'composer-obj-title';
      titleEl.dataset.objectTitle = '';
      titleEl.textContent = String(labelText || '');
      chip.append(titleEl);

      if (item.kind === 'source' && item.source_url) {
        const linkEl = doc.createElement('a');
        linkEl.className = 'composer-obj-link';
        linkEl.dataset.objectSourceLink = '';
        linkEl.setAttribute('href', item.source_url);
        linkEl.setAttribute('target', '_blank');
        linkEl.setAttribute('rel', 'noopener noreferrer');
        linkEl.textContent = displayHost(item.source_url);
        chip.append(linkEl);
      }

      if (item.version != null && item.version !== '') {
        const verEl = doc.createElement('span');
        verEl.className = 'composer-obj-ver';
        verEl.dataset.objectVersion = String(item.version);
        verEl.textContent = item.kind === 'control_state' ? `rev ${item.version}` : `@${item.version}`;
        chip.append(verEl);
      }

      if (item.checksum) {
        const shaEl = doc.createElement('span');
        shaEl.className = 'composer-obj-sha';
        shaEl.dataset.objectChecksum = String(item.checksum);
        shaEl.setAttribute('title', item.checksum);
        shaEl.textContent = shortChecksum(item.checksum);
        chip.append(shaEl);
      }

      if (item.kind === 'control_state' && item.pending) {
        const pendEl = doc.createElement('span');
        pendEl.className = 'composer-obj-pending';
        pendEl.textContent = copy(doc, '待确认', 'Pending');
        chip.append(pendEl);
      }

      if (item.removable !== false) {
        const rmBtn = doc.createElement('button');
        rmBtn.type = 'button';
        rmBtn.className = 'composer-obj-rm';
        rmBtn.dataset.act = 'chat:remove-object';
        rmBtn.dataset.chipId = String(item.chip_id || '');
        rmBtn.setAttribute('aria-label', copy(doc, `移除 ${labelText}`, `Remove ${labelText}`));
        rmBtn.textContent = '×';
        chip.append(rmBtn);
      }

      objectsTray.append(chip);
    }
  }

  function renderErrorBanner(sessionId, turnError) {
    if (!errorBanner || !doc?.createElement) return;
    const signature = JSON.stringify([
      english(doc),
      sessionId || '',
      turnError ? [turnError.code, turnError.title, turnError.message, turnError.recoveryAction] : null,
    ]);
    if (errorBanner.dataset.signature === signature) return;
    errorBanner.dataset.signature = signature;
    errorBanner.replaceChildren?.();
    if (!turnError) {
      errorBanner.hidden = true;
      delete errorBanner.dataset.errorCode;
      return;
    }
    errorBanner.hidden = false;
    errorBanner.dataset.errorCode = String(turnError.code || 'TURN_CONTEXT_ERROR');

    const copyBox = doc.createElement('div');
    copyBox.className = 'composer-turn-error-copy';
    const titleEl = doc.createElement('strong');
    titleEl.textContent = turnError.title || copy(doc, '发送上下文校验未通过', 'Turn context rejected');
    const msgEl = doc.createElement('span');
    msgEl.textContent = turnError.message || '';
    copyBox.append(titleEl, msgEl);

    const acts = doc.createElement('div');
    acts.className = 'composer-turn-error-acts';
    if (['PRIVACY_GATEWAY_REFUSED', 'PRIVACY_REFUSED', 'PRIVACY_COVERAGE_INCOMPLETE'].includes(String(turnError.code || '').toUpperCase())) {
      const privBtn = doc.createElement('button');
      privBtn.type = 'button';
      privBtn.dataset.act = 'open-privacy-settings';
      privBtn.textContent = copy(doc, '查看隐私设置', 'Privacy Settings');
      privBtn.addEventListener('click', () => {
        ctx.prototype?.call?.('openSettings');
        ctx.emit?.('settings:open-section', { section: 'privacy_security' });
      });
      acts.append(privBtn);
    }
    if (turnError.recoveryAction === 'remove_objects') {
      const clearBtn = doc.createElement('button');
      clearBtn.type = 'button';
      clearBtn.dataset.act = 'chat:clear-objects';
      clearBtn.textContent = copy(doc, '清除附带对象', 'Clear objects');
      acts.append(clearBtn);
    }
    const recoverBtn = doc.createElement('button');
    recoverBtn.type = 'button';
    recoverBtn.dataset.act = 'chat:recover';
    recoverBtn.textContent = copy(doc, '刷新同步', 'Refresh & sync');
    acts.append(recoverBtn);

    const dismissBtn = doc.createElement('button');
    dismissBtn.type = 'button';
    dismissBtn.dataset.act = 'chat:dismiss-error';
    dismissBtn.textContent = copy(doc, '知道了', 'Dismiss');
    acts.append(dismissBtn);

    errorBanner.append(copyBox, acts);
  }

  function renderQueueTray(sessionId, items) {
    if (!queueTray || !doc?.createElement) return;
    const signature = JSON.stringify([
      english(doc),
      sessionId || '',
      items.map(i => [
        i.queue_id,
        i.mode,
        i.status,
        i.text,
        i.attachments?.length || 0,
        i.persistence,
        i.turn_context?.mode || 'normal',
        i.turn_context?.objects?.length || 0,
        i.turn_context?.origin?.expected_state_revision ?? null,
      ]),
    ]);
    if (queueTray.dataset.signature === signature) return;
    queueTray.dataset.signature = signature;
    queueTray.replaceChildren?.();
    if (!items.length) {
      queueTray.hidden = true;
      return;
    }
    queueTray.hidden = false;
    const persistNote = items.some(x => x.persistence === 'local_ephemeral')
      ? copy(doc, '当前标签页内存排队', 'Current-tab queue')
      : copy(doc, '服务端保序同步', 'Server-ordered queue');

    const head = doc.createElement('div');
    head.className = 'chat-queue-head';
    const headLeft = doc.createElement('span');
    headLeft.textContent = copy(doc, `待发送队列 (${items.length})`, `Queued (${items.length})`);
    const headRight = doc.createElement('span');
    headRight.textContent = persistNote;
    head.append(headLeft, headRight);
    queueTray.append(head);

    items.forEach((item, index) => {
      const row = doc.createElement('div');
      row.className = 'chat-queue-row';
      row.dataset.queueItem = '';
      row.dataset.queueId = String(item.queue_id);
      row.dataset.queueMode = String(item.mode);
      row.dataset.queueStatus = String(item.status);

      const idxEl = doc.createElement('span');
      idxEl.className = 'chat-queue-idx';
      idxEl.textContent = `#${index + 1}`;
      row.append(idxEl);

      if (item.mode === 'interrupt') {
        const modeBadge = doc.createElement('span');
        modeBadge.className = 'chat-queue-badge';
        modeBadge.dataset.queueModeBadge = 'interrupt';
        modeBadge.textContent = copy(doc, '打断后续发', 'Interrupt next');
        row.append(modeBadge);
      }

      if (item.attachments?.length) {
        const attachBadge = doc.createElement('span');
        attachBadge.className = 'chat-queue-badge';
        attachBadge.dataset.queueAttachments = String(item.attachments.length);
        attachBadge.textContent = copy(doc, `${item.attachments.length} 个附件`, `${item.attachments.length} file(s)`);
        row.append(attachBadge);
      }

      if (item.turn_context?.objects?.length) {
        const objBadge = doc.createElement('span');
        objBadge.className = 'chat-queue-badge';
        objBadge.dataset.queueObjects = String(item.turn_context.objects.length);
        objBadge.textContent = copy(
          doc,
          `已锁定 ${item.turn_context.objects.length} 项上下文`,
          `${item.turn_context.objects.length} locked ctx`,
        );
        row.append(objBadge);
      }

      const textEl = doc.createElement('span');
      textEl.className = 'chat-queue-text';
      textEl.textContent = item.text?.trim()
        ? item.text.trim()
        : copy(doc, '（仅附件消息）', '(Attachment message)');
      row.append(textEl);

      if (item.status === 'queued') {
        const acts = doc.createElement('span');
        acts.className = 'chat-queue-acts';
        if (item.mode !== 'interrupt') {
          const intBtn = doc.createElement('button');
          intBtn.type = 'button';
          intBtn.dataset.act = 'chat:interrupt';
          intBtn.dataset.id = String(item.queue_id);
          intBtn.textContent = copy(doc, '立即打断发送', 'Interrupt now');
          acts.append(intBtn);
        }
        const cancelBtn = doc.createElement('button');
        cancelBtn.type = 'button';
        cancelBtn.dataset.act = 'chat:queue-cancel';
        cancelBtn.dataset.id = String(item.queue_id);
        cancelBtn.setAttribute('aria-label', copy(doc, '取消待发送', 'Cancel queued message'));
        cancelBtn.textContent = copy(doc, '取消', 'Cancel');
        acts.append(cancelBtn);
        row.append(acts);
      } else {
        const dispatchingBadge = doc.createElement('span');
        dispatchingBadge.className = 'chat-queue-badge';
        dispatchingBadge.textContent = copy(doc, '正在派发…', 'Dispatching…');
        row.append(dispatchingBadge);
      }

      queueTray.append(row);
    });
  }

  function renderBusyBar(sessionId, session, phase, hasDraft) {
    if (!busyBar || !doc?.createElement) return;
    if (phase === 'idle' || !hasDraft) {
      busyBar.hidden = true;
      busyBar.dataset.signature = '';
      busyBar.replaceChildren?.();
      return;
    }
    const steerCap = getSteerCapability?.(sessionId) || 'unknown';
    const canSteer = phase === 'running' && session?.status === 'running' && steerCap === 'supported' && !hasStagedAttachments?.(sessionId);
    let currentMode = getSubmitMode(sessionId);
    if (currentMode === 'steer' && !canSteer) {
      currentMode = 'queue';
      submitModes.set(sessionId, 'queue');
    }
    const steerReason = steerCap === 'unsupported'
      ? copy(doc, '当前运行不支持引导注入', 'Active run does not support steering')
      : hasStagedAttachments?.(sessionId)
        ? copy(doc, '含附件时请使用排队或打断发送', 'Use Queue or Interrupt with attachments')
        : copy(doc, '需运行端确认支持后可用', 'Enabled only when runtime confirms steer support');
    const signature = JSON.stringify([english(doc), phase, currentMode, steerCap, canSteer]);
    if (busyBar.dataset.signature === signature && !busyBar.hidden) return;
    busyBar.dataset.signature = signature;
    busyBar.hidden = false;
    busyBar.replaceChildren?.();

    const queueBtn = doc.createElement('button');
    queueBtn.type = 'button';
    queueBtn.dataset.act = 'chat:send-mode';
    queueBtn.dataset.v = 'queue';
    queueBtn.setAttribute('aria-pressed', String(currentMode === 'queue'));
    queueBtn.textContent = copy(doc, '排队发送', 'Queue');

    const interruptBtn = doc.createElement('button');
    interruptBtn.type = 'button';
    interruptBtn.dataset.act = 'chat:interrupt';
    interruptBtn.textContent = copy(doc, '打断当前并发送', 'Interrupt & send');

    const steerBtn = doc.createElement('button');
    steerBtn.type = 'button';
    steerBtn.dataset.act = 'chat:steer';
    steerBtn.dataset.steerState = canSteer ? 'supported' : steerCap;
    steerBtn.disabled = !canSteer;
    steerBtn.setAttribute(
      'title',
      canSteer
        ? copy(doc, '向当前运行发送真实引导', 'Send confirmed steer to active run')
        : steerReason,
    );
    steerBtn.textContent = copy(doc, '引导当前回复', 'Steer active run');

    busyBar.append(queueBtn, interruptBtn, steerBtn);
  }

  function sync(explicitSession = null) {
    const sid = explicitSession?.session_id || getActiveSessionId?.() || null;
    const session = explicitSession || (sid ? getSession?.(sid) : null);
    const stopping = Boolean(session && isStopping?.(session));
    const phase = deriveRunPhase(session, stopping);
    const hasDraft = syncHasText(sid);

    if (inputEl) {
      // Typing and pasting stay unlocked while a run is active.
      inputEl.disabled = false;
      inputEl.readOnly = false;
    }

    if (comp?.dataset) {
      comp.dataset.runPhase = phase;
    }

    if (sendBtn) {
      const mode = phase === 'idle' ? 'send' : getSubmitMode(sid);
      sendBtn.dataset.sendMode = mode;
      sendBtn.setAttribute(
        'aria-label',
        phase === 'idle'
          ? copy(doc, '发送', 'Send')
          : mode === 'interrupt'
            ? copy(doc, '打断并发送', 'Interrupt and send')
            : mode === 'steer'
              ? copy(doc, '引导当前回复', 'Steer active run')
              : copy(doc, '加入发送队列', 'Add to queue'),
      );
    }

    if (stopBtn) {
      if (phase === 'idle') {
        stopBtn.hidden = true;
        stopBtn.disabled = true;
        stopBtn.dataset.stopState = 'idle';
        delete stopBtn.dataset.runId;
        stopBtn.removeAttribute?.('aria-busy');
        stopBtn.setAttribute?.('aria-label', copy(doc, '停止生成', 'Stop generating'));
      } else if (phase === 'running') {
        stopBtn.hidden = false;
        stopBtn.disabled = false;
        stopBtn.dataset.stopState = 'running';
        if (session?.run_id) stopBtn.dataset.runId = session.run_id;
        else delete stopBtn.dataset.runId;
        stopBtn.removeAttribute?.('aria-busy');
        stopBtn.setAttribute?.('aria-label', copy(doc, '停止生成', 'Stop generating'));
      } else {
        stopBtn.hidden = false;
        stopBtn.disabled = true;
        stopBtn.dataset.stopState = 'stopping';
        if (session?.run_id) stopBtn.dataset.runId = session.run_id;
        else delete stopBtn.dataset.runId;
        stopBtn.setAttribute?.('aria-busy', 'true');
        stopBtn.setAttribute?.('aria-label', copy(doc, '正在停止生成', 'Stopping generation'));
      }
    }

    const queueItems = sid ? (getQueueItems?.(sid) || []) : [];
    const objects = sid ? (getComposerObjects?.(sid) || []) : [];
    const turnError = sid ? (getTurnError?.(sid) || null) : null;
    renderQueueTray(sid, queueItems);
    renderErrorBanner(sid, turnError);
    renderObjectsTray(sid, objects);
    renderBusyBar(sid, session, phase, hasDraft);
  }

  function handleInput() {
    sync();
  }

  function handlePaste(event) {
    const files = extractPastedFiles(event?.clipboardData);
    if (!files.length) return;
    const plainText = event?.clipboardData?.getData?.('text/plain') || '';
    if (!plainText) event?.preventDefault?.();
    const sid = getActiveSessionId?.();
    if (!sid || typeof ctx.dispatch !== 'function') return;
    const allImages = files.every(f => String(f?.type || '').startsWith('image/'));
    const action = allImages ? 'attachments:image' : 'attachments:file';
    void Promise.resolve()
      .then(() => ctx.dispatch(action, {files, session_id: sid, event}))
      .then(() => sync())
      .catch(error => onPasteError?.(error));
  }

  inputEl?.addEventListener?.('input', handleInput);
  inputEl?.addEventListener?.('paste', handlePaste);
  sync();

  return {
    sync,
    getSubmitMode,
    setSubmitMode,
    resetSubmitMode,
    get stopButton() { return stopBtn; },
    get recordStopButton() { return recBtn; },
    get queueTray() { return queueTray; },
    get objectsTray() { return objectsTray; },
    get errorBanner() { return errorBanner; },
    dispose() {
      inputEl?.removeEventListener?.('input', handleInput);
      inputEl?.removeEventListener?.('paste', handlePaste);
      submitModes.clear();
      if (createdStopBtn) stopBtn?.remove?.();
      if (createdQueueTray) queueTray?.remove?.();
      if (createdBusyBar) busyBar?.remove?.();
      if (createdObjectsTray) objectsTray?.remove?.();
      if (createdErrorBanner) errorBanner?.remove?.();
    },
  };
}
