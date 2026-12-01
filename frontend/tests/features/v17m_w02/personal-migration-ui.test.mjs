import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import personalMigrationFeature, {
  MIGRATION_CONTRACT_VERSION,
  MIGRATION_STATUSES,
  containsMigrationSecret,
  mountPersonalMigrationView,
  validateSafeCredentialRef,
} from '../../../web/features/personal_migration/index.js';
import { createTestDom } from '../v17p_w09/harness.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, '../../..');
const MIGRATION_WEB_DIR = path.join(FRONTEND_DIR, 'web/features/personal_migration');
const MIGRATION_CSS_PATH = path.join(MIGRATION_WEB_DIR, 'migration.css');

const flush = async () => {
  for (let i = 0; i < 6; i += 1) {
    await new Promise(resolve => setImmediate(resolve));
  }
};

function createStatefulMigrationBackend() {
  const requestsLog = [];
  const preExistingIds = ['mcp.preexisting.github'];
  const createdIds = new Set();
  const appliedIdempotency = new Map();

  const sampleItems = [
    {
      item_id: 'item:claude:user:mcp_server:notion:0001',
      source_client: 'claude',
      source_host: 'local-host',
      kind: 'mcp_server',
      name: 'notion',
      version: '1.2.0',
      scope: 'user',
      account: 'alice@example.com',
      provider: 'notion',
      capabilities: ['mcp:notion'],
      auth_requirement: 'reauth_required',
      credential_ref: null,
      migration_method: 'w01_plugin_gateway_mcp',
      status: 'importable',
      blocker: null,
      rollback: 'gateway.remove(mig.claude.user.mcp-notion)',
      history_mode: 'none',
      target_plugin_id: 'mig.claude.user.mcp-notion',
      sanitized_config: { runtime_kind: 'mcp', transport: 'streamable_http', url: 'https://mcp.notion.example/mcp' },
      redacted_secret_keys: ['headers.Authorization'],
      config_fingerprint: 'sha256:' + 'a'.repeat(64),
    },
    {
      item_id: 'item:codex:user:skill:paper-helper:0002',
      source_client: 'codex',
      source_host: 'local-host',
      kind: 'skill',
      name: 'paper-helper',
      version: '1.0.0',
      scope: 'project',
      account: 'alice@example.com',
      provider: 'codex',
      capabilities: ['skill:paper-helper'],
      auth_requirement: 'none',
      credential_ref: null,
      migration_method: 'declarative_skill_bundle',
      status: 'importable',
      blocker: null,
      rollback: 'gateway.remove(mig.codex.project.skill-paper-helper)',
      history_mode: 'none',
      target_plugin_id: 'mig.codex.project.skill-paper-helper',
      sanitized_config: {
        migration_kind: 'skill',
        has_companion_scripts: true,
        script_execution_policy: 'never_auto_execute',
      },
      redacted_secret_keys: [],
      config_fingerprint: 'sha256:' + 'b'.repeat(64),
    },
    {
      item_id: 'item:codex:user:agent_history:sess-1:0003',
      source_client: 'codex',
      source_host: 'local-host',
      kind: 'agent_history',
      name: 'OAR Refactor Session',
      version: '1.0.0',
      scope: 'user',
      account: 'alice@example.com',
      provider: 'codex',
      capabilities: ['session.resume'],
      auth_requirement: 'none',
      credential_ref: null,
      migration_method: 'native_session_ref',
      status: 'importable',
      blocker: null,
      rollback: 'gateway.remove(mig.codex.user.hist-sess-1)',
      history_mode: 'resumable_native',
      target_plugin_id: 'mig.codex.user.hist-sess-1',
      sanitized_config: { history_mode: 'resumable_native', resumable: true },
      redacted_secret_keys: [],
      config_fingerprint: 'sha256:' + 'c'.repeat(64),
    },
    {
      item_id: 'item:cursor:user:agent_history:chat-9:0004',
      source_client: 'cursor',
      source_host: 'local-host',
      kind: 'agent_history',
      name: 'Cursor Chat Export',
      version: '1.0.0',
      scope: 'user',
      account: 'alice@example.com',
      provider: 'cursor',
      capabilities: ['artifact.read'],
      auth_requirement: 'none',
      credential_ref: null,
      migration_method: 'readonly_artifact_import',
      status: 'importable',
      blocker: null,
      rollback: 'gateway.remove(mig.cursor.user.hist-chat-9)',
      history_mode: 'readonly_artifact_summary',
      target_plugin_id: 'mig.cursor.user.hist-chat-9',
      sanitized_config: { history_mode: 'readonly_artifact_summary', resumable: false },
      redacted_secret_keys: [],
      config_fingerprint: 'sha256:' + 'd'.repeat(64),
    },
    {
      item_id: 'item:claude:user:routine:daily-brief:0005',
      source_client: 'claude',
      source_host: 'local-host',
      kind: 'routine',
      name: 'Daily Brief',
      version: '1.0.0',
      scope: 'user',
      account: 'alice@example.com',
      provider: 'claude',
      capabilities: ['routine.handoff'],
      auth_requirement: 'none',
      credential_ref: null,
      migration_method: 'single_owner_routine_handoff',
      status: 'importable',
      blocker: null,
      rollback: 'disable_and_remove_staged_routine',
      history_mode: 'none',
      target_plugin_id: 'mig.claude.user.routine-daily-brief',
      sanitized_config: { schedule: '0 8 * * *', timezone: 'Asia/Hong_Kong' },
      redacted_secret_keys: [],
      config_fingerprint: 'sha256:' + 'e'.repeat(64),
    },
    {
      item_id: 'item:cursor:user:mcp_server:github:0006',
      source_client: 'cursor',
      source_host: 'local-host',
      kind: 'mcp_server',
      name: 'github',
      version: '1.0.0',
      scope: 'user',
      account: 'alice-work@example.com',
      provider: 'github',
      capabilities: ['mcp:github'],
      auth_requirement: 'reauth_required',
      credential_ref: null,
      migration_method: 'w01_plugin_gateway_mcp',
      status: 'importable',
      blocker: null,
      rollback: 'gateway.remove(mig.cursor.user.mcp-github)',
      history_mode: 'none',
      target_plugin_id: 'mig.cursor.user.mcp-github',
      sanitized_config: { runtime_kind: 'mcp', transport: 'stdio', command: ['npx', 'server-github'] },
      redacted_secret_keys: ['env.GITHUB_TOKEN'],
      config_fingerprint: 'sha256:' + 'f'.repeat(64),
    },
    {
      item_id: 'item:cursor:user:proprietary:cursorTab:0007',
      source_client: 'cursor',
      source_host: 'local-host',
      kind: 'proprietary_capability',
      name: 'cursorTab',
      version: '0.0.0',
      scope: 'user',
      account: 'alice@example.com',
      provider: 'cursor',
      capabilities: ['proprietary:cursorTab'],
      auth_requirement: 'none',
      credential_ref: null,
      migration_method: 'unsupported_proprietary',
      status: 'unmigratable',
      blocker: 'Proprietary editor completion protocol locked to Cursor IDE',
      rollback: 'none_source_untouched',
      history_mode: 'none',
      target_plugin_id: null,
      sanitized_config: {},
      redacted_secret_keys: [],
      config_fingerprint: 'sha256:' + '9'.repeat(64),
    },
  ];

  const coverage = {
    total_discovered: 7,
    coverage_denominator: 7,
    migratable_count: 6,
    unmigratable_count: 1,
    reauth_required_count: 2,
    resumable_native_histories: 1,
    readonly_artifact_histories: 1,
    verified_count: 0,
    migratable_ratio: 6 / 7,
    status_counts: { importable: 6, unmigratable: 1 },
    unmigratable_gaps: [
      {
        item_id: 'item:cursor:user:proprietary:cursorTab:0007',
        source_client: 'cursor',
        kind: 'proprietary_capability',
        name: 'cursorTab',
        scope: 'user',
        provider: 'cursor',
        blocker: 'Proprietary editor completion protocol locked to Cursor IDE',
      },
    ],
  };

  async function http(urlPath, opts = {}) {
    requestsLog.push({ path: urlPath, method: opts.method || 'GET', body: opts.body || null });

    if (urlPath === '/api/features/migration/scan') {
      return {
        contract_version: MIGRATION_CONTRACT_VERSION,
        scan_id: 'scan-w02-001',
        scanned_at: '2026-11-27T04:20:00Z',
        host_label: 'local-host',
        allowed_roots: opts.body?.allowed_roots || ['/tmp/workspace'],
        items: sampleItems,
        blocked_paths: [
          {
            locator: 'evil_symlink.json',
            reason: 'Symlink target escapes allowed scan roots',
            code: 'E_SYMLINK_ESCAPE',
          },
        ],
        coverage,
        scan_digest: 'sha256:' + '1'.repeat(64),
      };
    }

    if (urlPath === '/api/features/migration/plan') {
      const selected = opts.body?.selected_ids || [];
      const resolutions = opts.body?.resolutions || {};
      const ghItemId = 'item:cursor:user:mcp_server:github:0006';
      const ghResolution = resolutions[ghItemId];

      const conflicts = [];
      const operations = selected.map(id => {
        const it = sampleItems.find(x => x.item_id === id);
        if (id === ghItemId && !ghResolution) {
          conflicts.push({
            conflict_id: 'conflict-gh-01',
            conflict_kind: 'existing_connection_conflict',
            item_id: id,
            conflicting_with: 'gateway:mcp.preexisting.github',
            target_plugin_id: it.target_plugin_id,
            scope: 'user',
            account: it.account,
            message: 'Pre-existing connection mcp.preexisting.github already serves github in scope user.',
          });
          return {
            op_id: `op-${id}`,
            item_id: id,
            action: 'conflict_blocked',
            target_plugin_id: it.target_plugin_id,
            identity_key: 'alice:personal',
            account: it.account,
            scope: it.scope,
            config_fingerprint: it.config_fingerprint,
            dedup_tuple_key: `alice:personal|${it.account}|${it.scope}|${it.config_fingerprint}`,
            source_client: it.source_client,
            kind: it.kind,
            name: it.name,
            version: it.version,
            provider: it.provider,
            auth_requirement: it.auth_requirement,
            credential_ref: it.credential_ref,
            migration_method: it.migration_method,
            history_mode: it.history_mode,
            reason: 'Conflicts with pre-existing connection mcp.preexisting.github',
          };
        }
        const action = (id === ghItemId && ghResolution === 'keep_existing') ? 'noop_existing' : 'create';
        return {
          op_id: `op-${id}`,
          item_id: id,
          action,
          target_plugin_id: action === 'noop_existing' ? 'mcp.preexisting.github' : it.target_plugin_id,
          identity_key: 'alice:personal',
          account: it.account,
          scope: it.scope,
          config_fingerprint: it.config_fingerprint,
          dedup_tuple_key: `alice:personal|${it.account}|${it.scope}|${it.config_fingerprint}`,
          source_client: it.source_client,
          kind: it.kind,
          name: it.name,
          version: it.version,
          provider: it.provider,
          auth_requirement: it.auth_requirement,
          credential_ref: it.credential_ref,
          migration_method: it.migration_method,
          history_mode: it.history_mode,
          reason: action === 'noop_existing' ? 'Preserving pre-existing connection' : 'Ready to stage via W01',
        };
      });

      return {
        contract_version: MIGRATION_CONTRACT_VERSION,
        plan_id: 'plan-w02-001',
        plan_digest: 'sha256:' + '2'.repeat(64),
        idempotency_key: opts.body?.idempotency_key || 'idem-plan-001',
        selected_ids: selected,
        operations,
        diff_summary: {
          selected_count: selected.length,
          create_count: operations.filter(o => o.action === 'create').length,
          noop_existing_count: operations.filter(o => o.action === 'noop_existing').length,
          deduplicate_count: 0,
          conflict_count: conflicts.length,
        },
        conflicts,
        reauth_groups: [
          {
            group_key: 'reauth:notion:alice@example.com:user',
            provider: 'notion',
            account: 'alice@example.com',
            scope: 'user',
            item_ids: ['item:claude:user:mcp_server:notion:0001'],
            item_names: ['claude:notion'],
            redacted_secret_keys: ['headers.Authorization'],
          },
        ],
        routine_handoffs: [
          {
            routine_id: 'routine:claude:user:daily-brief',
            item_id: 'item:claude:user:routine:daily-brief:0005',
            source_client: 'claude',
            name: 'Daily Brief',
            scope: 'user',
            account: 'alice@example.com',
            schedule: '0 8 * * *',
            timezone: 'Asia/Hong_Kong',
            trigger: { kind: 'cron', expression: '0 8 * * *' },
            deadline: '2027-12-31T00:00:00Z',
            last_receipt: { run_id: 'r-1', status: 'succeeded', receipt_ref: 'rcpt:daily:1' },
            source_scheduler_active: true,
            target_scheduler_enabled: false,
            active_owner: 'source',
            handoff_state: 'staged_source_active',
            blocker: 'Source scheduler (claude) remains sole active owner until explicitly paused and handed over',
          },
        ],
        coverage,
        can_apply: conflicts.length === 0,
      };
    }

    if (urlPath === '/api/features/migration/apply') {
      const idem = opts.body?.idempotency_key || 'default';
      if (appliedIdempotency.has(idem)) {
        return { ...appliedIdempotency.get(idem), idempotent_replay: true };
      }
      const plan = opts.body?.plan;
      const credRefs = opts.body?.credential_refs || {};
      const appliedItems = (plan?.operations || []).map(op => {
        if (op.action === 'create') createdIds.add(op.target_plugin_id);
        const boundRef = credRefs[op.item_id] || null;
        return {
          item_id: op.item_id,
          target_plugin_id: op.target_plugin_id,
          action_taken: op.action === 'noop_existing' ? 'reused_existing' : 'created',
          status: 'configured',
          auth_requirement: boundRef ? 'credential_ref' : op.auth_requirement,
          credential_ref: boundRef,
          generation: 1,
          pre_existing: op.action === 'noop_existing',
        };
      });
      const receipt = {
        contract_version: MIGRATION_CONTRACT_VERSION,
        migration_id: 'mig-w02-001',
        plan_id: plan?.plan_id || 'plan-w02-001',
        plan_digest: plan?.plan_digest || '',
        idempotency_key: idem,
        idempotent_replay: false,
        ok: true,
        applied_items: appliedItems,
        created_plugin_ids: [...createdIds],
        pre_existing_plugin_ids: [...preExistingIds],
        reauth_groups: credRefs['item:claude:user:mcp_server:notion:0001'] ? [] : (plan?.reauth_groups || []),
        routine_handoffs: plan?.routine_handoffs || [],
        destination_routing: {
          chat_history: { created_session_ids: ['mig-chat-chatgpt-01'], deduplicated: 0 },
          library: {
            created_attachment_ids: ['lib-att-spec-01'],
            dsh_preview_refs: ['mimi-resource://file/lib-att-spec-01/spec.pdf'],
            deduplicated: 0,
          },
          memory_management: {
            created_memory_keys: ['mig:codex:layer_c_derived_knowledge:01'],
            deduplicated: 0,
            layer_counts: {
              layer_a_source: 0,
              layer_b_reading_record: 0,
              layer_c_derived_knowledge: 1,
              layer_d_published_skill: 0,
            },
          },
          capability_center: { created_plugin_ids: [...createdIds], reused_or_dedup: 0 },
        },
        coverage,
        rolled_back: false,
      };
      appliedIdempotency.set(idem, receipt);
      return receipt;
    }

    if (urlPath === '/api/features/migration/parse-import') {
      return {
        contract_version: MIGRATION_CONTRACT_VERSION,
        scan_id: 'scan-parsed-001',
        scanned_at: '2026-12-01T00:00:00Z',
        host_label: 'local-host',
        allowed_roots: [],
        items: sampleItems,
        blocked_paths: [],
        coverage,
      };
    }

    if (urlPath === '/api/features/migration/sync') {
      return {
        ok: true,
        changed: true,
        scan_report: {
          contract_version: MIGRATION_CONTRACT_VERSION,
          scan_id: 'scan-sync-001',
          scanned_at: '2026-12-01T00:00:00Z',
          host_label: 'local-host',
          allowed_roots: ['/tmp/allowed-workspace'],
          items: sampleItems,
          blocked_paths: [],
          coverage,
        },
      };
    }

    if (urlPath.startsWith('/api/features/migration/memories/search')) {
      return {
        query: 'pytest',
        count: 1,
        items: [
          {
            subject_key: 'mig:codex:layer_c_derived_knowledge:01',
            layer: 'layer_c_derived_knowledge',
            summary: 'Prefer pytest -v for migration verification',
          },
        ],
      };
    }

    if (urlPath === '/api/features/migration/rollback') {
      const removed = [...createdIds];
      createdIds.clear();
      appliedIdempotency.clear();
      return {
        contract_version: MIGRATION_CONTRACT_VERSION,
        migration_id: opts.body?.migration_id || 'mig-w02-001',
        ok: true,
        removed_plugin_ids: removed,
        preserved_pre_existing_ids: [...preExistingIds],
        removed_routine_ids: ['routine:claude:user:daily-brief'],
        preserved_routine_ids: [],
        removed_session_ids: ['mig-chat-chatgpt-01'],
        removed_attachment_ids: ['lib-att-spec-01'],
        removed_memory_keys: ['mig:codex:layer_c_derived_knowledge:01'],
        errors: [],
      };
    }

    if (urlPath === '/api/features/migration/status') {
      return {
        contract_version: MIGRATION_CONTRACT_VERSION,
        latest_scan: null,
        latest_plan: null,
        migrations: [],
        routines: [],
        gateway_plugins: [...preExistingIds, ...createdIds].map(id => ({ plugin_id: id })),
      };
    }

    throw new Error(`Unexpected HTTP call: ${urlPath}`);
  }

  return { http, requestsLog };
}

