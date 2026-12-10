// V17P-W09: Scoped Modals inside Capability Center (Inspect, Explicit Separate Approvals,
// Non-Secret Configure + credential_ref Selector, Scoped Grant/Revoke, and Tool Test Runner).
// Zero standalone window; zero raw secret inputs or displays.

import {
  SECRET_FIELD_NAMES,
  SUPPORTED_GRANT_SCOPES,
   redactPluginSecrets,
  sanitizeDisplayText,
} from '../../shared/capabilities/plugin-catalog.js';

const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
}[ch]));

function formatSourceSummary(sourceKind, sourceRef) {
  if (!sourceRef || typeof sourceRef !== 'object') return sourceKind || 'unknown';
  const parts = [sourceKind || sourceRef.kind || 'source'];
  if (sourceRef.package_name || sourceRef.packageName) {
    parts.push(sourceRef.package_name || sourceRef.packageName);
  }
  if (sourceRef.url || sourceRef.repositoryUrl || sourceRef.tarballUrl) {
    parts.push(sourceRef.url || sourceRef.repositoryUrl || sourceRef.tarballUrl);
  }
  if (sourceRef.digest) parts.push(sourceRef.digest);
  else if (sourceRef.commit) parts.push(`commit:${sourceRef.commit}`);
  return parts.join(' · ');
}

