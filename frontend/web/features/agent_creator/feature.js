/**
 * Clean-room Wanzi Agent Creator & Customizer UI.
 *
 * Zero Node built-ins; safe for browser and Node/DOM test runtimes.
 * Allows users to customize a Wanzi pixel avatar (presets, 8 palettes,
 * eyes/mouth/blush/accessory fine-tuners), preview 6 runtime expressions live,
 * and persist custom agents to localStorage['mimi.custom_agents.v1'].
 */

import {
  WANZI_PALETTES,
  WANZI_PARTS,
  WANZI_PRESETS,
  AGENT_STATE_EXPRESSIONS,
  normalizeWanziSpec,
  resolveWanziExpression,
  randomWanziSpec,
  renderWanziAvatarHTML,
  mountWanziAvatar,
} from '../../shared/avatar/wanzi.js';

export const STORAGE_KEY = 'mimi.custom_agents.v1';

export const PREVIEW_STATES = Object.freeze([
  Object.freeze({ id: 'idle', labelZh: '待命', labelEn: 'Idle' }),
  Object.freeze({ id: 'thinking', labelZh: '思考', labelEn: 'Thinking' }),
  Object.freeze({ id: 'running', labelZh: '执行', labelEn: 'Running' }),
  Object.freeze({ id: 'done', labelZh: '完成', labelEn: 'Done' }),
  Object.freeze({ id: 'blocked', labelZh: '阻塞', labelEn: 'Blocked' }),
  Object.freeze({ id: 'sleeping', labelZh: '休眠', labelEn: 'Sleeping' }),
]);

const PART_LABELS = Object.freeze({
  eyes: Object.freeze({
    round: '圆眼',
    squint: '眯眼',
    closed: '闭眼',
    half: '半睁',
    wink: '眨眼',
  }),
  mouth: Object.freeze({
    omega: '猫嘴',
    smile: '微笑',
    open: '开心',
    frown: '嘟嘴',
    flat: '专注',
    sleep: '熟睡',
  }),
  blush: Object.freeze({
    round: '圆腮红',
    slash: '斜线',
    none: '无腮红',
  }),
  accessory: Object.freeze({
    none: '无配饰',
    sparkle: '闪耀',
    cookie: '曲奇',
    hands: '小手',
    question: '问号',
    anger: '生气',
    zzz: 'Zzz',
  }),
});

const PART_SECTIONS = Object.freeze([
  Object.freeze({ key: 'eyes', partsKey: 'eyes', titleZh: '眼睛', titleEn: 'Eyes' }),
  Object.freeze({ key: 'mouth', partsKey: 'mouths', titleZh: '嘴巴', titleEn: 'Mouth' }),
  Object.freeze({ key: 'blush', partsKey: 'blush', titleZh: '腮红', titleEn: 'Blush' }),
  Object.freeze({ key: 'accessory', partsKey: 'accessories', titleZh: '配饰', titleEn: 'Accessory' }),
]);

const PALETTE_BY_ID = new Map(WANZI_PALETTES.map((p) => [p.id, p]));
const STATE_BY_ID = new Map(PREVIEW_STATES.map((s) => [s.id, s]));
const controllersByDoc = new WeakMap();

