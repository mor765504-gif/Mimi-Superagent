// VNext18 Settings > Personalization panel (`personalization`).
// Strict section order:
//   1. Custom Instructions (`自定义指令`)
//   2. Memory (`记忆`)
//   3. Import and Migration (`导入与迁移`) — subtitle: "ChatGPT, Claude, Gemini and other agents" / "ChatGPT、Claude、Gemini 及其他智能体"
//   4. Interaction Preferences (`交互偏好`)
// Mounts the EXACT single `personal_migration` component (`mountPersonalMigrationView`) without duplicating UI or adding a Data Management entry.

import { language } from '../../shared/i18n.js';
import { mountPersonalMigrationView } from '../personal_migration/index.js';

export const PERSONALIZATION_SECTION_ORDER = Object.freeze([
  'custom_instructions',
  'memory',
  'import_and_migration',
  'interaction_preferences',
]);

export const IMPORT_SUBTITLE = Object.freeze({
  zh: 'ChatGPT、Claude、Gemini 及其他智能体',
  en: 'ChatGPT, Claude, Gemini and other agents',
});

const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
}[c]));

export function renderPersonalizationHTML(state, { doc } = {}) {
  const en = language(doc) === 'en';
  const say = (zh, english) => (en ? english : zh);
  const subtitle = en ? IMPORT_SUBTITLE.en : IMPORT_SUBTITLE.zh;

  return `<section class="v18-personalization" data-personalization-panel aria-label="${esc(say('个性化设置', 'Personalization Settings'))}">
    <div class="d-h" style="margin-top:6px">${esc(say('个性化', 'Personalization'))}</div>
    <div class="v18-settings-group" data-personalization-list>
      <section class="v18-pers-item" data-personalization-section="custom_instructions">
        <div class="v18-pers-head">
          <div class="v18-pers-meta">
            <b>${esc(say('自定义指令', 'Custom Instructions'))}</b>
            <small>${esc(say('设定秘秘的默认回答风格、角色约束与工作规范', 'Configure default response style, constraints, and workspace conventions'))}</small>
          </div>
          <button type="button" class="v18-choice-btn" data-pers-act="toggle-instructions" aria-expanded="${String(Boolean(state.instructionsOpen))}">${esc(state.instructionsOpen ? say('收起', 'Close') : say('编辑', 'Edit'))}</button>
        </div>
        ${state.instructionsOpen ? `<div class="v18-pers-body" data-pers-instructions-editor>
          <textarea class="pmig-input" rows="3" data-pers-instructions-input placeholder="${esc(say('例如：回复保持简洁、优先给出可核对来源…', 'E.g. Keep responses concise and cite verifiable sources…'))}">${esc(state.customInstructions || '')}</textarea>
          <button type="button" class="v18-choice-btn" data-pers-act="save-instructions">${esc(say('保存自定义指令', 'Save Custom Instructions'))}</button>
        </div>` : ''}
      </section>

      <section class="v18-pers-item" data-personalization-section="memory">
        <div class="v18-pers-head">
          <div class="v18-pers-meta">
            <b>${esc(say('记忆', 'Memory'))}</b>
            <small>${esc(say('查看或管理秘秘的四层长期记忆与记忆范围', 'Inspect and manage Mimi’s 4-layer long-term memories and scopes'))}</small>
          </div>
          <button type="button" class="v18-choice-btn" data-pers-act="open-memory">${esc(say('打开记忆管理', 'Open Memory'))}</button>
        </div>
      </section>

      <section class="v18-pers-item" data-personalization-section="import_and_migration">
        <div class="v18-pers-head">
          <div class="v18-pers-meta">
            <b>${esc(say('导入与迁移', 'Import and Migration'))}</b>
            <small data-personalization-import-subtitle>${esc(subtitle)}</small>
          </div>
          <button type="button" class="v18-choice-btn" data-pers-act="toggle-migration" aria-expanded="${String(Boolean(state.migrationExpanded))}">${esc(state.migrationExpanded ? say('收起', 'Close') : say('打开导入与迁移', 'Open Import and Migration'))}</button>
        </div>
        <div class="v18-pers-migration-slot" data-personalization-migration-slot ${state.migrationExpanded ? '' : 'hidden'}></div>
      </section>

      <section class="v18-pers-item" data-personalization-section="interaction_preferences">
        <div class="v18-pers-head">
          <div class="v18-pers-meta">
            <b>${esc(say('交互偏好', 'Interaction Preferences'))}</b>
            <small>${esc(say('调整默认回复方式、确认节奏与界面反馈', 'Adjust default response cadence, confirmations, and interaction style'))}</small>
          </div>
          <select class="sc-select v18-pers-pill" style="width:auto;min-width:112px" data-pers-pref-mode data-pers-pref-select aria-label="${esc(say('交互偏好模式', 'Interaction preference mode'))}">
            <option value="concise" ${state.interactionMode === 'concise' ? 'selected' : ''}>${esc(say('简洁直接', 'Concise'))}</option>
            <option value="balanced" ${(!state.interactionMode || state.interactionMode === 'balanced') ? 'selected' : ''}>${esc(say('标准交互', 'Balanced'))}</option>
            <option value="detailed" ${state.interactionMode === 'detailed' ? 'selected' : ''}>${esc(say('详细展开', 'Detailed'))}</option>
          </select>
        </div>
      </section>
    </div>
  </section>`;
}

