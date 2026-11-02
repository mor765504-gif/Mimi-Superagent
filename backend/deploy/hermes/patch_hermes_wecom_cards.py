"""Offline, idempotent patch for the audited Hermes WeCom WebSocket adapter.

Usage: python patch_hermes_wecom_cards.py HERMES_COPY [--check]
No defaults to runtime, no network, no restart. Preflight all anchors and compile
all generated Python before writing. Unknown/partial installations fail closed.
The sibling wecom_cards.py is packaged beside the target adapter.
"""
from __future__ import annotations

import argparse
from pathlib import Path

MARK = '# assisthub-wecom-cards-v1'
ADAPTER = 'plugins/platforms/wecom/adapter.py'
RUNNER = 'gateway/run_turn_runner.py'
HELPER = 'plugins/platforms/wecom/assisthub_cards.py'

IMPORT = '''# assisthub-wecom-cards-v1
from plugins.platforms.wecom.assisthub_cards import (
    approval_card as _wecom_approval_card,
    selection_card as _wecom_selection_card,
    parse_button_key as _wecom_parse_button_key,
)
_WECOM_CARD_UPDATE_TIMEOUT = 4.0
_WECOM_CARD_PUBLIC_NAMESPACES = frozenset()

'''
INIT = '''        self._wecom_approval_cards = {}
        self._wecom_card_claims = {}
        self._wecom_card_tasks = set()
'''
CANCEL = '''        for task in list(self._wecom_card_tasks):
            task.cancel()
        if self._wecom_card_tasks:
            await asyncio.gather(*self._wecom_card_tasks, return_exceptions=True)
        self._wecom_card_tasks.clear()
        self._wecom_approval_cards.clear()
        self._wecom_card_claims.clear()
'''
DISPATCH = '''            if await self._handle_wecom_template_card(payload):
                return
'''
METHODS = '''    _WECOM_TEMPLATE_CARDS = True

    async def _send_exec_approval_prompt(self, prompt):
        # Request identity is supplied by the notifier, never inferred from the
        # current FIFO head (a stale card must not approve a later request).
        owner = _get_scoped_secret("ASSISTHUB_WECOM_OWNER_USERID", "").strip()
        request_id = (prompt.metadata or {}).get("_wecom_approval_request_id")
        if not owner or prompt.chat_id != owner or not request_id:
            return SendResult(success=False, error="WeCom owner DM and approval request id required")
        token = uuid.uuid4().hex
        state = dict(chat_id=prompt.chat_id, session_key=prompt.session_key,
                     request_id=request_id, choices=set(prompt.choices))
        try:
            rendered = _wecom_approval_card(prompt.command, prompt.description, prompt.actions, token=token)
            companion, card = rendered if isinstance(rendered, tuple) else ('', rendered)
            bounded_put(self._wecom_approval_cards, token, state, DEDUP_MAX_SIZE)
            if companion:
                response = await self._enqueue_chat_send(prompt.chat_id, lambda: self._send_request(
                    APP_CMD_SEND, dict(chatid=prompt.chat_id, chat_type=1, msgtype="text",
                                       text={"content": companion})), is_control=True)
                if response.get("errcode", 0) not in (0, None):
                    raise RuntimeError("WeCom approval detail send rejected")
            response = await self._enqueue_chat_send(prompt.chat_id, lambda: self._send_request(
                APP_CMD_SEND, dict(chatid=prompt.chat_id, chat_type=1,
                                   msgtype="template_card", template_card=card)), is_control=True)
            if response.get("errcode", 0) not in (0, None):
                raise RuntimeError("WeCom template card send rejected")
            return SendResult(success=True, message_id=token, raw_response=response)
        except Exception:
            self._wecom_approval_cards.pop(token, None)
            return SendResult(success=False, error="WeCom approval card send failed")

    async def _handle_wecom_template_card(self, payload):
        body = payload.get("body")
        if not isinstance(body, dict):
            return False
        event = body.get("event") if isinstance(body.get("event"), dict) else body
        event_type = event.get("eventtype") or event.get("event_type")
        if event_type != "template_card_event":
            return False
        detail = event.get("template_card_event")
        if not isinstance(detail, dict):
            return True
        key, task_id = detail.get("event_key"), detail.get("task_id")
        try:
            namespace, action, value = _wecom_parse_button_key(key)
            # Also validates task_id and the update card's field budgets.
            processing = _wecom_selection_card("已收到，结果见下一条", "结果将通过下一条消息发送。", [
                {"text": "已收到", "key": key, "style": 2}], task_id=task_id)
        except (ValueError, TypeError, KeyError):
            return True
        sender = body.get("from") if isinstance(body.get("from"), dict) else {}
        user_id = sender.get("userid")
        chat_id = body.get("chatid") or user_id
        req_id = self._payload_req_id(payload)
        if not isinstance(user_id, str) or not user_id or not isinstance(chat_id, str) or not chat_id or not req_id:
            return True
        owner = _get_scoped_secret("ASSISTHUB_WECOM_OWNER_USERID", "").strip()
        if namespace not in _WECOM_CARD_PUBLIC_NAMESPACES and (not owner or user_id != owner):
            return True
        is_group = str(body.get("chattype") or "").lower() == "group"
        if not self._admit_inbound(is_group, chat_id, user_id):
            return True
        state = None
        if namespace == "approval":
            token = value.get("token")
            if not isinstance(token, str) or value.get("approval") != action:
                return True
            state = self._wecom_approval_cards.get(token)
            if (not state or state["chat_id"] != chat_id or token != task_id
                    or action not in state["choices"] or is_group):
                return True
        # Claim the whole card so competing buttons cannot both execute. The
        # business handlers retain durable ownership/hash/idempotency checks.
        claim = (chat_id, user_id, task_id)
        now = time.monotonic()
        self._wecom_card_claims = {k: ts for k, ts in self._wecom_card_claims.items() if now - ts < 86400}
        if claim in self._wecom_card_claims:
            return True
        bounded_put(self._wecom_card_claims, claim, now, DEDUP_MAX_SIZE)
        async def update_then_inject():
            # The WebSocket reader must keep receiving while the update write
            # is pending. A failed update must never dispatch the action.
            terminal_card = processing
            expired = False
            if state is not None:
                from tools.approval import list_gateway_approvals
                expired = not any(p.get("request_id") == state["request_id"]
                                  for p in list_gateway_approvals(state["session_key"]))
                if expired:
                    terminal_card = _wecom_selection_card("已过期", "请重新发起操作。", [
                        {"text": "已过期", "key": key, "style": 2}], task_id=task_id)
            try:
                # Do NOT await _send_reply_request here: the reader itself must be
                # free to receive its ACK. Bound the actual write below five seconds.
                await asyncio.wait_for(self._send_json({
                    "cmd": "aibot_respond_update_msg", "headers": {"req_id": req_id},
                    "body": {"response_type": "update_template_card", "template_card": terminal_card},
                }), timeout=_WECOM_CARD_UPDATE_TIMEOUT)
            except Exception:
                self._wecom_card_claims.pop(claim, None)
                logger.warning("WeCom card processing update failed; action withheld")
                return
            if expired:
                self._wecom_approval_cards.pop(token, None)
                return
            source = self.build_source(chat_id=chat_id, chat_type="group" if is_group else "dm",
                                       user_id=user_id, user_name=user_id, message_id=str(body.get("msgid") or req_id))
            inbound = MessageEvent(text="/card button " + json.dumps(value, ensure_ascii=True, separators=(",", ":")), message_type=MessageType.COMMAND,
                source=source, raw_message=payload, message_id=str(body.get("msgid") or req_id),
                timestamp=datetime.now(tz=timezone.utc))
            # Process-local reference, never accepted from serialized inbound text.
            if state is not None:
                inbound._wecom_approval = (token, action, state)
            await self.handle_message(inbound)
        task = asyncio.create_task(update_then_inject())
        self._wecom_card_tasks.add(task)
        task.add_done_callback(self._wecom_card_action_done)
        return True

    def _wecom_card_action_done(self, task):
        self._wecom_card_tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error("WeCom card inbound dispatch failed; reconciliation required")

    async def handle_message(self, event):
        approval = getattr(event, "_wecom_approval", None)
        if approval is not None:
            token, choice, state = approval
            # Consume before resolution; duplicate events cannot approve FIFO.
            if self._wecom_approval_cards.get(token) is not state:
                return
            self._wecom_approval_cards.pop(token)
            from tools.approval import resolve_gateway_approval
            resolved = resolve_gateway_approval(state["session_key"], choice, request_id=state["request_id"])
            if not resolved:
                logger.info("WeCom approval expired; no pending action resolved")
            return
        await super().handle_message(event)

'''