function esc(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function resolveDefaultDocument(ctx) {
  return ctx?.doc || ctx?.root?.ownerDocument || globalThis.document || null;
}

function resolveDefaultWindow(ctx, doc) {
  return ctx?.win || doc?.defaultView || globalThis.window || null;
}

function resolveDefaultStorage(ctx, doc, win) {
  return ctx?.storage || win?.localStorage || doc?.defaultView?.localStorage || globalThis.localStorage || null;
}

function generateAgentId() {
  const uuid = typeof globalThis.crypto?.randomUUID === 'function' ? globalThis.crypto.randomUUID() : '';
  if (uuid) {
    return `custom-${uuid.slice(0, 8)}`;
  }
  return `custom-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
}

function findMatchingPresetId(spec) {
  const match = WANZI_PRESETS.find(
    (p) =>
      p.palette === spec.palette &&
      p.eyes === spec.eyes &&
      p.mouth === spec.mouth &&
      p.blush === spec.blush &&
      p.accessory === spec.accessory,
  );
  return match ? match.id : '';
}

/**
 * Load persisted custom agents from storage safely.
 */
export function loadCustomAgents(storage) {
  const targetStorage = storage ?? resolveDefaultStorage(null, globalThis.document, globalThis.window);
  if (!targetStorage || typeof targetStorage.getItem !== 'function') {
    return [];
  }
  try {
    const raw = targetStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((item) => item && typeof item === 'object' && (item.id || item.name))
      .map((item) => {
        const seed = item.id || item.name;
        const wanziSpec = normalizeWanziSpec(
          item.wanziSpec || item.wanzi || item.avatar_spec || item.spec,
          seed,
        );
        return {
          ...item,
          id: String(item.id || item.name),
          name: String(item.name || item.id || '').trim(),
          role: String(item.role || '').trim(),
          model: String(item.model || '').trim(),
          wanziSpec,
          status: String(item.status || 'idle').trim() || 'idle',
        };
      });
  } catch {
    return [];
  }
}

/**
 * Persist a custom agent record and dispatch `mimi:agent-created`.
 */
export function saveCustomAgent(agent, { storage, win, emit } = {}) {
  const targetWin = win ?? resolveDefaultWindow(null, globalThis.document);
  const targetStorage = storage ?? resolveDefaultStorage(null, globalThis.document, targetWin);
  const name = String(agent?.name ?? '').trim();
  if (!name) {
    throw new Error('Agent name is required');
  }

  const id = String(agent?.id || generateAgentId()).trim();
  const role = String(agent?.role ?? '').trim();
  const model = String(agent?.model ?? '').trim();
  const wanziSpec = normalizeWanziSpec(
    agent?.wanziSpec || agent?.wanzi || agent?.avatar_spec || agent?.spec,
    id || name,
  );
  const status = String(agent?.status || 'idle').trim() || 'idle';
  const createdAt = agent?.createdAt ? String(agent.createdAt) : new Date().toISOString();

  const record = {
    id,
    name,
    role,
    model,
    wanziSpec,
    wanzi: wanziSpec,
    status,
    createdAt,
  };

  const existing = loadCustomAgents(targetStorage).filter((item) => item.id !== id);
  const nextList = [...existing, record];
  if (targetStorage && typeof targetStorage.setItem === 'function') {
    targetStorage.setItem(STORAGE_KEY, JSON.stringify(nextList));
  }

  const detail = { ...record };
  const CustomEvt = targetWin?.CustomEvent || globalThis.CustomEvent;
  if (targetWin && typeof targetWin.dispatchEvent === 'function' && typeof CustomEvt === 'function') {
    targetWin.dispatchEvent(new CustomEvt('mimi:agent-created', { detail }));
  }
  if (typeof emit === 'function') {
    emit('mimi:agent-created', detail);
  }
  return record;
}

function buildStateChipsHTML(activeState) {
  return PREVIEW_STATES.filter((st) => Object.prototype.hasOwnProperty.call(AGENT_STATE_EXPRESSIONS, st.id))
    .map((st) => {
      const pressed = st.id === activeState;
      return (
        `<button type="button" class="wanzi-creator-chip${pressed ? ' is-active' : ''}" ` +
        `data-preview-state="${esc(st.id)}" aria-pressed="${pressed ? 'true' : 'false'}" ` +
        `aria-label="${esc(`${st.labelZh} ${st.id}`)}">` +
        `<span class="wanzi-chip-dot" data-state-dot="${esc(st.id)}" aria-hidden="true"></span>` +
        `<span>${esc(st.labelZh)}</span>` +
        `<small>${esc(st.id)}</small>` +
        `</button>`
      );
    })
    .join('');
}

function buildPresetsHTML(activePresetId) {
  return WANZI_PRESETS.map((preset) => {
    const active = preset.id === activePresetId;
    const miniAvatar = renderWanziAvatarHTML(preset, {
      size: 24,
      assetBase: '/web/assets/wanzi',
      showStateMotion: false,
      label: preset.labelZh,
    });
    return (
      `<button type="button" class="wanzi-creator-preset${active ? ' is-active' : ''}" ` +
      `data-preset-id="${esc(preset.id)}" aria-pressed="${active ? 'true' : 'false'}">` +
      `<span class="wanzi-creator-preset-av" aria-hidden="true">${miniAvatar}</span>` +
      `<span class="wanzi-creator-preset-label">${esc(preset.labelZh)}</span>` +
      `</button>`
    );
  }).join('');
}

function buildPalettesHTML(activePaletteId) {
  return WANZI_PALETTES.map((palette) => {
    const selected = palette.id === activePaletteId;
    return (
      `<button type="button" class="wanzi-creator-swatch${selected ? ' is-selected' : ''}" ` +
      `data-palette-id="${esc(palette.id)}" aria-pressed="${selected ? 'true' : 'false'}" ` +
      `aria-label="${esc(palette.labelZh)}" title="${esc(`${palette.labelZh} (${palette.labelEn})`)}" ` +
      `style="--swatch-base: ${esc(palette.baseHex)}; --swatch-shade: ${esc(palette.shadeHex)}; --swatch-outline: ${esc(palette.outlineHex)};">` +
      `<span class="wanzi-creator-swatch-dot" aria-hidden="true"></span>` +
      `<span class="wanzi-creator-swatch-name">${esc(palette.labelZh)}</span>` +
      `</button>`
    );
  }).join('');
}

function buildPartSectionsHTML(spec) {
  return PART_SECTIONS.map((section) => {
    const options = WANZI_PARTS[section.partsKey] || [];
    const labels = PART_LABELS[section.key] || {};
    const pills = options
      .map((val) => {
        const selected = spec[section.key] === val;
        const label = labels[val] || val;
        return (
          `<button type="button" class="wanzi-creator-pill${selected ? ' is-selected' : ''}" ` +
          `data-part="${esc(section.key)}" data-value="${esc(val)}" ` +
          `aria-pressed="${selected ? 'true' : 'false'}">${esc(label)}</button>`
        );
      })
      .join('');
    return (
      `<div class="wanzi-creator-part-row" data-part-group="${esc(section.key)}">` +
      `<span class="wanzi-creator-part-label">${esc(section.titleZh)}</span>` +
      `<div class="wanzi-creator-pills">${pills}</div>` +
      `</div>`
    );
  }).join('');
}

function buildModalInnerHTML(spec, previewState) {
  const palette = PALETTE_BY_ID.get(spec.palette) || WANZI_PALETTES[0];
  const stateMeta = STATE_BY_ID.get(previewState) || PREVIEW_STATES[0];
  const activePresetId = findMatchingPresetId(spec);

  return (
    `<section class="wanzi-creator-modal" role="dialog" aria-modal="true" aria-labelledby="wanzi-creator-title" data-agent-creator-modal="true">` +
    `  <header class="wanzi-creator-head">` +
    `    <div class="wanzi-creator-head-title">` +
    `      <h2 id="wanzi-creator-title">创建丸子 Agent</h2>` +
    `      <span class="wanzi-creator-head-sub">自定义像素外观与多状态表情</span>` +
    `    </div>` +
    `    <button type="button" class="wanzi-creator-close" data-creator-act="close" aria-label="关闭">×</button>` +
    `  </header>` +
    `  <form class="wanzi-creator-form" data-creator-form="true" novalidate>` +
    `    <div class="wanzi-creator-body">` +
    `      <div class="wanzi-creator-stage-card">` +
    `        <div class="wanzi-creator-preview-box">` +
    `          <div class="wanzi-creator-preview" data-preview-stage="true"></div>` +
    `          <div class="wanzi-creator-preview-meta">` +
    `            <span class="wanzi-creator-badge" data-preview-palette-label>${esc(palette.labelZh)}</span>` +
    `            <span class="wanzi-creator-badge wanzi-creator-badge-state" data-preview-state-label>${esc(`${stateMeta.labelZh} · ${stateMeta.id}`)}</span>` +
    `          </div>` +
    `        </div>` +
    `        <div class="wanzi-creator-state-chips" role="group" aria-label="状态表情预览" data-preview-states>` +
    `          ${buildStateChipsHTML(previewState)}` +
    `        </div>` +
    `      </div>` +
    `      <div class="wanzi-creator-fields">` +
    `        <div class="wanzi-creator-field">` +
    `          <label class="wanzi-creator-label" for="wanzi-agent-name">Agent 名称 <span class="wanzi-req" aria-hidden="true">*</span></label>` +
    `          <input id="wanzi-agent-name" class="wanzi-creator-input" type="text" maxlength="60" required placeholder="例如：韩国市场研究" data-creator-field="name" autocomplete="off" />` +
    `          <p class="wanzi-creator-error" data-creator-error role="alert" hidden></p>` +
    `        </div>` +
    `        <div class="wanzi-creator-field-row">` +
    `          <div class="wanzi-creator-field">` +
    `            <label class="wanzi-creator-label" for="wanzi-agent-role">职责定位（可选）</label>` +
    `            <input id="wanzi-agent-role" class="wanzi-creator-input" type="text" maxlength="80" placeholder="例如：竞品与行业调研" data-creator-field="role" autocomplete="off" />` +
    `          </div>` +
    `          <div class="wanzi-creator-field">` +
    `            <label class="wanzi-creator-label" for="wanzi-agent-model">偏好模型（可选）</label>` +
    `            <input id="wanzi-agent-model" class="wanzi-creator-input" type="text" maxlength="60" placeholder="例如：gpt-6.1 / haiku" data-creator-field="model" autocomplete="off" />` +
    `          </div>` +
    `        </div>` +
    `      </div>` +
    `      <div class="wanzi-creator-section">` +
    `        <div class="wanzi-creator-sec-title">快捷表情预设</div>` +
    `        <div class="wanzi-creator-presets" role="group" aria-label="快捷表情预设" data-presets-group>` +
    `          ${buildPresetsHTML(activePresetId)}` +
    `        </div>` +
    `      </div>` +
    `      <div class="wanzi-creator-section">` +
    `        <div class="wanzi-creator-sec-title">糯米团配色</div>` +
    `        <div class="wanzi-creator-swatches" role="group" aria-label="糯米团配色" data-palettes-group>` +
    `          ${buildPalettesHTML(spec.palette)}` +
    `        </div>` +
    `      </div>` +
    `      <div class="wanzi-creator-section">` +
    `        <div class="wanzi-creator-sec-title">五官与配饰微调</div>` +
    `        <div class="wanzi-creator-parts" data-parts-group>` +
    `          ${buildPartSectionsHTML(spec)}` +
    `        </div>` +
    `      </div>` +
    `    </div>` +
    `    <footer class="wanzi-creator-foot">` +
    `      <button type="button" class="wanzi-creator-btn wanzi-creator-btn-ghost" data-creator-act="randomize">随机生成</button>` +
    `      <div class="wanzi-creator-foot-right">` +
    `        <button type="button" class="wanzi-creator-btn wanzi-creator-btn-secondary" data-creator-act="cancel">取消</button>` +
    `        <button type="submit" class="wanzi-creator-btn wanzi-creator-btn-primary" data-creator-act="save">保存并创建</button>` +
    `      </div>` +
    `    </footer>` +
    `  </form>` +
    `</section>`
  );
}

/**
 * Mount the clean-room Wanzi Agent Creator modal controller.
 */
export function mountAgentCreator(ctx = {}) {
  const doc = resolveDefaultDocument(ctx);
  if (!doc || typeof doc.createElement !== 'function') {
    return {
      open() { return null; },
      close() {},
      dispose() {},
      isOpen() { return false; },
      getSpec() { return normalizeWanziSpec(); },
      getElement() { return null; },
    };
  }

  const existingCtrl = controllersByDoc.get(doc);
  if (existingCtrl) {
    return existingCtrl;
  }

  const win = resolveDefaultWindow(ctx, doc);
  const storage = resolveDefaultStorage(ctx, doc, win);

  let disposed = false;
  let openState = false;
  let backdropEl = null;
  let modalEl = null;
  let avatarCtrl = null;
  let previousFocus = null;
  let draftSpec = normalizeWanziSpec(WANZI_PRESETS[0]);
  let previewState = 'idle';

  const getHostParent = () => doc.body || ctx?.root || doc.documentElement;

  const getPreviewSpec = () => resolveWanziExpression(previewState, draftSpec);

  const syncControlStates = () => {
    if (!modalEl) return;

    const palette = PALETTE_BY_ID.get(draftSpec.palette) || WANZI_PALETTES[0];
    const stateMeta = STATE_BY_ID.get(previewState) || PREVIEW_STATES[0];

    const palLabel = modalEl.querySelector('[data-preview-palette-label]');
    if (palLabel) palLabel.textContent = palette.labelZh;

    const stLabel = modalEl.querySelector('[data-preview-state-label]');
    if (stLabel) stLabel.textContent = `${stateMeta.labelZh} · ${stateMeta.id}`;

    for (const chip of modalEl.querySelectorAll('[data-preview-state]')) {
      const isActive = chip.getAttribute('data-preview-state') === previewState;
      chip.setAttribute('aria-pressed', isActive ? 'true' : 'false');
      chip.classList?.toggle?.('is-active', isActive);
    }

    const activePresetId = findMatchingPresetId(draftSpec);
    for (const presetBtn of modalEl.querySelectorAll('[data-preset-id]')) {
      const isActive = presetBtn.getAttribute('data-preset-id') === activePresetId;
      presetBtn.setAttribute('aria-pressed', isActive ? 'true' : 'false');
      presetBtn.classList?.toggle?.('is-active', isActive);
    }

    for (const swatch of modalEl.querySelectorAll('[data-palette-id]')) {
      const isSelected = swatch.getAttribute('data-palette-id') === draftSpec.palette;
      swatch.setAttribute('aria-pressed', isSelected ? 'true' : 'false');
      swatch.classList?.toggle?.('is-selected', isSelected);
    }

    for (const pill of modalEl.querySelectorAll('[data-part][data-value]')) {
      const partKey = pill.getAttribute('data-part');
      const val = pill.getAttribute('data-value');
      const isSelected = draftSpec[partKey] === val;
      pill.setAttribute('aria-pressed', isSelected ? 'true' : 'false');
      pill.classList?.toggle?.('is-selected', isSelected);
    }
  };

  const updatePreview = () => {
    if (!modalEl) return;
    const stageEl = modalEl.querySelector('[data-preview-stage="true"]');
    const nameInput = modalEl.querySelector('[data-creator-field="name"]');
    const label = String(nameInput?.value || '').trim() || '丸子 Agent 预览';
    const previewSpec = getPreviewSpec();
    if (avatarCtrl) {
      avatarCtrl.update(previewSpec, { size: 96, assetBase: '/web/assets/wanzi', label });
    } else if (stageEl) {
      avatarCtrl = mountWanziAvatar(stageEl, previewSpec, { size: 96, assetBase: '/web/assets/wanzi', label });
    }
    syncControlStates();
  };

  const clearValidationError = () => {
    if (!modalEl) return;
    const nameInput = modalEl.querySelector('[data-creator-field="name"]');
    const errEl = modalEl.querySelector('[data-creator-error]');
    nameInput?.removeAttribute?.('aria-invalid');
    if (errEl) {
      errEl.textContent = '';
      errEl.hidden = true;
    }
  };

  const showValidationError = (message) => {
    if (!modalEl) return;
    const nameInput = modalEl.querySelector('[data-creator-field="name"]');
    const errEl = modalEl.querySelector('[data-creator-error]');
    nameInput?.setAttribute?.('aria-invalid', 'true');
    if (errEl) {
      errEl.textContent = message;
      errEl.hidden = false;
    }
    nameInput?.focus?.();
  };

  const close = () => {
    if (!openState) return;
    openState = false;
    avatarCtrl?.destroy?.();
    avatarCtrl = null;
    backdropEl?.remove?.();
    backdropEl = null;
    modalEl = null;
    if (previousFocus && typeof previousFocus.focus === 'function') {
      try {
        previousFocus.focus();
      } catch {
        // Ignore focus restoration failures on detached nodes.
      }
    }
    previousFocus = null;
  };

  const handleSave = () => {
    if (!modalEl) return;
    const nameInput = modalEl.querySelector('[data-creator-field="name"]');
    const roleInput = modalEl.querySelector('[data-creator-field="role"]');
    const modelInput = modalEl.querySelector('[data-creator-field="model"]');

    const name = String(nameInput?.value || '').trim();
    if (!name) {
      showValidationError('请输入 Agent 名称');
      return null;
    }

    const role = String(roleInput?.value || '').trim();
    const model = String(modelInput?.value || '').trim();
    const saved = saveCustomAgent(
      {
        name,
        role,
        model,
        wanziSpec: { ...draftSpec },
        status: 'idle',
      },
      { storage, win, emit: ctx?.emit },
    );
    close();
    return saved;
  };

  const bindModalEvents = (backdrop, modal) => {
    backdrop.addEventListener('click', (event) => {
      if (event.target === backdrop) {
        close();
      }
    });

    modal.addEventListener('click', (event) => {
      const target = event.target;
      const closeBtn = target?.closest?.('[data-creator-act="close"], [data-creator-act="cancel"]');
      if (closeBtn) {
        event.preventDefault?.();
        close();
        return;
      }

      const randomBtn = target?.closest?.('[data-creator-act="randomize"]');
      if (randomBtn) {
        event.preventDefault?.();
        draftSpec = normalizeWanziSpec(randomWanziSpec());
        previewState = 'idle';
        updatePreview();
        return;
      }

      const saveBtn = target?.closest?.('[data-creator-act="save"]');
      if (saveBtn) {
        event.preventDefault?.();
        handleSave();
        return;
      }

      const stateChip = target?.closest?.('[data-preview-state]');
      if (stateChip) {
        const nextState = stateChip.getAttribute('data-preview-state');
        if (nextState && Object.prototype.hasOwnProperty.call(AGENT_STATE_EXPRESSIONS, nextState)) {
          previewState = nextState;
          updatePreview();
        }
        return;
      }

      const presetBtn = target?.closest?.('[data-preset-id]');
      if (presetBtn) {
        const presetId = presetBtn.getAttribute('data-preset-id');
        const preset = WANZI_PRESETS.find((p) => p.id === presetId);
        if (preset) {
          draftSpec = normalizeWanziSpec(preset);
          previewState = 'idle';
          updatePreview();
        }
        return;
      }

      const swatchBtn = target?.closest?.('[data-palette-id]');
      if (swatchBtn) {
        const paletteId = swatchBtn.getAttribute('data-palette-id');
        if (PALETTE_BY_ID.has(paletteId)) {
          draftSpec = normalizeWanziSpec({ ...draftSpec, palette: paletteId });
          updatePreview();
        }
        return;
      }

      const partPill = target?.closest?.('[data-part][data-value]');
      if (partPill) {
        const partKey = partPill.getAttribute('data-part');
        const partVal = partPill.getAttribute('data-value');
        if (partKey && partVal) {
          draftSpec = normalizeWanziSpec({ ...draftSpec, [partKey]: partVal });
          if (partKey !== 'blush') {
            previewState = 'idle';
          }
          updatePreview();
        }
      }
    });

    const form = modal.querySelector('[data-creator-form="true"]');
    form?.addEventListener?.('submit', (event) => {
      event.preventDefault?.();
      handleSave();
    });

    const nameInput = modal.querySelector('[data-creator-field="name"]');
    nameInput?.addEventListener?.('input', () => {
      if (String(nameInput.value || '').trim()) {
        clearValidationError();
      }
    });
  };

  const open = (initialSpec) => {
    if (disposed) return null;
    if (openState && modalEl) {
      return modalEl;
    }

    previousFocus = doc.activeElement || null;
    draftSpec = normalizeWanziSpec(initialSpec || WANZI_PRESETS[0]);
    previewState = 'idle';

    const backdrop = doc.createElement('div');
    backdrop.className = 'wanzi-creator-backdrop';
    backdrop.setAttribute('data-agent-creator-backdrop', 'true');
    backdrop.innerHTML = buildModalInnerHTML(draftSpec, previewState);

    const host = getHostParent();
    host?.append?.(backdrop);

    backdropEl = backdrop;
    modalEl = backdrop.querySelector('[data-agent-creator-modal="true"]');
    openState = true;

    if (modalEl) {
      bindModalEvents(backdrop, modalEl);
      updatePreview();
      const nameInput = modalEl.querySelector('[data-creator-field="name"]');
      nameInput?.focus?.();
    }

    return modalEl;
  };

  const onDocClick = (event) => {
    if (disposed) return;
    const trigger = event.target?.closest?.('[data-act="open-agent-creator"]');
    if (trigger) {
      open();
    }
  };

  const onOpenEvent = () => {
    if (!disposed) {
      open();
    }
  };

  const onDocKeydown = (event) => {
    if (!disposed && openState && event.key === 'Escape') {
      event.preventDefault?.();
      close();
    }
  };

  doc.addEventListener('click', onDocClick);
  doc.addEventListener('mimi:open-agent-creator', onOpenEvent);
  doc.addEventListener('keydown', onDocKeydown);
  const offCtxOpen = typeof ctx?.on === 'function' ? ctx.on('mimi:open-agent-creator', onOpenEvent) : null;

  const controller = {
    open,
    close,
    isOpen: () => openState,
    getSpec: () => ({ ...draftSpec }),
    getPreviewState: () => previewState,
    getElement: () => modalEl,
    dispose() {
      if (disposed) return;
      disposed = true;
      close();
      doc.removeEventListener('click', onDocClick);
      doc.removeEventListener('mimi:open-agent-creator', onOpenEvent);
      doc.removeEventListener('keydown', onDocKeydown);
      offCtxOpen?.();
      controllersByDoc.delete(doc);
    },
  };

  controllersByDoc.set(doc, controller);
  return controller;
}

/**
 * Open the Wanzi Agent Creator modal (mounting on demand if needed).
 */
export function openAgentCreator(ctx = {}) {
  const controller = mountAgentCreator(ctx);
  controller.open();
  return controller;
}