function renderInspectModal(modal, say) {
  const plugin = modal.plugin || {};
  const compat = plugin.compatibility || { compatible: false, status: 'unknown', reasons: [], summary: '' };
  const approvals = modal.required_approvals && typeof modal.required_approvals === 'object'
    ? modal.required_approvals
    : {};
  const tools = Array.isArray(plugin.capabilities) ? plugin.capabilities : [];
  const credRefs = Array.isArray(plugin.credential_refs) ? plugin.credential_refs : [];
  const deps = plugin.dependencies && typeof plugin.dependencies === 'object'
    ? Object.entries(plugin.dependencies)
    : [];

  const compatTone = compat.compatible ? 'ok' : 'bad';
  const compatLabel = compat.compatible
    ? say('兼容当前宿主', 'Compatible with host')
    : say('与当前宿主不兼容', 'Incompatible with host');

  const reasonsHtml = compat.reasons?.length
    ? `<ul class="plg-reason-list" data-inspect-compat-reasons>
        ${compat.reasons.map(r => `<li><code>${esc(r.field)}</code>: ${esc(r.message)}</li>`).join('')}
      </ul>`
    : (compat.summary ? `<p class="plg-muted">${esc(compat.summary)}</p>` : '');

  const toolsHtml = tools.length
    ? `<ul class="plg-chip-list" data-inspect-tools>
        ${tools.map(t => `<li class="plg-chip">
          <code>${esc(t.raw_name)}</code>
          <span class="plg-chip-sub">${esc(t.kind)}${t.mutating ? ` · ${esc(say('可变副作用', 'mutating'))}` : ''}</span>
          ${t.description ? `<small>${esc(t.description)}</small>` : ''}
        </li>`).join('')}
      </ul>`
    : `<p class="plg-muted">${esc(say('未声明工具或资源', 'No declared capabilities'))}</p>`;

  const credsHtml = credRefs.length
    ? `<ul class="plg-chip-list" data-inspect-cred-refs>
        ${credRefs.map(c => `<li class="plg-chip">
          <code>${esc(c.ref_id)}</code>
          <span class="plg-chip-sub">${esc(c.provider)} · ${esc(c.auth_mode)}${c.scopes?.length ? ` (${esc(c.scopes.join(', '))})` : ''}</span>
        </li>`).join('')}
      </ul>`
    : `<p class="plg-muted">${esc(say('无需外部凭证引用', 'No external credential_ref required'))}</p>`;

  const depsHtml = deps.length
    ? `<div class="plg-kv-tags">${deps.map(([k, v]) => `<span class="plg-tag"><code>${esc(k)}@${esc(v)}</code></span>`).join('')}</div>`
    : `<span class="plg-muted">${esc(say('无额外包依赖', 'None'))}</span>`;

  return `<div class="plg-modal-card" role="dialog" aria-modal="true" data-plugin-modal="inspect" data-plugin-id="${esc(plugin.plugin_id)}" aria-label="${esc(say('插件详情预检', 'Inspect Plugin'))}">
    <header class="plg-modal-head">
      <div>
        <h4>${esc(plugin.name || plugin.plugin_id)} <small>v${esc(plugin.version)}</small></h4>
        <span class="plg-mono">${esc(plugin.plugin_id)} · ${esc(plugin.runtime_kind)} · ${esc(plugin.publisher)}</span>
      </div>
      <button type="button" class="plg-btn ghost" data-plugin-act="close-modal">${esc(say('关闭', 'Close'))}</button>
    </header>
    <div class="plg-modal-body">
      <p class="plg-note">${esc(say('只读元数据预检：不会导入第三方代码或启动任何子进程。', 'Read-only metadata inspection: never imports plugin code or spawns processes.'))}</p>
      <div class="plg-kv-grid">
        <div><span>${esc(say('来源与摘要', 'Source & Digest'))}</span><code class="plg-wrap">${esc(formatSourceSummary(plugin.source_kind, plugin.source_ref))}</code></div>
        <div><span>${esc(say('宿主兼容性', 'Compatibility'))}</span><span class="plg-badge" data-tone="${compatTone}" data-inspect-compat="${compat.compatible ? 'compatible' : 'incompatible'}">${esc(compatLabel)}</span></div>
        ${compat.engines_dsh ? `<div><span>engines.dsh</span><code>${esc(compat.engines_dsh)}</code></div>` : ''}
        ${compat.platforms?.length ? `<div><span>${esc(say('支持平台', 'Platforms'))}</span><code>${esc(compat.platforms.join(', '))}</code></div>` : ''}
        <div><span>${esc(say('构建脚本要求', 'Build Script'))}</span><code>${esc(plugin.requires_build_script || approvals.build_script ? say('需独立沙盒构建审批', 'Requires OS-sandbox build approval') : say('无构建脚本', 'None'))}</code></div>
        <div><span>${esc(say('请求权限范围', 'Requested Grants'))}</span><code>${esc(plugin.required_grants?.length ? plugin.required_grants.join(', ') : say('无', 'None'))}</code></div>
      </div>
      ${reasonsHtml}
      <section class="plg-modal-sec">
        <h5>${esc(say('声明能力 / 工具', 'Declared Capabilities'))} (${tools.length})</h5>
        ${toolsHtml}
      </section>
      <section class="plg-modal-sec">
        <h5>${esc(say('受控凭证引用 (credential_ref)', 'Brokered Credential Refs'))}</h5>
        ${credsHtml}
      </section>
      <section class="plg-modal-sec">
        <h5>${esc(say('固定依赖项', 'Dependencies'))}</h5>
        ${depsHtml}
      </section>
    </div>
    <footer class="plg-modal-foot">
      <button type="button" class="plg-btn" data-plugin-act="close-modal">${esc(say('返回', 'Back'))}</button>
      ${compat.compatible ? `<button type="button" class="plg-btn primary" data-plugin-act="plan-from-inspect" data-plugin-id="${esc(plugin.plugin_id)}" data-target-version="${esc(plugin.version)}">${esc(say('生成安装计划…', 'Plan & Install…'))}</button>` : ''}
    </footer>
  </div>`;
}

