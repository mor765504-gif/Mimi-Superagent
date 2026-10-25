"""C0-only gate: real isolated Git CAS + P6 + P3 + durable P1.
NOT run by the U20 worker (its execution contract forbids Git commands).
Run explicitly with the command in U20's CONTRACT.md, never global discover.
"""
from dataclasses import replace
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_delivery import DeliveryTests
from engineering.parallel_control.contracts import CheckSpec, ImpactSpec
from engineering.parallel_control.integration import Integration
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


if __name__=='__main__':unittest.main(verbosity=2)
