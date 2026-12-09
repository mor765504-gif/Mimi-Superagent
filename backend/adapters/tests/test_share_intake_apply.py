"""create -> confirm -> Core, against a real temporary Core (store + registry), plus one
smoke across the real sockets: Core server, the Share Intake daemon socket, its HTTP
download endpoint and the MCP proxy."""
import io
import json
import os
import shutil
import tempfile
import threading
import unittest
from copy import deepcopy
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

from assisthub_core import store as st
from assisthub_core.core_protocol import CoreClient, CoreUnavailable
from assisthub_core.server import CoreServer
from assisthub_core.tools import registry
from assisthub_core.memory_service import MemoryService, bind_host_memory

from adapters.share_intake import cards, contracts, download_server, extractor, mcp_server, service
from adapters.share_intake.cache import SNAPSHOT_TTL, SnapshotStore
from adapters.share_intake.release_authority import (
    ShareAuthorityState, ShareReleaseAuthority, ShareReceiptJournal, make_download_context)
from adapters.tests import share_intake_fixtures as f
from adapters.tests.test_share_intake_analyzer import FIXTURE_REPLY, FakeChat

NOW = datetime(2026, 9, 23, 4, 0, tzinfo=timezone.utc)
SECRET = bytes(range(32))
URL = "https://chatgpt.com/share/68d1c492-1540-8006-aa29-ee2e0a831385"
PAGE = f.share_html(f.MIXED)


def share_intake(store, *args, **kwargs):
    """Local contract fixture: real authority/journal, synthetic clock and senders."""
    state = ShareAuthorityState(store.root.parent / 'authority', principal='test-owner')
    now = kwargs.get('now', service._now)
    authority = ShareReleaseAuthority(state, store=store, channels={
        key: value[1] for key, value in kwargs.get('channels', {}).items()},
        clock=lambda: now().timestamp())
    return service.ShareIntake(store, *args, authority=authority, **kwargs)


class LocalCore:
    """The Core client surface Share Intake uses, served by a real Store and registry."""

    def __init__(self, tmp):
        self.store = st.Store(tmp / "core.db", tmp / "blobs")
        from assisthub_core.notification_delivery import NotificationFence
        self.store.notification_fence = NotificationFence(self.store.db_path + '.notification-fence')
        with self.store.notification_fence.hold():
            pass
        # Explicit host provisioning of this newly-created current fixture.
        self.memory_guard = bind_host_memory(self.store, provision=True)
        self.memory = MemoryService(self.store, {}, lambda: NOW, recovery_guard=self.memory_guard)
        from core.tests.authority_fixture import trusted_tools
        self.invocation=trusted_tools()
        self.db, self.down, self.usage, self.health = tmp / "core.db", False, [], []

    def tool(self, name, args):
        if self.down:
            raise CoreUnavailable("down")
        ctx = registry.ToolContext(**self.invocation, reader=lambda: st.open_reader(self.db), env={}, now=lambda: NOW,
                                   command=self.store.command,
                                   memory=self.memory.bound_port(owner_ref='legacy', scope='shared'))
        return registry.call_tool(name, args, ctx)

    def record_usage(self, usage):
        self.usage.append(usage)

    def report_health(self, obs):
        self.health += obs

    def count(self, table):
        return self.store.conn.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]


class FakeLark:
    def __init__(self, *receipts):
        self.sent, self.updated = [], []
        self.receipts = iter(receipts)

    def send_card(self, chat_id, card, uuid):
        self.sent.append(card)
        receipt = next(self.receipts, "om_%d" % len(self.sent))
        if isinstance(receipt, Exception):
            raise receipt
        return receipt

    def update_card(self, message_id, card):
        self.updated.append((message_id, card))