function renderApprovalModal(modal, say) {
  const plan = modal.plan || {};
  const form = modal.form || {
    install_approved: false,
    build_script_approved: false,
    grant_approved: false,
  };
  const op = plan.operation || 'install';
  const isRemove = op === 'remove';
  const isRollback = modal.rollback === true;
  const requiresBuild = plan.requires_build_script === true;
  const grantScopes = (Array.isArray(plan.required_grants) ? plan.required_grants : [])
    .filter(g => g !== 'build.script');

  const opTitle = isRemove
    ? say('确认卸载插件计划', 'Approve Plugin Uninstall Plan')
    : isRollback
      ? say('确认回滚版本计划', 'Approve Plugin Rollback Plan')
      : op === 'update'
        ? say('确认升级插件计划', 'Approve Plugin Update Plan')
        : say('分项审批安装计划', 'Explicit Install Plan Approvals');

  const canConfirm = form.install_approved === true && (!requiresBuild || form.build_script_approved === true);
  const blockerReason = !form.install_approved
    ? say('请先勾选 (a) 包变更确认', 'Check (a) Package operation consent first')
    : (requiresBuild && !form.build_script_approved)
      ? say('此包声明了构建脚本，须单独勾选 (b) OS 沙盒构建脚本审批', 'Package requires lifecycle build script; check (b) OS-sandbox build consent')
      : '';

  return `<div class="plg-modal-card" role="dialog" aria-modal="true" data-plugin-modal="approval" data-operation="${esc(op)}" data-plugin-id="${esc(plan.plugin_id)}" aria-label="${esc(opTitle)}">
    <header class="plg-modal-head">
      <div>
        <h4>${esc(opTitle)}</h4>
        <span class="plg-mono">${esc(plan.plugin_id)}${plan.target_version ? ` → v${esc(plan.target_version)}` : ''} · gen #${esc(plan.expected_generation ?? 0)}</span>
      </div>
      <button type="button" class="plg-btn ghost" data-plugin-act="close-modal">${esc(say('取消', 'Cancel'))}</button>
    </header>
    <div class="plg-modal-body">
      <div class="plg-kv-grid">
        <div><span>Plan ID</span><code class="plg-wrap">${esc(plan.plan_id)}</code></div>
        <div><span>${esc(say('计划摘要', 'Plan Digest'))}</span><code class="plg-wrap">${esc(plan.plan_digest || '')}</code></div>
        ${!isRemove ? `<div><span>${esc(say('锁定来源', 'Pinned Source'))}</span><code class="plg-wrap">${esc(formatSourceSummary(plan.source_kind, plan.source_ref))}</code></div>` : ''}
        <div><span>Idempotency</span><code class="plg-wrap">${esc(plan.idempotency_key)}</code></div>
      </div>

      ${isRemove ? `<p class="plg-note">${esc(say('卸载仅注销此插件拥有的运行时与包目录；用户已创建的业务数据与历史审计回执按契约保留。', 'Uninstall retires owned runtime registrations and package files while preserving user-created domain data and receipts.'))}</p>` : ''}

      <div class="plg-approval-box" data-approval-section="install">
        <label class="plg-check-row">
          <input type="checkbox" data-approval-check="install" ${form.install_approved ? 'checked' : ''}>
          <span>
            <b>(a) ${esc(isRemove ? say('包卸载操作确认', 'Package Removal Consent') : say('包安装 / 升级变更确认', 'Package Install / Update Consent'))}</b>
            <small>${esc(isRemove
              ? say('批准移除已安装包并推进权威代次 (generation)。', 'Approve removing installed package and advancing generation.')
              : say('批准落盘锁定摘要的包文件；安装完成后固定处于 installed_disabled（已停用），绝不自动运行。', 'Stage and commit pinned package files as installed_disabled (stopped); never auto-starts.'))}</small>
          </span>
        </label>
      </div>

      ${!isRemove ? `
      <div class="plg-approval-box ${requiresBuild ? 'warn' : ''}" data-approval-section="build_script" data-requires-build="${String(requiresBuild)}">
        <label class="plg-check-row">
          <input type="checkbox" data-approval-check="build_script" ${form.build_script_approved ? 'checked' : ''}>
          <span>
            <b>(b) ${esc(say('生命周期构建脚本 OS 沙盒执行同意（默认不勾选）', 'Optional Lifecycle Build-Script OS-Sandbox Consent (unchecked by default)'))}</b>
            <small>${esc(requiresBuild
              ? say('此包声明了安装构建脚本，仅在受限 OS 沙盒且零宿主环境凭证下执行；未勾选则拒绝安装。', 'This package requires a lifecycle build script inside restricted OS sandbox with zero ambient secrets; denied unless checked.')
              : say('此包无需执行构建脚本；保持未勾选即可安全安装。', 'No lifecycle build script required for this package; leave unchecked.'))}</small>
          </span>
        </label>
      </div>

      <div class="plg-approval-box" data-approval-section="grant">
        <label class="plg-check-row">
          <input type="checkbox" data-approval-check="grant" ${form.grant_approved ? 'checked' : ''}>
          <span>
            <b>(c) ${esc(say('作用域能力与凭证授权预同意（安装绝不自动授予权限）', 'Scoped Capability / Credential Grant Consent (never auto-granted on install)'))}</b>
            <small>${esc(say('即使勾选预同意，包安装仍提交为 installed_disabled；实际能力与凭证须通过独立「授权」与「启用」流程生效。', 'Package install commits strictly as installed_disabled; active runtime grants are never auto-issued on install and require explicit Grant + Enable.'))}</small>
          </span>
        </label>
        ${grantScopes.length ? `<div class="plg-kv-tags" data-approval-requested-scopes>${grantScopes.map(s => `<span class="plg-tag"><code>${esc(s)}</code></span>`).join('')}</div>` : ''}
      </div>` : ''}

      ${blockerReason ? `<p class="plg-blocker" data-approval-blocker>${esc(blockerReason)}</p>` : ''}
      ${modal.error ? `<p class="plg-err" role="alert" data-modal-error>${esc(modal.error)}</p>` : ''}
    </div>
    <footer class="plg-modal-foot">
      <button type="button" class="plg-btn" data-plugin-act="close-modal">${esc(say('取消', 'Cancel'))}</button>
      <button type="button" class="plg-btn primary" data-plugin-act="confirm-apply" ${(!canConfirm || modal.submitting) ? 'disabled' : ''}>
        ${esc(modal.submitting
          ? say('执行中…', 'Applying…')
          : isRemove
            ? say('确认卸载', 'Confirm Uninstall')
            : isRollback
              ? say('确认回滚', 'Confirm Rollback')
              : say('执行计划', 'Apply Plan'))}
      </button>
    </footer>
  </div>`;
}

