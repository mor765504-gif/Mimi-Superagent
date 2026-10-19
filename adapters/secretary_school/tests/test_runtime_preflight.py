import copy
import json
from pathlib import Path
import tempfile
import unittest
import sys
import os
from unittest.mock import patch
from types import SimpleNamespace
from adapters.secretary_school import preflight

REPO=Path(__file__).resolve().parents[3]


class RuntimePreflightTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(hasattr(preflight,'runtime_checks'),'runtime checks still fixed missing')
        self.tmp=tempfile.TemporaryDirectory(dir='/tmp');self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve();self.home=self.root/'.hermes/profiles/school';self.home.mkdir(parents=True,mode=0o700)
        (self.home/'.env').write_text('');(self.home/'.env').chmod(0o600)
        self.lark_env=self.root/'school-lark.env';self.lark_env.write_text('');self.lark_env.chmod(0o600)
        self.key=self.home/'turn.key';self.key.write_bytes(b'a'*32);self.key.chmod(0o600)
        self.corekey=self.root/'core.key';self.corekey.write_bytes(b'a'*32);self.corekey.chmod(0o600)
        self.provider=self.root/'luna.env';self.provider.write_text('LUNA_MODEL=fixture/model\nOPENROUTER_API_KEY=synthetic\n');self.provider.chmod(0o600)
        self.spool=self.root/'usage';self.spool.mkdir(mode=0o700)
        self.publish=self.root/'publish';self.publish.mkdir()
        self.target=self.root/'target';self.target.mkdir()
        (self.target/'config.yaml').write_text(json.dumps({'skills':{'external_dirs':[str(self.publish/'mimi-secretary/view')]}}))
        self.probe=self.root/'probe';self.probe.write_text('#!/bin/sh\nexit 1\n');self.probe.chmod(0o700)
        self.runtime={'source_root':str(REPO),'owner':'owner','chat':'chat','school_user':'assisthub-school',
          'broker_socket':'/run/assisthub-school-broker/school-broker.sock','core_turn_key_file':str(self.corekey),
          'provider_env_file':str(self.provider),'usage_spool':str(self.spool),
          'core':{'db':'/var/lib/assisthub-core/core.db','blobs':'/var/lib/assisthub-core/blobs','socket':'/run/assisthub-core/core.sock','host_socket':'/run/assisthub-core/host.sock'},
          'release':{'root':str(self.publish),'targets':{'mimi-secretary':str(self.target)},'hermes_python':'/usr/bin/python3',
            'hermes_source':'/opt/hermes-agent','scenario_command':[str(self.probe)],'tools':['read_calendar']},
          'school_unit':str(REPO/'deploy/systemd/assisthub-school.service'),
          'core_unit':str(REPO/'deploy/systemd/assisthub-school-core.service')}
        self.hermes=self.root/'hermes-source';(self.hermes/'tools').mkdir(parents=True)
        (self.hermes/'tools/skills_tool.py').write_text('def skills_list(): pass\ndef skill_view(): pass\n')
        self.runtime['release']['hermes_source']=str(self.hermes)
        self.runtime['release']['hermes_python']=sys.executable
        self.path=self.root/'runtime.json'
        for field in ('school_unit','core_unit'):
            source=Path(self.runtime[field]);dest=self.root/source.name
            text=source.read_text().replace('/opt/assisthub-lean/current',str(REPO)).replace('/etc/assisthub-school/runtime.json',str(self.path)).replace('/var/lib/assisthub-school/.hermes/profiles/school',str(self.home))
            dest.write_text(text);self.runtime[field]=str(dest)
        mount=self.home/'plugins/school_ingress';mount.parent.mkdir();mount.symlink_to(REPO/'deploy/hermes/plugins/school_ingress',target_is_directory=True)
        self.env={'SCHOOL_RUNTIME_CONFIG':str(self.path),'SCHOOL_OWNER_ID':'owner','SCHOOL_CHAT_ID':'chat',
                  'SCHOOL_BROKER_SOCKET':self.runtime['broker_socket'],'SCHOOL_TURN_KEY_FILE':str(self.key),'HERMES_HOME':str(self.home)}
        self.config={'plugins':{'enabled':['school_ingress']},'mcp_servers':{'secretary-school':{'args':['-m','adapters.secretary_school.mcp_runtime'],
          'env':{'PYTHONPATH':str(REPO)+':'+str(REPO/'core'),'SCHOOL_OWNER_ID':'owner','SCHOOL_CHAT_ID':'chat',
            'SCHOOL_BROKER_SOCKET':self.runtime['broker_socket'],'SCHOOL_TURN_KEY_FILE':str(self.key),'PYTHONDONTWRITEBYTECODE':'1'}}}}
        self.env['SCHOOL_PUBLISHER_USER']='assisthub-core'
        self.save()
        self.assertTrue(hasattr(preflight,'_owned_by'),'runtime actor ownership checks missing')
        def account(name):
            return SimpleNamespace(pw_uid=os.geteuid()+(10000 if name=='assisthub-school' else 0),pw_name=name)
        accounts=patch.object(preflight.pwd,'getpwnam',side_effect=account);accounts.start();self.addCleanup(accounts.stop)
        # Synthetic two-account metadata: sandbox cannot create/chown OS identities.
        def owns(path,uid):
            is_school=Path(path) in (self.home,self.key)
            return uid==os.geteuid()+(10000 if is_school else 0)
        owners=patch.object(preflight,'_owned_by',side_effect=owns);owners.start();self.addCleanup(owners.stop)

    def save(self):self.path.write_text(json.dumps(self.runtime));self.path.chmod(0o600)
    def checks(self):return preflight.runtime_checks(self.home,self.env,self.config)

    def test_real_wiring_static_passes_and_each_missing_dependency_fails(self):
        checks=self.checks();self.assertTrue(all(checks.values()),checks)
        self.assertTrue(checks['runtime.p2_runner'])
        self.assertTrue(checks['runtime.persona_school_mapping'])
        for path,name in [(self.key,'runtime.authenticated_turn_bridge'),(self.provider,'runtime.p2_runner'),(self.probe,'runtime.p6_publisher_discovery')]:
            with self.subTest(name=name):
                backup=path.read_bytes();path.unlink();self.assertFalse(self.checks()[name]);path.write_bytes(backup);path.chmod(0o600 if path!=self.probe else 0o700)

    def test_wecom_unit_does_not_require_lark_credentials(self):
        self.wecom_bot()
        self.assertTrue(self.checks()['runtime.service_identity_and_socket_acl'])
        self.config['platforms']['feishu']['enabled'] = True
        self.assertFalse(self.checks()['runtime.service_identity_and_socket_acl'])

    def wecom_bot(self):
        self.config['platforms'] = {'feishu': {'enabled': False}, 'wecom': {'enabled': True,
            'extra': {'dm_policy': 'allowlist', 'allow_from': ['owner'], 'group_policy': 'disabled'}}}
        self.config['display'] = {'platforms': {'wecom': {'tool_progress': 'off'}}}
        self.env['ASSISTHUB_WECOM_OWNER_USERID'] = 'owner'
        self.wecom_env = self.root / 'wecom.env'
        self.wecom_env.write_text('WECOM_BOT_ID=synthetic\nWECOM_SECRET=synthetic\n')
        self.wecom_env.chmod(0o600)
        mock = patch.object(preflight, 'WECOM_ENV_FILE', self.wecom_env, create=True)
        mock.start(); self.addCleanup(mock.stop)
        lark_mock = patch.object(preflight, 'LARK_ENV_FILE', self.lark_env, create=True)
        lark_mock.start(); self.addCleanup(lark_mock.stop)
        path = Path(self.runtime['school_unit'])
        path.write_text(path.read_text().replace('EnvironmentFile=/etc/assisthub-core/school-lark.env',
                                               'EnvironmentFile=' + str(self.lark_env) + '\nEnvironmentFile=' + str(self.wecom_env)))

    def test_wecom_unit_rejects_open_access_from_environment_sources(self):
        self.wecom_bot()
        with patch.object(preflight, '_owned_by', return_value=True):
            self.wecom_env.write_text('WECOM_SECRET=synthetic\nGATEWAY_ALLOW_ALL_USERS=true\n')
            self.assertFalse(self.checks()['runtime.service_identity_and_socket_acl'])
            self.wecom_env.write_text('WECOM_SECRET=synthetic\nWECOM_ALLOW_ALL_USERS=1\n')
            self.assertFalse(self.checks()['runtime.service_identity_and_socket_acl'])
            self.wecom_env.write_text('WECOM_SECRET=synthetic\n')
            (self.home/'.env').write_text('GATEWAY_ALLOW_ALL_USERS=true\n')
            self.assertFalse(self.checks()['runtime.service_identity_and_socket_acl'])
            (self.home/'.env').write_text('')
            self.lark_env.write_text('WECOM_ALLOW_ALL_USERS=yes\n')
            self.assertFalse(self.checks()['runtime.service_identity_and_socket_acl'])
            self.lark_env.write_text('')
            unit = Path(self.runtime['school_unit']); text = unit.read_text()
            unit.write_text(text + '\nEnvironment=GATEWAY_ALLOW_ALL_USERS=yes\n')
            self.assertFalse(self.checks()['runtime.service_identity_and_socket_acl'])

    def test_wecom_unit_rejects_unexpected_environment_file(self):
        self.wecom_bot()
        with patch.object(preflight, '_owned_by', return_value=True):
            unit = Path(self.runtime['school_unit']); text = unit.read_text()
            unit.write_text(text + '\nEnvironmentFile=/etc/unknown/extra.env\n')
            self.assertFalse(self.checks()['runtime.service_identity_and_socket_acl'])

    def test_wecom_offline_unit_scans_all_systemd_dropin_roots_fail_closed(self):
        self.wecom_bot()
        roots = [self.root / name for name in ('etc-systemd', 'run-systemd', 'usr-lib-systemd')]
        for root in roots:
            (root / 'assisthub-school.service.d').mkdir(parents=True)
        with patch.object(preflight, 'SYSTEMD_DROPIN_DIRS', tuple(roots), create=True):
            with patch.object(preflight, '_owned_by', return_value=True):
                self.assertTrue(self.checks()['runtime.service_identity_and_socket_acl'])
                for root in roots:
                    with self.subTest(root=root):
                        dropin = root / 'assisthub-school.service.d' / '10-override.conf'
                        dropin.write_text('[Service]\nEnvironment=WECOM_ALLOW_ALL_USERS=true\n')
                        self.assertFalse(self.checks()['runtime.service_identity_and_socket_acl'])
                        dropin.write_text('[Service]\nEnvironment="unterminated\n')
                        self.assertFalse(self.checks()['runtime.service_identity_and_socket_acl'])
                        dropin.unlink()

    def test_wecom_offline_unreadable_dropin_directory_fails_closed(self):
        self.wecom_bot()
        root = self.root / 'etc-systemd'
        dropin_dir = root / 'assisthub-school.service.d'
        dropin_dir.mkdir(parents=True)
        dropin = dropin_dir / '10-open.conf'
        dropin.write_text('[Service]\nEnvironment=WECOM_ALLOW_ALL_USERS=true\n')
        dropin.chmod(0o600)
        dropin_dir.chmod(0o000)
        try:
            original_iterdir = Path.iterdir
            with patch.object(preflight, 'SYSTEMD_DROPIN_DIRS', (root,), create=True):
                with patch.object(preflight, '_owned_by', return_value=True):
                    with patch.object(preflight.Path, 'iterdir', autospec=True,
                                      side_effect=lambda path: (_ for _ in ()).throw(PermissionError())
                                      if path == dropin_dir else original_iterdir(path)):
                        self.assertFalse(self.checks()['runtime.service_identity_and_socket_acl'])
        finally:
            dropin_dir.chmod(0o700)

    def test_wecom_offline_unreadable_dropin_file_fails_closed(self):
        self.wecom_bot()
        root = self.root / 'etc-systemd'
        dropin_dir = root / 'assisthub-school.service.d'
        dropin_dir.mkdir(parents=True)
        dropin = dropin_dir / '10-open.conf'
        dropin.write_text('[Service]\nEnvironment=WECOM_ALLOW_ALL_USERS=true\n')
        dropin.chmod(0o000)
        try:
            original_read_text = Path.read_text
            with patch.object(preflight, 'SYSTEMD_DROPIN_DIRS', (root,), create=True):
                with patch.object(preflight, '_owned_by', return_value=True):
                    with patch.object(preflight.Path, 'read_text', autospec=True,
                                      side_effect=lambda path, *args, **kwargs:
                                      (_ for _ in ()).throw(PermissionError()) if path == dropin else
                                      original_read_text(path, *args, **kwargs)):
                        self.assertFalse(self.checks()['runtime.service_identity_and_socket_acl'])
        finally:
            dropin.chmod(0o600)

    def test_wecom_online_executor_failures_fail_closed(self):
        self.wecom_bot()
        cases = (
            lambda *_args, **_kwargs: SimpleNamespace(returncode=1, stdout='', stderr='failed'),
            lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError('runner unavailable')),
            lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout='unparseable', stderr=''),
        )
        with patch.object(preflight, '_owned_by', return_value=True):
            for runner in cases:
                with self.subTest(runner=runner):
                    checks = preflight.runtime_checks(self.home, self.env, self.config,
                                                       systemctl_runner=runner, online=True)
                    self.assertFalse(checks['runtime.service_identity_and_socket_acl'])

    def test_wecom_online_uses_merged_systemctl_environment_and_files(self):
        self.wecom_bot()
        systemctl_output = (
            'Environment=SAFE_FLAG=do-not-print WECOM_ALLOW_ALL_USERS=true\n'
            'EnvironmentFiles=' + str(self.home / '.env') + ' (ignore_errors=no) ' +
            str(self.lark_env) + ' (ignore_errors=no) ' +
            str(self.wecom_env) + ' (ignore_errors=no)\n'
        )
        calls = []
        def runner(command, **kwargs):
            calls.append(command)
            return SimpleNamespace(returncode=0, stdout=systemctl_output, stderr='')
        with patch.object(preflight, '_owned_by', return_value=True):
            checks = preflight.runtime_checks(self.home, self.env, self.config,
                                               systemctl_runner=runner, online=True)
        self.assertFalse(checks['runtime.service_identity_and_socket_acl'])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0], ['systemctl', 'show', 'assisthub-school.service', '-p',
                                    'Environment', '-p', 'EnvironmentFiles', '--no-pager'])

    def test_wecom_preflight_report_never_discloses_other_systemd_environment_values(self):
        self.wecom_bot()
        marker = 'PRIVATE_VALUE_MUST_NOT_APPEAR'
        output = ('Environment=SAFE_FLAG=' + marker + '\n' +
                  'EnvironmentFiles=' + str(self.home / '.env') + ' (ignore_errors=no) ' +
                  str(self.lark_env) + ' (ignore_errors=no) ' +
                  str(self.wecom_env) + ' (ignore_errors=no)\n')
        def runner(command, **kwargs):
            return SimpleNamespace(returncode=0, stdout=output, stderr='')
        with patch.object(preflight, '_owned_by', return_value=True):
            with patch.object(preflight, 'SYSTEMD_DROPIN_DIRS', (), create=True):
                checks = preflight.runtime_checks(self.home, self.env, self.config,
                                                   systemctl_runner=runner, online=True)
        self.assertTrue(checks['runtime.service_identity_and_socket_acl'])
        self.assertNotIn(marker, repr(checks))

    def test_dw8_unit_and_school_owned_private_credentials(self):
        self.wecom_bot()
        with patch.object(preflight, '_owned_by', return_value=True):
            checks = self.checks()
            self.assertTrue(all(checks.values()), checks)
            for mode in (0o644, 0o640, 0o400):
                self.wecom_env.chmod(mode)
                self.assertFalse(self.checks()['runtime.wecom_environment_file'])
            self.wecom_env.chmod(0o600)
            original = self.wecom_env.read_text()
            self.wecom_env.unlink()
            self.assertFalse(self.checks()['runtime.wecom_environment_file'])
            other = self.root / 'other-env'; other.write_text(original); other.chmod(0o600)
            self.wecom_env.symlink_to(other)
            self.assertFalse(self.checks()['runtime.wecom_environment_file'])
        self.wecom_env.unlink(); self.wecom_env.write_text(original); self.wecom_env.chmod(0o600)
        with patch.object(preflight, '_owned_by', return_value=False):
            self.assertFalse(self.checks()['runtime.wecom_environment_file'])

    def test_dw8_unit_requires_exact_mandatory_environment_file(self):
        self.wecom_bot()
        with patch.object(preflight, '_owned_by', return_value=True):
            self.assertTrue(self.checks()['runtime.service_identity_and_socket_acl'])
            path = Path(self.runtime['school_unit']); text = path.read_text()
            for replacement in ('#EnvironmentFile=', 'EnvironmentFile=-', 'EnvironmentFile=/wrong'):
                path.write_text(text.replace('EnvironmentFile=' + str(self.wecom_env),
                                             replacement + str(self.wecom_env)))
                self.assertFalse(self.checks()['runtime.service_identity_and_socket_acl'])

    def test_wrong_module_socket_key_and_unit_are_missing(self):
        self.config['mcp_servers']['secretary-school']['args']=['-m','adapters.secretary_school.mcp_server']
        self.assertFalse(self.checks()['runtime.authenticated_turn_bridge'])
        self.config['mcp_servers']['secretary-school']['args']=['-m','adapters.secretary_school.mcp_runtime']
        self.config['mcp_servers']['secretary-school']['env']['SCHOOL_BROKER_SOCKET']='/run/assisthub-core/host.sock'
        self.assertFalse(self.checks()['runtime.authenticated_turn_bridge'])
        self.runtime['core_unit']=str(self.root/'nonexistent.service');self.save()
        self.assertFalse(self.checks()['runtime.service_identity_and_socket_acl'])
        self.corekey.write_bytes(b'b'*32)
        self.assertFalse(self.checks()['runtime.authenticated_turn_bridge'])

    def test_unit_pythonpath_must_match_selected_release(self):
        path=Path(self.runtime['school_unit'])
        path.write_text(path.read_text().replace('PYTHONPATH=','PYTHONPATH=/different-release:'))
        self.assertFalse(self.checks()['runtime.service_identity_and_socket_acl'])

    def test_wrong_native_mount_and_persona_mapping_are_missing(self):
        mount=self.home/'plugins/school_ingress';mount.unlink();mount.mkdir()
        (mount/'plugin.yaml').write_text('name: school_ingress')
        (mount/'__init__.py').write_text('def register(ctx): pass')
        self.assertFalse(self.checks()['runtime.school_ingress_native'])
        original=self.env['HERMES_HOME'];self.env['HERMES_HOME']=str(self.root/'custom')
        self.assertFalse(self.checks()['runtime.persona_school_mapping'])
        self.env['HERMES_HOME']=original
        target=self.target/'config.yaml';target.write_text('{}')
        self.assertFalse(self.checks()['runtime.p6_publisher_discovery'])

    def test_wrong_actor_ownership_and_key_mode_are_missing(self):
        with patch.object(preflight,'_owned_by',return_value=False):
            self.assertFalse(self.checks()['runtime.p2_runner'])
            self.assertFalse(self.checks()['runtime.authenticated_turn_bridge'])
            self.assertFalse(self.checks()['runtime.service_identity_and_socket_acl'])
        self.key.chmod(0o400)
        self.assertFalse(self.checks()['runtime.authenticated_turn_bridge'])
