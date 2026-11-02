"""ING-D006 wiring with real parsers/consumers/ports/Store and signed turns.

B10 current selection, purpose-specific consent and B05 issuer decisions are
explicit fixtures. No live issuer, provider dispatch, socket or atomic
revocation claim is made by the in-process composition.
"""
import asyncio
from copy import deepcopy
from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, MagicMock, patch

from adapters.secretary_school import core_runtime as cr
from adapters.secretary_school.broker import (
    BrokerClient, _validate_student_response, _validate_student_selection_response)
from adapters.secretary_school.document_consumer import ReleasedDocument
from adapters.secretary_school.identity import SchoolObjectRef
from adapters.secretary_school.runtime import SchoolBroker, refused
from adapters.secretary_school.school_commands import parse_command, STUDENT_INPUT_COMMANDS
from adapters.secretary_school.tests.test_document_port import inputs, InProcessClient
from adapters.secretary_school.tests.test_document_port import ConsentBoundary as DocumentConsent
from adapters.secretary_school.tests.test_manual_port import ConsentBoundary as ManualConsent
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from adapters.tests.test_share_manual_selection import CurrentManualAuthority
from assisthub_core import contracts as c
from assisthub_core.store import Store


KINDS = ('manual', 'document')


class ParsingTests(unittest.TestCase):
    def test_input_registry_exact(self):
        self.assertEqual(STUDENT_INPUT_COMMANDS, frozenset((
            'import_student_ics', 'import_student_manual', 'import_student_document')))

    def test_exact_both_prefixes_and_token_limits(self):
        for kind in KINDS:
            for prefix in ('student', '/student'):
                for school, selector in (('school', 'selected'), ('A_.:9-', 'b'*128)):
                    with self.subTest(kind=kind, prefix=prefix, selector=selector):
                        self.assertEqual(parse_command(f'{prefix} input {kind} {school} {selector}'),
                            ('import_student_'+kind, dict(school_selector=school, selector=selector)))

    def test_no_whitespace_normalization_inference_or_missing_tokens(self):
        for kind in KINDS:
            valid=f'student input {kind} school selected'
            for text in (valid+' ', ' '+valid, valid.replace(' ', '  ', 1),
                    valid.replace('school ', 'school\t'), valid+'\n', valid+' extra',
                    f'student input {kind}', f'student input {kind} school',
                    f'student input {kind} '+('x'*129)+' selected',
                    f'student input {kind} school a/b', f'请导入 {kind} school selected',
                    '/'+valid.replace('student', 'Student', 1), None):
                with self.subTest(text=text): self.assertIsNone(parse_command(text))


def valid_response():
    envelope=c.make_envelope('manual', 'school/v1/test', 'school_observation', {},
        '2026-10-19T00:00:00Z')
    receipt=dict(receipt_id='receipt', idempotency_key=envelope['idempotency_key'],
        status='accepted', content_hash=envelope['content_hash'],
        recorded_at='2026-10-19T00:00:00Z', detail=None)
    return dict(status='ok', data=dict(receipts=[receipt], unchanged=False), gaps=[])


def partial_response():
    result=valid_response()
    result.update(status='partial',gaps=['document_coverage_partial'])
    return result