function renderConfigureModal(modal, say) {
  const plugin = modal.plugin || {};
  const cleanConfig = redactPluginSecrets(modal.draftConfig || plugin.config || {});
  const schemaProps = plugin.config_schema?.properties && typeof plugin.config_schema.properties === 'object'
    ? Object.entries(plugin.config_schema.properties).filter(([k]) => !SECRET_FIELD_NAMES.has(k.toLowerCase()))
    : [];
  const allCredRefs = modal.availableCredentialRefs || [];
  const declaredRefs = Array.isArray(plugin.credential_refs) ? plugin.credential_refs : [];
  const mergedRefsMap = new Map();
  for (const r of [...declaredRefs, ...allCredRefs]) {
    if (r?.ref_id) mergedRefsMap.set(r.ref_id, r);
  }
  const credOptions = [...mergedRefsMap.values()];
  const selectedRef = modal.selectedCredentialRef ?? plugin.selected_credential_ref ?? '';

  const schemaFieldsHtml = schemaProps.map(([key, spec]) => {
    const val = cleanConfig[key] ?? spec?.default ?? '';
    const fieldType = spec?.type === 'boolean' ? 'checkbox' : spec?.type === 'number' || spec?.type === 'integer' ? 'number' : 'text';
    if (fieldType === 'checkbox') {
      return `<label class="plg-field-check">
        <input type="checkbox" data-config-field="${esc(key)}" data-config-type="boolean" ${val === true ? 'checked' : ''}>
        <span><code>${esc(key)}</code> ${spec?.description ? `<small>${esc( sanitizeDisplayText(String(spec.description)) )}</small>` : ''}</span>
      </label>`;
    }
    return `<label class="plg-field">
      <span><code>${esc(key)}</code> ${spec?.description ? `<small>${esc( sanitizeDisplayText(String(spec.description)) )}</small>` : ''}</span>
      <input type="${fieldType}" data-config-field="${esc(key)}" data-config-type="${fieldType}" value="${esc(val)}">
    </label>`;
  }).join('');

  const extraConfig = {};
  const schemaKeySet = new Set(schemaProps.map(([k]) => k));
  for (const [k, v] of Object.entries(cleanConfig)) {
    if (!schemaKeySet.has(k) && !SECRET_FIELD_NAMES.has(k.toLowerCase())) extraConfig[k] = v;
  }
  const jsonText = modal.rawJsonDraft !== undefined
    ? modal.rawJsonDraft
    : JSON.stringify(schemaProps.length ? extraConfig : cleanConfig, null, 2);

  return `<div class="plg-modal-card" role="dialog" aria-modal="true" data-plugin-modal="configure" data-plugin-id="${esc(plugin.plugin_id)}" aria-label="${esc(say('插件非机密配置与凭证绑定', 'Plugin Configuration & Credential Binding'))}">
    <header class="plg-modal-head">
      <div>
        <h4>${esc(say('配置插件', 'Configure'))} · ${esc(plugin.name)}</h4>
        <span class="plg-mono">${esc(plugin.plugin_id)} · gen #${esc(plugin.generation)}</span>
      </div>
      <button type="button" class="plg-btn ghost" data-plugin-act="close-modal">${esc(say('关闭', 'Close'))}</button>
    </header>
    <div class="plg-modal-body">
      <p class="plg-note" data-zero-secret-notice>${esc(say('安全边界：此面板仅允许编辑非机密参数与选择宿主托管的 credential_ref 句柄；严禁输入或回显任何明文密钥 / Token。', 'Security boundary: edit non-secret settings and select a host-brokered credential_ref handle only. Raw secrets or tokens are strictly rejected and never displayed.'))}</p>

      <label class="plg-field">
        <span>${esc(say('绑定凭证句柄 (credential_ref)', 'Bound Credential Handle (credential_ref)'))}</span>
        <select data-config-credential-ref>
          <option value="">${esc(say('— 不绑定凭证引用 —', '— None —'))}</option>
          ${credOptions.map(ref => `<option value="${esc(ref.ref_id)}" ${selectedRef === ref.ref_id ? 'selected' : ''}>${esc(ref.ref_id)} (${esc(ref.provider)} · ${esc(ref.auth_mode)})</option>`).join('')}
        </select>
      </label>

      ${schemaFieldsHtml}

      <label class="plg-field">
        <span>${esc(say('非机密配置 JSON', 'Non-Secret Settings JSON'))}</span>
        <textarea rows="4" data-config-json spellcheck="false">${esc(jsonText)}</textarea>
      </label>

      ${modal.error ? `<p class="plg-err" role="alert" data-modal-error>${esc(modal.error)}</p>` : ''}
    </div>
    <footer class="plg-modal-foot">
      <button type="button" class="plg-btn" data-plugin-act="close-modal">${esc(say('取消', 'Cancel'))}</button>
      <button type="button" class="plg-btn primary" data-plugin-act="confirm-configure" data-plugin-id="${esc(plugin.plugin_id)}" ${modal.submitting ? 'disabled' : ''}>
        ${esc(modal.submitting ? say('保存中…', 'Saving…') : say('保存并回读', 'Save & Verify'))}
      </button>
    </footer>
  </div>`;
}