class ApplyTest(unittest.TestCase):
    def setUp(self):
        host_env = patch.dict(os.environ, {k:v for k,v in os.environ.items() if k != 'ASSISTHUB_CORE_HOST_SOCKET'}, clear=True)
        host_env.start(); self.addCleanup(host_env.stop)
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.core, self.lark, self.clock = LocalCore(self.tmp), FakeLark(), [NOW]
        self.chat = FakeChat(FIXTURE_REPLY)
        self.svc = share_intake(SnapshotStore(self.tmp / "si"), SECRET, "https://h.example", self.core,
                                       chat=self.chat, channels={"secretary": (self.lark, "oc_x")},
                                       fetch=lambda url, proxy: PAGE, now=lambda: self.clock[0])

    def tearDown(self):
        self.core.store.close()
        shutil.rmtree(self.tmp)

    def create(self):
        out = self.svc.create(URL)
        self.assertEqual(out["status"], "ok")
        return out

    def configure_channels(self, channels):
        # Trusted test-host reconfiguration must update both consumers of the
        # fixed destinations; changing the sender alone grants no permission.
        self.svc.channels = channels
        self.svc.authority.channels = {name: target for name, (_, target) in channels.items()}

    def consume_wecom(self, notifier):
        """Actual strict consumer; only the remote transport/ACK is synthetic.

        Same ACK shape as U12 a4. Guarded shares retain their real authority,
        journal and envelope binding; queue UUIDs never establish delivery.
        """
        import asyncio
        from types import SimpleNamespace
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        class Adapter:
            is_connected = True
            _ws = SimpleNamespace(closed=False)
            def __init__(adapter):
                adapter.calls = []
            async def _send_proactive_markdown(adapter, chat, text):
                adapter.calls.append(('markdown', chat, text))
                return {'errcode': 0, 'headers': {'req_id': 'FIXTURE-ONLY-SHARE-' + str(len(adapter.calls))}}
            async def _send_request(adapter, command, body):
                adapter.calls.append(('card', body['chatid'], body['template_card']))
                return {'errcode': 0, 'headers': {'req_id': 'FIXTURE-ONLY-SHARE-' + str(len(adapter.calls))}}
        adapter = Adapter()
        consumer = OutboxConsumer(notifier.spool_dir, lambda: adapter,
            clock=lambda: self.clock[0].timestamp(), release_authority=self.svc.authority,
            receipt_journal=ShareReceiptJournal(self.tmp / 'si' / 'receipts'),
            notification_db_path=self.core.db)
        async def drain():
            for _ in range(5):
                await consumer.process_once()
        with patch.dict(os.environ, {'ASSISTHUB_WECOM_OWNER_USERID': 'test-owner'}):
            asyncio.run(drain())
        self.assertEqual(list((notifier.spool_dir / 'new').glob('*.json')), [])
        return adapter

    def test_fixture_clock_mismatch_refuses_before_signing_or_sending(self):
        self.svc.authority.clock = lambda: (NOW + SNAPSHOT_TTL).timestamp()
        with patch('adapters.share_intake.signer.download_url') as sign:
            out = self.svc.create(URL)
        self.assertEqual((out['status'], out['reason']),
                         ('refused', 'current_release_authority_unavailable'))
        sign.assert_not_called()
        self.assertEqual(self.lark.sent, [])
        self.assertEqual(self.chat.calls, [])

    def test_fixture_sender_change_does_not_grant_a_new_destination(self):
        # Deliberately change only the consumer, leaving the host grant fixed.
        self.svc.channels = {'secretary': (self.lark, 'unconfigured-target')}
        out = self.create()
        self.assertIs(out['cards_delivered'], False)
        self.assertEqual(self.lark.sent, [])
        self.assertEqual(list((self.tmp / 'si' / 'receipts').glob('*.json')), [])
        self.configure_channels({'secretary': (self.lark, 'oc_x')})
        self.assertIs(self.create()['cards_delivered'], True)
        self.assertEqual(len(self.lark.sent), 2)

    def test_fixture_restart_retains_unknown_and_confirmed_canonical_intents(self):
        self.lark = FakeLark(None, 'om_proposals')
        self.configure_channels({'secretary': (self.lark, 'oc_x')})
        out = self.create()
        self.assertIs(out['cards_delivered'], False)
        sid = out['snapshot']['snapshot_id']
        journal = ShareReceiptJournal(self.tmp / 'si' / 'receipts')
        bindings = [self.svc.authority.binding_for(sid, operation='deliver',
            destination='oc_x', idempotency_key=prefix + sid) for prefix in ('si-dl-', 'si-pr-')]
        self.assertEqual([journal.lookup(b)['status'] for b in bindings], ['unknown', 'confirmed'])
        self.svc = share_intake(SnapshotStore(self.tmp / 'si'), SECRET, 'https://h.example', self.core,
            channels={'secretary': (self.lark, 'oc_x')}, now=lambda: self.clock[0])
        with patch.object(self.svc, '_send', wraps=self.svc._send) as send:
            self.assertIsNone(self.svc._publish('secretary', cards.dismissed_card(), sid, 'si-dl-' + sid))
            self.assertEqual(self.svc._publish('secretary', cards.dismissed_card(), sid, 'si-pr-' + sid),
                             'om_proposals')
        send.assert_not_called()
        self.assertEqual(len(self.lark.sent), 2)
        self.assertEqual([journal.lookup(b)['status'] for b in bindings], ['unknown', 'confirmed'])

    def test_fixture_composition_requires_identical_authority_and_available_journal(self):
        from types import SimpleNamespace
        out = self.create()
        sid = out['snapshot']['snapshot_id']
        authority = self.svc.authority
        other = ShareReleaseAuthority(authority.state, store=self.svc.store,
            channels=authority.channels, clock=authority.clock)
        journal = ShareReceiptJournal(self.tmp / 'si' / 'receipts')
        self.svc.link_host = SimpleNamespace(release_authority=other, receipt_journal=journal)
        with patch.object(self.svc, '_send', wraps=self.svc._send) as send:
            self.assertIsNone(self.svc._publish('secretary', cards.dismissed_card(), sid, 'foreign-authority'))
            self.svc.link_host.release_authority = authority
            self.svc.link_host.receipt_journal = None
            self.assertIsNone(self.svc._publish('secretary', cards.dismissed_card(), sid, 'missing-journal'))
        send.assert_not_called()
        self.assertEqual(len(self.lark.sent), 2)

    def test_create_gives_link_first_then_proposals_and_writes_nothing(self):
        out = self.create()
        self.assertIs(out["cards_delivered"], True)
        self.assertEqual([c["header"]["title"]["content"] for c in self.lark.sent], ["📄 已转换为 Markdown", "🧠 我看完了"])
        self.assertIn(out["snapshot"]["download_url"], json.dumps(self.lark.sent[0], ensure_ascii=False))
        self.assertEqual(out["analysis"]["recommended_ids"], ["p1", "p2", "p3", "p4"])
        for table in ("tasks", "waiting", "events", "context_items"):
            self.assertEqual(self.core.count(table), 0, table)  # nothing before confirmation
        self.assertEqual(len(self.core.usage), 1)
        # Hermes gets metadata, never the Markdown
        self.assertNotIn("材料清单", json.dumps(out, ensure_ascii=False))
        # the analyzer read exactly the bytes the link serves
        path = urlsplit(out["snapshot"]["download_url"])
        status, _, body = download_server.download_response(self.svc.store, SECRET, path.path + "?" + path.query, NOW)
        self.assertEqual(status, 200)
        self.assertIn(body.decode("utf-8"), self.chat.calls[0][1]["content"])

    def test_wecom_uses_companion_before_template_card_and_preserves_button_values(self):
        from adapters.notify import WecomOutboxNotifier
        from deploy.hermes.wecom_cards import parse_button_key

        calls = []

        class ReceiptNotifier(WecomOutboxNotifier):
            def send_markdown(notifier, content, *, to="owner", dedupe_key=None, after=None):
                mid = super().send_markdown(content, to=to, dedupe_key=dedupe_key, after=after)
                calls.append(("markdown", mid, to))
                return mid

            def send_card(notifier, template_card, *, to="owner", dedupe_key=None, after=None):
                mid = super().send_card(template_card, to=to, dedupe_key=dedupe_key, after=after)
                calls.append(("card", mid, to))
                return mid

        notifier = ReceiptNotifier(self.tmp / "outbox", source="share_intake-test")
        self.configure_channels({"secretary": (notifier, "owner")})
        original_read = Path.read_text
        def no_receipt_poll(path, *args, **kwargs):
            if path.name.endswith(".receipt.json"):
                raise AssertionError("producer must not wait for consumer receipts")
            return original_read(path, *args, **kwargs)
        with patch.object(Path, "read_text", no_receipt_poll):
            out = self.create()

        self.assertIs(out["cards_delivered"], False)
        self.assertEqual([kind for kind, _mid, _to in calls], ["markdown", "markdown", "card"])
        self.assertEqual([to for _kind, _mid, to in calls], ["owner"] * 3)
        companion_id, card_id = calls[1][1], calls[2][1]
        companion = json.loads((notifier.spool_dir / "new" / f"{companion_id}.json").read_text())
        card_envelope = json.loads((notifier.spool_dir / "new" / f"{card_id}.json").read_text())
        self.assertEqual(companion["kind"], "markdown")
        self.assertEqual(card_envelope["kind"], "template_card")
        self.assertEqual(companion["to"], card_envelope["to"])
        self.assertEqual(card_envelope["after"], companion_id)
        legacy = cards.proposals_card(self.svc.store.read_json(out["snapshot"]["snapshot_id"], "proposals.json"))
        proposals = self.svc.store.read_json(out["snapshot"]["snapshot_id"], "proposals.json")["proposals"]
        self.assertEqual(companion["body"]["content"], "\n".join(
            f"- {proposal['title']} (ID: {proposal['proposal_id']})" for proposal in proposals))
        legacy_values = [button["value"] for button in legacy["elements"][-1]["actions"]]
        wecom_buttons = card_envelope["body"]["template_card"]["button_list"]
        decoded_values = [parse_button_key(button["key"])[2] for button in wecom_buttons]
        self.assertEqual(decoded_values, legacy_values)
        adapter = self.consume_wecom(notifier)
        self.assertTrue(self.create()['cards_delivered'])
        self.consume_wecom(notifier)
        self.assertEqual(len(adapter.calls), 3)
        self.assertEqual(len(calls), 3)  # Reconciliation enqueues nothing.

    def test_wecom_create_reuse_apply_and_dismiss_never_poll_receipts(self):
        from adapters.notify import WecomOutboxNotifier
        notifier = WecomOutboxNotifier(self.tmp / "outbox", source="share_intake-test")
        self.configure_channels({"secretary": (notifier, "owner")})
        original_read = Path.read_text
        def no_receipt_poll(path, *args, **kwargs):
            if path.name.endswith(".receipt.json"):
                raise AssertionError("receipt polling blocks the caller")
            return original_read(path, *args, **kwargs)
        with patch.object(Path, "read_text", no_receipt_poll):
            first = self.create()
            initial_ids = {p.name for p in (notifier.spool_dir / 'new').glob('*.json')}
            self.assertEqual(len(initial_ids), 3)
            reused = self.create()
            self.assertEqual({p.name for p in (notifier.spool_dir / 'new').glob('*.json')}, initial_ids)
            sid, h = first["snapshot"]["snapshot_id"], first["analysis"]["proposal_set_hash"]
            self.assertTrue(self.svc._replace("secretary", "some-message", cards.dismissed_card()))
            self.assertEqual(self.svc.apply(sid, h)["status"], "ok")
            self.assertEqual(self.svc.dismiss(sid, h)["status"], "ok")
        self.assertFalse(first["cards_delivered"])
        self.assertFalse(reused["cards_delivered"])
        self.assertTrue(reused["reused_earlier_snapshot"])
        envelopes = [json.loads(p.read_text()) for p in (notifier.spool_dir/"new").glob("*.json")]
        # One original download/companion/card and the explicit replacement;
        # queued replays/apply/dismiss cannot manufacture another delivery.
        self.assertEqual(len(envelopes), 4)
        self.assertEqual({m['dedupe_key'] for m in envelopes}, {
            'si-dl-' + sid, 'si-pr-' + sid + ':companion',
            'si-pr-' + sid + ':card', 'si-update-some-message'})
        self.assertEqual(sum(m["kind"] == "template_card" for m in envelopes), 1)
        self.assertEqual(self.core.count("tasks"), 1)
        adapter = self.consume_wecom(notifier)
        self.assertTrue(self.create()['cards_delivered'])
        self.assertEqual(len(adapter.calls), len(envelopes))
        self.assertEqual(list((notifier.spool_dir / 'new').glob('*.json')), [])

    def test_wecom_link_host_returns_without_delivery_and_releases_link_lock(self):
        from adapters.notify import WecomOutboxNotifier
        notifier = WecomOutboxNotifier(self.tmp / "outbox")
        self.configure_channels({"secretary": (notifier, "owner")})
        class Host:
            def create(host, url, channel, share):
                mid = share._send(channel, cards.dismissed_card(), "link-test")
                return {"status":"ok", "cards_delivered":bool(mid)}
        self.svc.link_host = Host()
        original_read = Path.read_text
        def no_receipt_poll(path, *args, **kwargs):
            if path.name.endswith(".receipt.json"):
                raise AssertionError("receipt polling under link lock")
            return original_read(path, *args, **kwargs)
        with patch.object(Path, "read_text", no_receipt_poll):
            for _ in range(2):
                result = self.svc.create("https://youtu.be/offline-fixture")
                self.assertEqual(result, {"status":"ok", "cards_delivered":True})
        self.assertFalse(self.svc._link_lock.locked())

    def test_wecom_card_value_error_falls_back_to_text_and_confirmation_still_applies(self):
        from adapters.notify import WecomOutboxNotifier
        notifier = WecomOutboxNotifier(self.tmp / "outbox")
        self.configure_channels({"secretary": (notifier, "owner")})
        with patch("deploy.hermes.wecom_cards.share_card", side_effect=ValueError("too long")):
            out = self.create()
        self.assertFalse(out["cards_delivered"])
        sid, h = out["snapshot"]["snapshot_id"], out["analysis"]["proposal_set_hash"]
        packets = [json.loads(p.read_text()) for p in (notifier.spool_dir / 'new').glob('*.json')]
        fallback = next(p for p in packets if p['dedupe_key'] == 'si-pr-' + sid + ':text')
        self.assertEqual(fallback["kind"], "markdown")
        self.assertIn("方案太长，无法做成卡片，请回复 确认/调整/忽略", fallback["body"]["content"])
        self.assertEqual(self.core.count("tasks"), 0)
        self.consume_wecom(notifier)
        self.assertTrue(self.create()['cards_delivered'])
        self.assertEqual(self.svc.apply(sid, h, ["p1"])["results"][0]["outcome"], "created")
        self.assertEqual(self.svc.dismiss(sid, h)["status"], "ok")

    def test_wecom_real_oversized_companion_uses_text_fallback(self):
        from adapters.notify import WecomOutboxNotifier
        out = self.create()
        pset = self.svc.store.read_json(out["snapshot"]["snapshot_id"], "proposals.json")
        pset["proposals"][0]["title"] = "长" * 4001
        notifier = WecomOutboxNotifier(self.tmp / "outbox")
        self.configure_channels({"secretary": (notifier, "owner")})
        mid = self.svc._send_proposals("secretary", pset, "oversized")
        fallback = json.loads((notifier.spool_dir/"new"/f"{mid}.json").read_text())
        self.assertIn("确认/调整/忽略", fallback["body"]["content"])
        self.assertEqual(len(list((notifier.spool_dir/"new").glob("*.json"))), 1)

    def test_wecom_guarded_share_envelopes_drain_in_order_or_fail_without_unbound_reminder(self):
        import asyncio
        from types import SimpleNamespace
        from adapters.notify import WecomOutboxNotifier
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer

        for fail_companion in (False, True):
            with self.subTest(fail_companion=fail_companion):
                notifier = WecomOutboxNotifier(self.tmp / str(fail_companion))
                # Each outcome has its own canonical intent journal. Reusing
                # a snapshot across two spool roots would be a different host.
                self.svc = share_intake(SnapshotStore(self.tmp / str(fail_companion) / 'si'),
                    SECRET, 'https://h.example', self.core, chat=FakeChat(FIXTURE_REPLY),
                    channels={'secretary': (notifier, 'owner')},
                    fetch=lambda url, proxy: PAGE, now=lambda: self.clock[0])
                self.configure_channels({"secretary": (notifier, "owner")})
                out = self.create()
                self.assertFalse(out['cards_delivered'])
                packets = [json.loads(p.read_text()) for p in (notifier.spool_dir / 'new').glob('*.json')]
                card = next(p for p in packets if p['kind'] == 'template_card')
                card_id = card['id']
                companion_id = card["after"]
                companion = json.loads((notifier.spool_dir/"new"/f"{companion_id}.json").read_text())
                content = companion["body"]["content"]
                calls, clock = [], [NOW.timestamp()]

                class Adapter:
                    is_connected = True
                    _ws = SimpleNamespace(closed=False)
                    async def _send_proactive_markdown(adapter, chat, text):
                        calls.append(("markdown", chat, text))
                        return {"errcode":500 if fail_companion and text == content else 0,
                                "headers":{"req_id":"FIXTURE-ONLY-SHARE-" + str(len(calls))}}
                    async def _send_request(adapter, command, body):
                        calls.append(("card", body["chatid"], body["template_card"]))
                        return {"errcode":0, "headers":{"req_id":"FIXTURE-ONLY-SHARE-" + str(len(calls))}}

                consumer = OutboxConsumer(notifier.spool_dir, Adapter, clock=lambda:clock[0],
                    release_authority=self.svc.authority,
                    receipt_journal=ShareReceiptJournal(self.tmp / str(fail_companion) / 'si' / 'receipts'),
                    notification_db_path=self.core.db)
                async def drain():
                    for _ in range(5):
                        await consumer.process_once()
                        clock[0] += 60
                with patch.dict(os.environ, {"ASSISTHUB_WECOM_OWNER_USERID":"test-owner"}):
                    asyncio.run(drain())
                folder = "failed" if fail_companion else "sent"
                receipt = json.loads((notifier.spool_dir/folder/f"{card_id}.receipt.json").read_text())
                self.assertEqual(receipt["status"], "failed" if fail_companion else "sent")
                if fail_companion:
                    self.assertEqual(receipt["reason"], "predecessor_failed")
                    self.assertTrue(all(kind == "markdown" for kind, _, _ in calls))
                    # The current guarded consumer must not manufacture an
                    # unbound later send from a failed authorized share.
                    self.assertEqual(sum("重发" in text for _, _, text in calls), 0)
                    self.assertFalse(self.create()['cards_delivered'])
                else:
                    self.assertEqual([kind for kind, _, _ in calls], ["markdown", "markdown", "card"])
                    self.assertEqual(calls[1][2], content)
                    self.assertTrue(self.create()['cards_delivered'])
                self.assertTrue(all(chat == "test-owner" for _, chat, _ in calls))

    def test_wecom_ordinary_dependency_failure_keeps_one_reminder(self):
        """The original reminder contract still applies to ordinary outbox use."""
        import asyncio
        from types import SimpleNamespace
        from adapters.notify import WecomOutboxNotifier
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        notifier = WecomOutboxNotifier(self.tmp / 'ordinary-outbox', source='fixture-ordinary')
        predecessor = notifier.send_markdown('fixture-companion')
        child = notifier.send_card({'card_type': 'text_notice'}, after=predecessor)
        calls, clock = [], [NOW.timestamp()]
        class Adapter:
            is_connected = True
            _ws = SimpleNamespace(closed=False)
            async def _send_proactive_markdown(adapter, chat, text):
                calls.append((chat, text))
                return {'errcode': 500 if text == 'fixture-companion' else 0,
                        'headers': {'req_id': 'FIXTURE-ONLY-REMINDER-ACK'}}
            async def _send_request(adapter, command, body):
                raise AssertionError('failed predecessor cannot unlock its card')
        consumer = OutboxConsumer(notifier.spool_dir, Adapter, clock=lambda: clock[0], notification_db_path=self.core.db)
        async def drain():
            for _ in range(6):
                await consumer.process_once()
                clock[0] += 60
        with patch.dict(os.environ, {'ASSISTHUB_WECOM_OWNER_USERID': 'test-owner'}):
            asyncio.run(drain())
            asyncio.run(OutboxConsumer(notifier.spool_dir, Adapter, clock=lambda: clock[0], notification_db_path=self.core.db).process_once())
        receipt = json.loads((notifier.spool_dir / 'failed' / (child + '.receipt.json')).read_text())
        self.assertEqual(receipt['reason'], 'predecessor_failed')
        self.assertEqual(sum('重发' in text for _, text in calls), 1)
        self.assertTrue(all(chat == 'test-owner' for chat, _ in calls))

    def test_wecom_channel_selection_uses_owner_for_both_private_routes(self):
        from adapters.share_intake.__main__ import _channels
        from adapters.notify import WecomOutboxNotifier
        with patch.dict(os.environ, {"ASSISTHUB_NOTIFY_BACKEND": "wecom",
                                    "ASSISTHUB_WECOM_OUTBOX": str(self.tmp / "selected-outbox")}, clear=True):
            channels = _channels()
        self.assertEqual(set(channels), {"secretary", "link"})
        self.assertIsInstance(channels["secretary"][0], WecomOutboxNotifier)
        self.assertIs(channels["secretary"][0], channels["link"][0])
        self.assertEqual((channels["secretary"][1], channels["link"][1]), ("owner", "owner"))

    def test_lark_backend_keeps_existing_send_card_and_update_calls(self):
        out = self.create()
        self.assertEqual(len(self.lark.sent), 2)
        self.assertEqual(self.lark.sent[0]["header"]["title"]["content"], "📄 已转换为 Markdown")
        self.assertEqual(self.lark.sent[1]["header"]["title"]["content"], "🧠 我看完了")
        self.svc.apply(out["snapshot"]["snapshot_id"], out["analysis"]["proposal_set_hash"])
        self.assertEqual(self.lark.updated[-1][0], "om_2")

    def assert_snapshot_ready_without_writes(self, out):
        self.assertEqual((out["status"], out["analysis"]["status"]), ("ok", "ok"))
        self.assertEqual(set(out), {"status", "reused_earlier_snapshot", "snapshot", "cards_delivered", "analysis"})
        sid = out["snapshot"]["snapshot_id"]
        store = SnapshotStore(self.svc.store.root.parent)  # read back through a fresh store
        markdown, meta = store.markdown(sid)
        self.assertEqual(meta["analysis_status"], "ready")
        self.assertEqual(store.read_json(sid, "proposals.json")["proposal_set_hash"],
                         out["analysis"]["proposal_set_hash"])
        path = urlsplit(out["snapshot"]["download_url"])
        status, _, body = download_server.download_response(store, SECRET, path.path + "?" + path.query, self.clock[0])
        self.assertEqual(status, 200)
        self.assertEqual(body, markdown)
        self.assertTrue(body.startswith("# 测试对话".encode()))
        self.assertEqual([self.core.count(t) for t in ("tasks", "events", "waiting", "context_items")], [0] * 4)
        return meta

    def test_download_card_failure_keeps_snapshot_and_confirmations_working(self):
        self.lark = FakeLark(RuntimeError("send failed"), "om_proposals")
        self.configure_channels({"secretary": (self.lark, "oc_x")})
        out = self.create()
        meta = self.assert_snapshot_ready_without_writes(out)
        self.assertEqual((meta["download_message_id"], meta["proposals_message_id"]), (None, "om_proposals"))
        self.assertIs(out["cards_delivered"], False)

        # Notification failure cannot erase a persisted proposal or permit duplicate writes.
        self.svc = share_intake(SnapshotStore(self.tmp / "si"), SECRET, "https://h.example", self.core,
                                       channels={"secretary": (self.lark, "oc_x")}, now=lambda: self.clock[0])
        sid, h = out["snapshot"]["snapshot_id"], out["analysis"]["proposal_set_hash"]
        self.assertEqual([r["outcome"] for r in self.svc.apply(sid, h)["results"]], ["created"] * 4)
        self.assertEqual(self.lark.updated[-1][0], "om_proposals")
        self.assertEqual([r["outcome"] for r in self.svc.apply(sid, h)["results"]], ["duplicate"] * 4)
        self.assertEqual([self.core.count(t) for t in ("tasks", "events", "waiting", "context_items")], [1] * 4)

    def test_proposals_card_failure_does_not_claim_complete_delivery(self):
        self.lark = FakeLark("om_download", RuntimeError("send failed"))
        self.configure_channels({"secretary": (self.lark, "oc_x")})
        out = self.create()
        meta = self.assert_snapshot_ready_without_writes(out)
        self.assertEqual((meta["download_message_id"], meta["proposals_message_id"]), ("om_download", None))
        self.assertIs(out["cards_delivered"], False)

    def test_missing_message_id_is_not_delivery(self):
        cases = ((None, "om_proposals"), ("", "om_proposals"), ("om_download", None), ("om_download", ""))
        for index, receipts in enumerate(cases):
            with self.subTest(receipts=receipts):
                self.svc.store = SnapshotStore(self.tmp / ("missing-%d" % index))
                self.svc.authority.store = self.svc.store
                self.svc.chat = FakeChat(FIXTURE_REPLY)
                self.configure_channels({"secretary": (FakeLark(*receipts), "oc_x")})
                out = self.create()
                self.assert_snapshot_ready_without_writes(out)
                self.assertIs(out["cards_delivered"], False)

    def test_no_channel_keeps_snapshot_and_analysis_success(self):
        self.configure_channels({})
        out = self.create()
        meta = self.assert_snapshot_ready_without_writes(out)
        self.assertEqual((meta["download_message_id"], meta["proposals_message_id"]), (None, None))
        self.assertIs(out["cards_delivered"], False)

    def test_reused_snapshot_delivery_uses_fresh_receipts_after_restart(self):
        first = self.create()
        self.assertIs(first["cards_delivered"], True)
        sid = first["snapshot"]["snapshot_id"]
        markdown, _ = self.svc.store.markdown(sid)
        cases = ((RuntimeError("download failed"), "om_new_proposals", False),
                 ("om_new_download", RuntimeError("proposals failed"), False),
                 (None, "om_new_proposals", False), ("om_new_download", "", False),
                 ("om_new_download", "om_new_proposals", True))
        self.clock[0] = NOW + timedelta(minutes=1)
        baseline = self.tmp / 'restart-baseline'
        shutil.copytree(self.tmp / 'si', baseline)
        for index, (download, proposals, delivered) in enumerate(cases):
            with self.subTest(download=download, proposals=proposals):
                # Independent restart scenarios retain the original authority,
                # snapshots AND canonical receipts. UNKNOWN from one scenario
                # must not be treated as authoritative absence by the next.
                scenario = self.tmp / ('restart-%d' % index)
                shutil.copytree(baseline, scenario)
                self.lark = FakeLark(download, proposals)
                self.svc = share_intake(SnapshotStore(scenario), SECRET, "https://h.example", self.core,
                                               chat=self.chat, channels={"secretary": (self.lark, "oc_x")},
                                               fetch=lambda url, proxy: PAGE, now=lambda: self.clock[0])
                out = self.create()
                meta = self.assert_snapshot_ready_without_writes(out)
                self.assertTrue(out["reused_earlier_snapshot"])
                self.assertEqual(out["snapshot"]["snapshot_id"], sid)
                self.assertNotEqual(out["snapshot"]["download_url"], first["snapshot"]["download_url"])
                self.assertEqual(self.svc.store.markdown(sid)[0], markdown)
                self.assertEqual(len(self.chat.calls), 1)
                self.assertEqual([c["header"]["title"]["content"] for c in self.lark.sent],
                                 ["📄 已转换为 Markdown", "🧠 我看完了"])
                self.assertIs(out["cards_delivered"], delivered)
                if delivered:
                    self.assertEqual(meta["proposals_message_id"], "om_new_proposals")

        self.svc.apply(sid, out["analysis"]["proposal_set_hash"])
        self.assertEqual(self.lark.updated[-1][0], "om_new_proposals")

    def test_confirm_once_writes_each_item_twice_creates_nothing(self):
        out = self.create()
        sid, h = out["snapshot"]["snapshot_id"], out["analysis"]["proposal_set_hash"]
        first = self.svc.apply(sid, h)
        self.assertEqual((first["status"], [r["outcome"] for r in first["results"]]), ("ok", ["created"] * 4))
        self.assertEqual([self.core.count(t) for t in ("tasks", "events", "waiting", "context_items")], [1, 1, 1, 1])
        self.assertEqual(self.lark.updated[-1][0], "om_2")  # the proposals card is replaced by the result
        again = self.svc.apply(sid, h)
        self.assertEqual([r["outcome"] for r in again["results"]], ["duplicate"] * 4)
        self.assertEqual([self.core.count(t) for t in ("tasks", "events", "waiting", "context_items")], [1, 1, 1, 1])
        self.assertIn("没有重复创建", json.dumps(self.lark.updated[-1][1], ensure_ascii=False))

    def test_partial_selection(self):
        out = self.create()
        by_title = {p["title"]: p["proposal_id"] for p in out["analysis"]["proposals"]}
        pick = [by_title["CUHK 网申已提交"], by_title["考虑 10 月去香港买手机"]]  # the user may pick a tentative one
        got = self.svc.apply(out["snapshot"]["snapshot_id"], out["analysis"]["proposal_set_hash"], pick)
        self.assertEqual([r["outcome"] for r in got["results"]], ["created", "created"])
        self.assertEqual((self.core.count("context_items"), self.core.count("tasks"), self.core.count("events")), (1, 1, 0))

    def concurrent_confirmations(self, selections):
        out = self.create()
        sid, h = out["snapshot"]["snapshot_id"], out["analysis"]["proposal_set_hash"]
        first_at_core, release_first = threading.Event(), threading.Event()
        second_started, second_read, first_finished = (threading.Event() for _ in range(3))
        dispatch_lock = threading.Lock()
        write, read = self.core.tool, self.svc.store.read_json
        results, errors, receipts, first_saved = {}, {}, [], {}
        deadline = 5

        def observed_read(snapshot_id, name):
            try:
                return read(snapshot_id, name)
            finally:
                if name == "applied.json" and threading.current_thread().name == "confirm-second":
                    second_read.set()  # includes an absent receipt file

        def gated_core(tool, args):
            # Only real Core dispatch is serialized, as in the single-writer runtime.
            # Gates stay outside this lock and never require both applies to enter.
            if threading.current_thread().name == "confirm-second":
                if not first_finished.wait(deadline):
                    raise AssertionError("first confirmation did not finish")
            with dispatch_lock:
                receipt = write(tool, args)
                receipts.append((deepcopy(args), deepcopy(receipt)))
            if threading.current_thread().name == "confirm-first":
                first_at_core.set()
                if not release_first.wait(deadline):
                    raise AssertionError("first confirmation was not released")
            return receipt

        def run(label, selection):
            try:
                if label == "second":
                    second_started.set()
                results[label] = self.svc.apply(sid, h, selection)
                if label == "first":
                    first_saved.update(read(sid, "applied.json"))
            except Exception as exc:
                errors[label] = exc
            finally:
                if label == "first":
                    first_finished.set()

        threads = [threading.Thread(target=run, args=(label, selection),
                                    name="confirm-" + label, daemon=True)
                   for label, selection in zip(("first", "second"), selections)]
        with patch.object(self.svc.store, "read_json", side_effect=observed_read), \
                patch.object(self.core, "tool", side_effect=gated_core):
            threads[0].start()
            try:
                self.assertTrue(first_at_core.wait(deadline), "first apply did not reach real Core")
                threads[1].start()
                self.assertTrue(second_started.wait(deadline), "second apply did not start")
                # On the old service, force the second stale read before releasing
                # the first. A serialized service cannot read yet; release on the
                # bounded timeout rather than deadlocking on a two-party barrier.
                second_read.wait(1)
            finally:
                release_first.set()
                for thread in threads:
                    if thread.ident is not None:
                        thread.join(deadline)
        self.assertFalse(any(t.is_alive() for t in threads), "confirmation thread exceeded deadline")
        self.assertEqual(errors, {})
        self.assertEqual([results[k]["status"] for k in ("first", "second")], ["ok", "ok"])
        return sid, h, results, receipts, first_saved

    def test_concurrent_same_selection_replays_original_without_core_call(self):
        sid, h, results, receipts, original = self.concurrent_confirmations((["p1"], ["p1"]))
        self.assertEqual(len(receipts), 1, "exact concurrent retry must not call Core again")
        self.assertEqual([results[k]["results"][0]["outcome"] for k in ("first", "second")],
                         ["created", "duplicate"])
        self.assertEqual(results["first"]["results"][0]["core_id"], results["second"]["results"][0]["core_id"])
        self.assertEqual(self.svc.store.read_json(sid, "applied.json"), original)
        self.assertEqual(original["p1"]["core_receipt"], receipts[0][1])
        self.assertEqual([self.core.count(t) for t in ("tasks", "task_events")], [1, 1])
        before = list(self.core.store.conn.iterdump())
        with patch.object(self.core, "tool", wraps=self.core.tool) as calls:
            self.assertEqual(self.svc.apply(sid, h, ["p1"])["results"][0]["outcome"], "duplicate")
        calls.assert_not_called()
        self.assertEqual(list(self.core.store.conn.iterdump()), before)
        self.assertEqual(self.svc.store.read_json(sid, "applied.json"), original)

    def test_concurrent_disjoint_selections_preserve_both_original_proofs(self):
        sid, h, results, receipts, original = self.concurrent_confirmations((["p1"], ["p2"]))
        self.assertEqual(len(receipts), 2)
        self.assertEqual([results[k]["results"][0]["outcome"] for k in ("first", "second")],
                         ["created", "created"])
        saved = self.svc.store.read_json(sid, "applied.json")
        self.assertEqual(set(saved), {"p1", "p2"})
        self.assertEqual(saved["p1"], original["p1"])
        for args, receipt in receipts:
            pid = args["request_key"].rsplit(":", 1)[1]
            self.assertEqual(saved[pid]["core_receipt"], receipt)
            self.assertIs(saved[pid]["core_receipt"]["data"]["applied"], True)
        self.assertEqual([self.core.count(t) for t in ("tasks", "task_events", "events")], [1, 1, 1])
        before = list(self.core.store.conn.iterdump())
        with patch.object(self.core, "tool", wraps=self.core.tool) as calls:
            retry = self.svc.apply(sid, h, ["p1", "p2"])
        calls.assert_not_called()
        self.assertEqual([r["outcome"] for r in retry["results"]], ["duplicate", "duplicate"])
        self.assertEqual(list(self.core.store.conn.iterdump()), before)
        self.assertEqual(self.svc.store.read_json(sid, "applied.json"), saved)

    def test_bound_success_replays_without_core_calls_or_events_after_restart(self):
        out = self.create()
        sid, h = out["snapshot"]["snapshot_id"], out["analysis"]["proposal_set_hash"]
        receipts, write = [], self.core.tool
        def capture(tool, args):
            receipt = write(tool, args)
            receipts.append(deepcopy(receipt))
            return receipt
        with patch.object(self.core, "tool", side_effect=capture) as calls:
            first = self.svc.apply(sid, h)
        saved = self.svc.store.read_json(sid, "applied.json")
        for call, result, receipt in zip(calls.call_args_list, first["results"], receipts):
            record = saved[result["proposal_id"]]
            self.assertEqual(record["request"], {"snapshot_id": sid, "proposal_set_hash": h,
                                                 "tool": call.args[0], "args": call.args[1]})
            self.assertIs(record["core_receipt"]["data"]["applied"], True)
            self.assertEqual(record["core_receipt"], receipt)
        before = list(self.core.store.conn.iterdump())
        for restart in (False, True):
            if restart:
                self.svc = share_intake(SnapshotStore(self.tmp / "si"), SECRET, "https://h.example",
                                               self.core, now=lambda: self.clock[0])
            with patch.object(self.core, "tool", wraps=self.core.tool) as calls:
                retry = self.svc.apply(sid, h)
            self.assertEqual([r["outcome"] for r in retry["results"]], ["duplicate"] * 4)
            self.assertEqual([r["core_id"] for r in retry["results"]],
                             [r["core_id"] for r in first["results"]])
            calls.assert_not_called()
            self.assertEqual(list(self.core.store.conn.iterdump()), before)
            self.assertEqual(self.svc.store.read_json(sid, "applied.json"), saved)

    def test_changed_bound_payload_or_tool_is_refused_before_any_write(self):
        out = self.create()
        sid, h = out["snapshot"]["snapshot_id"], out["analysis"]["proposal_set_hash"]
        self.svc.apply(sid, h)
        saved = self.svc.store.read_json(sid, "applied.json")
        write = contracts.core_write
        for field, value in (("summary", "changed"), ("domain", "changed"), ("source", "changed"),
                             ("source_ref", "changed"), ("request_key", "changed"), ("tool", "record_task")):
            with self.subTest(field=field):
                def changed(p, snapshot_id):
                    tool, args = write(p, snapshot_id)
                    if p["type"] == "context_update":
                        if field == "tool":
                            tool = value
                        else:
                            args[field] = value
                    return tool, args
                with patch.object(contracts, "core_write", side_effect=changed), \
                        patch.object(self.core, "tool", wraps=self.core.tool) as calls:
                    retry = self.svc.apply(sid, h)
                self.assertEqual((retry["status"], retry["reason"]), ("refused", "applied_receipt_mismatch"))
                calls.assert_not_called()
                self.assertEqual(self.svc.store.read_json(sid, "applied.json"), saved)

    def test_successful_receipt_read_error_recovers_without_core_calls(self):
        out = self.create()
        sid, h = out["snapshot"]["snapshot_id"], out["analysis"]["proposal_set_hash"]
        self.svc.apply(sid, h, ["p1"])
        saved = self.svc.store.read_json(sid, "applied.json")
        before = list(self.core.store.conn.iterdump())
        read = self.svc.store.read_json

        def unreadable(snapshot_id, name):
            if name == "applied.json":
                raise OSError("temporary receipt read error")
            return read(snapshot_id, name)

        with patch.object(self.core, "tool", wraps=self.core.tool) as calls:
            with patch.object(self.svc.store, "read_json", side_effect=unreadable):
                refused = self.svc.apply(sid, h, ["p1"])
            self.assertEqual((refused["status"], refused["reason"]), ("refused", "invalid_applied_receipt"))
            retry = self.svc.apply(sid, h, ["p1"])
        calls.assert_not_called()
        self.assertEqual(retry["results"][0]["outcome"], "duplicate")
        self.assertEqual(retry["results"][0]["core_id"], saved["p1"]["core_id"])
        self.assertEqual(self.svc.store.read_json(sid, "applied.json"), saved)
        self.assertEqual(list(self.core.store.conn.iterdump()), before)

    def test_changed_proposal_set_collision_is_refused(self):
        out = self.create()
        sid, h = out["snapshot"]["snapshot_id"], out["analysis"]["proposal_set_hash"]
        self.svc.apply(sid, h)
        saved = self.svc.store.read_json(sid, "applied.json")
        pset = self.svc.store.read_json(sid, "proposals.json")
        pset["proposals"][-1]["title"] = "different approved set, same chosen writes"
        pset["proposal_set_hash"] = contracts.proposal_set_hash(pset)
        self.svc.store.write_json(sid, "proposals.json", pset)
        with patch.object(self.core, "tool", wraps=self.core.tool) as calls:
            retry = self.svc.apply(sid, pset["proposal_set_hash"])
        self.assertEqual((retry["status"], retry["reason"]), ("refused", "applied_receipt_mismatch"))
        calls.assert_not_called()
        self.assertEqual(self.svc.store.read_json(sid, "applied.json"), saved)

    def test_malformed_legacy_or_ambiguous_applied_receipts_fail_closed(self):
        out = self.create()
        sid, h = out["snapshot"]["snapshot_id"], out["analysis"]["proposal_set_hash"]
        self.svc.apply(sid, h)
        saved = self.svc.store.read_json(sid, "applied.json")
        pid = out["analysis"]["recommended_ids"][0]
        cases = [[], {pid: None}, {pid: {"outcome": "created", "core_id": "old", "at": NOW.isoformat()}}]
        for field, value in (("core_receipt", None), ("core_receipt", {"status": "ok", "data": {}}),
                             ("outcome", "unknown"), ("core_id", "wrong"), ("failures", None),
                             ("failures", [None])):
            malformed = deepcopy(saved)
            malformed[pid][field] = value
            cases.append(malformed)
        ambiguous = deepcopy(saved)
        ambiguous[pid]["core_receipt"]["data"]["applied"] = "yes"
        cases.append(ambiguous)
        wrong_tool = deepcopy(saved)
        wrong_tool[pid]["core_receipt"]["tool"] = "upsert_context"
        cases.append(wrong_tool)
        for field in ("as_of", "contract_version", "tool"):
            incomplete = deepcopy(saved)
            del incomplete[pid]["core_receipt"][field]
            cases.append(incomplete)
        for index, value in enumerate(cases):
            with self.subTest(case=index):
                self.svc.store.write_json(sid, "applied.json", value)
                before = (self.svc.store.root / sid / "applied.json").read_bytes()
                with patch.object(self.core, "tool", wraps=self.core.tool) as calls:
                    retry = self.svc.apply(sid, h)
                self.assertEqual((retry["status"], retry["reason"]), ("refused", "invalid_applied_receipt"))
                calls.assert_not_called()
                self.assertEqual((self.svc.store.root / sid / "applied.json").read_bytes(), before)
        (self.svc.store.root / sid / "applied.json").write_text("{broken", encoding="utf-8")
        with patch.object(self.core, "tool", wraps=self.core.tool) as calls:
            retry = self.svc.apply(sid, h)
        self.assertEqual(retry["reason"], "invalid_applied_receipt")
        calls.assert_not_called()

    def test_partial_batch_preserves_success_and_failure_receipts(self):
        out = self.create()
        sid, h = out["snapshot"]["snapshot_id"], out["analysis"]["proposal_set_hash"]
        write = self.core.tool
        def fail_context(tool, args):
            if tool == "upsert_context":
                raise CoreUnavailable("down")
            return write(tool, args)
        with patch.object(self.core, "tool", side_effect=fail_context):
            first = self.svc.apply(sid, h)
        self.assertEqual(first["status"], "partial")
        saved = self.svc.store.read_json(sid, "applied.json")
        failed = next(r["proposal_id"] for r in first["results"] if r["outcome"] == "failed")
        succeeded = [r["proposal_id"] for r in first["results"] if r["outcome"] == "created"]
        with patch.object(self.core, "tool", wraps=write) as calls:
            self.svc.apply(sid, h, succeeded[:1])
        calls.assert_not_called()
        self.assertEqual(self.svc.store.read_json(sid, "applied.json"), saved)
        with patch.object(self.core, "tool", wraps=write) as calls:
            retry = self.svc.apply(sid, h)
        self.assertEqual(calls.call_count, 1)
        self.assertEqual(retry["status"], "ok")
        after = self.svc.store.read_json(sid, "applied.json")
        self.assertEqual(after[failed]["failures"], [saved[failed]])
        for pid in succeeded:
            self.assertEqual(after[pid], saved[pid])

    def test_core_conflict_is_preserved_and_never_translated_to_duplicate(self):
        out = self.create()
        sid, h = out["snapshot"]["snapshot_id"], out["analysis"]["proposal_set_hash"]
        pset = self.svc.store.read_json(sid, "proposals.json")
        p = next(p for p in pset["proposals"] if p["type"] == "context_update")
        tool, args = contracts.core_write(p, sid)
        # A current Core records a digest: an identical request is a valid
        # replay. Seed a contradictory payload under the SAME key through the
        # real Core API; do not manufacture legacy digest-null database rows.
        seeded = self.core.tool(tool, dict(args, summary=args['summary'] + ' (different earlier request)'))
        self.assertTrue(seeded['data']['applied'])
        expected = self.core.tool(tool, args)
        self.assertEqual(expected["data"]["reason"], "idempotency_conflict")
        for _ in range(2):
            with patch.object(self.core, "tool", wraps=self.core.tool) as calls:
                got = self.svc.apply(sid, h, [p["proposal_id"]])
            self.assertEqual(got["results"][0]["outcome"], "failed")
            self.assertEqual(got["results"][0]["detail"], "idempotency_conflict")
            calls.assert_called_once()
            saved = self.svc.store.read_json(sid, "applied.json")[p["proposal_id"]]
            self.assertEqual(saved["core_receipt"], expected)

    def test_ambiguous_live_receipt_is_not_cached_as_success(self):
        out = self.create()
        sid, h = out["snapshot"]["snapshot_id"], out["analysis"]["proposal_set_hash"]
        response = {"status": "ok", "data": {"applied": True, "reason": None, "task": {}}}
        with patch.object(self.core, "tool", return_value=response):
            first = self.svc.apply(sid, h, ["p1"])
        self.assertEqual(first["results"][0]["outcome"], "failed")
        saved = self.svc.store.read_json(sid, "applied.json")["p1"]
        self.assertEqual(saved["core_receipt"], response)
        with patch.object(self.core, "tool", wraps=self.core.tool) as calls:
            retry = self.svc.apply(sid, h, ["p1"])
        calls.assert_called_once()
        self.assertEqual(retry["results"][0]["outcome"], "created")

    def test_interrupted_batch_retains_earlier_receipts(self):
        out = self.create()
        sid, h = out["snapshot"]["snapshot_id"], out["analysis"]["proposal_set_hash"]
        write = self.core.tool
        def interrupt(tool, args):
            if tool == "record_event":
                raise RuntimeError("unexpected client interruption")
            return write(tool, args)
        with patch.object(self.core, "tool", side_effect=interrupt):
            with self.assertRaisesRegex(RuntimeError, "interruption"):
                self.svc.apply(sid, h)
        saved = self.svc.store.read_json(sid, "applied.json")
        self.assertEqual(set(saved), {"p1"})
        with patch.object(self.core, "tool", wraps=write) as calls:
            retry = self.svc.apply(sid, h)
        self.assertEqual([c.args[0] for c in calls.call_args_list],
                         ["record_event", "record_waiting", "upsert_context"])
        self.assertEqual([r["outcome"] for r in retry["results"]], ["duplicate"] + ["created"] * 3)
        self.assertEqual(self.svc.store.read_json(sid, "applied.json")["p1"], saved["p1"])

    def test_refusals_write_nothing(self):
        out = self.create()
        sid, h = out["snapshot"]["snapshot_id"], out["analysis"]["proposal_set_hash"]
        self.assertEqual(self.svc.apply(sid, "sha256:" + "0" * 64)["reason"], "hash_mismatch")
        self.assertEqual(self.svc.apply(sid, h, ["p99"])["reason"], "unknown_ids")
        no_time = next(p["proposal_id"] for p in out["analysis"]["proposals"] if p["title"] == "也许下周去旅行")
        self.assertEqual(self.svc.apply(sid, h, [no_time])["reason"], "not_applicable")
        # proposals edited on disk after they were shown
        pset = self.svc.store.read_json(sid, "proposals.json")
        pset["proposals"][0]["title"] = "篡改"
        self.svc.store.write_json(sid, "proposals.json", pset)
        self.assertEqual(self.svc.apply(sid, h)["reason"], "modified")
        self.assertEqual(sum(self.core.count(t) for t in ("tasks", "events", "waiting", "context_items")), 0)

    def test_expired_set_is_refused_and_gc_removes_it(self):
        out = self.create()
        sid, h = out["snapshot"]["snapshot_id"], out["analysis"]["proposal_set_hash"]
        self.clock[0] = NOW + SNAPSHOT_TTL
        self.assertEqual(self.svc.apply(sid, h)["reason"], "expired")
        self.svc.revocation_query = lambda sid, material_ref=None: False
        self.assertEqual(self.svc.gc()["deleted"], 1)
        self.assertEqual(self.svc.apply(sid, h)["reason"], "expired")
        self.assertEqual(self.core.health[-1]["health"], "healthy")

    def test_heartbeat_keeps_health_fresh_between_gcs(self):
        """Core reads a health row older than 180 s as stale; the hourly GC alone left it yellow."""
        self.svc.heartbeat()
        self.assertEqual((self.core.health[-1]["health"], self.core.health[-1]["reason_code"]),
                         ("healthy", "no_gc_yet"))
        self.svc.store.gc = lambda now, *, revocation_query: (0, ["si_0000000000000000"])
        self.svc.gc()
        self.clock[0] = NOW + timedelta(minutes=5)
        self.svc.heartbeat()
        last = self.core.health[-1]
        self.assertEqual((last["health"], last["reason_code"]), ("degraded", "gc_failed"))
        self.assertEqual(last["observed_at"], (NOW + timedelta(minutes=5)).isoformat())

    def test_serve_loop_heartbeats_every_minute_and_gcs_hourly(self):
        calls = []
        svc = type("Svc", (), {"gc": lambda s: calls.append("gc"), "heartbeat": lambda s: calls.append("hb")})()
        clock, waits = [0.0], []

        class Stop:
            def is_set(self):
                return len(waits) >= 62

            def wait(self, seconds):
                waits.append(seconds)
                clock[0] += seconds

        download_server.upkeep_loop(svc, Stop(), monotonic=lambda: clock[0])
        self.assertEqual(set(waits), {download_server.HEALTH_INTERVAL_S})
        self.assertLess(download_server.HEALTH_INTERVAL_S, 180)
        self.assertEqual([i for i, c in enumerate(calls) if c == "gc"], [0, 60])
        self.assertEqual(len(calls), 62)

    def test_core_failure_is_reported_per_item(self):
        out = self.create()
        self.core.down = True
        got = self.svc.apply(out["snapshot"]["snapshot_id"], out["analysis"]["proposal_set_hash"])
        self.assertEqual((got["status"], {r["outcome"] for r in got["results"]}), ("failed", {"failed"}))
        self.assertIn("Core 暂时不可用", json.dumps(self.lark.updated[-1][1], ensure_ascii=False))
        self.core.down = False
        retry = self.svc.apply(out["snapshot"]["snapshot_id"], out["analysis"]["proposal_set_hash"])
        self.assertEqual({r["outcome"] for r in retry["results"]}, {"created"})

    def test_dismiss(self):
        out = self.create()
        got = self.svc.dismiss(out["snapshot"]["snapshot_id"], out["analysis"]["proposal_set_hash"])
        self.assertEqual(got["status"], "ok")
        self.assertEqual(self.lark.updated[-1][1]["header"]["title"]["content"], "已忽略")

    def test_analysis_failure_still_delivers_the_markdown(self):
        self.svc.chat = FakeChat("nope", "still nope")
        out = self.svc.create(URL)
        self.assertEqual((out["status"], out["analysis"]["status"]), ("ok", "failed"))
        self.assertIs(out["cards_delivered"], True)
        self.assertIn("download_url", out["snapshot"])
        self.assertEqual(self.lark.sent[-1]["header"]["title"]["content"], "🧠 内容判断失败")
        self.assertEqual(len(self.core.usage), 2)  # both attempts are in the ledger

    def test_analysis_failure_card_send_failure_keeps_download_readable(self):
        self.svc.chat = FakeChat("nope", "still nope")
        self.lark = FakeLark("om_download", RuntimeError("send failed"))
        self.configure_channels({"secretary": (self.lark, "oc_x")})
        out = self.create()
        self.assertEqual(out["analysis"]["status"], "failed")
        path = urlsplit(out["snapshot"]["download_url"])
        status, _, body = download_server.download_response(self.svc.store, SECRET, path.path + "?" + path.query, NOW)
        self.assertEqual(status, 200)
        self.assertTrue(body.startswith("# 测试对话".encode()))
        meta = SnapshotStore(self.tmp / "si").read_json(out["snapshot"]["snapshot_id"], "meta.json")
        self.assertEqual((meta["analysis_status"], meta["download_message_id"], meta["proposals_message_id"]),
                         ("failed", "om_download", None))
        self.assertEqual(len(self.core.usage), 2)
        self.assertIs(out["cards_delivered"], False)

    def test_same_share_again_reuses_the_snapshot(self):
        first = self.create()
        second = self.svc.create(URL)
        self.assertTrue(second["reused_earlier_snapshot"])
        self.assertEqual(second["snapshot"]["snapshot_id"], first["snapshot"]["snapshot_id"])
        self.assertEqual(len(self.chat.calls), 1)  # not analysed (or paid for) twice
        self.assertIs(second["cards_delivered"], True)
        self.assertEqual(len(self.lark.sent), 4)

    def test_fetch_failure_says_why_and_stores_nothing(self):
        def gone(url, proxy):
            raise extractor.ShareError("deleted")
        self.svc._fetch = gone
        out = self.svc.create(URL)
        self.assertEqual((out["status"], out["reason"]), ("failed", "deleted"))
        self.assertIn("没能读取", out["message"])
        self.assertEqual(self.svc.create("https://example.com/x")["reason"], "invalid_url")
        self.assertFalse((self.tmp / "si" / "snapshots").exists() and any((self.tmp / "si" / "snapshots").iterdir()))

    def test_zero_proposals(self):
        self.svc.chat = FakeChat({"proposals": []})
        out = self.svc.create(URL)
        self.assertEqual(out["analysis"]["status"], "empty")
        self.assertIs(out["cards_delivered"], True)
        self.assertIn("我没发现", json.dumps(self.lark.sent[-1], ensure_ascii=False))

    def test_card_shape(self):
        out = self.create()
        card = self.lark.sent[1]
        buttons = card["elements"][1]["actions"]
        self.assertEqual([b["text"]["content"] for b in buttons], ["确认加入 4 项", "调整", "忽略"])
        self.assertEqual(buttons[0]["value"], {"share_intake": "apply", "snapshot_id": out["snapshot"]["snapshot_id"],
                                               "proposal_set_hash": out["analysis"]["proposal_set_hash"],
                                               "proposal_ids": ["p1", "p2", "p3", "p4"]})
        text = card["elements"][0]["content"]
        self.assertIn("另有 2 项低优先级候选", text)  # 7 proposals, 5 shown
        # the number shown for an item is its proposal id: "只加 1 和 3" means p1 and p3
        for p in out["analysis"]["proposals"][:5]:
            shown = ("%s. **%s**" if p["recommended"] else "%s. %s") % (p["proposal_id"][1:], p["title"])
            self.assertIn(shown, text)


