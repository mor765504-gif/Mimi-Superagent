"""Actual native issuers/consumers/Core sockets; signed INPUT is synthetic.

Local text/PDF fixtures are not real-user consent or real-provider RC. No
CurrentManualAuthority, consent=True callback, mock issuer or fake receipt.
"""
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from adapters.capability_contracts import MaterialRef
from adapters.secretary_school.broker import BrokerClient, BrokerServer
from adapters.secretary_school.native_authority import (
    NativeAuthorityAssembly, NativeMaterialSource, NativeProcessingOperation)
from adapters.secretary_school.runtime import SchoolBroker, refused
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from assisthub_core.core_protocol import CoreClient, CoreSession, CoreUnavailable
from assisthub_core.server import CoreServer
from assisthub_core.store import open_reader


def _pdf_bytes(text=None):
    """Real single-page PDF, with an optional extractable Helvetica text layer."""
    import io
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    if text is not None:
        font = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
            NameObject('/Subtype'): NameObject('/Type1'),
            NameObject('/BaseFont'): NameObject('/Helvetica')})
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'):
            DictionaryObject({NameObject('/F1'): writer._add_object(font)})})
        stream = DecodedStreamObject()
        stream.set_data(('BT /F1 12 Tf 40 700 Td ('+text+') Tj ET').encode('ascii'))
        page[NameObject('/Contents')] = writer._add_object(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


class NativeAssemblyFixture:
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='native-assembly-', dir=Path('/tmp').resolve())
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.root.chmod(0o700)
        self.now = 1000
        self.signer = TurnSigner(b'n'*32, owner='owner', chat='chat', clock=self.clock)
        self.verifier = TurnVerifier(b'n'*32, owner='owner', chat='chat', clock=self.clock)
        self.core = CoreServer(self.root/'core.db', self.root/'blobs', self.root/'w.sock',
            host_socket_path=self.root/'h.sock', p34_key=b'p'*32,
            material_turn_verifier=TurnVerifier(b'n'*32,owner='owner',chat='chat',clock=self.clock))
        self.core.start()
        self.addCleanup(self.core.stop)
        self.host = CoreClient(self.root/'h.sock')
        self.config = dict(owner='owner',chat='chat',student_inputs_file=str(self.root/'inputs.json'),
            core=dict(socket=str(self.root/'w.sock'),host_socket=str(self.root/'h.sock')))
        self.entries = {kind:dict(kind=kind,
            principal=dict(sender='owner',chat='chat',profile='secretary-school'),
            school=dict(site_ref='site',account_ref='account',term_ref='term',course_ref=1,cohort_ref='cohort'),
            checkpoint_dir=str(self.root/(kind+'-cp'))) for kind in ('manual','document')}
        self.write_bindings()
        self.broker = SchoolBroker(self.core.store,self.verifier,provider_env={},spool_dir=self.root/'usage',
            material_host_socket=self.root/'h.sock')
        self.ipc = BrokerServer(self.root/'b.sock',self.broker,school_uid=os.geteuid())
        self.ipc.start()
        self.addCleanup(self.ipc.stop)
        self.client = BrokerClient(self.root/'b.sock')
        self.source = self.make_source()
        self.assembly = NativeAuthorityAssembly(self.core.store,self.verifier,self.config,
            source_loader=self.source_loader)
        self.broker.native_authority = self.assembly

    def clock(self):return self.now

    def write_bindings(self):
        path = self.root/'inputs.json'
        path.write_text(json.dumps(dict(version=1,bindings=self.entries)))
        path.chmod(0o600)

    def source_loader(self, kind, args, event):
        # Trusted host lookup of the CURRENT held source; no model source fields.
        if (args['selector'] != self.source.binding['selector'] or
                event['sender'] != self.source.binding['owner'] or self.source.session.connection is None):
            raise PermissionError('native_source_missing')
        return self.source

    def make_source(self, raw=None, mime='text/plain', name='synthetic.txt'):
        raw = raw or b'Synthetic native text with a real paragraph locator. No official school decision.\n'
        digest = hashlib.sha256(raw).hexdigest()
        event = dict(sender='owner',chat='chat',profile='secretary-school',event_id='native-upload',
            text='Read this attached local synthetic document')
        material = MaterialRef({'surface':'school-lark','event_id':event['event_id']},event['event_id'],
            digest,mime,name,'blob:native-'+digest,
            '2026-10-19T00:00:00Z',(),'original')
        from adapters.multimodal.production import MaterialRegistry
        materials = self.root/'materials'
        materials.mkdir(mode=0o700,exist_ok=True)
        self.registry = MaterialRegistry(materials,'owner',canonical_reads=True)
        # Existing registry storage categories are image/audio/video. This is
        # only its legacy storage bucket; native MIME/parser remain text/plain.
        self.registry.register(material,raw,category='image')
        self.path = self.registry.resolve(material)
        session = CoreSession(self.root/'h.sock').connect()
        self.addCleanup(session.close)
        challenge = session.material_authority('challenge',{})
        payload = dict(challenge=challenge,materials=[material.to_dict()],actions=['read'])
        binding = session.material_authority('issue',dict(payload=payload,
            credential=self.signer.issue(event,'material_issue',payload)))
        return NativeMaterialSource(session=session,challenge=challenge,binding=binding,event=event,
            signer=self.signer,material=material,broker_socket=self.root/'b.sock',
            context=dict(blob_root=materials,resolve_blob=self.registry.resolve,
                material_registry=self.registry,client=None,pdf_ocr_enabled=False))

    def resolve(self, material):
        if material != self.source.material:raise PermissionError('exact_original_required')
        return self.path

    def intent(self, kind):
        args = dict(school_selector=kind,selector=self.source.binding['selector'])
        event = dict(sender='owner',chat='chat',profile='secretary-school',event_id='native-import-'+kind,
            text=f"student input {kind} {kind} {args['selector']}")
        return event,args

    def call(self,kind,credential=None,event=None,args=None):
        original,arguments = self.intent(kind)
        event = original if event is None else event
        args = arguments if args is None else args
        name = 'import_student_'+kind
        return self.client.call_sync(name,args,
            self.signer.issue(event,name,args) if credential is None else credential)

    def rows(self):
        with closing(open_reader(self.core.store.db_path)) as reader:
            return tuple(reader.execute('SELECT count(*) FROM '+table).fetchone()[0]
                for table in ('source_events','receipts','tasks','events','cases','waiting','action_requests'))

    def assert_readback(self,result):
        receipt = result['data']['receipts'][0]
        with closing(open_reader(self.core.store.db_path)) as reader:
            row = reader.execute('SELECT e.*,r.content_hash AS receipt_hash FROM receipts r '
                'JOIN source_events e ON e.id=r.event_id WHERE r.receipt_id=?',(receipt['receipt_id'],)).fetchone()
        self.assertEqual(row['content_hash'],receipt['content_hash'])
        self.assertEqual(row['receipt_hash'],receipt['content_hash'])
        observation = json.loads(row['payload_json'])['school_observation']
        self.assertEqual(observation['material_refs'],[self.source.material.to_dict()])
        if self.source.material.mime == 'text/plain':
            self.assertEqual(observation['evidence_items'][0]['excerpt'],self.path.read_text())
        self.assertIs(observation['data']['official'],False)
        self.assertIs(observation['data']['official_compliance'],False)
        self.assertEqual(observation['ref']['cohort_ref'],'cohort')
        self.assertIs(type(observation['ref']['course_ref']),int)
        self.assertEqual(self.rows(),(1,1,0,0,0,0,0))