function renderGrantModal(modal, say) {
  const plugin = modal.plugin || {};
  const selectedScopes = new Set(modal.selectedScopes || []);
  const candidateScopes = [...new Set([
    ...(Array.isArray(plugin.required_grants) ? plugin.required_grants : []),
    ...(Array.isArray(plugin.granted_scopes) ? plugin.granted_scopes : []),
    'tool.invoke',
    'resource.read',
    'credential.use',
  ])].filter(s => SUPPORTED_GRANT_SCOPES.includes(s) && s !== 'build.script');

  const allCredRefs = modal.availableCredentialRefs || [];
  const declaredRefs = Array.isArray(plugin.credential_refs) ? plugin.credential_refs : [];
  const mergedRefsMap = new Map();
  for (const r of [...declaredRefs, ...allCredRefs]) {
    if (r?.ref_id) mergedRefsMap.set(r.ref_id, r);
  }
  const credOptions = [...mergedRefsMap.values()];
  const selectedRef = modal.selectedCredentialRef ?? plugin.selected_credential_ref ?? '';

  return `<div class="plg-modal-card" role="dialog" aria-modal="true" data-plugin-modal="grant" data-plugin-id="${esc(plugin.plugin_id)}" aria-label="${esc(say('作用域权限授予与撤权', 'Scoped Capability Grant & Revoke'))}">
    <header class="plg-modal-head">
      <div>
        <h4>${esc(say('管理授权范围', 'Manage Scoped Grants'))} · ${esc(plugin.name)}</h4>
        <span class="plg-mono">${esc(plugin.plugin_id)} · gen #${esc(plugin.generation)}</span>
      </div>
      <button type="button" class="plg-btn ghost" data-plugin-act="close-modal">${esc(say('关闭', 'Close'))}</button>
    </header>
    <div class="plg-modal-body">
      <p class="plg-note">${esc(say('授权与当前宿主身份 (principal/profile/account) 及安装代次强绑定；撤权会在传输层前立即阻断后续调用。', 'Grants bind strictly to current HostIdentity and installation generation; revocation fences new calls before transport.'))}</p>
      <div class="plg-scope-grid" data-grant-scope-list>
        ${candidateScopes.map(scope => `<label class="plg-check-row compact">
          <input type="checkbox" data-grant-scope="${esc(scope)}" ${selectedScopes.has(scope) ? 'checked' : ''}>
          <span><code>${esc(scope)}</code>${plugin.required_grants?.includes(scope) ? ` <small>(${esc(say('声明所需', 'requested'))})</small>` : ''}</span>
        </label>`).join('')}
      </div>

      ${credOptions.length ? `<label class="plg-field">
        <span>${esc(say('关联受控凭证句柄 (credential_ref)', 'Scoped Credential Ref'))}</span>
        <select data-grant-credential-ref>
          <option value="">${esc(say('— 无 —', '— None —'))}</option>
          ${credOptions.map(ref => `<option value="${esc(ref.ref_id)}" ${selectedRef === ref.ref_id ? 'selected' : ''}>${esc(ref.ref_id)} (${esc(ref.provider)})</option>`).join('')}
        </select>
      </label>` : ''}

      ${modal.error ? `<p class="plg-err" role="alert" data-modal-error>${esc(modal.error)}</p>` : ''}
    </div>
    <footer class="plg-modal-foot">
      <button type="button" class="plg-btn" data-plugin-act="close-modal">${esc(say('取消', 'Cancel'))}</button>
      ${plugin.active_grant ? `<button type="button" class="plg-btn danger" data-plugin-act="confirm-revoke" data-plugin-id="${esc(plugin.plugin_id)}" ${modal.submitting ? 'disabled' : ''}>${esc(say('撤权 (Revoke)', 'Revoke Grants'))}</button>` : ''}
      <button type="button" class="plg-btn primary" data-plugin-act="confirm-grant" data-plugin-id="${esc(plugin.plugin_id)}" ${(modal.submitting || selectedScopes.size === 0) ? 'disabled' : ''}>
        ${esc(modal.submitting ? say('提交中…', 'Submitting…') : say('授予所选权限', 'Grant Selected Scopes'))}
      </button>
    </footer>
  </div>`;
}