export function mountPersonalizationPanel(ctx, container, options = {}) {
  const doc = container?.ownerDocument || ctx?.root?.ownerDocument || globalThis.document;
  if (!container) throw new Error('mountPersonalizationPanel requires a container');

  let disposed = false;
  let migrationHandle = null;
  const state = {
    instructionsOpen: false,
    customInstructions: String(options.customInstructions || ''),
    migrationExpanded: Boolean(options.expandMigration),
    interactionMode: String(options.interactionMode || 'balanced'),
    loaded: false,
    saving: false,
  };

  async function loadPersisted() {
    if (state.loaded || typeof ctx?.http !== 'function') return;
    state.loaded = true;
    try {
      const data = await ctx.http('/api/features/preferences/personalization');
      if (disposed || !data || typeof data !== 'object') return;
      if (typeof data.custom_instructions === 'string') state.customInstructions = data.custom_instructions;
      if (typeof data.interaction_mode === 'string' && data.interaction_mode) state.interactionMode = data.interaction_mode;
      render();
    } catch {
      // Optional endpoint in minimal fixture hosts; keep local state gracefully.
    }
  }

  async function persistPersonalization(patch) {
    if (typeof ctx?.http !== 'function') return null;
    state.saving = true;
    try {
      const saved = await ctx.http('/api/features/preferences/personalization', {
        method: 'PATCH',
        body: patch,
      });
      if (!disposed && saved && typeof saved === 'object') {
        if (typeof saved.custom_instructions === 'string') state.customInstructions = saved.custom_instructions;
        if (typeof saved.interaction_mode === 'string') state.interactionMode = saved.interaction_mode;
      }
      return saved;
    } catch {
      return null;
    } finally {
      state.saving = false;
    }
  }

  function ensureMigrationStylesheet() {
    if (!doc?.head || typeof doc.createElement !== 'function') return;
    if (doc.head.querySelector?.('link[data-pmig-stylesheet]')) return;
    const link = doc.createElement('link');
    link.rel = 'stylesheet';
    link.href = '/web/features/personal_migration/migration.css';
    link.setAttribute?.('data-pmig-stylesheet', 'true');
    doc.head.append?.(link);
  }

  function syncMigrationMount() {
    const slot = container.querySelector?.('[data-personalization-migration-slot]');
    if (!slot) return;
    if (state.migrationExpanded) {
      ensureMigrationStylesheet();
      if (!migrationHandle) {
        migrationHandle = mountPersonalMigrationView(ctx, slot, {
          embedded: true,
          entrySource: 'settings_personalization',
          ...(options.migrationOptions || {}),
        });
      }
    } else if (migrationHandle) {
      migrationHandle.dispose?.();
      migrationHandle = null;
    }
  }

  function render() {
    if (disposed) return;
    if (migrationHandle && !state.migrationExpanded) {
      migrationHandle.dispose?.();
      migrationHandle = null;
    }
    const existingSlot = migrationHandle ? container.querySelector?.('[data-personalization-migration-slot]') : null;
    if (!existingSlot || !state.migrationExpanded) {
      container.innerHTML = renderPersonalizationHTML(state, { doc });
      syncMigrationMount();
    } else {
      // Preserve live mounted `personal_migration` DOM node across re-renders
      const slotEl = existingSlot;
      const parent = slotEl.parentNode;
      if (parent && typeof doc?.createElement === 'function') {
        const detached = slotEl;
        container.innerHTML = renderPersonalizationHTML(state, { doc });
        const freshSlot = container.querySelector?.('[data-personalization-migration-slot]');
        if (freshSlot && freshSlot.parentNode) {
          freshSlot.parentNode.replaceChild(detached, freshSlot);
        }
      }
    }
  }

  const onClick = event => {
    const btn = event?.target?.closest?.('[data-pers-act]');
    if (!btn || !container.contains?.(btn)) return;
    const act = btn.dataset?.persAct || btn.getAttribute?.('data-pers-act');
    if (act === 'toggle-instructions') {
      state.instructionsOpen = !state.instructionsOpen;
      if (state.instructionsOpen) void loadPersisted();
      render();
    } else if (act === 'save-instructions') {
      const ta = container.querySelector?.('[data-pers-instructions-input]');
      if (ta) state.customInstructions = String(ta.value || '');
      state.instructionsOpen = false;
      void persistPersonalization({ custom_instructions: state.customInstructions });
      ctx?.emit?.('personalization:instructions-saved', { text: state.customInstructions });
      ctx?.ui?.toast?.(language(doc) === 'en' ? 'Custom instructions saved' : '已保存自定义指令');
      render();
    } else if (act === 'open-memory') {
      if (typeof ctx?.dispatch === 'function') void ctx.dispatch('memory');
      else if (typeof ctx?.route === 'function') void ctx.route('memory');
    } else if (act === 'toggle-migration') {
      state.migrationExpanded = !state.migrationExpanded;
      render();
    }
  };

  const onChange = event => {
    const sel = event?.target?.closest?.('[data-pers-pref-select]');
    if (!sel || !container.contains?.(sel)) return;
    const mode = String(sel.value || 'balanced');
    state.interactionMode = mode;
    void persistPersonalization({ interaction_mode: mode });
    ctx?.emit?.('personalization:interaction-mode-saved', { mode });
    ctx?.ui?.toast?.(language(doc) === 'en' ? 'Interaction preference updated' : '已更新交互偏好');
  };

  const onLanguage = () => render();
  container.addEventListener?.('click', onClick);
  container.addEventListener?.('change', onChange);
  doc?.addEventListener?.('mimi:language', onLanguage);

  render();

  return Object.freeze({
    openImportAndMigration(expand = true) {
      state.migrationExpanded = Boolean(expand);
      render();
    },
    sectionOrder() {
      const nodes = [...(container.querySelectorAll?.('[data-personalization-section]') || [])];
      return nodes.map(n => n.dataset?.personalizationSection || n.getAttribute?.('data-personalization-section'));
    },
    getMigrationHandle() {
      return migrationHandle;
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      migrationHandle?.dispose?.();
      migrationHandle = null;
      container.removeEventListener?.('click', onClick);
      container.removeEventListener?.('change', onChange);
      doc?.removeEventListener?.('mimi:language', onLanguage);
      container.innerHTML = '';
    },
  });
}

