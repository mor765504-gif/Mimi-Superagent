"""Narrow installer payload: accepted code bytes, no profiles/data/private overlay."""
from pathlib import Path

from .config import safe_path

CLI_FILES = ('__init__.py', '__main__.py', 'config.py', 'doctor.py', 'install.py',
             'status.py', 'payload.py', 'uninstall.py', 'update.py', 'recovery.py', 'capabilities.py')
PLUGIN_FILES = ('__init__.py', 'core_port.py', 'provider.py', 'plugin.yaml')
CORE_ASSETS = ('travel/airport_timezones.json', 'travel/AIRPORT_DATA_LICENSE.txt')
CAPABILITY_FILES = ('__init__.py', 'models.py', 'mapping.py')


# Frozen accepted 173-source Student inventory; current invocation dependencies are separate.
# Static distribution paths, not runtime-discovered authority or a private manifest dependency.
STUDENT_FILES = (
    'adapters/__init__.py',
    'adapters/capability_contracts/__init__.py',
    'adapters/capability_contracts/mapping.py',
    'adapters/capability_contracts/models.py',
    'adapters/ebook_acquire/__init__.py',
    'adapters/ebook_acquire/contracts.py',
    'adapters/flight_compare/__init__.py',
    'adapters/flight_compare/intelligence.py',
    'adapters/flight_compare/promotions.py',
    'adapters/flight_compare/providers/__init__.py',
    'adapters/flight_compare/providers/base.py',
    'adapters/google_sources/__init__.py',
    'adapters/google_sources/mail_processing.py',
    'adapters/intelligence/__init__.py',
    'adapters/intelligence/agy_client.py',
    'adapters/intelligence/azure_client.py',
    'adapters/intelligence/client.py',
    'adapters/intelligence/codex_client.py',
    'adapters/intelligence/contracts.py',
    'adapters/intelligence/evidence.py',
    'adapters/intelligence/openrouter_client.py',
    'adapters/intelligence/policy.py',
    'adapters/intelligence/ports.py',
    'adapters/intelligence/runner.py',
    'adapters/intelligence/usage.py',
    'adapters/moodle_gateway/__init__.py',
    'adapters/moodle_gateway/contract.py',
    'adapters/moodle_gateway/lark_transport.py',
    'adapters/moodle_gateway/limits.py',
    'adapters/moodle_gateway/mcp_server.py',
    'adapters/moodle_gateway/node_client.py',
    'adapters/moodle_gateway/packager.py',
    'adapters/moodle_gateway/ports.py',
    'adapters/moodle_gateway/runtime.py',
    'adapters/moodle_gateway/service.py',
    'adapters/p34_host/__init__.py',
    'adapters/p34_host/documents.py',
    'adapters/p34_host/http.py',
    'adapters/p34_host/private.py',
    'adapters/public_research/__init__.py',
    'adapters/public_research/contracts.py',
    'adapters/public_research/evidence.py',
    'adapters/public_research/intelligence.py',
    'adapters/public_research/web.py',
    'adapters/resources/__init__.py',
    'adapters/resources/download.py',
    'adapters/resources/epub_verify.py',
    'adapters/resources/pdf_verify.py',
    'adapters/resources/safe_paths.py',
    'adapters/secretary_school/__init__.py',
    'adapters/secretary_school/admin_cases.py',
    'adapters/secretary_school/broker.py',
    'adapters/secretary_school/core_port.py',
    'adapters/secretary_school/core_runtime.py',
    'adapters/secretary_school/deadline_mapping.py',
    'adapters/secretary_school/discovery.py',
    'adapters/secretary_school/identity.py',
    'adapters/secretary_school/ics_provider.py',
    'adapters/secretary_school/manual_provider.py',
    'adapters/secretary_school/mcp_server.py',
    'adapters/secretary_school/notes.py',
    'adapters/secretary_school/preflight.py',
    'adapters/secretary_school/provider.py',
    'adapters/secretary_school/publisher.py',
    'adapters/secretary_school/reader.py',
    'adapters/secretary_school/runtime.py',
    'adapters/secretary_school/school_commands.py',
    'adapters/secretary_school/service.py',
    'adapters/secretary_school/skills.py',
    'adapters/secretary_school/turn_auth.py',
    'adapters/spool/__init__.py',
    'adapters/spool/spool.py',
    'attendance/moodle/gateway/assignment.mjs',
    'attendance/moodle/gateway/catalog.mjs',
    'attendance/moodle/gateway/changes.mjs',
    'attendance/moodle/gateway/cli.mjs',
    'attendance/moodle/gateway/content.mjs',
    'attendance/moodle/gateway/contracts.mjs',
    'attendance/moodle/gateway/cookie_jar.mjs',
    'attendance/moodle/gateway/files.mjs',
    'attendance/moodle/gateway/transport.mjs',
    'attendance/moodle/gateway/wire_cli.mjs',
    'core/assisthub_core/__init__.py',
    'core/assisthub_core/actions.py',
    'core/assisthub_core/admin_cases.py',
    'core/assisthub_core/brief_revision.py',
    'core/assisthub_core/case_persistence.py',
    'core/assisthub_core/cases.py',
    'core/assisthub_core/context.py',
    'core/assisthub_core/contracts.py',
    'core/assisthub_core/core_protocol.py',
    'core/assisthub_core/day_plans.py',
    'core/assisthub_core/events.py',
    'core/assisthub_core/interpretation.py',
    'core/assisthub_core/jobs.py',
    'core/assisthub_core/learning/__init__.py',
    'core/assisthub_core/learning/contracts.py',
    'core/assisthub_core/learning/repository.py',
    'core/assisthub_core/learning/service.py',
    'core/assisthub_core/memory_service.py',
    'core/assisthub_core/material_authority.py',
    'core/assisthub_core/p34.py',
    'core/assisthub_core/plan_patch.py',
    'core/assisthub_core/planner_state.py',
    'core/assisthub_core/projections.py',
    'core/assisthub_core/reconcile.py',
    'core/assisthub_core/research/__init__.py',
    'core/assisthub_core/research/repository.py',
    'core/assisthub_core/research/service.py',
    'core/assisthub_core/resources/__init__.py',
    'core/assisthub_core/resources/repository.py',
    'core/assisthub_core/resources/service.py',
    'core/assisthub_core/scheduling.py',
    'core/assisthub_core/server.py',
    'core/assisthub_core/service_host.py',
    'core/assisthub_core/skills_release/__init__.py',
    'core/assisthub_core/skills_release/runtime.py',
    'core/assisthub_core/skills_release/service.py',
    'core/assisthub_core/store.py',
    'core/assisthub_core/subscriptions/__init__.py',
    'core/assisthub_core/subscriptions/contracts.py',
    'core/assisthub_core/subscriptions/host.py',
    'core/assisthub_core/subscriptions/reminders.py',
    'core/assisthub_core/subscriptions/repository.py',
    'core/assisthub_core/subscriptions/service.py',
    'core/assisthub_core/subscriptions/tools.py',
    'core/assisthub_core/subscriptions/worker.py',
    'core/assisthub_core/tasks.py',
    'core/assisthub_core/tools/__init__.py',
    'core/assisthub_core/tools/attendance.py',
    'core/assisthub_core/tools/brief.py',
    'core/assisthub_core/tools/email_thread.py',
    'core/assisthub_core/tools/moodle_assignments.py',
    'core/assisthub_core/tools/moodle_gateway.py',
    'core/assisthub_core/tools/registry.py',
    'core/assisthub_core/tools/source_health.py',
    'core/assisthub_core/tools/system_overview.py',
    'core/assisthub_core/travel/__init__.py',
    'core/assisthub_core/travel/contracts.py',
    'core/assisthub_core/travel/pricing.py',
    'core/assisthub_core/travel/promotion_service.py',
    'core/assisthub_core/travel/ranking.py',
    'core/assisthub_core/travel/repository.py',
    'core/assisthub_core/travel/service.py',
    'core/assisthub_core/usage/__init__.py',
    'core/assisthub_core/usage/ledger.py',
    'core/assisthub_core/usage/pricing.py',
    'core/assisthub_core/usage/query.py',
    'core/assisthub_core/waiting.py',
    'core/assisthub_core/schema_v1.sql',
    'core/assisthub_core/schema_v2.sql',
    'core/assisthub_core/schema_v3.sql',
    'core/assisthub_core/schema_v4.sql',
    'core/assisthub_core/schema_v5.sql',
    'core/assisthub_core/schema_v6.sql',
    'core/assisthub_core/schema_v7.sql',
    'core/assisthub_core/schema_v8.sql',
    'core/assisthub_core/schema_v9.sql',
    'core/assisthub_core/schema_v10.sql',
    'core/assisthub_core/schema_v11.sql',
    'core/assisthub_core/schema_v12.sql',
    'core/assisthub_core/schema_v13.sql',
    'core/assisthub_core/schema_v14.sql',
    'core/assisthub_core/schema_v15.sql',
    'core/assisthub_core/schema_v16.sql',
    'core/assisthub_core/schema_v17.sql',
    'core/assisthub_core/schema_v18.sql',
    'core/assisthub_core/schema_v19.sql',
    'core/assisthub_core/travel/airport_timezones.json',
    'core/assisthub_core/travel/AIRPORT_DATA_LICENSE.txt',
    'attendance/moodle/package.json',
    'attendance/moodle/package-lock.json',
    'adapters/secretary_school/requirements.txt',
)

