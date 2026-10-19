"""S2 through real Store transactions with clearly TEST-ONLY dispatch injection."""
import importlib
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from assisthub_core import contracts as c, context, cases, tasks
from assisthub_core.store import Store

NOW = datetime(2026, 10, 7, tzinfo=timezone.utc)


def module():
    return importlib.import_module('assisthub_core.interpretation')


class InterpretationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root/'core.db', self.root/'blobs')
        self.env = c.make_envelope('gmail', 'fixture', 'email', {'snippet': 'Please supply evidence'}, NOW.isoformat())
        self.ingest = self.store.ingest(self.env)
        self.ref = {'source': 'gmail', 'idempotency_key': self.env['idempotency_key'],
                    'version': 1, 'content_hash': self.env['content_hash']}

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def proposal(self, effects=None, versions=None, refs=None, key='parent'):
        p = {'request_key': key, 'proposal_hash': '0'*64, 'observation_refs': refs or [self.ref],
             'expected_versions': versions or [], 'effects': effects or [{'type': 'record_task', 'args': {'title': 'Evidence'}}]}
        p['proposal_hash'] = c.interpretation_proposal_hash(p)
        return p

    def apply(self, proposal, owner='legacy', scope='shared'):
        with patch.dict(context.COMMANDS, {'apply_interpretation': module().apply_interpretation}):
            return self.store.command('apply_interpretation', proposal, NOW, owner_ref=owner, scope=scope)

    def task(self):
        return self.store.command('record_task', {'title': 'Existing', 'due': '2026-10-10'}, NOW)['task']

    def case(self):
        with patch.dict(context.COMMANDS, cases.COMMANDS):
            return self.store.command('record_case', {'kind':'admin','subject':'Application','lifecycle':'open',
                'outcome':None,'request_key':'case'}, NOW)['case']

    def version(self, kind, item):
        return {'object_kind':kind,'object_id':item[kind+'_id'],'version':item['version']}

    def count(self, table):
        return self.store.conn.execute('SELECT count(*) FROM '+table).fetchone()[0]

    def test_actual_source_create_and_original_receipt_replay_after_restart(self):
        p = self.proposal()
        original = self.apply(p)
        self.assertTrue(original['applied'])
        task = original['effects'][0]['receipt']['task']
        self.assertEqual(task['title'], 'Evidence')
        self.store.command('complete_task', {'task_id':task['task_id']}, NOW)
        # New source revision must not invalidate an already successful replay.
        self.store.ingest(c.make_envelope('gmail','fixture','email',{'snippet':'Changed'},NOW.isoformat()))
        self.store.close()
        self.store = Store(self.root/'core.db', self.root/'blobs')
        self.assertEqual(self.apply(p), original)
        self.assertEqual(self.count('tasks'), 1)
        self.assertEqual(self.count('interpretation_receipts'), 1)
        self.assertEqual(json.loads(self.store.conn.execute('SELECT receipt_json FROM interpretation_receipts').fetchone()[0]), original)
        key = c.derived_child_request_key('parent',0,owner_ref='legacy',scope='shared')
        self.assertEqual(self.store.conn.execute('SELECT request_key FROM tasks').fetchone()[0],key)

    def test_changed_valid_intent_conflicts_without_effects(self):
        self.apply(self.proposal())
        p=self.proposal([{'type':'record_task','args':{'title':'Other'}}])
        self.assertEqual(self.apply(p), {'applied':False,'reason':'idempotency_conflict'})
        self.assertEqual(self.count('tasks'),1)

    def test_structure_hash_and_authority_fields_rejected(self):
        p=self.proposal()
        for bad in ({**p,'owner_ref':'model'}, {**p,'proposal_hash':'a'*64}):
            with self.assertRaises(c.ContractError): self.apply(bad)
        with self.assertRaises(c.ContractError):
            self.proposal([{'type':'record_task','args':{'title':'X','request_key':'model'}}])
        self.assertEqual(self.count('tasks'),0)

    def test_all_business_args_are_validated_before_first_mutation(self):
        for effect in ({'type':'reschedule_task','args':{'task_id':'anything','due':'bad'}},
                       {'type':'record_waiting','args':{'subject':'X','since':'2026-10-07T10:00:00'}},
                       {'type':'record_event','args':{'title':'Event','starts_at':'2026-10-08T00:00:00Z','ends_at':'2026-10-07T00:00:00Z'}},
                       {'type':'record_task','args':{'title':'Other','command':'send'}}):
            with self.subTest(effect=effect), patch.object(tasks,'record_task', wraps=tasks.record_task) as called:
                with self.assertRaises((c.ContractError,tasks.TaskInputError)):
                    self.apply(self.proposal([{'type':'record_task','args':{'title':'First'}},effect]))
                called.assert_not_called()
        self.assertEqual(self.count('tasks'),0)

    def test_returned_later_refusal_aborts_prior_child_events_and_receipt(self):
        task=self.task()
        self.store.command('complete_task', {'task_id':task['task_id']}, NOW)
        task=tasks._row(self.store.conn,task['task_id'])
        p=self.proposal([{'type':'record_waiting','args':{'subject':'First'}},
                         {'type':'complete_task','args':{'task_id':task['task_id']}}],[self.version('task',task)])
        before=self.count('task_events')
        self.assertEqual(self.apply(p)['reason'],'already_done')
        self.assertEqual((self.count('waiting'),self.count('waiting_events'),self.count('interpretation_receipts')),(0,0,0))
        self.assertEqual(self.count('task_events'),before)

    def test_existing_target_version_is_mandatory_and_strict(self):
        task=self.task()
        effect={'type':'reschedule_task','args':{'task_id':task['task_id'],'due':'2026-10-15'}}
        self.assertEqual(self.apply(self.proposal([effect]))['reason'],'missing_expected_version')
        for v in (True,'1',1.0,0):
            with self.assertRaises(c.ContractError): self.proposal([effect],[{**self.version('task',task),'version':v}])
        self.assertEqual(tasks._row(self.store.conn,task['task_id']),task)

    def test_stale_user_edit_rejects_entire_proposal(self):
        task=self.task()
        p=self.proposal([{'type':'record_waiting','args':{'subject':'First'}},
                         {'type':'reschedule_task','args':{'task_id':task['task_id'],'due':'2026-10-15'}}],[self.version('task',task)])
        self.store.command('reschedule_task',{'task_id':task['task_id'],'due':'2026-10-11'},NOW)
        self.assertEqual(self.apply(p)['reason'],'version_conflict')
        self.assertEqual((self.count('waiting'),self.count('interpretation_receipts')),(0,0))
        self.assertEqual(tasks._row(self.store.conn,task['task_id'])['due_at'],'2026-10-11')

    def test_declared_effect_cas_cannot_disagree_with_version_vector(self):
        task=self.task()
        p=self.proposal([{'type':'complete_task','args':{'task_id':task['task_id'],'expected_version':2}}],[self.version('task',task)])
        with self.assertRaises(c.ContractError): self.apply(p)

    def test_forged_or_stale_observation_cannot_authorize_writes(self):
        for changes, reason in (({'content_hash':'sha256:'+'a'*64},'observation_not_found'),
                                ({'idempotency_key':'gmail:missing'},'observation_not_found'),
                                ({'source':'manual'},'observation_not_found')):
            self.assertEqual(self.apply(self.proposal(refs=[{**self.ref,**changes}]))['reason'],reason)
        self.store.ingest(c.make_envelope('gmail','fixture','email',{'snippet':'Changed'},NOW.isoformat()))
        self.assertEqual(self.apply(self.proposal())['reason'],'stale_observation')
        self.assertEqual(self.count('tasks'),0)

    def test_confirmation_view_not_max_arrival_version_controls_freshness(self):
        fresh=c.make_envelope('manual','fenced','note',{'snapshot_hash':'sha256:'+'a'*64,'observed_at':(NOW+timedelta(hours=1)).isoformat()},NOW.isoformat())
        old=c.make_envelope('manual','fenced','note',{'snapshot_hash':'sha256:'+'b'*64,'observed_at':NOW.isoformat()},NOW.isoformat())
        self.store.ingest(fresh); self.store.ingest(old)
        ref={'source':'manual','idempotency_key':fresh['idempotency_key'],'version':1,'content_hash':fresh['content_hash']}
        self.assertTrue(self.apply(self.proposal(refs=[ref]))['applied'])

    def test_unscoped_sources_have_no_nonlegacy_grant(self):
        for owner,scope in (('alice','shared'),('legacy','private')):
            self.assertEqual(self.apply(self.proposal(),owner,scope)['reason'],'authority_unavailable')
        self.assertEqual(self.count('tasks'),0)

    def test_typed_case_update_and_link_use_actual_targets_and_versions(self):
        item=self.case(); task=self.task()
        effects=[{'type':'update_case','args':{'case_id':item['case_id'],'outcome':'granted'}},
                 {'type':'link_case','args':{'case_id':item['case_id'],'object_kind':'task','object_id':task['task_id'],
                                           'relation_type':'step','source_ref':'gmail:fixture'}}]
        receipt=self.apply(self.proposal(effects,[self.version('case',item),self.version('task',task)]))
        self.assertTrue(receipt['applied'])
        self.assertEqual(cases.get_cases(self.store.conn,owner_ref='legacy',scope='shared')[0]['lifecycle'],'open')
        self.assertEqual((self.count('case_relations'),self.count('case_events')),(1,2))
        self.assertEqual(receipt['effects'][0]['receipt']['case']['outcome'],'granted')

    def test_material_and_wrong_bound_context_links_refuse(self):
        item=self.case()
        ctx=self.store.command('upsert_context',{'subject_key':'admin','summary':'submitted'},NOW,owner_ref='alice',scope='private')['context']
        for kind,obj in (('material','plausible'),('context',ctx['context_id'])):
            effect={'type':'link_case','args':{'case_id':item['case_id'],'object_kind':kind,'object_id':obj,'relation_type':'support','source_ref':'trusted'}}
            self.assertEqual(self.apply(self.proposal([effect],[self.version('case',item)]))['reason'],'authority_unavailable')
        self.assertEqual(self.count('case_relations'),0)

    def test_finite_waiting_event_creation_and_updates(self):
        r=self.apply(self.proposal([{'type':'record_waiting','args':{'subject':'Await reply','since':NOW.isoformat()}},
                                   {'type':'record_event','args':{'title':'Interview','starts_at':'2026-10-08T00:00:00Z','ends_at':'2026-10-08T01:00:00Z'}}]))
        waiting=r['effects'][0]['receipt']['waiting']
        r=self.apply(self.proposal([{'type':'update_waiting','args':{'waiting_id':waiting['waiting_id'],'status':'received'}}],
                                  [self.version('waiting',waiting)],key='reply'))
        self.assertEqual(r['effects'][0]['receipt']['waiting']['status'],'received')
        self.assertEqual(self.count('events'),1)

    def test_sequential_changes_are_fenced_by_one_original_snapshot(self):
        task=self.task()
        r=self.apply(self.proposal([{'type':'reschedule_task','args':{'task_id':task['task_id'],'due':'2026-10-12'}},
                                   {'type':'complete_task','args':{'task_id':task['task_id']}}],[self.version('task',task)]))
        self.assertTrue(r['applied'])
        self.assertEqual(r['effects'][1]['receipt']['task']['version'],3)

    def test_receipt_save_failure_rolls_back_all_effects(self):
        with patch('assisthub_core.case_persistence.save_interpretation_receipt',side_effect=RuntimeError('save failed')):
            with self.assertRaises(RuntimeError): self.apply(self.proposal())
        self.assertEqual((self.count('tasks'),self.count('task_events'),self.count('interpretation_receipts')),(0,0,0))

    def test_basis_resolves_receipt_to_actual_source_and_actual_versions(self):
        task=self.task()
        basis=module().mail_interpretation_basis(self.store.conn,self.ingest['receipt_id'],owner_ref='legacy',scope='shared')
        self.assertEqual(basis['observation_ref'],self.ref)
        # A manual target has no durable mail origin; owner/scope is insufficient.
        self.assertNotIn(task['task_id'],[r['object_id'] for r in basis['subject_candidates']])
        with self.assertRaises(c.CommandAbort):
            module().mail_interpretation_basis(self.store.conn,self.ingest['receipt_id'],owner_ref='alice',scope='private')

    def test_no_nested_transaction_or_registered_public_command(self):
        with self.assertRaises(c.ContractError):
            module().apply_interpretation(self.store.conn,self.proposal(),NOW,owner_ref='legacy',scope='shared')
        self.assertNotIn('apply_interpretation',c.NAMED_TOOLS)
        tables=('tasks','task_events','interpretation_receipts')
        before=tuple(self.count(table) for table in tables)
        with self.assertRaises(c.ContractError): self.store.command('apply_interpretation',{},NOW)
        self.assertEqual(tuple(self.count(table) for table in tables),before)
        self.assertFalse(self.store.conn.in_transaction)


