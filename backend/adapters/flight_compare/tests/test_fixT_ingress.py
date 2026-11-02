import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace, ModuleType
from unittest.mock import patch

class ReplyBoundary(unittest.TestCase):
    def test_only_bound_chat_and_sender_can_change_anchor(self):
        spec=importlib.util.spec_from_file_location('fixT_plugin',Path(__file__).resolve().parents[3]/'deploy/hermes/plugins/frugal_ingress/__init__.py')
        plugin=importlib.util.module_from_spec(spec);spec.loader.exec_module(plugin)
        scope=ModuleType('agent.secret_scope');scope.current_secret_scope=lambda:{'FRUGAL_OWNER_ID':'ou_owner','FRUGAL_CHAT_ID':'chat','FRUGAL_GATEWAY_USER_ID':'tenant'}
        with patch.dict(sys.modules,{'agent.secret_scope':scope}):
            for sender,chat,allowed in [('ou_owner','chat',True),('tenant','chat',True),('ou_owner','other',False),('tenant','other',False),('stranger','chat',False)]:
                with self.subTest(sender=sender,chat=chat):
                    source=SimpleNamespace(platform=SimpleNamespace(value='feishu'),profile='frugal',user_id=sender,chat_id=chat,message_id=None)
                    event=SimpleNamespace(source=source,internal=False,text='/card button {}',message_id='callback',reply_anchor_override=None)
                    plugin.pre_gateway_dispatch(event)
                    self.assertEqual(event.reply_anchor_override,'' if allowed else None)
                    self.assertEqual(source.message_id,'callback' if allowed else None)