class NativeAssemblyTests(NativeAssemblyFixture, unittest.TestCase):
    def test_actual_manual_issuer_b10_consumer_socket_ingest_persistent_readback(self):
        result = self.call('manual')
        self.assertEqual(result['status'],'ok',result)
        self.assert_readback(result)
        invocation = self.source.invocation
        self.assertFalse(invocation.authority.check_manual(invocation.selection))
        self.assertFalse(invocation.authority.release_manual(invocation.selection))
        self.assertEqual(self.call('manual'),refused())
        self.assertEqual(self.rows(),(1,1,0,0,0,0,0))

    def test_actual_document_parser_b10_consumer_socket_ingest_persistent_readback(self):
        result = self.call('document')
        # Full configured School binding does not upgrade unknown source scope.
        self.assertEqual(result['status'],'partial',result)
        self.assertEqual(result['gaps'],['document_evidence_scope_unknown','school_scope_unknown'])
        self.assert_readback(result)
        self.assertEqual(self.call('document'),refused())

    def test_generic_text_and_wrong_signature_binding_never_derive_or_import(self):
        event,args = self.intent('manual')
        generic = dict(event,text='Please look at this school document')
        self.assertEqual(self.call('manual',event=generic),refused())
        signature = self.signer.issue(event,'import_student_manual',args)
        self.assertEqual(self.call('manual',signature,args=dict(args,selector='wrong')),refused())
        self.assertIsNone(self.source.invocation)
        self.assertEqual(self.rows(),(0,0,0,0,0,0,0))

    def test_missing_native_context_refuses_and_no_reassembly_replay(self):
        self.broker.native_authority = NativeAuthorityAssembly(self.core.store,self.verifier,self.config,
            source_loader=self.missing_source)
        for kind in ('manual','document'):
            self.assertEqual(self.call(kind),refused())
        self.assertEqual(self.rows(),(0,0,0,0,0,0,0))

    def missing_source(self,*args):return None

    def test_exact_old_turn_nonce_no_replay_and_expiry(self):
        event,args = self.intent('manual')
        credential = self.signer.issue(event,'import_student_manual',args)
        self.assertEqual(self.call('manual',credential)['status'],'ok')
        self.assertEqual(self.call('manual',credential),refused())
        self.now += 301
        self.assertEqual(self.call('manual',credential),refused())
        self.assertEqual(self.rows(),(1,1,0,0,0,0,0))

    def test_revoked_native_source_does_not_upgrade_read_to_manual(self):
        payload = dict(binding=self.source.binding)
        stop = dict(self.source.event,event_id='native-stop',text='/stop')
        self.source.session.material_authority('revoke',dict(payload=payload,
            credential=self.signer.issue(stop,'material_revoke',payload)))
        for kind in ('manual','document'):
            result = self.call(kind)
            self.assertEqual(result['status'],'unknown',result)
        self.assertEqual(self.rows(),(0,0,0,0,0,0,0))

    def test_wrong_full_school_binding_at_real_commit_suppresses_effect(self):
        assembly = NativeAuthorityAssembly(self.core.store,self.verifier,self.config,
            source_loader=self.source_loader,client=BindingChangeClient(self))
        self.broker.native_authority = assembly
        result = self.call('manual')
        self.assertEqual(result['status'],'unknown',result)
        # Binding changed before the actual Core write; no fake consent permits it.
        self.assertEqual(self.rows(),(0,0,0,0,0,0,0))

    def test_unknown_after_actual_commit_reconciles_without_second_ingest(self):
        lost = LostReplyClient(self.host)
        self.broker.native_authority = NativeAuthorityAssembly(self.core.store,self.verifier,self.config,
            source_loader=self.source_loader,client=lost)
        result = self.call('manual')
        self.assertEqual(result['status'],'unknown',result)
        self.assertEqual(self.rows(),(1,1,0,0,0,0,0))
        # New explicit delivery of the SAME original signed native intent uses
        # the existing current ticket and sealed SUBMITTING receipt lookup.
        reconciled = self.call('manual')
        self.assertEqual(reconciled['status'],'ok',reconciled)
        self.assert_readback(reconciled)
        self.assertEqual(lost.calls,1)

    def test_revocation_after_actual_commit_withholds_receipt(self):
        self.broker.native_authority = NativeAuthorityAssembly(self.core.store,self.verifier,self.config,
            source_loader=self.source_loader,client=RevokeAfterCommitClient(self))
        result = self.call('manual')
        self.assertEqual(result['status'],'unknown',result)
        self.assertIsNone(result['data'])
        self.assertEqual(self.rows(),(1,1,0,0,0,0,0))
        self.assertEqual(self.call('manual')['status'],'unknown')
        self.assertEqual(self.rows(),(1,1,0,0,0,0,0))

    def test_real_manual_ticket_checks_entire_selection_and_evidence(self):
        self.broker.native_authority = NativeAuthorityAssembly(self.core.store,self.verifier,self.config,
            source_loader=self.source_loader,client=LostReplyClient(self.host))
        self.assertEqual(self.call('manual')['status'],'unknown')
        invocation = self.source.invocation
        self.assertTrue(invocation.authority.check_manual(invocation.selection))
        for field in ('owner','task','selector','epoch','selection_revision'):
            wrong = replace(invocation.selection,**{field:'wrong'})
            self.assertFalse(invocation.authority.check_manual(wrong),field)
        wrong = replace(invocation.selection,evidence_items=(replace(
            invocation.selection.evidence_items[0],excerpt='tampered evidence'),))
        self.assertFalse(invocation.authority.check_manual(wrong))
        self.assertTrue(invocation.authority.check_manual(invocation.selection))

    def test_eof_does_not_import(self):
        self.source.session.close()
        self.assertEqual(self.call('manual')['status'],'unknown')
        self.assertEqual(self.rows(),(0,0,0,0,0,0,0))