test('W02 feature.mount & mountPersonalMigrationView perform zero eager HTTP calls and create zero standalone <dialog> elements', () => {
  const dom = createTestDom({ lang: 'en', theme: 'light', viewportWidth: 1280 });
  let calls = 0;
  const ctx = {
    root: dom.root,
    on: () => () => {},
    emit: () => {},
    ui: { toast() {} },
    http: async () => {
      calls += 1;
      throw new Error('Unexpected eager HTTP call');
    },
  };

  const stopFeature = personalMigrationFeature.mount(ctx);
  assert.equal(calls, 0);
  // Only the pre-existing Capability Center dialog from harness exists; zero new <dialog> created!
  assert.equal(dom.doc.body.querySelectorAll('dialog').length, 1);

  const view = mountPersonalMigrationView(ctx, dom.pluginSlot, { allowedRoots: ['/Users/alice/.claude'] });
  assert.equal(calls, 0, 'Mounting wizard leaf makes zero eager network requests');
  assert.equal(dom.pluginSlot.querySelectorAll('dialog').length, 0, 'Wizard leaf contains zero standalone <dialog> elements');
  assert.ok(dom.pluginSlot.querySelector('[data-personal-migration]'));
  assert.ok(dom.pluginSlot.querySelector('[data-pmig-idle]'));

  view.dispose();
  stopFeature();
});

