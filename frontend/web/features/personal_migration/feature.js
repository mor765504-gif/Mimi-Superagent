// VNext18 Import and Migration Embeddable Component (`personal_migration`).
// - Single shared component mounted across all 3 canonical routes:
//   1. Settings > Personalization > Import and Migration (primary)
//   2. First-run onboarding AFTER model & execution environment configuration
//   3. Memory Management > "Import existing memories"
// - Zero standalone `<dialog>` elements and zero eager startup network calls.
// - Supports Hermes Agent Importers (OpenClaw, Claude Code, Codex, Cursor, Grok Bot + incremental sync),
//   LibreChat parsers (ChatGPT, Claude), Google Takeout (Gemini), Quick Memory Import, and 4-way routing.

import { language, mapUserError } from '../../shared/i18n.js';
import { renderIconHTML } from '../../shared/icons/resolve.js';

export const MIGRATION_CONTRACT_VERSION = 'v17m-personal-migration/1';

export const MIGRATION_SOURCE_TYPES = Object.freeze([
  { id: 'workspace', zh: '本地工作区自动扫描', en: 'Local Workspace Auto-Scan', group: 'agent' },
  { id: 'openclaw', zh: 'OpenClaw (.openclaw)', en: 'OpenClaw (.openclaw)', group: 'agent' },
  { id: 'claude-code', zh: 'Claude Code (.claude)', en: 'Claude Code (.claude)', group: 'agent' },
  { id: 'codex', zh: 'Codex CLI (.codex)', en: 'Codex CLI (.codex)', group: 'agent' },
  { id: 'cursor', zh: 'Cursor (.cursor)', en: 'Cursor (.cursor)', group: 'agent' },
  { id: 'grok-bot', zh: 'Grok Bot (导出 JSON/文本)', en: 'Grok Bot (Export JSON/Text)', group: 'agent' },
  { id: 'chatgpt', zh: 'ChatGPT (conversations.json)', en: 'ChatGPT (conversations.json)', group: 'history' },
  { id: 'claude', zh: 'Claude 对话导出 (JSON)', en: 'Claude Export (JSON)', group: 'history' },
  { id: 'gemini', zh: 'Gemini (Google Takeout)', en: 'Gemini (Google Takeout)', group: 'history' },
  { id: 'quick-memory', zh: '快速记忆导入 (文本/笔记)', en: 'Quick Memory Import (Text/Notes)', group: 'memory' },
]);

export const MIGRATION_STATUSES = Object.freeze([
  'discovered',
  'importable',
  'configured',
  'authorized',
  'probed',
  'verified',
  'unmigratable',
]);

export const MIGRATION_SCOPES = Object.freeze(['user', 'project', 'profile']);
export const AUTH_REQUIREMENTS = Object.freeze(['none', 'reauth_required', 'credential_ref']);

const SECRET_LITERAL_RE = /(?:\bBearer\s+[A-Za-z0-9._~+/=-]{8,}|\b(?:sk|rk|pk)-[A-Za-z0-9_-]{10,}|\b(?:gh[pousr]_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{12,}|xox[baprs]-[A-Za-z0-9-]{10,}|AIza[A-Za-z0-9_-]{20,}|ntn_[A-Za-z0-9]{10,}|secret_[A-Za-z0-9]{10,})\b|-----BEGIN\s+[A-Z0-9 ]*PRIVATE KEY-----|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b|https?:\/\/[^/\s:@]+:[^/\s@]+@)/i;
const CREDENTIAL_REF_RE = /^[a-z0-9][a-z0-9._:-]{0,127}$/;

const esc = v => String(v ?? '').replace(/[&<>"']/g, ch => ({
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
}[ch]));

export function containsMigrationSecret(value) {
  if (typeof value !== 'string' || !value) return false;
  return SECRET_LITERAL_RE.test(value);
}

export function validateSafeCredentialRef(value) {
  const trimmed = String(value ?? '').trim();
  if (!trimmed) return null;
  if (trimmed !== String(value) || containsMigrationSecret(trimmed) || !CREDENTIAL_REF_RE.test(trimmed)) {
    throw new Error('credential_ref must be a safe handle ID (raw tokens and API keys are forbidden)');
  }
  return trimmed;
}

function sanitizeMessage(raw, fallback = 'Migration operation failed') {
  return mapUserError(raw, { fallbackZh: fallback, fallbackEn: fallback });
}

function makeMigrationIdempotencyKey(prefix = 'v17m-mig') {
  const clean = String(prefix).replace(/[^A-Za-z0-9._:-]/g, '-').slice(0, 32) || 'v17m-mig';
  const rand = typeof globalThis.crypto?.randomUUID === 'function'
    ? globalThis.crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
  return `${clean}:${rand}`.slice(0, 120);
}

const STATUS_COPY = Object.freeze({
  discovered: ['已发现', 'Discovered', 'muted'],
  importable: ['可导入', 'Importable', 'ok'],
  configured: ['已配置', 'Configured', 'busy'],
  authorized: ['已授权', 'Authorized', 'ok'],
  probed: ['已探测', 'Probed', 'ok'],
  verified: ['已核验', 'Verified', 'ok'],
  unmigratable: ['不可迁移', 'Unmigratable', 'bad'],
});

const KIND_COPY = Object.freeze({
  mcp_server: ['MCP 服务', 'MCP Server', 'mcp'],
  skill: ['技能包', 'Skill', 'skill'],
  instruction: ['项目指令', 'Instructions', 'docs'],
  memory_entry: ['长期记忆（四层）', 'Long-Term Memory (4-Layer)', 'docs'],
  model_profile: ['模型路由配置', 'Model Profile', 'reasoning'],
  agent_harness: ['外部 Agent', 'Agent Harness', 'agent'],
  agent_history: ['会话与历史', 'Chat History', 'clock'],
  workspace_material: ['工作区资料摘要', 'Workspace Material', 'docs'],
  attachment: ['附件与资料引用', 'Attachment (Library + DSH)', 'docs'],
  routine: ['持续委托任务', 'Persistent Routine', 'clock'],
  proprietary_capability: ['闭源专属能力', 'Proprietary Capability', 'shield'],
  plugin: ['扩展包', 'Plugin', 'tool'],
  unknown_config: ['未识别配置', 'Unrecognized Config', 'generic'],
});

const DESTINATION_COPY = Object.freeze({
  chat_history: ['会话历史', 'Chat History'],
  library: ['资料库 (DSH 预览)', 'Library (DSH Preview)'],
  memory_management: ['记忆管理 (四层记忆)', 'Memory Management (4-Layer)'],
  capability_center: ['能力中心 (Skills & MCP)', 'Capability Center (Skills & MCP)'],
});

function resolveClientDestination(item) {
  const explicit = item?.sanitized_config?.destination_route;
  if (explicit && DESTINATION_COPY[explicit]) return explicit;
  if (item?.kind === 'memory_entry') return 'memory_management';
  if (item?.kind === 'attachment') return 'library';
  if (item?.kind === 'agent_history' && Array.isArray(item?.sanitized_config?.messages)) return 'chat_history';
  return 'capability_center';
}

const AUTH_COPY = Object.freeze({
  none: ['免额外凭据', 'No extra auth', 'muted'],
  credential_ref: ['安全凭据句柄', 'Credential ref', 'ok'],
  reauth_required: ['需重新授权账号', 'Re-auth required', 'warn'],
});

function resolveClientIconSpec(sourceClient, kind) {
  const client = String(sourceClient || '').toLowerCase();
  if (client.includes('claude')) return { id: 'claude', name: 'Claude' };
  if (client.includes('codex') || client.includes('openai')) return { id: 'codex', name: 'Codex' };
  if (client.includes('gemini')) return { id: 'gemini', name: 'Gemini' };
  const fallbackCat = (KIND_COPY[kind] || KIND_COPY.unknown_config)[2];
  return { id: client || fallbackCat, category: fallbackCat, name: sourceClient || 'Workspace' };
}

