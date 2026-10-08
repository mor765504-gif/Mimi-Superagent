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

    def test_real_source_producer_consumer_applies_typed_due_and_replays_no_model(self):
        text='Reflection essay is due 15 October 2026.'
        effect={'type':'reschedule_task','args':{'task_id':self.task['task_id'],'due':'2026-10-15'}}
        model=Model(response([effect],text));core=self.core()
        result=self.watcher(core,model,text).read_university(['m'])
        self.assertEqual(result['read'],1)
        self.assertEqual(tasks._row(self.store.conn,self.task['task_id'])['due_at'],'2026-10-15')
        self.assertFalse(any(n in core.tools for n in ('sync_email_items','apply_interpretation')))
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM interpretation_receipts').fetchone()[0],1)
        apply_args=next(call[2] for call in core.service_calls if call[1]=='apply')
        self.assertEqual(set(apply_args),{'receipt_id','effects','expected_versions'})
        idle=Model()
        self.assertEqual(self.watcher(core,idle,text).read_university(['m'])['read'],0)
        self.assertEqual(idle.calls,[])

    def test_core_down_keeps_proposal_and_usage_then_retries_without_model(self):
        text='Reflection essay is due 15 October 2026.'
        effect={'type':'reschedule_task','args':{'task_id':self.task['task_id'],'due':'2026-10-15'}}
        model=Model(response([effect],text));core=self.core(down=True)
        first=self.watcher(core,model,text).read_university(['m'])
        self.assertEqual(first['core_failed'],1)
        self.assertEqual(tasks._row(self.store.conn,self.task['task_id'])['due_at'],'2026-10-10')
        core.down=False;idle=Model()
        self.assertEqual(self.watcher(core,idle,text).read_university(['m'])['read'],1)
        self.assertEqual(idle.calls,[])
        self.assertEqual(len(core.usage),1)

    def test_stale_user_edit_during_model_is_refused_and_candidate_visible(self):
        text='Reflection essay is due 15 October 2026.'
        effect={'type':'reschedule_task','args':{'task_id':self.task['task_id'],'due':'2026-10-15'}}
        base=Model(response([effect],text))
        class EditingModel:
            model='offline-editing'
            def json_chat(inner,*args):
                self.store.command('reschedule_task',{'task_id':self.task['task_id'],'due':'2026-10-11'},NOW)
                return base.json_chat(*args)
        result=self.watcher(self.core(),EditingModel(),text).read_university(['m'])
        self.assertEqual(tasks._row(self.store.conn,self.task['task_id'])['due_at'],'2026-10-11')
        self.assertTrue(result['review'])
        self.assertEqual(result['review'][0]['reason'],'version_conflict')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM interpretation_receipts').fetchone()[0],0)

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
