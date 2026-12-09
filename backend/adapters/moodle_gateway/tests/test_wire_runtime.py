from core.tests.authority_fixture import school_binding, trusted_tools
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
import zipfile
import subprocess
from datetime import datetime, timezone
from unittest.mock import patch
from types import SimpleNamespace
from adapters.moodle_gateway.tests.fakes import REF, FakeNode, bundle, result, host_context, evidence
from assisthub_core.store import Store
from assisthub_core import contracts
from assisthub_core.tools.registry import ToolContext, call_tool
from assisthub_core.store import open_reader
from adapters.secretary_school import core_runtime


def native_cli(directory, *, duplicate_catalog=False):
    """Private JSONL wrapper: real native modules, synthetic lower transport only."""
    root = Path(__file__).resolve().parents[3]
    entry = directory / 'native.mjs'
    entry.write_text('''
import {createInterface} from 'node:readline';
import {pathToFileURL} from 'node:url';
globalThis.fetch=async()=>{throw Error('external fetch forbidden');};
const root=ROOT;
const {handleWireRequest}=await import(pathToFileURL(root+'/attendance/moodle/gateway/wire_cli.mjs').href);
const {GatewayResult}=await import(pathToFileURL(root+'/attendance/moodle/gateway/contracts.mjs').href);
const {synthetic}=await import(pathToFileURL(root+'/attendance/moodle/gateway/tests/fixtures/cli/synthetic.mjs').href);
const lines=createInterface({input:process.stdin,crlfDelay:Infinity});let input;
for await(const line of lines){input=JSON.parse(line);break;}lines.close();
const local=synthetic();
local.object.html='<div id="region-main"><div class="activity-dates"><strong>Due:</strong> <time datetime="2026-10-15T04:00:00Z">15 October 2026</time></div><p>Verbatim synthetic assignment requirements.</p></div>';
local.object.fetched_at=new Date().toISOString();
local.host.exportDir=process.env.SYNTHETIC_EXPORT_DIR;
const ajax=local.host.transport.ajax;
local.host.transport.ajax=async calls=>{
  if(calls[0].methodname==='core_course_get_updates_since')return calls.map(()=>GatewayResult({protocol_version:'moodle-gateway/v1',request_id:'lower-updates',outcome:'ok',data:{instances:[]},coverage_gaps:[],evidence:[],error:null}));
  const values=await ajax(calls);
  if(DUPLICATE)for(const value of values)if(value.data?.cm)value.data.cm.push({...value.data.cm[0],instance:999});
  return values;
};
const value=await handleWireRequest(input,local.host);
process.stderr.write(JSON.stringify({native_entry:root+'/attendance/moodle/gateway/wire_cli.mjs',native_assignment:root+'/attendance/moodle/gateway/assignment.mjs',native_content:root+'/attendance/moodle/gateway/content.mjs',lower_transport:root+'/attendance/moodle/gateway/tests/fixtures/cli/synthetic.mjs',calls:local.calls})+'\\n');
process.stdout.write(JSON.stringify(value)+'\\n');
'''.replace('ROOT', json.dumps(str(root))).replace('DUPLICATE', str(duplicate_catalog).lower()))
    return entry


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
        ctx=ToolContext(lambda:open_reader(self.store.db_path),{},owner_ref='synthetic-owner',moodle_gateway=service,**trusted_tools(principal='synthetic-owner'))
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
        school_ref=school_binding(server,'synthetic-owner')
        self.assertEqual(handler._call_tool(server.store,{'binding_ref':school_ref,'name':'search_moodle','args':{'query':'Synthetic','freshness':'current'}})['status'],'ok')
        seen=[]
        def legacy_tool(name,args,ctx):
            seen.append((ctx.owner_ref,ctx.scope));return contracts.make_tool_response(name,'empty',ctx.now().isoformat())
        with patch('assisthub_core.tools.registry.call_tool',side_effect=legacy_tool):
            auth=trusted_tools()
            server.tool_authority=auth['authority']
            handler._call_tool(server.store,{'binding_ref':auth['binding_ref'],'name':'get_tasks','args':{}})
        self.assertEqual(seen,[('legacy','shared')])

    def test_actual_node_jsonl_to_core_bundle_cache_export_original_bytes(self):
        from adapters.moodle_gateway.node_client import NodeGatewayClient
        root=Path(__file__).resolve().parents[3]
        cfg=copy.deepcopy(self.config);cfg.update(account_ref='synthetic-account',site_ref='synthetic-site')
        node=NodeGatewayClient(['node',str(native_cli(self.root))],env={
            'PATH':os.environ['PATH'],'SYNTHETIC_EXPORT_DIR':cfg['staging_dir'],
            'NODE_OPTIONS':os.environ.get('NODE_OPTIONS','')})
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