export function renderPersonalMigrationHTML(state, { say, en, theme }) {
  const stepOrder = ['discover', 'plan', 'receipt'];
  const currentStep = stepOrder.includes(state.step) ? state.step : 'discover';

  const scan = state.scanReport;
  const plan = state.plan;
  const receipt = state.receipt;
  const activeCoverage = receipt?.coverage || plan?.coverage || scan?.coverage || null;

  const stepsHtml = [
    ['discover', say('1. 盘点与选择', '1. Discover & Select')],
    ['plan', say('2. 差异预览与冲突确认', '2. Dry-Run Diff & Review')],
    ['receipt', say('3. 导入结果与回退保护', '3. Receipt & Safe Rollback')],
  ].map(([key, label]) => {
    const unlocked = key === 'discover'
      || (key === 'plan' && Boolean(scan))
      || (key === 'receipt' && Boolean(receipt));
    return `<button type="button" role="tab" class="pmig-step-tab" data-pmig-step="${esc(key)}" aria-selected="${String(currentStep === key)}" ${unlocked ? '' : 'disabled'}>${esc(label)}</button>`;
  }).join('');

  const coverageBannerHtml = activeCoverage ? (() => {
    const pct = Math.round((Number(activeCoverage.migratable_ratio ?? 1) || 0) * 100);
    return `<section class="pmig-coverage-bar" data-pmig-coverage aria-label="${esc(say('迁移覆盖率与诚实分母', 'Migration coverage summary'))}">
      <div class="pmig-cov-metric">
        <span class="pmig-cov-label">${esc(say('可迁移覆盖率（保留全部不可迁移项于分母）', 'Migratable coverage (all unmigratable gaps retained in denominator)'))}</span>
        <strong data-pmig-cov-fraction>${esc(activeCoverage.migratable_count)} / ${esc(activeCoverage.coverage_denominator)} (${esc(pct)}%)</strong>
      </div>
      <div class="pmig-cov-pills">
        <span class="pmig-pill ok" data-pmig-cov-migratable>${esc(say('可导入', 'Migratable'))}: ${esc(activeCoverage.migratable_count)}</span>
        <span class="pmig-pill bad" data-pmig-cov-unmigratable>${esc(say('不可迁移缺口', 'Unmigratable gaps'))}: ${esc(activeCoverage.unmigratable_count)}</span>
        <span class="pmig-pill warn" data-pmig-cov-reauth>${esc(say('待重连账号项', 'Needs re-auth'))}: ${esc(activeCoverage.reauth_required_count)}</span>
        ${activeCoverage.resumable_native_histories > 0 ? `<span class="pmig-pill ok" data-pmig-cov-resumable>${esc(say('原生可续接会话', 'Resumable native sessions'))}: ${esc(activeCoverage.resumable_native_histories)}</span>` : ''}
        ${activeCoverage.readonly_artifact_histories > 0 ? `<span class="pmig-pill muted" data-pmig-cov-readonly>${esc(say('只读历史摘要', 'Read-only history summaries'))}: ${esc(activeCoverage.readonly_artifact_histories)}</span>` : ''}
      </div>
    </section>`;
  })() : '';

  const errorHtml = state.error ? `<div class="pmig-alert bad" role="alert" data-pmig-error>
    <span>${esc(state.error)}</span>
    <button type="button" class="pmig-btn mini ghost" data-pmig-act="clear-error">${esc(say('关闭提示', 'Dismiss'))}</button>
  </div>` : '';

  let bodyHtml = '';

  if (currentStep === 'discover') {
    const allItems = scan?.items || [];
    const migratableItems = allItems.filter(i => i.status !== 'unmigratable');
    const unmigratableItems = allItems.filter(i => i.status === 'unmigratable');
    const blockedPaths = scan?.blocked_paths || [];

    const itemCardsHtml = migratableItems.map(item => {
      const checked = state.selectedIds.has(item.item_id);
      const statusMeta = STATUS_COPY[item.status] || STATUS_COPY.discovered;
      const kindMeta = KIND_COPY[item.kind] || KIND_COPY.unknown_config;
      const authMeta = AUTH_COPY[item.auth_requirement] || AUTH_COPY.none;
      const iconHtml = renderIconHTML(resolveClientIconSpec(item.source_client, item.kind), { size: 18, theme });

      const historyBadge = item.kind === 'agent_history'
        ? (item.history_mode === 'resumable_native'
          ? `<span class="pmig-pill ok" data-pmig-history-mode="resumable_native">${esc(say('原生会话可续接', 'Resumable native session'))}</span>`
          : `<span class="pmig-pill muted" data-pmig-history-mode="readonly_artifact_summary">${esc(say('只读摘要/归档（不可直接续跑）', 'Read-only summary/archive (non-resumable)'))}</span>`)
        : '';

      const scriptPolicyNote = item.sanitized_config?.has_companion_scripts
        ? `<span class="pmig-pill muted" data-pmig-script-policy="never_auto_execute">${esc(say('保留附带脚本 · 默认绝不自动执行', 'Scripts preserved · never auto-executed'))}</span>`
        : '';

      return `<article class="pmig-card" data-pmig-item="${esc(item.item_id)}" data-pmig-status="${esc(item.status)}" data-pmig-kind="${esc(item.kind)}" data-pmig-scope="${esc(item.scope)}" data-selected="${String(checked)}">
        <div class="pmig-card-top">
          <label class="pmig-select-row">
            <input type="checkbox" data-pmig-check="${esc(item.item_id)}" ${checked ? 'checked' : ''} />
            <span class="pmig-icon" aria-hidden="true">${iconHtml}</span>
            <span class="pmig-ident">
              <b class="pmig-name">${esc(item.name)}</b>
              <small class="pmig-sub">${esc(item.source_client)} · ${esc(kindMeta[en ? 1 : 0])} · v${esc(item.version)}</small>
            </span>
          </label>
          <span class="pmig-badge" data-tone="${esc(statusMeta[2])}">${esc(statusMeta[en ? 1 : 0])}</span>
        </div>
        <div class="pmig-pills">
          <span class="pmig-pill muted">${esc(say('作用域', 'Scope'))}: ${esc(item.scope)}</span>
          <span class="pmig-pill ${esc(authMeta[2])}" data-pmig-auth="${esc(item.auth_requirement)}">${esc(authMeta[en ? 1 : 0])}${item.credential_ref ? ` (${esc(item.credential_ref)})` : ''}</span>
          ${historyBadge}
          ${scriptPolicyNote}
        </div>
        ${item.redacted_secret_keys?.length ? `<p class="pmig-note-line">${esc(say('已剥离原客户端敏感字段（不采集裸密钥）：', 'Scrubbed source secret fields (zero raw tokens captured): '))}<code>${esc(item.redacted_secret_keys.join(', '))}</code></p>` : ''}
      </article>`;
    }).join('');

    const gapsHtml = unmigratableItems.length ? `<section class="pmig-gaps-box" data-pmig-unmigratable-section aria-label="${esc(say('不可迁移项清单（保留于覆盖率分母）', 'Unmigratable capabilities (retained in coverage denominator)'))}">
      <div class="pmig-sec-head">
        <h4>${esc(say('不可迁移专属能力与未识别项', 'Unmigratable Proprietary Capabilities & Gaps'))} (${unmigratableItems.length})</h4>
        <small>${esc(say('诚实保留在总盘点与覆盖率分母中，原客户端配置保持原状不修改。', 'Kept visible in inventory and coverage denominator; source client remains untouched.'))}</small>
      </div>
      <div class="pmig-grid">
        ${unmigratableItems.map(gap => `<article class="pmig-card unmigratable" data-pmig-item="${esc(gap.item_id)}" data-pmig-status="unmigratable">
          <div class="pmig-card-top">
            <label class="pmig-select-row">
              <input type="checkbox" disabled aria-disabled="true" />
              <span class="pmig-ident">
                <b class="pmig-name">${esc(gap.name)}</b>
                <small class="pmig-sub">${esc(gap.source_client)} · ${esc((KIND_COPY[gap.kind] || KIND_COPY.unknown_config)[en ? 1 : 0])} · ${esc(gap.scope)}</small>
              </span>
            </label>
            <span class="pmig-badge" data-tone="bad">${esc(say('不可迁移', 'Unmigratable'))}</span>
          </div>
          <p class="pmig-blocker" data-pmig-blocker>${esc(gap.blocker || say('缺少开放导出契约', 'No supported migration contract'))}</p>
        </article>`).join('')}
      </div>
    </section>` : '';

    const blockedHtml = blockedPaths.length ? `<section class="pmig-blocked-box" data-pmig-blocked-paths>
      <b>${esc(say('安全边界拦截记录', 'Security Boundary Denials'))} (${blockedPaths.length})</b>
      <ul>
        ${blockedPaths.map(b => `<li><code>${esc(b.locator)}</code> — ${esc(b.reason)} (${esc(b.code)})</li>`).join('')}
      </ul>
    </section>` : '';

    const isTextImportMode = ['chatgpt', 'claude', 'gemini', 'grok-bot', 'quick-memory'].includes(state.sourceType);
    bodyHtml = `<section class="pmig-pane" data-pmig-pane="discover">
      <div class="pmig-scan-bar">
        <label class="pmig-field">
          <span>${esc(say('导入来源类型', 'Source type'))}</span>
          <select class="pmig-input" data-pmig-source-type>
            ${MIGRATION_SOURCE_TYPES.map(st => `<option value="${esc(st.id)}" ${state.sourceType === st.id ? 'selected' : ''}>${esc(en ? st.en : st.zh)}</option>`).join('')}
          </select>
        </label>
        <label class="pmig-field">
          <span>${esc(say('允许只读扫描的目录根路径（逗号或换行分隔，越界软链自动拒绝）', 'Allowed read-only scan roots (comma or newline separated; symlink escapes rejected)'))}</span>
          <input type="text" class="pmig-input" data-pmig-roots-input value="${esc(state.rootsInput)}" placeholder="${esc(say('~/.openclaw, ~/.claude, ~/.codex, ~/.cursor, /path/to/project', '~/.openclaw, ~/.claude, ~/.codex, ~/.cursor, /path/to/project'))}" />
        </label>
        <label class="pmig-field pmig-scope-select-wrap">
          <span>${esc(say('默认作用域', 'Default scope'))}</span>
          <select class="pmig-input" data-pmig-default-scope>
            ${MIGRATION_SCOPES.map(s => {
              const scopeNames = { user: say('个人 (user)', 'Personal (user)'), project: say('项目 (project)', 'Project (project)'), profile: say('配置档案 (profile)', 'Profile (profile)') };
              return `<option value="${esc(s)}" ${state.defaultScope === s ? 'selected' : ''}>${esc(scopeNames[s] || s)}</option>`;
            }).join('')}
          </select>
        </label>
        <div class="pmig-scan-actions">
          <button type="button" class="pmig-btn primary" data-pmig-act="scan" ${state.loading ? 'disabled' : ''}>${esc(state.loading ? say('只读盘点中…', 'Scanning…') : say('开始只读盘点', 'Scan Workspace'))}</button>
          <button type="button" class="pmig-btn" data-pmig-act="sync" ${state.loading ? 'disabled' : ''}>${esc(say('增量同步', 'Incremental Sync'))}</button>
          <button type="button" class="pmig-btn" data-pmig-act="load-status" ${state.loading ? 'disabled' : ''}>${esc(say('同步状态', 'Sync Status'))}</button>
        </div>
      </div>
      <div class="pmig-quick-import" data-pmig-quick-import-box>
        <label class="pmig-field">
          <span>${esc(say('粘贴导出文件或快速记忆文本（支持 ChatGPT / Claude / Gemini Takeout / Grok Bot / 纯文本）', 'Paste exported JSON/HTML or Quick Memory text (ChatGPT, Claude, Gemini Takeout, Grok Bot, or notes)'))}</span>
          <textarea class="pmig-input pmig-textarea" rows="3" data-pmig-import-payload placeholder="${esc(say('粘贴 conversations.json、Google Takeout JSON/HTML 或要记住的偏好与事实…', 'Paste conversations.json, Google Takeout JSON/HTML, or memory facts to extract & classify…'))}">${esc(state.payloadInput || '')}</textarea>
        </label>
        <div class="pmig-scan-actions">
          <button type="button" class="pmig-btn ${isTextImportMode ? 'primary' : ''}" data-pmig-act="parse-import" ${state.loading ? 'disabled' : ''}>${esc(say('解析并预览导入内容', 'Parse & Preview Import'))}</button>
        </div>
      </div>

      ${scan ? `<div class="pmig-batch-bar" data-pmig-batch-bar>
        <span>${esc(say('已选可导入项：', 'Selected importable items: '))}<strong>${esc(state.selectedIds.size)}</strong> / ${esc(migratableItems.length)}</span>
        <div class="pmig-batch-btns">
          <button type="button" class="pmig-btn mini" data-pmig-act="select-all">${esc(say('全选可导入项', 'Select all importable'))}</button>
          <button type="button" class="pmig-btn mini" data-pmig-act="clear-selection">${esc(say('清空选择', 'Clear'))}</button>
          <button type="button" class="pmig-btn primary" data-pmig-act="plan" ${state.selectedIds.size === 0 || state.loading ? 'disabled' : ''}>${esc(say('生成干跑差异计划', 'Preview Dry-Run Plan'))}</button>
        </div>
      </div>
      ${migratableItems.length ? `<div class="pmig-grid" data-pmig-items-grid>${itemCardsHtml}</div>` : `<div class="pmig-empty" data-pmig-no-importable>${esc(say('当前路径下无可导入项。', 'No importable items discovered in these roots.'))}</div>`}
      ${gapsHtml}
      ${blockedHtml}` : `<div class="pmig-empty" data-pmig-idle>
        <p>${esc(say('支持从 OpenClaw、Claude Code、Codex、Cursor、Grok Bot 迁入工作环境，以及导入 ChatGPT、Claude、Gemini 对话历史与快速记忆。对话进入会话历史，附件进入资料库（DSH 预览），长期记忆进入四层记忆管理，Skills 与 MCP 进入能力中心。', 'Import workspaces from OpenClaw, Claude Code, Codex, Cursor, Grok Bot, or histories from ChatGPT, Claude, Gemini Takeout, and Quick Memory. Conversations route to Chat History, attachments to Library (DSH preview), long-term memories to 4-layer Memory Management, and Skills/MCP to Capability Center.'))}</p>
      </div>`}
    </section>`;
  } else if (currentStep === 'plan' && plan) {
    const ops = plan.operations || [];
    const conflicts = plan.conflicts || [];
    const reauthGroups = plan.reauth_groups || [];
    const routines = plan.routine_handoffs || [];
    const diff = plan.diff_summary || {};

    const conflictsHtml = conflicts.length ? `<section class="pmig-conflict-box" data-pmig-conflicts aria-label="${esc(say('配置或账户冲突处理', 'Conflict resolution'))}">
      <div class="pmig-sec-head">
        <h4>${esc(say('发现重名或已有连接冲突（需确认处理方式）', 'Conflicts Detected (Resolution Required Before Apply)'))} (${conflicts.length})</h4>
        <small>${esc(say('按 (identity, account, scope, config) 严格比对；绝不静默覆盖已有连接。', 'Checked strictly by (identity, account, scope, config); pre-existing connections are never overwritten silently.'))}</small>
      </div>
      ${conflicts.map(c => {
        const chosen = state.resolutions[c.item_id] || '';
        return `<div class="pmig-conflict-row" data-pmig-conflict="${esc(c.conflict_id)}" data-item-id="${esc(c.item_id)}">
          <div>
            <b>${esc(c.target_plugin_id || c.item_id)}</b> · <span class="pmig-pill bad">${esc(c.conflict_kind)}</span>
            <p class="pmig-desc">${esc(c.message)}</p>
          </div>
          <div class="pmig-conflict-actions">
            <button type="button" class="pmig-btn mini ${chosen === 'keep_existing' ? 'primary' : ''}" data-pmig-act="resolve-conflict" data-item-id="${esc(c.item_id)}" data-resolution="keep_existing">${esc(say('保留既有连接', 'Keep Existing'))}</button>
            <button type="button" class="pmig-btn mini ${chosen === 'alias' ? 'primary' : ''}" data-pmig-act="resolve-conflict" data-item-id="${esc(c.item_id)}" data-resolution="alias">${esc(say('以独立别名导入', 'Import as Alias'))}</button>
            <button type="button" class="pmig-btn mini ${chosen === 'skip' ? 'primary' : ''}" data-pmig-act="resolve-conflict" data-item-id="${esc(c.item_id)}" data-resolution="skip">${esc(say('跳过此项', 'Skip'))}</button>
          </div>
        </div>`;
      }).join('')}
    </section>` : '';

    const reauthHtml = reauthGroups.length ? `<section class="pmig-reauth-box" data-pmig-reauth-groups aria-label="${esc(say('集中账号重授权队列', 'Grouped re-authentication prompts'))}">
      <div class="pmig-sec-head">
        <h4>${esc(say('需重新连接的服务商与账号（集中呈现，不拷贝旧私密凭据）', 'Accounts Requiring Re-Authentication (Grouped by Provider & Account)'))} (${reauthGroups.length})</h4>
        <small>${esc(say('可绑定宿主已有的安全 credential_ref 句柄，或导入后在能力中心一次性完成官方授权。', 'Bind an existing host credential_ref handle now, or re-authenticate cleanly after staging.'))}</small>
      </div>
      ${reauthGroups.map(g => {
        const firstId = g.item_ids?.[0] || '';
        const draftRef = state.credentialRefDrafts[firstId] || '';
        return `<div class="pmig-reauth-row" data-pmig-reauth-group="${esc(g.group_key)}">
          <div class="pmig-reauth-meta">
            <b>${esc(g.provider)}</b> · <span class="pmig-pill muted">${esc(g.account)} · ${esc(g.scope)}</span>
            <small>${esc(say('合并覆盖项目：', 'Covers items: '))}${esc((g.item_names || []).join(', '))}</small>
          </div>
          <div class="pmig-reauth-bind">
            <input type="text" class="pmig-input" data-pmig-cred-input="${esc(firstId)}" data-group-items="${esc((g.item_ids || []).join(','))}" value="${esc(draftRef)}" placeholder="${esc(say('可选：绑定安全 credential_ref（禁止填裸密钥）', 'Optional: safe credential_ref ID (no raw keys)'))}" />
            <button type="button" class="pmig-btn mini" data-pmig-act="queue-reauth" data-provider="${esc(g.provider)}">${esc(say('加入能力中心认证队列', 'Queue Host Auth'))}</button>
          </div>
        </div>`;
      }).join('')}
    </section>` : '';

    const routinesHtml = routines.length ? `<section class="pmig-routines-box" data-pmig-routines aria-label="${esc(say('持续委托单一执行归属移交', 'Single-owner routine handoff'))}">
      <div class="pmig-sec-head">
        <h4>${esc(say('持续委托任务移交预览（严格单一调度归属）', 'Continuous Routine Handoffs (Strict Single-Scheduler Ownership)'))} (${routines.length})</h4>
        <small>${esc(say('迁移绝不自动开启双端重复定时执行；默认在秘秘侧保持暂停待接管，完整保留触发器、期限与最近回执。', 'Migration never auto-enables duplicate cron execution on both hosts; routines stage paused on Mimi while preserving triggers, deadlines, and last receipts.'))}</small>
      </div>
      ${routines.map(r => `<div class="pmig-routine-row" data-pmig-routine="${esc(r.routine_id)}" data-active-owner="${esc(r.active_owner)}" data-target-enabled="${String(r.target_scheduler_enabled)}">
        <div>
          <b>${esc(r.name)}</b> · <code>${esc(r.schedule)}</code> (${esc(r.timezone)})
          <small>${esc(say('当前唯一执行方：', 'Active scheduler owner: '))}<strong>${esc(r.active_owner)}</strong> · ${esc(say('秘秘定时启用：', 'Mimi scheduler enabled: '))}<code>${String(r.target_scheduler_enabled)}</code>${r.deadline ? ` · ${esc(say('期限：', 'Deadline: '))}${esc(r.deadline)}` : ''}${r.last_receipt?.receipt_ref ? ` · ${esc(say('最近回执：', 'Last receipt: '))}${esc(r.last_receipt.receipt_ref)}` : ''}</small>
          ${r.blocker ? `<p class="pmig-note-line">${esc(r.blocker)}</p>` : ''}
        </div>
      </div>`).join('')}
    </section>` : '';

    const opsHtml = ops.map(op => `<div class="pmig-op-row" data-pmig-op="${esc(op.item_id)}" data-pmig-op-action="${esc(op.action)}">
      <div>
        <b>${esc(op.name)}</b> <small>(${esc(op.source_client)} · ${esc(op.scope)} · ${esc(op.account)})</small>
        <small class="pmig-mono">${esc(op.target_plugin_id || '—')} · ${esc(op.reason || '')}</small>
      </div>
      <span class="pmig-badge" data-tone="${op.action === 'create' ? 'ok' : (op.action.includes('conflict') || op.action.includes('blocked') ? 'bad' : 'muted')}">${esc(op.action)}</span>
    </div>`).join('');

    const destCounts = diff.destination_counts || (() => {
      const counts = { chat_history: 0, library: 0, memory_management: 0, capability_center: 0 };
      for (const op of ops) {
        if (!['create', 'noop_existing', 'deduplicate'].includes(op.action)) continue;
        const route = resolveClientDestination(op.item_snapshot || op);
        counts[route] = (counts[route] || 0) + 1;
      }
      return counts;
    })();
    const destRoutingPlanHtml = `<section class="pmig-dest-grid" data-pmig-destination-routing aria-label="${esc(say('四向内容去向路由', '4-Way Destination Routing'))}">
      <div class="pmig-dest-card" data-pmig-dest="chat_history">
        <small>${esc(say('对话历史 → 会话历史', 'Conversations → Chat History'))}</small>
        <strong>${esc(destCounts.chat_history ?? 0)}</strong>
      </div>
      <div class="pmig-dest-card" data-pmig-dest="library">
        <small>${esc(say('附件 → 资料库 (DSH 预览)', 'Attachments → Library (DSH Preview)'))}</small>
        <strong>${esc(destCounts.library ?? 0)}</strong>
      </div>
      <div class="pmig-dest-card" data-pmig-dest="memory_management">
        <small>${esc(say('长期记忆 → 记忆管理 (四层)', 'Long-term Memories → Memory (4-Layer)'))}</small>
        <strong>${esc(destCounts.memory_management ?? 0)}</strong>
      </div>
      <div class="pmig-dest-card" data-pmig-dest="capability_center">
        <small>${esc(say('Skills 与 MCP → 能力中心', 'Skills & MCP → Capability Center'))}</small>
        <strong>${esc(destCounts.capability_center ?? 0)}</strong>
      </div>
    </section>`;

    bodyHtml = `<section class="pmig-pane" data-pmig-pane="plan">
      <div class="pmig-diff-summary" data-pmig-diff-summary>
        <span class="pmig-pill ok">${esc(say('新增绑定', 'Create'))}: ${esc(diff.create_count ?? 0)}</span>
        <span class="pmig-pill muted">${esc(say('兼容复用', 'Reuse existing'))}: ${esc(diff.noop_existing_count ?? 0)}</span>
        <span class="pmig-pill muted">${esc(say('跨端去重', 'Deduplicate'))}: ${esc(diff.deduplicate_count ?? 0)}</span>
        <span class="pmig-pill ${conflicts.length ? 'bad' : 'muted'}">${esc(say('待解冲突', 'Conflicts'))}: ${esc(conflicts.length)}</span>
        <code class="pmig-digest">${esc(plan.plan_digest)}</code>
      </div>
      ${destRoutingPlanHtml}

      ${conflictsHtml}
      ${reauthHtml}
      ${routinesHtml}

      <div class="pmig-ops-list" data-pmig-ops-list>${opsHtml}</div>

      <div class="pmig-approval-bar" data-pmig-approval-bar>
        <label class="pmig-check-consent">
          <input type="checkbox" data-pmig-install-approved ${state.installApproved ? 'checked' : ''} />
          <span>
            <b>${esc(say('我已核对差异计划，确认以受控停用状态导入所选项目', 'I have reviewed the dry-run diff and approve importing selected items in a safe disabled state'))}</b>
            <small>${esc(say('导入仅创建受控扩展绑定，不会修改原客户端配置、不会自动执行未知脚本，也不会同时开启重复定时任务。', 'Imports safely into Mimi without modifying original apps, auto-running unknown scripts, or enabling duplicate schedules.'))}</small>
          </span>
        </label>
        <div class="pmig-foot-btns">
          <button type="button" class="pmig-btn" data-pmig-act="back-to-discover">${esc(say('返回调整选择', 'Back to Selection'))}</button>
          <button type="button" class="pmig-btn primary" data-pmig-act="apply" ${(!plan.can_apply || !state.installApproved || state.loading) ? 'disabled' : ''}>${esc(state.loading ? say('正在导入…', 'Applying…') : say('确认执行幂等导入', 'Apply Migration'))}</button>
        </div>
      </div>
    </section>`;
  } else if (currentStep === 'receipt' && receipt) {
    const appliedItems = receipt.applied_items || [];
    const reauthGroups = receipt.reauth_groups || [];
    const routines = receipt.routine_handoffs || [];
    const routing = receipt.destination_routing || {};
    const chatIds = routing.chat_history?.created_session_ids || [];
    const libIds = routing.library?.created_attachment_ids || [];
    const dshRefs = routing.library?.dsh_preview_refs || [];
    const memKeys = routing.memory_management?.created_memory_keys || [];
    const layerCounts = routing.memory_management?.layer_counts || {};
    const capIds = routing.capability_center?.created_plugin_ids || receipt.created_plugin_ids || [];
    const canRollback = !receipt.rolled_back && (
      receipt.created_plugin_ids?.length
      || receipt.routine_handoffs?.length
      || chatIds.length
      || libIds.length
      || memKeys.length
    );

    const routingReceiptHtml = `<section class="pmig-dest-grid" data-pmig-destination-routing>
      <div class="pmig-dest-card" data-pmig-dest="chat_history">
        <small>${esc(say('会话历史', 'Chat History'))}</small>
        <strong>${esc(chatIds.length)}</strong>
      </div>
      <div class="pmig-dest-card" data-pmig-dest="library">
        <small>${esc(say('资料库附件 (DSH)', 'Library (DSH)'))}</small>
        <strong>${esc(libIds.length)}</strong>
        ${dshRefs.length ? `<div class="pmig-dsh-refs">${dshRefs.map(ref => `<button type="button" class="pmig-btn mini" data-pmig-act="preview-dsh" data-dsh-ref="${esc(ref)}"><code>${esc(ref)}</code></button>`).join('')}</div>` : ''}
      </div>
      <div class="pmig-dest-card" data-pmig-dest="memory_management">
        <small>${esc(say('四层记忆管理', '4-Layer Memory'))}</small>
        <strong>${esc(memKeys.length)}</strong>
        <small class="pmig-mono">L1:${esc(layerCounts.layer_a_source || 0)} L2:${esc(layerCounts.layer_b_reading_record || 0)} L3:${esc(layerCounts.layer_c_derived_knowledge || 0)} L4:${esc(layerCounts.layer_d_published_skill || 0)}</small>
      </div>
      <div class="pmig-dest-card" data-pmig-dest="capability_center">
        <small>${esc(say('能力中心 (Skills & MCP)', 'Capability Center'))}</small>
        <strong>${esc(capIds.length)}</strong>
      </div>
    </section>
    ${state.activeDshPreview ? `<div class="pmig-dsh-preview" data-pmig-dsh-preview data-preview-component="ui-sidebar-documentpreview">
      <b>${esc(say('DSH 文档预览引用', 'DSH Document Preview Ref'))}</b>: <code>${esc(state.activeDshPreview)}</code>
    </div>` : ''}
    <div class="pmig-memory-search-bar" data-pmig-memory-search-bar>
      <input type="text" class="pmig-input" data-pmig-memory-search-input value="${esc(state.memorySearchQuery || '')}" placeholder="${esc(say('检索已导入的四层记忆…', 'Search imported 4-layer memories…'))}" />
      <button type="button" class="pmig-btn mini" data-pmig-act="search-memories">${esc(say('检索四层记忆', 'Search Memories'))}</button>
    </div>
    ${Array.isArray(state.memorySearchResults) ? `<div class="pmig-ops-list" data-pmig-memory-results>
      ${state.memorySearchResults.length ? state.memorySearchResults.map(m => `<div class="pmig-op-row" data-pmig-memory-hit="${esc(m.subject_key || m.context_id || '')}" data-memory-layer="${esc(m.layer || '')}">
        <div><b>${esc(m.layer || 'layer_c_derived_knowledge')}</b> · <small>${esc(m.summary || '')}</small></div>
      </div>`).join('') : `<p class="pmig-note-line">${esc(say('未命中匹配记忆条目。', 'No matching memory entries.'))}</p>`}
    </div>` : ''}`;

    bodyHtml = `<section class="pmig-pane" data-pmig-pane="receipt" data-pmig-migration-id="${esc(receipt.migration_id)}" data-pmig-rolled-back="${String(Boolean(receipt.rolled_back))}">
      <div class="pmig-receipt-banner" data-tone="${receipt.rolled_back ? 'muted' : (receipt.ok ? 'ok' : 'bad')}">
        <div>
          <b>${esc(receipt.rolled_back
            ? say('本次迁移新增绑定已安全回滚（既有连接与授权完整保留）', 'Migration rolled back safely (pre-existing connections & grants preserved)')
            : (receipt.ok
              ? say('导入与迁移已完成', 'Import and Migration Applied')
              : say('迁移执行未完成', 'Migration Failed')))}</b>
          <small>${esc(say('回执编号：', 'Receipt ID: '))}<code>${esc(receipt.migration_id)}</code>${receipt.idempotent_replay ? ` · <span data-pmig-idempotent-replay="true">${esc(say('幂等重放命中（零重复写入）', 'Idempotent replay (zero duplicate writes)'))}</span>` : ''}</small>
        </div>
        <div class="pmig-foot-btns">
          ${canRollback
            ? `<button type="button" class="pmig-btn danger" data-pmig-act="rollback" ${state.loading ? 'disabled' : ''}>${esc(say('安全撤销本次新增导入', 'Rollback Newly Created Items'))}</button>`
            : ''}
          <button type="button" class="pmig-btn" data-pmig-act="back-to-discover">${esc(say('返回盘点视图', 'Back to Inventory'))}</button>
        </div>
      </div>

      ${routingReceiptHtml}

      ${receipt.rollback_receipt ? `<div class="pmig-rollback-summary" data-pmig-rollback-summary>
        <span>${esc(say('已移除本次新增：', 'Removed newly created: '))}<code>${esc([
          ...(receipt.rollback_receipt.removed_plugin_ids || []),
          ...(receipt.rollback_receipt.removed_session_ids || []),
          ...(receipt.rollback_receipt.removed_attachment_ids || []),
          ...(receipt.rollback_receipt.removed_memory_keys || []),
        ].join(', ') || 'none')}</code></span>
        <span>${esc(say('完好保留既有连接：', 'Preserved pre-existing: '))}<code>${esc((receipt.rollback_receipt.preserved_pre_existing_ids || []).join(', ') || 'none')}</code></span>
      </div>` : ''}

      <div class="pmig-ops-list" data-pmig-applied-list>
        ${appliedItems.map(a => {
          const stMeta = STATUS_COPY[a.status] || STATUS_COPY.configured;
          return `<div class="pmig-op-row" data-pmig-applied-item="${esc(a.item_id)}" data-pmig-status="${esc(a.status)}">
            <div>
              <b><code>${esc(a.target_plugin_id || a.item_id)}</code></b>
              <small>${esc(a.action_taken)}${a.pre_existing ? ` (${esc(say('既有连接保留', 'pre-existing preserved'))})` : ''}${a.credential_ref ? ` · ref: ${esc(a.credential_ref)}` : ''}</small>
            </div>
            <span class="pmig-badge" data-tone="${esc(stMeta[2])}">${esc(stMeta[en ? 1 : 0])}</span>
          </div>`;
        }).join('')}
      </div>

      ${reauthGroups.length && !receipt.rolled_back ? `<section class="pmig-reauth-box" data-pmig-post-reauth>
        <div class="pmig-sec-head">
          <h4>${esc(say('待完成账号重授权', 'Pending Account Re-Authentication'))} (${reauthGroups.length})</h4>
        </div>
        ${reauthGroups.map(g => `<div class="pmig-reauth-row" data-pmig-reauth-group="${esc(g.group_key)}">
          <div>
            <b>${esc(g.provider)}</b> · <span>${esc(g.account)} (${esc(g.scope)})</span>
            <small>${esc((g.item_names || []).join(', '))}</small>
          </div>
          <button type="button" class="pmig-btn primary mini" data-pmig-act="queue-reauth" data-provider="${esc(g.provider)}">${esc(say('前往重新授权', 'Re-authenticate'))}</button>
        </div>`).join('')}
      </section>` : ''}

      ${routines.length && !receipt.rolled_back ? `<section class="pmig-routines-box" data-pmig-receipt-routines>
        <div class="pmig-sec-head">
          <h4>${esc(say('持续委托移交状态', 'Staged Routine Handoffs'))} (${routines.length})</h4>
        </div>
        ${routines.map(r => `<div class="pmig-routine-row" data-pmig-routine="${esc(r.routine_id)}" data-active-owner="${esc(r.active_owner)}">
          <b>${esc(r.name)}</b> · <span>${esc(say('唯一执行方：', 'Active owner: '))}<code>${esc(r.active_owner)}</code> · ${esc(say('状态：', 'State: '))}<code>${esc(r.handoff_state)}</code></span>
        </div>`).join('')}
      </section>` : ''}
    </section>`;
  }

  return `<section class="pmig-root" data-personal-migration data-pmig-current-step="${esc(currentStep)}" data-theme="${esc(theme)}">
    <header class="pmig-head">
      <div class="pmig-head-title">
        <h3>${esc(say('导入与迁移', 'Import and Migration'))}</h3>
        <p>${esc(say('ChatGPT、Claude、Gemini 及其他智能体', 'ChatGPT, Claude, Gemini and other agents'))}</p>
      </div>
      <div class="pmig-steps" role="tablist" aria-label="${esc(say('迁移步骤', 'Migration wizard steps'))}">${stepsHtml}</div>
    </header>
    ${coverageBannerHtml}
    ${errorHtml}
    ${bodyHtml}
  </section>`;
}

