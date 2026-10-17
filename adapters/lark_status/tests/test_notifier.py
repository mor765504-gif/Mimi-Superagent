import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from adapters.tests.test_lark_status import FakeCore, FakeLark, NOW, fixture, at
from adapters.lark_status.cli import run_once, main
from adapters.lark_status.state import StateStore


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