export default {
  id: 'personalization',
  mount(ctx) {
    const doc = ctx.root?.ownerDocument || globalThis.document;
    let panelHandle = null;
    let hostNode = null;

    function ensureMountedInSettings(expandMigration = false) {
      const pBody = doc?.getElementById?.('p-body');
      if (!pBody || !doc?.createElement) return;
      if (!hostNode || !pBody.contains?.(hostNode)) {
        panelHandle?.dispose?.();
        panelHandle = null;
        hostNode = doc.createElement('div');
        hostNode.setAttribute('data-v18-personalization-host', 'true');
        pBody.prepend?.(hostNode);
        panelHandle = mountPersonalizationPanel(ctx, hostNode, { expandMigration });
      } else if (expandMigration) {
        panelHandle?.openImportAndMigration?.(true);
      }
    }

    const offs = [
      ctx.on?.('shell:render-panel', detail => {
        if (detail?.panelSub === 'settings') {
          ensureMountedInSettings(false);
        }
      }),
      ctx.on?.('personalization:open-migration', () => {
        if (typeof ctx.dispatch === 'function') void ctx.dispatch('settings');
        ensureMountedInSettings(true);
      }),
    ].filter(Boolean);

    return () => {
      offs.forEach(fn => fn());
      panelHandle?.dispose?.();
      panelHandle = null;
      hostNode?.remove?.();
      hostNode = null;
    };
  },
  actions: {
    personalization: (_, ctx) => {
      ctx.emit?.('personalization:open-migration', { expandMigration: false });
    },
    'personalization:open-migration': (_, ctx) => {
      ctx.emit?.('personalization:open-migration', { expandMigration: true });
    },
  },
};
