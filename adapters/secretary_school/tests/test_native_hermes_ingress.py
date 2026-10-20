"""Changed transport node only: actual Core/B05/B10; synthetic signed INPUT.

No native selected-source loader is faked. A transport-level selection below is
explicitly not evidence of an upstream Hermes selected-source capability.
"""
from copy import deepcopy
import hashlib
import unittest

from adapters.capability_contracts import EvidenceItem
from adapters.secretary_school.broker import MaterialSourceClient, _validate_processing_response
from adapters.secretary_school.tests import test_native_authority_assembly as assembly_tests
from adapters.secretary_school.tests.test_native_authority_assembly import NativeAssemblyFixture
from adapters.secretary_school.turn_auth import canonical
from adapters.share_intake.manual_selection import ManualSelection, select_manual_evidence
from adapters.share_intake.core_manual_consumer import manual_selection_payload
from assisthub_core.core_protocol import CoreError


class ForwardedAuthority:
    """Test consumer adapter; every decision consults the actual Core issuer."""
    def __init__(self, host, source, ticket):
        self.host,self.source,self.ticket=host,source,ticket

    def check_manual(self, selection):
        if self.source.connection is None:return False
        return self.host.material_authority('manual_check',dict(
            ticket=self.ticket,selection=manual_selection_payload(selection))) == {'allowed':True}