# Already shipped foundation files outside the Student entry import closure.
FOUNDATION_CORE_FILES = (
    'core/assisthub_core/manual_authority.py',
    'core/assisthub_core/backup.py',
    'core/assisthub_core/reconcile_assess.py',
    'core/assisthub_core/reconcile_replay.py',
    'core/assisthub_core/subscriptions/extraction.py',
    'core/assisthub_core/tools/feishu.py',
    'core/assisthub_core/tools/mcp_server.py',
    'core/assisthub_core/usage/deepseek_adapter.py',
    'core/assisthub_core/usage/hooks.py',
    'core/assisthub_core/usage/normalize.py',
)
# Current Store registration and tasks' direct import closure. This is a new
# foundation dependency set, not a change to the fixed Student entry baseline.
# Shipping these bytes supplies existing CLI lifecycle imports/migrations only;
# it neither installs a UI host binding nor expands finite entry capabilities.
REGISTERED_CORE_FILES = (
    'core/assisthub_core/ui26_task_restore.py',
    'core/assisthub_core/schema_v20.sql',
    'core/assisthub_core/schema_v21.sql',
    'core/assisthub_core/schema_v22.sql',
    'core/assisthub_core/schema_v23.sql',
    'core/assisthub_core/schema_v24.sql',
    'core/assisthub_core/schema_v25.sql',
    'core/assisthub_core/schema_v26.sql',
    'core/assisthub_core/schema_v27.sql',
    'core/assisthub_core/schema_v28.sql',
    'core/assisthub_core/schema_v29.sql',
    'core/assisthub_core/schema_v30.sql',
    'core/assisthub_core/schema_v31.sql',
    'core/assisthub_core/schema_v32.sql',
    'core/assisthub_core/schema_v33.sql',
    'core/assisthub_core/schema_v34.sql',
    'core/assisthub_core/schema_v35.sql',
    'core/assisthub_core/schema_v36.sql',
    'core/assisthub_core/schema_v37.sql',
    'core/assisthub_core/schema_v38.sql',
    'core/assisthub_core/schema_v39.sql',
    'core/assisthub_core/schema_v40.sql',
    'core/assisthub_core/schema_v41.sql',
    'core/assisthub_core/schema_v42.sql',
    'core/assisthub_core/ui26_profiles.py',
)