class N1NativeRuntime(unittest.TestCase):
    """Actual Core dispatch -> JSONL -> G3 -> Store adoption and receipts."""
    def setUp(self):
        from adapters.moodle_gateway.runtime import StorePort
        from adapters.moodle_gateway.service import MoodleGatewayService
        from adapters.moodle_gateway.node_client import NodeGatewayClient
        from adapters.secretary_school.core_port import MoodleCorePort
        import importlib
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.host = host_context(self.root)
        self.host.update(account_ref='synthetic-account', site_ref='synthetic-site')
        Path(self.host['staging_dir']).mkdir(mode=0o700)
        self.store = Store(self.root/'native.db', self.root/'blobs'); self.addCleanup(self.store.close)
        self.port = StorePort(self.store, self.host, {'ASSISTHUB_MATERIAL_STAGING_DIR':self.host['staging_dir']})
        self.native_records = []
        self.byte_failure = None
        repository = Path(__file__).resolve().parents[3]
        origins = {}
        for name in ('assisthub_core.store', 'assisthub_core.tools.moodle_gateway',
                     'adapters.secretary_school.core_port', 'adapters.moodle_gateway.service',
                     'adapters.moodle_gateway.runtime', 'adapters.moodle_gateway.node_client'):
            module = importlib.import_module(name)
            self.assertTrue(Path(module.__file__).resolve().is_relative_to(repository), module.__file__)
            origins[name] = module.__file__
        print('N1_MODULE_ORIGINS '+json.dumps(origins))

        def runner(argv, **kwargs):
            completed = subprocess.run(argv, **kwargs)
            record = dict(argv=argv, request=json.loads(kwargs['input']), exit_code=completed.returncode,
                          stdout=completed.stdout, stderr=completed.stderr)
            self.native_records.append(record)
            print('N1_NATIVE_RECORD '+json.dumps(record))
            self.assertEqual(completed.returncode, 0, completed.stderr)
            origins = json.loads(completed.stderr)
            for key in ('native_entry','native_assignment','native_content','lower_transport'):
                self.assertTrue(Path(origins[key]).resolve().is_relative_to(repository))
            if self.byte_failure:
                raw = json.loads(completed.stdout)
                date = next(c for c in raw['data']['content']['components'] if c['name']=='dates')['evidence_refs'][0]
                path = Path(self.host['staging_dir'])/date['blob_ref'].rsplit('/',1)[-1]
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), date['sha256'])
                if self.byte_failure == 'tamper':
                    path.write_bytes(path.read_bytes()+b'\nchanged after native staging')
                else:
                    path.unlink()
            return completed

        self.node = NodeGatewayClient(['node',str(native_cli(self.root))], env={
            'PATH':os.environ['PATH'],'SYNTHETIC_EXPORT_DIR':self.host['staging_dir'],
            'NODE_OPTIONS':os.environ.get('NODE_OPTIONS','')}, runner=runner)
        self.gateway = MoodleGatewayService(self.node,self.port,host_ctx=self.host,
            publisher=None,packager=None,clock=lambda:datetime.now(timezone.utc))
        core = SimpleNamespace(store=self.store,moodle_gateway=self.gateway,
            moodle_gateway_owner_ref=self.host['owner_ref'],tool_scope='shared')
        self.core = MoodleCorePort(core,owner=self.host['owner_ref'],binding_ref=school_binding(core,self.host['owner_ref']))
        self.ref = dict(site_ref=self.host['site_ref'],account_ref=self.host['account_ref'],
                        course_id=41,kind='course_module',object_id=71)

    def read(self, ref=None):
        response = self.core.call('read_moodle',dict(object_ref=ref or self.ref,freshness='current'))
        contracts.validate_tool_response(response)
        public = json.dumps(response)
        self.assertNotIn(str(self.root), public); self.assertNotIn('staging:', public)
        self.assertNotIn('originals', response.get('data') or {})
        return response

    def verify_durable(self, ref):
        from adapters.moodle_gateway.contract import to_material_ref
        from assisthub_core.tools.moodle_gateway import latest_object, _identity
        response = self.read(ref)
        self.assertEqual(response['status'],'ok',response)
        self.assertEqual(response['pending_count'],0)
        self.assertEqual(response['data']['object_ref'],ref)
        content = response['data']['content']
        self.assertEqual(content['assignment_ref'],dict(self.ref,kind='assignment',object_id=101))
        self.assertTrue(content['coverage']['complete_within_scope'])
        dates = next(c for c in content['components'] if c['name']=='dates')
        self.assertEqual(dates['status'],'fetched')
        self.assertEqual(dates['data']['due']['value'],'2026-10-15T04:00:00Z')
        self.assertTrue(dates['evidence_refs'])
        self.assertEqual(len(self.native_records),1)
        self.assertEqual(self.native_records[0]['request']['params'],dict(object_ref=ref,freshness='current'))
        event = latest_object(self.store.conn,'moodle:'+_identity('moodle_object',ref))
        self.assertIsNotNone(event); self.assertTrue(event['last_confirmed_at'])
        receipt = self.store.conn.execute('SELECT r.*, e.idempotency_key AS source_key, e.payload_json '
            'FROM receipts r JOIN source_events e ON e.id=r.event_id WHERE e.id=?',(event['id'],)).fetchone()
        self.assertIsNotNone(receipt)
        self.assertEqual(receipt['idempotency_key'],receipt['source_key'])
        self.assertEqual(receipt['content_hash'],contracts.content_hash(json.loads(receipt['payload_json'])))
        self.assertIn(receipt['status'],contracts.SPOOL_RELEASABLE)
        native_date = next(c for c in json.loads(self.native_records[0]['stdout'])['data']['content']['components'] if c['name']=='dates')['evidence_refs'][0]
        for ev in dates['evidence_refs']:
            self.assertEqual(ev['kind'],'web_snapshot'); self.assertEqual(ev['mime'],'text/html')
            self.assertEqual(ev['source_ref'],ref)
            self.assertEqual(ev['cmid'],71); self.assertEqual(ev['module_instance_id'],101)
            self.assertEqual(ev['sha256'],native_date['sha256'])
            self.assertEqual(ev['blob_ref'],'blob:'+ev['sha256'])
            self.assertEqual(ev,dict(native_date,blob_ref='blob:'+native_date['sha256']))
            data = self.port.read_blob(to_material_ref(ev))
            self.assertEqual(hashlib.sha256(data).hexdigest(),ev['sha256'])
            self.assertIn(b'2026-10-15T04:00:00Z',data)
            meta = next(b for b in event['blob_refs'] if b['sha256']==ev['sha256'])
            self.assertEqual(meta,dict(sha256=ev['sha256'],media_type=ev['mime'],bytes=len(data)))
            self.assertEqual(next(c for c in event['payload']['content']['content']['components'] if c['name']=='dates')['evidence_refs'][0]['blob_ref'],ev['blob_ref'])
        original = content['attachments'][0]
        self.assertTrue(self.port.read_blob(to_material_ref(original)).startswith(b'%PDF-'))
        print('N1_CONFIRMED_SOURCE '+json.dumps(dict(requested_ref=ref,event_id=event['id'],
            source_event_id=event['source_event_id'],receipt_key=receipt['idempotency_key'],
            receipt_hash=receipt['content_hash'],receipt_status=receipt['status'],date_evidence=dates['evidence_refs'],blob_refs=event['blob_refs'])))

    def test_n1_exact_cmid_actual_core_native_store_chain(self):
        self.verify_durable(self.ref)

    def test_n1_independent_assignment_actual_core_native_store_control(self):
        self.verify_durable(dict(self.ref,kind='assignment',object_id=101))

    def test_n1_tampered_snapshot_hash_cannot_confirm_source(self):
        self.byte_failure = 'tamper'
        response = self.read()
        self.assertEqual(response['status'],'unavailable',response)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM source_events').fetchone()[0],0)

    def test_n1_missing_snapshot_bytes_cannot_confirm_source(self):
        self.byte_failure = 'missing'
        response = self.read()
        self.assertEqual(response['status'],'unavailable',response)
        self.assertIsNone(response['data'])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM source_events').fetchone()[0],0)

    def test_n1_adoption_outage_retains_private_recovery_not_complete(self):
        from assisthub_core.core_protocol import CoreUnavailable
        def unavailable(*args, **kwargs):
            raise CoreUnavailable('synthetic_adoption_outage')
        self.port.adopt_original = unavailable
        response = self.read()
        self.assertEqual(response['status'],'unknown',response)
        self.assertEqual(response['pending_count'],1)
        self.assertFalse(response['data']['content']['coverage']['complete_within_scope'])
        self.assertTrue(any('adoption_pending' in gap for gap in response['coverage_gaps']))
        dates = next(c for c in response['data']['content']['components'] if c['name']=='dates')
        self.assertEqual(dates['evidence_refs'],[])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM source_events').fetchone()[0],0)
        self.assertTrue(any(Path(self.host['spool_dir']).rglob('*.json')))

    def test_n1_wrong_or_unknown_catalog_identity_cannot_confirm_source(self):
        for wrong in (dict(self.ref,site_ref='foreign'),dict(self.ref,account_ref='foreign'),
                      dict(self.ref,course_id=42),dict(self.ref,object_id=999)):
            response = self.read(wrong)
            self.assertEqual(response['status'],'unavailable',response)
        for record in self.native_records:
            self.assertFalse(any(call.get('route')=='object' for call in json.loads(record['stderr'])['calls']))
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM source_events').fetchone()[0],0)

    def test_n1_ambiguous_duplicate_catalog_cannot_confirm_source(self):
        native_cli(self.root,duplicate_catalog=True)
        response = self.read()
        self.assertEqual(response['status'],'unavailable',response)
        self.assertFalse(any(call.get('route')=='object' for call in json.loads(self.native_records[0]['stderr'])['calls']))
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM source_events').fetchone()[0],0)
