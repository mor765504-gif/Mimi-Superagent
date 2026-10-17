import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock


class FactoryTests(unittest.TestCase):
    def test_default_lark_preserves_card_and_patch(self):
        from adapters.notify.factory import get_notifier
        client=Mock(); client.send_card.return_value='m'
        n=get_notifier(environ={},client=client,chat_id='oc_test')
        self.assertEqual(n.send_card({'elements':[]},dedupe_key='d'),'m')
        client.send_card.assert_called_once_with('oc_test',{'elements':[]},'d')
        n.update_card('m',{'elements':[1]})
        client.update_card.assert_called_once_with('m',{'elements':[1]})

    def test_wecom_ignores_lark_and_writes_envelope(self):
        from adapters.notify.factory import get_notifier
        with tempfile.TemporaryDirectory() as td:
            n=get_notifier(environ={'ASSISTHUB_NOTIFY_BACKEND':' WeCom ','ASSISTHUB_WECOM_OUTBOX':td},source='test')
            mid=n.send_markdown('hi',dedupe_key='same')
            body=json.loads((Path(td)/'new'/f'{mid}.json').read_text())
            self.assertEqual((body['source'],body['kind'],body['to'],body['dedupe_key']),('test','markdown','owner','same'))

    def test_unknown_backend_fails_closed(self):
        from adapters.notify.factory import get_notifier
        with self.assertRaisesRegex(ValueError, r'unknown_notify_backend.*wecom\|lark'):
            get_notifier(environ={'ASSISTHUB_NOTIFY_BACKEND':'other'})

    def test_receipt_pending_sent_failed_and_path_validation(self):
        from adapters.notify.receipts import read_receipt
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); (root/'sent').mkdir();(root/'failed').mkdir()
            mid='12345678-1234-1234-1234-123456789abc'
            self.assertIsNone(read_receipt(mid,root))
            for directory,status in [('sent','sent'),('failed','delivery_unknown')]:
                p=root/directory/f'{mid}.receipt.json';p.write_text(json.dumps({'v':1,'id':mid,'status':status}))
                self.assertEqual(read_receipt(mid,root)['status'],status);p.unlink()
            with self.assertRaises(ValueError):read_receipt('../escape',root)

    def test_lark_file_callback_preserves_existing_reference_and_destination(self):
        from adapters.notify.factory import get_notifier
        sender=Mock(return_value={'status':'sent','message_id':'m'})
        n=get_notifier(environ={},file_sender=sender,chat_id='oc_owner')
        self.assertEqual(n.send_file('existing-upload',dedupe_key='delivery'),'m')
        sender.assert_called_once_with('existing-upload','oc_owner','delivery')

    def test_receipt_wrong_id_or_duplicate_terminal_is_rejected(self):
        from adapters.notify.receipts import read_receipt
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/'sent').mkdir();(root/'failed').mkdir()
            mid='12345678-1234-1234-1234-123456789abc'
            p=root/'sent'/f'{mid}.receipt.json';p.write_text(json.dumps({'v':1,'id':'wrong','status':'sent'}))
            with self.assertRaises(ValueError):read_receipt(mid,root)
            p.write_text(json.dumps({'v':1,'id':mid,'status':'sent'}))
            (root/'failed'/p.name).write_text(json.dumps({'v':1,'id':mid,'status':'delivery_unknown'}))
            with self.assertRaises(ValueError):read_receipt(mid,root)
