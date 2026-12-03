"""Finite artifact and actual offline installed lifecycle, with private fixtures."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from deploy.mimi_cli.config import safe_path
from deploy.mimi_cli.payload import CLI_FILES, DISTRIBUTION_FILES, PLUGIN_FILES, payload

REPO = Path(__file__).resolve().parents[3]
SIBLING_ROOT = (REPO.parent if REPO.name == 'backend' and not (REPO/'frontend').exists()
                and (REPO.parent/'frontend').is_dir() else REPO)


def _repo_file(name):
    base = SIBLING_ROOT if name.startswith(('frontend/', 'mac/', 'tools/')) else REPO
    return base/name


SCRIPT = REPO/'.github/scripts/check_public_extract.py'
spec = importlib.util.spec_from_file_location('public_extract_check', SCRIPT)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)
PATHS = tuple(DISTRIBUTION_FILES) + tuple('deploy/mimi_cli/'+n for n in CLI_FILES) + tuple(
    'deploy/hermes/plugins/mimi_memory/'+n for n in PLUGIN_FILES)


class _PublicExtractFixture:
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='public-extract-')
        self.addCleanup(temp.cleanup)
        # Resolve only our newly-created fixture directory (Darwin /var alias).
        self.base = safe_path(Path(temp.name).resolve())
        self.destination = self.base/'artifact'

    def source_fixture(self):
        source = self.base/'source'
        source.mkdir(mode=0o700)
        for name in PATHS:
            target = source/name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(_repo_file(name), target)
        return source


class CoreFoundationClosureTests(_PublicExtractFixture, unittest.TestCase):
    def test_current_core_foundation_closure_is_finite_without_ui_activation(self):
        from assisthub_core.store import MIGRATIONS
        from deploy.mimi_cli.payload import (
            STUDENT_FILES, FOUNDATION_CORE_FILES, REGISTERED_CORE_FILES, INVOCATION_FILES,
            KNOWN_UI26_SOURCE_FILES,
        )
        expected = ('core/assisthub_core/ui26_profiles.py',
                    'core/assisthub_core/ui26_task_restore.py') + tuple(
            'core/assisthub_core/schema_v%d.sql' % version for version in range(20, 43))
        self.assertEqual(REGISTERED_CORE_FILES, expected)
        self.assertEqual(len(STUDENT_FILES), 178)
        self.assertEqual(len(INVOCATION_FILES), 8)
        self.assertFalse(set(STUDENT_FILES) & set(INVOCATION_FILES))
        self.assertEqual(len(FOUNDATION_CORE_FILES), 10)
        self.assertFalse(set(REGISTERED_CORE_FILES) & set(STUDENT_FILES + FOUNDATION_CORE_FILES))
        self.assertFalse(set(KNOWN_UI26_SOURCE_FILES) & set(DISTRIBUTION_FILES))
        for _, sql in MIGRATIONS:
            self.assertIn(sql.relative_to(REPO).as_posix(), DISTRIBUTION_FILES)
        compiled = payload(self.base/'installed', 'synthetic')
        self.assertFalse(any('ui26_schema_' in str(p) for p in compiled))
        for name in KNOWN_UI26_SOURCE_FILES:
            self.assertNotIn(self.base/'installed/app'/name, compiled)
        # The real source checkout has known UI siblings; an unknown sibling
        # still refuses before any installation plan is returned.
        source = self.source_fixture()
        unknown = source/'core/assisthub_core/unknown_ui26.py'
        unknown.write_text('# unknown fixture source\n')
        with patch('deploy.mimi_cli.payload.__file__', str(source/'deploy/mimi_cli/payload.py')):
            with self.assertRaisesRegex(ValueError, '^payload_core_source_unrecognized$'):
                payload(self.base/'refused', 'synthetic')
            unknown.unlink()
            nested = source/'core/assisthub_core/enterprise_finance/unknown.py'
            nested.parent.mkdir(exist_ok=True)
            nested.write_text('# unknown nested fixture source\n')
            with self.assertRaisesRegex(ValueError, '^payload_core_source_unrecognized$'):
                payload(self.base/'refused', 'synthetic')


class PublicExtractTests(_PublicExtractFixture, unittest.TestCase):
    def _check_schedule_reminder_exact_bytes_and_installed_import(self):
        name = 'core/assisthub_core/schedule_reminders.py'
        destination = self.base/'sch-artifact'
        result = check.extract_payload(REPO, destination, profile='synthetic')
        self.assertEqual(result['state'], 'extracted', result)
        self.assertIn(name, result['relative_paths'])
        self.assertEqual((destination/name).read_bytes(), (REPO/name).read_bytes())
        root = self.base/'sch-installed'
        config = self.base/'sch-desired.json'
        config.write_text(json.dumps(dict(version=1, profile='synthetic', timezone='UTC',
            model=dict(provider='synthetic', model='synthetic',
                       credential_ref=dict(file=str(self.base/'absent.json'), key='api_key')),
            lark=dict(enabled=False), google_accounts=[], memory=dict(owner_ref='synthetic-owner',
                owner_user_id='synthetic-user', bindings={
                    'work':dict(scope='work:synthetic', read=True, write=True)}),
            search_backend='disabled', packs=[])))
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1',
                   PYTHONPATH=os.pathsep.join((str(destination/'core'), str(destination))))
        child = subprocess.run([sys.executable, '-B', '-m', 'deploy.mimi_cli', 'install',
            '--root', str(root), '--config', str(config)], cwd=self.base, env=env,
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=45)
        self.assertEqual(child.returncode, 0, child.stdout+child.stderr)
        installed = root/'app'/name
        self.assertEqual(installed.read_bytes(), (REPO/name).read_bytes())
        env['PYTHONPATH'] = os.pathsep.join((str(root/'app/core'), str(root/'app')))
        child = subprocess.run([sys.executable, '-B', '-c',
            'import assisthub_core.schedule_reminders as s; print(s.__file__)'],
            cwd=self.base, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        self.assertEqual(child.returncode, 0, child.stdout+child.stderr)
        self.assertEqual(Path(child.stdout.strip()), installed)
        # Exercise the installed enterprise consumer in this existing CI test ID.
        from deploy.mimi_cli.tests.test_enterprise_installed import EnterpriseInstalledTests
        EnterpriseInstalledTests('test_installed_original_material_consumer').test_installed_original_material_consumer()

    def test_exact_payload_source_layout_and_generated_plugin_mapping(self):
        # These actual source siblings are host-only: a checkout containing them
        # must compile, while neither they nor arbitrary siblings are shipped.
        host_only = (
            'core/assisthub_core/derived_materials.pending.sql',
            'core/assisthub_core/enterprise_meetings/actions.pending.sql',
        )
        source = self.source_fixture()
        for name in host_only:
            target = source/name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO/name, target)
        with patch('deploy.mimi_cli.payload.__file__', str(source/'deploy/mimi_cli/payload.py')):
            compiled_fixture = payload(self.base/'fixture-install', 'synthetic')
            for name in host_only:
                self.assertNotIn(self.base/'fixture-install/app'/name, compiled_fixture)
            unknown = source/'core/assisthub_core/enterprise_meetings/unknown.py'
            unknown.write_text('# unknown sibling\n')
            with self.assertRaisesRegex(ValueError, '^payload_core_source_unrecognized$'):
                payload(self.base/'refused', 'synthetic')
        expected_lark = (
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
        from deploy.mimi_cli.payload import (
            FOUNDATION_CORE_FILES, LARK_STATUS_FILES, NOTIFY_FILES, WECOM_CARD_FILES,
        )
        self.assertIn('core/assisthub_core/manual_authority.py', FOUNDATION_CORE_FILES)
        self.assertIn('core/assisthub_core/material_derivations.py', DISTRIBUTION_FILES)
        self.assertEqual(LARK_STATUS_FILES, expected_lark)
        expected_dependencies = (
            'adapters/notify/__init__.py', 'adapters/notify/factory.py',
            'adapters/notify/lark.py', 'adapters/notify/outbox.py',
            'adapters/notify/receipts.py', 'adapters/notify/webhook.py',
            'deploy/hermes/wecom_cards.py',
        )
        self.assertEqual(NOTIFY_FILES + WECOM_CARD_FILES, expected_dependencies)
        result = check.extract_payload(REPO, self.destination, profile='synthetic')
        self.assertEqual(result['state'], 'extracted', result)
        self.assertEqual(tuple(n for n in result['relative_paths']
                               if n.startswith('adapters/lark_status/')), expected_lark)
        self.assertEqual(set(result['relative_paths']), set(PATHS))
        self.assertEqual({str(p.relative_to(self.destination)) for p in self.destination.rglob('*')
                          if p.is_file()}, set(PATHS))
        for name in PATHS:
            self.assertEqual((self.destination/name).read_bytes(), _repo_file(name).read_bytes())
        home = self.base/'origin-home'; home.mkdir(mode=0o700)
        child = subprocess.run([sys.executable, '-B', '-c', '''
import importlib, json, os
from pathlib import PurePosixPath
origins = {}
for name in json.loads(os.environ['EXTRACT_EXPECTED_IMPORTS']):
    parts = PurePosixPath(name).with_suffix('').parts
    module = '.'.join(parts[:-1] if parts[-1] == '__init__' else parts)
    origins[name] = importlib.import_module(module).__file__
from adapters.moodle_gateway.runtime import publisher_status
assert publisher_status(environ={}) == 'unavailable'
assert publisher_status(environ={'ASSISTHUB_NOTIFY_BACKEND': 'wecom'}) == 'configured'
print(json.dumps(origins, sort_keys=True))
'''], cwd=home, env=dict(PATH='/usr/bin:/bin', HOME=str(home), HERMES_HOME=str(home),
            TMPDIR=str(self.base), PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1',
            PYTHONPATH=os.pathsep.join((str(self.destination/'core'), str(self.destination))),
            EXTRACT_EXPECTED_IMPORTS=json.dumps(expected_lark + expected_dependencies)),
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        supplied = os.environ.get('MIMI_TEST_ARTIFACTS')
        if supplied:
            output = Path(supplied)/self._testMethodName/self.base.name
            output.mkdir(parents=True, exist_ok=True)
            (output/'lark-origins.log').write_text(child.stdout+child.stderr+
                                                 '\nactual_exit_code='+str(child.returncode))
        self.assertEqual(child.returncode, 0, child.stdout+child.stderr)
        origins = json.loads(child.stdout)
        self.assertEqual(set(origins), set(expected_lark + expected_dependencies))
        for name, origin in origins.items():
            self.assertEqual(Path(origin), self.destination/name)
        self.assertEqual(check.scan_extracted(self.destination, PATHS)['state'], 'scanned')
        compiled = payload(self.base/'install', 'synthetic')
        # payload() also copies the B07 school_ingress plugin to the profile.
        # PATHS already includes STUDENT_FILES: B07 ICS and B11 manual preset.
        profile_members=(
            ('mimi_memory', '__init__.py'),
            ('mimi_memory', 'core_port.py'),
            ('mimi_memory', 'provider.py'),
            ('mimi_memory', 'projection.py'),
            ('mimi_memory', 'plugin.yaml'),
            ('school_ingress', '__init__.py'),
            ('school_ingress', 'plugin.yaml'),
        )
        expected_compiled={self.base/'install/app'/name:(self.destination/name).read_bytes()
                           for name in PATHS}
        expected_compiled.update({
            self.base/'install/profiles/synthetic/plugins'/plugin/name:
                (self.destination/'deploy/hermes/plugins'/plugin/name).read_bytes()
            for plugin,name in profile_members})
        # B15 + School leaves and current Core lifecycle dependencies.
        # Frozen Student leaves plus context, approved skills and shared approval runtime.
        # Three additional exact installed CLI producers (backend_ops, console, chat_cli); preserve full-byte comparison.
        self.assertIn('deploy/mimi_cli/backend_ops.py', PATHS)
        self.assertIn('deploy/mimi_cli/console.py', PATHS)
        self.assertIn('deploy/mimi_cli/chat_cli.py', PATHS)
        self.assertIn('deploy/mimi_cli/hosted_metering.py', PATHS)
        self.assertIn('deploy/mimi_cli/cua_driver_bundle.py', PATHS)
        self.assertIn('deploy/mimi_cli/native_gui_runtime.py', PATHS)
        self.assertIn('adapters/plugin_gateway/gateway.py', PATHS)
        self.assertIn('adapters/plugin_gateway/chat_tools.py', PATHS)
        self.assertIn('adapters/personal_migration/scanner.py', PATHS)
        self.assertIn('deploy/hermes/plugins/mimi_orchestration/agent_discovery.py', PATHS)
        self.assertIn('deploy/hermes/plugins/mimi_tavern/mode_policy.py', PATHS)
        self.assertIn('deploy/hermes/patch_hermes_v17r_reliability.py', PATHS)
        self.assertIn('adapters/search_evidence/service.py', PATHS)
        self.assertIn('adapters/search_evidence/providers/__init__.py', PATHS)
        self.assertIn('deploy/hermes/plugins/mimi_media_evidence/projector.py', PATHS)
        self.assertIn('engineering/parallel_control/t0_unified_controller.py', PATHS)
        self.assertIn('adapters/plugin_gateway/security/vault.py', PATHS)
        self.assertIn('adapters/browser_runtime/wpe_driver.py', PATHS)
        self.assertIn('deploy/mimi_cli/mac_confidential.py', PATHS)
        self.assertIn('deploy/mimi_cli/native_service_registry.py', PATHS)
        self.assertIn('deploy/mimi_cli/payment_sandbox.py', PATHS)
        self.assertIn('engineering/parallel_control/repair_bench.py', PATHS)
        self.assertIn('engineering/parallel_control/closure_gates.py', PATHS)
        self.assertIn('deploy/mimi_cli/kb_disposition.py', PATHS)
        for v18_mod in (
            'core/assisthub_core/clock.py',
            'deploy/mimi_cli/account_auth.py',
            'deploy/mimi_cli/commercial_payments.py',
            'deploy/mimi_cli/commercial_ops.py',
            'deploy/mimi_cli/official_services.py',
            'deploy/mimi_cli/ota_tuf.py',
            'deploy/mimi_cli/ota_publisher.py',
            'deploy/mimi_cli/ota_client.py',
            'deploy/hermes/privacy_gateway/egress.py',
            'deploy/hermes/privacy_gateway/persistent_vault.py',
            'engineering/parallel_control/endurance_harness.py',
            'adapters/search_evidence/site_icons.py',
            'adapters/personal_migration/destination_router.py',
            'adapters/android_phone_agent/policy.py',
            'deploy/mimi_cli/desktop_window_grant.py',
            'deploy/mimi_cli/maps_routing.py',
            'deploy/mimi_cli/t0_unified_controller.py',
            'engineering/parallel_control/convergence_loop.py',
            'frontend/server/features/custom_agents/feature.py',
            'frontend/server/features/workshop/feature.py',
            'frontend/web/assets/wanzi/manifest.json',
            'frontend/web/shared/avatar/wanzi.js',
            'frontend/web/shared/chat/multi-agent-card.js',
            'frontend/web/features/agent_creator/feature.js',
        ):
            self.assertIn(v18_mod, PATHS)
        self.assertEqual(len(PATHS), 860)
        self.assertEqual(len(set(PATHS)), len(PATHS))
        self.assertEqual(len(compiled), 867)
        self.assertEqual(compiled, expected_compiled)
        for name in PLUGIN_FILES:
            self.assertEqual(compiled[self.base/'install/profiles/synthetic/plugins/mimi_memory'/name],
                             (self.destination/'deploy/hermes/plugins/mimi_memory'/name).read_bytes())
        self.assertFalse(result['full_ready']); self.assertFalse(result['runtime_activated'])
        self._check_schedule_reminder_exact_bytes_and_installed_import()

    def test_invalid_traversal_overlap_and_profile_refuse_before_publication(self):
        for source, target, profile in ((Path('relative'), self.destination, 'synthetic'),
                (REPO/'..'/REPO.name, self.destination, 'synthetic'),
                (REPO, REPO/'never-created-extract', 'synthetic'),
                (REPO, self.destination, '../profile')):
            with self.subTest(source=source, target=target, profile=profile):
                result = check.extract_payload(source, target, profile=profile)
                self.assertEqual(result['state'], 'failed', result)
                self.assertFalse(self.destination.exists())

    def test_missing_required_source_dependency_refuses(self):
        source = self.source_fixture()
        (source/'adapters/capability_contracts/models.py').unlink()
        result = check.extract_payload(source, self.destination, profile='synthetic')
        self.assertEqual(result['reason'], 'payload_source_missing')
        self.assertFalse(self.destination.exists())
        shutil.copyfile(REPO/'adapters/capability_contracts/models.py',
                        source/'adapters/capability_contracts/models.py')
        (source/'core/assisthub_core/schema_v36.sql').unlink()
        result = check.extract_payload(source, self.destination, profile='synthetic')
        self.assertEqual(result['reason'], 'payload_source_missing')
        self.assertFalse(self.destination.exists())

    def test_payload_missing_canonical_ui26_runtime_refuses(self):
        source = self.source_fixture()
        names = (
            'core/assisthub_core/ui26_profiles.py',
            'core/assisthub_core/ui26_native_turn_transport.py',
            'core/assisthub_core/ui26_owned_socket_recovery.py',
            'core/assisthub_core/ui26_material_authority.py',
            'core/assisthub_core/ui26_routines.py',
        )
        with patch('deploy.mimi_cli.payload.__file__', str(source/'deploy/mimi_cli/payload.py')):
            for name in names:
                with self.subTest(missing=name):
                    leaf = source/name
                    original = leaf.read_bytes()
                    leaf.unlink()
                    try:
                        with self.assertRaisesRegex(ValueError, '^payload_source_missing$'):
                            payload(self.base/'refused', 'synthetic')
                    finally:
                        leaf.write_bytes(original)
                    self.assertFalse((self.base/'refused').exists())

    def test_source_symlink_leaf_refuses_before_read(self):
        source = self.source_fixture()
        leaf = source/PATHS[0]
        leaf.unlink(); leaf.symlink_to(_repo_file(PATHS[0]))
        result = check.extract_payload(source, self.destination, profile='synthetic')
        self.assertEqual(result['reason'], 'unsafe_path')
        self.assertFalse(self.destination.exists())

    def test_source_symlink_ancestor_refuses_before_read(self):
        source = self.source_fixture()
        shutil.rmtree(source/'core')
        (source/'core').symlink_to(REPO/'core', target_is_directory=True)
        result = check.extract_payload(source, self.destination, profile='synthetic')
        self.assertEqual(result['reason'], 'unsafe_path')
        self.assertFalse(self.destination.exists())

    def test_scan_injected_private_path_and_secret_content(self):
        self.destination.mkdir(mode=0o700)
        leaf = self.destination/'module.py'
        controls = (b'-----BEGIN PRIVATE KEY-----\nfixture\n',
                    b'github_token = "ghp_'+b'a'*36+b'"\n',
                    b'private_root = "/Users/fixture/private-profile"\n')
        for value in controls:
            leaf.write_bytes(value)
            result = check.scan_extracted(self.destination, ('module.py',))
            self.assertEqual(result['state'], 'failed', result)
            self.assertNotIn(value.decode(), json.dumps(result))
        leaf.write_bytes(b'# harmless fixture\n')
        (self.destination/'.env').write_text('private fixture')
        self.assertEqual(check.scan_extracted(self.destination, ('module.py',))['state'], 'failed')

    def test_public_persona_builder_only_and_content_scan(self):
        self.destination.mkdir(mode=0o700)
        builder = self.destination/'deploy/hermes/persona/build.py'
        builder.parent.mkdir(parents=True)
        builder.write_text('# public builder\n')
        name = 'deploy/hermes/persona/build.py'
        self.assertEqual(check.scan_extracted(self.destination, (name,))['state'], 'scanned')
        builder.write_bytes(b'api_key="'+b'Z'*32+b'"\n')
        result = check.scan_extracted(self.destination, (name,))
        self.assertEqual(result['reason'], 'artifact_content_refused')
        self.assertEqual(result['findings'], [dict(path=name, reason='literal_secret')])
        builder.write_text('# public builder\n')
        for suffix in ('card.json', 'profiles.json', 'provenance.json', 'evals/cases.jsonl', 'nested/build.py'):
            leaf = builder.parent/suffix
            leaf.parent.mkdir(parents=True, exist_ok=True)
            leaf.write_text('{}')
            result = check.scan_extracted(self.destination, (name, leaf.relative_to(self.destination).as_posix()))
            self.assertEqual(result['reason'], 'private_overlay_path', suffix)
            leaf.unlink()
            if leaf.parent != builder.parent:
                leaf.parent.rmdir()

    def test_scan_missing_duplicate_traversal_and_symlink_refuse(self):
        self.destination.mkdir(mode=0o700)
        leaf = self.destination/'module.py'; leaf.write_text('# fixture\n')
        for paths in (('module.py', 'missing.py'), ('module.py', 'module.py'), ('../escape',)):
            self.assertEqual(check.scan_extracted(self.destination, paths)['state'], 'failed')
        leaf.unlink(); leaf.symlink_to(REPO/'deploy/mimi_cli/config.py')
        self.assertEqual(check.scan_extracted(self.destination, ('module.py',))['state'], 'failed')

    def test_existing_destination_and_publication_failure_never_success(self):
        self.destination.mkdir(mode=0o700)
        (self.destination/'keep').write_bytes(b'user-owned')
        result = check.extract_payload(REPO, self.destination, profile='synthetic')
        self.assertEqual(result['state'], 'failed')
        self.assertEqual((self.destination/'keep').read_bytes(), b'user-owned')
        target = self.base/'unpublished'
        with patch.object(check.os, 'rename', side_effect=OSError('synthetic publication failure')):
            result = check.extract_payload(REPO, target, profile='synthetic')
        self.assertEqual(result['state'], 'failed', result)
        self.assertFalse(target.exists())
        self.assertEqual(set(self.base.iterdir()), {self.destination})

    def test_gate_missing_explicit_host_prerequisite_and_scope_inputs(self):
        result = check.extract_payload(REPO, self.destination, profile='synthetic')
        self.assertEqual(result['state'], 'extracted', result)
        work = self.base/'work'
        refused = check.run_cli_gate(self.destination, work,
                                    python_executable=self.base/'absent-python')
        self.assertEqual(refused['state'], 'failed', refused)
        self.assertFalse(work.exists())
        missing = subprocess.run([sys.executable, str(SCRIPT), '--source', str(REPO),
            '--destination', str(self.base/'not-created'), '--profile', 'synthetic', '--cli-gate'],
            cwd=self.base, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
        self.assertEqual(missing.returncode, 2)
        self.assertFalse((self.base/'not-created').exists())
        self.assertEqual(missing.stdout, '')
        self.assertIn('--work-root', missing.stderr)

    def test_actual_extracted_cli_installed_offline_lifecycle(self):
        command = [sys.executable, str(SCRIPT), '--source', str(REPO),
            '--destination', str(self.destination), '--profile', 'synthetic', '--cli-gate',
            '--work-root', str(self.base/'work'), '--python', sys.executable]
        env = dict(PATH='/usr/bin:/bin', PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1')
        child = subprocess.run(command, env=env, cwd=self.base, stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, timeout=120)
        (self.base/'script.log').write_text(child.stdout+child.stderr+'\nexit='+str(child.returncode))
        supplied = os.environ.get('MIMI_TEST_ARTIFACTS')
        if supplied:
            output = Path(supplied)/self._testMethodName/self.base.name
            output.mkdir(parents=True, exist_ok=True)
            if (self.base/'work/logs').exists():
                shutil.copytree(self.base/'work/logs', output/'children')
            shutil.copyfile(self.base/'script.log', output/'script.log')
        self.assertEqual(child.returncode, 0, child.stdout+child.stderr)
        result = json.loads(child.stdout)
        self.assertEqual(result['scope'], 'finite_payload_offline_cli')
        self.assertEqual(result['state'], 'passed_offline_cli', result)
        self.assertFalse(result['full_ready']); self.assertFalse(result['runtime_activated'])
        self.assertEqual(result['gate']['doctor']['state'], 'degraded')
        self.assertEqual(result['gate']['status']['state'], 'degraded')
        self.assertEqual(result['gate']['doctor']['checks']['provider']['state'], 'missing')
        for phase in ('backup', 'verify', 'restore'):
            self.assertEqual(result['gate'][phase]['schema_version'], 42)
            self.assertEqual(result['gate'][phase]['contract_version'], '1.0')
            self.assertIn('enterprise_transcript_revisions', result['gate'][phase]['row_counts'])
            self.assertIn('finance_documents', result['gate'][phase]['row_counts'])
        self.assertEqual(result['gate']['uninstall']['runtime_stop'], 'not_executed')
        self.assertTrue(result['gate']['data_preserved'])
        if supplied:
            (output/'result.json').write_text(json.dumps(result, indent=2)+'\n')


class PairedPayloadLayoutTests(_PublicExtractFixture, unittest.TestCase):
    def test_paired_payload_preserves_install_paths_and_bytes(self):
        source = self.source_fixture()
        extra = ('mac/fixture.txt', 'tools/fixture.txt')
        for name in extra:
            path = source/name
            path.parent.mkdir()
            path.write_text(name)
        root = self.base/'installed'
        with patch('deploy.mimi_cli.payload.DISTRIBUTION_FILES', DISTRIBUTION_FILES + extra):
            with patch('deploy.mimi_cli.payload.__file__', str(source/'deploy/mimi_cli/payload.py')):
                canonical = payload(root, 'synthetic')

            paired = self.base/'paired'
            paired.mkdir()
            backend = source.rename(paired/'backend')
            for directory in ('frontend', 'mac', 'tools'):
                (backend/directory).rename(paired/directory)
            with patch('deploy.mimi_cli.payload.__file__', str(backend/'deploy/mimi_cli/payload.py')):
                self.assertEqual(payload(root, 'synthetic'), canonical)

                leaf = paired/'frontend/web/assets/wanzi/acc-anger.png'
                backup = leaf.rename(paired/'original.png')
                with self.assertRaisesRegex(ValueError, '^payload_source_missing$'):
                    payload(root, 'synthetic')
                leaf.symlink_to(backup)
                with self.assertRaisesRegex(ValueError, '^unsafe_path$'):
                    payload(root, 'synthetic')


if __name__ == '__main__':
    unittest.main()
