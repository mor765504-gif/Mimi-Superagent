import os
import tempfile
import unittest
import unittest.mock

from adapters.notify.factory import is_wecom
from adapters.lark_status.lark import LarkClient
from adapters.notify.outbox import WecomOutboxNotifier
from adapters.share_intake.__main__ import _channels


class ShareIntakeChannelTests(unittest.TestCase):
    def test_lark_channels_keep_distinct_apps_and_targets_through_factory(self):
        env = {
            'ASSISTHUB_NOTIFY_BACKEND': 'lark',
            'FEISHU_DOMAIN': 'lark',
            'FEISHU_APP_ID': 'secretary-app',
            'FEISHU_APP_SECRET': 'secretary-secret',
            'SHARE_INTAKE_LARK_CHAT_ID': 'secretary-chat',
            'SHARE_INTAKE_LINK_APP_ID': 'link-app',
            'SHARE_INTAKE_LINK_APP_SECRET': 'link-secret',
            'SHARE_INTAKE_LINK_CHAT_ID': 'link-chat',
        }
        with unittest.mock.patch.dict(os.environ, env, clear=True):
            channels = _channels()

        self.assertEqual(set(channels), {'secretary', 'link'})
        secretary, secretary_target = channels['secretary']
        link, link_target = channels['link']
        self.assertIsInstance(secretary, LarkClient)
        self.assertIsInstance(link, LarkClient)
        self.assertEqual((secretary._app_id, secretary_target), ('secretary-app', 'secretary-chat'))
        self.assertEqual((link._app_id, link_target), ('link-app', 'link-chat'))

    def test_wecom_channel_uses_shared_factory_notifier(self):
        with tempfile.TemporaryDirectory() as td, unittest.mock.patch.dict(os.environ, {
            'ASSISTHUB_NOTIFY_BACKEND': 'wecom',
            'ASSISTHUB_WECOM_OUTBOX': td,
            'FEISHU_APP_ID': '',
            'FEISHU_APP_SECRET': '',
        }, clear=True):
            channels = _channels()

        self.assertEqual(set(channels), {'secretary', 'link'})
        for sender, target in channels.values():
            self.assertIsInstance(sender, WecomOutboxNotifier)
            self.assertTrue(is_wecom(sender))
            self.assertEqual(target, 'owner')

