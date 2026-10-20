"""Synthetic model responses; actual source/Store controls, no model/Google traffic."""
import importlib
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from assisthub_core import contracts as c, context, cases, tasks
from assisthub_core.store import Store
from adapters.google_sources.tests.test_mail_safety import Api, Core, Model, message
from adapters.google_sources import gmail,watch

NOW=datetime(2026,10,7,tzinfo=timezone.utc)


def module(): return importlib.import_module('adapters.google_sources.semantic_mail')


def response(effects, quote, *, event='change', message_id='m', **changes):
    result={'event_kind':event,'coverage':{'complete':True,'thread_complete':True,'attachments_complete':True,'scope_resolved':True},
            'evidence':[{'effect_index':i,'quote':quote,'message_id':message_id} for i in range(len(effects))],
            'unresolved':[],'effects':effects}
    result.update(changes)
    return result


class ProducerTest(unittest.TestCase):
    def setUp(self):
        self.ref={'source':'gmail','idempotency_key':'gmail:fixture','version':1,'content_hash':'sha256:'+'a'*64}
        self.task={'object_kind':'task','object_id':'t','version':1,'item':{'title':'Reflection essay','task_id':'t','version':1}}
        self.case={'object_kind':'case','object_id':'c','version':1,'item':{'subject':'Visa application','case_id':'c','version':1}}

    def produce(self,text,raw,*,candidates=None,thread=None,**fields):
        observation={'observation_ref':self.ref,'message_id':'m','subject':'','text':text,'body_complete':True,'attachments':[],**fields}
        return module().build_proposal(observation,thread or {'complete':True,'scope_resolved':True},
                                      candidates or [self.task,self.case],Model(raw),request_key='host-key')

    def test_exact_core_proposal_host_versions_hash_and_separate_diagnostics(self):
        text='Reflection essay is due 15 October 2026.'
        effect={'type':'reschedule_task','args':{'task_id':'t','due':'2026-10-15'}}
        candidate=self.produce(text,response([effect],text))
        p=candidate['proposal']
        self.assertEqual(set(p),{'request_key','proposal_hash','observation_refs','expected_versions','effects'})
        self.assertEqual(p['request_key'],'host-key')
        self.assertEqual(p['observation_refs'],[self.ref])
        self.assertEqual(p['expected_versions'],[{'object_kind':'task','object_id':'t','version':1}])
        self.assertEqual(p['proposal_hash'],c.interpretation_proposal_hash(p))
        self.assertIn('evidence',candidate);self.assertNotIn('coverage',p)

    def test_partial_thread_truncated_body_and_ambiguous_scope_never_apply(self):
        text='Reflection essay is due 15 October 2026.'
        raw=response([{'type':'reschedule_task','args':{'task_id':'t','due':'2026-10-15'}}],text)
        for kwargs in ({'body_complete':False},{'thread':{'complete':False,'scope_resolved':True}},
                       {'thread':{'complete':True,'scope_resolved':False}}):
            with self.subTest(kwargs=kwargs):
                candidate=self.produce(text,raw,**kwargs)
                self.assertIsNone(candidate['proposal']);self.assertTrue(candidate['unresolved'])

    def test_quoted_approval_does_not_override_current_denial(self):
        text='Visa application was rejected.\nOn Monday the office wrote:\n> Visa application approved.'
        granted={'type':'update_case','args':{'case_id':'c','outcome':'granted'}}
        self.assertIsNone(self.produce(text,response([granted],'Visa application approved.',event='decision'))['proposal'])
        rejected={'type':'update_case','args':{'case_id':'c','outcome':'rejected'}}
        self.assertIsNotNone(self.produce(text,response([rejected],'Visa application was rejected.',event='decision'))['proposal'])

    def test_negated_approval_and_acknowledgement_cannot_close_or_decide(self):
        for text,event in (('Visa application is not approved.','decision'),('We acknowledge Visa application.','acknowledgement')):
            for args in ({'outcome':'granted'},{'lifecycle':'closed'}):
                effect={'type':'update_case','args':{'case_id':'c',**args}}
                self.assertIsNone(self.produce(text,response([effect],text,event=event))['proposal'])

    def test_missing_attachment_unresolved_and_nonprimary_evidence_cannot_write(self):
        text='Reflection essay is attached.'
        effect={'type':'complete_task','args':{'task_id':'t'}}
        self.assertIsNone(self.produce(text,response([effect],text,event='delivery'))['proposal'])
        raw=response([effect],text,event='delivery',unresolved=['missing attachment'])
        self.assertIsNone(self.produce(text,raw)['proposal'])

    def test_model_cannot_choose_authority_request_key_version_or_unknown_target(self):
        text='Reflection essay is due 15 October 2026.'
        effect={'type':'reschedule_task','args':{'task_id':'t','due':'2026-10-15'}}
        for bad in ({**effect,'args':{**effect['args'],'owner_ref':'model'}},
                    {**effect,'args':{**effect['args'],'request_key':'model'}},
                    {**effect,'args':{**effect['args'],'expected_version':99}},
                    {**effect,'args':{**effect['args'],'task_id':'unknown'}}):
            self.assertIsNone(self.produce(text,response([bad],text))['proposal'])
        self.assertIsNone(self.produce(text,{**response([effect],text),'scope':'model'})['proposal'])

    def test_same_contact_is_not_a_target_binding(self):
        effect={'type':'update_case','args':{'case_id':'c','outcome':'granted'}}
        self.assertIsNone(self.produce('Office says your application is approved.',
                         response([effect],'Office says your application is approved.',event='decision'))['proposal'])

    def test_no_material_change_and_uncertain_candidate_remain_review_only(self):
        candidate=self.produce('Newsletter',response([],'',event='no_material_change'))
        self.assertIsNone(candidate['proposal'])
        text='Reflection essay might possibly be due 15 October 2026.'
        effect={'type':'reschedule_task','args':{'task_id':'t','due':'2026-10-15'}}
        self.assertIsNone(self.produce(text,response([effect],text))['proposal'])


class WatcherConsumerTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.store=Store(self.root/'core.db',self.root/'blobs')
        self.addCleanup(self.tmp.cleanup);self.addCleanup(self.store.close)
        self.task=self.store.command('record_task',{'title':'Reflection essay','due':'2026-10-10'},NOW)['task']

    def core(self, *, down=False):
        from assisthub_core.interpretation import MailInterpretationService,apply_mail_interpretation
        service=MailInterpretationService(self.store,{'mail-reader':{'owner_ref':'legacy','scope':'shared',
            'account_ref':'student@example.edu','read':True,'write':True}},clock=lambda:NOW)
        class LocalCore(Core):
            # TEST-ONLY finite host service dispatch; real Store outer transaction.
            def service(inner,domain,operation,args=None,*,scope=None):
                from assisthub_core.core_protocol import CoreUnavailable
                if inner.down and operation=='apply': raise CoreUnavailable('offline')
                inner.service_calls.append((domain,operation,args,scope))
                self.assertEqual(domain,'state_interpretation');self.assertEqual(scope,'mail-reader')
                with patch.dict(context.COMMANDS,{'apply_mail_interpretation':apply_mail_interpretation}):
                    return service.call(operation,args,scope,privileged=True)
        core=LocalCore(self.store);core.down=down;core.service_calls=[]
        return core

    def watcher(self,core,model,text,**changes):
        return watch.Watcher(Api(message('m',text,subject='Reflection essay',received=NOW.isoformat())),core,
             watch.State(self.root/'state.json'),model,now=lambda:NOW,account='student@example.edu',
             semantic_core=core,semantic_selector='mail-reader',**changes)

    def _mail_deadline_fixture(self):
        from datetime import timedelta
        # Leave the shared public-task/negative fixtures intact. This positive
        # fixture owns a fresh actual Store with no ambiguous duplicate title.
        self.store=Store(self.root/'mail-authority.db',self.root/'mail-authority-blobs')
        self.addCleanup(self.store.close)
        setup=self.core()
        earlier=NOW-timedelta(seconds=1)
        msg=message('m','Reflection essay is due 10 October 2026.',
                    subject='Reflection essay',received=earlier.isoformat())
        env=gmail.semantic_observation_envelope(msg,{'id':msg['threadId'],'messages':[msg]},
                                              earlier.isoformat(),account_ref='student@example.edu')
        ingest=setup.ingest(env)
        self.assertEqual(ingest['status'],'accepted')
        created=setup.service('state_interpretation','apply',{'receipt_id':ingest['receipt_id'],
            'expected_versions':[],'effects':[{'type':'record_task','args':{
                'title':'Reflection essay','due':'2026-10-10'}}]},scope='mail-reader')
        self.assertTrue(created['applied'])
        self.task=created['effects'][0]['receipt']['task']
        ref=setup.service('state_interpretation','basis',{'receipt_id':ingest['receipt_id']},
                          scope='mail-reader')['observation_ref']
        baseline=tuple(self.store.conn.execute('SELECT count(*) FROM '+table).fetchone()[0]
                       for table in ('tasks','task_events','interpretation_receipts'))
        self.assertEqual(baseline,(1,1,1))
        self.assertEqual(setup.usage,[])
        # A fresh consumer trace/usage recorder keeps setup out of retry totals.
        return self.core(),baseline,ref

    def test_real_source_producer_consumer_applies_typed_due_and_replays_no_model(self):
        from adapters.google_sources import mail_processing
        core,baseline,prior_ref=self._mail_deadline_fixture()
        text='Reflection essay is due 15 October 2026.'
        effect={'type':'reschedule_task','args':{'task_id':self.task['task_id'],'due':'2026-10-15'}}
        model=Model(response([effect],text));consumer=self.watcher(core,model,text)
        result=consumer.read_university(['m'])
        self.assertEqual(result['read'],1)
        self.assertEqual(tasks._row(self.store.conn,self.task['task_id'])['due_at'],'2026-10-15')
        self.assertFalse(any(n in core.tools for n in ('sync_email_items','apply_interpretation')))
        self.assertEqual(tuple(self.store.conn.execute('SELECT count(*) FROM '+table).fetchone()[0]
                               for table in ('tasks','task_events','interpretation_receipts')),
                         (baseline[0],baseline[1]+1,baseline[2]+1))
        apply_args=next(call[2] for call in core.service_calls if call[1]=='apply')
        self.assertEqual(set(apply_args),{'receipt_id','effects','expected_versions'})
        current_ref=core.service('state_interpretation','basis',{'receipt_id':apply_args['receipt_id']},
                                 scope='mail-reader')['observation_ref']
        self.assertEqual((current_ref['idempotency_key'],current_ref['version']),
                         (prior_ref['idempotency_key'],prior_ref['version']+1))
        self.assertEqual(core.envelopes[0]['idempotency_key'],prior_ref['idempotency_key'])
        slot=mail_processing.slot_of('student@example.edu','t-m','m')
        self.assertTrue(consumer.checkpoints.load_stage(consumer._receipt_key(slot))['payload']['receipt']['applied'])
        idle=Model()
        self.assertEqual(self.watcher(core,idle,text).read_university(['m'])['read'],0)
        self.assertEqual(idle.calls,[])

    def test_core_down_keeps_proposal_and_usage_then_retries_without_model(self):
        from adapters.google_sources import mail_processing
        core,baseline,prior_ref=self._mail_deadline_fixture()
        text='Reflection essay is due 15 October 2026.'
        effect={'type':'reschedule_task','args':{'task_id':self.task['task_id'],'due':'2026-10-15'}}
        model=Model(response([effect],text));core.down=True
        consumer=self.watcher(core,model,text);first=consumer.read_university(['m'])
        self.assertEqual(first['core_failed'],1)
        self.assertEqual(tasks._row(self.store.conn,self.task['task_id'])['due_at'],'2026-10-10')
        self.assertEqual(tuple(self.store.conn.execute('SELECT count(*) FROM '+table).fetchone()[0]
                               for table in ('tasks','task_events','interpretation_receipts')),baseline)
        slot=mail_processing.slot_of('student@example.edu','t-m','m')
        verified=consumer.checkpoints.load_stage(mail_processing.stage_key(slot,'verified',rule_version=module().RULE_VERSION))
        self.assertIsNotNone(verified['payload']['candidate']['proposal'])
        ref=verified['payload']['candidate']['proposal']['observation_refs'][0]
        self.assertEqual((ref['idempotency_key'],ref['version']),
                         (prior_ref['idempotency_key'],prior_ref['version']+1))
        self.assertIsNone(consumer.checkpoints.load_stage(consumer._receipt_key(slot)))
        self.assertEqual(len(core.usage),1)
        core.down=False;idle=Model()
        self.assertEqual(self.watcher(core,idle,text).read_university(['m'])['read'],1)
        self.assertEqual(idle.calls,[])
        self.assertEqual(len(core.usage),1)
        self.assertEqual(tasks._row(self.store.conn,self.task['task_id'])['due_at'],'2026-10-15')
        self.assertEqual(tuple(self.store.conn.execute('SELECT count(*) FROM '+table).fetchone()[0]
                               for table in ('tasks','task_events','interpretation_receipts')),
                         (baseline[0],baseline[1]+1,baseline[2]+1))
        self.assertTrue(consumer.checkpoints.load_stage(consumer._receipt_key(slot))['payload']['receipt']['applied'])

    def test_stale_user_edit_during_model_is_refused_and_candidate_visible(self):
        core,baseline,_=self._mail_deadline_fixture()
        text='Reflection essay is due 15 October 2026.'
        effect={'type':'reschedule_task','args':{'task_id':self.task['task_id'],'due':'2026-10-15'}}
        base=Model(response([effect],text))
        tables=('tasks','task_events','interpretation_receipts')
        def snapshot():
            return {table:[tuple(row) for row in self.store.conn.execute('SELECT * FROM '+table+' ORDER BY rowid')]
                    for table in tables}
        after_edit=[]
        class EditingModel:
            model='offline-editing'
            def json_chat(inner,*args):
                edited=self.store.command('reschedule_task',{'task_id':self.task['task_id'],'due':'2026-10-11'},NOW)
                self.assertTrue(edited['applied'])
                after_edit.append(snapshot())
                return base.json_chat(*args)
        result=self.watcher(core,EditingModel(),text).read_university(['m'])
        self.assertEqual(tasks._row(self.store.conn,self.task['task_id'])['due_at'],'2026-10-11')
        self.assertTrue(result['review'])
        self.assertEqual(result['review'][0]['reason'],'version_conflict')
        candidate=result['review'][0]['candidate']
        self.assertEqual(candidate['unresolved'],[])
        self.assertEqual(candidate['proposal']['effects'],[effect])
        expected=[{'object_kind':'task','object_id':self.task['task_id'],'version':self.task['version']}]
        self.assertEqual(candidate['proposal']['expected_versions'],expected)
        applied_args=next(call[2] for call in core.service_calls if call[1]=='apply')
        self.assertEqual(applied_args['expected_versions'],expected)
        self.assertEqual(len(base.calls),1)
        self.assertEqual(len(after_edit),1)
        final=snapshot()
        self.assertEqual(final,after_edit[0])
        self.assertEqual(tuple(len(final[table]) for table in tables),(baseline[0],baseline[1]+1,baseline[2]))

    def test_unbound_manual_task_remains_unknown_target_without_apply(self):
        # setUp's explicit public creation is intentionally NOT mail-bound.
        text='Reflection essay is due 15 October 2026.'
        effect={'type':'reschedule_task','args':{'task_id':self.task['task_id'],'due':'2026-10-15'}}
        tables=('tasks','task_events','interpretation_receipts')
        def snapshot():
            return {table:[tuple(row) for row in self.store.conn.execute('SELECT * FROM '+table+' ORDER BY rowid')]
                    for table in tables}
        before=snapshot();core=self.core()
        result=self.watcher(core,Model(response([effect],text)),text).read_university(['m'])
        self.assertEqual(result['review'][0]['reason'],'unknown_target')
        self.assertIsNone(result['review'][0]['candidate']['proposal'])
        self.assertFalse(any(call[1]=='apply' for call in core.service_calls))
        self.assertEqual(snapshot(),before)

    def test_missing_attachment_review_is_visible_and_never_canonical(self):
        text='Reflection essay is attached.'
        effect={'type':'complete_task','args':{'task_id':self.task['task_id']}}
        core=self.core();result=self.watcher(core,Model(response([effect],text,event='delivery')),text).read_university(['m'])
        self.assertEqual(tasks._row(self.store.conn,self.task['task_id'])['status'],'open')
        self.assertTrue(result['review'])
        self.assertFalse(any(call[1]=='apply' for call in core.service_calls))