class ResponseTests(unittest.TestCase):
    def test_legal_matrix_and_exact_arguments(self):
        values=[refused(), valid_response(), partial_response(), dict(status='unknown', data=None, gaps=['uncertain']),
            dict(status='unavailable', data=None, gaps=[]), dict(status='failed', data=None, gaps=['denied'])]
        duplicate=valid_response();duplicate['data']['receipts'][0]['status']='duplicate'
        duplicate['data']['unchanged']=True;values.append(duplicate)
        conflict=valid_response();conflict['data']['receipts'][0]['status']='conflict';values.append(conflict)
        for kind in KINDS:
            for value in values:
                _validate_student_response('import_student_'+kind,
                    dict(school_selector='school', selector='selected'), value)
            for args in ({}, {'input_selector':'school'}, {'school_selector':'school'},
                    dict(school_selector='school', selector='selected', extra=True), None):
                with self.subTest(kind=kind,args=args), self.assertRaises(ValueError):
                    _validate_student_response('import_student_'+kind, args, refused())

    def test_rejects_malformed_status_shape_gaps_data_and_receipts(self):
        values=[None, [], {}, dict(status='partial',data=None,gaps=['partial']),
            dict(status='unknown',data=None,gaps=[]), dict(status='unknown',data={},gaps=['gap']),
            dict(status='failed',data={},gaps=[]), dict(status='unavailable',data=[],gaps=[])]
        for field, value in (('status','empty'),('gaps',['gap']),('gaps',[1]),
                ('gaps',[' ']),('gaps',()),('extra',True),('data',None)):
            result=valid_response();result[field]=value;values.append(result)
        for field, value in (('receipts',[]),('receipts',[{},{}]),('receipts',[None]),
                ('receipts',()),('unchanged',0),('unchanged',1),('extra',False)):
            result=valid_response();result['data'][field]=value;values.append(result)
        for field,value in (('receipt_id',None),('receipt_id',' '),('status','rejected'),
                ('status','fake'),('detail','stale_attempt'),('content_hash','bad'),
                ('idempotency_key','calendar:school/v1/test'),('recorded_at','yesterday'),
                ('recorded_at','2026-10-19T00:00:00'),('extra',True)):
            result=valid_response();result['data']['receipts'][0][field]=value;values.append(result)
        result=valid_response();del result['data']['unchanged'];values.append(result)
        for value in values:
            with self.subTest(value=value), self.assertRaises(ValueError):
                _validate_student_selection_response(value)

    def test_partial_requires_gaps_one_valid_receipt_and_boolean_unchanged(self):
        for unchanged in (False,True):
            result=partial_response();result['data']['unchanged']=unchanged
            _validate_student_selection_response(result)
        values=[]
        result=partial_response();result['gaps']=[];values.append(result)
        for receipts in ([],valid_response()['data']['receipts']*2,[{}]):
            result=partial_response();result['data']['receipts']=receipts;values.append(result)
        for unchanged in (0,1,None):
            result=partial_response();result['data']['unchanged']=unchanged;values.append(result)
        for result in values:
            with self.subTest(result=result),self.assertRaises(ValueError):
                _validate_student_selection_response(result)

    def test_broker_client_dispatches_operation_specific_validator(self):
        for kind in KINDS:
            for result in (valid_response(),partial_response(),dict(status='unknown',data=None,gaps=['uncertain'])):
                connection=MagicMock()
                connection.__enter__.return_value=connection
                incoming=connection.makefile.return_value.__enter__.return_value
                incoming.readline.return_value=json.dumps(result).encode()+b'\n'
                with patch('adapters.secretary_school.broker.socket.socket',return_value=connection):
                    self.assertEqual(BrokerClient('fixture').call_sync('import_student_'+kind,
                        dict(school_selector='school', selector='selected'), {}), result)