class NativeHermesBrokerTests(NativeAssemblyFixture, unittest.TestCase):
    operation = assembly_tests.NativeProcessingTests.operation
    approval = assembly_tests.NativeProcessingTests.approval

    def transport_selection(self):
        source=MaterialSourceClient(self.root/'b.sock',self.signer,self.source.event,
            [self.source.material.to_dict()])
        self.addCleanup(source.close)
        # Actual B05 parser/current original read, not model-populated evidence.
        released=self.source.read_document(invocation_ref=self.source,
            material_ref=self.source.material,options={})
        self.assertEqual(released.result.status,'ok')
        items=tuple(EvidenceItem.from_dict(e) for e in released.result.to_dict()['data']['items'])
        selected=ManualSelection(source.binding['owner'],source.binding['task'],
            source.binding['selector'],source.binding['epoch'],
            hashlib.sha256(canonical([e.to_dict() for e in items])).hexdigest(),
            'select_manual',self.source.material,items,'ok')
        event=dict(self.source.event,event_id='synthetic-selection-intent',
            text='student input manual manual '+source.binding['selector'])
        payload=dict(challenge=source.challenge,binding=source.binding,
            selection=manual_selection_payload(selected))
        return source,selected,event,payload

    def issue(self, source, event, payload):
        return source.manual_issue(payload,self.signer.issue(event,'manual_issue',payload))

    def test_same_held_session_manual_issue_actual_b05_b10_and_one_shot_release(self):
        source,selected,event,payload=self.transport_selection()
        grant=self.issue(source,event,payload)
        authority=ForwardedAuthority(self.host,source,grant['ticket'])
        result=select_manual_evidence(selected,authority=authority)
        self.assertEqual(result.status,'ok')
        self.assertEqual(result.data['evidence_items'],selected.evidence_items)
        packet=dict(ticket=grant['ticket'],selection=manual_selection_payload(selected))
        self.assertEqual(self.host.material_authority('manual_release',packet),{'allowed':True})
        self.assertEqual(self.host.material_authority('manual_release',packet),{'allowed':False})
        self.assertEqual(select_manual_evidence(selected,authority=authority).status,'needs_authorization')
        self.assertEqual(self.rows(),(0,0,0,0,0,0,0))  # selection/read is no import

    def test_current_wrong_profile_material_epoch_and_evidence_denied(self):
        for change in ('profile','owner','task','selector','material','epoch','evidence'):
            with self.subTest(change=change):
                source,selected,event,payload=self.transport_selection()
                if change=='profile':event=dict(event,profile='secretary-private')
                elif change in ('owner','task','selector'):payload['selection'][change]='wrong-current'
                elif change=='epoch':payload['selection']['epoch']='old-epoch'
                elif change=='material':payload['selection']['material_ref']['sha256']='0'*64
                else:payload['selection']['evidence_items'][0]['material_ref']['sha256']='0'*64
                with self.assertRaises((ValueError,CoreError,PermissionError)):
                    self.issue(source,event,payload)
                source.close()
        self.assertEqual(self.rows(),(0,0,0,0,0,0,0))

    def test_manual_input_cannot_be_forwarded_on_another_held_source(self):
        source,selected,event,payload=self.transport_selection()
        other=MaterialSourceClient(self.root/'b.sock',self.signer,self.source.event,
            [self.source.material.to_dict()])
        self.addCleanup(other.close)
        # Exercise the server too, bypassing only the client's equality guard.
        other._send('manual_issue',payload,self.signer.issue(event,'manual_issue',payload))
        with self.assertRaises(ValueError):other._receive()
        grant=self.issue(source,event,payload)
        authority=ForwardedAuthority(self.host,source,grant['ticket'])
        changed=deepcopy(manual_selection_payload(selected));changed['selection_revision']='old-selection'
        self.assertEqual(self.host.material_authority('manual_check',dict(ticket=grant['ticket'],
            selection=changed)),{'allowed':False})
        self.assertTrue(authority.check_manual(selected))
        self.assertEqual(self.rows(),(0,0,0,0,0,0,0))

    def test_old_credential_no_replay_and_eof_invalidates_ticket(self):
        source,selected,event,payload=self.transport_selection()
        credential=self.signer.issue(event,'manual_issue',payload)
        grant=source.manual_issue(payload,credential)
        with self.assertRaises(ValueError):source.manual_issue(payload,credential)
        source.close()
        self.assertEqual(self.host.material_authority('manual_check',dict(ticket=grant['ticket'],
            selection=manual_selection_payload(selected))),{'allowed':False})
        self.assertEqual(self.rows(),(0,0,0,0,0,0,0))

    def test_signed_stop_revokes_manual_ticket(self):
        source,selected,event,payload=self.transport_selection()
        grant=self.issue(source,event,payload)
        self.assertEqual(source.revoke(dict(event,event_id='stop-now',text='/stop')),
            {'revoked':True,'generation':source.binding['generation']+1})
        self.assertEqual(self.host.material_authority('manual_check',dict(ticket=grant['ticket'],
            selection=manual_selection_payload(selected))),{'allowed':False})
        self.assertEqual(self.rows(),(0,0,0,0,0,0,0))

    def test_expired_manual_input_denied_without_data(self):
        source,selected,event,payload=self.transport_selection()
        credential=self.signer.issue(event,'manual_issue',payload)
        self.now+=301
        with self.assertRaises(ValueError):source.manual_issue(payload,credential)
        self.assertEqual(self.rows(),(0,0,0,0,0,0,0))

    def test_processing_real_current_operation_success_and_exact_read_purpose_denial(self):
        from adapters.multimodal.service import ProcessingAuthority
        operation=self.operation()
        with operation.publication({}) as invocation:
            binding=invocation.envelope['payload']['binding']
            authority=ProcessingAuthority(invocation.port,invocation.envelope,binding)
            authority.check('dispatch');authority.release();authority.release();authority.check('release')
            self.assertEqual(binding['store_epoch'],operation.operation.store_epoch)
            packet=deepcopy(invocation.envelope)
            packet['credential']=self.signer.issue(dict(self.source.event,event_id='read-is-no-approval'),
                'material_read',packet['payload'])
            response=self.client.call_sync('processing_begin',dict(envelope=packet,binding=binding),{})
            self.assertEqual(response,dict(status='needs_authorization',data=None,
                error='current_processing_authority_required'))
            with self.assertRaises(PermissionError):ProcessingAuthority(invocation.port,packet,binding)
            for change in ({'store_epoch':'old'},{'attempt_id':'old'},
                    {'arguments_sha256':'0'*64},{'principal':dict(binding['principal'],profile='private')}):
                with self.subTest(change=change),self.assertRaises(PermissionError):
                    ProcessingAuthority(invocation.port,invocation.envelope,dict(binding,**change))
        self.assertEqual(self.rows(),(0,0,0,0,0,0,0))

    def test_processing_strict_response_shapes_reject_data_denial_widening_and_false_success(self):
        args=dict(binding={'exact':'binding'},envelope={'payload':{'allowed_actions':['release']}})
        malformed=[{'status':'needs_authorization','data':{'ticket':'leak'},'error':'current_processing_authority_required'},
            {'status':'needs_authorization','data':None,'error':'arbitrary'},
            {'status':'needs_authorization','data':None,'error':'current_processing_authority_required','extra':True},
            {'status':'ok','data':{'ticket':'x','binding':args['binding'],'allowed_actions':['dispatch']}},
            {'status':'ok','data':{'ticket':'x','binding':{},'allowed_actions':['release']}},
            {'status':'ok','data':{'ticket':'x','binding':args['binding'],'allowed_actions':['release','release']}}]
        for response in malformed:
            with self.subTest(response=response),self.assertRaises(ValueError):
                _validate_processing_response('processing_begin',args,response)
        for response in ({'status':'ok','data':{'allowed':False}},
                {'status':'ok','data':{'allowed':1}}, {'status':'ok','data':{'allowed':True,'ticket':'x'}}):
            with self.assertRaises(ValueError):_validate_processing_response('processing_check',{},response)