RUNNER_OLD = 'description=desc, metadata=ctx._status_thread_metadata, **flags,'
RUNNER_NEW = '''description=desc, metadata=(
                            dict(ctx._status_thread_metadata or {},
                                 _wecom_approval_request_id=approval_data.get("request_id"))
                            if getattr(type(adapter), "_WECOM_TEMPLATE_CARDS", False)
                            else ctx._status_thread_metadata), **flags,  # assisthub-wecom-cards-v1'''

EDITS = {
    ADAPTER: [
        ('logger = logging.getLogger(__name__)\n', IMPORT + 'logger = logging.getLogger(__name__)\n'),
        ('        self._bot_id = _setting("bot_id", env="WECOM_BOT_ID")\n', INIT + '        self._bot_id = _setting("bot_id", env="WECOM_BOT_ID")\n'),
        ('    async def disconnect(self) -> None:\n', '    async def disconnect(self) -> None:\n' + CANCEL),
        ('        elif cmd == APP_CMD_EVENT_CALLBACK:\n', '        elif cmd == APP_CMD_EVENT_CALLBACK:\n' + DISPATCH),
        ('    def _fail_pending_responses(self, exc: Exception) -> None:\n', METHODS + '    def _fail_pending_responses(self, exc: Exception) -> None:\n'),
    ],
    RUNNER: [(RUNNER_OLD, RUNNER_NEW)],
}


