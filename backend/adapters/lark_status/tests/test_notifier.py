import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from adapters.tests.test_lark_status import FakeCore, FakeLark, NOW, fixture, at
from adapters.lark_status.cli import run_once, main
from adapters.lark_status.state import StateStore


class WecomBriefReceiptTests(unittest.TestCase):
    def setUp(self):
        from adapters.tests.test_lark_status import BriefTest
        from adapters.notify import WecomOutboxNotifier
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.notifier = WecomOutboxNotifier(self.root/'spool', source='lark_status')
        self.store = StateStore(self.root/'state.json')
        self.now = BriefTest.MORNING
        response = fixture('brief_sample')
        response['data']['revision'] = 'a'*64
        self.core = FakeCore(response)

    def run_brief(self, minutes=0, test=False):
        from adapters.lark_status.cli import run_brief
        return run_brief(self.core, self.notifier, self.store, 'owner',
                         self.now+timedelta(minutes=minutes), test=test)

    def queued(self):
        self.assertEqual(self.run_brief()['brief'], 'queued')
        state = self.store.load()
        self.assertNotIn('owner', state.get('brief_last_success', {}))
        record = next(iter(state['briefs'].values()))
        path = self.notifier.spool_dir/'new'/(record['outbox_id']+'.json')
        return record, json.loads(path.read_text())

    def receipt(self, message, status, **extra):
        from adapters.notify.outbox import atomic_json
        row = dict(v=1, id=message['id'], status=status, to=message['to'],
                   source=message['source'], dedupe_key=message['dedupe_key'], **extra)
        folder = 'sent' if status in ('sent', 'deduplicated') else 'failed'
        atomic_json(self.notifier.spool_dir,
            self.notifier.spool_dir/folder/(message['id']+'.receipt.json'), row)

    def test_real_consumer_terminal_ack_advances_original_revision_once(self):
        import asyncio
        from unittest.mock import patch
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        from deploy.hermes.plugins.wecom_outbox.tests.test_consumer import FakeAdapter, provision_offline_store
        record, message = self.queued()
        self.assertEqual(self.run_brief(minutes=5)['brief'], 'queued')
        adapter = FakeAdapter()
        db = provision_offline_store(self.root)
        with patch.dict('os.environ', {'ASSISTHUB_WECOM_OWNER_USERID':'synthetic-owner'}, clear=True):
            asyncio.run(OutboxConsumer(self.notifier.spool_dir, lambda:adapter, notification_db_path=db).process_once())
        self.core.responses[0]['data']['revision'] = 'b'*64
        self.assertEqual(self.run_brief(minutes=90)['brief'], 'ok')  # lookup even after window
        success = self.store.load()['brief_last_success']['owner']
        self.assertEqual((success['revision'], success['message_id']), ('a'*64, 'remote-id'))
        self.assertEqual(self.run_brief(minutes=91)['brief'], 'already_sent')
        self.assertEqual(len(adapter.calls), 1)
        self.assertFalse(list((self.notifier.spool_dir/'new').glob('*.json')))

    def test_failed_unknown_missing_corrupt_and_unbound_receipts_never_advance_or_requeue(self):
        record, message = self.queued()
        mid = message['id']
        for status in ('failed', 'rejected', 'delivery_unknown', 'sent', 'corrupt'):
            with self.subTest(status=status):
                for path in self.notifier.spool_dir.glob('*/'+mid+'.receipt.json'):
                    path.unlink()
                if status == 'corrupt':
                    (self.notifier.spool_dir/'sent'/(mid+'.receipt.json')).write_text('{')
                else:
                    self.receipt(message, status)  # sent without remote id is insufficient
                result = self.run_brief(minutes=10)
                self.assertIn(result['brief'], ('unknown', 'rejected'))
                self.assertNotIn('owner', self.store.load().get('brief_last_success', {}))
                self.assertEqual(len(list((self.notifier.spool_dir/'new').glob('*.json'))), 1)
        for path in self.notifier.spool_dir.glob('*/'+mid+'.receipt.json'):
            path.unlink()
        self.receipt(dict(message, dedupe_key='wrong-window'), 'sent', remote_receipt_id='wrong-ack')
        self.assertEqual(self.run_brief(minutes=15)['brief'], 'unknown')
        self.assertNotIn('owner', self.store.load().get('brief_last_success', {}))

    def test_deduplicated_requires_original_sent_ack_and_rejects_cycles(self):
        import uuid
        record, message = self.queued()
        original = dict(message, id=str(uuid.uuid4()))
        self.receipt(message, 'deduplicated', duplicate_of=original['id'])
        self.assertEqual(self.run_brief(minutes=1)['brief'], 'unknown')
        self.receipt(original, 'delivery_unknown')
        self.assertEqual(self.run_brief(minutes=2)['brief'], 'unknown')
        (self.notifier.spool_dir/'failed'/(original['id']+'.receipt.json')).unlink()
        self.receipt(original, 'deduplicated', duplicate_of=message['id'])
        self.assertEqual(self.run_brief(minutes=3)['brief'], 'unknown')
        self.receipt(original, 'sent', remote_receipt_id='original-remote')
        self.assertEqual(self.run_brief(minutes=4)['brief'], 'ok')
        self.assertEqual(self.store.load()['brief_last_success']['owner']['message_id'], 'original-remote')
        self.assertEqual(len(list((self.notifier.spool_dir/'new').glob('*.json'))), 1)

    def test_test_delivery_never_advances_normal_success(self):
        self.assertEqual(self.run_brief(test=True)['brief'], 'queued')
        record = self.store.load()['brief_tests']['owner']
        message = json.loads((self.notifier.spool_dir/'new'/(record['outbox_id']+'.json')).read_text())
        self.receipt(message, 'sent', remote_receipt_id='test-remote')
        self.assertEqual(self.run_brief(minutes=1, test=True)['brief'], 'ok')
        self.assertNotIn('owner', self.store.load().get('brief_last_success', {}))
        self.assertEqual(self.run_brief(minutes=2)['brief'], 'queued')

    def test_crash_pending_without_queue_locator_does_not_reenqueue(self):
        record, message = self.queued()
        state = self.store.load()
        record = next(iter(state['briefs'].values()))
        record.update(outcome='pending', detail=None, outbox_id=None, message_id=None)
        self.store.save(state)
        self.assertEqual(self.run_brief(minutes=3)['brief'], 'unknown')
        self.assertEqual(len(list((self.notifier.spool_dir/'new').glob('*.json'))), 1)
        self.receipt(message, 'sent', remote_receipt_id='crash-reconciled')
        self.assertEqual(self.run_brief(minutes=4)['brief'], 'ok')
        self.assertEqual(self.store.load()['brief_last_success']['owner']['message_id'], 'crash-reconciled')

    def test_legacy_outbox_ok_is_reconciled_without_preserving_false_success(self):
        record, message = self.queued()
        state = self.store.load()
        record = next(iter(state['briefs'].values()))
        record.update(outcome='ok', detail='outbox_enqueued', message_id=message['id'])
        record.pop('outbox_id')
        state['brief_last_success'] = {'owner':dict(revision='a'*64, message_id=message['id'])}
        self.store.save(state)
        self.assertEqual(self.run_brief(minutes=3)['brief'], 'queued')
        self.assertNotIn('owner', self.store.load()['brief_last_success'])


