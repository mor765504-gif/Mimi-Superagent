import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from adapters.moodle_gateway.ports import DocumentPublisher,MoodleLarkFiles


class MoodleNotifyTests(unittest.TestCase):
    def test_wecom_large_single_file_zip_volumes_reconstruct_and_labels(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();env={'ASSISTHUB_NOTIFY_BACKEND':'wecom','ASSISTHUB_WECOM_OUTBOX':str(root/'spool')}
            docs=MoodleLarkFiles.from_environment(chat='user',state_dir=root/'state',environ=env)
            content=b'a'*(20_000_000+1)
            publisher=DocumentPublisher(docs,lambda ref:dict(content=content,media_type='application/octet-stream',original_name='big.bin'),{'chat_ref':'user'})
            result=publisher.publish('package:big',{'chat_ref':'user'});self.assertEqual(result['status'],'unknown')
            messages=[json.loads(p.read_text()) for p in (root/'spool/new').glob('*.json')]
            files=[m for m in messages if m['kind']=='file'];self.assertGreaterEqual(len(files),2)
            data=[]
            for m in sorted(files,key=lambda m:m['body']['filename']):
                path=Path(m['body']['path']);self.assertLessEqual(path.stat().st_size,20_000_000)
                with zipfile.ZipFile(path) as z:data.append(z.read(next(n for n in z.namelist() if n!='manifest.json')))
            self.assertEqual(b''.join(data),content)
            self.assertTrue(any('第 1/2 卷' in m['body'].get('content','') for m in messages))

    def test_lark_thirty_mb_limit_remains(self):
        from adapters.moodle_gateway.limits import ORIGINAL_PART_MAX_BYTES
        self.assertEqual(ORIGINAL_PART_MAX_BYTES,29_000_000)
        MoodleLarkFiles.validate_file(b'a'*(20_000_000+1),'application/octet-stream','big.bin')

    def test_wecom_packager_does_not_drop_single_file_over_lark_limit(self):
        import hashlib
        import random
        from adapters.moodle_gateway.packager import OriginalPackager
        from adapters.moodle_gateway.runtime import read_original_package
        from adapters.moodle_gateway.tests.fakes import bundle,evidence
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();root.chmod(0o700)
            data=random.Random(8).randbytes(29_000_001);sha=hashlib.sha256(data).hexdigest()
            b=bundle();ev=evidence(sha,'blob:'+sha);ev.update(original_name='big.bin',mime='application/octet-stream');b['evidence_refs']=[ev]
            p=OriginalPackager(lambda m:data,wecom=True).build(b,root)
            self.assertEqual(p['external_handoff'],[]);self.assertGreater(len(p['parts']),1)
            chunks=[]
            for part in p['parts']:
                self.assertLessEqual(part['bytes'],20_000_000)
                pkg=read_original_package(root,part['package_ref'])
                self.assertEqual(pkg['part']['total'],len(p['parts']))
                with zipfile.ZipFile(io.BytesIO(pkg['content'])) as z:
                    chunks.append(z.read(next(n for n in z.namelist() if n!='manifest.json')))
            with zipfile.ZipFile(io.BytesIO(b''.join(chunks))) as z:
                self.assertEqual(z.read('originals/1-big.bin'),data)

    def test_runtime_wecom_requires_no_lark_credentials_and_labels_package_parts(self):
        from adapters.moodle_gateway.tests.test_runtime_publisher import RuntimePublisher
        case=RuntimePublisher();case.setUp();self.addCleanup(case.doCleanups)
        env={k:v for k,v in case.env.items() if not k.startswith('FEISHU')}
        env.update(ASSISTHUB_NOTIFY_BACKEND='wecom',ASSISTHUB_WECOM_OUTBOX=str(case.root/'spool'))
        service=case.build(env);self.assertTrue(service.packager.wecom)
        publisher=service.publisher
        publisher.package_reader=lambda ref:dict(content=b'PK payload',media_type='application/zip',original_name='moodle-originals-part-1-of-2.zip',part={'number':1,'total':2})
        self.assertEqual(publisher.publish('package:part',publisher.binding)['status'],'unknown')
        messages=[json.loads(p.read_text()) for p in (case.root/'spool/new').glob('*.json')]
        self.assertEqual(len(messages),2)
        self.assertTrue(any('第 1/2 卷' in m['body'].get('content','') for m in messages))

    def test_wecom_volume_limit_is_decimal_twenty_mb(self):
        from adapters.moodle_gateway.volumes import LIMIT,zip_volumes
        self.assertEqual(LIMIT,20_000_000)
        self.assertEqual(len(zip_volumes(b'a'*20_000_000,'file.bin')),1)
        self.assertGreater(len(zip_volumes(b'a'*20_000_001,'file.bin')),1)

    def test_later_read_reconciles_queued_export_after_restart_without_resend(self):
        from adapters.moodle_gateway.service import MoodleGatewayService
        from adapters.moodle_gateway.tests.fakes import FakeCore,FakeNode,FakePackager,host_context,clock
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();env={'ASSISTHUB_NOTIFY_BACKEND':'wecom','ASSISTHUB_WECOM_OUTBOX':str(root/'outbox')}
            core=FakeCore(root);self.addCleanup(core.store.close)
            host=host_context(root);host['delivery_binding']={'chat_ref':'synthetic-chat'}
            def publisher():
                docs=MoodleLarkFiles.from_environment(chat='synthetic-chat',state_dir=root/'state',environ=env)
                return DocumentPublisher(docs,lambda ref:dict(content=b'synthetic original package',media_type='application/zip',original_name='originals.zip'),host['delivery_binding'])
            service=MoodleGatewayService(FakeNode(),core,host_ctx=host,publisher=publisher(),packager=FakePackager(),clock=clock)
            first=service.export_moodle_materials('bundle:synthetic')
            self.assertEqual(first['data']['delivery']['status'],'unknown')
            service.publisher=publisher()  # durable journal, fresh process-equivalent port
            before=service.search_moodle('course',freshness='current')
            self.assertEqual(before['data']['delivery_updates'][0]['status'],'unknown')
            self.assertEqual(before['data']['delivery_updates'][0]['detail'],'receipt_pending')
            body=json.loads(next((root/'outbox/new').glob('*.json')).read_text())
            (root/'outbox/sent'/f"{body['id']}.receipt.json").write_text(json.dumps(dict(v=1,id=body['id'],status='sent',chat_id='synthetic-chat',to=body['to'],source=body['source'],dedupe_key=body['dedupe_key'])))
            after=service.search_moodle('course',freshness='current')
            self.assertEqual(after['data']['delivery_updates'][0]['status'],'delivered')
            self.assertEqual(service.export_moodle_materials('bundle:synthetic')['data']['delivery']['status'],'delivered')
            self.assertEqual(len(list((root/'outbox/new').glob('*.json'))),1)

    def test_delayed_missing_receipt_visible_only_after_24h_and_failure_is_terminal(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();env={'ASSISTHUB_NOTIFY_BACKEND':'wecom','ASSISTHUB_WECOM_OUTBOX':str(root/'spool')}
            docs=MoodleLarkFiles.from_environment(chat='user',state_dir=root/'state',environ=env)
            publisher=DocumentPublisher(docs,lambda ref:dict(content=b'data',media_type='application/zip',original_name='originals.zip'),{'chat_ref':'user'})
            with patch('time.time',return_value=1000):
                publisher.publish('package:x',publisher.binding)
            with patch('time.time',return_value=1000+86400):
                self.assertEqual(publisher.reconcile()[0]['detail'],'receipt_pending')
            with patch('time.time',return_value=1000+86401):
                self.assertEqual(publisher.reconcile()[0]['detail'],'receipt_missing_24h')
            body=json.loads(next((root/'spool/new').glob('*.json')).read_text())
            path=root/'spool/failed'/f"{body['id']}.receipt.json"
            value=dict(v=1,id=body['id'],status='failed',to=body['to'],source=body['source'],dedupe_key=body['dedupe_key'])
            path.write_text(json.dumps(dict(value,to='chat:wrong')))
            self.assertEqual(publisher.reconcile()[0]['status'],'unknown')
            path.write_text(json.dumps(value))
            self.assertEqual(publisher.reconcile()[0]['status'],'failed')
            self.assertEqual(publisher.publish('package:x',publisher.binding)['status'],'failed')
            self.assertEqual(len(list((root/'spool/new').glob('*.json'))),1)

    def test_terminal_export_receipt_survives_receipt_cleanup(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();env={'ASSISTHUB_NOTIFY_BACKEND':'wecom','ASSISTHUB_WECOM_OUTBOX':str(root/'spool')}
            docs=MoodleLarkFiles.from_environment(chat='user',state_dir=root/'state',environ=env)
            publisher=DocumentPublisher(docs,lambda ref:dict(content=b'data',media_type='application/zip',original_name='originals.zip'),{'chat_ref':'user'})
            publisher.publish('package:x',publisher.binding)
            body=json.loads(next((root/'spool/new').glob('*.json')).read_text())
            receipt=root/'spool/sent'/f"{body['id']}.receipt.json"
            receipt.write_text(json.dumps(dict(v=1,id=body['id'],status='sent',chat_id='user',to=body['to'],source=body['source'],dedupe_key=body['dedupe_key'])))
            self.assertEqual(publisher.reconcile()[0]['status'],'delivered')
            receipt.unlink()
            self.assertEqual(publisher.reconcile()[0]['status'],'delivered')
