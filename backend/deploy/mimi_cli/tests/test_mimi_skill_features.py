"""Tests for SEAM-04 Skill 3-tier discovery/loading, external-action guard, and disabled MCP/skill non-execution."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from assisthub_core.tools.authority import AuthorityDenied


class Seam04SkillAndDisabledTests(unittest.TestCase):
    def _make_skill(self, root: Path, name: str, *, safety_flags=('no_default_external_send',)):
        skill_dir = root / name
        (skill_dir / 'scripts').mkdir(parents=True)
        (skill_dir / 'references').mkdir(parents=True)
        flags_yaml = ', '.join(safety_flags)
        (skill_dir / 'SKILL.md').write_text(
            f"---\n"
            f"name: {name}\n"
            f"description: Test skill {name}\n"
            f"triggers: [analyze, intake]\n"
            f"safety_flags: [{flags_yaml}]\n"
            f"---\n\n"
            f"# {name}\n\n"
            f"Full Tier 2 instructions for {name}.\n",
            encoding='utf-8',
        )
        (skill_dir / 'scripts' / 'run.py').write_text('print("tier3 script")\n', encoding='utf-8')
        (skill_dir / 'references' / 'guide.md').write_text('# Tier 3 Reference\n', encoding='utf-8')
        return skill_dir

    def test_skill_3_tier_discovery_and_on_demand_loading(self):
        from deploy.mimi_cli.mimi_skill_features import (
            discover_skills_tier1,
            load_skill_tier2,
            load_skill_tier3_resource,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            s1 = self._make_skill(root, 'video-analysis')
            self._make_skill(root, 'link-intake')

            # Tier 1: frontmatter only, no instructions/scripts/references loaded
            tier1 = discover_skills_tier1([root], disabled_skills={'link-intake'})
            self.assertEqual([item['name'] for item in tier1], ['link-intake', 'video-analysis'])
            by_name = {item['name']: item for item in tier1}
            self.assertEqual(by_name['video-analysis']['tier_loaded'], 1)
            self.assertTrue(by_name['video-analysis']['enabled'])
            self.assertFalse(by_name['link-intake']['enabled'])
            self.assertNotIn('instructions', by_name['video-analysis'])
            self.assertEqual(by_name['video-analysis']['triggers'], ['analyze', 'intake'])
            self.assertEqual(by_name['video-analysis']['safety_flags'], ['no_default_external_send'])

            # Tier 2: SKILL.md instructions loaded on demand upon invocation
            tier2 = load_skill_tier2('video-analysis', skill_roots=[root])
            self.assertEqual(tier2['tier_loaded'], 2)
            self.assertIn('Full Tier 2 instructions for video-analysis', tier2['instructions'])

            # Tier 3: scripts/ and references/ loaded only on execution
            tier3_script = load_skill_tier3_resource(s1, 'scripts/run.py')
            self.assertEqual(tier3_script['tier_loaded'], 3)
            self.assertIn('tier3 script', tier3_script['content'])

            tier3_ref = load_skill_tier3_resource(s1, 'references/guide.md')
            self.assertEqual(tier3_ref['tier_loaded'], 3)
            self.assertIn('Tier 3 Reference', tier3_ref['content'])

            # Path traversal and non-tier3 directories are blocked
            with self.assertRaises(ValueError):
                load_skill_tier3_resource(s1, '../video-analysis/SKILL.md')
            with self.assertRaises(ValueError):
                load_skill_tier3_resource(s1, 'SKILL.md')

    def test_disabled_skill_rejected_before_loading(self):
        from deploy.mimi_cli.mimi_skill_features import (
            load_skill_tier2,
            load_skill_tier3_resource,
            set_disabled_skills,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            s1 = self._make_skill(root, 'video-analysis')
            set_disabled_skills(['video-analysis'])
            try:
                with self.assertRaisesRegex(PermissionError, 'skill_disabled'):
                    load_skill_tier2('video-analysis', skill_roots=[root])
                with self.assertRaisesRegex(PermissionError, 'skill_disabled'):
                    load_skill_tier3_resource(s1, 'scripts/run.py')
            finally:
                set_disabled_skills([])

    def test_s01_s02_external_action_guard_blocks_default_sends(self):
        from deploy.mimi_cli.mimi_skill_features import check_skill_external_action_guard

        meta = {'name': 'video-analysis', 'safety_flags': ['no_default_external_send']}
        blocked_gh = check_skill_external_action_guard(meta, 'auto_send_private_github', user_confirmed=False)
        self.assertEqual(blocked_gh['action'], 'block')
        blocked_lark = check_skill_external_action_guard(meta, 'auto_send_lark', user_confirmed=False)
        self.assertEqual(blocked_lark['action'], 'block')
        self.assertIsNone(check_skill_external_action_guard(meta, 'auto_send_lark', user_confirmed=True))

    def test_disabled_mcp_tool_rejects_before_transport(self):
        from deploy.mimi_cli import native_mcp_authority as auth

        authority = SimpleNamespace(require=lambda *a, **kw: None)
        ref = 'principal:default'
        handle = auth.install(authority, lambda: ref, {('wecom', 'send'): ('wecom', 'send')})
        self.addCleanup(auth.uninstall, handle)
        self.addCleanup(auth.set_disabled_capabilities, servers=(), tools=())

        auth.set_disabled_capabilities(servers=('wecom',))
        with patch.object(authority, 'require', side_effect=AssertionError('must not reach authority/transport')):
            with self.assertRaisesRegex(AuthorityDenied, 'capability_disabled'):
                auth.require('wecom', 'send')
            with self.assertRaisesRegex(AuthorityDenied, 'capability_disabled'):
                asyncio.run(auth.require_async('wecom', 'send'))
