import json
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

from adapters.p34_host.documents import LarkDocuments


class DocumentReviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.env = self.root / 'docs.env'
        self.env.write_text('P34_LARK_APP_ID=synthetic\nP34_LARK_APP_SECRET=synthetic\n')
        self.env.chmod(0o600)
        for item in (patch.object(socket.socket, 'connect', side_effect=AssertionError('TCP forbidden')),
                     patch.object(socket, 'getaddrinfo', side_effect=AssertionError('DNS forbidden'))):
            item.start(); self.addCleanup(item.stop)

    def test_mismatched_readback_never_confirms_or_resends(self):
        for field, replacement in (('message_id','wrong'), ('chat_id','wrong'), ('file_key','wrong')):
            with self.subTest(field=field):
                calls=[]
                class Transport:
                    def request(peer, method, path, **kwargs):
                        calls.append((method,path,kwargs))
                        if 'auth/' in path:
                            return {'code':0,'tenant_access_token':'synthetic'}
                        if path.endswith('/files'):
                            return {'code':0,'data':{'file_key':'file'}}
                        if method=='POST':
                            return {'code':0,'data':{'message_id':'message'}}
                        item={'message_id':'message','chat_id':'chat','msg_type':'file',
                              'body':{'content':json.dumps({'file_key':'file'})}}
                        if field=='file_key': item['body']['content']=json.dumps({'file_key':replacement})
                        else: item[field]=replacement
                        return {'code':0,'data':{'items':[item]}}
                docs=LarkDocuments(chat='chat',credential_file=self.env,
                    state_dir=self.root/field,transport=Transport())
                key=docs.upload_document(b'fixture','application/pdf','delivery')
                self.assertEqual('unknown', docs.send_document(key,'chat','delivery')['status'])
                self.assertEqual('unknown', docs.readback('delivery','chat')['status'])
                self.assertEqual('unknown', docs.send_document(key,'chat','delivery')['status'])
                sends=[c for c in calls if c[0]=='POST' and c[1].startswith('/im/v1/messages')]
                self.assertEqual(1,len(sends))
                # Match the bounded deterministic UUID format used by lark_status.
                self.assertLessEqual(len(sends[0][2]['json_body']['uuid']),32)

    def test_cancellation_during_token_retrieval_prevents_upload(self):
        cancelled=[False]; calls=[]
        class Transport:
            def request(peer,method,path,**kwargs):
                calls.append(path); cancelled[0]=True
                return {'code':0,'tenant_access_token':'synthetic'}
        docs=LarkDocuments(chat='chat',credential_file=self.env,state_dir=self.root/'cancelled',
            transport=Transport(),cancelled=lambda:cancelled[0])
        with self.assertRaises(ValueError):
            docs.upload_document(b'fixture','application/pdf','delivery')
        self.assertEqual(['/auth/v3/tenant_access_token/internal'],calls)