if __name__=='__main__': unittest.main()

class TrustedProducerTest(unittest.TestCase):
    setUp = InterpretationTest.setUp
    tearDown = InterpretationTest.tearDown
    def test_host_service_binds_mailbox_and_derives_original_request_identity(self):
        from adapters.google_sources import gmail
        env=gmail.semantic_observation_envelope({'id':'m','payload':{'mimeType':'text/plain'},'threadId':'t'},
            {'id':'t','messages':[]},NOW.isoformat(),account_ref='student@example.edu')
        receipt=self.store.ingest(env)
        service=module().MailInterpretationService(self.store,{'mail-reader':{
            'owner_ref':'legacy','scope':'shared','account_ref':'student@example.edu','read':True,'write':True}},clock=lambda:NOW)
        basis=service.call('basis',{'receipt_id':receipt['receipt_id']},'mail-reader',privileged=True)
        args={'receipt_id':receipt['receipt_id'],'expected_versions':[],
              'effects':[{'type':'record_task','args':{'title':'Host-bound'}}]}
        with patch.dict(context.COMMANDS,{'apply_mail_interpretation':module().apply_mail_interpretation}):
            original=service.call('apply',args,'mail-reader',privileged=True)
            self.assertEqual(original['request_key'],basis['request_key'])
            self.assertEqual(service.call('apply',args,'mail-reader',privileged=True),original)
        from assisthub_core.service_host import ServiceRejected,ServiceUnavailable
        with self.assertRaises(ServiceRejected): service.call('basis',{'receipt_id':receipt['receipt_id']},'mail-reader')
        with self.assertRaises(ServiceUnavailable): service.call('basis',{'receipt_id':receipt['receipt_id']},'model',privileged=True)
        with self.assertRaises(ServiceRejected): service.call('basis',{'receipt_id':self.ingest['receipt_id']},'mail-reader',privileged=True)
        with self.assertRaises(c.ContractError):
            service.call('apply',{**args,'request_key':'model'},'mail-reader',privileged=True)

    def test_actual_socket_registered_producer_without_grants_is_unconfigured(self):
        from assisthub_core.server import CoreServer
        from assisthub_core.core_protocol import CoreClient,CoreError
        self.store.close()
        with patch.dict(os.environ, ASSISTHUB_MEMORY_ADOPT_CURRENT='1'), \
             CoreServer(self.root/'core.db',self.root/'blobs',self.root/'core.sock',service_scopes={},
                        host_socket_path=self.root/'host.sock') as server:
            with self.assertRaises(CoreError) as failed:
                CoreClient(self.root/'host.sock').service('state_interpretation','basis',
                    {'receipt_id':self.ingest['receipt_id']},scope='mail-reader')
            self.assertEqual(failed.exception.code,'SERVICE_UNAVAILABLE')
        self.store=Store(self.root/'core.db',self.root/'blobs')