class LostReplyClient:
    """Transport fault fixture AFTER actual AF_UNIX commit, never a fake issuer."""
    def __init__(self,client):self.client,self.calls = client,0
    def ingest(self,envelope):
        self.calls += 1
        self.client.ingest(envelope)
        raise CoreUnavailable('synthetic lost reply after actual commit')


class BindingChangeClient:
    """Deterministic binding/revocation race fixture; never returns a receipt."""
    def __init__(self,test):self.test = test
    def ingest(self,envelope):
        test = self.test
        test.entries['manual']['school']['cohort_ref'] = 'wrong-current-cohort'
        test.write_bindings()
        # Simulate a wait at transport boundary, then recheck current authority.
        test.assertFalse(test.source.invocation.check_manual(test.source.invocation.selection))
        raise PermissionError('current binding changed')


class RevokeAfterCommitClient:
    """Actual commit then actual signed native revoke on the held source."""
    def __init__(self,test):self.test = test
    def ingest(self,envelope):
        test = self.test
        receipt = test.host.ingest(envelope)
        payload = dict(binding=test.source.binding)
        stop = dict(test.source.event,event_id='stop-after-commit',text='/stop')
        reply = test.source.session.material_authority('revoke',dict(payload=payload,
            credential=test.signer.issue(stop,'material_revoke',payload)))
        test.assertIs(reply['revoked'],True)
        return receipt