if __name__=='__main__': unittest.main()

class SemanticNegativeControls(unittest.TestCase):
    setUp=ProducerTest.setUp
    produce=ProducerTest.produce

    def test_not_yet_approved_and_not_submitted_are_not_success(self):
        text='Visa application is not yet approved.'
        effect={'type':'update_case','args':{'case_id':'c','outcome':'granted'}}
        self.assertIsNone(self.produce(text,response([effect],text,event='decision'))['proposal'])
        text='Reflection essay was not submitted.'
        effect={'type':'complete_task','args':{'task_id':'t'}}
        self.assertIsNone(self.produce(text,response([effect],text,event='delivery'))['proposal'])

    def test_two_identically_named_cases_are_unresolved(self):
        text='Visa application has been approved.'
        effect={'type':'update_case','args':{'case_id':'c','outcome':'granted'}}
        other={**self.case,'object_id':'c2','item':{**self.case['item'],'case_id':'c2'}}
        self.assertIsNone(self.produce(text,response([effect],text,event='decision'),candidates=[self.case,other])['proposal'])

    def test_received_is_not_closed_even_if_model_labels_status_update(self):
        text='Application response received.'
        target={'object_kind':'waiting','object_id':'w','version':1,'item':{'subject':'Application response'}}
        effect={'type':'update_waiting','args':{'waiting_id':'w','status':'done'}}
        self.assertIsNone(self.produce(text,response([effect],text,event='status_update'),candidates=[target])['proposal'])

