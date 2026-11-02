"""Ordering must gate sends without holding up unrelated queued messages."""
import asyncio
from datetime import datetime, timezone
import errno
import json
import os
import unittest
import uuid
from unittest.mock import patch

import test_consumer as baseline
from deploy.hermes.plugins.wecom_outbox import consumer as module


class OrderingTests(unittest.IsolatedAsyncioTestCase):
    setUp = baseline.ConsumerTests.setUp
    make_consumer = baseline.ConsumerTests.make_consumer
    receipt = baseline.ConsumerTests.receipt

    def enqueue(self, content, after, *, to='owner', age=0, dedupe_key=None):
        # Write the optional contract field directly, independently of writer support.
        mid = self.writer.send_markdown(content, to=to, dedupe_key=dedupe_key)
        path = self.root/'new'/f'{mid}.json'
        message = json.loads(path.read_text())
        message.update(after=after, created_at=datetime.fromtimestamp(
            self.now-age, timezone.utc).isoformat())
        path.write_text(json.dumps(message))
        return mid

    async def drain(self):
        await self.consumer.process_once()
        await self.consumer.process_once()  # includes any newly queued alert

    async def test_waiting_does_not_send_or_spend_rate_and_unrelated_items_pass(self):
        predecessor = str(uuid.uuid4())
        waiting = self.enqueue('dependent-private-body', predecessor)
        good = self.writer.send_markdown('unrelated')
        await self.drain()
        self.assertEqual(self.adapter.calls, [('markdown', 'owner-id', 'unrelated')])
        self.assertTrue((self.root/'new'/f'{waiting}.json').exists())
        self.assertEqual(self.receipt(good)['attempts'], 1)
        state = json.loads((self.root/'.consumer-state.json').read_text())
        self.assertNotIn(waiting, state['pending'])
        self.assertEqual(len(state['rate']['owner-id']), 1)

    async def test_self_reference_is_failed_as_predecessor_cycle(self):
        child = self.writer.send_markdown('private-self-reference')
        path = self.root/'new'/f'{child}.json'
        message = json.loads(path.read_text())
        message['after'] = child
        path.write_text(json.dumps(message))
        await self.drain()
        self.assertEqual(self.receipt(child, 'failed')['reason'], 'predecessor_failed')
        self.assertFalse(any('private-self-reference' in call for call in self.adapter.calls))
        self.assertEqual(len(self.adapter.calls), 1)
        self.assertIn('重发', self.adapter.calls[0][-1])

    async def test_two_message_cycle_fails_both_with_one_body_free_alert(self):
        a = self.writer.send_markdown('private-cycle-a')
        b = self.writer.send_markdown('private-cycle-b')
        for mid, after in ((a, b), (b, a)):
            path = self.root/'new'/f'{mid}.json'
            message = json.loads(path.read_text())
            message['after'] = after
            path.write_text(json.dumps(message))
        await self.drain()
        for mid in (a, b):
            self.assertEqual(self.receipt(mid, 'failed')['reason'], 'predecessor_failed')
        self.assertEqual(len(self.adapter.calls), 1)
        self.assertNotIn('private-cycle', self.adapter.calls[0][-1])
        self.assertIn('重发', self.adapter.calls[0][-1])

    async def test_three_message_cycle_fails_all_with_one_body_free_alert(self):
        ids = [self.writer.send_markdown(f'private-cycle-{i}') for i in range(3)]
        for mid, after in zip(ids, ids[1:] + ids[:1]):
            path = self.root/'new'/f'{mid}.json'
            message = json.loads(path.read_text())
            message['after'] = after
            path.write_text(json.dumps(message))
        await self.drain()
        for mid in ids:
            self.assertEqual(self.receipt(mid, 'failed')['reason'], 'predecessor_failed')
        self.assertEqual(len(self.adapter.calls), 1)
        self.assertFalse(any(f'private-cycle-{i}' in self.adapter.calls[0][-1] for i in range(3)))
        self.assertIn('重发', self.adapter.calls[0][-1])

    async def test_predecessor_ack_unlocks_child_even_when_child_scanned_first(self):
        predecessor = self.writer.send_markdown('first')
        child = self.enqueue('second', predecessor)
        os.utime(self.root/'new'/f'{child}.json', (1, 1))
        await self.consumer.process_once()
        self.assertEqual(self.adapter.calls, [('markdown', 'owner-id', 'first')])
        await self.make_consumer().process_once()
        self.assertEqual(self.adapter.calls[-1], ('markdown', 'owner-id', 'second'))
        self.assertEqual(self.receipt(child)['status'], 'sent')

    async def test_terminal_predecessors_fail_children_and_alert_once_across_restart(self):
        for status in ('failed', 'rejected', 'delivery_unknown'):
            with self.subTest(status=status):
                predecessor = str(uuid.uuid4())
                (self.root/'failed'/f'{predecessor}.receipt.json').write_text(json.dumps(
                    {'id':predecessor, 'status':status}))
                children = [self.enqueue('private-body-never-send', predecessor, to='chat:group')
                            for _ in range(2)]
                before = len(self.adapter.calls)
                await self.drain()
                self.consumer = self.make_consumer()
                children.append(self.enqueue('another-private-body', predecessor, to='chat:group'))
                await self.drain()
                alerts = self.adapter.calls[before:]
                self.assertEqual(len(alerts), 1)
                self.assertEqual(alerts[0][:2], ('markdown', 'group'))
                self.assertNotIn('private-body', alerts[0][2])
                self.assertIn('重发', alerts[0][2])
                for child in children:
                    receipt = self.receipt(child, 'failed')
                    self.assertEqual((receipt['status'], receipt['reason'], receipt['attempts']),
                                     ('failed', 'predecessor_failed', 0))

    async def test_linear_failure_chain_uses_chain_head_for_single_alert(self):
        head = str(uuid.uuid4())
        (self.root/'failed'/f'{head}.receipt.json').write_text(json.dumps(
            {'id':head, 'status':'failed'}))
        middle = self.enqueue('private-middle', head, to='chat:group')
        tail = self.enqueue('private-tail', middle, to='chat:group')
        for _ in range(5):
            await self.consumer.process_once()
        self.assertEqual(self.receipt(middle, 'failed')['reason'], 'predecessor_failed')
        self.assertEqual(self.receipt(tail, 'failed')['reason'], 'predecessor_failed')
        self.assertEqual(len(self.adapter.calls), 1)
        self.assertIn('重发', self.adapter.calls[0][2])
        self.assertNotIn('private-', self.adapter.calls[0][2])

    async def test_missing_predecessor_expires_at_24h_but_pending_one_does_not(self):
        missing = str(uuid.uuid4())
        child = self.enqueue('missing-body', missing, age=86399)
        pending = self.writer.send_markdown('pending')
        pending_child = self.enqueue('pending-child', pending, age=86401)
        self.adapter.is_connected = False
        await self.consumer.process_once()
        self.assertTrue((self.root/'new'/f'{child}.json').exists())
        self.now += 1
        await self.consumer.process_once()
        self.assertEqual(self.receipt(child, 'failed')['reason'], 'predecessor_failed')
        self.assertTrue((self.root/'new'/f'{pending_child}.json').exists())
        self.adapter.is_connected = True
        await self.drain()
        self.assertEqual(self.receipt(pending_child)['status'], 'sent')
        self.assertFalse(any(c[-1] == 'missing-body' for c in self.adapter.calls))

    async def test_unknown_send_after_crash_never_unlocks_child(self):
        predecessor = self.writer.send_markdown('uncertain')
        child = self.enqueue('must-not-send', predecessor)
        entered = asyncio.Event()
        async def interrupted(chat, content):
            self.adapter.record('markdown', chat, content)
            entered.set()
            await asyncio.Event().wait()
        with patch.object(self.adapter, '_send_proactive_markdown', side_effect=interrupted):
            task = asyncio.create_task(self.consumer.process_once())
            await asyncio.wait_for(entered.wait(), 3)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.consumer = self.make_consumer()
        await self.drain()
        self.assertEqual(self.receipt(predecessor, 'failed')['status'], 'delivery_unknown')
        self.assertEqual(self.receipt(child, 'failed')['reason'], 'predecessor_failed')
        self.assertFalse(any(c[-1] == 'must-not-send' for c in self.adapter.calls))

    async def test_dedupe_cannot_bypass_dependency_and_unknown_dedupe_is_failure(self):
        first = self.writer.send_markdown('known', dedupe_key='key')
        await self.consumer.process_once()
        waiting = self.enqueue('duplicate', str(uuid.uuid4()), dedupe_key='key')
        await self.consumer.process_once()
        self.assertTrue((self.root/'new'/f'{waiting}.json').exists())
        duplicate = self.writer.send_markdown('same', dedupe_key='key')
        child = self.enqueue('after-known-duplicate', duplicate)
        await self.drain()
        self.assertEqual(self.receipt(duplicate)['duplicate_of'], first)
        self.assertEqual(self.receipt(child)['status'], 'sent')
        unknown = str(uuid.uuid4())
        alias = str(uuid.uuid4())
        (self.root/'failed'/f'{unknown}.receipt.json').write_text(json.dumps(
            {'id':unknown, 'status':'delivery_unknown'}))
        (self.root/'sent'/f'{alias}.receipt.json').write_text(json.dumps(
            {'id':alias, 'status':'deduplicated', 'duplicate_of':unknown}))
        blocked = self.enqueue('unknown-alias-body', alias)
        await self.drain()
        self.assertEqual(self.receipt(blocked, 'failed')['reason'], 'predecessor_failed')

    async def test_alert_uses_rate_limit_and_durable_send_intent(self):
        predecessor = str(uuid.uuid4())
        child = self.enqueue('private', predecessor, age=86400)
        for i in range(25):
            self.writer.send_markdown(str(i))
        await self.drain()
        self.assertEqual(self.receipt(child, 'failed')['reason'], 'predecessor_failed')
        self.assertEqual(len(self.adapter.calls), 25)
        self.now += 60
        with patch.object(self.consumer, '_begin_send', side_effect=OSError(errno.ENOSPC, 'full')):
            with self.assertRaises(OSError):
                await self.consumer.process_once()
        self.assertEqual(len(self.adapter.calls), 25)
        self.now += 60
        await self.make_consumer().process_once()
        self.assertEqual(len(self.adapter.calls), 26)

    async def test_alert_enqueue_before_failure_receipt_survives_move_failure(self):
        predecessor = str(uuid.uuid4())
        child = self.enqueue('private', predecessor, age=86400)
        original = module.os.replace
        def broken(source, destination):
            if str(source) == str(self.root/'new'/f'{child}.json'):
                raise OSError(errno.EIO, 'move failed')
            return original(source, destination)
        with patch.object(module.os, 'replace', side_effect=broken):
            await self.drain()
        self.consumer = self.make_consumer()
        await self.drain()
        self.enqueue('second-child', predecessor, age=86400)
        await self.drain()
        self.assertEqual(len(self.adapter.calls), 1)
        self.assertEqual(self.receipt(child, 'failed')['reason'], 'predecessor_failed')

    async def test_real_retry_exhaustion_fails_card_then_alerts_without_republishing(self):
        predecessor = self.writer.send_markdown('companion')
        child = self.writer.send_card({'card_type':'text_notice'}, after=predecessor)
        self.adapter.fail = True
        for _ in range(4):
            await self.consumer.process_once()
            self.now += 60
        self.assertEqual(self.receipt(child, 'failed')['reason'], 'predecessor_failed')
        self.assertEqual([c[0] for c in self.adapter.calls], ['markdown'] * 4)
        self.adapter.fail = False
        await self.drain()
        self.assertEqual(len(self.adapter.calls), 5)
        self.assertIn('重发', self.adapter.calls[-1][2])
        # Even after the logical-dedupe window and archive retention, the alert's
        # permanent id tombstone prevents a second reminder for this predecessor.
        for path in (self.root/'sent').glob('*.receipt.json'):
            os.utime(path, (self.now, self.now))
        self.now += 31*86400
        await self.consumer.process_once()
        self.enqueue('late-child', predecessor, age=86400)
        await self.make_consumer().process_once()
        await self.make_consumer().process_once()
        self.assertEqual(len(self.adapter.calls), 5)

    async def test_alert_failure_retries_the_same_envelope_without_child_body(self):
        predecessor = str(uuid.uuid4())
        self.enqueue('private-body', predecessor, age=86400)
        await self.consumer.process_once()
        self.adapter.fail = True
        await self.consumer.process_once()
        self.consumer = self.make_consumer()
        self.enqueue('another-private-body', predecessor, age=86400)
        self.now += 60
        self.adapter.fail = False
        await self.drain()
        self.assertEqual(len(self.adapter.calls), 2)
        self.assertEqual(self.adapter.calls[0], self.adapter.calls[1])
        self.assertNotIn('private-body', self.adapter.calls[0][2])
        alerts = [json.loads(p.read_text()) for p in (self.root/'sent').glob('*.json')
                  if not p.name.endswith('.receipt.json')]
        self.assertEqual(len(alerts), 1)