class NativeProcessingTests(NativeAssemblyFixture, unittest.TestCase):
    def operation(self,approval=None):
        from adapters.multimodal.production import MMJobStore, ProcessingHostContext
        (self.root/'mm').mkdir(mode=0o700)
        (self.root/'mm-control').mkdir(mode=0o700)
        self.mm = MMJobStore(self.root/'mm',control_root=self.root/'mm-control')
        self.mm.guard.initialize_live()
        self.source.context['job_store'] = self.mm
        ctx = ProcessingHostContext('owner','chat','secretary-school','native-host',
            self.source.binding['task'],'native-attempt')
        self.source.context.update(ctx.to_dict())
        return NativeProcessingOperation(self.source,context=ctx,approval=approval or self.approval)

    def approval(self,binding):
        # Synthetic native SIGNED INPUT. Actual Core processing issuer executes.
        event = dict(self.source.event,event_id='explicit-processing-approval',
            text='Explicit synthetic approval for this exact processing operation')
        payload = dict(binding=binding,allowed_actions=['dispatch','resume','release'],
            consent=dict(kind='explicit_processing_approval',event_id=event['event_id'],action=binding['operation']))
        return dict(payload=payload,credential=self.signer.issue(event,'processing_issue',payload))

    def test_current_operation_epoch_binding_and_repeatable_native_core_release(self):
        operation = self.operation()
        with operation.publication({}) as invocation:
            from adapters.multimodal.service import ProcessingAuthority
            binding = invocation.envelope['payload']['binding']
            self.assertEqual(binding['store_epoch'],operation.operation.store_epoch)
            self.assertEqual(binding['store_epoch'],self.mm.guard.status()['store_epoch'])
            self.assertEqual(binding['principal']['host'],'native-host')
            self.assertEqual(binding['attempt_id'],'native-attempt')
            # Processing port is actual B05 -> SchoolBroker -> real Core issuer.
            authority = ProcessingAuthority(invocation.port,invocation.envelope,binding)
            authority.check('dispatch'); authority.release(); authority.release(); authority.check('release')
            self.assertEqual(self.rows(),(0,0,0,0,0,0,0))
        with self.assertRaises(PermissionError):operation.require_current()

    def test_wrong_epoch_hash_host_attempt_and_read_purpose_denied(self):
        from adapters.multimodal.service import ProcessingAuthority
        import asyncio
        operation = self.operation()
        with operation.publication({}) as invocation:
            binding = invocation.envelope['payload']['binding']
            for change in ({'store_epoch':'wrong'},{'attempt_id':'wrong'},
                    {'arguments_sha256':'0'*64},{'principal':dict(binding['principal'],host='model-host')}):
                with self.subTest(change=change), self.assertRaises(PermissionError):
                    ProcessingAuthority(invocation.port,invocation.envelope,dict(binding,**change))
            packet = deepcopy(invocation.envelope)
            packet['credential'] = self.signer.issue(dict(self.source.event,event_id='read-only'),
                'material_read',packet['payload'])
            # The strict client accepts this typed authorization denial; it
            # must remain a permission failure at the processing consumer.
            reply = asyncio.run(self.broker.call('processing_begin',dict(envelope=packet,binding=binding),{}))
            self.assertEqual(reply,dict(status='needs_authorization',data=None,
                error='current_processing_authority_required'))
            with self.assertRaisesRegex(PermissionError, '^current_processing_authority_required$'):
                ProcessingAuthority(invocation.port,packet,binding)
            self.assertEqual(self.rows(),(0,0,0,0,0,0,0))

    def test_pdf_native_document_and_processing_issuer_reach_persistent_school_receipt(self):
        import io
        from pypdf import PdfReader
        paragraph = 'Synthetic native PDF paragraph with readable text. No official school decision.'
        raw = _pdf_bytes(paragraph)
        self.assertTrue(raw.startswith(b'%PDF-'))
        self.assertEqual(PdfReader(io.BytesIO(raw)).pages[0].extract_text().strip(),paragraph)
        self.source = self.make_source(raw,'application/pdf','synthetic.pdf')
        self.operation()
        result = self.call('document')
        self.assertEqual(result['status'],'partial',result)
        self.assertEqual(result['gaps'],['document_evidence_scope_unknown','school_scope_unknown'])
        self.assert_readback(result)
        self.assertTrue(self.source.invocation.finished)
        parsed = self.source.invocation.released.result
        self.assertEqual(parsed.data['parser'],'pypdf_text_layer')
        self.assertIn('Synthetic native PDF paragraph',parsed.data['items'][0]['excerpt'])
        self.assertEqual(dict(parsed.data['items'][0]['locator']),{'kind':'page','page':1})
        self.assertIsNone(self.source.processing.operation)

    def test_missing_host_context_and_current_host_change_refuse(self):
        from adapters.multimodal.production import ProcessingHostContext
        with self.assertRaises(ValueError):NativeProcessingOperation(self.source,context={},approval=self.approval)
        operation = self.operation()
        context = replace(operation.context,host_ref='model-host')
        with self.assertRaises(PermissionError):
            NativeProcessingOperation(self.source,context=context,approval=self.approval)
        with operation.publication({}):
            self.source.context['attempt_id'] = 'changed-current-attempt'
            with self.assertRaises(PermissionError):operation.require_current()
            self.source.context['attempt_id'] = operation.context.attempt_id
        self.assertEqual(self.rows(),(0,0,0,0,0,0,0))

    def test_native_read_does_not_enable_an_ambient_ocr_callback(self):
        import io
        from pypdf import PdfReader
        raw = _pdf_bytes()
        self.assertTrue(raw.startswith(b'%PDF-'))
        self.assertEqual(PdfReader(io.BytesIO(raw)).pages[0].extract_text(),'')
        self.source = self.make_source(raw,'application/pdf','scan.pdf')
        self.provider_calls = 0
        self.source.context.update(pdf_ocr_enabled=True,pdf_processing=self,client=self)
        result = self.call('document')
        self.assertEqual(result['status'],'unknown',result)
        self.assertIsNone(result['data'])
        self.assertEqual(self.provider_calls,0)
        self.assertEqual(self.rows(),(0,0,0,0,0,0,0))

    def extract(self,*args,**kwargs):
        self.provider_calls += 1
        raise AssertionError('read-to-processing promotion')