test('W02 full wizard DOM lifecycle: scan -> coverage honesty & history distinction -> conflict resolution -> grouped re-auth & secret block -> single-owner routine -> idempotent apply -> safe rollback', async () => {
  const dom = createTestDom({ lang: 'en', theme: 'light', viewportWidth: 1280 });
  const backend = createStatefulMigrationBackend();
  const events = [];
  const toasts = [];

  const ctx = {
    root: dom.root,
    http: backend.http,
    on: () => () => {},
    emit(name, payload) { events.push({ name, payload }); },
    ui: { toast(msg) { toasts.push(msg); } },
  };

  assert.equal(MIGRATION_STATUSES.length, 7);
  assert.equal(containsMigrationSecret('sk-live-secret1234567890'), true);
  assert.throws(() => validateSafeCredentialRef('sk-live-secret1234567890'), /raw tokens and API keys are forbidden/);
  assert.equal(validateSafeCredentialRef('cred.notion.oauth'), 'cred.notion.oauth');

  const view = mountPersonalMigrationView(ctx, dom.pluginSlot, {
    allowedRoots: ['/tmp/allowed-workspace'],
  });

  try {
    // 1. Trigger read-only scan
    dom.pluginSlot.querySelector('[data-pmig-act="scan"]').click();
    await flush();

    // Verify coverage honesty: unmigratable gap (`cursorTab`) stays in denominator (6 / 7)!
    const covFraction = dom.pluginSlot.querySelector('[data-pmig-cov-fraction]');
    assert.ok(covFraction);
    assert.match(covFraction.textContent, /6 \/ 7/);
    assert.ok(dom.pluginSlot.querySelector('[data-pmig-unmigratable-section]'));
    assert.match(dom.pluginSlot.querySelector('[data-pmig-blocker]').textContent, /Proprietary editor completion protocol/);

    // Verify security boundary blocked symlink banner
    assert.match(dom.pluginSlot.querySelector('[data-pmig-blocked-paths]').textContent, /evil_symlink\.json/);
    assert.match(dom.pluginSlot.querySelector('[data-pmig-blocked-paths]').textContent, /E_SYMLINK_ESCAPE/);

    // Verify resumable native history vs read-only summary distinction & companion script non-execution badge
    assert.ok(dom.pluginSlot.querySelector('[data-pmig-history-mode="resumable_native"]'));
    assert.ok(dom.pluginSlot.querySelector('[data-pmig-history-mode="readonly_artifact_summary"]'));
    assert.ok(dom.pluginSlot.querySelector('[data-pmig-script-policy="never_auto_execute"]'));

    // 2. Preview Dry-Run Plan -> Conflict detected against pre-existing `mcp.preexisting.github`
    dom.pluginSlot.querySelector('[data-pmig-act="plan"]').click();
    await flush();

    assert.equal(dom.pluginSlot.querySelector('[data-personal-migration]').getAttribute('data-pmig-current-step'), 'plan');
    assert.ok(dom.pluginSlot.querySelector('[data-pmig-conflicts]'), 'Conflict panel rendered');
    assert.equal(dom.pluginSlot.querySelector('[data-pmig-act="apply"]').disabled, true, 'Apply disabled while conflicts or consent missing');

    // Verify single-owner routine handoff preview (`active_owner="source"`, `target_scheduler_enabled="false"`)
    const routineRow = dom.pluginSlot.querySelector('[data-pmig-routine="routine:claude:user:daily-brief"]');
    assert.ok(routineRow);
    assert.equal(routineRow.getAttribute('data-active-owner'), 'source');
    assert.equal(routineRow.getAttribute('data-target-enabled'), 'false');

    // Verify grouped re-auth queue & host auth queue button
    assert.ok(dom.pluginSlot.querySelector('[data-pmig-reauth-groups]'));
    dom.pluginSlot.querySelector('[data-pmig-act="queue-reauth"]').click();
    assert.ok(events.some(e => e.name === 'capability:auth-required' && e.payload.provider_id === 'notion'));

    // Resolve conflict by choosing `Keep Existing`
    dom.pluginSlot.querySelector('[data-pmig-act="resolve-conflict"][data-resolution="keep_existing"]').click();
    await flush();
    assert.equal(dom.pluginSlot.querySelector('[data-pmig-conflicts]'), null, 'Conflict cleared after resolution');

    // Apply button STILL disabled until user explicitly checks `install_approved` consent!
    assert.equal(dom.pluginSlot.querySelector('[data-pmig-install-approved]').checked, false);
    assert.equal(dom.pluginSlot.querySelector('[data-pmig-act="apply"]').disabled, true);
    await assert.rejects(() => view.apply(), /install_approved/);

    // Attempt entering a raw secret into `credential_ref` input -> blocked client-side BEFORE HTTP!
    const applyCallsBefore = backend.requestsLog.filter(r => r.path === '/api/features/migration/apply').length;
    const credInput = dom.pluginSlot.querySelector('[data-pmig-cred-input]');
    credInput.value = 'sk-SECRET_RAW_KEY_MUST_FAIL_123456';
    view.setInstallApproved(true);
    await assert.rejects(() => view.apply(), /raw tokens and API keys are forbidden/);
    assert.equal(backend.requestsLog.filter(r => r.path === '/api/features/migration/apply').length, applyCallsBefore);

    // Bind a valid safe `credential_ref` handle & apply!
    dom.pluginSlot.querySelector('[data-pmig-cred-input]').value = 'cred.notion.oauth';
    dom.pluginSlot.querySelector('[data-pmig-act="apply"]').click();
    await flush();

    assert.equal(dom.pluginSlot.querySelector('[data-personal-migration]').getAttribute('data-pmig-current-step'), 'receipt');
    assert.match(dom.pluginSlot.textContent, /mig-w02-001/);
    assert.match(dom.pluginSlot.textContent, /pre-existing preserved/);

    // Re-applying same plan hits idempotent replay cleanly
    const replayRes = await view.apply({ installApproved: true });
    assert.equal(replayRes.idempotent_replay, true);
    assert.ok(dom.pluginSlot.querySelector('[data-pmig-idempotent-replay="true"]'));

    // Verify 4-Way Destination Routing cards, DSH mimi-resource:// preview trigger, and 4-layer memory search
    assert.ok(dom.pluginSlot.querySelector('[data-pmig-destination-routing]'));
    assert.equal(dom.pluginSlot.querySelector('[data-pmig-dest="chat_history"] strong').textContent, '1');
    assert.equal(dom.pluginSlot.querySelector('[data-pmig-dest="library"] strong').textContent, '1');
    assert.equal(dom.pluginSlot.querySelector('[data-pmig-dest="memory_management"] strong').textContent, '1');
    assert.ok(dom.pluginSlot.querySelector('[data-pmig-dest="capability_center"]'));

    const dshBtn = dom.pluginSlot.querySelector('[data-pmig-act="preview-dsh"]');
    assert.ok(dshBtn, 'DSH mimi-resource:// preview button rendered');
    assert.match(dshBtn.getAttribute('data-dsh-ref'), /^mimi-resource:\/\/file\//);
    dshBtn.click();
    assert.ok(events.some(e => e.name === 'dsh:document-preview' && String(e.payload?.ref || '').startsWith('mimi-resource://')));
    assert.ok(dom.pluginSlot.querySelector('[data-pmig-dsh-preview][data-preview-component="ui-sidebar-documentpreview"]'));

    dom.pluginSlot.querySelector('[data-pmig-memory-search-input]').value = 'pytest';
    dom.pluginSlot.querySelector('[data-pmig-act="search-memories"]').click();
    await flush();
    const memHit = dom.pluginSlot.querySelector('[data-pmig-memory-hit]');
    assert.ok(memHit);
    assert.equal(memHit.getAttribute('data-memory-layer'), 'layer_c_derived_knowledge');

    // 3. Safe Rollback -> removes newly created items across all 4 destinations while preserving pre-existing `mcp.preexisting.github`
    dom.pluginSlot.querySelector('[data-pmig-act="rollback"]').click();
    await flush();

    assert.equal(dom.pluginSlot.querySelector('[data-pmig-pane="receipt"]').getAttribute('data-pmig-rolled-back'), 'true');
    const rbSummary = dom.pluginSlot.querySelector('[data-pmig-rollback-summary]');
    assert.ok(rbSummary);
    assert.match(rbSummary.textContent, /mcp\.preexisting\.github/);
    assert.match(rbSummary.textContent, /mig-chat-chatgpt-01/);
    assert.match(rbSummary.textContent, /lib-att-spec-01/);
    assert.ok(events.some(e => e.name === 'migration:rolled-back'));
  } finally {
    view.dispose();
  }
});

test('W02 VNext18 source types (Hermes/LibreChat/Takeout/QuickMemory), parse-import, and incremental sync triggers', async () => {
  const dom = createTestDom({ lang: 'en', theme: 'light', viewportWidth: 1280 });
  const backend = createStatefulMigrationBackend();
  const view = mountPersonalMigrationView(
    { root: dom.root, http: backend.http, on: () => () => {}, emit: () => {}, ui: { toast() {} } },
    dom.pluginSlot,
    { allowedRoots: ['/tmp/allowed-workspace'] },
  );

  try {
    assert.match(dom.pluginSlot.textContent, /Import and Migration/);
    assert.match(dom.pluginSlot.textContent, /ChatGPT, Claude, Gemini and other agents/);

    const sourceSelect = dom.pluginSlot.querySelector('[data-pmig-source-type]');
    assert.ok(sourceSelect);
    for (const expectedSource of ['openclaw', 'claude-code', 'codex', 'cursor', 'grok-bot', 'chatgpt', 'claude', 'gemini', 'quick-memory']) {
      assert.ok(sourceSelect.querySelector(`option[value="${expectedSource}"]`), `Missing source option ${expectedSource}`);
    }

    // Parse-import (ChatGPT / Gemini / Quick Memory)
    dom.pluginSlot.querySelector('[data-pmig-import-payload]').value = 'Prefer pytest -v for verification.';
    dom.pluginSlot.querySelector('[data-pmig-act="parse-import"]').click();
    await flush();
    assert.ok(backend.requestsLog.some(r => r.path === '/api/features/migration/parse-import'));

    // Incremental sync trigger
    dom.pluginSlot.querySelector('[data-pmig-act="sync"]').click();
    await flush();
    assert.ok(backend.requestsLog.some(r => r.path === '/api/features/migration/sync'));
  } finally {
    view.dispose();
  }
});

test('W02 responsive layout (1280px desktop & 390px mobile), OLED dark theme (#000000), zh/en i18n, and browser import hygiene', async () => {
  const css = fs.readFileSync(MIGRATION_CSS_PATH, 'utf8');

  assert.match(css, /\.pmig-grid\s*\{[\s\S]*?grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\)/);
  assert.match(css, /@media\s*\(max-width:\s*860px\)/);
  assert.match(css, /@media\s*\(max-width:\s*480px\)[\s\S]*?minmax\(0,\s*1fr\)/);
  assert.match(css, /:root\[data-theme="dark"\]/);
  assert.match(css, /#000000/);
  assert.match(css, /@media\s*\(prefers-reduced-motion:\s*reduce\)/);
  assert.equal(css.includes('!important'), false, 'No !important rules in migration.css');

  // Mount in 390px narrow mobile + OLED dark mode + zh-CN locale
  const dom = createTestDom({ lang: 'zh-CN', theme: 'dark', viewportWidth: 390 });
  const backend = createStatefulMigrationBackend();
  const view = mountPersonalMigrationView(
    { root: dom.root, http: backend.http, on: () => () => {}, emit: () => {}, ui: { toast() {} } },
    dom.pluginSlot,
    { allowedRoots: ['/tmp/workspace'] },
  );
  await view.scan();
  const rootEl = dom.pluginSlot.querySelector('[data-personal-migration]');
  assert.equal(rootEl.getAttribute('data-theme'), 'dark');
  assert.match(dom.pluginSlot.textContent, /导入与迁移/);
  assert.match(dom.pluginSlot.textContent, /ChatGPT、Claude、Gemini 及其他智能体/);
  assert.match(dom.pluginSlot.textContent, /不可迁移专属能力与未识别项/);
  view.dispose();

  // Browser module hygiene: zero `node:*` imports or out-of-web imports
  for (const fname of fs.readdirSync(MIGRATION_WEB_DIR).filter(f => f.endsWith('.js'))) {
    const src = fs.readFileSync(path.join(MIGRATION_WEB_DIR, fname), 'utf8');
    assert.equal(/\bfrom\s+['"]node:/.test(src), false, `Forbidden node:* import in ${fname}`);
    assert.equal(/\bfrom\s+['"][^'"]*adapters\//.test(src), false, `Forbidden backend import in ${fname}`);
  }
});
