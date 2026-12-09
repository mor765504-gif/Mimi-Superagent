"""Real isolated Git CAS + P6 + P3 + durable P1.
Attempt 2 explicitly permits worker Git ONLY inside these disposable repos.
Run explicitly with the command in U20's CONTRACT.md, never global discover.
"""
from dataclasses import replace
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch
import hashlib
import json

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_delivery import DeliveryTests
from engineering.parallel_control.contracts import CheckSpec, ImpactSpec
from engineering.parallel_control.integration import Integration
from engineering.parallel_control.effects import P1EffectAdapter
from engineering.parallel_control.service import ControlClient, ControlService
from engineering.parallel_control.store import Store
from engineering.parallel_control.ui26_workshop_deliver import DeliveryService, git_cas_action


class IsolatedGitAcceptance(unittest.TestCase):
    def setUp(self):
        self.fx=DeliveryTests('test_accepted_is_not_delivered_then_real_effect_and_readback')
        self.addCleanup(self.fx.doCleanups);self.fx.setUp()
        f=self.fx
        self.repo=f.root/'repo';self.repo.mkdir()
        self.git_binary=Path(shutil.which('git')).resolve()
        self.git('init','-b','main')
        self.git('config','user.name','U20 isolated acceptance')
        self.git('config','user.email','u20@example.invalid')
        (self.repo/'src').mkdir();(self.repo/'src/value').write_text('old')
        self.git('add','src/value');self.git('commit','-m','base')
        base=self.git('rev-parse','HEAD')
        self.git('checkout','-b','candidate')
        (self.repo/'src/value').write_text('new')
        self.git('add','src/value');self.git('commit','-m','candidate')
        candidate=self.git('rev-parse','HEAD');self.git('checkout','main')
        # Real P6 prepare + checks of the actual combined worktree.
        manager=Integration(self.repo,repo_id='r',controller_epoch=1)
        self.addCleanup(manager.close)
        check=(sys.executable,'-c',"from pathlib import Path; assert Path('src/value').read_text()=='new'")
        impact=ImpactSpec(write_set=('src',),checks=(
            CheckSpec(command_ref='unit',argv=check,assertion_digest='value-new'),
            CheckSpec(command_ref='smoke',argv=check,assertion_digest='consumer-value-new',kind='smoke')),
            environment_ref='isolated-real-Git-P1-P3-P6',dependency_digest='stdlib',fixture_digest='synthetic-repo')
        run=manager.prepare_candidate(base,candidate,impact)
        self.assertEqual(run.status,'ok',run)
        records=manager.verify_candidate(run)
        self.assertEqual([r.outcome for r in records],['PASS','PASS'])
        # Operation UUID comes from the actual producer. Grants remain host-only.
        for grant_name in ('deliver','executor'):
            f.auth.bind_grant(replace(f.auth.grants[grant_name],operation_ids=(run.run_id,)))
        f.port.close()
        action=git_cas_action(name='deliver-isolated',target_ref=f.action.target_ref,
            repo=self.repo,expected_sha=run.target_sha,desired_sha=run.combined_sha,
            receipt_root=f.root/'git-results',git=self.git_binary)
        native_readback=action.readback
        self.native_readback=native_readback
        self.readback_available=True
        f.action=replace(action,readback=lambda op:native_readback(op) if self.readback_available else None)
        f.port=f.make_port();f.manager=manager;f.run=run;f.evidence=records
        f.binding=f.make_binding();f.delivery=DeliveryService((f.binding,))
        f.payload.update(run_id=run.run_id,op_id=run.run_id,request_key=run.run_id,
                         expected_target_version=run.target_sha)

    def git(self,*args):
        result=subprocess.run([str(self.git_binary),'-C',str(self.repo),'-c','core.hooksPath=/dev/null',*args],
            stdin=subprocess.DEVNULL,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        return result.stdout.strip()

    def test_real_atomic_cas_and_authoritative_readback(self):
        f=self.fx
        self.assertFalse(f.call('describe')['delivered'])
        view=f.call('execute')
        self.assertEqual(view['state'],'SUCCEEDED',view)
        self.assertEqual(self.git('rev-parse','refs/heads/main'),f.run.combined_sha)
        self.assertTrue(view['result_refs'])
        f.call('execute');f.call('reconcile')
        self.assertEqual(len(f.client.snapshot('r').operations),1)
        self.assertEqual(len(list((f.root/'git-results').glob('*.json'))),1)

    def test_real_target_race_never_overwrites(self):
        f=self.fx
        (self.repo/'another').write_text('concurrent writer')
        self.git('add','another');self.git('commit','-m','target advanced')
        advanced=self.git('rev-parse','HEAD')
        self.assertEqual(f.call('execute')['state'],'STALE')
        self.assertEqual(self.git('rev-parse','refs/heads/main'),advanced)
        self.assertFalse(f.client.snapshot('r').operations)

    def test_real_unknown_new_host_recovers_only_same_operation(self):
        f=self.fx;self.readback_available=False
        first=f.call('execute');self.assertEqual(first['state'],'UNKNOWN',first)
        self.assertTrue(f.client.snapshot('r').claims)
        f.port.close();f.port=f.make_port()
        f.manager=Integration(self.repo,repo_id='r',controller_epoch=1)
        # U19 must restore this exact producer-owned candidate; no new candidate
        # preparation/ID replaces the already accepted operation.
        f.manager._runs[f.run.run_id]=f.run
        self.addCleanup(f.manager._temp.cleanup)
        f.binding=f.make_binding();f.delivery=DeliveryService((f.binding,))
        self.assertEqual(f.call('execute')['state'],'UNKNOWN')
        self.readback_available=True
        recovered=f.call('reconcile')
        self.assertEqual(recovered['state'],'SUCCEEDED',recovered)
        self.assertEqual(recovered['op_id'],first['op_id'])
        self.assertEqual(len(f.client.snapshot('r').operations),1)
        self.assertFalse(f.client.snapshot('r').claims)

    def restart_host(self):
        f=self.fx
        f.port.close()
        f.control.close(); f.store.close()
        f.store=Store(f.root/'state',f.auth); self.addCleanup(f.store.close)
        f.control=ControlService(f.store,f.store.root/'control.sock',f.auth).start()
        self.addCleanup(f.control.close)
        f.client=ControlClient(f.control.socket_path,f.auth.bind_channel('sink'))
        f.adapter=P1EffectAdapter(f.auth,f.client,'r','sink')
        fresh=git_cas_action(name=f.action.name,target_ref=f.action.target_ref,
            repo=self.repo,expected_sha=f.run.target_sha,desired_sha=f.run.combined_sha,
            receipt_root=f.root/'git-results',git=self.git_binary)
        self.assertEqual(fresh.payload_digest,f.action.payload_digest)
        self.native_readback=fresh.readback
        f.action=replace(fresh,readback=lambda op:self.native_readback(op) if self.readback_available else None)
        f.port=f.make_port()
        f.manager=Integration(self.repo,repo_id='r',controller_epoch=1)
        f.manager._runs[f.run.run_id]=f.run
        self.addCleanup(f.manager._temp.cleanup)
        f.binding=f.make_binding(); f.delivery=DeliveryService((f.binding,))

    def test_crash_after_cas_before_receipt_recovers_same_op_without_second_effect(self):
        f=self.fx
        original_popen=subprocess.Popen
        launches=[]
        children=[]
        prefix='''import os,subprocess
_run=subprocess.run
def interrupted(*args,**kwargs):
 r=_run(*args,**kwargs)
 if 'update-ref' in args[0] and r.returncode==0: os._exit(91)
 return r
subprocess.run=interrupted
'''
        def crash_driver(argv,*args,**kwargs):
            if tuple(argv)==f.action.argv:
                launches.append(tuple(argv))
                argv=(*argv[:2],prefix+argv[2],*argv[3:])
                child=original_popen(argv,*args,**kwargs)
                children.append(child)
                return child
            return original_popen(argv,*args,**kwargs)
        self.readback_available=False
        with patch('subprocess.Popen',side_effect=crash_driver):
            first=f.call('execute')
        self.assertEqual(first['state'],'UNKNOWN',first)
        self.assertEqual(self.git('rev-parse','refs/heads/main'),f.run.combined_sha)
        self.assertEqual(len(launches),1)
        self.assertEqual(children[0].returncode,91,'injected death must occur after successful Git CAS')
        self.assertFalse(list((f.root/'git-results').glob('*.json')))
        self.assertTrue(f.client.snapshot('r').claims)
        self.restart_host(); self.readback_available=True
        with patch('subprocess.Popen',side_effect=crash_driver):
            recovered=f.call('reconcile')
            self.assertEqual(recovered['state'],'SUCCEEDED',recovered)
            self.assertEqual(recovered['op_id'],first['op_id'])
            self.assertTrue(recovered['result_refs'])
            self.assertEqual(f.call('execute')['state'],'SUCCEEDED')
            self.assertEqual(f.call('reconcile')['state'],'SUCCEEDED')
        self.assertEqual(len(launches),1,'recovery must not relaunch the effect')
        self.assertEqual(len(f.client.snapshot('r').operations),1)
        self.assertFalse(f.client.snapshot('r').claims)

    def proof_ref(self):
        return 'refs/ui26-delivery/'+hashlib.sha256(self.fx.run.run_id.encode()).hexdigest()

    def receipt_path(self):
        return self.fx.root/'git-results'/(hashlib.sha256(self.fx.run.run_id.encode()).hexdigest()+'.json')

    def test_matching_target_without_this_operation_proof_is_unknown(self):
        f=self.fx
        # Independent writer, not the P3 driver, produces exactly the same SHA.
        self.git('update-ref','refs/heads/main',f.run.combined_sha,f.run.target_sha)
        op=f.factory(f.run,f.ctx)
        self.assertIsNone(self.native_readback(op))
        self.assertFalse(self.receipt_path().exists())
        # Even a nominal standalone receipt is no substitute for atomic proof.
        self.receipt_path().write_text(json.dumps({'op_id':op.op_id,'digest':op.payload_digest,'exit':0}))
        self.assertIsNone(self.native_readback(op))
        self.receipt_path().write_text('{"op_id":')
        self.assertIsNone(self.native_readback(op),'a torn receipt alone is not proof')

    def test_torn_receipt_recovers_only_with_atomic_operation_proof(self):
        f=self.fx
        self.assertEqual(f.call('execute')['state'],'SUCCEEDED')
        self.receipt_path().write_text('{"op_id":')
        self.restart_host()
        result=f.call('reconcile')
        self.assertEqual(result['state'],'SUCCEEDED',result)
        self.assertEqual(result['op_id'],f.run.run_id)
        self.assertTrue(result['result_refs'])

    def test_proof_identity_and_receipt_identity_cannot_be_adopted(self):
        f=self.fx
        self.assertEqual(f.call('execute')['state'],'SUCCEEDED')
        op=f.factory(f.run,f.ctx)
        raw=json.loads(self.receipt_path().read_text()); original=dict(raw)
        for key in ('op_id','digest'):
            self.receipt_path().write_text(json.dumps({**original,key:'different'}))
            with self.assertRaisesRegex(ValueError,'receipt identity'):
                self.native_readback(op)
        self.receipt_path().write_text(json.dumps(original))
        proof=json.loads(self.git('cat-file','blob',self.proof_ref()))
        for key in ('op_id','digest','ref','old','new'):
            wrong=json.dumps({**proof,key:'different'})
            blob=subprocess.run([str(self.git_binary),'-C',str(self.repo),'hash-object','-w','--stdin'],
                input=wrong,capture_output=True,text=True,check=True).stdout.strip()
            self.git('update-ref',self.proof_ref(),blob)
            with self.assertRaisesRegex(ValueError,'Git proof identity'):
                self.native_readback(op)
        with self.assertRaisesRegex(ValueError,'operation identity'):
            self.native_readback(replace(op,payload_digest='different'))

    def test_valid_proof_does_not_hide_target_change(self):
        f=self.fx
        self.assertEqual(f.call('execute')['state'],'SUCCEEDED')
        self.receipt_path().unlink()
        self.git('update-ref','refs/heads/main',f.run.target_sha,f.run.combined_sha)
        self.restart_host()
        result=f.call('reconcile')
        self.assertEqual(result['state'],'UNKNOWN',result)
        self.assertFalse(result['delivered'])
        self.assertEqual(self.git('rev-parse','refs/heads/main'),f.run.target_sha)

    def test_atomic_sink_race_leaves_no_operation_proof(self):
        f=self.fx
        # Inject the race INSIDE the driver, after P3's final version precheck.
        original_popen=subprocess.Popen
        prefix='''import subprocess
_run=subprocess.run
def racing(*args,**kwargs):
 if 'update-ref' in args[0]:
  c=globals()['c']
  _run([c['git'],'-C',c['repo'],'update-ref',c['ref'],c['new'],c['old']],check=True)
 return _run(*args,**kwargs)
subprocess.run=racing
'''
        def race_driver(argv,*args,**kwargs):
            if tuple(argv)==f.action.argv:
                argv=(*argv[:2],prefix+argv[2],*argv[3:])
            return original_popen(argv,*args,**kwargs)
        with patch('subprocess.Popen',side_effect=race_driver):
            result=f.call('execute')
        # P3 records the failed CAS; P6 projects it as STALE_CANDIDATE once
        # authoritative target readback detects the concurrent target version.
        self.assertEqual(result['state'],'STALE',result)
        self.assertEqual(result['reason'],'STALE_CANDIDATE')
        self.assertEqual(f.adapter.operation(f.run.run_id).state,'FAILED')
        self.assertEqual(self.git('rev-parse','refs/heads/main'),f.run.combined_sha)
        self.assertNotEqual(json.loads(self.receipt_path().read_text())['exit'],0)
        exists=subprocess.run([str(self.git_binary),'-C',str(self.repo),'show-ref','--verify',self.proof_ref()],
            capture_output=True,text=True)
        self.assertNotEqual(exists.returncode,0,'failed target CAS must not publish proof')


if __name__=='__main__':unittest.main(verbosity=2)