export function mountPersonalMigrationView(ctx, container, options = {}) {
  if (!ctx || typeof ctx.http !== 'function') {
    throw new Error('mountPersonalMigrationView requires ctx.http');
  }
  if (!container) {
    throw new Error('mountPersonalMigrationView requires a target container element');
  }

  const doc = container.ownerDocument || ctx.root?.ownerDocument || globalThis.document;
  const isEn = () => language(doc) === 'en';
  const say = (zh, en) => (isEn() ? en : zh);

  let disposed = false;

  const initialRoots = Array.isArray(options.allowedRoots)
    ? options.allowedRoots.join(', ')
    : String(options.allowedRoots || '');

  const state = {
    step: 'discover',
    loading: false,
    sourceType: MIGRATION_SOURCE_TYPES.some(s => s.id === options.defaultSourceType) ? options.defaultSourceType : 'workspace',
    rootsInput: initialRoots,
    payloadInput: String(options.initialPayload || ''),
    defaultScope: MIGRATION_SCOPES.includes(options.defaultScope) ? options.defaultScope : 'user',
    scanReport: null,
    selectedIds: new Set(),
    resolutions: {},
    credentialRefDrafts: {},
    plan: null,
    activeIdempotencyKey: null,
    installApproved: false,
    receipt: null,
    activeDshPreview: null,
    memorySearchQuery: '',
    memorySearchResults: null,
    error: null,
  };

  function render() {
    if (disposed) return;
    const theme = doc?.documentElement?.getAttribute?.('data-theme') === 'dark' ? 'dark' : 'light';
    container.innerHTML = renderPersonalMigrationHTML(state, {
      say,
      en: isEn(),
      theme,
    });
  }

  function parseRootsList(rawInput) {
    return String(rawInput ?? '')
      .split(/[\n,]+/)
      .map(s => s.trim())
      .filter(Boolean);
  }

  function syncInputsFromDom() {
    const sourceEl = container.querySelector?.('[data-pmig-source-type]');
    if (sourceEl && MIGRATION_SOURCE_TYPES.some(s => s.id === sourceEl.value)) {
      state.sourceType = sourceEl.value;
    }
    const rootsEl = container.querySelector?.('[data-pmig-roots-input]');
    if (rootsEl) state.rootsInput = rootsEl.value ?? state.rootsInput;
    const payloadEl = container.querySelector?.('[data-pmig-import-payload]');
    if (payloadEl) state.payloadInput = payloadEl.value ?? state.payloadInput;
    const memQueryEl = container.querySelector?.('[data-pmig-memory-search-input]');
    if (memQueryEl) state.memorySearchQuery = memQueryEl.value ?? state.memorySearchQuery;
    const scopeEl = container.querySelector?.('[data-pmig-default-scope]');
    if (scopeEl && MIGRATION_SCOPES.includes(scopeEl.value)) {
      state.defaultScope = scopeEl.value;
    }
    for (const credEl of container.querySelectorAll?.('[data-pmig-cred-input]') || []) {
      const key = credEl.dataset?.pmigCredInput || credEl.getAttribute?.('data-pmig-cred-input');
      if (key) state.credentialRefDrafts[key] = credEl.value ?? '';
    }
  }

  async function scanWorkspace({
    allowedRoots = null,
    clientSpecs = null,
    defaultScope = null,
    sourceType = null,
  } = {}) {
    if (disposed) return null;
    syncInputsFromDom();
    const roots = Array.isArray(allowedRoots)
      ? allowedRoots
      : parseRootsList(allowedRoots ?? state.rootsInput);
    const effScope = defaultScope || state.defaultScope;
    const effSource = sourceType || state.sourceType;

    state.loading = true;
    state.error = null;
    render();
    try {
      const res = await ctx.http('/api/features/migration/scan', {
        method: 'POST',
        body: {
          allowed_roots: roots,
          ...(effSource && effSource !== 'workspace' ? { source_type: effSource } : {}),
          ...(Array.isArray(clientSpecs) ? { client_specs: clientSpecs } : {}),
          default_scope: effScope,
        },
      });
      state.scanReport = res;
      state.selectedIds = new Set(
        (res?.items || [])
          .filter(it => it.status !== 'unmigratable')
          .map(it => it.item_id),
      );
      state.resolutions = {};
      state.plan = null;
      state.installApproved = false;
      state.step = 'discover';
      ctx.emit?.('migration:scanned', { scan_id: res?.scan_id, coverage: res?.coverage });
      return res;
    } catch (err) {
      state.error = sanitizeMessage(err, say('只读盘点失败', 'Workspace scan failed'));
      throw err;
    } finally {
      state.loading = false;
      render();
    }
  }

  async function parseImportPayload({
    sourceType = null,
    payload = null,
    defaultScope = null,
  } = {}) {
    if (disposed) return null;
    syncInputsFromDom();
    const effSource = sourceType || state.sourceType || 'auto';
    const effPayload = payload ?? state.payloadInput;
    const effScope = defaultScope || state.defaultScope;
    state.loading = true;
    state.error = null;
    render();
    try {
      const res = await ctx.http('/api/features/migration/parse-import', {
        method: 'POST',
        body: {
          source_type: effSource === 'workspace' ? 'auto' : effSource,
          payload: effPayload,
          default_scope: effScope,
        },
      });
      state.scanReport = res;
      state.selectedIds = new Set(
        (res?.items || [])
          .filter(it => it.status !== 'unmigratable')
          .map(it => it.item_id),
      );
      state.resolutions = {};
      state.plan = null;
      state.installApproved = false;
      state.step = 'discover';
      ctx.emit?.('migration:scanned', { scan_id: res?.scan_id, coverage: res?.coverage });
      return res;
    } catch (err) {
      state.error = sanitizeMessage(err, say('解析导入内容失败', 'Failed to parse import content'));
      throw err;
    } finally {
      state.loading = false;
      render();
    }
  }

  async function syncWorkspace({ sourceType = null, allowedRoots = null, dryRun = true } = {}) {
    if (disposed) return null;
    syncInputsFromDom();
    const effSource = sourceType || state.sourceType;
    const roots = Array.isArray(allowedRoots) ? allowedRoots : parseRootsList(allowedRoots ?? state.rootsInput);
    state.loading = true;
    state.error = null;
    render();
    try {
      const res = await ctx.http('/api/features/migration/sync', {
        method: 'POST',
        body: {
          source_type: effSource,
          allowed_roots: roots,
          dry_run: dryRun,
          default_scope: state.defaultScope,
        },
      });
      if (res?.plan) {
        state.plan = res.plan;
        state.step = 'plan';
      } else if (res?.receipt) {
        state.receipt = res.receipt;
        state.step = 'receipt';
      }
      return res;
    } catch (err) {
      state.error = sanitizeMessage(err, say('增量同步失败', 'Incremental sync failed'));
      throw err;
    } finally {
      state.loading = false;
      render();
    }
  }

  async function searchMemories(query = null) {
    if (disposed) return null;
    syncInputsFromDom();
    const q = query ?? state.memorySearchQuery ?? '';
    state.memorySearchQuery = q;
    state.loading = true;
    state.error = null;
    render();
    try {
      const res = await ctx.http(`/api/features/migration/memories/search?q=${encodeURIComponent(q)}`);
      state.memorySearchResults = Array.isArray(res?.items) ? res.items : [];
      return res;
    } catch (err) {
      state.error = sanitizeMessage(err, say('记忆检索失败', 'Memory search failed'));
      throw err;
    } finally {
      state.loading = false;
      render();
    }
  }

  async function loadStatus() {
    if (disposed) return null;
    state.loading = true;
    state.error = null;
    render();
    try {
      const res = await ctx.http('/api/features/migration/status');
      if (res?.latest_scan && !state.scanReport) {
        state.scanReport = res.latest_scan;
        state.selectedIds = new Set(
          (res.latest_scan.items || [])
            .filter(it => it.status !== 'unmigratable')
            .map(it => it.item_id),
        );
      }
      if (res?.latest_plan && !state.plan) {
        state.plan = res.latest_plan;
      }
      if (Array.isArray(res?.migrations) && res.migrations.length > 0) {
        state.receipt = res.migrations[res.migrations.length - 1];
      }
      return res;
    } catch (err) {
      state.error = sanitizeMessage(err, say('读取迁移状态失败', 'Failed to read migration status'));
      throw err;
    } finally {
      state.loading = false;
      render();
    }
  }

  async function previewPlan({ resolutions = null } = {}) {
    if (disposed) return null;
    if (!state.scanReport) {
      throw new Error(say('请先运行只读盘点', 'Run workspace scan first'));
    }
    if (resolutions && typeof resolutions === 'object') {
      state.resolutions = { ...state.resolutions, ...resolutions };
    }
    const idemKey = makeMigrationIdempotencyKey(`plan-${state.scanReport.scan_id}`);
    state.loading = true;
    state.error = null;
    render();
    try {
      const res = await ctx.http('/api/features/migration/plan', {
        method: 'POST',
        body: {
          scan_id: state.scanReport.scan_id,
          scan_report: state.scanReport,
          selected_ids: [...state.selectedIds],
          resolutions: state.resolutions,
          idempotency_key: idemKey,
        },
      });
      state.plan = res;
      state.activeIdempotencyKey = res?.idempotency_key || idemKey;
      state.installApproved = false;
      state.step = 'plan';
      ctx.emit?.('migration:planned', { plan_id: res?.plan_id, can_apply: res?.can_apply });
      return res;
    } catch (err) {
      state.error = sanitizeMessage(err, say('生成差异计划失败', 'Failed to generate dry-run plan'));
      throw err;
    } finally {
      state.loading = false;
      render();
    }
  }

  function collectValidatedCredentialRefs() {
    syncInputsFromDom();
    const out = {};
    for (const credEl of container.querySelectorAll?.('[data-pmig-cred-input]') || []) {
      const rawVal = credEl.value ?? '';
      const validRef = validateSafeCredentialRef(rawVal);
      if (!validRef) continue;
      const groupItems = String(credEl.dataset?.groupItems || credEl.getAttribute?.('data-group-items') || '')
        .split(',')
        .map(s => s.trim())
        .filter(Boolean);
      for (const itemId of groupItems) {
        out[itemId] = validRef;
      }
    }
    for (const [k, rawVal] of Object.entries(state.credentialRefDrafts)) {
      const validRef = validateSafeCredentialRef(rawVal);
      if (validRef && !out[k]) out[k] = validRef;
    }
    return out;
  }

  async function applyCurrentPlan({
    installApproved = state.installApproved,
    credentialRefs = null,
    idempotencyKey = null,
  } = {}) {
    if (disposed) return null;
    if (!state.plan) {
      throw new Error(say('请先生成干跑计划', 'Create a dry-run migration plan first'));
    }
    if (!installApproved) {
      const msg = say('必须显式勾选导入确认后才能执行迁移', 'Explicit install_approved confirmation is required');
      state.error = msg;
      render();
      throw new Error(msg);
    }

    let effCredRefs = {};
    try {
      effCredRefs = credentialRefs
        ? Object.fromEntries(
            Object.entries(credentialRefs)
              .map(([k, v]) => [k, validateSafeCredentialRef(v)])
              .filter(([, v]) => Boolean(v)),
          )
        : collectValidatedCredentialRefs();
    } catch (credErr) {
      state.error = sanitizeMessage(credErr);
      render();
      throw credErr;
    }

    const effIdem = idempotencyKey || state.activeIdempotencyKey || state.plan.idempotency_key;
    state.loading = true;
    state.error = null;
    render();
    try {
      const res = await ctx.http('/api/features/migration/apply', {
        method: 'POST',
        body: {
          plan_id: state.plan.plan_id,
          plan: state.plan,
          idempotency_key: effIdem,
          install_approved: true,
          ...(Object.keys(effCredRefs).length ? { credential_refs: effCredRefs } : {}),
        },
      });
      state.receipt = res;
      state.step = 'receipt';
      ctx.emit?.('migration:applied', {
        migration_id: res?.migration_id,
        created_plugin_ids: res?.created_plugin_ids || [],
        reauth_groups: res?.reauth_groups || [],
      });
      ctx.emit?.('plugins:refresh', { source: 'personal_migration' });
      return res;
    } catch (err) {
      state.error = sanitizeMessage(err, say('执行迁移导入失败', 'Migration apply failed'));
      throw err;
    } finally {
      state.loading = false;
      render();
    }
  }

  async function rollbackCurrentMigration(migrationId = null) {
    if (disposed) return null;
    const targetId = migrationId || state.receipt?.migration_id;
    if (!targetId) {
      throw new Error(say('无可回退的迁移记录', 'No active migration receipt to roll back'));
    }
    state.loading = true;
    state.error = null;
    render();
    try {
      const rb = await ctx.http('/api/features/migration/rollback', {
        method: 'POST',
        body: { migration_id: targetId },
      });
      if (state.receipt && state.receipt.migration_id === targetId) {
        state.receipt = {
          ...state.receipt,
          rolled_back: true,
          rollback_receipt: rb,
        };
      }
      ctx.emit?.('migration:rolled-back', {
        migration_id: targetId,
        removed_plugin_ids: rb?.removed_plugin_ids || [],
        preserved_pre_existing_ids: rb?.preserved_pre_existing_ids || [],
      });
      ctx.emit?.('plugins:refresh', { source: 'personal_migration_rollback' });
      return rb;
    } catch (err) {
      state.error = sanitizeMessage(err, say('迁移回退失败', 'Migration rollback failed'));
      throw err;
    } finally {
      state.loading = false;
      render();
    }
  }

  function queueProviderReauth(providerId) {
    if (!providerId) return;
    ctx.emit?.('capability:auth-required', {
      provider_id: providerId,
      reason: 'MIGRATION_REAUTH_REQUIRED',
    });
    ctx.ui?.toast?.(
      say(
        `已将 ${providerId} 加入能力中心重授权队列`,
        `Queued ${providerId} in Capability Center re-authentication queue`,
      ),
    );
  }

  const onChange = event => {
    const target = event.target;
    if (!target) return;
    syncInputsFromDom();
    const checkId = target.dataset?.pmigCheck || target.getAttribute?.('data-pmig-check');
    if (checkId) {
      if (target.checked) state.selectedIds.add(checkId);
      else state.selectedIds.delete(checkId);
      render();
      return;
    }
    if (target.hasAttribute?.('data-pmig-install-approved')) {
      state.installApproved = Boolean(target.checked);
      render();
    }
  };

  const onClick = event => {
    const target = event.target;
    if (!target?.closest) return;

    const stepBtn = target.closest('[data-pmig-step]');
    if (stepBtn && !stepBtn.disabled && !stepBtn.hasAttribute?.('disabled')) {
      syncInputsFromDom();
      const nextStep = stepBtn.dataset?.pmigStep || stepBtn.getAttribute('data-pmig-step');
      if (nextStep === 'discover' || (nextStep === 'plan' && state.plan) || (nextStep === 'receipt' && state.receipt)) {
        state.step = nextStep;
        render();
      }
      return;
    }

    const actBtn = target.closest('[data-pmig-act]');
    if (!actBtn || actBtn.disabled || actBtn.hasAttribute?.('disabled')) return;
    const act = actBtn.dataset?.pmigAct || actBtn.getAttribute('data-pmig-act');

    if (act === 'clear-error') {
      state.error = null;
      render();
      return;
    }
    if (act === 'scan') {
      void scanWorkspace().catch(() => {});
      return;
    }
    if (act === 'parse-import') {
      void parseImportPayload().catch(() => {});
      return;
    }
    if (act === 'sync') {
      void syncWorkspace().catch(() => {});
      return;
    }
    if (act === 'search-memories') {
      void searchMemories().catch(() => {});
      return;
    }
    if (act === 'preview-dsh') {
      const dshRef = actBtn.dataset?.dshRef || actBtn.getAttribute('data-dsh-ref');
      state.activeDshPreview = dshRef || null;
      ctx.emit?.('dsh:document-preview', { ref: dshRef, component: 'ui-sidebar-documentpreview' });
      render();
      return;
    }
    if (act === 'load-status') {
      void loadStatus().catch(() => {});
      return;
    }
    if (act === 'select-all') {
      for (const item of state.scanReport?.items || []) {
        if (item.status !== 'unmigratable') state.selectedIds.add(item.item_id);
      }
      render();
      return;
    }
    if (act === 'clear-selection') {
      state.selectedIds.clear();
      render();
      return;
    }
    if (act === 'plan') {
      void previewPlan().catch(() => {});
      return;
    }
    if (act === 'resolve-conflict') {
      const itemId = actBtn.dataset?.itemId || actBtn.getAttribute('data-item-id');
      const resolution = actBtn.dataset?.resolution || actBtn.getAttribute('data-resolution');
      if (itemId && resolution) {
        void previewPlan({ resolutions: { [itemId]: resolution } }).catch(() => {});
      }
      return;
    }
    if (act === 'queue-reauth') {
      const provider = actBtn.dataset?.provider || actBtn.getAttribute('data-provider');
      queueProviderReauth(provider);
      return;
    }
    if (act === 'back-to-discover') {
      state.step = 'discover';
      render();
      return;
    }
    if (act === 'apply') {
      void applyCurrentPlan().catch(() => {});
      return;
    }
    if (act === 'rollback') {
      void rollbackCurrentMigration().catch(() => {});
    }
  };

  const onLocaleChange = () => {
    syncInputsFromDom();
    render();
  };

  container.addEventListener?.('click', onClick);
  container.addEventListener?.('change', onChange);
  doc?.addEventListener?.('mimi:language', onLocaleChange);

  const offs = [
    ctx.on?.('auth:retired', () => {
      state.scanReport = null;
      state.plan = null;
      state.receipt = null;
      state.selectedIds.clear();
      state.step = 'discover';
      render();
    }),
  ].filter(Boolean);

  // Render immediately with ZERO eager network calls!
  render();

  return Object.freeze({
    scan: scanWorkspace,
    parseImport: parseImportPayload,
    sync: syncWorkspace,
    searchMemories,
    loadStatus,
    previewPlan,
    setInstallApproved(approved) {
      syncInputsFromDom();
      state.installApproved = Boolean(approved);
      render();
    },
    setSelectedIds(ids) {
      syncInputsFromDom();
      state.selectedIds = new Set(ids);
      render();
    },
    setCredentialRefDraft(itemId, refId) {
      validateSafeCredentialRef(refId);
      state.credentialRefDrafts[itemId] = String(refId ?? '').trim();
      render();
    },
    apply: applyCurrentPlan,
    rollback: rollbackCurrentMigration,
    snapshot() {
      return {
        step: state.step,
        loading: state.loading,
        sourceType: state.sourceType,
        rootsInput: state.rootsInput,
        payloadInput: state.payloadInput,
        defaultScope: state.defaultScope,
        selectedIds: [...state.selectedIds],
        resolutions: { ...state.resolutions },
        installApproved: state.installApproved,
        scanReport: state.scanReport,
        plan: state.plan,
        receipt: state.receipt,
        activeDshPreview: state.activeDshPreview,
        memorySearchResults: state.memorySearchResults,
        error: state.error,
      };
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      offs.forEach(off => off());
      container.removeEventListener?.('click', onClick);
      container.removeEventListener?.('change', onChange);
      doc?.removeEventListener?.('mimi:language', onLocaleChange);
      container.innerHTML = '';
    },
  });
}

export default {
  id: 'personal_migration',
  mount(ctx) {
    // Zero eager startup HTTP traffic and zero standalone <dialog> elements;
    // mounted on demand by Personalization settings, Memory Management shortcut, and post-setup onboarding.
    const activeHandles = new Map();
    const mountInto = payload => {
      const hostContainer = payload?.container;
      if (!hostContainer) return;
      activeHandles.get(hostContainer)?.dispose?.();
      activeHandles.set(hostContainer, mountPersonalMigrationView(ctx, hostContainer, payload?.options || {}));
    };
    const offs = [
      ctx.on?.('personalization:mount-migration', mountInto),
      ctx.on?.('memory:mount-migration', mountInto),
      ctx.on?.('onboarding:mount-migration', mountInto),
    ].filter(Boolean);
    return () => {
      offs.forEach(off => off());
      for (const h of activeHandles.values()) h?.dispose?.();
      activeHandles.clear();
    };
  },
  actions: {},
};
