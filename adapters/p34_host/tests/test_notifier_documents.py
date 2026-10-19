import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from adapters.p34_host.documents import LarkDocuments


class NotifierDocumentTests(unittest.TestCase):
    def setUp(self):
        owner=patch.dict('os.environ',{'ASSISTHUB_WECOM_OWNER_USERID':'u'})
        owner.start()
        self.addCleanup(owner.stop)

    def test_wecom_file_is_queued_and_receipt_read_not_lark_resources(self):
        from adapters.notify.factory import get_documents
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();env={'ASSISTHUB_NOTIFY_BACKEND':'wecom','ASSISTHUB_WECOM_OUTBOX':str(root/'spool')}
            docs=get_documents(chat='userid',state_dir=root/'state',environ=env,credential_file='/must-not-read')
            key=docs.upload_document(b'pdf','application/pdf','d')
            receipt=docs.send_document(key,'userid','d')
            self.assertEqual(receipt['status'],'unknown')
            p=next((root/'spool/new').glob('*.json'));body=json.loads(p.read_text())
            self.assertEqual((body['kind'],body['to']),('file','chat:userid'))
            self.assertEqual(Path(body['body']['path']).read_bytes(),b'pdf')
            docs.send_document(key,'userid','d');self.assertEqual(len(list((root/'spool/new').glob('*.json'))),1)
            from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
            # consumer.py:407-408 resolves chat:userid to userid; :140-146
            # supplies the complete real receipt format, including at/attempts.
            sent=OutboxConsumer(root/'spool')._receipt(p,body,'sent',attempts=1,chat='userid')
            (root/'spool/sent'/f"{body['id']}.receipt.json").write_text(json.dumps(sent))
            self.assertEqual(docs.readback('d','userid')['status'],'sent')

    def test_wecom_cached_inbound_media_only_within_host_binding(self):
        from adapters.notify.factory import get_documents
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();cached=root/'file.pdf';cached.write_bytes(b'cached')
            docs=get_documents(chat='u',state_dir=root/'state',environ={'ASSISTHUB_NOTIFY_BACKEND':'wecom','ASSISTHUB_WECOM_OUTBOX':str(root/'spool')},media_paths=[str(cached)])
            self.assertEqual(docs.download_resource(str(cached)),b'cached')
            with self.assertRaises(ValueError):docs.download_resource('/etc/passwd')
            with self.assertRaises(ValueError):docs.download_resource('https://example.test/file')

    def test_lark_factory_preserves_existing_port(self):
        from adapters.notify.factory import get_documents
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();creds=root/'dedicated.env';creds.write_text('P34_LARK_APP_ID=x\nP34_LARK_APP_SECRET=y\n');creds.chmod(0o600)
            port=get_documents(chat='chat',state_dir=root/'state',credential_file=creds,environ={})
            self.assertIsInstance(port,LarkDocuments)

    def test_unknown_enqueue_and_restart_does_not_replay(self):
        from adapters.notify.factory import get_documents
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();env={'ASSISTHUB_NOTIFY_BACKEND':'wecom','ASSISTHUB_WECOM_OUTBOX':str(root/'spool')}
            docs=get_documents(chat='u',state_dir=root/'state',environ=env)
            key=docs.upload_document(b'file','application/pdf','d')
            with patch.object(docs.notifier,'send_file',side_effect=OSError('ambiguous publish')):
                with self.assertRaises(OSError):docs.send_document(key,'u','d')
            docs=get_documents(chat='u',state_dir=root/'state',environ=env)
            self.assertEqual(docs.send_document(key,'u','d')['status'],'unknown')
            self.assertEqual(list((root/'spool/new').glob('*.json')),[])
            with self.assertRaises(ValueError):docs.send_document(key,'another','d')

    def test_cached_symlink_and_unbound_path_refused(self):
        from adapters.notify.factory import get_documents
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();local=root/'cached';local.write_bytes(b'bytes');link=root/'link';link.symlink_to(local)
            docs=get_documents(chat='u',state_dir=root/'state',environ={'ASSISTHUB_NOTIFY_BACKEND':'wecom','ASSISTHUB_WECOM_OUTBOX':str(root/'spool')},media_paths=[str(link)])
            with self.assertRaises(ValueError):docs.download_resource(str(link))
            with self.assertRaises(ValueError):docs.download_resource(str(local))

    def test_wecom_host_event_keeps_exact_owner_and_chat_binding(self):
        from adapters.p34_host.ingress import IngressBridge
        with tempfile.TemporaryDirectory() as td:
            b=IngressBridge(None,identity=dict(owner='u',chat='chat',profile='default',scope='default',platform='wecom'),key=b'x'*32,state_dir=Path(td).resolve()/'ingress')
            who=dict(platform='wecom',chat_type='dm',profile='default',sender_id='u',chat_id='chat',message_id='m')
            self.assertTrue(b.event(who))
            for changed in (dict(who,sender_id='other'),dict(who,chat_id='other'),dict(who,platform='other')):
                with self.assertRaises(ValueError):b.event(changed)

    def test_backend_journals_do_not_reuse_lark_file_keys_on_cutover(self):
        from adapters.notify.factory import get_documents
        from adapters.p34_host.private import write_json
        import hashlib
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();credential=root/'lark.env';credential.write_text('P34_LARK_APP_ID=x\nP34_LARK_APP_SECRET=y\n');credential.chmod(0o600)
            legacy=get_documents(chat='chat',state_dir=root/'state',credential_file=credential,environ={})
            state=dict(chat='chat',sha=hashlib.sha256(b'file').hexdigest(),file_key='lark-upload',status='uploaded',message_id=None)
            write_json(legacy._path('same-delivery'),state);before=legacy._path('same-delivery').read_bytes()
            docs=get_documents(chat='chat',state_dir=root/'state',environ={'ASSISTHUB_NOTIFY_BACKEND':'wecom','ASSISTHUB_WECOM_OUTBOX':str(root/'spool')})
            key=docs.upload_document(b'file','application/pdf','same-delivery')
            self.assertNotEqual(key,'lark-upload');self.assertNotEqual(docs.root,legacy.root)
            self.assertEqual(legacy._path('same-delivery').read_bytes(),before)

    def test_wecom_upload_decimal_twenty_mb_boundary(self):
        from adapters.notify.factory import get_documents
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve()
            docs=get_documents(chat='u',state_dir=root/'state',environ={'ASSISTHUB_NOTIFY_BACKEND':'wecom','ASSISTHUB_WECOM_OUTBOX':str(root/'spool')})
            self.assertTrue(docs.upload_file(b'a'*20_000_000,'application/octet-stream','f.bin','ok'))
            with self.assertRaisesRegex(ValueError,'file_limit_or_name'):
                docs.upload_file(b'a'*20_000_001,'application/octet-stream','f.bin','large')

    def test_platform_binding_separates_events_and_capsules_with_legacy_lark_identity(self):
        from adapters.p34_host.ingress import IngressBridge,digest
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();identity=dict(owner='u',chat='chat',profile='default',scope='default')
            lark=IngressBridge(None,identity=identity,key=b'x'*32,state_dir=root/'lark',scope_verifier=lambda scope:{k:identity[k] for k in ('owner','chat','profile')})
            who=dict(platform='lark',chat_type='dm',profile='default',sender_id='u',chat_id='chat',message_id='same')
            with self.assertRaisesRegex(ValueError,'trusted_gateway_identity_required'):
                lark.event(dict(who,platform='wecom'))
            wecom=IngressBridge(None,identity=dict(identity,platform='wecom'),key=b'x'*32,state_dir=root/'wecom',scope_verifier=lambda scope:{k:identity[k] for k in ('owner','chat','profile')})
            self.assertEqual(lark.event(who),digest([identity,'same']))
            event=wecom.event(dict(who,platform='wecom'))
            self.assertNotEqual(event,lark.event(who))
            with self.assertRaises(ValueError):wecom.event(who)
            from assisthub_core.store import Store
            from assisthub_core.service_host import CoreServiceHost
            store=Store(root/'core.db',root/'blobs');self.addCleanup(store.close)
            services=CoreServiceHost(store,scopes={'default':{k:identity[k] for k in ('owner','chat','profile')}},p34_key=b'x'*32)
            class Core:
                def call(self,op,args):
                    assert op=='p34'
                    return services.p34.call(args)
                def ingest(self,envelope):return store.ingest(envelope)
            wecom.core=Core();wecom.turn_port.core=wecom.core
            self.assertEqual(wecom.register_turn(dict(who,platform='wecom'),'input'),event)
            capsule=wecom.issue(dict(who,platform='wecom'),'find_ebooks',{})
            self.assertEqual(wecom.verify(capsule,'find_ebooks',{}).platform,'wecom')
            with self.assertRaises(ValueError):lark.verify(capsule,'find_ebooks',{})