class ConsumerNegativeControls(unittest.TestCase):
    setUp=WatcherConsumerTest.setUp
    core=WatcherConsumerTest.core
    watcher=WatcherConsumerTest.watcher

    def test_html_quoted_delivery_is_review_only(self):
        import base64
        text='Reflection essay has been submitted.'
        msg=message('m',text,subject='Reflection essay',received=NOW.isoformat())
        html='<p>Current message: awaiting review.</p><div class="gmail_quote">'+text+'</div>'
        msg['payload']['mimeType']='text/html'
        msg['payload']['body']['data']=base64.urlsafe_b64encode(html.encode()).decode().rstrip('=')
        effect={'type':'complete_task','args':{'task_id':self.task['task_id']}}
        core=self.core()
        watcher=watch.Watcher(Api(msg),core,watch.State(self.root/'state.json'),Model(response([effect],text,event='delivery')),
                              now=lambda:NOW,account='student@example.edu',semantic_core=core)
        result=watcher.read_university(['m'])
        self.assertTrue(result['review'])
        self.assertEqual(tasks._row(self.store.conn,self.task['task_id'])['status'],'open')
        self.assertFalse(any(call[1]=='apply' for call in core.service_calls))

    def test_group_from_other_course_cannot_authorize_due_change(self):
        text='BTW3201 Group B Reflection essay is due 15 October 2026.'
        effect={'type':'reschedule_task','args':{'task_id':self.task['task_id'],'due':'2026-10-15'}}
        core=self.core();old=core.tool
        def read(name,args=None):
            if name=='get_attendance':
                return {'data':{'courses':[{'course_code':code,'my_class':{'activity_type':'Tutorial','tutorial_group':group}}
                                          for code,group in (('BTW3201','01'),('ABC1001','B'))]}}
            return old(name,args)
        core.tool=read
        result=self.watcher(core,Model(response([effect],text)),text).read_university(['m'])
        self.assertIn('ambiguous_scope',result['review'][0]['candidate']['unresolved'])
        self.assertEqual(tasks._row(self.store.conn,self.task['task_id'])['due_at'],'2026-10-10')
        self.assertFalse(any(call[1]=='apply' for call in core.service_calls))