def _safe(root, rel):
    path = root / rel
    if root.is_symlink() or any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('symlink_target_refused')
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError('path_escape_refused')
    return path


def plan(root):
    root = Path(root).absolute()
    planned = {}
    for rel, edits in EDITS.items():
        path = _safe(root, rel)
        text = path.read_text()
        if MARK in text:
            if not all(text.count(new) == 1 for _, new in edits):
                raise ValueError(f'partial_or_changed_patch: {rel}')
        else:
            for old, new in edits:
                if text.count(old) != 1:
                    raise ValueError(f'anchor_not_found_once: {rel}: {old[:80]}')
                text = text.replace(old, new, 1)
        compile(text, rel, 'exec')
        if text != path.read_text():
            planned[rel] = text
    helper = _safe(root, HELPER)
    source = Path(__file__).with_name('wecom_cards.py').read_text()
    compile(source, HELPER, 'exec')
    if helper.exists() and helper.read_text() != source:
        raise ValueError('existing_card_helper_differs')
    if not helper.exists():
        planned[HELPER] = source
    return planned


def apply(root):
    root = Path(root).absolute()
    changes = plan(root)
    for rel, text in changes.items():
        _safe(root, rel).write_text(text)
    return tuple(changes)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('--check', action='store_true', help='preflight without writing')
    args = parser.parse_args(argv)
    try:
        changes = plan(args.root) if args.check else apply(args.root)
    except (ValueError, OSError, SyntaxError) as exc:
        parser.exit(1, f'WeCom cards patch refused: {exc}\n')
    print(('would patch: ' if args.check else 'patched: ') + (', '.join(changes) or 'already current'))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