# Known UI26 source siblings outside that lifecycle closure. Recognize only these
# literal paths in a source checkout; do not include them in the distribution.
# In particular pending schema fragments duplicate registered versioned SQL.
KNOWN_UI26_SOURCE_FILES = (
    'core/assisthub_core/ui26_material_authority.py',
    'core/assisthub_core/ui26_schema_approval.sql',
    'core/assisthub_core/ui26_schema_asr.sql',
    'core/assisthub_core/ui26_schema_attachments.sql',
    'core/assisthub_core/ui26_schema_chat_feedback.sql',
    'core/assisthub_core/ui26_schema_connections.sql',
    'core/assisthub_core/ui26_schema_groups.sql',
    'core/assisthub_core/ui26_schema_gu_actions.sql',
    'core/assisthub_core/ui26_schema_gu_renderer.sql',
    'core/assisthub_core/ui26_schema_mimi_feed_state.sql',
    'core/assisthub_core/ui26_schema_mimi_goals.sql',
    'core/assisthub_core/ui26_schema_mimi_tasks.sql',
    'core/assisthub_core/ui26_schema_notifications.sql',
    'core/assisthub_core/ui26_schema_org_actual.sql',
    'core/assisthub_core/ui26_schema_preferences.sql',
    'core/assisthub_core/ui26_schema_routines_guard.sql',
    'core/assisthub_core/ui26_schema_workshop_flags.sql',
    'core/assisthub_core/ui26_schema_workshop_hold_stop.sql',
    # Enterprise source siblings are recognized but are not part of the
    # installed Student/lifecycle closure. Pending fragments are not migrations.
    'core/assisthub_core/enterprise_contracts.py',
    'core/assisthub_core/enterprise_meetings/actions.py',
    'core/assisthub_core/enterprise_meetings/action_repository.py',
    'core/assisthub_core/enterprise_meetings/actions.pending.sql',
    'core/assisthub_core/enterprise_meetings/minutes.py',
    'core/assisthub_core/enterprise_meetings/minutes.pending.sql',
    'core/assisthub_core/enterprise_meetings/minutes_repository.py',
    'core/assisthub_core/enterprise_meetings/transcripts.pending.sql',
    'core/assisthub_core/enterprise_finance/facts.py',
    'core/assisthub_core/enterprise_finance/schema.pending.sql',
    'core/assisthub_core/enterprise_finance/rules.py',
    'core/assisthub_core/derived_materials.pending.sql',
)
LARK_STATUS_FILES = (
    'adapters/lark_status/__init__.py',
    'adapters/lark_status/__main__.py',
    'adapters/lark_status/cli.py',
    'adapters/lark_status/state.py',
    'adapters/lark_status/lark.py',
    'adapters/lark_status/brief.py',
    'adapters/lark_status/card.py',
    'adapters/lark_status/views.py',
    'adapters/lark_status/wecom_markdown.py',
)
# Shared notification dependencies of both the Student gateway and status CLI.
# Keep these separate from the fixed, previously accepted Student source baseline.
NOTIFY_FILES = (
    'adapters/notify/__init__.py',
    'adapters/notify/factory.py',
    'adapters/notify/lark.py',
    'adapters/notify/outbox.py',
    'adapters/notify/receipts.py',
    'adapters/notify/webhook.py',
)
WECOM_CARD_FILES = ('deploy/hermes/wecom_cards.py',)
# Keep the fixed Student baseline above. These exact public leaves close only
# configured B11/B12 handler imports: shared B10 selection, manual observation,
# and document observation/processing guards. The latter import Bailian error
# types through production -> providers -> intake; they construct no provider.
# Native assembly additionally witnesses Core's two issuer modules, B10's actual
# Core consumer and B05 native document parsing. The finite link_intake leaves
# below are the existing canonical MM read guard's import closure, not providers.
# Inline literal membership keeps the trusted static extractor finite without
# teaching it to accept arbitrary package discovery or a source-owned manifest.
INVOCATION_FILES = (
    'core/assisthub_core/tools/authority.py',
    'deploy/mimi_cli/invocation_authority.py',
    'deploy/mimi_cli/native_mcp_authority.py',
    'deploy/mimi_cli/invocation_bootstrap.py',
    'deploy/mimi_cli/bound_mcp.py',
    'deploy/mimi_cli/native_attach.py',
    'deploy/mimi_cli/native_turn_entry.py',
    'deploy/mimi_cli/native_prepare.py',
)