class InstalledNativeAssemblyTests(unittest.TestCase):
    def test_enabled_payload_actual_consumers_outside_checkout(self):
        import shutil
        from deploy.mimi_cli.payload import payload, DISTRIBUTION_FILES, STUDENT_FILES
        repo = Path(__file__).resolve().parents[3]
        with tempfile.TemporaryDirectory(prefix='installed-native-',dir=Path('/tmp').resolve()) as directory:
            root = Path(directory).resolve()
            files = payload(root,'school')
            for target,content in files.items():
                target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes(content)
            self.assertEqual(len(DISTRIBUTION_FILES),len(set(DISTRIBUTION_FILES)))
            self.assertTrue(set(STUDENT_FILES) <= set(DISTRIBUTION_FILES))
            harness = root/'native_checks.py'
            shutil.copyfile(Path(__file__),harness)
            script = '''
import importlib.util,sys,unittest
from pathlib import Path
app=Path(sys.argv[1]);sys.path[:0]=[str(app),str(app/'core')]
spec=importlib.util.spec_from_file_location('native_checks',sys.argv[2])
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
names=[
 'NativeAssemblyTests.test_actual_manual_issuer_b10_consumer_socket_ingest_persistent_readback',
 'NativeAssemblyTests.test_actual_document_parser_b10_consumer_socket_ingest_persistent_readback',
 'NativeAssemblyTests.test_unknown_after_actual_commit_reconciles_without_second_ingest',
 'NativeAssemblyTests.test_missing_native_context_refuses_and_no_reassembly_replay',
 'NativeProcessingTests.test_pdf_native_document_and_processing_issuer_reach_persistent_school_receipt']
suite=unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromName(n,module) for n in names)
result=unittest.TextTestRunner(verbosity=2).run(suite)
assert result.wasSuccessful()
for name,mod in list(sys.modules.items()):
 if name.startswith(('adapters.','assisthub_core.')) and getattr(mod,'__file__',None):
  assert Path(mod.__file__).resolve().is_relative_to(app),(name,mod.__file__)
for name in ('adapters.secretary_school.native_authority','adapters.share_intake.core_manual_consumer',
 'adapters.multimodal.documents','assisthub_core.manual_authority','assisthub_core.processing_authority'):
 print('INSTALLED_ORIGIN',name,sys.modules[name].__file__)
'''
            result = subprocess.run([sys.executable,'-I','-B','-c',script,str(root/'app'),str(harness)],
                cwd=root,env=dict(PATH='/usr/bin:/bin',PYTHONDONTWRITEBYTECODE='1'),
                capture_output=True,text=True,stdin=subprocess.DEVNULL,timeout=60)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertEqual(result.stdout.count('INSTALLED_ORIGIN'),5)
            print(result.stdout,end='')


if __name__ == '__main__':unittest.main()
