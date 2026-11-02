"""S2 source/producer/component controls; test-only Store routing, no socket acceptance."""
import tempfile
import unittest
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
from assisthub_core import admin_cases,cases,context,contracts as c,tasks,waiting,projections
from assisthub_core.interpretation import apply_interpretation,apply_mail_interpretation,MailInterpretationService
from assisthub_core.store import Store
from adapters.google_sources import gmail,semantic_mail
from adapters.google_sources.tests.test_mail_safety import Model,message
from adapters.google_sources.tests.test_semantic_mail import admin_response,response

NOW=datetime(2026,10,7,tzinfo=timezone.utc)


class StateConvergenceTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.store=Store(self.root/'core.db',self.root/'blobs')
        self.addCleanup(self.tmp.cleanup);self.addCleanup(self.store.close)
        self.service=MailInterpretationService(self.store,{'mail-reader':{'owner_ref':'legacy','scope':'shared',
            'account_ref':'student@example.edu','read':True,'write':True}},clock=lambda:NOW)

    def create_case(self,title,key):
        with patch.dict(context.COMMANDS,cases.COMMANDS):
            return self.store.command('record_case',{'kind':'visa','subject':title,'lifecycle':'open',
                'outcome':None,'request_key':key},NOW)['case']

    def mail_envelope(self,mid,text,**kwargs):
        # Distinct source events in the same actual application thread.
        msg=message(mid,text,subject='Visa application',received=NOW.isoformat(),thread='visa-application-thread')
        return gmail.semantic_observation_envelope(msg,{'id':msg['threadId'],'messages':[msg]},
            NOW.isoformat(),account_ref='student@example.edu',**kwargs)

    def bound_visa_fixture(self,item):
        text='Visa application is preparing.'
        fact={'case_id':item['case_id'],'phase':'preparing'}
        candidate=semantic_mail.build_admin_observation({'message_id':'m','subject':'Visa application',
            'text':text,'body_complete':True,'attachments':[]},
            {'complete':True,'scope_resolved':True,'case_candidates_complete':True},
            cases.get_cases(self.store.conn,owner_ref='legacy',scope='shared'),
            Model(admin_response(fact,{'phase':text})))
        self.assertEqual(candidate['admin_observation'],fact,candidate['unresolved'])
        env=self.mail_envelope('m',text,admin_candidate=candidate)
        ingest=self.store.ingest(env)
        self.assertEqual(ingest['status'],'accepted')
        basis=self.service.call('basis',{'receipt_id':ingest['receipt_id']},'mail-reader',privileged=True)
        # Actual host apply persists successful creation children and source refs.
        with patch.dict(context.COMMANDS,{'apply_mail_interpretation':apply_mail_interpretation}):
            created=self.service.call('apply',{'receipt_id':ingest['receipt_id'],'expected_versions':[],
                'effects':[{'type':'record_task','args':{'title':'Visa application form'}},
                           {'type':'record_waiting','args':{'subject':'Visa application response','counterparty':'Same office'}}]},
                'mail-reader',privileged=True)
        self.assertTrue(created['applied'],created)
        # The existing admin evaluator establishes current business Context and
        # its typed relation atomically; a Case ID/title alone grants nothing.
        with patch.dict(context.COMMANDS,{'set_admin_phase':admin_cases.set_admin_phase}):
            phase=self.store.command('set_admin_phase',{'case_id':item['case_id'],
                'expected_case_version':item['version'],'expected_phase_version':0,'phase':'preparing',
                'observation_ref':basis['observation_ref'],'request_key':semantic_mail.admin_observation_request_key(
                    env,item['case_id'],'set_admin_phase',owner_ref='legacy',scope='shared')},
                NOW,owner_ref='legacy',scope='shared')
        self.assertTrue(phase['applied'],phase)
        return created['effects'][0]['receipt']['task'],created['effects'][1]['receipt']['waiting']

    def apply_mail(self,index,text,effects,event):
        mid='m'+str(index)
        ingest=self.store.ingest(self.mail_envelope(mid,text))
        basis=self.service.call('basis',{'receipt_id':ingest['receipt_id']},'mail-reader',privileged=True)
        candidate=semantic_mail.build_proposal({'message_id':mid,'subject':'Visa application','text':text,'body_complete':True,
            'attachments':[],'observation_ref':basis['observation_ref']},{'complete':True,'scope_resolved':True},
            basis['subject_candidates'],Model(response(effects,text,event=event,message_id=mid)),request_key=basis['request_key'])
        self.assertIsNotNone(candidate['proposal'],candidate['unresolved'])
        p=candidate['proposal']
        args={'receipt_id':ingest['receipt_id'],'effects':p['effects'],'expected_versions':p['expected_versions']}
        with patch.dict(context.COMMANDS,{'apply_mail_interpretation':apply_mail_interpretation}):
            result=self.service.call('apply',args,'mail-reader',privileged=True)
            self.assertEqual(self.service.call('apply',args,'mail-reader',privileged=True),result)
        self.assertTrue(result['applied'])
        return result

    def test_submitted_ack_needs_more_resubmitted_decided_and_closed_separately(self):
        item=self.create_case('Visa application','a');sibling=self.create_case('Scholarship application','b')
        task,wait=self.bound_visa_fixture(item)
        baseline=self.store.conn.execute('SELECT count(*) FROM interpretation_receipts').fetchone()[0]
        self.assertEqual(baseline,1)
        other=self.store.command('record_waiting',{'subject':'Scholarship application response','counterparty':'Same office'},NOW)['waiting']
        self.apply_mail(1,'Visa application form was submitted.',[{'type':'complete_task','args':{'task_id':task['task_id']}}],'delivery')
        self.assertEqual(tasks._row(self.store.conn,task['task_id'])['status'],'done')
        self.apply_mail(2,'Visa application response was received.',[{'type':'update_waiting','args':{'waiting_id':wait['waiting_id'],'status':'received'}}],'acknowledgement')
        self.assertEqual(waiting._row(self.store.conn,wait['waiting_id'])['status'],'received')
        self.assertEqual(self.store.conn.execute('SELECT lifecycle,outcome FROM cases WHERE case_id=?',(item['case_id'],)).fetchone()[:],('open',None))
        result=self.apply_mail(3,'Visa application response needs more information. Please prepare Corrected visa form.',[
            {'type':'update_waiting','args':{'waiting_id':wait['waiting_id'],'status':'needs_more'}},
            {'type':'record_task','args':{'title':'Corrected visa form'}}],'needs_more')
        extra=result['effects'][1]['receipt']['task']
        self.assertEqual(extra['status'],'open')
        self.assertEqual(waiting._row(self.store.conn,wait['waiting_id'])['status'],'needs_more')
        self.apply_mail(4,'Corrected visa form was submitted.',[{'type':'complete_task','args':{'task_id':extra['task_id']}}],'delivery')
        self.assertEqual(tasks._row(self.store.conn,extra['task_id'])['status'],'done')
        self.apply_mail(5,'Visa application has been granted.',[{'type':'update_case','args':{'case_id':item['case_id'],'outcome':'granted'}}],'decision')
        self.assertEqual(self.store.conn.execute('SELECT lifecycle,outcome FROM cases WHERE case_id=?',(item['case_id'],)).fetchone()[:],('open','granted'))
        self.apply_mail(6,'Visa application is closed.',[{'type':'update_case','args':{'case_id':item['case_id'],'lifecycle':'closed'}}],'decision')
        self.assertEqual(self.store.conn.execute('SELECT lifecycle,outcome FROM cases WHERE case_id=?',(item['case_id'],)).fetchone()[:],('closed','granted'))
        self.assertEqual(waiting._row(self.store.conn,wait['waiting_id'])['status'],'needs_more')
        self.assertEqual(waiting._row(self.store.conn,other['waiting_id'])['status'],'waiting')
        self.assertEqual(cases.get_cases(self.store.conn,owner_ref='legacy',scope='shared'),[sibling])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM interpretation_receipts').fetchone()[0],baseline+6)

    def test_both_due_review_candidates_require_typed_apply_to_change_task(self):
        for source in ('moodle','gmail'):
            title='LMS report' if source=='moodle' else 'Email registration'
            def observe(day):
                due=f'2026-10-{day:02d}T08:00:00+00:00'
                payload={'title':title,'due_at':due,'submission_status':'No submissions'} if source=='moodle' else {
                    'received_at':NOW.isoformat(),'items':[{'kind':'deadline','title':title,'course':None,'due_at':due,
                    'for_user':'yes','confidence':.95,'evidence':title+' is due on the stated day'}]}
                env=c.make_envelope(source,'observed-'+source,'assignment' if source=='moodle' else 'email_extract',payload,NOW.isoformat(),occurred_at=due)
                self.store.ingest(env)
            command='sync_source_tasks' if source=='moodle' else 'sync_email_items'
            observe(10);self.store.command(command,{},NOW);observe(15)
            candidate=self.store.command(command,{},NOW)['review'][0]
            task=tasks._row(self.store.conn,candidate['task_id'])
            self.assertEqual(task['due_at'],'2026-10-10T08:00:00+00:00')
            p={'request_key':'review-'+source,'proposal_hash':'0'*64,'observation_refs':[candidate['observation_ref']],
               'expected_versions':[{'object_kind':'task','object_id':task['task_id'],'version':candidate['expected_version']}],
               'effects':[{'type':'reschedule_task','args':{'task_id':task['task_id'],'due':candidate['proposed_due']}}]}
            p['proposal_hash']=c.interpretation_proposal_hash(p)
            with patch.dict(context.COMMANDS,{'apply_interpretation':apply_interpretation}):
                result=self.store.command('apply_interpretation',p,NOW,owner_ref='legacy',scope='shared')
            self.assertTrue(result['applied'])
            self.assertEqual(tasks._row(self.store.conn,task['task_id'])['due_at'],'2026-10-15T08:00:00+00:00')


if __name__=='__main__':unittest.main()
