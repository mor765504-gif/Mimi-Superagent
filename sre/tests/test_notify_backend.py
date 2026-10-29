import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'agent'))
import daemon


class DaemonNotifierTests(unittest.TestCase):
    def test_approval_owner_null_dedupe_without_feishu_environment(self):
        from adapters.notify.factory import get_notifier
        with tempfile.TemporaryDirectory() as td:
            n=get_notifier(environ={'ASSISTHUB_NOTIFY_BACKEND':'wecom','ASSISTHUB_WECOM_OUTBOX':td},source='sre-agent')
            # No FEISHU_* environment is needed for WeCom; the real guard
            # still reads profile .env secret values to redact approvals.
            ops=daemon.Ops(notifier=n)
            result=ops.op_request_action({'action':'restart_service','unit':'caddy.service'})
            body=json.loads(next((Path(td)/'new').glob('*.json')).read_text())
            self.assertEqual(body['to'],'owner');self.assertIsNone(body['dedupe_key'])
            self.assertIn('审批码',body['body']['content']);self.assertTrue(body['sensitive'])
            self.assertNotIn('code',result)

    def test_lark_approval_uses_old_text_wire(self):
        from adapters.notify.factory import get_notifier
        client=Mock();client._call.return_value={'data':{'message_id':'m'}}
        ops=daemon.Ops(notifier=get_notifier(environ={},client=client,chat_id='oc_owner'))
        ops.op_request_action({'action':'restart_service','unit':'caddy.service'})
        args=client._call.call_args.args
        self.assertEqual(args[2]['msg_type'],'text');self.assertEqual(args[2]['receive_id'],'oc_owner')

    def test_alert_both_backends(self):
        from adapters.notify.factory import get_notifier
        card={'elements':[{'tag':'markdown','content':'Service recovered'}]}
        with tempfile.TemporaryDirectory() as td:
            notify=get_notifier(environ={'ASSISTHUB_NOTIFY_BACKEND':'wecom','ASSISTHUB_WECOM_OUTBOX':td},source='sre-agent')
            daemon.notify_alert(notify,card)
            envelope=json.loads(next((Path(td)/'new').glob('*.json')).read_text())
            self.assertEqual(envelope['body']['content'],'Service recovered');self.assertEqual(envelope['to'],'owner')
        client=Mock();notify=get_notifier(environ={},client=client,chat_id='oc_owner')
        daemon.notify_alert(notify,card)
        self.assertEqual(client.send_card.call_args.args[:2],('oc_owner',card))

    def test_approval_enqueue_failure_leaves_no_pending_action(self):
        n=Mock();n.send_markdown.side_effect=OSError('no spool access')
        ops=daemon.Ops(notifier=n)
        with self.assertRaises(ValueError):ops.op_request_action({'action':'restart_service','unit':'caddy.service'})
        self.assertEqual(ops.pending,{})

    def test_alert_transport_failure_does_not_kill_daemon_loop(self):
        from adapters.notify.factory import get_notifier
        from adapters.lark_status.lark import LarkUnknown
        client=Mock();client.send_card.side_effect=LarkUnknown('ambiguous response')
        n=get_notifier(environ={},client=client,chat_id='oc_owner')
        self.assertFalse(daemon.notify_alert(n,{'elements':[]}))

    def test_missing_lark_credentials_still_serves_l0_and_fails_closed_for_writes(self):
        from unittest.mock import patch
        from sre.tests.test_agent import make
        template,runner,_,_=make()
        captured=[]
        def serve(ops):
            ops.run=runner;ops.guard=template.guard
            captured.append(ops)
            self.assertIsNone(ops.notifier)
            self.assertTrue(ops.handle({'op':'logs','args':{'unit':'ssh.service'}})['ok'])
            before=list(runner.calls)
            result=ops.handle({'op':'request_action','args':{'action':'restart_service','unit':'caddy.service'}})
            self.assertFalse(result['ok']);self.assertIn('approval channel unavailable',result['error'])
            self.assertEqual(ops.pending,{});self.assertEqual(runner.calls,before)
        with patch.dict('os.environ',{'ASSISTHUB_NOTIFY_BACKEND':'lark'},clear=True), patch.object(daemon,'serve',side_effect=serve), patch.object(daemon.threading,'Thread'):
            daemon.main()
        self.assertEqual(len(captured),1)


