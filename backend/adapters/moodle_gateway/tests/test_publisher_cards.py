"""Original file publishing via existing upload and verified send receipts."""
import hashlib
import unittest
from unittest.mock import patch
from adapters.moodle_gateway.ports import DocumentPublisher
from adapters.p34_host.documents import LarkDocuments
from adapters.moodle_gateway.limits import ORIGINAL_PART_MAX_BYTES


class PublisherCardsTests(unittest.TestCase):
    def setUp(self):
        self.binding={'owner_ref':'synthetic','chat_ref':'synthetic-private'};self.calls=[]
        outer=self
        class Documents:
            chat='synthetic-private'
            def upload_file(self,content,mime,name,did):
                outer.calls.append(('upload',mime,name,did));return 'synthetic-key'
            def send_document(self,key,chat,did):
                outer.calls.append(('send',chat,did))
                return dict(status='sent',message_id='synthetic-message',evidence=dict(
                    chat_id=chat,delivery_id=did,message_id='synthetic-message',
                    readback='message_chat_file_matched',match='file_key'))
        self.docs=Documents()
        self.publisher=DocumentPublisher(self.docs,lambda ref:dict(media_type='application/zip',content=b'PK synthetic',original_name='synthetic.zip'),self.binding)

    def test_zip_uses_generic_file_and_only_bound_recipient(self):
        receipt=self.publisher.publish('package:synthetic',self.binding)
        self.assertEqual(receipt['status'],'delivered');self.assertEqual(self.calls[0][1:3],('application/zip','synthetic.zip'))
        self.assertEqual(self.calls[1][1],'synthetic-private')
        with self.assertRaises(ValueError):self.publisher.publish('package:synthetic',dict(self.binding,chat_ref='other'))
        self.assertEqual(len(self.calls),2)

    def test_upload_and_send_failure_or_unconfirmed_receipt_is_unknown(self):
        for method in ('upload_file','send_document'):
            with patch.object(self.docs,method,side_effect=TimeoutError('synthetic')):
                self.assertEqual(self.publisher.publish('package:synthetic',self.binding)['status'],'unknown')
        with patch.object(self.docs,'send_document',return_value={'status':'sent','message_id':'synthetic'}):
            self.assertEqual(self.publisher.publish('package:synthetic',self.binding)['status'],'unknown')

    def test_file_limits_names_and_rebinding_before_send(self):
        for package in (dict(media_type='application/zip',content=b'x'*(ORIGINAL_PART_MAX_BYTES+1),original_name='x.zip'),
                        dict(media_type='application/zip',content=b'x',original_name='bad"\r\n.zip')):
            self.publisher.package_reader=lambda ref:package
            with self.assertRaises(ValueError):self.publisher.publish('package:synthetic',self.binding)
        self.assertEqual(self.calls,[])
        self.docs.chat='other'
        with self.assertRaises(ValueError):self.publisher.publish('package:synthetic',self.binding)

    def test_generic_uploader_reuses_transport_journal_and_readback(self):
        from adapters.moodle_gateway.ports import MoodleLarkFiles
        self.assertTrue(issubclass(MoodleLarkFiles,LarkDocuments))
        # No constructor/credential access. Synthetic journal fakes exercise upload.
        obj=object.__new__(MoodleLarkFiles);obj.chat='synthetic-private';obj._check=lambda:None
        obj._path=lambda did:__import__('pathlib').Path('/synthetic/missing')
        obj.root='/synthetic';requests=[];states=[]
        obj._request=lambda method,path,**kwargs:requests.append((method,path,kwargs)) or {'file_key':'key'}
        from contextlib import nullcontext
        with patch('adapters.p34_host.private.locked',return_value=nullcontext()),patch('adapters.p34_host.private.write_json',side_effect=lambda path,state:states.append(state)):
            self.assertEqual(obj.upload_file(b'PK synthetic','application/zip','synthetic.zip','delivery:synthetic'),'key')
        self.assertEqual(requests[0][1],'/im/v1/files')
        self.assertEqual(states[0]['status'],'uploaded');self.assertEqual(states[0]['chat'],obj.chat)
        self.assertEqual(states[0]['sha'],hashlib.sha256(b'PK synthetic').hexdigest())