function renderRunToolModal(modal, say) {
  const plugin = modal.plugin || {};
  const tools = (Array.isArray(plugin.capabilities) ? plugin.capabilities : []).filter(c => c.kind === 'tool' || !c.kind);
  const selectedTool = modal.selectedTool || tools[0]?.raw_name || '';
  const argsText = modal.argsText !== undefined ? modal.argsText : '{}';
  const running = Boolean(modal.runningRequestId);

  let resultHtml = '';
  if (modal.lastInvokeResult) {
    const safeResult = JSON.stringify(redactPluginSecrets(modal.lastInvokeResult), null, 2);
    resultHtml = `<div class="plg-invoke-output" data-invoke-result>
      <b>${esc(say('真实执行回执', 'Observed Tool Result'))}</b>
      <pre>${esc(safeResult)}</pre>
    </div>`;
  }

  return `<div class="plg-modal-card" role="dialog" aria-modal="true" data-plugin-modal="run-tool" data-plugin-id="${esc(plugin.plugin_id)}" aria-label="${esc(say('真实工具调用验证', 'Run Plugin Tool Test'))}">
    <header class="plg-modal-head">
      <div>
        <h4>${esc(say('运行工具测试', 'Run Tool Test'))} · ${esc(plugin.name)}</h4>
        <span class="plg-mono">${esc(plugin.plugin_id)} · ${esc(plugin.badge?.state || 'UNKNOWN')}</span>
      </div>
      <button type="button" class="plg-btn ghost" data-plugin-act="close-modal">${esc(say('关闭', 'Close'))}</button>
    </header>
    <div class="plg-modal-body">
      <label class="plg-field">
        <span>${esc(say('选择已注册工具 (raw_name)', 'Select Tool (raw_name)'))}</span>
        <select data-invoke-tool-name>
          ${tools.map(t => `<option value="${esc(t.raw_name)}" ${selectedTool === t.raw_name ? 'selected' : ''}>${esc(t.raw_name)}${t.display_alias ? ` (${esc(t.display_alias)})` : ''}</option>`).join('')}
        </select>
      </label>
      <label class="plg-field">
        <span>${esc(say('调用参数 JSON（宿主自动注入身份，禁止传入越权绑定字段或密钥）', 'Arguments JSON (host binds authority; model/secret fields stripped/denied)'))}</span>
        <textarea rows="4" data-invoke-args spellcheck="false">${esc(argsText)}</textarea>
      </label>
      ${modal.error ? `<p class="plg-err" role="alert" data-modal-error>${esc(modal.error)}</p>` : ''}
      ${resultHtml}
    </div>
    <footer class="plg-modal-foot">
      <button type="button" class="plg-btn" data-plugin-act="close-modal">${esc(say('关闭', 'Close'))}</button>
      ${running ? `<button type="button" class="plg-btn danger" data-plugin-act="cancel-invoke" data-plugin-id="${esc(plugin.plugin_id)}" data-request-id="${esc(modal.runningRequestId)}">${esc(say('取消调用', 'Cancel Invocation'))}</button>` : ''}
      <button type="button" class="plg-btn primary" data-plugin-act="confirm-invoke" data-plugin-id="${esc(plugin.plugin_id)}" ${(running || !selectedTool) ? 'disabled' : ''}>
        ${esc(running ? say('调用执行中…', 'Running…') : say('发起真实调用', 'Invoke Tool'))}
      </button>
    </footer>
  </div>`;
}

