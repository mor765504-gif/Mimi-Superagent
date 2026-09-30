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
