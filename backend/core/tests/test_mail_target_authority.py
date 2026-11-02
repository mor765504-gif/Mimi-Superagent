"""T08 synthetic source accounts, real host admission/Store/restart, no new grants."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from assisthub_core import interpretation as i, waiting
from assisthub_core.service_host import ServiceRejected
from assisthub_core.store import Store
from adapters.google_sources import gmail
from core.tests.test_mail_interpretation_wiring import NOW

ACCOUNTS=('a@example.invalid','b@example.invalid')
TABLES=('tasks','task_events','waiting','waiting_events','events','cases','case_events',
        'case_relations','context_items','context_events','interpretation_receipts')


class MailTargetAuthorityTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='t08-')
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.open()
        self.addCleanup(lambda:self.store.close())

    def open(self):
        self.store=Store(self.root/'db',self.root/'blobs')
        self.host=i.MailInterpretationService(self.store,{str(n):dict(owner_ref='legacy',scope='shared',
            account_ref=account,read=True,write=True) for n,account in enumerate(ACCOUNTS)},clock=lambda:NOW)

    def source(self, mid, account=0, thread='t', text='Application completed.'):
        message=dict(id=mid,threadId=thread,snippet=text,payload={})
        return self.store.ingest(gmail.semantic_observation_envelope(message,dict(id=thread,messages=[message]),
            NOW.isoformat(),account_ref=ACCOUNTS[account]))['receipt_id']

    def apply(self, receipt, effects, targets=(), account=0):
        return self.host.call('apply',dict(receipt_id=receipt,effects=effects,expected_versions=[
            dict(object_kind=kind,object_id=item[kind+'_id'],version=item['version']) for kind,item in targets]),
            str(account),privileged=True)

    def create(self, kind='waiting', account=0, thread='t', mid='origin'):
        receipt=self.source(mid,account,thread)
        args=dict(subject='Same subject',counterparty='Same contact') if kind=='waiting' else dict(title='Same subject')
        result=self.apply(receipt,[dict(type='record_'+kind,args=args)],account=account)
        self.assertTrue(result['applied'],result)
        return result['effects'][0]['receipt'][kind]

    def snapshot(self):
        return {t:[tuple(r) for r in self.store.conn.execute('SELECT * FROM '+t+' ORDER BY rowid')] for t in TABLES}

    def update(self, item, kind='waiting'):
        return dict(type='update_waiting',args=dict(waiting_id=item['waiting_id'],status='done')) if kind=='waiting' else dict(
            type='complete_task',args=dict(task_id=item['task_id']))

    def refused(self, receipt, effects, targets, *, account=0, reason='mail_target_authority_unresolved'):
        before=self.snapshot()
        result=self.apply(receipt,effects,targets,account)
        self.assertEqual((result['applied'],result['reason']),(False,reason),result)
        self.assertEqual(self.snapshot(),before)
        self.assertFalse(self.store.conn.in_transaction)

    def test_direct_commit_boundary_six_crossed_cells_and_restart_positives(self):
        targets=[self.create(account=n,thread='t'+str(n),mid='o'+str(n)) for n in (0,1)]
        self.store.close();self.open()
        for account in (0,1):
            for thread in (0,1):
                for target in (0,1):
                    if account==thread==target: continue
                    with self.subTest(account=account,thread=thread,target=target):
                        item=targets[target];rid=self.source('cross'+str(account)+str(thread)+str(target),account,'t'+str(thread))
                        # A raw host request bypasses all model/candidate filtering.
                        self.refused(rid,[self.update(item)],[('waiting',item)],account=account)
        before=self.snapshot();self.store.close();self.open()
        self.assertEqual(self.snapshot(),before)
        for n,item in enumerate(targets):
            rid=self.source('positive'+str(n),n,'t'+str(n))
            original=self.apply(rid,[self.update(item)],[('waiting',item)],n)
            self.assertTrue(original['applied'],original)
            self.store.command('update_waiting',dict(waiting_id=item['waiting_id'],status='waiting'),NOW)
            self.source('positive'+str(n),n,'changed',text='Source changed after commit')
            before=self.snapshot();self.store.close();self.open()
            self.assertEqual(self.apply(rid,[self.update(item)],[('waiting',item)],n),original)
            self.assertEqual(self.snapshot(),before)

    def test_all_effects_preflight_and_task_account_thread_binding(self):
        item=self.create(kind='task')
        for account,thread in ((0,'other'),(1,'t')):
            rid=self.source('cross-task'+str(account),account,thread)
            with patch.object(waiting,'record_waiting',wraps=waiting.record_waiting) as child:
                self.refused(rid,[dict(type='record_waiting',args=dict(subject='Must not execute')),self.update(item,'task')],
                    [('task',item)],account=account)
                child.assert_not_called()
        self.assertTrue(self.apply(self.source('task-good'),[self.update(item,'task')],[('task',item)])['applied'])

    def test_unbound_manual_target_and_claimed_origin_do_not_grant_mail_authority(self):
        item=self.store.command('record_waiting',dict(subject='Same subject',origin='account:'+ACCOUNTS[0]),NOW)['waiting']
        self.refused(self.source('manual'),[self.update(item)],[('waiting',item)])
        # Explicit user commands retain their original authority.
        self.assertTrue(self.store.command('update_waiting',dict(waiting_id=item['waiting_id'],status='done'),NOW)['applied'])

    def test_source_change_after_basis_and_missing_thread_are_zero_effects(self):
        item=self.create();rid=self.source('proposal')
        basis=self.host.call('basis',dict(receipt_id=rid),'0',privileged=True)
        self.assertEqual([r['object_id'] for r in basis['subject_candidates']],[item['waiting_id']])
        self.source('proposal',thread='other')
        self.refused(rid,[self.update(item)],[('waiting',item)],reason='stale_observation')
        self.refused(self.source('missing',thread=None),[self.update(item)],[('waiting',item)])

    def test_origin_latest_thread_change_revokes_proof_across_restart(self):
        item=self.create();rid=self.source('pending')
        self.source('origin',thread='rebound')
        self.store.close();self.open()
        self.refused(rid,[self.update(item)],[('waiting',item)])
        self.assertEqual(self.host.call('basis',dict(receipt_id=rid),'0',privileged=True)['subject_candidates'],[])

    def test_uncommitted_source_cas_and_changed_replay_intent(self):
        item=self.create();rid=self.source('pending')
        self.store.command('update_waiting',dict(waiting_id=item['waiting_id'],status='received'),NOW)
        self.refused(rid,[self.update(item)],[('waiting',item)],reason='version_conflict')
        item=waiting._row(self.store.conn,item['waiting_id'])
        original=self.apply(rid,[self.update(item)],[('waiting',item)])
        self.assertTrue(original['applied'])
        changed=self.update(item);changed['args']['status']='cancelled'
        self.refused(rid,[changed],[('waiting',item)],reason='idempotency_conflict')
        self.host.bindings['0']['write']=False
        before=self.snapshot()
        with self.assertRaises(ServiceRejected):self.apply(rid,[self.update(item)],[('waiting',item)])
        self.assertEqual(self.snapshot(),before)

    def test_basis_filters_accounts_threads_and_unknown_targets(self):
        good=self.create();self.create(account=1,mid='b');self.create(thread='other',mid='c')
        self.store.command('record_task',dict(title='Same subject'),NOW)
        basis=self.host.call('basis',dict(receipt_id=self.source('basis')),'0',privileged=True)
        self.assertEqual([r['object_id'] for r in basis['subject_candidates']],[good['waiting_id']])
        self.assertTrue(basis['coverage']['complete'])

    def test_missing_success_receipt_cannot_be_replaced_by_source_ref_claim(self):
        item=self.create()
        self.store.conn.execute('DELETE FROM interpretation_receipts')
        self.refused(self.source('missing-proof'),[self.update(item)],[('waiting',item)])

    def test_candidate_limit_stays_incomplete_when_unbound_rows_are_filtered(self):
        for n in range(129):self.store.command('record_task',dict(title='Manual '+str(n)),NOW)
        basis=self.host.call('basis',dict(receipt_id=self.source('limit')),'0',privileged=True)
        self.assertEqual(basis['subject_candidates'],[])
        self.assertEqual(basis['coverage'],dict(complete=False,gaps=['candidate_limit']))


if __name__=='__main__':unittest.main()