export function renderPluginModalHTML(modal, say) {
  if (!modal || !modal.kind) return '';
  let card = '';
  if (modal.kind === 'inspect') card = renderInspectModal(modal, say);
  else if (modal.kind === 'approval') card = renderApprovalModal(modal, say);
  else if (modal.kind === 'configure') card = renderConfigureModal(modal, say);
  else if (modal.kind === 'grant') card = renderGrantModal(modal, say);
  else if (modal.kind === 'run-tool') card = renderRunToolModal(modal, say);
  if (!card) return '';
  return `<div class="plg-modal-backdrop" data-plugin-modal-backdrop>${card}</div>`;
}

export function renderMcpConnectionForm(item, say, callbackUrl) {
  const custom = !item;
  const mode = item?.auth_mode || 'public_unauthenticated';
  const oauth = mode === 'oauth';
  const apiKey = mode === 'api_key';
  return `<form class="plg-modal-card cap-mcp-inline-form" data-cap-mcp-form role="group" aria-labelledby="cap-mcp-title" autocomplete="off">
    <h3 id="cap-mcp-title">${esc(item?.name || say('添加 MCP 服务器', 'Add MCP server'))}</h3>
    ${custom ? `<label class="plg-field">${esc(say('名称', 'Name'))}<input name="name" maxlength="120" required></label>
      <label class="plg-field">${esc(say('传输方式', 'Transport'))}
        <select name="transport" data-cap-mcp-transport>
          <option value="streamable_http">Streamable HTTP</option>
          <option value="stdio">stdio</option>
        </select>
      </label>
      <div data-cap-mcp-url><label class="plg-field">${esc(say('服务器地址', 'Server URL'))}<input name="url" type="url" required></label></div>
      <div data-cap-mcp-command hidden><label class="plg-field">${esc(say('命令（JSON 参数数组）', 'Command (JSON argument array)'))}
        <textarea name="command" disabled rows="2" placeholder='["/path/to/server","--stdio"]'></textarea>
      </label></div>
      <div data-cap-mcp-auth><label class="plg-field">${esc(say('授权方式', 'Authorization'))}
        <select name="auth_mode" data-cap-mcp-auth-mode>
          <option value="public_unauthenticated">${esc(say('无需授权', 'Anonymous'))}</option>
          <option value="api_key">API key (Bearer)</option>
          <option value="oauth">OAuth + PKCE</option>
        </select>
      </label></div>` : ''}
    <fieldset data-cap-mcp-key ${apiKey ? '' : 'disabled hidden'}>
      <label class="plg-field">API key (Bearer)
        <input name="api_key" type="password" autocomplete="off" spellcheck="false" maxlength="8192" required>
      </label>
    </fieldset>
    <fieldset data-cap-mcp-oauth ${oauth ? '' : 'disabled hidden'}>
      <p>${esc(say('使用预先注册的公开 OAuth 客户端。回调地址如下。', 'Use a pre-registered public OAuth client with this callback URL.'))}
        <code>${esc(callbackUrl)}</code>
      </p>
      <label class="plg-field">${esc(say('客户端 ID', 'Client ID'))}<input name="client_id" maxlength="512" required></label>
      <label class="plg-field">${esc(say('授权端点', 'Authorization endpoint'))}<input name="authorization_endpoint" type="url" required></label>
      <label class="plg-field">${esc(say('令牌端点', 'Token endpoint'))}<input name="token_endpoint" type="url" required></label>
      <label class="plg-field">${esc(say('权限范围（以空格分隔）', 'Scopes (space-separated)'))}<input name="scopes" maxlength="2048"></label>
    </fieldset>
    <label class="cap-mcp-trust"><input type="checkbox" name="approved" required>
      <span>${esc(say('我信任此服务器，并允许 Mimi 使用其发现的工具。stdio 将在本机运行命令。',
        'I trust this server and allow Mimi to use its discovered tools. Stdio runs the command on this host.'))}</span>
    </label>
    <div class="cap-card-actions cap-mcp-actions">
      <button type="button" data-cap-mcp-cancel>${esc(say('取消', 'Cancel'))}</button>
      <button type="submit" class="primary">${esc(say('连接', 'Connect'))}</button>
    </div>
  </form>`;
}
