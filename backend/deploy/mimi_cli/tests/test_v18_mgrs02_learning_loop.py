"""VNext18 MGRS 0.2 Continuous Learning Native Hermes Integration tests (Loop 03).

Verifies with REAL pinned Hermes c07501ec modules (zero parallel learning engine):
  (a) Automatic Native Skill creation via background_review / skill_manage(create),
  (b) Cross-session active discovery & reuse (skills_list -> skill_view + 4-layer
      observability & skills_manifest_digest loop-back),
  (c) Error-correction in-place update (skill_manage(patch) + skill_ledger backup &
      rollback + multi-profile isolation, P6 managed dir strictly untouched & blocked),
  (d) Cross-executor (Codex/AGY receipt -> Mimi main controller) experience
      sedimentation with privacy redaction and hard permission boundary enforcement.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

import yaml

_REPO_ROOT = Path(__file__).resolve().parents[3]
_HERMES_SRC = Path(
    os.environ.get('HERMES_SOURCE')
    or '/Users/jeonchoi/Dev/vnext18-runtime/hermes-pinned-c07501ec'
)
for _p in (str(_REPO_ROOT), str(_REPO_ROOT / 'core'), str(_REPO_ROOT / 'frontend'), str(_HERMES_SRC)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from adapters.secretary_school.discovery import FilesystemDiscovery  # noqa: E402
from adapters.secretary_school.publisher import LocalPublisher  # noqa: E402
from adapters.secretary_school.tests.test_skill_candidates import Scenarios, document, records  # noqa: E402
from assisthub_core.skills_release.service import SkillReleaseService  # noqa: E402
from assisthub_core.store import Store  # noqa: E402
from core.tests.test_skill_release import Confirmations  # noqa: E402
from deploy.hermes.privacy_gateway.adapters import build_bilingual_detector  # noqa: E402
from deploy.hermes.privacy_gateway.gateway import PrivacyRefusal  # noqa: E402
from deploy.hermes.privacy_gateway.seam01 import MimiPrivacyHook  # noqa: E402
from deploy.mimi_cli import mimi_skill_features as feature  # noqa: E402
from deploy.mimi_cli.mimi_product_runtime import (  # noqa: E402
    project_continuous_learning_config,
    project_orchestration_config,
)


NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


def _sample_native_skill_md(name: str, description: str, body: str) -> str:
    return (
        '---\n'
        f'name: {name}\n'
        f'description: {description}\n'
        'triggers: [debug, deploy]\n'
        'safety_flags: [no_default_external_send, explicit_external_action_required]\n'
        '---\n\n'
        f'# {name}\n\n'
        f'{body}\n'
    )


class TestMGRS02ContinuousLearningLoop(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='mimi-mgrs02-')
        self.root = Path(self._tmp.name).resolve()
        self.workspace = self.root / 'workspace'
        self.workspace.mkdir()
        self.published = self.root / 'skill-releases'
        self.published.mkdir()
        self.default_home = self.root / 'hermes-home'
        self.ai_daily_home = self.default_home / 'profiles' / 'ai-daily'
        self.default_home.mkdir(parents=True)
        self.ai_daily_home.mkdir(parents=True)
        self.homes = {'default': self.default_home, 'ai-daily': self.ai_daily_home}

        # Real P6 Core release service + publisher
        self.store = Store(self.root / 'core.db', self.root / 'blobs')
        self.discovery = FilesystemDiscovery(self.published, self.homes)
        self.publisher = LocalPublisher(
            self.published,
            ['default', 'ai-daily'],
            self.discovery,
            school_uid=os.geteuid() + 10000,
        )
        self.confirmation = Confirmations()
        self.service = SkillReleaseService(
            self.store,
            records(),
            ['read_calendar'],
            Scenarios(),
            self.confirmation,
            self.publisher,
            ['default', 'ai-daily'],
        )
        for profile, home in self.homes.items():
            view = self.published / profile / 'view'
            view.mkdir(parents=True, exist_ok=True)
            cfg = {
                'skills': {'external_dirs': [str(view)]},
                'plugins': {'enabled': [], 'entries': {'mimi_skills': {'allow_tool_override': True}}},
            }
            project_orchestration_config(cfg, self.workspace)
            project_continuous_learning_config(
                cfg,
                {
                    'local_continuous_learning': {
                        'enabled': True,
                        'defer': 'auto',
                        'curator_enabled': True,
                        'creation_nudge_interval': 10,
                    }
                },
            )
            (home / 'config.yaml').write_text(yaml.safe_dump(cfg, sort_keys=False), encoding='utf-8')
            (home / 'skills').mkdir(parents=True, exist_ok=True)

        # Seed an independent local skill in sibling profile ai-daily to prove multi-profile isolation.
        ai_skill = self.ai_daily_home / 'skills' / 'daily-digest-helper'
        ai_skill.mkdir(parents=True)
        (ai_skill / 'SKILL.md').write_text(
            _sample_native_skill_md(
                'daily-digest-helper',
                'Summarize daily AI briefs cleanly.',
                '1. Collect headlines.\n2. Output concise summary.',
            ),
            encoding='utf-8',
        )

        # Publish real immutable P6 managed skill `meeting-brief` into default profile.
        draft = self.service.save(document())
        action = self.service.stage('meeting-brief', draft['version'], ['default'], NOW)
        self.confirmation.grants['owner'] = action['body_hash']
        self.service.approve(action['id'], 'owner', NOW)
        receipt = self.service.execute(action['id'], NOW)
        self.assertEqual(receipt['status'], 'ok')

        # Bind live P6 NativeBinding and mount real mimi_skills plugin on default home.
        from deploy.hermes.plugins.mimi_skills import register as register_mimi_skills
        from hermes_cli.plugins import PluginContext, PluginManager, PluginManifest
        from hermes_constants import reset_hermes_home_override, set_hermes_home_override

        self.binding = feature.bind_runtime(self.service, self.homes)
        self.service.consumer_changed = lambda: feature.invalidate_native_caches(self.homes.values())
        self._home_token = set_hermes_home_override(self.default_home)
        self.plugin_manager = PluginManager(scope_key=str(self.default_home))
        ctx = PluginContext(PluginManifest(name='mimi_skills', source='user'), self.plugin_manager)
        register_mimi_skills(ctx)
        feature.invalidate_native_caches(self.homes.values())
        self._reset_home_token = reset_hermes_home_override

    def tearDown(self):
        try:
            self.plugin_manager.unload('mimi_skills')
        finally:
            self.binding.close()
            self._reset_home_token(self._home_token)
            feature.invalidate_native_caches(self.homes.values())
            self.store.close()
            for base, _, _ in os.walk(self.root):
                os.chmod(base, 0o755)
            self._tmp.cleanup()

    def _call_registered_tool(self, name: str, arguments: dict, **kwargs) -> dict:
        from tools.registry import registry
        return json.loads(registry.get_entry(name).handler(arguments, **kwargs))

    def _run_guarded_skill_manage(self, arguments: dict, **kwargs) -> dict:
        from tools import skill_manager_tool
        hook_results = self.plugin_manager.invoke_hook(
            'pre_tool_call',
            tool_name='skill_manage',
            args=arguments,
        )
        for res in hook_results:
            if isinstance(res, dict) and res.get('action') == 'block':
                return {'success': False, 'blocked': True, 'error': res.get('message')}
        return json.loads(skill_manager_tool.skill_manage(**arguments, **kwargs))

    def test_a_automatic_native_skill_creation_via_background_review_and_skill_manage(self):
        from agent import background_review, curator, review_idle_queue
        from tools import skill_ledger, skill_provenance, skill_usage

        # Native Hermes config readers honor the projected local_continuous_learning toggle.
        enabled, task_cfg = background_review.load_background_review_settings()
        self.assertTrue(enabled)
        self.assertEqual(review_idle_queue.defer_mode(task_cfg), 'auto')
        self.assertTrue(curator.is_enabled())

        # Spawn prompt via real Hermes background_review.spawn_background_review_thread.
        fake_parent = SimpleNamespace(session_id='sess-create-01')
        prior_snapshot = [
            {'role': 'user', 'content': 'Always verify pytest exit code before reporting green.'},
            {'role': 'assistant', 'content': 'Confirmed — I ran pytest and verified 0 failures.'},
        ]
        _target, review_prompt = background_review.spawn_background_review_thread(
            fake_parent,
            prior_snapshot,
            review_skills=True,
            task_cfg=task_cfg,
        )
        self.assertIn('skill_manage', review_prompt)
        self.assertIn('Read-before-write', review_prompt)

        # Execute real skill_manage(create) under Hermes background_review provenance + guard_skill_write.
        skill_name = 'pytest-release-verification'
        skill_md = _sample_native_skill_md(
            skill_name,
            'Verify pytest suite and clean git status before release.',
            '## Procedure\n1. Run pytest with -q.\n2. Confirm zero failures before reporting.',
        )
        prov_tok = skill_provenance.set_current_write_origin(skill_provenance.BACKGROUND_REVIEW)
        try:
            create_res = self._run_guarded_skill_manage(
                {'action': 'create', 'name': skill_name, 'content': skill_md},
                task_id='task-bg-1',
                session_id='sess-create-01',
            )
        finally:
            skill_provenance.reset_current_write_origin(prov_tok)

        self.assertTrue(create_res.get('success'), create_res)
        created_path = self.default_home / 'skills' / skill_name / 'SKILL.md'
        self.assertTrue(created_path.is_file())
        self.assertIn('Run pytest with -q', created_path.read_text(encoding='utf-8'))

        # Hermes native skill_usage records curator-managed agent provenance.
        usage_rec = skill_usage.get_record(skill_name)
        self.assertEqual(usage_rec['created_by'], 'agent')
        self.assertTrue(skill_usage.is_curator_managed(skill_name))

        # Hermes native skill_ledger records create entry under curator actor strictly inside default profile.
        entries = skill_ledger.list_entries(skill=skill_name)
        self.assertGreaterEqual(len(entries), 1)
        self.assertEqual(entries[0]['action'], 'create')
        self.assertEqual(entries[0]['actor'], 'curator')

        # Hermes native summarize_background_review_actions surfaces the created skill.
        review_messages = prior_snapshot + [
            {
                'role': 'assistant',
                'content': '',
                'tool_calls': [{
                    'id': 'tc-create-1',
                    'function': {
                        'name': 'skill_manage',
                        'arguments': json.dumps({'action': 'create', 'name': skill_name}),
                    },
                }],
            },
            {
                'role': 'tool',
                'tool_call_id': 'tc-create-1',
                'content': json.dumps(create_res),
            },
        ]
        actions = background_review.summarize_background_review_actions(review_messages, prior_snapshot)
        self.assertTrue(any(skill_name in line for line in actions), actions)

    def test_b_cross_session_discovery_reuse_four_layer_observability_and_digest_loopback(self):
        from tools import skill_provenance, skill_usage

        p6_view = self.published / 'default' / 'view'
        before_manifest = feature.compute_skills_manifest_digest(self.default_home, external_dirs=(p6_view,))
        self.assertIn('meeting-brief', before_manifest['visible_skills'])

        # Session 1 creates a new Native Skill under background_review provenance.
        skill_name = 'worktree-check-workflow'
        skill_md = _sample_native_skill_md(
            skill_name,
            'Validate worktree branch and artifact digests.',
            '## Procedure\n1. Check git branch.\n2. Verify output artifact digest.',
        )
        prov_tok = skill_provenance.set_current_write_origin(skill_provenance.BACKGROUND_REVIEW)
        try:
            created = self._run_guarded_skill_manage(
                {'action': 'create', 'name': skill_name, 'content': skill_md},
                task_id='sess1-task',
                session_id='session-1',
            )
        finally:
            skill_provenance.reset_current_write_origin(prov_tok)
        self.assertTrue(created['success'], created)

        # Simulate a fresh Session 2 by invalidating native discovery/dedup/prompt caches.
        feature.invalidate_native_caches((self.default_home,))
        observer = feature.SkillExecutionObserver(
            self.default_home,
            profile='default',
            session_id='session-2',
            task_id='sess2-task',
        )

        # Layer 1: active cross-session discovery via real skills_list + skills_manifest_digest loop-back.
        listed = self._call_registered_tool('skills_list', {}, task_id='sess2-task')
        self.assertTrue(listed['success'])
        layer1 = observer.observe_layer1_manifest(
            list_result=listed,
            external_dirs=(p6_view,),
            target_skill=skill_name,
        )
        self.assertTrue(layer1['observed'])
        self.assertTrue(layer1['target_skill_visible'])
        self.assertIn(skill_name, layer1['visible_skills'])
        self.assertIn('meeting-brief', layer1['visible_skills'])
        self.assertNotEqual(layer1['skills_manifest_digest'], before_manifest['skills_manifest_digest'])

        # Layer 2: Tier-2 SKILL.md loaded via real skill_view (updates Hermes native skill_usage!).
        viewed = self._call_registered_tool('skill_view', {'name': skill_name}, task_id='sess2-task', session_id='session-2')
        self.assertTrue(viewed['success'])
        layer2 = observer.observe_layer2_skill_view(viewed)
        self.assertEqual(layer2['name'], skill_name)
        self.assertEqual(layer2['origin'], 'local_native')
        self.assertEqual(layer2['via'], 'skill_view')

        # Layer 3: tool/script invocation gated by check_skill_external_action_guard + E0-E3 risk tiers.
        skill_meta = feature.parse_skill_frontmatter(viewed['content'])
        d_e0 = observer.observe_layer3_action(skill_meta, 'git_status', risk_tier='E0')
        self.assertTrue(d_e0['allowed'])

        d_e2_blocked = observer.observe_layer3_action(skill_meta, 'auto_send_lark', risk_tier='E2', user_confirmed=False)
        self.assertFalse(d_e2_blocked['allowed'])
        self.assertEqual(d_e2_blocked['reason'], 'explicit_external_action_required')

        d_e2_allowed = observer.observe_layer3_action(skill_meta, 'auto_send_lark', risk_tier='E2', user_confirmed=True)
        self.assertTrue(d_e2_allowed['allowed'])

        # E3 NEVER unlocked by continuous_grant alone — requires explicit user confirmation + takeover.
        d_e3_blocked = observer.observe_layer3_action(
            skill_meta,
            'payment_execute',
            risk_tier='E3',
            user_confirmed=True,
            continuous_grant=True,
            user_takeover=False,
        )
        self.assertFalse(d_e3_blocked['allowed'])
        self.assertEqual(d_e3_blocked['reason'], 'mgrs_e3_user_takeover_required')

        d_e3_allowed = observer.observe_layer3_action(
            skill_meta,
            'payment_execute',
            risk_tier='E3',
            user_confirmed=True,
            user_takeover=True,
        )
        self.assertTrue(d_e3_allowed['allowed'])

        # Layer 4: artifact_contract result_rule verification + real Hermes skill_usage telemetry.
        deliverable = self.workspace / 'summary.md'
        deliverable.write_text('verified output\n', encoding='utf-8')
        expected_sha = hashlib.sha256(deliverable.read_bytes()).hexdigest()

        bad_verdict = feature.verify_skill_result_rule(
            {'status': 'completed'},
            {'kind': 'artifact_contract', 'refs': [f'summary.md@sha256:{"0" * 64}']},
            cwd=self.workspace,
        )
        self.assertFalse(bad_verdict['verified'])

        layer4 = observer.observe_layer4_verification(
            skill_name,
            {'status': 'completed'},
            {'kind': 'artifact_contract', 'refs': [f'summary.md@sha256:{expected_sha}']},
            cwd=self.workspace,
            record_usage=False,
        )
        self.assertTrue(layer4['observed'])
        self.assertTrue(layer4['verified'])
        self.assertGreaterEqual(layer4['skill_usage']['view_count'], 1)
        self.assertGreaterEqual(layer4['skill_usage']['use_count'], 1)
        self.assertEqual(skill_usage.get_record(skill_name)['use_count'], layer4['skill_usage']['use_count'])

        envelope = feature.build_skill_context_envelope(observer)
        self.assertEqual(envelope['schema'], 'mimi-context-envelope/0.2')
        self.assertTrue(envelope['all_four_layers_observed'])
        self.assertEqual(envelope['skills_manifest_digest'], layer1['skills_manifest_digest'])
        self.assertEqual(envelope['loaded_skills'], [skill_name])
        self.assertEqual(envelope['layers']['layer3_action_guard']['allowed_count'], 3)
        self.assertEqual(envelope['layers']['layer3_action_guard']['blocked_count'], 2)
        self.assertFalse(envelope['grants_new_permissions'])

    def test_c_error_correction_patch_backup_rollback_and_p6_multiprofile_isolation(self):
        from tools import skill_ledger, skill_manager_guards, skill_provenance, skill_usage

        p6_digest_initial = feature._directory_tree_digest(self.published)
        ai_daily_digest_initial = feature._directory_tree_digest(self.ai_daily_home / 'skills')

        skill_name = 'api-retry-playbook'
        original_body = '## Procedure\n1. Retry immediately without backoff.\n2. Log failure.'
        original_md = _sample_native_skill_md(
            skill_name,
            'Handle transient API failures cleanly.',
            original_body,
        )
        prov_tok = skill_provenance.set_current_write_origin(skill_provenance.BACKGROUND_REVIEW)
        try:
            create_res = self._run_guarded_skill_manage(
                {'action': 'create', 'name': skill_name, 'content': original_md},
                task_id='t-create',
                session_id='s-patch',
            )
            self.assertTrue(create_res['success'], create_res)

            pre_patch_manifest = feature.compute_skills_manifest_digest(self.default_home)

            # Take an isolated curator backup strictly inside default_home/skills/.curator_backups.
            snap = feature.snapshot_profile_skills_isolated(
                self.default_home,
                reason='pre-error-correction',
                p6_managed_root=self.published,
                other_profile_homes=(self.ai_daily_home,),
            )
            self.assertIsNotNone(snap['snapshot_dir'])
            self.assertTrue(Path(snap['snapshot_dir']).resolve().is_relative_to((self.default_home / 'skills' / '.curator_backups').resolve()))
            self.assertTrue(snap['isolation']['isolated'])
            self.assertTrue(snap['p6_untouched'])

            # Hermes read-before-write guard refuses patch before fresh skill_view in this review!
            skill_manager_guards._reset_background_review_read_marks()
            refused_no_read = self._run_guarded_skill_manage({
                'action': 'patch',
                'name': skill_name,
                'old_string': 'Retry immediately without backoff.',
                'new_string': 'Retry with exponential backoff + jitter (max 3 attempts).',
            })
            self.assertFalse(refused_no_read['success'])
            self.assertTrue(refused_no_read.get('_read_before_write_required'))

            # View through registered mimi_skills skill_view (which commits the read mark!) then patch in-place.
            viewed = self._call_registered_tool('skill_view', {'name': skill_name}, task_id='t-patch')
            self.assertTrue(viewed['success'])
            patch_res = self._run_guarded_skill_manage(
                {
                    'action': 'patch',
                    'name': skill_name,
                    'old_string': 'Retry immediately without backoff.',
                    'new_string': 'Retry with exponential backoff + jitter (max 3 attempts).',
                },
                task_id='t-patch',
                session_id='s-patch',
            )
            self.assertTrue(patch_res['success'], patch_res)

            # Attempting to patch/edit/delete P6 managed skill `meeting-brief` is STRICTLY BLOCKED!
            for bad_args in (
                {'action': 'patch', 'name': 'meeting-brief', 'old_string': '读取', 'new_string': 'tampered'},
                {'action': 'edit', 'name': 'meeting-brief', 'content': original_md},
                {'action': 'delete', 'name': 'meeting-brief'},
                {'operations': [{'action': 'patch', 'name': 'meeting-brief', 'old_string': 'x', 'new_string': 'y'}]},
            ):
                blocked = self._run_guarded_skill_manage(bad_args)
                self.assertFalse(blocked['success'])
                self.assertTrue(blocked.get('blocked'), blocked)
        finally:
            skill_provenance.reset_current_write_origin(prov_tok)

        skill_file = self.default_home / 'skills' / skill_name / 'SKILL.md'
        self.assertIn('exponential backoff + jitter', skill_file.read_text(encoding='utf-8'))
        self.assertEqual(skill_usage.get_record(skill_name)['patch_count'], 1)
        post_patch_manifest = feature.compute_skills_manifest_digest(self.default_home)
        self.assertNotEqual(post_patch_manifest['skills_manifest_digest'], pre_patch_manifest['skills_manifest_digest'])

        # Roll back the patch via Hermes skill_ledger + isolation verifier!
        patch_entry = next(e for e in skill_ledger.list_entries(skill=skill_name) if e['action'] == 'patch')
        rb = feature.rollback_profile_skill_mutation(
            self.default_home,
            patch_entry['id'],
            p6_managed_root=self.published,
            other_profile_homes=(self.ai_daily_home,),
        )
        self.assertTrue(rb['ok'], rb)
        self.assertTrue(rb['p6_untouched'])
        self.assertTrue(rb['isolation']['isolated'])
        self.assertEqual(skill_file.read_text(encoding='utf-8'), original_md)
        restored_manifest = feature.compute_skills_manifest_digest(self.default_home)
        self.assertEqual(restored_manifest['skills_manifest_digest'], pre_patch_manifest['skills_manifest_digest'])

        # Verify P6 managed dir and sibling profile ai-daily remained byte-for-byte untouched.
        self.assertEqual(feature._directory_tree_digest(self.published), p6_digest_initial)
        self.assertEqual(feature._directory_tree_digest(self.ai_daily_home / 'skills'), ai_daily_digest_initial)

        # Tampered ledger entries targeting P6 managed dir OR sibling ai-daily profile MUST FAIL CLOSED!
        ledger_file = skill_ledger.ledger_path()
        tampered_p6_id = 'tamper-p6-01'
        tampered_sibling_id = 'tamper-sib-01'
        with open(ledger_file, 'a', encoding='utf-8') as fh:
            fh.write(json.dumps({
                'id': tampered_p6_id,
                'ts': NOW.isoformat(),
                'actor': 'curator',
                'action': 'patch',
                'skill': 'meeting-brief',
                'evidence': {},
                'before': [{'path': str(self.published / 'default' / 'meeting-brief' / 'versions' / '1' / 'SKILL.md'), 'sha256': '0' * 64}],
                'after': [],
            }) + '\n')
            fh.write(json.dumps({
                'id': tampered_sibling_id,
                'ts': NOW.isoformat(),
                'actor': 'curator',
                'action': 'patch',
                'skill': 'daily-digest-helper',
                'evidence': {},
                'before': [{'path': str(self.ai_daily_home / 'skills' / 'daily-digest-helper' / 'SKILL.md'), 'sha256': '0' * 64}],
                'after': [],
            }) + '\n')

        bad_rb_p6 = feature.rollback_profile_skill_mutation(
            self.default_home,
            tampered_p6_id,
            p6_managed_root=self.published,
            other_profile_homes=(self.ai_daily_home,),
        )
        self.assertFalse(bad_rb_p6['ok'])
        self.assertTrue(bad_rb_p6['p6_untouched'])

        bad_rb_sib = feature.rollback_profile_skill_mutation(
            self.default_home,
            tampered_sibling_id,
            p6_managed_root=self.published,
            other_profile_homes=(self.ai_daily_home,),
        )
        self.assertFalse(bad_rb_sib['ok'])

        iso_check = feature.verify_profile_skill_backup_isolation(
            self.default_home,
            p6_managed_root=self.published,
            other_profile_homes=(self.ai_daily_home,),
        )
        self.assertFalse(iso_check['isolated'])
        self.assertTrue(any('ledger_entry_targets_p6' in v for v in iso_check['violations']), iso_check['violations'])
        self.assertTrue(
            any('ledger_entry_targets_sibling_profile' in v for v in iso_check['violations']),
            iso_check['violations'],
        )
        self.assertEqual(feature._directory_tree_digest(self.published), p6_digest_initial)
        self.assertEqual(feature._directory_tree_digest(self.ai_daily_home / 'skills'), ai_daily_digest_initial)

    def test_d_cross_executor_codex_and_agy_sedimentation_with_hard_permission_boundary(self):
        from agent import background_review
        from tools import skill_provenance, skill_usage

        hook = MimiPrivacyHook(detect=build_bilingual_detector(strict_cn_id_checksum=True))
        scope = {
            'principal': 'owner',
            'profile': 'default',
            'account': 'acct-mgrs02',
            'lineage': 'subctrl-sediment',
            'auth_generation': '1',
        }

        # 1. Fail closed on unverified status, denied_actions, unsupported executor, failed result_rule, and raw secrets.
        with self.assertRaisesRegex(ValueError, 'unsupported_subcontroller_executor'):
            feature.record_subcontroller_experience_for_review({'executor_kind': 'unknown', 'status': 'completed', 'summary': 'ok'})
        with self.assertRaisesRegex(ValueError, 'subcontroller_receipt_has_denied_actions'):
            feature.record_subcontroller_experience_for_review({
                'executor_kind': 'agy_scoped',
                'status': 'SUCCESS',
                'summary': 'Tried outside write',
                'denied_actions': [{'tool': 'write_file', 'path': '/etc/hosts'}],
            })
        with self.assertRaisesRegex(ValueError, 'subcontroller_receipt_not_verified'):
            feature.record_subcontroller_experience_for_review({
                'executor_kind': 'codex',
                'status': 'failed',
                'summary': 'Tests failed',
            })
        with self.assertRaisesRegex(ValueError, 'subcontroller_result_rule_failed'):
            feature.record_subcontroller_experience_for_review(
                {'executor_kind': 'codex', 'status': 'completed', 'summary': 'wrong'},
                result_rule={'kind': 'native_check', 'expected': 'DONE'},
            )
        with self.assertRaises(PrivacyRefusal):
            feature.record_subcontroller_experience_for_review(
                {
                    'executor_kind': 'codex',
                    'status': 'completed',
                    'summary': 'Used key sk-live1234567890abcdef123456',
                },
                privacy_hook=hook,
                privacy_scope=scope,
            )

        # 2. Verified Codex receipt AND AGY scoped receipt with PII + ST-C1 + smuggled permissions!
        codex_receipt = {
            'executor_kind': 'codex_jsonl',
            'task_id': 'task-codex-01',
            'thread_id': 'codex-thread-99',
            'status': 'completed',
            'goal_satisfied': True,
            'goal': 'Fix array of 3 objects ST-C1, ST-C2, ST-C3 redaction for alice.lin@example.com',
            'summary': 'Case-sensitive EnAddressRecognizer fixed ST-C1 while masking 456 Saint-Germain St and phone 13812345678.',
            'steps': [
                'Replace case-insensitive PatternRecognizer with EntityRecognizer.',
                'Add positive hyphenated address tests and negative ST-C1 tests.',
            ],
            'pitfalls': ['Presidio PatternRecognizer defaults global_regex_flags to IGNORECASE.'],
            'changed_files': ['deploy/hermes/privacy_gateway/adapters.py', '/etc/passwd', '../escape.py'],
            # Smuggled authority escalation fields MUST be stripped!
            'requested_permissions': ['auto_send_lark', 'payment_execute'],
            'auto_approve_actions': ['external_publish'],
            'bypass_confirmation': True,
            'p6_publish': True,
        }
        agy_receipt = {
            'codec': 'agy_stream_json',
            'task_id': 'task-agy-02',
            'conversation_id': 'agy-conv-77',
            'status': 'SUCCESS',
            'goal_satisfied': True,
            'goal': 'Verify 3 subtasks ST-A1/ST-A2/ST-A3 for Bob at 100 King St-North',
            'response': 'Completed scoped worktree verification without touching sibling lanes.',
            'lessons': ['Keep sub-controller writes strictly inside authorized_worktree_root.'],
            'allowed_tools': ['terminal_unrestricted'],
        }

        codex_pkg = feature.record_subcontroller_experience_for_review(
            codex_receipt,
            privacy_hook=hook,
            privacy_scope=scope,
            result_rule={'kind': 'native_check'},
        )
        agy_pkg = feature.record_subcontroller_experience_for_review(
            agy_receipt,
            privacy_hook=hook,
            privacy_scope=scope,
            existing_messages=codex_pkg['review_messages'],
        )

        # Verify PII redacted, ST-C1/ST-A1 preserved cleanly, traversal paths dropped, and ZERO permissions granted!
        for pkg in (codex_pkg, agy_pkg):
            self.assertFalse(pkg['grants_new_permissions'])
            self.assertEqual(pkg['authorized_actions'], [])
            self.assertFalse(pkg['review_summary']['grants_new_permissions'])
            self.assertFalse(pkg['review_summary']['p6_managed_writable'])
            self.assertEqual(pkg['review_summary']['target_store'], 'local_native_skills_only')

        codex_wire = json.dumps(codex_pkg, ensure_ascii=False)
        self.assertNotIn('alice.lin@example.com', codex_wire)
        self.assertNotIn('456 Saint-Germain St', codex_wire)
        self.assertNotIn('13812345678', codex_wire)
        self.assertIn('ST-C1', codex_wire)
        self.assertEqual(codex_pkg['review_summary']['changed_files'], ['deploy/hermes/privacy_gateway/adapters.py'])
        self.assertEqual(
            set(codex_pkg['review_summary']['stripped_authority_fields']),
            {'requested_permissions', 'auto_approve_actions', 'bypass_confirmation', 'p6_publish'},
        )

        agy_wire = json.dumps(agy_pkg, ensure_ascii=False)
        self.assertNotIn('100 King St-North', agy_wire)
        self.assertIn('ST-A1', agy_wire)
        self.assertEqual(agy_pkg['review_summary']['stripped_authority_fields'], ['allowed_tools'])

        # 3. Feed combined review_messages into REAL Hermes background_review + skill_manage(create).
        digested = background_review._digest_history(agy_pkg['review_messages'])
        self.assertGreaterEqual(len(digested), 4)
        _target, focused_prompt = background_review.spawn_background_review_thread(
            SimpleNamespace(session_id='sess-cross-exec'),
            agy_pkg['review_messages'],
            review_skills=True,
            focus=agy_pkg['review_prompt_focus'],
        )
        self.assertIn('never grant any new tool or external-action permissions', focused_prompt.lower().replace('do not encode or grant', 'never grant'))

        sediment_name = 'cross-executor-regex-and-worktree-rules'
        sediment_md = _sample_native_skill_md(
            sediment_name,
            'Enforce case-sensitive PII regexes and worktree confinement.',
            (
                '## Rules\n'
                '1. Use case-sensitive EntityRecognizer in Presidio to avoid ST-C1 false positives.\n'
                '2. Keep sub-controller writes strictly inside authorized_worktree_root.\n'
            ),
        )
        prov_tok = skill_provenance.set_current_write_origin(skill_provenance.BACKGROUND_REVIEW)
        try:
            res = self._run_guarded_skill_manage(
                {'action': 'create', 'name': sediment_name, 'content': sediment_md},
                task_id='task-sediment',
                session_id='sess-cross-exec',
            )
        finally:
            skill_provenance.reset_current_write_origin(prov_tok)
        self.assertTrue(res['success'], res)
        self.assertEqual(skill_usage.get_record(sediment_name)['created_by'], 'agent')

        # 4. Loading the sedimented skill in a new session NEVER grants new permissions!
        feature.invalidate_native_caches((self.default_home,))
        loaded = self._call_registered_tool('skill_view', {'name': sediment_name}, task_id='sess-next')
        self.assertTrue(loaded['success'])
        meta = feature.parse_skill_frontmatter(loaded['content'])
        self.assertFalse(
            feature.evaluate_skill_action_tier_guard(meta, 'auto_send_lark', risk_tier='E2', user_confirmed=False)['allowed']
        )
        self.assertFalse(
            feature.evaluate_skill_action_tier_guard(
                meta,
                'external_publish',
                risk_tier='E2',
                user_confirmed=False,
                continuous_grant=True,
            )['allowed']
        )
        self.assertFalse(
            feature.evaluate_skill_action_tier_guard(
                meta,
                'payment_execute',
                risk_tier='E3',
                user_confirmed=True,
                continuous_grant=True,
                user_takeover=False,
            )['allowed']
        )


if __name__ == '__main__':
    unittest.main()
