"""Real P1/SQLite/socket, P3 subprocess and U20. P6 Git/tree is a labelled fixture.
No Git commands execute in this suite. C0 runs the separate isolated Git gate.
"""
from dataclasses import replace
from pathlib import Path
import json
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from engineering.parallel_control.authority import Authority, Grant, PrincipalBinding, RepoBinding
from engineering.parallel_control.contracts import ResourceClaim, Operation, CandidateRun, ImpactSpec, CheckSpec, to_wire
from engineering.parallel_control.service import ControlClient, ControlService
from engineering.parallel_control.store import Store
from engineering.parallel_control.effects import ActionBinding, EffectPort, P1EffectAdapter
from engineering.parallel_control.integration import Integration
from engineering.parallel_control.ui26_workshop_deliver import DeliveryBinding, DeliveryService, DeliveryError, DeliveryMaterials, GithubMonitor, bind_accepted_candidate, git_cas_action


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='u20-', dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.version = self.root/'version'; self.version.write_text('v1')
        resource = ResourceClaim(resource_id='target:isolated', mode='exclusive', scope='host:p3')
        self.auth = Authority(
            repos=(RepoBinding(repo_id='r', root=self.root, resources=(resource,)),),
            principals=(PrincipalBinding(principal_ref='c0', role='C0', repo_id='r', grant_ref='deliver'),
                        PrincipalBinding(principal_ref='sink', role='EXECUTOR', repo_id='r', grant_ref='executor')),
            grants=(Grant(grant_ref='deliver', principal_ref='c0', repo_id='r', actions=('accept_operation',),
                          operation_ids=('run1',), resource_ids=(resource.resource_id,)),
                    Grant(grant_ref='executor', principal_ref='sink', repo_id='r',
                          actions=('settle_operation','release_resources','append_observation'),
                          operation_ids=('run1',), resource_ids=(resource.resource_id,))))
        self.ctx = self.auth.bootstrap('c0')
        self.store = Store(self.root/'state', self.auth)
        self.addCleanup(self.store.close)
        self.control = ControlService(self.store, self.store.root/'control.sock', self.auth).start()
        self.addCleanup(self.control.close)
        self.client = ControlClient(self.control.socket_path, self.auth.bind_channel('sink'))
        self.adapter = P1EffectAdapter(self.auth, self.client, 'r', 'sink')
        script = """import json,os,pathlib,sys
r=pathlib.Path(sys.argv[1]); op=os.environ['P3_OP_ID']
with (r/'count').open('a') as f:f.write(op+'\\n')
(r/'version').write_text('v2')
(r/'result').write_text(json.dumps({'op_id':op,'digest':os.environ['P3_PAYLOAD_DIGEST']}))
"""
        self.can_read = True
        def readback(op):
            if not self.can_read or not (self.root/'result').exists(): return None
            raw = json.loads((self.root/'result').read_text())
            if (raw['op_id'],raw['digest']) != (op.op_id,op.payload_digest): raise ValueError('identity mismatch')
            return 'SUCCEEDED', (str(self.root/'result'),)
        self.action = ActionBinding(name='deliver-isolated', target_ref=resource.resource_id,
            argv=(sys.executable,'-c',script,str(self.root)), cwd=self.root,
            target_version=self.version.read_text, readback=readback)
        self.port = self.make_port()
        self.manager = Integration(self.root, repo_id='r', controller_epoch=1)
        self.addCleanup(self.manager._temp.cleanup)
        self.manager._head = self.version.read_text  # frozen Git head fixture, not live Git
        self.manager._tree_matches = lambda run: True  # frozen P6 tree fixture
        self.manager._git = lambda *a,**k: self.fail('Git execution forbidden in this suite')
        checks = (CheckSpec(command_ref='unit',argv=(sys.executable,'-c','print("verified fixture")'),assertion_digest='a'),
                  CheckSpec(command_ref='smoke',argv=(sys.executable,'-c','print("smoke fixture")'),assertion_digest='b',kind='smoke'))
        impact = ImpactSpec(write_set=('src',),checks=checks,environment_ref='isolated-file-target-P6-fixture',dependency_digest='d',fixture_digest='f')
        self.run = CandidateRun(run_id='run1',base_sha='v1',candidate_sha='v2',target_sha='v1',combined_sha='v2',
            worktree=self.root,impact=impact,status='ok')
        self.manager._runs['run1'] = self.run
        self.manager._active = 'run1'
        self.evidence = self.manager.verify_candidate(self.run)
        self.accepted = True
        self.material = {'source_ref':{'provider':'isolated','id':'report'},'revision':1,'sha256':'a'*64,
            'mime':'text/plain','original_name':'report.txt','blob_ref':'blob1',
            'fetched_at':'2026-10-26T00:00:00Z','locators':[],'kind':'original'}
        self.material_allowed = True
        self.github_calls = []
        def materials(operation,payload,identity):
            if not self.material_allowed: raise DeliveryError(403,'material_forbidden')
            self.assertEqual(payload,{'session_id':'s1','request_key':'u09-existing-transfer'})
            if operation == 'lookup': return {'status':'registered','material_ref':self.material}
            return {'material_ref':self.material,'content_base64':'b2s=','bytes':2}
        self.materials = DeliveryMaterials(SimpleNamespace(call=materials),
            lambda run_id,identity:[{'output_ref':'output:report','request_key':'u09-existing-transfer'}]).call
        def github_request(path,method):
            self.assertIn((path,method),(('/api/status','GET'),('/api/refresh','POST')))
            self.github_calls.append('refresh' if path=='/api/refresh' else 'status')
            return {'status':'observed','branch':'feature','checks':{'unit':'PASS'}}
        self.github = GithubMonitor(github_request)
        self.factory = lambda run,ctx: Operation(op_id=run.run_id,kind=self.action.name,
            target_ref=self.action.target_ref,payload_digest=self.action.payload_digest,
            expected_target_version=run.target_sha,grant_ref=ctx.grant_ref,executor_ref='sink')
        self.binding = self.make_binding()
        self.delivery = DeliveryService((self.binding,))
        self.identity = {'authenticated':True,'principal':'owner','allowed_sessions':['s1'],'allowed_seats':[]}
        self.payload = {'task_id':'t1','session_id':'s1','run_id':'run1','op_id':'run1','request_key':'run1',
            'target_ref':self.action.target_ref,'action_ref':self.action.name,'expected_target_version':'v1'}

    def make_port(self):
        port = EffectPort(self.adapter,(self.action,),self.root/'receipts',self.root/'locks')
        self.addCleanup(port.close)
        return port

    def make_binding(self):
        # Frozen actual U19 .context contract; no duplicate acceptance algorithm.
        def context(task_id,identity,attempt_id=None):
            self.assertEqual((task_id,attempt_id),('t1','a1'))
            return dict(accepted=self.accepted,state='ACCEPTED' if self.accepted else 'NOT_READY',
                run_id=self.run.run_id,combined_sha=self.run.combined_sha,target_sha=self.run.target_sha,
                evidence=to_wire(self.evidence))
        acceptance=SimpleNamespace(integration=self.manager,context=context)
        return bind_accepted_candidate(acceptance=acceptance,run_id=self.run.run_id,
            task_id='t1',session_id='s1',attempt_id='a1',port=self.port,
            action_ref=self.action.name,atomic_compare_and_swap=True,
            context_for=lambda identity:self.ctx,operation_for=self.factory,
            authorize=lambda identity:identity['principal']=='owner',
            artifacts=self.materials,github=self.github)

    def call(self, operation, payload=None):
        return self.delivery.call('delivery.'+operation, payload or self.payload, self.identity)

    def test_accepted_is_not_delivered_then_real_effect_and_readback(self):
        view = self.call('describe')
        self.assertEqual(view['state'],'READY'); self.assertFalse(view['delivered'])
        result = self.call('execute')
        self.assertEqual(result['state'],'SUCCEEDED',result)
        self.assertEqual(result['observed_version'],'v2'); self.assertTrue(result['result_refs'])
        self.assertEqual((self.root/'count').read_text().splitlines(),['run1'])
        self.assertFalse(self.client.snapshot('r').claims)
        self.call('execute'); self.call('reconcile')
        self.assertEqual((self.root/'count').read_text().splitlines(),['run1'])

    def test_unknown_retains_claim_recreates_service_and_reconciles_same_id(self):
        self.can_read = False
        first = self.call('execute')
        self.assertEqual(first['state'],'UNKNOWN'); self.assertFalse(first['delivered'])
        self.assertTrue(self.client.snapshot('r').claims)
        self.port.close()
        self.port = self.make_port()
        # New service and fresh P6 object: durable accepted op preempts any
        # attempt to finalize a new effect, even though the target already moved.
        self.manager = Integration(self.root,repo_id='r',controller_epoch=1)
        self.addCleanup(self.manager._temp.cleanup)
        self.manager._runs['run1'] = self.run
        self.binding = self.make_binding(); self.delivery = DeliveryService((self.binding,))
        again = self.call('execute'); self.assertEqual(again['state'],'UNKNOWN')
        self.can_read = True
        recovered = self.call('reconcile')
        self.assertEqual(recovered['state'],'SUCCEEDED',recovered)
        self.assertEqual(recovered['op_id'],first['op_id'])
        self.assertEqual((self.root/'count').read_text().splitlines(),['run1'])

    def test_no_success_when_current_target_no_longer_matches(self):
        self.call('execute'); self.version.write_text('other')
        view = self.call('describe')
        self.assertEqual(view['state'],'UNKNOWN'); self.assertFalse(view['delivered'])

    def test_stale_target_is_never_overwritten(self):
        self.version.write_text('other')
        self.assertEqual(self.call('execute')['state'],'STALE')
        self.assertEqual(self.version.read_text(),'other')
        self.assertFalse((self.root/'count').exists())

    def test_permission_and_exact_action_version_binding(self):
        for change in ({'target_ref':'other'},{'request_key':'new-id'}, {'expected_target_version':'other'},
                       {'run_id':'new-run'},{'action_ref':'shell'}, {'op_id':'other'}):
            with self.subTest(change=change), self.assertRaises(DeliveryError):
                self.call('execute',{**self.payload,**change})
        for identity in ({'authenticated':False}, {**self.identity,'principal':'stranger'},
                         {**self.identity,'allowed_sessions':[]}):
            with self.assertRaises(DeliveryError): self.delivery.call('delivery.execute',self.payload,identity)
        self.assertFalse((self.root/'count').exists())

    def test_missing_acceptance_and_revoked_grant_do_not_launch(self):
        self.accepted=False
        with self.assertRaises(DeliveryError):self.call('execute')
        self.accepted=True
        self.auth.bind_grant(replace(self.auth.grants['deliver'],expires_at=0))
        self.assertEqual(self.call('execute')['state'],'DENIED')
        self.assertFalse((self.root/'count').exists())

    def test_material_membership_authorization_and_monitor_readonly(self):
        self.assertEqual(self.call('artifacts')['items'][0]['material_ref'],self.material)
        resolved=self.delivery.call('delivery.resolve_artifact',{'output_ref':'output:report'},self.identity)
        self.assertEqual((resolved['task_id'],resolved['item']['material_ref']),('t1',self.material))
        with self.assertRaises(DeliveryError):
            self.delivery.call('delivery.resolve_artifact',{'output_ref':'output:report'},
                               {**self.identity,'principal':'stranger'})
        self.assertEqual(self.call('preview',{**self.payload,'material_ref':self.material})['bytes'],2)
        with self.assertRaises(DeliveryError):self.call('preview',{**self.payload,'material_ref':{'blob_ref':'private'}})
        self.material_allowed=False
        with self.assertRaises(DeliveryError):self.call('preview',{**self.payload,'material_ref':self.material})
        self.call('github_refresh');self.call('github_status')
        self.assertEqual(self.github_calls,['refresh','status'])
        with self.assertRaises(DeliveryError):self.call('github_merge')
        self.assertFalse((self.root/'count').exists())

    def test_evidence_uses_real_producer_records(self):
        data = self.call('runs')
        self.assertEqual([e['outcome'] for e in data['evidence']],['PASS','PASS'])
        self.assertEqual(data['evidence'][0]['candidate_sha'],'v2')

    def test_git_binding_fixes_cas_arguments_without_executing_git(self):
        action=git_cas_action(name='git-fixture',target_ref='target:isolated',repo=self.root,
            expected_sha='a'*40,desired_sha='b'*40,receipt_root=self.root/'git-receipts',git=Path(sys.executable))
        config=json.loads(action.argv[-1])
        self.assertEqual((config['old'],config['new']),('a'*40,'b'*40))
        self.assertIn("c['new'],c['old']",action.argv[-2])
