"""Actual Core bindings, synthetic evidence and controlled/live model selection."""
import json
import os
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path

from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,Grant
from assisthub_core.enterprise_finance.answers import AnswerProvider,SQLiteRevisionReader,answer
from assisthub_core.enterprise_finance.jobs import save_revision,begin_processing,complete_sourced_processing
from assisthub_core.enterprise_finance.repository import SQLiteRepository
from core.tests import test_d03_enterprise_watch as watch_fixture
from deploy.mimi_cli.mimi_finance_language import FinanceLanguage,HermesSelectionModel,NeedsInput,format_answer,LanguageCoordinator


class LanguageIntegration(unittest.TestCase):
    def setUp(self):
        self.fixture=watch_fixture.EnterpriseWatchTests('test_generation_from_held_source')
        self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        f=self.fixture;expiry=datetime.now(timezone.utc)+timedelta(minutes=10)
        grants=list(f.authority.current().grants)
        for doc in ('en','zh'):
            grants.append(Grant('customer','owner','owner','financial_document',doc,'read',expiry,False))
        grants.append(Grant('customer','owner','owner','enterprise_finance','answer','execute',expiry,False))
        f.authority.replace(AuthoritySnapshot('owner',True,tuple(grants)))
        f.service.finance_key=lambda c,d:c+':'+d
        repo=SQLiteRepository(f.server.store)
        for doc,label in (('en','Revenue'),('zh','营业收入')):
            key='customer:'+doc
            label_cell=dict(document_id=key,revision='r1',page=1,table=1,row=1,column=1,text=label,verification_status='unverified')
            value=dict(document_id=key,revision='r1',page=1,table=1,row=1,column=2,text='12.50',verification_status='unverified')
            otherlabel=dict(document_id=key,revision='r1',page=1,table=1,row=2,column=1,text='Costs' if doc=='en' else '成本',verification_status='unverified')
            othervalue=dict(document_id=key,revision='r1',page=1,table=1,row=2,column=2,text='7.00',verification_status='unverified')
            save_revision(repo,key,None,'r1',[label_cell,value,otherlabel,othervalue]);job=begin_processing(repo,'job-'+doc,key,'r1')
            complete_sourced_processing(repo,'job-'+doc,job['attempt'],key,'r1',[
                dict(id='revenue',payload=dict(value='12.50',currency='USD',unit='millions',period='2025'),sources=[value]),
                dict(id='costs',payload=dict(value='7.00',currency='USD',unit='millions',period='2025'),sources=[othervalue])])
        self.selector_id=f.native['selector']
    def language(self,model):
        f=self.fixture
        return FinanceLanguage(store=f.server.store,session_context=f.bindings.session_context,
            finance_key=f.service.finance_key,revision_authorized=f.service._revision_authorized,model=model)
    def execute(self,prepared,selector_callback=None):
        f=self.fixture
        with f.bindings.session_context(self.selector_id) as context:
            self.assertIsNotNone(context)
            with SQLiteRepository(f.server.store)._transaction():
                reader=SQLiteRevisionReader(SQLiteRepository(f.server.store,caller_owned=True),f.service.finance_key)
                def allow(req):
                    from assisthub_core.enterprise_auth.policy import Policy
                    from deploy.mimi_cli.enterprise_binding import CurrentPolicyProjection
                    source,binding=context;check=CurrentPolicyProjection(source,binding,Policy,lambda:datetime.now(timezone.utc))
                    yes=check('financial_document',req['object']['id'],req['action'])
                    return dict(version='c-a/1.0',request=req,outcome='allow' if yes else 'deny',reason=None if yes else 'denied')
                saved=[]
                provider=AnswerProvider(reader,allow,selector_callback or prepared.selector,format_answer,lambda c,p,b:saved.append(b))
                result=provider('customer','owner',dict(question=prepared.question,revision=prepared.revision))
                evidence=answer(reader,allow,customer='customer',principal='owner',document=result['document_id'],revision='r1',fact_ids=result['fact_ids'])
                return result,evidence,saved
    def test_revoke_stale_and_model_bounds(self):
        f=self.fixture;calls=[];model=lambda prompt:calls.append(prompt) or '{"fact_ids":["revenue"]}'
        lang=self.language(model)
        original=f.authority.current();f.authority.replace(AuthoritySnapshot('owner',False,original.grants))
        with self.assertRaises(PermissionError):lang.prepare(self.selector_id,'en','r1','收入是多少？')
        self.assertEqual(calls,[]);f.authority.replace(original)
        with self.assertRaises(PermissionError):lang.prepare(self.selector_id,'foreign','r1','收入是多少？')
        self.assertEqual(calls,[])
        with self.assertRaises(NeedsInput):self.language(lambda p:'{"fact_ids":["foreign"]}').prepare(self.selector_id,'en','r1','收入是多少？')
        def revoke(prompt):
            f.authority.replace(AuthoritySnapshot('owner',False,original.grants));return '{"fact_ids":["revenue"]}'
        with self.assertRaises(PermissionError):self.language(revoke).prepare(self.selector_id,'en','r1','收入是多少？')
        f.authority.replace(original)
        prepared=lang.prepare(self.selector_id,'en','r1','收入是多少？')
        from assisthub_core.enterprise_finance.jobs import save_revision
        c=dict(document_id='customer:en',revision='r2',page=1,table=1,row=1,column=1,text='changed',verification_status='unverified')
        save_revision(SQLiteRepository(f.server.store),'customer:en','r1','r2',[c])
        with self.assertRaises((ValueError,PermissionError)):self.execute(prepared)
    def test_ambiguous_and_untrusted_model_responses_fail_closed(self):
        for raw in ('{"fact_ids":[]}', '{"fact_ids":["revenue","costs"]}',
                    '{"fact_ids":["revenue"],"answer":"100"}', '{"fact_ids":["revenue"],"fact_ids":["costs"]}', 'not json'):
            with self.subTest(output=raw),self.assertRaises(NeedsInput):
                self.language(lambda prompt:raw).prepare(self.selector_id,'en','r1','收入是多少？')
        prepared=self.language(lambda p:'{"fact_ids":["revenue"]}').prepare(self.selector_id,'en','r1','收入是多少？')
        with self.assertRaises(PermissionError):prepared.selector('customer','owner','different question','r1')

    def test_model_is_outside_fence_and_midflight_revision_fails(self):
        f=self.fixture;calls=[]
        def mutate(prompt):
            self.assertFalse(f.server.store.conn.in_transaction)
            self.assertFalse(getattr(f.server.notification_fence._local,'fd',None))
            calls.append(1)
            cell=dict(document_id='customer:en',revision='r2',page=1,table=1,row=1,column=1,text='new',verification_status='unverified')
            save_revision(SQLiteRepository(f.server.store),'customer:en','r1','r2',[cell])
            return '{"fact_ids":["revenue"]}'
        lang=self.language(mutate)
        with f.bindings.session_context(self.selector_id):
            with self.assertRaisesRegex(RuntimeError,'outside_core_fence'):
                lang.prepare(self.selector_id,'en','r1','收入是多少？')
        self.assertEqual(calls,[])
        with self.assertRaises((ValueError,PermissionError)):lang.prepare(self.selector_id,'en','r1','收入是多少？')
        self.assertEqual(calls,[1])

    def test_coordinator_handoff_is_scoped_and_cleared(self):
        f=self.fixture;coord=LanguageCoordinator(self.language(lambda p:'{"fact_ids":["revenue"]}'))
        with self.assertRaises(PermissionError):coord.selector('customer','owner','收入是多少？','r1')
        with coord.request(self.selector_id,'en','r1','收入是多少？') as prepared:
            result,evidence,_=self.execute(prepared,coord.selector)
            self.assertEqual(coord.selector('customer','owner','收入是多少？','r1')['fact_ids'],result['fact_ids'])
            self.assertEqual(evidence['facts'][0]['payload']['value'],'12.50')
        with self.assertRaises(PermissionError):coord.selector('customer','owner','收入是多少？','r1')

    def test_revoke_after_preparation_fails_in_answer_provider(self):
        f=self.fixture;prepared=self.language(lambda p:'{"fact_ids":["revenue"]}').prepare(self.selector_id,'en','r1','收入是多少？')
        old=f.authority.current();f.authority.replace(AuthoritySnapshot('owner',False,old.grants))
        with self.assertRaises(PermissionError):self.execute(prepared)

    @unittest.skipUnless(os.environ.get('MIMI_FINANCE_LIVE')=='1','real provider explicitly enabled only')
    def test_actual_hermes_bilingual(self):
        model=HermesSelectionModel();coord=LanguageCoordinator(self.language(model))
        for doc,question in [('en','营业收入是多少？'),('zh','What is the revenue?')]:
            with coord.request(self.selector_id,doc,'r1',question) as selected:
                result,evidence,saved=self.execute(selected,coord.selector)
                self.assertEqual(result['fact_ids'],['revenue']);self.assertIn('12.50 USD millions 2025',result['answer'])
                self.assertEqual(evidence['facts'][0]['sources'][0]['row'],1);self.assertEqual(len(saved),1)
        for question in ('What is the net cash flow?', '营业收入和成本各是多少？'):
            with self.assertRaises(NeedsInput):
                coord.language.prepare(self.selector_id,'en','r1',question)

if __name__=='__main__':unittest.main()