class HostConfigurationTest(unittest.TestCase):
    def test_config_loader_is_finite_private_and_absence_denies_grants(self):
        import os
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'mail-bindings.json'
            grant={'mail-reader':{'owner_ref':'legacy','scope':'shared','account_ref':'Student@example.edu','read':True,'write':False}}
            path.write_text(json.dumps(grant));path.chmod(0o600)
            self.assertEqual(module().load_mail_bindings(path)['mail-reader']['account_ref'],'student@example.edu')
            self.assertEqual(module().load_mail_bindings(None),{})
            path.chmod(0o644)
            with self.assertRaises(c.ContractError): module().load_mail_bindings(path)
            path.chmod(0o600)
            alias=Path(directory)/'alias';alias.symlink_to(path)
            with self.assertRaises((c.ContractError,OSError)): module().load_mail_bindings(alias)
            path.write_text(json.dumps({'mail-reader':{**grant['mail-reader'],'write':'true'}}))
            with self.assertRaises(c.ContractError): module().load_mail_bindings(path)

class StudentDeadlineTest(unittest.TestCase):
    """D18 real ingest/Store with explicit trusted host deadline parameters."""
    setUp=InterpretationTest.setUp
    tearDown=InterpretationTest.tearDown

    def setUp(self):
        InterpretationTest.setUp(self)
        from urllib.parse import quote
        self.target=self.store.command('record_task',{'title':'Essay','due':'2026-10-10'},NOW)['task']
        self.school={'site_ref':'fixture-moodle','account_ref':'fixture-student','term_ref':'2026-T2',
                     'course_ref':42,'kind':'course_module','object_id':81,'cohort_ref':'B'}
        self.pack={'checkpoint_dir':str(self.root/'school-stages'),'school_grants':{'school':{
            'owner_ref':'legacy','scope':'shared','operations':['submit_student_deadline'],
            'site_ref':self.school['site_ref'],'account_ref':self.school['account_ref']}},'admin_grants':{},
            'deadline_bindings':[{'school_selector':'school','school_ref':self.school,'task_id':self.target['task_id'],
                                  'deadline_authority':'lms','authority_task_version':1}]}
        self.gateway={k:self.school[k] for k in ('site_ref','account_ref')}
        ref=dict(self.school,cohort_ref=None)
        self.env=c.make_envelope('moodle','school/v1/'+quote(c.canonical_json(ref),safe=''),'school_observation',{
            'school_observation':{'ref':ref,'category':'assignment','source_ref':{
                'site_ref':ref['site_ref'],'account_ref':ref['account_ref'],'course_id':42,'kind':'course_module','object_id':81},
                'revision':'1','data':{'due_at':'2026-10-15','deadline_role':'lms','deadline_audience':'global'},
                'material_refs':[],'evidence_items':[]},'coverage_gaps':[]},NOW.isoformat())
        self.store.ingest(self.env)
        self.ref={k:self.env[k] for k in ('source','idempotency_key','content_hash')};self.ref['version']=1

    def proposal(self,*,due='2026-10-15',refs=None,version=1):
        import hashlib
        refs=refs or [self.ref]
        identity={'binding':['legacy','shared'],'observation_refs':sorted(refs,key=c.canonical_json),'task_id':self.target['task_id']}
        proposal={'request_key':'student-deadline:'+hashlib.sha256(c.canonical_json(identity).encode()).hexdigest(),
            'proposal_hash':'0'*64,'observation_refs':refs,'expected_versions':[{
                'object_kind':'task','object_id':self.target['task_id'],'version':version}],
            'effects':[{'type':'reschedule_task','args':{'task_id':self.target['task_id'],'due':due,'expected_version':version}}]}
        proposal['proposal_hash']=c.interpretation_proposal_hash(proposal);return proposal

    def apply(self,proposal,**changes):
        return self.store.command('apply_student_deadline',proposal,NOW,
            owner_ref=changes.get('owner','legacy'),scope='shared',school_selector='school',
            student_pack=changes.get('pack',self.pack),moodle_identity=changes.get('gateway',self.gateway))

    def test_apply_replay_before_mutable_authority_version_and_restart(self):
        proposal=self.proposal();original=self.apply(proposal)
        self.assertTrue(original['applied']);self.assertEqual(tasks._row(self.store.conn,self.target['task_id'])['version'],2)
        self.store.close();self.store=Store(self.root/'core.db',self.root/'blobs')
        self.assertEqual(self.apply(proposal),original)
        self.store.command('reschedule_task',{'task_id':self.target['task_id'],'due':'2026-10-17'},NOW)
        self.assertEqual(self.apply(proposal),original)
        self.assertEqual(tasks._row(self.store.conn,self.target['task_id'])['due_at'],'2026-10-17')
        from copy import deepcopy
        revoked=deepcopy(self.pack);revoked['school_grants']['school']['operations']=[]
        self.assertFalse(self.apply(proposal,pack=revoked)['applied'])

    def test_static_lms_assertion_does_not_survive_user_edit_even_with_fresh_CAS(self):
        self.store.command('reschedule_task',{'task_id':self.target['task_id'],'due':'2026-10-11'},NOW)
        receipt=self.apply(self.proposal(version=2))
        self.assertEqual(receipt['reason'],'deadline_authority_unresolved')
        self.assertEqual(tasks._row(self.store.conn,self.target['task_id'])['due_at'],'2026-10-11')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM interpretation_receipts').fetchone()[0],0)

    def test_strict_single_business_effect_vector_and_host_key(self):
        from copy import deepcopy
        for change in ('extra','two','no_cas','vector','key','wrong_due','null_due'):
            proposal=deepcopy(self.proposal())
            if change=='extra':proposal['effects'][0]['args']['notes']='bypass'
            elif change=='two':proposal['effects']*=2
            elif change=='no_cas':del proposal['effects'][0]['args']['expected_version']
            elif change=='vector':proposal['expected_versions']=[]
            elif change=='key':proposal['request_key']='model-key'
            elif change=='wrong_due':proposal['effects'][0]['args']['due']='2026-11-01'
            elif change=='null_due':proposal['effects'][0]['args']['due']=None
            proposal['proposal_hash']=c.interpretation_proposal_hash(proposal)
            with self.subTest(change=change):
                try:receipt=self.apply(proposal)
                except c.ContractError:pass
                else:self.assertFalse(receipt['applied'])
        self.assertEqual(tasks._row(self.store.conn,self.target['task_id'])['version'],1)

    def test_actual_source_freshness_hash_cohort_native_type_and_gateway(self):
        from copy import deepcopy
        variants=[]
        wrong=deepcopy(self.pack);wrong['deadline_bindings'][0]['school_ref']['object_id']='81';variants.append({'pack':wrong})
        unknown=deepcopy(self.pack);unknown['deadline_bindings'][0]['school_ref']['cohort_ref']=None;variants.append({'pack':unknown})
        unknown=deepcopy(self.pack);unknown['deadline_bindings'][0]['deadline_authority']='unknown';variants.append({'pack':unknown})
        variants.extend([{'gateway':dict(self.gateway,account_ref='other')},{'owner':'other'}])
        for values in variants:
            with self.subTest(values=values):self.assertFalse(self.apply(self.proposal(),**values)['applied'])
        payload=deepcopy(self.env['payload']);payload['school_observation']['data']['due_at']='2026-10-16'
        self.store.ingest(c.make_envelope('moodle',self.env['source_event_id'],'school_observation',payload,NOW.isoformat()))
        self.assertEqual(self.apply(self.proposal())['reason'],'stale_observation')

    def test_partial_evidence_and_other_source_cannot_gain_moodle_grant(self):
        from copy import deepcopy
        payload=deepcopy(self.env['payload']);payload['coverage_gaps']=['dates_partial']
        partial=c.make_envelope('moodle',self.env['source_event_id'],'school_observation',payload,NOW.isoformat())
        self.store.ingest(partial);ref={k:partial[k] for k in ('source','idempotency_key','content_hash')};ref['version']=2
        self.assertFalse(self.apply(self.proposal(refs=[ref]))['applied'])
        self.assertFalse(self.apply(self.proposal(refs=[InterpretationTest.proposal(self)['observation_refs'][0]]))['applied'])

    def test_configuration_rejects_unknown_keys_operations_and_duplicate_maps(self):
        from copy import deepcopy
        self.assertFalse(module().validate_student_pack(None)['school_grants'])
        for change in ('extra','op','duplicate','bool_version'):
            config=deepcopy(self.pack)
            if change=='extra':config['mail_grants']={}
            elif change=='op':config['school_grants']['school']['operations']=['manual']
            elif change=='duplicate':config['deadline_bindings']*=2
            else:config['deadline_bindings'][0]['authority_task_version']=True
            with self.subTest(change=change),self.assertRaises(c.ContractError):module().validate_student_pack(config)

    def test_duplicate_source_refs_cannot_mint_another_business_identity(self):
        with self.assertRaises(c.ContractError):self.apply(self.proposal(refs=[self.ref,self.ref]))

    def test_new_revision_replay_and_changed_intent_then_current_grant_revocation(self):
        proposal=self.proposal();original=self.apply(proposal)
        from copy import deepcopy
        payload=deepcopy(self.env['payload']);payload['school_observation']['data']['due_at']='2026-10-16'
        self.store.ingest(c.make_envelope('moodle',self.env['source_event_id'],'school_observation',payload,NOW.isoformat()))
        self.assertEqual(self.apply(proposal),original)
        self.assertEqual(self.apply(self.proposal(version=2))['reason'],'idempotency_conflict')
        # Current host grant removal refuses even an exact successful replay.
        self.assertFalse(self.apply(proposal,pack=dict(self.pack,school_grants={},deadline_bindings=[]))['applied'])

    def test_service_routes_only_host_config_and_real_store_component(self):
        service=module().StudentDeadlineService(self.store,self.pack,self.gateway,clock=lambda:NOW)
        from assisthub_core.service_host import ServiceRejected
        with self.assertRaises(ServiceRejected):service.call(self.proposal(),'school')
        receipt=service.call(self.proposal(),'school',privileged=True);self.assertTrue(receipt['applied'])
        with self.assertRaises(ServiceRejected):service.call(self.proposal(),'unknown',privileged=True)

    def test_exact_cohort_extension_positive_and_other_cohort_refused(self):
        from copy import deepcopy
        from urllib.parse import quote
        refs=[]
        for cohort in ('A','B'):
            payload=deepcopy(self.env['payload']);obs=payload['school_observation'];obs['ref']['cohort_ref']=cohort
            obs['data']={'due_at':'2026-10-19','deadline_role':'extension','deadline_audience':'cohort'}
            env=c.make_envelope('moodle','school/v1/'+quote(c.canonical_json(obs['ref']),safe=''),
                               'school_observation',payload,NOW.isoformat());self.store.ingest(env)
            ref={k:env[k] for k in ('source','idempotency_key','content_hash')};ref['version']=1;refs.append(ref)
        self.assertEqual(self.apply(self.proposal(due='2026-10-19',refs=[refs[0]]))['reason'],'school_cohort_unresolved')
        self.assertTrue(self.apply(self.proposal(due='2026-10-19',refs=[refs[1]]))['applied'])
        self.assertEqual(tasks._row(self.store.conn,self.target['task_id'])['due_at'],'2026-10-19')

    def test_actual_socket_registered_student_domains_unconfigured_and_public_denied(self):
        from assisthub_core.server import CoreServer
        from assisthub_core.core_protocol import CoreClient,CoreError
        self.store.close()
        try:
            with patch.dict(os.environ, ASSISTHUB_MEMORY_ADOPT_CURRENT='1'), \
                 CoreServer(self.root/'core.db',self.root/'blobs',self.root/'core.sock',service_scopes={},
                            host_socket_path=self.root/'host.sock') as server:
                host=CoreClient(self.root/'host.sock');public=CoreClient(self.root/'core.sock')
                before=server.store.conn.total_changes
                requests=[('state_interpretation','submit_student_deadline',self.proposal(),'school',
                           'SERVICE_REJECTED','student_deadline_unconfigured'),
                          ('student_admin','read_admin_case',{'case_id':'fixture'},'admin',
                           'SERVICE_UNAVAILABLE','student_admin_unconfigured')]
                for domain,operation,args,selector,code,reason in requests:
                    with self.subTest(domain=domain,channel='host'):
                        with self.assertRaises(CoreError) as refusal:
                            host.service(domain,operation,args,scope=selector)
                        self.assertEqual(refusal.exception.code,code)
                        self.assertIn(reason,str(refusal.exception))
                    with self.subTest(domain=domain,channel='public'):
                        with self.assertRaises(CoreError) as refusal:
                            public.service(domain,operation,args,scope=selector)
                        self.assertEqual(refusal.exception.code,'SERVICE_REJECTED')
                        self.assertIn('host_channel_required',str(refusal.exception))
                    self.assertNotIn(operation,c.NAMED_TOOLS)
                self.assertEqual(server.store.conn.total_changes,before)
                self.assertFalse(server.store.conn.in_transaction)
        finally:
            self.store=Store(self.root/'core.db',self.root/'blobs')