DISTRIBUTION_FILES = (INVOCATION_FILES + STUDENT_FILES + FOUNDATION_CORE_FILES + REGISTERED_CORE_FILES + LARK_STATUS_FILES
                      + NOTIFY_FILES + WECOM_CARD_FILES + (
    'deploy/mimi_cli/enterprise_service.py',
    'deploy/mimi_cli/case_host.py',
    'core/assisthub_core/chat_feedback.py',
    'core/assisthub_core/feed_state.py',
    'core/assisthub_core/goals.py',
    'core/assisthub_core/groups.py',
    'core/assisthub_core/preferences.py',
    'core/assisthub_core/ui26_routines.py',
    'core/assisthub_core/enterprise_finance/parsing.py',
    'deploy/mimi_cli/ui26_host.py',
    'core/assisthub_core/ui26_native_turn_transport.py',
    'deploy/mimi_cli/ui26_profile_transport.py',
    'deploy/hermes/ui26_native_turn.py',
    'deploy/hermes/patch_hermes_ui26_native_turn.py',
    'deploy/hermes/patch_hermes_orchestration_native.py',
    'deploy/hermes/ui26_connections_bridge.py',
    'deploy/hermes/ui26_message_identity.py',
    'deploy/hermes/patch_hermes_memory_prompt.py',
    'deploy/hermes/patch_hermes_approval.py',
    'deploy/hermes/ui26_routines_hook.py',
    'deploy/hermes/plugins/mimi_orchestration/__init__.py',
    'deploy/hermes/plugins/mimi_orchestration/gateway.py',
    'deploy/hermes/plugins/mimi_orchestration/runtime.py',
    'deploy/hermes/plugins/mimi_orchestration/native_bridge.py',
    'deploy/hermes/plugins/mimi_orchestration/native_executor.py',
    'deploy/hermes/plugins/mimi_orchestration/contracts.py',
    'deploy/hermes/plugins/mimi_orchestration/input_adapter.py',
    'deploy/hermes/plugins/mimi_orchestration/schema.py',
    'deploy/hermes/plugins/mimi_orchestration/store.py',
    'deploy/hermes/plugins/mimi_orchestration/plugin.yaml',

    'deploy/mimi_cli/ui26_connections.py',
    'deploy/mimi_cli/ui26_native_material.py',
    'deploy/mimi_cli/finance_first_import.py',
    'deploy/mimi_cli/finance_import_factory.py',
    'deploy/mimi_cli/native_import_approval.py',
    'deploy/mimi_cli/ui26_finance_approval.py',
    'deploy/mimi_cli/ui26_finance_action_journal.py',
    'deploy/hermes/ui26_actions.py',
    'deploy/hermes/ui26_blocks.py',
    'adapters/enterprise_finance/pdf_parser.py',
    'adapters/multimodal/ui26_materials.py',
    'core/assisthub_core/enterprise_finance/answers.py',
    'core/assisthub_core/enterprise_finance/exports.py',
    'core/assisthub_core/enterprise_finance/jobs.py',
    'core/assisthub_core/enterprise_finance/repository.py',
    'core/assisthub_core/enterprise_finance/revisions.py',
    'core/assisthub_core/enterprise_meetings/transcript.py',
    'core/assisthub_core/enterprise_meetings/transcript_repository.py',
    'core/assisthub_core/notification_delivery.py',
    'core/assisthub_core/enterprise_auth/grants.py',
    'core/assisthub_core/enterprise_auth/policy.py',
    'deploy/mimi_cli/enterprise_binding.py',
    'deploy/mimi_cli/enterprise_native_context.py',
    'adapters/notify/ui26_notifications.py',
    'adapters/ui26_connections.py',
    'deploy/hermes/plugins/wecom_outbox/ui26_read_model.py',
    'deploy/hermes/plugins/wecom_outbox/__init__.py',
    'deploy/hermes/plugins/wecom_outbox/consumer.py',
    'adapters/share_intake/cache.py',
    'adapters/share_intake/delivery_recovery.py',
    'adapters/share_intake/release_authority.py',
    'adapters/share_intake/signer.py',
    'core/assisthub_core/schedule_reminders.py',
    'core/assisthub_core/schedule_admission.py',
    'core/assisthub_core/schedule_notification.py',
    'core/assisthub_core/schedule_worker.py',
    'deploy/hermes/plugins/school_ingress/__init__.py',
    'deploy/hermes/plugins/school_ingress/plugin.yaml',
    'deploy/hermes/patch_hermes_student_identity.py',
    'deploy/hermes/patch_hermes_school_stop.py',
    'deploy/hermes/patch_hermes_material_authority.py',
    'adapters/share_intake/__init__.py',
    'adapters/share_intake/manual_selection.py',
    'adapters/share_intake/core_manual_consumer.py',
    'adapters/secretary_school/native_authority.py',
    'core/assisthub_core/processing_authority.py',
    'core/assisthub_core/material_derivations.py',
    'adapters/secretary_school/manual_consumer.py',
    'adapters/secretary_school/manual_port.py',
    'adapters/secretary_school/document_consumer.py',
    'adapters/secretary_school/document_port.py',
    'adapters/multimodal/__init__.py',
    'adapters/multimodal/intake.py',
    'adapters/multimodal/documents.py',
    'adapters/multimodal/production.py',
    'adapters/multimodal/providers/__init__.py',
    'adapters/multimodal/providers/bailian.py',
    'adapters/multimodal/service.py',
    'adapters/grounding/__init__.py',
    'adapters/grounding/calendar_port.py',
    'adapters/grounding/mcp_server.py',
    'adapters/grounding/time_tools.py',
    'adapters/multimodal/asr.py',
    'adapters/multimodal/asr_coverage.py',
    'adapters/multimodal/asr_filetrans_coverage.py',
    'adapters/multimodal/delegated_sender.py',
    'adapters/multimodal/guard_port.py',
    'adapters/multimodal/host.py',
    'adapters/multimodal/job_store.py',
    'adapters/multimodal/jobs.py',
    'adapters/multimodal/mcp_server.py',
    'adapters/multimodal/media.py',
    'adapters/multimodal/pdf_ocr.py',
    'adapters/multimodal/vision.py',
    'adapters/secretary_school/delegated_completion.py',
    'adapters/secretary_school/native_selection.py',
    'core/assisthub_core/asr_completion.py',
    'core/assisthub_core/enterprise_meetings/asr_bridge.py',
    'adapters/link_intake/__init__.py',
    'adapters/link_intake/contracts.py',
    'adapters/link_intake/errors.py',
    'adapters/link_intake/fetch.py',
    'adapters/link_intake/host.py',
    'adapters/link_intake/locators.py',
    'adapters/link_intake/retention.py',
    'adapters/link_intake/service.py',
))