class StatusNotifierTests(unittest.TestCase):
    def test_wecom_only_changed_state_with_stable_event_key(self):
        from adapters.notify.factory import get_notifier
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve(); env={'ASSISTHUB_NOTIFY_BACKEND':'wecom','ASSISTHUB_WECOM_OUTBOX':str(root/'spool')}
            n=get_notifier(environ=env,source='lark_status');store=StateStore(root/'state.json')
            core=FakeCore(fixture('all_ok'))
            run_once(core,n,store,'owner',NOW)
            core.responses=[at(fixture('all_ok'),NOW+timedelta(minutes=1))]
            run_once(core,n,store,'owner',NOW+timedelta(minutes=1))
            self.assertEqual(list((root/'spool/new').glob('*.json')),[])
            core.responses=[at(fixture('degraded'),NOW+timedelta(minutes=2))]
            run_once(core,n,store,'owner',NOW+timedelta(minutes=2))
            messages=[json.loads(p.read_text()) for p in (root/'spool/new').glob('*.json')]
            self.assertTrue(messages)
            self.assertTrue(all(m['kind']=='markdown' and m['to']=='owner' and m['dedupe_key'] for m in messages))
            core.responses=[at(fixture('degraded'),NOW+timedelta(minutes=3))]
            run_once(core,n,store,'owner',NOW+timedelta(minutes=3))
            self.assertEqual(len(list((root/'spool/new').glob('*.json'))),len(messages))

    def test_lark_keeps_current_card_update(self):
        from adapters.notify.factory import get_notifier
        with tempfile.TemporaryDirectory() as td:
            fake=FakeLark();n=get_notifier(environ={},client=fake,chat_id='chat')
            store=StateStore(Path(td).resolve()/'state.json');core=FakeCore(fixture('all_ok'))
            run_once(core,n,store,'chat',NOW)
            core.responses=[at(fixture('all_ok'),NOW+timedelta(minutes=1))]
            run_once(core,n,store,'chat',NOW+timedelta(minutes=1))
            self.assertEqual([c[0] for c in fake.calls],['send','update'])

    def test_partial_publish_retry_reuses_keys_and_rollback_state_is_untouched(self):
        from adapters.notify.factory import get_notifier
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();env={'ASSISTHUB_NOTIFY_BACKEND':'wecom','ASSISTHUB_WECOM_OUTBOX':str(root/'spool')}
            n=get_notifier(environ=env,source='lark_status');store=StateStore(root/'state.json')
            core=FakeCore(fixture('all_ok'));run_once(core,n,store,'owner',NOW)
            state=store.load();state['current']={'message_id':'legacy','sent_at':NOW.isoformat()};state['notified']={'legacy':'green'};store.save(state)
            core.responses=[at(fixture('degraded'),NOW+timedelta(minutes=1))]
            original=n.send_markdown;captured=[]
            def ambiguous(*args,**kwargs):
                captured.append(kwargs['dedupe_key']);original(*args,**kwargs);raise OSError('after rename')
            with patch.object(n,'send_markdown',side_effect=ambiguous):
                with self.assertRaises(OSError):run_once(core,n,store,'owner',NOW+timedelta(minutes=1))
            core.responses=[at(fixture('degraded'),NOW+timedelta(minutes=2))]
            run_once(core,n,store,'owner',NOW+timedelta(minutes=2))
            messages=[json.loads(p.read_text()) for p in (root/'spool/new').glob('*.json')]
            self.assertEqual(sum(m['dedupe_key']==captured[0] for m in messages),2)
            after=store.load();self.assertEqual(after['current'],state['current']);self.assertEqual(after['notified'],state['notified'])

    def test_main_wecom_does_not_require_lark_credentials_or_chat(self):
        import io
        from contextlib import redirect_stdout
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();env={'ASSISTHUB_NOTIFY_BACKEND':'wecom','ASSISTHUB_WECOM_OUTBOX':str(root/'spool'),'ASSISTHUB_LARK_STATUS_STATE':str(root/'state.json')}
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(['--send'],env=env,core=FakeCore(fixture('all_ok'))),0)

    def test_core_outage_preserves_non_core_baseline_on_recovery(self):
        from adapters.notify.factory import get_notifier
        from assisthub_core.core_protocol import CoreUnavailable
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve()
            n=get_notifier(environ={'ASSISTHUB_NOTIFY_BACKEND':'wecom','ASSISTHUB_WECOM_OUTBOX':str(root/'spool')},source='lark_status')
            store=StateStore(root/'state.json')
            run_once(FakeCore(fixture('degraded')),n,store,'owner',NOW)
            before=store.load()['wecom_notified']
            run_once(FakeCore(CoreUnavailable('offline')),n,store,'owner',NOW+timedelta(minutes=1))
            after=store.load()['wecom_notified']
            self.assertEqual({k:v for k,v in after.items() if k!='core'}, {k:v for k,v in before.items() if k!='core'})
            recovered=run_once(FakeCore(at(fixture('degraded'),NOW+timedelta(minutes=2))),n,store,'owner',NOW+timedelta(minutes=2))
            self.assertTrue(set(recovered['changes']) <= {'core'})