class FinalDecisionNegationTest(unittest.TestCase):
    setUp=ProducerTest.setUp
    produce=ProducerTest.produce

    def test_negated_rejection_and_closure_do_not_change_case(self):
        for text,args in (('Visa application is not rejected.',{'outcome':'rejected'}),
                          ('Visa application was not closed.',{'lifecycle':'closed'})):
            with self.subTest(text=text):
                effect={'type':'update_case','args':{'case_id':'c',**args}}
                self.assertIsNone(self.produce(text,response([effect],text,event='decision'))['proposal'])


def admin_response(fact,quotes,*,event='status_update',**changes):
    value={'fact':fact,'event_kind':event,'coverage':{k:True for k in ('complete','thread_complete','attachments_complete','scope_resolved')},
           'evidence':[{'field':field,'quote':text,'message_id':'m'} for field,text in quotes.items()], 'unresolved':[]}
    value.update(changes);return value


class AdminObservationTest(unittest.TestCase):
    """Actual finite producer; synthetic model only, no admin fixture as output."""
    def setUp(self):
        self.case={'case_id':'c','subject':'Visa application','version':1,'lifecycle':'open','owner_ref':'legacy','scope':'shared'}

    def produce(self,text,fact,quotes,*,event='status_update',candidates=None,thread=None,**fields):
        observation={'message_id':'m','subject':'Visa application','text':text,'body_complete':True,'attachments':[],**fields}
        return module().build_admin_observation(observation,thread or {'complete':True,'scope_resolved':True,'case_candidates_complete':True},
            [self.case] if candidates is None else candidates,Model(admin_response(fact,quotes,event=event)))

    def test_ack_decision_supplement_and_explicit_close_facts(self):
        examples=[('Visa application has been acknowledged.',{'case_id':'c','phase':'acknowledged'},'acknowledgement'),
                  ('Visa application has been granted.',{'case_id':'c','phase':'decided','outcome':'granted'},'decision'),
                  ('Visa application has been rejected.',{'case_id':'c','phase':'decided','outcome':'rejected'},'decision'),
                  ('Visa application has been closed.',{'case_id':'c','phase':'closed'},'status_update'),
                  ('Visa application is processing.',{'case_id':'c','phase':'processing'},'status_update'),
                  ('Visa application has been submitted.',{'case_id':'c','phase':'submitted'},'delivery')]
        for text,fact,event in examples:
            quotes={field:text for field in fact if field!='case_id'}
            with self.subTest(phase=fact):self.assertEqual(self.produce(text,fact,quotes,event=event)['admin_observation'],fact)
        text='Visa application requires additional Passport scan for Admissions Office.'
        fact={'case_id':'c','phase':'needs_more','supplement_title':'Passport scan','counterparty':'Admissions Office'}
        self.assertEqual(self.produce(text,fact,{k:text for k in fact if k!='case_id'},event='needs_more')['admin_observation'],fact)
        text='Please provide Passport scan for Visa application to Admissions Office.'
        self.assertEqual(self.produce(text,fact,{k:text for k in fact if k!='case_id'},event='needs_more')['admin_observation'],fact)

    def test_negated_quoted_uncertain_and_attachment_dependent_are_review(self):
        for text,fields in [('Visa application is not granted.',{}),
            ('Visa application may possibly be granted.',{}),
            ('Visa application result is attached.',{}),
            ('Visa application has been granted.',{'body_complete':False}),
            ('Visa application is pending.\nOn Monday someone wrote:\n> Visa application has been granted.',{}),
            ('Visa application has been granted.',{'attachments':[{'filename':'decision.pdf'}]})]:
            fact={'case_id':'c','phase':'decided','outcome':'granted'}
            quote='Visa application has been granted.' if 'On Monday' in text else text
            with self.subTest(text=text,fields=fields):
                candidate=self.produce(text,fact,{'phase':quote,'outcome':quote},event='decision',**fields)
                self.assertIsNone(candidate['admin_observation']);self.assertTrue(candidate['unresolved'])

    def test_ack_is_not_decision_approval_is_not_closure_request_is_not_submitted(self):
        for text,fact,event in [('Visa application has been acknowledged.',{'case_id':'c','phase':'decided','outcome':'granted'},'acknowledgement'),
            ('Visa application has been granted.',{'case_id':'c','phase':'closed'},'decision'),
            ('Please submit Visa application.',{'case_id':'c','phase':'submitted'},'delivery')]:
            with self.subTest(text=text):self.assertIsNone(self.produce(text,fact,{k:text for k in fact if k!='case_id'},event=event)['admin_observation'])

    def test_unknown_duplicate_or_unmentioned_case_and_model_authority_refuse(self):
        text='Visa application has been acknowledged.';fact={'case_id':'c','phase':'acknowledged'}
        for candidates in ([],[self.case,dict(self.case,case_id='other')],[dict(self.case,subject='Scholarship')]):
            self.assertIsNone(self.produce(text,fact,{'phase':text},event='acknowledgement',candidates=candidates)['admin_observation'])
        self.assertIsNone(self.produce(text,dict(fact,owner_ref='model'),{'phase':text},event='acknowledgement')['admin_observation'])

    def test_incomplete_current_authorized_candidates_and_thread_cannot_be_model_overridden(self):
        text='Visa application has been granted.';fact={'case_id':'c','phase':'decided','outcome':'granted'}
        for field in ('complete','scope_resolved','case_candidates_complete'):
            thread={k:True for k in ('complete','scope_resolved','case_candidates_complete')};thread[field]=False
            self.assertIsNone(self.produce(text,fact,{'phase':text,'outcome':text},event='decision',thread=thread)['admin_observation'])

    def test_one_final_envelope_and_stable_binding_operation_target_key(self):
        text='Visa application has been granted.';fact={'case_id':'c','phase':'decided','outcome':'granted'}
        candidate=self.produce(text,fact,{'phase':text,'outcome':text},event='decision')
        raw=message('m',text,subject='Visa application')
        env=gmail.semantic_observation_envelope(raw,{'id':raw['threadId'],'messages':[raw]},NOW.isoformat(),
              account_ref='student@example.edu',admin_candidate=candidate)
        self.assertEqual(env['payload']['admin_observation'],fact)
        self.assertEqual(env['payload']['coverage_gaps'],[]);self.assertEqual(env['payload']['unresolved'],[])
        key=module().admin_observation_request_key(env,'c','decide_admin_case',owner_ref='legacy',scope='shared')
        self.assertEqual(key,module().admin_observation_request_key(env,'c','decide_admin_case',owner_ref='legacy',scope='shared'))
        for target,operation,owner in [('other','decide_admin_case','legacy'),('c','close_admin_case','legacy'),('c','decide_admin_case','other')]:
            self.assertNotEqual(key,module().admin_observation_request_key(env,target,operation,owner_ref=owner,scope='shared'))

    def test_current_primary_contradiction_or_other_case_quote_cannot_bind_fact(self):
        for text,quote in [('Visa application is not approved. Visa application has been granted.','Visa application has been granted.'),
                           ('Scholarship has been granted.','Scholarship has been granted.')]:
            fact={'case_id':'c','phase':'decided','outcome':'granted'}
            candidate=self.produce(text,fact,{'phase':quote,'outcome':quote},event='decision')
            self.assertIsNone(candidate['admin_observation'])

    def test_conditional_question_or_request_cannot_synthesize_closed(self):
        fact={'case_id':'c','phase':'closed'}
        for text in ('If Visa application is closed, let us know.',
                     'Is Visa application closed? Visa application is closed?',
                     'Please ensure Visa application is closed.'):
            with self.subTest(text=text):self.assertIsNone(self.produce(text,fact,{'phase':text})['admin_observation'])

    def test_actual_producer_envelope_preserves_exact_U2_full_coverage_contract(self):
        text='Visa application has been granted.';fact={'case_id':'c','phase':'decided','outcome':'granted'}
        candidate=self.produce(text,fact,{'phase':text,'outcome':text},event='decision')
        current=message('m',text,subject='Visa application')
        envelope=gmail.semantic_observation_envelope(current,{'id':current['threadId'],'messages':[current]},NOW.isoformat(),
                        account_ref='student@example.edu',admin_candidate=candidate)
        payload=envelope['payload']
        self.assertEqual(set(payload['coverage']),{'complete','thread_complete','attachments_complete','scope_resolved'})
        self.assertTrue(all(value is True for value in payload['coverage'].values()))
        self.assertEqual(payload['admin_observation'],fact)
        for field in ('body_hash','thread_hash'):self.assertRegex(payload[field],r'^sha256:[0-9a-f]{64}$')
        self.assertFalse(payload['coverage_gaps']);self.assertFalse(payload['unresolved'])