def payload(root, profile):
    """Package the finite accepted entry closure and existing foundation files.

    Source is this CLI's distribution root: checkout or installed app. No ambient
    HOME, whole-repository scan, dependency provisioning or persona/session harvesting.
    Conditional Hermes discovery, scenario and native host prerequisites remain
    host supplied; these bytes do not establish runtime readiness.
    """
    root = safe_path(root)
    distribution = Path(__file__).resolve().parents[2]
    # Preserve the existing self-source refusal for unrecognized Core code.
    # Enumeration does not confer ownership: only the finite list is copied.
    core = distribution/'core/assisthub_core'
    if not core.is_dir():
        raise ValueError('payload_core_source_missing')
    for source in core.rglob('*'):
        relative = source.relative_to(core)
        if source.suffix not in ('.py', '.sql') or any(
                p.startswith('.') or p in ('tests', '__pycache__') for p in relative.parts):
            continue
        if str(source.relative_to(distribution)) not in DISTRIBUTION_FILES + KNOWN_UI26_SOURCE_FILES:
            raise ValueError('payload_core_source_unrecognized')
    result = {}

    def include(source, target):
        source = safe_path(source)
        if not source.is_file():
            raise ValueError('payload_source_missing')
        result[safe_path(target)] = source.read_bytes()

    for name in DISTRIBUTION_FILES:
        include(distribution/name, root/'app'/name)
    for name in CLI_FILES:
        include(distribution/'deploy/mimi_cli'/name, root/'app/deploy/mimi_cli'/name)
    for name in PLUGIN_FILES:
        source = distribution/'deploy/hermes/plugins/mimi_memory'/name
        include(source, root/'app/deploy/hermes/plugins/mimi_memory'/name)
        include(source, root/'profiles'/profile/'plugins/mimi_memory'/name)
    for name in ('__init__.py', 'plugin.yaml'):
        include(distribution/'deploy/hermes/plugins/school_ingress'/name,
                root/'profiles'/profile/'plugins/school_ingress'/name)
    return result