class WiringFixture:
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix='student-wiring-')
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve();self.root.chmod(0o700)
        self.selection, old_binding, _, self.cap=inputs(self.root)
        # Explicit host fixture supplies evidence scope; native extraction alone
        # leaves it unknown. Partial coverage is exercised separately below.
        items=tuple(replace(e,scope='course:1') for e in self.selection.evidence_items)
        self.selection=replace(self.selection,evidence_items=items)
        self.cap=replace(self.cap,data=dict(self.cap.data,items=[e.to_dict() for e in items]))
        self.store=Store(self.root/'core.db', self.root/'blobs');self.addCleanup(self.store.close)
        self.client=InProcessClient(self.store)
        self.signer=TurnSigner(b'w'*32, owner='owner', chat='chat')
        self.verifier=TurnVerifier(b'w'*32, owner='owner', chat='chat')
        self.config=dict(owner='owner',chat='chat',student_inputs_file=str(self.root/'inputs.json'),
            core=dict(socket=str(self.root/'worker.sock'),host_socket=str(self.root/'host.sock')))
        self.entries={kind:dict(kind=kind,principal=dict(sender='owner',chat='chat',profile='secretary-school'),
            school={k:getattr(old_binding['school_ref'],k) for k in
                ('site_ref','account_ref','term_ref','course_ref','cohort_ref')},
            checkpoint_dir=str(self.root/(kind+'-cp'))) for kind in KINDS}
        self.events={kind:dict(sender='owner',chat='chat',profile='secretary-school',event_id=kind+'-event',
            text=f'student input {kind} {kind} selected') for kind in KINDS}
        self.bindings={kind:dict(old_binding,operation='import_student_'+kind,school_selector=kind,
            school_ref=SchoolObjectRef(**self.entries[kind]['school'],kind=kind,object_id='binding')) for kind in KINDS}
        self.save_bindings()
        self.authority=CurrentManualAuthority(self.selection)
        self.loader=Mock(side_effect=lambda kind,args,event:self.selection)
        self.consents={kind:cls(self.selection,self.bindings[kind],self.events[kind])
            for kind,cls in (('manual',ManualConsent),('document',DocumentConsent))}
        # Native parser output is real; its opaque release wrapper is a host
        # fixture, not a B05 provider/issuer proof.
        self.mm=Mock()
        self.mm.read_document.side_effect=lambda **kw:ReleasedDocument(self.cap,object())
        self.context=Mock(side_effect=lambda selection,**kw:dict(mm_port=self.mm,
            invocation_ref=object(),coverage={'status':'complete','scope':'course:1'},options={},processing=None))
        self.rebuild()

    def save_bindings(self):
        path=Path(self.config['student_inputs_file'])
        path.write_text(json.dumps(dict(version=1,bindings=self.entries)));path.chmod(0o600)

    def rebuild(self, **overrides):
        self.dependencies=dict(client=self.client,selection_loader=self.loader,
            selection_authority=self.authority,manual_consent=self.consents['manual'],
            document_consent=self.consents['document'],document_context=self.context)
        self.dependencies.update(overrides)
        self.handlers=cr.build_student_selection_handlers(self.store,self.verifier,self.config,**self.dependencies)
        self.broker=SchoolBroker(self.store,self.verifier,provider_env={},spool_dir=self.root/'usage',
            student_manual=self.handlers[0],student_document=self.handlers[1],
            student_inputs=Mock(side_effect=AssertionError('ICS branch must not handle selections')))

    def call(self, kind, *, args=None, event=None, broker=None):
        args=dict(school_selector=kind,selector='selected') if args is None else args
        event=self.events[kind] if event is None else event
        name='import_student_'+kind
        return asyncio.run((broker or self.broker).call(name,args,self.signer.issue(event,name,args)))

    def counts(self):
        with self.store._lock:
            return tuple(self.store.conn.execute('SELECT count(*) FROM '+table).fetchone()[0]
                for table in ('source_events','receipts','tasks','events','cases'))


class SchoolBrokerTests(WiringFixture, unittest.TestCase):
    def test_missing_handlers_refuse_before_generic_input_branch(self):
        broker=SchoolBroker(self.store,self.verifier,provider_env={},spool_dir=self.root/'usage',
            student_inputs=Mock())
        for kind in KINDS:self.assertEqual(self.call(kind,broker=broker),refused())
        broker.student_inputs.call.assert_not_called()

    def test_signed_text_argument_mismatch_refuses_before_consumer(self):
        for kind in KINDS:
            for event in (dict(self.events[kind],text='请导入材料'),
                    dict(self.events[kind],text=self.events[kind]['text']+' extra')):
                self.assertEqual(self.call(kind,event=event),refused())
            self.assertEqual(self.call(kind,args=dict(school_selector=kind,selector='other')),refused())
        self.loader.assert_not_called()

    def test_ok_partial_and_unknown_passthrough_to_correct_handler(self):
        for kind in KINDS:
            for result in (valid_response(),partial_response(),dict(status='unknown',data=None,gaps=['lost'])):
                callback=Mock(return_value=result)
                setattr(self.broker,'student_'+kind,callback)
                self.assertEqual(self.call(kind),result)
                args=callback.call_args.args
                self.assertEqual(args[:2],('import_student_'+kind,dict(school_selector=kind,selector='selected')))
                self.assertEqual(args[3],self.events[kind])