class SensitiveApprovalArchiveTests(unittest.IsolatedAsyncioTestCase):
    def core_db(self, root):
        from assisthub_core.store import Store
        from assisthub_core.notification_delivery import NotificationFence
        store = Store(root/'core.db', root/'blobs')
        with NotificationFence(store.db_path+'.notification-fence').hold():
            pass
        store.close()
        return root/'core.db'

    def fixture_ops(self, notifier):
        # Exercise the real scrubber without loading server credential files.
        guard = daemon.collect.redact.SecretGuard()
        guard.add_raw('FIXTURE-ONLY-SECRET-123456789')
        return daemon.Ops(notifier=notifier, guard=lambda: guard)

    async def test_missing_approval_ack_never_creates_sent_archive_or_resends(self):
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        from adapters.notify.factory import get_notifier
        from unittest.mock import patch

        class Adapter:
            is_connected = True
            _ws = type('Socket', (), {'closed': False})()
            calls = 0
            async def _send_proactive_markdown(self, chat, content):
                self.calls += 1
                return {'errcode': 0}  # Missing remote request id is UNKNOWN.

        with tempfile.TemporaryDirectory() as td, patch.dict('os.environ', {
                'ASSISTHUB_WECOM_OWNER_USERID': 'owner-id'}, clear=True):
            core_db = self.core_db(Path(td))
            notifier = get_notifier(environ={
                'ASSISTHUB_NOTIFY_BACKEND': 'wecom', 'ASSISTHUB_WECOM_OUTBOX': td,
            }, source='sre-agent')
            self.fixture_ops(notifier).op_request_action(
                {'action': 'restart_service', 'unit': 'caddy.service'})
            queued = next((Path(td) / 'new').glob('*.json'))
            adapter = Adapter()
            await OutboxConsumer(td, lambda: adapter, notification_db_path=core_db).process_once()
            receipt = json.loads((Path(td) / 'failed' / (queued.stem + '.receipt.json')).read_text())
            self.assertEqual(receipt['status'], 'delivery_unknown')
            self.assertNotIn('remote_receipt_id', receipt)
            self.assertFalse((Path(td) / 'sent' / queued.name).exists())
            self.assertEqual(json.loads((Path(td) / 'failed' / queued.name).read_text())['body']['redacted'], True)
            await OutboxConsumer(td, lambda: adapter, notification_db_path=core_db).process_once()
            self.assertEqual(adapter.calls, 1)

    async def test_approval_code_is_redacted_from_wecom_sent_spool(self):
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        from adapters.notify.factory import get_notifier
        from unittest.mock import patch
        import re

        class Adapter:
            is_connected = True
            _ws = type('Socket', (), {'closed': False})()

            async def _send_proactive_markdown(self, chat, content):
                self.content = content
                return {'errcode': 0, 'headers': {'req_id': 'FIXTURE-ONLY-APPROVAL-ACK'}}

        with tempfile.TemporaryDirectory() as td, patch.dict('os.environ', {
                'ASSISTHUB_WECOM_OWNER_USERID': 'owner-id'}, clear=True):
            core_db = self.core_db(Path(td))
            notifier = get_notifier(environ={
                'ASSISTHUB_NOTIFY_BACKEND': 'wecom', 'ASSISTHUB_WECOM_OUTBOX': td,
            }, source='sre-agent')
            self.fixture_ops(notifier).op_request_action(
                {'action': 'restart_service', 'unit': 'caddy.service'})
            queued = next((Path(td) / 'new').glob('*.json'))
            message = json.loads(queued.read_text())
            approval_code = re.search(r'审批码 (\d{6})', message['body']['content']).group(1)

            self.assertFalse((Path(td) / 'sent' / queued.name).exists())
            adapter = Adapter()
            await OutboxConsumer(td, lambda: adapter, notification_db_path=core_db).process_once()

            receipt = json.loads((Path(td) / 'sent' / (queued.stem + '.receipt.json')).read_text())
            self.assertEqual(receipt['status'], 'sent')
            self.assertEqual(receipt['remote_receipt_id'], 'FIXTURE-ONLY-APPROVAL-ACK')
            archived = (Path(td) / 'sent' / queued.name).read_text()
            self.assertNotIn(approval_code, archived)
            stored = json.loads(archived)
            self.assertEqual(stored['body'], {'redacted': True, 'length': len(message['body']['content'])})
            self.assertIn(approval_code, adapter.content)
