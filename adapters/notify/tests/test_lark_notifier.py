import unittest
from unittest.mock import Mock

from adapters.notify import Notifier
from adapters.notify.lark import LarkNotifier


class LarkNotifierTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client._call.return_value = {'data': {'message_id': 'markdown-id'}}
        self.client.send_card.return_value = 'card-id'
        self.sender = Mock(return_value={'message_id': 'file-id'})
        self.notifier = LarkNotifier(self.client, chat_id='owner-chat', file_sender=self.sender)

    def test_lark_notifier_implements_shared_protocol(self):
        self.assertIsInstance(self.notifier, Notifier)

    def test_after_and_sensitive_are_accepted_without_changing_lark_payloads(self):
        self.assertEqual(self.notifier.send_markdown(
            'first', after='prior-id', sensitive=True), 'markdown-id')
        self.assertEqual(self.notifier.send_card(
            {'card_type': 'text_notice'}, after='markdown-id', sensitive=True), 'card-id')
        self.assertEqual(self.notifier.send_file(
            '/tmp/report.pdf', 'report.pdf', after='card-id', sensitive=True), 'file-id')

        payload = self.client._call.call_args.args[2]
        self.assertEqual(payload['content'], '{"text": "first"}')
        self.client.send_card.assert_called_once_with(
            'owner-chat', {'card_type': 'text_notice'}, unittest.mock.ANY)
        self.sender.assert_called_once_with('/tmp/report.pdf', 'owner-chat', None)

    def test_image_accepts_shared_keywords_before_reporting_transport_unavailable(self):
        with self.assertRaisesRegex(ValueError, 'lark_image_transport_unconfigured'):
            self.notifier.send_image('/tmp/image.png', after='prior-id', sensitive=True)