class RuntimeWiringTests(WiringFixture, unittest.TestCase):
    def test_manual_and_document_consumers_ports_store_and_readback(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                result=self.call(kind);self.assertEqual(result['status'],'ok',result)
                _validate_student_response('import_student_'+kind,dict(school_selector=kind,selector='selected'),result)
                receipt=result['data']['receipts'][0]
                row=self.store.conn.execute('SELECT e.*,r.status AS receipt_status FROM source_events e '
                    'JOIN receipts r ON r.event_id=e.id WHERE r.receipt_id=?',(receipt['receipt_id'],)).fetchone()
                self.assertEqual((row['idempotency_key'],row['content_hash'],row['receipt_status']),
                    (receipt['idempotency_key'],receipt['content_hash'],receipt['status']))
                payload=json.loads(row['payload_json'])['school_observation']
                self.assertEqual(payload['ref'],self.bindings[kind]['school_ref'].to_dict())
                self.assertFalse(payload['data']['official']);self.assertFalse(payload['data']['official_compliance'])
                self.assertFalse(result['data']['unchanged'])
        self.assertEqual(self.counts(),(2,2,0,0,0))

    def test_document_partial_retains_committed_receipt_and_gaps(self):
        self.context.side_effect=lambda selected,**kw:dict(mm_port=self.mm,invocation_ref=object(),
            coverage={'status':'partial','scope':'course:1'},options={},processing=None)
        result=self.call('document')
        self.assertEqual(result['status'],'partial',result)
        self.assertEqual(result['gaps'],['document_coverage_partial'])
        _validate_student_selection_response(result)
        self.assertFalse(result['data']['unchanged'])
        receipt=result['data']['receipts'][0]
        row=self.store.conn.execute('SELECT e.payload_json,r.receipt_id FROM source_events e '
            'JOIN receipts r ON r.event_id=e.id WHERE r.receipt_id=?',(receipt['receipt_id'],)).fetchone()
        self.assertEqual(json.loads(row['payload_json'])['coverage_gaps'],result['gaps'])
        self.assertEqual(self.counts(),(1,1,0,0,0))

    def test_manual_partial_selection_is_unknown_without_submission(self):
        # ManualSchoolConsumer only releases ok: non-ok selections (including
        # partial), non-ok port responses and release failures become unknown.
        self.selection=replace(self.selection,evidence_status='partial')
        self.authority.expected=self.selection
        result=self.call('manual')
        self.assertEqual(result['status'],'unknown');self.assertIsNone(result['data'])
        self.assertIn('manual_selection_not_ready',result['gaps'])
        self.assertEqual(self.counts(),(0,0,0,0,0))

    def test_absent_real_dependencies_fail_closed(self):
        for dependency in ('selection_loader','selection_authority','manual_consent',
                'document_consent','document_context'):
            self.rebuild(**{dependency:None})
            kinds=KINDS if dependency.startswith('selection_') else (
                ('manual',) if dependency=='manual_consent' else ('document',))
            for kind in kinds:
                self.assertEqual(self.call(kind),refused())
        self.assertEqual(self.counts(),(0,0,0,0,0));self.mm.read_document.assert_not_called()

    def test_missing_configuration_or_wrong_kind_and_principal_refuse(self):
        for kind in KINDS:
            original=deepcopy(self.entries)
            del self.entries[kind];self.save_bindings()
            self.assertEqual(self.call(kind),refused())
            self.entries=deepcopy(original)
            self.entries[kind]['kind']='document' if kind=='manual' else 'manual';self.save_bindings()
            # The other configured kind has the same full identity, so the
            # config validator itself rejects this duplicate before routing.
            self.assertEqual(self.call(kind)['status'],'unknown')
            self.entries=original;self.save_bindings()
        self.assertEqual(self.counts(),(0,0,0,0,0))

    def test_loader_refreshes_epoch_revision_each_invocation_and_no_cache(self):
        self.authority.active=False
        self.assertEqual(self.call('manual')['status'],'unknown')
        self.selection=replace(self.selection,epoch='new-epoch',selection_revision='new-revision')
        self.authority.expected=self.selection
        self.assertEqual(self.call('manual')['status'],'unknown')
        self.assertEqual(self.loader.call_count,2)
        self.assertEqual(self.counts(),(0,0,0,0,0))

    def test_selection_owner_selector_wrong_or_query_lost_is_unknown(self):
        for selection in (None,replace(self.selection,owner='foreign'),replace(self.selection,selector='other')):
            self.loader.side_effect=None;self.loader.return_value=selection
            for kind in KINDS:self.assertEqual(self.call(kind)['status'],'unknown')
        self.loader.side_effect=EOFError('sensitive issuer detail')
        self.assertNotIn('sensitive',repr(self.call('manual')))
        self.assertEqual(self.counts(),(0,0,0,0,0))

    def test_config_revoke_before_effect_and_after_commit_withholds_receipt(self):
        original=self.client.ingest
        def revoke(envelope):
            result=original(envelope)
            del self.entries['manual'];self.save_bindings()
            return result
        with patch.object(self.client,'ingest',side_effect=revoke) as ingest:
            result=self.call('manual')
        self.assertEqual(result['status'],'unknown');self.assertIsNone(result['data'])
        self.assertEqual(ingest.call_count,1);self.assertEqual(self.counts(),(1,1,0,0,0))
        self.authority.active=False
        self.assertEqual(self.call('document')['status'],'unknown')
        self.assertEqual(self.counts(),(1,1,0,0,0))

    def test_uncertain_commit_never_retries_on_cold_handler(self):
        for kind in KINDS:
            with patch.object(self.client,'ingest',side_effect=TimeoutError('uncertain')) as ingest:
                self.assertEqual(self.call(kind)['status'],'unknown');self.assertEqual(ingest.call_count,1)
            self.rebuild()
            with patch.object(self.client,'ingest',wraps=self.client.ingest) as ingest:
                self.assertEqual(self.call(kind)['status'],'unknown');ingest.assert_not_called()
        self.assertEqual(self.counts(),(0,0,0,0,0))

    def test_ocr_without_processing_refuses_before_read_or_ingest(self):
        material=replace(self.selection.material_ref,mime='application/pdf')
        items=tuple(replace(e,material_ref=material,evidence_kind='ocr') for e in self.selection.evidence_items)
        self.selection=replace(self.selection,material_ref=material,evidence_items=items)
        self.authority.expected=self.selection
        self.assertEqual(self.call('document')['status'],'unknown')
        self.mm.read_document.assert_not_called();self.assertEqual(self.counts(),(0,0,0,0,0))

    def test_pdf_ocr_processing_is_injected_and_rechecked_through_real_guards(self):
        from adapters.multimodal.production import ProcessingBrokerAuthority, ProcessingHostContext
        from adapters.multimodal.service import processing_binding
        from adapters.secretary_school.document_consumer import DocumentProcessingInvocation
        from adapters.secretary_school.tests.test_document_consumer import capability, item
        material=replace(self.selection.material_ref,mime='application/pdf')
        evidence=item(material,evidence_kind='ocr',locator={'kind':'page','page':1})
        self.selection=replace(self.selection,material_ref=material,evidence_items=(evidence,))
        self.cap=capability(material,(evidence,),parser='pdf_ocr')
        self.authority.expected=self.selection
        self.bindings['document']['material_ref']=material
        self.consents['document']=DocumentConsent(self.selection,self.bindings['document'],self.events['document'])
        host=ProcessingHostContext('owner','chat','secretary-school','host','task','attempt')
        bound=processing_binding(host.to_dict(),material,'parse_document',
            {'material_ref':material.to_dict(),'options':{}},'attempt','process-epoch')
        envelope=dict(payload=dict(binding=bound,allowed_actions=['release'],
            consent=dict(kind='explicit_processing_approval',event_id='fixture',action='parse_document')),
            credential={'fixture':'issuer-only'})
        processing=DocumentProcessingInvocation(ProcessingBrokerAuthority('/fixture'),envelope,host,'process-epoch')
        self.context.side_effect=lambda selected,**kw:dict(mm_port=self.mm,invocation_ref=object(),
            coverage={'status':'complete','scope':'course:1'},options={},processing=processing)
        self.rebuild()
        calls=[]
        def reply(name,args,outer):
            calls.append((name,deepcopy(args)))
            self.assertEqual(outer,{})
            if name=='processing_begin':
                return dict(status='ok',data=dict(ticket='fixture-ticket',binding=args['binding'],allowed_actions=['release']))
            return dict(status='ok',data=dict(allowed=True))
        with patch.object(BrokerClient,'call_sync',side_effect=reply):result=self.call('document')
        self.assertEqual(result['status'],'ok',result);self.assertEqual(self.counts(),(1,1,0,0,0))
        names=[name for name,_ in calls]
        self.assertEqual(names.count('processing_begin'),1);self.assertEqual(names.count('processing_release'),1)
        self.assertGreater(names.count('processing_check'),5)
        self.assertTrue(all(args['binding']==bound for _,args in calls))

    def test_slash_prefix_keeps_signed_original_intent_through_ports(self):
        for kind in KINDS:
            self.events[kind]['text']='/'+self.events[kind]['text']
            self.consents[kind].event=deepcopy(self.events[kind])
            self.assertEqual(self.call(kind)['status'],'ok')
        self.assertEqual(self.counts(),(2,2,0,0,0))

    def test_ics_shaped_manual_document_bindings_require_exact_scope_principal_and_private_path(self):
        loaded=cr.load_student_input_bindings(self.config)
        self.assertEqual(loaded,self.entries)
        original=deepcopy(self.entries)
        for kind in KINDS:
            variants=[]
            for field in self.entries[kind]['school']:
                changed=deepcopy(original);del changed[kind]['school'][field];variants.append(changed)
            for field in ('term_ref','cohort_ref'):
                changed=deepcopy(original);changed[kind]['school'][field]=None;variants.append(changed)
            for field,value in (('kind','document'),('object_id',2),('extra',True)):
                changed=deepcopy(original);changed[kind]['school'][field]=value;variants.append(changed)
            for field,value in (('principal',dict(sender='other',chat='chat',profile='secretary-school')),
                    ('extra',True),('checkpoint_dir','relative')):
                changed=deepcopy(original);changed[kind][field]=value;variants.append(changed)
            for changed in variants:
                self.entries=changed;self.save_bindings()
                with self.assertRaises((ValueError,TypeError)):cr.load_student_input_bindings(self.config)
        self.entries=original;self.save_bindings()
        Path(self.config['student_inputs_file']).chmod(0o644)
        with self.assertRaises(ValueError):cr.load_student_input_bindings(self.config)

    def test_mixed_config_does_not_relax_ics_fields(self):
        self.entries['ics']=dict(kind='ics',principal=self.entries['manual']['principal'],
            school=self.entries['manual']['school'],checkpoint_dir=str(self.root/'ics-cp'))
        self.save_bindings()
        with self.assertRaises(ValueError):cr.load_student_input_bindings(self.config)

    def test_build_runtime_mounts_handlers_default_closed_and_filters_ics(self):
        # Real runtime assembly; only allocated listeners/release scaffolding
        # are fixtures so this test needs no AF_UNIX permission.
        config=dict(self.config,source_root=str(Path(cr.__file__).resolve().parents[2]),school_user='fixture',
            core_turn_key_file='fixture',usage_spool=str(self.root/'usage'),broker_socket='fixture',
            release=dict(root=str(self.root/'release'),targets={},hermes_python='unused',
                hermes_source='unused',tools=[],scenario_command=['/usr/bin/true']))
        config['core']=dict(config['core'],db=str(self.root/'core.db'),blobs=str(self.root/'blobs'))
        core=SimpleNamespace(store=self.store,services=SimpleNamespace(release=Mock()))
        with patch.object(cr.pwd,'getpwnam',return_value=SimpleNamespace(pw_uid=os.geteuid()+10000)), \
                patch.object(cr,'load_key',return_value=b'w'*32),patch.object(cr,'release_factory'), \
                patch.object(cr,'TrustedScenarioCommand'),patch.object(cr,'load_runtime_mail_bindings',return_value={}), \
                patch.object(cr,'load_runtime_memory_bindings',return_value=None), \
                patch('assisthub_core.service_host.environment_scopes',return_value={}), \
                patch('assisthub_core.skills_release.runtime.refresh_visibility'), \
                patch('assisthub_core.server.CoreServer',return_value=core),patch.object(cr,'BrokerServer') as server:
            actual,_=cr.build_runtime(config,provider_env={})
        self.assertIs(actual,core)
        broker=server.call_args.args[1]
        self.assertEqual(broker.student_inputs.bindings_loader(),{})
        for kind in KINDS:self.assertEqual(self.call(kind,broker=broker),refused())
        self.assertEqual(self.counts(),(0,0,0,0,0))
        # The same public constructor also forwards the host's real ports;
        # only the Core transport becomes an in-process Store adapter here.
        injected={'student_'+key:value for key,value in self.dependencies.items() if key!='client'}
        with patch.object(cr.pwd,'getpwnam',return_value=SimpleNamespace(pw_uid=os.geteuid()+10000)), \
                patch.object(cr,'load_key',return_value=b'w'*32),patch.object(cr,'release_factory'), \
                patch.object(cr,'TrustedScenarioCommand'),patch.object(cr,'load_runtime_mail_bindings',return_value={}), \
                patch.object(cr,'load_runtime_memory_bindings',return_value=None), \
                patch('assisthub_core.service_host.environment_scopes',return_value={}), \
                patch('assisthub_core.skills_release.runtime.refresh_visibility'), \
                patch('assisthub_core.server.CoreServer',return_value=core),patch.object(cr,'BrokerServer') as server, \
                patch('assisthub_core.core_protocol.CoreClient',return_value=self.client):
            cr.build_runtime(config,provider_env={},**injected)
        broker=server.call_args.args[1]
        for kind in KINDS:self.assertEqual(self.call(kind,broker=broker)['status'],'ok')
        self.assertEqual(self.counts(),(2,2,0,0,0))


if __name__=='__main__':unittest.main()
