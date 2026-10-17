"""Apply to disposable snapshot copies INSIDE this worktree; never runtime or /tmp."""
import ast
import asyncio
import base64
import json
import copy
import importlib
import importlib.util
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SOURCE = Path.home() / 'Documents/Workspace/control-plane/refs/hermes-agent-hk-20261017'
WORKTREE = Path(__file__).resolve().parents[2]
FILES = ('plugins/platforms/wecom/adapter.py', 'gateway/run_turn_runner.py')


def load_patcher(test):
    test.assertIsNotNone(importlib.util.find_spec('patch_hermes_wecom_cards'), 'B3 patcher missing')
    return importlib.import_module('patch_hermes_wecom_cards')


class InstallationTests(unittest.TestCase):
    def setUp(self):
        self.p = load_patcher(self)
        self.temp = tempfile.TemporaryDirectory(prefix='.wecom-b3-test-', dir=WORKTREE)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for rel in FILES:
            target = self.root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(SOURCE / rel, target)

    def snapshot(self):
        return {str(p.relative_to(self.root)): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

    def test_apply_twice_byte_identical_and_compiles(self):
        self.p.apply(self.root)
        after = self.snapshot()
        self.p.apply(self.root)
        self.assertEqual(after, self.snapshot())
        for name, value in after.items():
            if name.endswith('.py'): compile(value, name, 'exec')
        self.assertEqual((self.root / 'plugins/platforms/wecom/assisthub_cards.py').read_bytes(),
                         (WORKTREE / 'deploy/hermes/wecom_cards.py').read_bytes())

    def test_missing_anchor_rejects_before_any_write(self):
        path = self.root / FILES[1]
        path.write_text(path.read_text().replace('description=desc, metadata=ctx._status_thread_metadata, **flags,', 'changed_metadata_anchor,'))
        before = self.snapshot()
        with self.assertRaises(ValueError): self.p.apply(self.root)
        self.assertEqual(before, self.snapshot())

    def test_partial_marker_refuses(self):
        path = self.root / FILES[0]
        path.write_text(path.read_text() + '\n# assisthub-wecom-cards-v1\n')
        before = self.snapshot()
        with self.assertRaises(ValueError): self.p.apply(self.root)
        self.assertEqual(before, self.snapshot())

    def test_symlink_target_refuses_before_writing_any_file(self):
        path = self.root / FILES[0]
        path.unlink()
        path.symlink_to(SOURCE / FILES[0])
        before = self.snapshot()
        with self.assertRaises(ValueError): self.p.apply(self.root)
        self.assertEqual(before, self.snapshot())

    def test_check_is_read_only(self):
        import contextlib
        import io
        before = self.snapshot()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.p.main([str(self.root), '--check']), 0)
        self.assertEqual(before, self.snapshot())

    def test_approval_notifier_preserves_request_id_without_changing_other_platform_metadata(self):
        self.p.apply(self.root)
        tree = ast.parse((self.root / FILES[1]).read_text())
        call = next(n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == 'send_exec_approval')
        expr = next(k.value for k in call.keywords if k.arg == 'metadata')
        ctx = SimpleNamespace(_status_thread_metadata={'thread_id': 'thread'})
        for enabled in (True, False):
            cls = type('Adapter', (), {'_WECOM_TEMPLATE_CARDS': enabled})
            result = eval(compile(ast.Expression(expr), '<metadata>', 'eval'), {'adapter': cls(), 'ctx': ctx, 'approval_data': {'request_id': 'req'}})
            self.assertEqual(result, {'thread_id': 'thread', '_wecom_approval_request_id': 'req'} if enabled else {'thread_id': 'thread'})
        self.assertEqual(ctx._status_thread_metadata, {'thread_id': 'thread'})


class CallbackTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        if importlib.util.find_spec('patch_hermes_wecom_cards') is None:
            return
        cls.temp = tempfile.TemporaryDirectory(prefix='.wecom-b3-test-', dir=WORKTREE)
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name) / 'hermes'
        shutil.copytree(SOURCE, cls.root, ignore=shutil.ignore_patterns('.git', '__pycache__', 'node_modules', 'venv', '.hermes-runtime'))
        importlib.import_module('patch_hermes_wecom_cards').apply(cls.root)
        sys.path.insert(0, str(cls.root))
        cls.module = importlib.import_module('plugins.platforms.wecom.adapter')
        cls.approval = importlib.import_module('tools.approval')

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, 'temp'):
            sys.path.remove(str(cls.root))
            # Avoid leaving imports pointing at a deleted fixture in combined suites.
            for name, module in list(sys.modules.items()):
                if str(getattr(module, '__file__', '')).startswith(str(cls.root) + '/'):
                    sys.modules.pop(name, None)
            cls.temp.cleanup()

    async def asyncSetUp(self):
        load_patcher(self)
        from gateway.config import PlatformConfig
        self.adapter = self.module.WeComAdapter(PlatformConfig(extra={'dm_policy': 'allowlist', 'allow_from': ['owner'], 'group_policy': 'open'}))
        self.sent, self.events = [], []
        self.owner_env = patch.dict(os.environ, {'ASSISTHUB_WECOM_OWNER_USERID': 'owner'})
        self.owner_env.start()
        self.addCleanup(self.owner_env.stop)
        self.start = time.monotonic()

        async def send_json(frame):
            self.sent.append((time.monotonic(), copy.deepcopy(frame)))
        self.adapter._ws = SimpleNamespace(closed=False, send_json=send_json)
        self.real_handle = self.adapter.handle_message
        async def receive(event):
            self.assertTrue(self.sent, 'must update card BEFORE injecting text')
            self.events.append(event)
        self.adapter.handle_message = receive

    def payload(self, key='ui:choose:eyJ4IjoxfQ', *, sender='owner', group=False, task='task', event_id='event'):
        return {'cmd': 'aibot_event_callback', 'headers': {'req_id': 'callback-req'}, 'body': {
            'msgid': event_id, 'chattype': 'group' if group else 'single', 'chatid': 'group-chat' if group else 'owner',
            'from': {'userid': sender}, 'msgtype': 'event', 'event': {'eventtype': 'template_card_event',
                'template_card_event': {'event_key': key, 'task_id': task}}}}

    async def dispatch(self, payload):
        await self.adapter._dispatch_payload(payload)
        # Await only in the test driver. The real WebSocket reader must return
        # while the independently tracked update/injection task is pending.
        tasks = tuple(self.adapter._wecom_card_tasks)
        if tasks:
            await asyncio.gather(*tasks)

    async def test_nested_callback_updates_under_five_seconds_then_injects_exact_text_and_session(self):
        await self.dispatch(self.payload(group=True))
        self.assertEqual(len(self.events), 1)
        frame = self.sent[0][1]
        self.assertEqual(frame['cmd'], 'aibot_respond_update_msg')
        self.assertEqual(frame['headers']['req_id'], 'callback-req')
        self.assertEqual(frame['body']['response_type'], 'update_template_card')
        self.assertEqual(frame['body']['template_card']['main_title']['title'], '已收到，结果见下一条')
        self.assertLess(self.sent[0][0] - self.start, 5)
        event = self.events[0]
        self.assertEqual(event.text, '/card button {"x":1}')
        self.assertEqual((event.source.chat_id, event.source.user_id, event.source.chat_type), ('group-chat', 'owner', 'group'))
        self.assertEqual(event.message_type, self.module.MessageType.COMMAND)

    async def test_injected_json_escapes_unicode_line_separators(self):
        from wecom_cards import encode_button_key
        value = {'text': 'a\u2028b\u2029c\u0085d'}
        await self.dispatch(self.payload(encode_button_key('ui', 'choose', value)))
        event = self.events[0]
        self.assertNotIn('\u2028', event.text)
        self.assertNotIn('\u2029', event.text)
        self.assertNotIn('\u0085', event.text)
        self.assertEqual(json.loads(event.text[len('/card button '):]), value)

    async def test_existing_share_button_values_round_trip_as_json(self):
        from adapters.share_intake.cards import proposals_card
        from wecom_cards import selection_card
        pset = {'snapshot_id': 's1', 'proposal_set_hash': 'h1', 'proposals': [
            {'proposal_id': 'p1', 'title': '加入日程', 'type': 'task', 'recommended': True}]}
        buttons = proposals_card(pset)['elements'][-1]['actions']
        for index, button in enumerate(buttons):
            value = button['value']
            raw = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
            token = base64.urlsafe_b64encode(raw.encode()).decode().rstrip('=')
            card = selection_card('选择', '详情', [{'text': '选择',
                'key': 'share:' + value['share_intake'] + ':' + token}], task_id=f'share-{index}')
            await self.dispatch(self.payload(card['button_list'][0]['key'], task=card['task_id']))
            self.assertEqual(self.events[-1].text, '/card button ' + raw)
            self.assertEqual(json.loads(self.events[-1].text[len('/card button '):]), value)

    async def test_frugal_json_round_trip_is_accepted_by_existing_ingress_and_travel(self):
        # Keep the original standalone B3 test command working without a
        # caller-supplied core PYTHONPATH; restore the search path immediately.
        with patch.object(sys, 'path', [str(WORKTREE / 'core'), *sys.path]):
            from assisthub_core.store import Store
            from assisthub_core.travel.service import TravelService
            from core.tests.test_travel_contracts import query, offer, NOW
            from core.tests.travel_fixture import travel_write
        from wecom_cards import selection_card
        with tempfile.TemporaryDirectory(prefix='.wecom-b3-test-', dir=WORKTREE) as tmp:
            store = Store(Path(tmp) / 'core.db', Path(tmp) / 'blobs')
            try:
                service = TravelService(store, 'owner', 'owner', clock=lambda: NOW, allow_synthetic=True)
                c = travel_write(service.call, 'start_comparison', {'query': query(), 'request_key': 'fixture'}, chat='owner')
                lease = service.call('lease_job', c)
                result = service.call('record_provider_result', dict(lease, provider_id='synthetic_ota_a', status='success', offers=[offer()]))
                service.call('finish_job', dict(lease, expected_revision=result['revision']))
                c = service.call('read_comparison', c)
                actions = service.call('create_actions', c)
                ref = next(iter(actions.values()))[1]['action_ref']  # promotions: read only
                value = {'frugal_action_ref': ref}
                raw = json.dumps(value, separators=(',', ':'))
                token = base64.urlsafe_b64encode(raw.encode()).decode().rstrip('=')
                card = selection_card('比价', '详情', [{'text': '优惠', 'key': 'frugal:promotions:' + token}], task_id='frugal')
                await self.dispatch(self.payload(card['button_list'][0]['key'], task=card['task_id']))
                self.assertEqual(len(self.events), 1)
                event = self.events[0]
                ingress = importlib.import_module('deploy.hermes.plugins.frugal_ingress')
                who = {'sender_id': 'owner', 'chat_id': 'owner', 'message_id': event.message_id}
                client = SimpleNamespace(travel=service.call)
                dispatched = []
                ctx = SimpleNamespace(dispatch_tool=lambda name, args: dispatched.append((name, args)) or 'accepted')
                # Exercise existing parsing/turn validation, without changing its
                # separate platform admission (still Feishu/Lark outside this scope).
                with patch.object(ingress, 'identity', return_value=who), patch.object(ingress, 'client', return_value=client), patch.object(ingress, 'session_value', return_value='default'):
                    answer = ingress.card_command(event.text[len('/card '):], ctx)
                self.assertEqual(answer, 'accepted')
                turn = service.call('read_turn', who)
                self.assertFalse(turn['blocked'])
                self.assertEqual(turn['action']['action_ref'], ref)
                self.assertEqual(dispatched[0][1], {'comparison_id': c['comparison_id'], 'view': 'promotions'})
            finally:
                store.close()

    async def test_nonowner_missing_owner_and_policy_denied_never_update_or_inject(self):
        self.adapter._allow_from.append('intruder')
        for namespace in ('approval', 'share', 'ui'):
            await self.dispatch(self.payload(f'{namespace}:choose:e30', sender='intruder'))
        with patch.dict(os.environ, {'ASSISTHUB_WECOM_OWNER_USERID': ''}):
            await self.dispatch(self.payload())
        self.adapter._dm_policy = 'disabled'
        await self.dispatch(self.payload())
        self.assertEqual(self.sent, [])
        self.assertEqual(self.events, [])

    async def test_unknown_and_future_namespaces_default_deny_nonowner_or_missing_owner(self):
        self.adapter._allow_from.append('intruder')
        for namespace in ('frugal', 'future', 'custom'):
            with self.subTest(namespace=namespace):
                await self.dispatch(self.payload(f'{namespace}:choose:e30', sender='intruder', group=True))
                with patch.dict(os.environ, {'ASSISTHUB_WECOM_OWNER_USERID': ''}):
                    await self.dispatch(self.payload(f'{namespace}:choose:e30'))
        self.assertEqual(self.sent, [])
        self.assertEqual(self.events, [])

    async def test_flat_event_shape_supported_and_duplicate_not_reinjected(self):
        data = self.payload()
        body = data['body']
        body['event_type'] = 'template_card_event'
        body['template_card_event'] = body.pop('event')['template_card_event']
        await self.dispatch(data)
        await self.dispatch(data)
        self.assertEqual(len(self.events), 1)

    async def test_bad_key_missing_identity_or_task_never_dispatches(self):
        variants = [self.payload('ui:choose:t\n/approve'), self.payload(task=''), self.payload(sender='')]
        no_req = self.payload(); no_req['headers'] = {}; variants.append(no_req)
        for data in variants: await self.dispatch(data)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.events, [])

    async def test_failed_update_never_executes_and_can_retry(self):
        original = self.adapter._send_json
        async def fail(frame): raise OSError('offline')
        self.adapter._send_json = fail
        await self.dispatch(self.payload())
        self.assertEqual(self.events, [])
        self.adapter._send_json = original
        await self.dispatch(self.payload())
        self.assertEqual(len(self.events), 1)

    async def test_production_update_timeout_is_strictly_below_five_seconds(self):
        self.assertGreater(self.module._WECOM_CARD_UPDATE_TIMEOUT, 0)
        self.assertLess(self.module._WECOM_CARD_UPDATE_TIMEOUT, 5)

    async def test_update_write_has_bounded_timeout_and_disconnected_event_still_works(self):
        async def stalled(frame): await asyncio.Future()
        self.adapter._send_json = stalled
        # Real wait_for with a tiny injected deadline; catches an unbounded write.
        with patch.object(self.module, '_WECOM_CARD_UPDATE_TIMEOUT', 0.01):
            await asyncio.wait_for(self.dispatch(self.payload()), timeout=0.5)
        self.assertEqual(self.events, [])
        self.adapter._running = True
        await self.dispatch({'cmd': 'aibot_event_callback', 'body': {'event_type': 'disconnected_event'}})
        self.assertFalse(self.adapter._running)

    async def test_slow_update_does_not_block_reader_and_injects_only_after_success(self):
        started, release = asyncio.Event(), asyncio.Event()
        original = self.adapter._send_json
        async def slow_update(frame):
            started.set()
            await release.wait()
            await original(frame)
        self.adapter._send_json = slow_update
        self.adapter._running = True
        reader = asyncio.create_task(self.adapter._dispatch_payload(self.payload()))
        try:
            await asyncio.wait_for(started.wait(), timeout=0.5)
            self.assertTrue(reader.done(), 'WebSocket read loop awaited the card update')
            self.assertEqual(self.sent, [])
            self.assertEqual(self.events, [])
            self.assertEqual(len(self.adapter._wecom_card_tasks), 1)
            # A competing click must not create a second update or action.
            await self.adapter._dispatch_payload(self.payload(event_id='duplicate'))
            self.assertEqual(len(self.adapter._wecom_card_tasks), 1)
            await self.adapter._dispatch_payload({'cmd': 'aibot_event_callback',
                'body': {'event_type': 'disconnected_event'}})
            self.assertFalse(self.adapter._running)
        finally:
            release.set()
            await reader
            tasks = tuple(self.adapter._wecom_card_tasks)
            if tasks:
                await asyncio.gather(*tasks)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.events[0].text, '/card button {"x":1}')

    async def send_approval(self, *, request='original', actions=None, description='test'):
        from gateway.platforms.base import ExecApprovalPrompt
        self.outbound = []
        async def request_send(cmd, body, timeout=15):
            self.outbound.append((cmd, body))
            return {'errcode': 0}
        self.adapter._send_request = request_send
        prompt = ExecApprovalPrompt(chat_id='owner', session_key='session', text='confirm', command='mock order',
            description=description, smart_denied=True, actions=actions or [('once', 'once', 'primary'), ('deny', 'deny', 'danger')],
            metadata={'_wecom_approval_request_id': request} if request else {})
        return await self.adapter._send_exec_approval_prompt(prompt)

    async def test_approval_sends_template_card_and_owner_click_resolves_only_original_request(self):
        result = await self.send_approval()
        self.assertTrue(result.success)
        cmd, body = self.outbound[0]
        self.assertEqual(cmd, 'aibot_send_msg')
        self.assertEqual(body['msgtype'], 'template_card')
        card = body['template_card']
        self.assertEqual([b['key'].split(':')[1] for b in card['button_list']], ['once', 'deny'])
        from tools.approval_gateway_wait import _ApprovalEntry
        first = _ApprovalEntry({'request_id': 'original'})
        next_one = _ApprovalEntry({'request_id': 'next'})
        self.approval._gateway_queues['session'] = [first, next_one]
        self.addCleanup(self.approval._gateway_queues.pop, 'session', None)
        self.adapter.handle_message = self.real_handle
        await self.dispatch(self.payload(card['button_list'][0]['key'], task=card['task_id']))
        self.assertEqual(first.result, 'once')
        self.assertTrue(first.event.is_set())
        self.assertFalse(next_one.event.is_set())
        await self.dispatch(self.payload(card['button_list'][1]['key'], task=card['task_id'], event_id='other-click'))
        self.assertFalse(next_one.event.is_set())

    async def test_long_approval_description_is_sent_before_card_without_loss(self):
        detail = '操作原因：' + '详细内容' * 20
        result = await self.send_approval(description=detail)
        self.assertTrue(result.success)
        self.assertEqual([body['msgtype'] for _cmd, body in self.outbound], ['text', 'template_card'])
        self.assertIn(detail, self.outbound[0][1]['text']['content'])
        self.assertIn('详情见上一条', self.outbound[1][1]['template_card']['sub_title_text'])

    async def test_expired_approval_updates_terminal_expired_without_injecting_or_resolving_next(self):
        await self.send_approval()
        card = self.outbound[0][1]['template_card']
        from tools.approval_gateway_wait import _ApprovalEntry
        later = _ApprovalEntry({'request_id': 'later'})
        self.approval._gateway_queues['session'] = [later]
        self.addCleanup(self.approval._gateway_queues.pop, 'session', None)
        await self.dispatch(self.payload(card['button_list'][0]['key'], task=card['task_id']))
        self.assertEqual(self.sent[0][1]['body']['template_card']['main_title']['title'], '已过期')
        self.assertEqual(self.events, [])
        self.assertFalse(later.event.is_set())
        self.assertNotIn(card['task_id'], self.adapter._wecom_approval_cards)

    async def test_approval_send_uses_existing_control_lane_rate_limiter(self):
        self.assertTrue((await self.send_approval()).success)
        self.assertEqual(self.adapter._get_token_usage('owner')['normal'], 1.0)

    async def test_profile_scoped_missing_owner_never_inherits_default_owner(self):
        from agent import secret_scope
        previous = secret_scope.is_multiplex_active()
        secret_scope.set_multiplex_active(True)
        token = secret_scope.set_secret_scope({'OTHER': 'present'})
        try:
            await self.dispatch(self.payload())
        finally:
            secret_scope.reset_secret_scope(token)
            secret_scope.set_multiplex_active(previous)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.events, [])

    async def test_noncard_message_still_routes_to_original_intake(self):
        received = []
        async def on_message(payload): received.append(payload)
        self.adapter._on_message = on_message
        data = {'cmd': 'aibot_msg_callback', 'body': {'msgtype': 'text'}}
        await self.dispatch(data)
        self.assertEqual(received, [data])

    async def test_stale_or_forged_approval_fails_closed_and_missing_request_cannot_send(self):
        self.assertFalse((await self.send_approval(request='')).success)
        await self.send_approval()
        card = self.outbound[0][1]['template_card']
        key = card['button_list'][0]['key']
        for bad, task in ((key.replace(':once:', ':always:'), card['task_id']), (key, 'other-task'), ('approval:once:unknown', 'unknown')):
            await self.dispatch(self.payload(bad, task=task))
        self.assertEqual(self.sent, [])
        self.assertEqual(self.events, [])
        from tools.approval_gateway_wait import _ApprovalEntry
        future = _ApprovalEntry({'request_id': 'next'})
        self.approval._gateway_queues['session'] = [future]
        self.addCleanup(self.approval._gateway_queues.pop, 'session', None)
        self.adapter.handle_message = self.real_handle
        await self.dispatch(self.payload(key, task=card['task_id']))
        self.assertFalse(future.event.is_set())


if __name__ == '__main__': unittest.main()