class ChannelTest(unittest.TestCase):
    """The dedicated 「转链接」 window and 秘秘's window share one service and one Core."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.core, self.secretary, self.link = LocalCore(self.tmp), FakeLark(), FakeLark()
        self.svc = share_intake(SnapshotStore(self.tmp / "si"), SECRET, "https://h.example", self.core,
                                       chat=FakeChat(FIXTURE_REPLY, FIXTURE_REPLY),
                                       channels={"secretary": (self.secretary, "oc_sec"), "link": (self.link, "oc_link")},
                                       fetch=lambda url, proxy: PAGE, now=lambda: NOW)

    def tearDown(self):
        self.core.store.close()
        shutil.rmtree(self.tmp)

    def test_cards_and_result_stay_in_the_window_the_link_came_from(self):
        out = self.svc.create(URL, "link")
        self.assertEqual((len(self.link.sent), len(self.secretary.sent)), (2, 0))
        self.assertNotIn("hint", out)  # the dedicated window needs no pointer to itself
        self.svc.apply(out["snapshot"]["snapshot_id"], out["analysis"]["proposal_set_hash"])
        self.assertEqual((len(self.link.updated), len(self.secretary.updated)), (1, 0))
        self.assertEqual(self.core.count("tasks"), 1)  # the same Core as 秘秘's

    def test_secretary_still_handles_a_link_and_points_to_the_dedicated_window(self):
        out = self.svc.create(URL)
        self.assertEqual((len(self.secretary.sent), len(self.link.sent)), (2, 0))
        self.assertEqual(out["hint"], service.LINK_WINDOW_HINT)
        self.svc.channels.pop("link")
        self.assertNotIn("hint", self.svc.create(URL))  # no dedicated window configured: no pointer

    def test_unknown_channel_is_refused_at_the_socket(self):
        with self.assertRaises(ValueError):
            download_server.handle_op(self.svc, "create", {"url": URL, "channel": "someone-else"})

    def test_the_mcp_proxy_fixes_the_channel_per_profile(self):
        seen = []

        class Client:
            def call(self, op, args):
                seen.append((op, args))
                return {"status": "ok"}
        for model_args in ({"url": URL}, {"url": URL, "channel": "secretary"}):
            mcp_server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                "name": "share_intake_create", "arguments": model_args}}, Client(), channel="link")
        self.assertEqual([a["channel"] for _, a in seen], ["link", "link"])  # the model cannot choose


class CrossBoundarySmoke(unittest.TestCase):
    """Real Core server socket <- daemon <- unix socket <- MCP proxy; download over HTTP."""

    def test_share_link_to_core_through_every_socket(self):
        tmp = Path(tempfile.mkdtemp(dir="/tmp")).resolve()  # AF_UNIX paths must stay short
        try:
            core_sock, si_sock = str(tmp / "core.sock"), str(tmp / "si.sock")
            with CoreServer(tmp / "core.db", tmp / "blobs", core_sock) as core_server:
                from core.tests.authority_fixture import client_for
                core_client=client_for(core_server)
                svc = share_intake(SnapshotStore(tmp / "si"), SECRET, "http://127.0.0.1", core_client,
                                          chat=FakeChat(FIXTURE_REPLY), fetch=lambda url, proxy: PAGE)
                stop = threading.Event()
                port = _free_port()
                runner = threading.Thread(target=download_server.serve, args=(svc, si_sock, port, stop),
                    kwargs={'download_context': make_download_context(svc.store, svc.authority)}, daemon=True)
                runner.start()
                _wait_for(si_sock)

                def mcp(name, args):
                    out = io.StringIO()
                    mcp_server.serve(CoreClient(si_sock, timeout=30), io.StringIO(json.dumps(
                        {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                         "params": {"name": name, "arguments": args}}) + "\n"), out)
                    return json.loads(json.loads(out.getvalue())["result"]["content"][0]["text"])

                created = mcp("share_intake_create", {"url": URL})
                self.assertIs(created["cards_delivered"], False)  # real socket result, no Lark channel
                link = urlsplit(created["snapshot"]["download_url"])
                conn = HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", link.path + "?" + link.query)
                resp = conn.getresponse()
                self.assertEqual((resp.status, resp.getheader("Content-Type")), (200, "text/markdown; charset=utf-8"))
                self.assertTrue(resp.read().startswith("# 测试对话".encode()))
                args = {"snapshot_id": created["snapshot"]["snapshot_id"],
                        "proposal_set_hash": created["analysis"]["proposal_set_hash"]}
                applied = mcp("share_intake_apply", args)
                self.assertEqual([r["outcome"] for r in applied["results"]], ["created"] * 4)
                again = mcp("share_intake_apply", args)
                self.assertEqual([r["outcome"] for r in again["results"]], ["duplicate"] * 4)
                ctx = core_client.tool("get_context", {})
                self.assertEqual([i["subject_key"] for i in ctx["data"]["items"]], ["cuhk_exchange"])
                self.assertEqual(ctx["data"]["items"][0]["source"], "share_intake")
                tasks = core_client.tool("get_tasks", {})["data"]
                titles = [t["title"] for group in tasks.values() for t in group]
                self.assertEqual(titles, ["10 月 2 日前提交成绩单"])
                stop.set()
                runner.join(timeout=10)
        finally:
            shutil.rmtree(tmp)


def _free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for(path, timeout=5.0):
    import os
    import time
    end = time.time() + timeout
    while not os.path.exists(path):
        if time.time() > end:
            raise AssertionError("socket did not appear")
        time.sleep(0.05)


if __name__ == "__main__":
    unittest.main()
