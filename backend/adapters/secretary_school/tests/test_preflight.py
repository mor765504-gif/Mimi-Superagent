"""Exercise the offline checker, including its fail-closed release boundary."""
import importlib.util
import copy
import contextlib
import io
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / 'preflight.py'
REPO = SCRIPT.parents[2]
TOOLS = ['enroll_learning_book', 'study_book', 'get_learning_progress',
         'query_learned_material', 'manage_learning', 'search_moodle', 'read_moodle',
         'get_moodle_assignment_bundle', 'get_moodle_changes']
RUNTIME = ['runtime.school_ingress_native', 'runtime.authenticated_turn_bridge',
           'runtime.p2_runner', 'runtime.p6_publisher_discovery',
           'runtime.persona_school_mapping', 'runtime.service_identity_and_socket_acl']


class SchoolAllowlistTests(unittest.TestCase):
    """Both release include lists retain the existing optional-entry policy."""
    def setUp(self):
        from adapters.secretary_school import preflight
        self.checker = preflight
        self.config = json.loads((REPO / 'deploy/hermes/secretary-school/config.sample.yaml').read_text())

    def check_include(self, include):
        self.config['mcp_servers']['secretary-school']['tools'] = {'include': include}
        return self.checker.school_mcp_allowlist(self.config)

    def test_accepts_exact_five_or_nine_tools_in_any_order(self):
        for tools in (TOOLS[:5], TOOLS):
            for include in (tools, list(reversed(tools))):
                with self.subTest(include=include):
                    self.assertTrue(self.check_include(include))

    def test_rejects_partial_duplicate_extra_and_malformed_includes(self):
        invalid = [[], TOOLS[:4], *[TOOLS[:size] for size in (6, 7, 8)],
                   TOOLS[:5] + ['export_moodle_materials'],
                   'study_book', tuple(TOOLS), None, TOOLS[:-1] + [{}]]
        for tools in (TOOLS[:5], TOOLS):
            invalid.extend([tools + ['arbitrary'], tools + [tools[0]],
                            tools[:-1] + [tools[0]], tools[:-1] + ['arbitrary']])
        for include in invalid:
            with self.subTest(include=include):
                self.assertFalse(self.check_include(include))
        for tools in (TOOLS[:5], TOOLS):
            self.check_include(tools)
            self.config['mcp_servers']['secretary-school']['tools']['exclude'] = ['study_book']
            self.assertFalse(self.checker.school_mcp_allowlist(self.config))

    def test_conditional_and_pre_staged_toolsets_for_both_include_lists(self):
        sample = copy.deepcopy(self.config)
        for tools in (TOOLS[:5], TOOLS):
            for multimodal in ('absent', False, True):
                for moodle in ('absent', False, True):
                    for staged in (False, True):
                        with self.subTest(size=len(tools), multimodal=multimodal,
                                          moodle=moodle, staged=staged):
                            self.config = copy.deepcopy(sample)
                            servers = self.config['mcp_servers']
                            for name, state in (('multimodal', multimodal), ('moodle-core', moodle)):
                                if state == 'absent':
                                    del servers[name]
                                else:
                                    servers[name]['enabled'] = state
                            expected = self.checker.RESEARCH_TOOLSETS + (
                                ['mcp-multimodal'] if multimodal is True or staged else []) + (
                                ['mcp-moodle-core'] if moodle is True else [])
                            self.config['platform_toolsets'] = {
                                surface: list(expected) for surface in ('cli', 'feishu')}
                            self.assertTrue(self.check_include(tools))
                            self.config['platform_toolsets']['cli'].append('terminal')
                            self.assertFalse(self.checker.school_mcp_allowlist(self.config))

    def test_moodle_toolset_is_required_only_for_active_entry(self):
        for tools in (TOOLS[:5], TOOLS):
            for enabled in (False, True):
                self.config['mcp_servers']['moodle-core']['enabled'] = enabled
                for surface in ('cli', 'feishu'):
                    self.config['platform_toolsets'][surface] = self.checker.RESEARCH_TOOLSETS + (
                        [] if enabled else ['mcp-moodle-core'])
                with self.subTest(size=len(tools), enabled=enabled):
                    self.assertFalse(self.check_include(tools))

    def test_enabled_optional_entries_keep_exact_tools_and_launch_policy(self):
        sample = copy.deepcopy(self.config)
        for tools in (TOOLS[:5], TOOLS):
            self.config = copy.deepcopy(sample)
            for name in ('multimodal', 'moodle-core'):
                self.config['mcp_servers'][name]['enabled'] = True
            for surface in ('cli', 'feishu'):
                self.config['platform_toolsets'][surface] = self.checker.RESEARCH_TOOLSETS + [
                    'mcp-multimodal', 'mcp-moodle-core']
            self.assertTrue(self.check_include(tools))
            for name in ('multimodal', 'moodle-core'):
                saved = copy.deepcopy(self.config['mcp_servers'][name])
                mutations = [lambda e: e['tools']['include'].append('arbitrary'),
                             lambda e: e['tools']['include'].append(e['tools']['include'][0]),
                             lambda e: e['tools'].update(exclude=['inspect_media']),
                             lambda e: e.update(args=['-m', 'arbitrary'])]
                if name == 'moodle-core':
                    mutations += [lambda e: e.update(command='/synthetic/other-python'),
                                  lambda e: e.update(timeout=179),
                                  lambda e: e['env'].update(ASSISTHUB_CORE_SOCKET='/synthetic/other.sock'),
                                  lambda e: e['env'].update(UNTRUSTED='synthetic')]
                for mutate in mutations:
                    self.config['mcp_servers'][name] = copy.deepcopy(saved)
                    mutate(self.config['mcp_servers'][name])
                    with self.subTest(size=len(tools), name=name, mutate=mutate):
                        self.assertFalse(self.checker.school_mcp_allowlist(self.config))
                self.config['mcp_servers'][name] = saved


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(SCRIPT.is_file(), 'read-only preflight implementation is missing')
        spec = importlib.util.spec_from_file_location('school_preflight_test', SCRIPT)
        self.checker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.checker)
        self.temp = tempfile.TemporaryDirectory(dir=os.path.realpath('/tmp'))  # /private/tmp on macOS
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.home = self.base / 'account'
        self.profile = self.home / 'hermes'
        self.profile.mkdir(parents=True, mode=0o700)
        self.home.chmod(0o700)
        self.release = self.base / 'release'
        # Distinct configured interpreter: package checks must not be satisfied
        # accidentally by this test runner's globally installed pypdf.
        self.interpreter = self.base / 'venv/bin/python'
        self.interpreter.parent.mkdir(parents=True)
        self.interpreter.write_text('#!/bin/sh\nexit 99\n')
        self.interpreter.chmod(0o755)
        for name in ('adapters/secretary_school/mcp_server.py',
                     'core/assisthub_core/core_protocol.py', 'pypdf/__init__.py'):
            target = self.release / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('# Never imported or executed.\n')
        self.source = self.base / 'hermes-source'
        for name in ('gateway/config.py', 'gateway/slash_access.py',
                     'hermes_cli/plugins.py', 'tools/mcp_tool.py'):
            target = self.source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('# Source layout fixture only.\n')
        plugin = self.profile / 'plugins/school_ingress'
        plugin.mkdir(parents=True)
        (plugin / '__init__.py').write_text('def register(ctx):\n    raise RuntimeError("never execute plugins")\n')
        (plugin / 'plugin.yaml').write_text('{"name":"school_ingress"}')
        persona = self.profile / 'plugins/mimi_tavern'
        persona.mkdir()
        (persona / '__init__.py').write_text('def register(ctx):\n    raise RuntimeError("not imported")\n')
        (persona / 'plugin.yaml').write_text('{"name":"mimi_tavern"}')
        web = self.profile / 'plugins/openrouter_web'
        web.mkdir()
        (web / '__init__.py').write_text('def register(ctx):\n    raise RuntimeError("not imported")\n')
        (web / 'plugin.yaml').write_text('{"name":"openrouter_web"}')
        self.protected = Path('/usr')
        # A root-owned system directory with no group/world write bit stands in for the
        # publisher root; /usr/share is group-writable on some CI runners.
        self.publish_root = next(p for p in map(Path, ('/usr/share', '/usr/lib', '/usr', '/'))
                                 if p.stat().st_uid == 0 and not p.stat().st_mode & 0o022)
        publisher = pwd.getpwuid(self.publish_root.stat().st_uid)
        self.env = {
            'FEISHU_APP_ID': 'secret-app-marker', 'FEISHU_APP_SECRET': 'secret-token-marker',
            'FEISHU_DOMAIN': 'lark', 'FEISHU_CONNECTION_MODE': 'websocket',
            'FEISHU_GROUP_POLICY': 'disabled', 'FEISHU_REACTIONS': 'false',
            'FEISHU_ALLOW_BOTS': 'none',
            'OPENROUTER_API' + '_KEY': 'secret-openrouter-marker',
            'FEISHU_ALLOWED_USERS': 'ou_fixture', 'FEISHU_HOME_CHANNEL': 'oc_fixture',
            'SCHOOL_OWNER_ID': 'ou_fixture', 'SCHOOL_CHAT_ID': 'oc_fixture',
            'HOME': str(self.home), 'HERMES_HOME': str(self.profile),
            'ASSISTHUB_CORE_SOCKET': '/run/assisthub-core/core.sock',
            'PYTHONDONTWRITEBYTECODE': '1', 'SCHOOL_PUBLISH_ROOT': str(self.publish_root),
            'SCHOOL_PUBLISHER_USER': publisher.pw_name,
            'HERMES_SOURCE_ROOT': str(self.source),
        }
        self.config = json.loads((REPO / 'deploy/hermes/secretary-school/config.sample.yaml').read_text())
        self.config['plugins'] = {'enabled': ['mimi_tavern', 'school_ingress', 'openrouter_web']}
        self.config['plugins']['enabled'].append('mimi_capabilities')
        capability=self.profile/'plugins/mimi_capabilities';capability.mkdir()
        (capability/'__init__.py').write_text('def register(ctx):\n    raise RuntimeError("never imported")\n')
        (capability/'plugin.yaml').write_text('{"name":"mimi_capabilities"}')
        self.config['context'] = {'engine': 'mimi_tavern'}
        self.config['model'] = {'default': 'deepseek/deepseek-v4-flash', 'provider': 'openrouter'}
        self.config['mcp_servers']['research-export']['env']['RESEARCH_EXPORT_HOME'] = str(self.profile)
        self.config['platforms']['feishu']['extra']['default_group_policy'] = 'disabled'
        self.config['mcp_servers']['secretary-school'].update({
            'command': str(self.interpreter),
            'args': ['-m','adapters.secretary_school.mcp_server'],
            'env': {'PYTHONPATH': str(self.release) + ':' + str(self.release / 'core'),
                    'ASSISTHUB_CORE_SOCKET': self.env['ASSISTHUB_CORE_SOCKET'],
                    'PYTHONDONTWRITEBYTECODE': '1'},
        })
        (self.profile / 'ROLE.md').write_text('# Isolated school role.\n')
        self.save()

    def save(self):
        (self.profile / 'config.yaml').write_text(json.dumps(self.config))
        (self.profile / 'config.yaml').chmod(0o600)
        (self.profile / '.env').write_text(''.join(k + '=' + v + '\n' for k, v in self.env.items()))
        (self.profile / '.env').chmod(0o600)

    def checks(self, **kwargs):
        return dict(self.checker.inspect_profile(self.profile, protected_roots=[self.protected], **kwargs))

    def wecom_broker_only(self):
        self.env = {k: v for k, v in self.env.items() if not k.startswith('FEISHU_')}
        self.env.update(ASSISTHUB_WECOM_OWNER_USERID='run-user', SCHOOL_OWNER_ID='run-user',
                        SCHOOL_CHAT_ID='private-chat', SCHOOL_BROKER_SOCKET='/run/school.sock',
                        SCHOOL_TURN_KEY_FILE='/run/school.key')
        self.config['platforms']['wecom'] = {'enabled': False}
        self.config['platform_toolsets']['wecom'] = self.config['platform_toolsets']['feishu']
        self.config['mcp_servers']['secretary-school']['args'] = ['-m', 'adapters.secretary_school.mcp_runtime']
        self.config['mcp_servers']['secretary-school']['env'] = {
            k: self.env[k] for k in ('SCHOOL_OWNER_ID', 'SCHOOL_CHAT_ID', 'SCHOOL_BROKER_SOCKET',
                                     'SCHOOL_TURN_KEY_FILE', 'PYTHONDONTWRITEBYTECODE')}
        self.config['mcp_servers']['secretary-school']['env']['PYTHONPATH'] = str(self.release) + ':' + str(self.release / 'core')
        self.save()

    def test_wecom_owner_bot_needs_no_feishu_credentials(self):
        self.wecom_bot()
        checks = self.checks()
        self.assertEqual([k for k, v in checks.items() if not v],
                         RUNTIME + ['runtime.wecom_environment_file'])
        self.assertNotIn('env.FEISHU_APP_SECRET', checks)
        self.assertTrue(checks['binding.gateway_owner_chat'])

    def test_wecom_rejects_owner_mismatch_or_other_enabled_platform(self):
        self.wecom_bot()
        self.env['SCHOOL_OWNER_ID'] = 'someone'; self.save()
        self.assertFalse(self.checks()['binding.gateway_owner_chat'])
        self.env['SCHOOL_OWNER_ID'] = 'run-user'
        for platform in ('feishu', 'api_server'):
            with self.subTest(platform=platform):
                self.config['platforms'][platform] = {'enabled': True}; self.save()
                self.assertFalse(self.checks()['gateway.wecom_platform'])
                self.config['platforms'][platform] = {'enabled': False}

    def test_wecom_requires_signed_broker_runtime_and_exact_toolsets(self):
        self.wecom_bot()
        self.config['mcp_servers']['secretary-school']['args'] = ['-m', 'adapters.secretary_school.mcp_server']
        self.save()
        self.assertFalse(self.checks()['gateway.signed_broker'])
        self.wecom_bot()
        self.config['platform_toolsets']['wecom'] = ['terminal']; self.save()
        self.assertFalse(self.checks()['mcp.tool_allowlist'])

    def wecom_bot(self):
        self.wecom_broker_only()
        self.config['platforms']['wecom'] = {'enabled': True, 'extra': {
            'dm_policy': 'allowlist', 'allow_from': ['run-user'], 'group_policy': 'disabled'}}
        self.config['display'] = {'platforms': {'wecom': {'tool_progress': 'off'}}}
        self.save()

    def test_dw8_owner_dm_bot(self):
        self.wecom_bot()
        checks = self.checks()
        self.assertTrue(all(v for k, v in checks.items() if not k.startswith('runtime.')), checks)
        # A disabled migration entry must not prevent the old Feishu preflight.

    def test_dw8_disabled_wecom_accepts_feishu_rollback_shape(self):
        self.config['platforms']['wecom'] = {'enabled': False}
        self.save()
        checks = self.checks()
        self.assertEqual([k for k, v in checks.items() if not v], RUNTIME)

    def test_dw8_rejects_other_platforms_and_unsafe_wecom_policy(self):
        for platform in ('feishu', 'lark', 'api_server', 'telegram'):
            with self.subTest(platform=platform):
                self.wecom_bot()
                self.config['platforms'][platform] = {'enabled': True}
                self.save()
                self.assertFalse(self.checks()['gateway.wecom_platform'])
        for field, value in (('dm_policy', 'open'), ('allow_from', ['*']),
                             ('allow_from', ['run-user', 'other']), ('allow_from', []),
                             ('group_policy', 'allowlist'), ('group_policy', 'open')):
            with self.subTest(field=field, value=value):
                self.wecom_bot()
                self.config['platforms']['wecom']['extra'][field] = value
                self.save()
                self.assertFalse(self.checks()['gateway.private_chat_only'])
        for value in ('on', True, False, None):
            self.wecom_bot()
            self.config['display']['platforms']['wecom']['tool_progress'] = value
            self.save()
            self.assertFalse(self.checks()['gateway.tool_progress'])

    def test_wecom_rejects_all_users_config_and_profile_environment_grants(self):
        for path in (('allow_all_users',), ('gateway', 'allow_all_users'),
                     ('platforms', 'wecom', 'allow_all_users')):
            with self.subTest(path=path):
                self.wecom_bot()
                target = self.config
                for key in path[:-1]:
                    target = target.setdefault(key, {})
                target[path[-1]] = True
                self.save()
                self.assertFalse(self.checks()['gateway.private_chat_only'])
        for key in ('GATEWAY_ALLOW_ALL_USERS', 'WECOM_ALLOW_ALL_USERS'):
            with self.subTest(key=key):
                self.wecom_bot()
                self.env[key] = 'yes'
                self.save()
                self.assertFalse(self.checks()['gateway.private_chat_only'])

    def test_separate_systemd_lark_file_without_school_file_acl(self):
        del self.env['FEISHU_APP_ID'];del self.env['FEISHU_APP_SECRET'];self.save()
        path=self.base/'systemd-lark.env'
        path.write_text('FEISHU_APP_ID=synthetic-app\nFEISHU_APP_SECRET=synthetic-secret\n');path.chmod(0o600)
        checks=self.checks(lark_env_file=path)
        self.assertTrue(checks['env.lark_service_file'])
        self.assertTrue(checks['env.FEISHU_APP_ID']);self.assertTrue(checks['env.FEISHU_APP_SECRET'])
        path.write_text('FEISHU_APP_ID=x\nFEISHU_APP_SECRET=y\nSCHOOL_OWNER_ID=forged\n')
        self.assertFalse(self.checks(lark_env_file=path)['env.lark_service_file'])
        path.chmod(0o644)
        self.assertFalse(self.checks(lark_env_file=path)['env.lark_service_file'])

    def cli(self, *args):
        return subprocess.run([sys.executable, '-B', str(SCRIPT), str(self.profile),
                               '--protected-root', str(self.protected), *args],
                              capture_output=True, text=True)

    def test_complete_local_layout_passes_but_runtime_stays_missing(self):
        checks = self.checks()
        self.assertEqual([k for k, v in checks.items() if not v], RUNTIME)
        result = self.cli()
        self.assertEqual(result.returncode, 1)
        self.assertIn('PASS env.FEISHU_APP_SECRET', result.stdout)
        self.assertIn('MISSING runtime.p2_runner', result.stdout)
        self.assertEqual(result.stderr, '')

    def test_missing_env_not_rescued_by_ambient_credentials(self):
        del self.env['FEISHU_APP_SECRET']
        self.save()
        with patch.dict(os.environ, {'FEISHU_APP_SECRET': 'ambient-secret-marker'}):
            self.assertFalse(self.checks()['env.FEISHU_APP_SECRET'])

    def test_empty_placeholder_and_expansion_are_missing(self):
        for value in ('', '__FILL_ME__', '${FEISHU_APP_SECRET}', '$(touch marker)', '<app-secret>'):
            with self.subTest(value=value):
                self.env['FEISHU_APP_SECRET'] = value
                self.save()
                self.assertFalse(self.checks()['env.FEISHU_APP_SECRET'])

    def test_env_shell_syntax_is_never_executed(self):
        marker = self.base / 'injected'
        with (self.profile / '.env').open('a') as stream:
            stream.write('EVIL=$(touch ' + str(marker) + ')\nsource /private/secret-token-marker\n')
        self.assertFalse(self.checks()['env.syntax'])
        self.assertFalse(marker.exists())

    def test_secret_and_exception_paths_never_appear_in_output(self):
        self.config['mcp_servers']['secretary-school']['command'] = '/secret-path-marker/missing'
        self.save()
        result = self.cli('--env-file', '/secret-exception-marker/missing')
        for marker in ('secret-app-marker', 'secret-token-marker', 'secret-path-marker',
                       'secret-exception-marker', 'Traceback'):
            self.assertNotIn(marker, result.stdout + result.stderr)
        self.assertEqual(result.returncode, 1)

    def test_invalid_config_is_redacted_without_traceback(self):
        (self.profile / 'ROLE.md').unlink()
        self.assertFalse(self.checks().get('layout.role', True))
        (self.profile / 'config.yaml').write_text('{"secret-token-marker":')
        result = self.cli()
        self.assertEqual(result.returncode, 1)
        self.assertIn('MISSING config.parse', result.stdout)
        self.assertNotIn('secret-token-marker', result.stdout + result.stderr)
        self.assertNotIn('Traceback', result.stdout + result.stderr)

    def test_yaml_dependency_absent_is_explicit_missing(self):
        (self.profile / 'config.yaml').write_text('plugins:\n  enabled: [school_ingress]\n')
        with patch.dict(sys.modules, {'yaml': None}):
            self.assertFalse(self.checks()['dependency.yaml'])

    def test_checker_is_read_only_and_does_not_import_runtime(self):
        def snapshot():
            return {str(p): (p.read_bytes(), p.stat().st_mtime_ns, p.stat().st_mode)
                    for p in self.base.rglob('*') if p.is_file()}
        before = snapshot()
        with patch('socket.socket', side_effect=AssertionError('network forbidden')), \
             patch('subprocess.Popen', side_effect=AssertionError('execution forbidden')):
            self.checks()
        self.assertEqual(snapshot(), before)

    def test_env_mode_and_symlink_fail_closed(self):
        original = Path.lstat
        def root_owned(node):
            info = original(node)
            if node in (self.profile / '.env', self.profile / 'config.yaml'):
                fields = list(info)
                fields[4] = 0
                return os.stat_result(fields)
            return info
        with patch.object(Path, 'lstat', root_owned):
            self.assertFalse(self.checks()['permissions.env'])
            self.assertFalse(self.checks()['permissions.config'])
        (self.profile / '.env').chmod(0o644)
        self.assertFalse(self.checks()['permissions.env'])
        alternate = self.base / 'private-env'
        (self.profile / '.env').rename(alternate)
        (self.profile / '.env').symlink_to(alternate)
        self.assertFalse(self.checks()['permissions.env'])

    def test_unsafe_profile_permissions_are_missing(self):
        self.profile.chmod(0o777)
        self.assertFalse(self.checks()['permissions.profile'])

    def test_owner_chat_and_profile_home_mismatch(self):
        self.env['FEISHU_ALLOWED_USERS'] = 'ou_someone_else,ou_fixture'
        self.env['FEISHU_HOME_CHANNEL'] = 'oc_elsewhere'
        self.env['HERMES_HOME'] = str(self.base)
        self.save()
        checks = self.checks()
        self.assertFalse(checks['binding.gateway_owner_chat'])
        self.assertFalse(checks['isolation.home'])

    def test_publisher_same_account_or_school_owned_root_rejected(self):
        self.env['SCHOOL_PUBLISHER_USER'] = pwd.getpwuid(os.getuid()).pw_name
        self.env['SCHOOL_PUBLISH_ROOT'] = str(self.base)
        self.save()
        self.assertFalse(self.checks()['isolation.publisher'])
        self.assertFalse(self.checks()['permissions.publish_root'])

    def test_missing_protected_roots_and_writable_protected_root(self):
        self.assertFalse(dict(self.checker.inspect_profile(self.profile))['isolation.protected_roots'])
        self.assertFalse(dict(self.checker.inspect_profile(
            self.profile, protected_roots=[self.base]))['isolation.protected_roots'])
        self.assertFalse(dict(self.checker.inspect_profile(
            self.profile, protected_roots=[self.publish_root]))['isolation.protected_roots'])

    def test_tool_and_skill_bypasses_are_rejected(self):
        self.config['skills']['external_dirs'] = [str(self.base)]
        self.config['skills']['create_dir'] = str(self.base)
        self.config['platform_toolsets']['feishu'].append('terminal')
        self.config['mcp_servers']['scholar-raw']['args'] = ['/tmp/other_server.py']
        self.config['delegation']['child_toolsets'].append('terminal')
        self.config['mcp_servers']['research-export']['env']['RESEARCH_EXPORT_HOME'] = '/var/lib/other-profile'
        self.config['platforms']['feishu']['extra']['allow_admin_from'] = ['ou_fixture']
        self.save()
        checks = self.checks()
        self.assertFalse(checks['skills.mount_policy'])
        self.assertFalse(checks['mcp.tool_allowlist'])
        self.assertFalse(checks['mcp.scholar_raw_launch'])
        self.assertFalse(checks['config.research_delegate'])
        self.assertFalse(checks['mcp.research_export_launch'])
        self.assertFalse(checks['gateway.slash_policy'])
        self.config['platforms']['feishu']['allow_all_users'] = True
        self.save()
        self.assertFalse(self.checks()['gateway.private_chat_only'])

        self.config['platforms']['feishu'].pop('allow_all_users')
        self.config['platforms']['feishu']['extra']['group_rules'] = {
            'oc_group_fixture': {'policy': 'open'}}
        self.save()
        self.assertFalse(self.checks()['gateway.private_chat_only'])
        self.config['platforms']['feishu']['extra'].pop('group_rules')
        self.env['FEISHU_ALLOW_BOTS'] = 'all'
        self.save()
        self.assertFalse(self.checks()['gateway.private_chat_only'])

    def test_exact_builtin_symlink_allowed_wrong_or_extra_skill_rejected(self):
        target=self.release/'deploy/hermes/secretary-school/skills/pdf-to-markdown'
        target.mkdir(parents=True);(target/'SKILL.md').write_text('Trusted release fixture.')
        root=self.profile/'skills';root.mkdir()
        mount=root/'pdf-to-markdown';mount.symlink_to(target,target_is_directory=True)
        original=Path.lstat
        def root_owned_link(node):
            info=original(node)
            if node==mount:
                fields=list(info);fields[4]=0
                return os.stat_result(fields)
            return info
        with patch.object(self.checker,'BUILTIN_PDF_SKILL',target), \
             patch.object(Path,'lstat',root_owned_link), \
             patch.object(Path,'rglob',side_effect=AssertionError('inspect links explicitly')):
            self.assertTrue(self.checks()['skills.mount_policy'])
            mount.unlink();mount.symlink_to(self.release,target_is_directory=True)
            self.assertFalse(self.checks()['skills.mount_policy'])
            mount.unlink();mount.symlink_to(target,target_is_directory=True)
            (root/'meeting-brief').symlink_to(target,target_is_directory=True)
            self.assertFalse(self.checks()['skills.mount_policy'])

    def test_mcp_host_socket_and_static_key_are_forbidden(self):
        self.config['mcp_servers']['secretary-school']['env'].update({
            'ASSISTHUB_CORE_HOST_SOCKET': '/private/host-marker', 'SCHOOL_REQUEST_KEY': 'key-marker'})
        self.save()
        self.assertFalse(self.checks()['mcp.environment'])

    def test_missing_mcp_layout_is_missing_without_import_error(self):
        (self.release / 'core/assisthub_core/core_protocol.py').unlink()
        self.assertFalse(self.checks()['mcp.module_paths'])
        (self.release / 'pypdf/__init__.py').unlink()
        self.assertFalse(self.checks()['dependency.pypdf_layout'])
        self.config['mcp_servers']['secretary-school']['command'] = sys.executable
        self.save()
        output = io.StringIO()
        with patch('os.path.samefile', side_effect=FileNotFoundError('secret-race-marker')), \
             contextlib.redirect_stdout(output):
            code = self.checker.main([str(self.profile), '--protected-root', str(self.protected)])
        self.assertEqual(code, 1)
        self.assertIn('MISSING dependency.pypdf_layout', output.getvalue())
        self.assertIn('MISSING runtime.school_ingress_native', output.getvalue())
        self.assertNotIn('secret-race-marker', output.getvalue())

    def test_plugins_disabled_or_unmounted_are_missing(self):
        self.config['plugins']['disabled'] = ['school_ingress']
        self.save()
        self.assertFalse(self.checks()['plugins.school_ingress_enabled'])
        (self.profile / 'plugins/school_ingress/plugin.yaml').unlink()
        self.assertFalse(self.checks()['plugins.school_ingress_mount'])
        (self.profile / 'plugins/school_ingress/plugin.yaml').write_text('{"name":"school_ingress"}')
        (self.profile / 'plugins/school_ingress/__init__.py').write_text('# No native register hook.\n')
        self.assertFalse(self.checks()['plugins.school_ingress_mount'])

    def test_capability_plugin_required_mounted_and_no_extra_plugins(self):
        plugin=self.profile/'plugins/mimi_capabilities'
        (plugin/'__init__.py').write_text('def register(ctx):\n    pass\n')
        (plugin/'plugin.yaml').write_text('{"name":"mimi_capabilities"}')
        self.save()
        self.assertTrue(self.checks()['plugins.allowlist'])
        self.assertTrue(self.checks()['plugins.mimi_capabilities_enabled'])
        self.assertTrue(self.checks()['plugins.mimi_capabilities_mount'])
        (plugin/'plugin.yaml').unlink();self.assertFalse(self.checks()['plugins.mimi_capabilities_mount'])
        self.config['plugins']['disabled']=['mimi_capabilities'];self.save()
        self.assertFalse(self.checks()['plugins.mimi_capabilities_enabled'])
        self.config['plugins']['enabled'].append('untrusted');self.save()
        self.assertFalse(self.checks()['plugins.allowlist'])

    def test_sample_capability_switch_keeps_memory_off_and_fallback_empty(self):
        sample=json.loads((REPO/'deploy/hermes/secretary-school/config.sample.yaml').read_text())
        self.assertIn('mimi_capabilities',sample['plugins']['enabled'])
        self.assertEqual(sample['delegation']['fallback_providers'],[])
        self.assertEqual(sample['memory']['provider'],'')
        self.config['memory']['provider']='mimi_memory';self.save()
        self.assertFalse(self.checks()['config.no_background_writers'])

    def test_disabled_moodle_example_does_not_expand_school_tool_allowlist(self):
        self.config['mcp_servers']['moodle_gateway']={'enabled':False}
        self.save();self.assertTrue(self.checks()['mcp.tool_allowlist'])
        self.config['mcp_servers']['moodle_gateway']['enabled']=True
        self.save();self.assertFalse(self.checks()['mcp.tool_allowlist'])

    def test_runtime_flags_never_override_missing_and_gateway_stays_disabled(self):
        self.env.update({k.upper().replace('.', '_'): 'true' for k in RUNTIME})
        self.config['platforms']['feishu']['enabled'] = True
        self.save()
        checks = self.checks()
        self.assertTrue(all(not checks[k] for k in RUNTIME))
        self.assertFalse(checks['gateway.disabled_until_wired'])

    DISABLED_CAPABILITY_NAMES = (
        'moodle_gateway', 'grounding', 'search-evidence',
        'official-sources', 'multimodal', 'research-bundle',
    )

    def test_named_disabled_capability_servers_are_allowed(self):
        servers = self.config['mcp_servers']
        for name in self.DISABLED_CAPABILITY_NAMES:
            servers.pop(name, None)
        for name in self.DISABLED_CAPABILITY_NAMES:
            with self.subTest(name=name):
                servers[name] = {'enabled': False}
                self.save()
                self.assertTrue(self.checks()['mcp.tool_allowlist'])
                del servers[name]
        servers.update({name: {'enabled': False} for name in self.DISABLED_CAPABILITY_NAMES})
        self.save()
        self.assertTrue(self.checks()['mcp.tool_allowlist'])

    def test_unnamed_disabled_capability_servers_are_rejected(self):
        for name in self.DISABLED_CAPABILITY_NAMES:
            self.config['mcp_servers'].pop(name, None)
        for name in ('untrusted', 'search_evidence', 'official_sources', 'research_export'):
            with self.subTest(name=name):
                self.config['mcp_servers'][name] = {'enabled': False}
                self.save()
                self.assertFalse(self.checks()['mcp.tool_allowlist'])
                del self.config['mcp_servers'][name]

    def test_named_enabled_capability_servers_follow_strict_allowlist(self):
        servers = self.config['mcp_servers']
        entries = {name: servers.pop(name) for name in self.DISABLED_CAPABILITY_NAMES}
        for name, entry in entries.items():
            with self.subTest(name=name):
                servers[name] = dict(entry, enabled=True)
                self.save()
                self.assertFalse(self.checks()['mcp.tool_allowlist'])
                del servers[name]

    def test_named_capability_exemption_requires_literal_false(self):
        servers = self.config['mcp_servers']
        for name in self.DISABLED_CAPABILITY_NAMES:
            servers.pop(name, None)
        for name in self.DISABLED_CAPABILITY_NAMES:
            for entry in ({}, {'enabled': None}, {'enabled': 0}, {'enabled': 'false'}):
                with self.subTest(name=name, entry=entry):
                    servers[name] = entry
                    self.save()
                    self.assertFalse(self.checks()['mcp.tool_allowlist'])
                    del servers[name]


if __name__ == '__main__':
    unittest.main()
