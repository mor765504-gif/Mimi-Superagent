import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
import zipfile
from unittest.mock import patch
from types import SimpleNamespace
from adapters.moodle_gateway.tests.fakes import REF, FakeNode, bundle, result, host_context, evidence
from assisthub_core.store import Store
from assisthub_core import contracts
from assisthub_core.tools.registry import ToolContext, call_tool
from assisthub_core.store import open_reader
from adapters.secretary_school import core_runtime


class WireRuntime(unittest.TestCase):
    def setUp(self):
        from adapters.moodle_gateway.runtime import runtime_factory
        from adapters.moodle_gateway.packager import OriginalPackager
        globals().update(runtime_factory=runtime_factory,OriginalPackager=OriginalPackager)
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve();self.config=host_context(self.root)
        self.config.update(core_socket=str(self.root/'worker'),core_host_socket=str(self.root/'host'))
        Path(self.config['staging_dir']).mkdir(mode=0o700)
        self.env={'PATH':os.environ['PATH'],'ASSISTHUB_MATERIAL_STAGING_DIR':self.config['staging_dir'],
          'MOODLE_GATEWAY_AUTH_STATE_REF':str(self.root/'auth.json'),'MOODLE_GATEWAY_BASE_URL':'https://example.invalid'}
        self.store=Store(self.root/'db',self.root/'blobs');self.addCleanup(self.store.close)

    def service(self,node=None):
        return runtime_factory(self.config,environ=self.env,node=node or FakeNode())(self.store,owner_ref='synthetic-owner',scope='shared')

    def test_live_read_persists_cache_and_cache_does_not_recurse(self):
        node=FakeNode();service=self.service(node)
        ctx=ToolContext(lambda:open_reader(self.store.db_path),{},owner_ref='synthetic-owner',moodle_gateway=service)
        live=call_tool('search_moodle',{'query':'Synthetic','freshness':'current'},ctx)
        self.assertEqual(live['status'],'ok',live)
        cached=call_tool('search_moodle',{'query':'Synthetic'},ctx)
        self.assertEqual(cached['data'],live['data']);self.assertEqual(len(node.calls),1)
        self.assertEqual(service.core.read_cached('search_moodle',{'query':'Synthetic','scope':None},owner_ref='other',account_ref=REF['account_ref'],site_ref=REF['site_ref']),None)

    def test_bundle_ref_export_is_private_local_zip_survives_restart(self):
        content=b'%PDF-1.4 synthetic original';sha=hashlib.sha256(content).hexdigest();staged=Path(self.config['staging_dir'])/'original.pdf';staged.write_bytes(content);staged.chmod(0o600)
        ev=evidence(sha,'staging:original.pdf');b=bundle();b['attachments']=[ev];b['evidence_refs']=[ev]
        data={'bundle':b,'originals':[{'sha256':sha,'size':len(content),'staging_ref':ev['blob_ref']}]}
        service=self.service(FakeNode(result(data)));live=service.get_moodle_assignment_bundle(object_ref=REF,freshness='current')
        self.assertEqual(live['status'],'ok',live);ref=live['data']['bundle_ref']
        exported=self.service().export_moodle_materials(bundle_ref=ref)
        self.assertEqual(exported['data']['package']['status'],'local_ready',exported)
        path=Path(self.config['staging_dir'])/('package-'+exported['data']['package']['sha256']+'.zip')
        with zipfile.ZipFile(path) as z:
            self.assertEqual(z.read('originals/1-synthetic.pdf'),content)
            self.assertIn('manifest.json',z.namelist())
        self.assertEqual(path.stat().st_mode&0o777,0o600)
        self.assertNotIn(str(self.root),json.dumps(exported));self.assertIn('delivery_unavailable',exported['coverage_gaps'])
        self.assertEqual(self.service().export_moodle_materials(bundle_ref='bundle:foreign')['status'],'unavailable')

    def test_packager_rejects_missing_or_wrong_original_and_path_escape(self):
        b=bundle();ev=evidence('a'*64,'blob:'+'a'*64);b['attachments']=[ev];b['evidence_refs']=[ev]
        packager=OriginalPackager(lambda ref:b'bad',max_file_bytes=50,max_bundle_bytes=100)
        with self.assertRaises(ValueError):packager.build(b,self.config['staging_dir'])
        self.assertEqual(list(Path(self.config['staging_dir']).iterdir()),[])

    def test_runtime_injects_optional_factory_without_loading_credentials(self):
        config={'source_root':str(Path(core_runtime.__file__).resolve().parents[2]),'school_user':'school','core_turn_key_file':'synthetic','owner':'synthetic-owner','chat':'synthetic-chat',
          'release':{'root':'/synthetic/release','targets':{'default':'/synthetic/target'},'hermes_python':'/synthetic/python','hermes_source':'/synthetic/source','tools':[],'scenario_command':['/synthetic/probe']},
          'core':{'db':'db','blobs':'blobs','socket':'worker','host_socket':'host'},'broker_socket':'broker','usage_spool':'usage','moodle_gateway':self.config}
        core=SimpleNamespace(store=self.store,services=SimpleNamespace(release=None),moodle_gateway_owner_ref='synthetic-owner')
        with patch.object(core_runtime.pwd,'getpwnam',return_value=SimpleNamespace(pw_uid=os.geteuid()+10000)),patch.object(core_runtime,'load_key',return_value=b'a'*32),patch.object(core_runtime,'release_factory'),patch.object(core_runtime,'TrustedScenarioCommand'),patch.object(core_runtime,'SchoolBroker'),patch.object(core_runtime,'BrokerServer'),patch('assisthub_core.skills_release.runtime.refresh_visibility'),patch('assisthub_core.server.CoreServer',return_value=core) as ctor,patch.dict(os.environ,self.env):
            core_runtime.build_runtime(config,provider_env={})
        self.assertTrue(callable(ctor.call_args.kwargs['moodle_gateway_factory']))
        self.assertEqual(ctor.call_args.kwargs['moodle_gateway_owner_ref'],'synthetic-owner')
        self.assertNotIn('tool_owner_ref',ctor.call_args.kwargs)

    def test_factory_requires_host_socket_and_pins_identity_environment(self):
        with self.assertRaises(ValueError):runtime_factory(dict(self.config,core_host_socket=self.config['core_socket']),environ=self.env)
        service=self.service();self.assertEqual(service.host['owner_ref'],'synthetic-owner')
        self.assertEqual(int(self.store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0]), contracts.SCHEMA_VERSION)

    def test_gateway_owner_is_separate_from_legacy_tool_context(self):
        from assisthub_core.server import CoreServer, _RequestHandler
        from unittest.mock import Mock
        # Explicit fake listeners: the sandbox rejects AF_UNIX bind (EPERM).
        # Exercise real CoreServer construction and handler dispatch without skipping.
        with patch('assisthub_core.server._UnixStreamServer',side_effect=[Mock(),Mock()]):
            server=CoreServer(self.root/'other.db',self.root/'other-blobs',self.root/'w.sock',
              host_socket_path=self.root/'h.sock',moodle_gateway_factory=runtime_factory(self.config,environ=self.env,node=FakeNode()),
              moodle_gateway_owner_ref='synthetic-owner')
        self.addCleanup(server.store.close)
        handler=_RequestHandler.__new__(_RequestHandler);handler.server=SimpleNamespace(owner_server=server)
        self.assertEqual(server.tool_owner_ref,'legacy')
        self.assertEqual(handler._call_tool(server.store,{'name':'search_moodle','args':{'query':'Synthetic','freshness':'current'}})['status'],'ok')
        seen=[]
        def legacy_tool(name,args,ctx):
            seen.append((ctx.owner_ref,ctx.scope));return contracts.make_tool_response(name,'empty',ctx.now().isoformat())
        with patch('assisthub_core.tools.registry.call_tool',side_effect=legacy_tool):
            handler._call_tool(server.store,{'name':'get_tasks','args':{}})
        self.assertEqual(seen,[('legacy','shared')])

    def test_actual_node_jsonl_to_core_bundle_cache_export_original_bytes(self):
        from adapters.moodle_gateway.node_client import NodeGatewayClient
        root=Path(__file__).resolve().parents[3]
        cfg=copy.deepcopy(self.config);cfg.update(account_ref='synthetic-account',site_ref='synthetic-site')
        node=NodeGatewayClient(['node',str(root/'attendance/moodle/gateway/tests/fake_wire_cli.mjs')],env={
            'PATH':os.environ['PATH'],'SYNTHETIC_EXPORT_DIR':cfg['staging_dir']})
        service=runtime_factory(cfg,environ=self.env,node=node)(self.store,owner_ref='synthetic-owner',scope='shared')
        read=service.search_moodle('MGM3782 A2',freshness='current');self.assertEqual(read['status'],'ok',read)
        assignment=read['data']['catalog'][0]['object_ref']
        original_read=service.read_moodle(object_ref=assignment,freshness='current')
        self.assertEqual(original_read['status'],'ok',original_read)
        self.assertEqual(service.read_moodle(object_ref=assignment)['status'],'ok')
        bundled=service.get_moodle_assignment_bundle(object_ref=assignment,freshness='current')
        self.assertEqual(bundled['status'],'ok',bundled)
        ref=bundled['data']['bundle_ref'];exported=service.export_moodle_materials(ref)
        self.assertEqual(exported['data']['package']['status'],'local_ready',exported)
        path=Path(cfg['staging_dir'])/('package-'+exported['data']['package']['sha256']+'.zip')
        with zipfile.ZipFile(path) as z:
            files=[n for n in z.namelist() if n.startswith('originals/')]
            self.assertEqual(len(files),1);self.assertTrue(z.read(files[0]).startswith(b'%PDF-'))
        changes=service.get_moodle_changes(freshness='current')
        self.assertEqual(changes['status'],'ok',changes)
        self.assertTrue(any(c['surface']=='assignment' for c in changes['data']['changes']))
        self.assertNotIn('proposed_checkpoint',changes['data'])
        self.assertEqual(service.get_moodle_changes()['status'],'ok')

    def test_core_mcp_bridge_uses_gateway_budget_without_loading_sessions(self):
        from adapters.moodle_gateway import core_mcp
        with patch.object(core_mcp,'CoreDispatcher') as dispatcher,patch.object(core_mcp,'serve') as serve,patch.dict(os.environ,{'ASSISTHUB_CORE_SOCKET':'/synthetic/core.sock'}),patch('builtins.open',side_effect=AssertionError('bridge cannot read session')):
            core_mcp.main()
        dispatcher.assert_called_once_with('/synthetic/core.sock',timeout=125)
        serve.assert_called_once_with(dispatcher.return_value)
