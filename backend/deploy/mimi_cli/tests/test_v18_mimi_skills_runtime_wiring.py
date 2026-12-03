"""Runtime coverage for MGRS 0.2 continuous learning config projection and skill write guards."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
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

from deploy.mimi_cli.mimi_onboarding import (  # noqa: E402
    FirstRunFlow,
    Onboarding,
    normalize_local_continuous_learning_config,
)
from deploy.mimi_cli.mimi_product_runtime import (  # noqa: E402
    ProductRuntime,
    project_continuous_learning_config,
    project_orchestration_config,
)


class TestMimiSkillsRuntimeContinuousLearning(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='mimi-skills-rt-')
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.root.chmod(0o700)

    def test_onboarding_and_first_run_explicit_local_continuous_learning_toggle(self):
        (self.root / 'authority').mkdir(mode=0o700)
        (self.root / 'mimi-setup.json').write_text('{}\n', encoding='utf-8')
        cfg_path = self.root / 'config.json'
        cfg_path.write_text(
            json.dumps({'version': 1, 'model': '', 'provider': '', 'provider_key_file': '', 'workspace': '', 'kernel_commit': 'pin'}),
            encoding='utf-8',
        )
        cfg_path.chmod(0o600)

        ob = Onboarding(self.root, cfg_path)
        default_policy = ob.get_local_continuous_learning()
        self.assertFalse(default_policy['enabled'])
        self.assertFalse(default_policy['curator_enabled'])
        self.assertEqual(default_policy['defer'], 'auto')
        self.assertEqual(default_policy['creation_nudge_interval'], 0)
        self.assertFalse(default_policy['grants_new_permissions'])

        enabled_policy = ob.set_local_continuous_learning(
            enabled=True,
            defer='auto',
            curator_enabled=True,
            creation_nudge_interval=8,
            granted_by='owner',
        )
        self.assertTrue(enabled_policy['enabled'])
        self.assertEqual(enabled_policy['defer'], 'auto')
        self.assertTrue(enabled_policy['curator_enabled'])
        self.assertEqual(enabled_policy['creation_nudge_interval'], 8)
        self.assertFalse(enabled_policy['grants_new_permissions'])
        self.assertEqual(cfg_path.stat().st_mode & 0o077, 0)
        self.assertEqual(ob.get_local_continuous_learning()['creation_nudge_interval'], 8)

        disabled_policy = ob.set_local_continuous_learning(enabled=False)
        self.assertFalse(disabled_policy['enabled'])
        self.assertFalse(disabled_policy['curator_enabled'])
        self.assertEqual(disabled_policy['creation_nudge_interval'], 0)

        # Reject permission elevation or invalid config shapes
        with self.assertRaisesRegex(ValueError, 'continuous_learning_cannot_grant_permissions'):
            normalize_local_continuous_learning_config({'enabled': True, 'grants_new_permissions': True})
        with self.assertRaisesRegex(ValueError, 'local_continuous_learning_invalid_defer'):
            normalize_local_continuous_learning_config({'enabled': True, 'defer': 'sometimes'})
        with self.assertRaisesRegex(ValueError, 'local_continuous_learning_invalid_nudge_interval'):
            normalize_local_continuous_learning_config({'enabled': True, 'creation_nudge_interval': -1})
        with self.assertRaisesRegex(ValueError, 'local_continuous_learning_invalid_scope'):
            normalize_local_continuous_learning_config({'enabled': True, 'grant_scope': 'p6_managed'})

        # FirstRunFlow carries the same explicit toggle state
        fr_root = self.root / 'first-run'
        flow = FirstRunFlow(fr_root)
        self.assertFalse(flow.get_local_continuous_learning()['enabled'])
        flow.set_local_continuous_learning(enabled=True, defer='auto', creation_nudge_interval=12)
        reloaded = FirstRunFlow(fr_root)
        pol = reloaded.get_local_continuous_learning()
        self.assertTrue(pol['enabled'])
        self.assertEqual(pol['defer'], 'auto')
        self.assertTrue(pol['curator_enabled'])
        self.assertEqual(pol['creation_nudge_interval'], 12)
        self.assertFalse(pol['grants_new_permissions'])

    def test_project_continuous_learning_config_maps_to_real_hermes_native_readers(self):
        from agent import background_review, curator, review_idle_queue
        from hermes_constants import reset_hermes_home_override, set_hermes_home_override

        home = self.root / 'hermes-home'
        home.mkdir(mode=0o700)
        workspace = self.root / 'ws'
        workspace.mkdir()

        # Enabled projection
        proj = {'skills': {'external_dirs': ['/tmp/example-ext']}}
        project_orchestration_config(proj, workspace)
        project_continuous_learning_config(
            proj,
            {
                'local_continuous_learning': {
                    'enabled': True,
                    'defer': 'auto',
                    'curator_enabled': True,
                    'creation_nudge_interval': 7,
                }
            },
        )
        self.assertEqual(proj['auxiliary']['background_review']['enabled'], True)
        self.assertEqual(proj['auxiliary']['background_review']['defer'], 'auto')
        self.assertEqual(proj['curator']['enabled'], True)
        self.assertEqual(proj['skills']['creation_nudge_interval'], 7)
        self.assertEqual(proj['skills']['external_dirs'], ['/tmp/example-ext'])
        self.assertIn('skills', proj['platform_toolsets']['api_server'])
        self.assertIn('mimi_orchestration', proj['platform_toolsets']['api_server'])
        self.assertNotIn('skill_manage', proj.get('toolsets', []))

        (home / 'config.yaml').write_text(yaml.safe_dump(proj, sort_keys=False), encoding='utf-8')
        token = set_hermes_home_override(home)
        try:
            enabled, task_cfg = background_review.load_background_review_settings()
            self.assertTrue(enabled)
            self.assertEqual(review_idle_queue.defer_mode(task_cfg), 'auto')
            self.assertTrue(curator.is_enabled())
        finally:
            reset_hermes_home_override(token)

        # Disabled projection flips Hermes native readers OFF
        project_continuous_learning_config(proj, {'local_continuous_learning': {'enabled': False}})
        self.assertFalse(proj['auxiliary']['background_review']['enabled'])
        self.assertEqual(proj['auxiliary']['background_review']['defer'], 'auto')
        self.assertFalse(proj['curator']['enabled'])
        self.assertEqual(proj['skills']['creation_nudge_interval'], 0)
        # skills toolset remains available for read/explicit use under guard_skill_write
        self.assertIn('skills', proj['platform_toolsets']['api_server'])

        (home / 'config.yaml').write_text(yaml.safe_dump(proj, sort_keys=False), encoding='utf-8')
        token = set_hermes_home_override(home)
        try:
            enabled, task_cfg = background_review.load_background_review_settings()
            self.assertFalse(enabled)
            self.assertEqual(review_idle_queue.defer_mode(task_cfg), 'auto')
            self.assertFalse(curator.is_enabled())
        finally:
            reset_hermes_home_override(token)

    def test_product_runtime_projects_local_continuous_learning_into_both_profiles(self):
        import assisthub_core.server as core_server
        from deploy.mimi_cli.native_prepare import COMMIT
        from deploy.mimi_cli.tests.test_iphone_window_turn_scope import write_owned_kernel
        from unittest.mock import patch

        state = self.root / 'product-state'
        state.mkdir(mode=0o700)
        (state / 'mimi-setup.json').write_text(
            json.dumps({'version': 1, 'kernel_commit': COMMIT, 'frontend_root': str(state)}) + '\n',
            encoding='utf-8',
        )
        (state / 'mimi-setup.json').chmod(0o600)
        old_cwd = os.getcwd()
        os.chdir(_REPO_ROOT)
        try:
            kernel = write_owned_kernel(state)
        finally:
            os.chdir(old_cwd)
        (kernel / 'run_agent.py').touch()
        (state / 'native-tools').mkdir()
        (state / 'native-tools' / 'native-prepared.json').write_text('{}', encoding='utf-8')
        auth = state / 'authority'
        auth.mkdir(mode=0o700)
        for name in ('native-bearer', 'issuer.key', 'local-password'):
            p = auth / name
            p.write_text('fixture-only-' * 4, encoding='utf-8')
            p.chmod(0o600)
        key = state / 'provider-key'
        key.write_text('fixture-only-provider-key', encoding='utf-8')
        key.chmod(0o600)
        cfg_path = state / 'product.json'
        cfg_path.write_text(
            json.dumps({
                'version': 1,
                'kernel_commit': COMMIT,
                'provider': 'openai',
                'model': 'fixture-model',
                'provider_key_file': str(key),
                'workspace': str(state),
                'local_continuous_learning': {
                    'enabled': True,
                    'defer': 'auto',
                    'curator_enabled': True,
                    'creation_nudge_interval': 9,
                },
            }),
            encoding='utf-8',
        )
        cfg_path.chmod(0o600)

        product = ProductRuntime(state, state, cfg_path)

        class _StopAtCore(Exception):
            pass

        def _fake_core(*_args, **_kwargs):
            raise _StopAtCore()

        with patch.object(core_server, 'CoreServer', _fake_core):
            with self.assertRaises(_StopAtCore):
                product.start()

        for profile_cfg in (
            state / 'hermes-home' / 'config.yaml',
            state / 'hermes-home' / 'profiles' / 'ai-daily' / 'config.yaml',
        ):
            loaded = yaml.safe_load(profile_cfg.read_text(encoding='utf-8'))
            self.assertTrue(loaded['auxiliary']['background_review']['enabled'])
            self.assertEqual(loaded['auxiliary']['background_review']['defer'], 'auto')
            self.assertTrue(loaded['curator']['enabled'])
            self.assertEqual(loaded['skills']['creation_nudge_interval'], 9)


if __name__ == '__main__':
    unittest.main()
