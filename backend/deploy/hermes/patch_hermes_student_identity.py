#!/usr/bin/env python3
"""Offline, pin-bound Student terminal installer; never activate or restart Hermes.

Four file replacements are NOT atomic. All sources are validated first and verified
backups precede writes. Any partial failure leaves activation HOLD; --rollback is
explicit and refuses drift. --check writes nothing. Only c075 or exact stop-v3/v4
composition is accepted. This release is for private copied test roots only.
WeCom adapter input is separately pinned to the 2026-10-17 read-only snapshot;
--platform wecom selects it instead of Feishu. The exact snapshot's Feishu UI
composition in run_turn is also accepted and preserved; other drift is refused.
"""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile

MARKER='assisthub-student-identity-v1'
PIN='c07501ec411b5364e5b12b7258c25a6a4c758545'
BLOBS={'plugins/platforms/feishu/adapter.py':'05e8d541c79e442188922f8979029b641c722350',
       'gateway/run_inbound.py':'614434de50bc56ef799280468c7143d55101386a',
       'gateway/run_busy.py':'aecd7b234727802389771c82c5eb7bbcb7d76ffd',
       'gateway/run_turn.py':'a6ded88d346880454ffb258aa2af77fc19d7cb41'}
WECOM_TARGET='plugins/platforms/wecom/adapter.py'
WECOM_BLOB='98a1a753f6077b9b2d48d0173a70dd2d76e5a62d'
SNAPSHOT_TURN_BLOB='23eb0d3eb5c2b50ae5aa05e7595d222a9984a4a4'
HERE=Path(__file__).resolve().parent
# Callback bytes are audited without importing a second school plugin/registry.
SCHOOL_PLUGIN_SHA256='d041b0184ef51b7f6e5df33a5b1949b4ce03a96ac73fd2cd9a4e2885783dd0a9'
PREVIOUS_308_SCHOOL_PLUGIN_SHA256='2e407a45a0724293ac528d493f91487d7bbe8d848370ce6439faba3729af8a67'
PREVIOUS_CURRENT_SCHOOL_PLUGIN_SHA256='90a2218cbd4c29230840da91cd93f5935a18094cb3cd507c31286a6261101bef'
PREVIOUS_ASR_SCHOOL_PLUGIN_SHA256='fe5b514456560a3be79c1d0c2639f4bd4beed08893d17b860d823487a5558d8f'
LEGACY_SCHOOL_PLUGIN_SHA256='e96ba0f99742111705e1dc989c8774abd37e80bf21631aeaef34035413d57874'
# Exact (callback hash, command gate) pairs emitted by historical installers.
# Each pair is one version's output, never a hash x command-set combination.
HISTORICAL_SCHOOL_PLUGIN_SHA256=(
    (LEGACY_SCHOOL_PLUGIN_SHA256,'STUDENT_COMMANDS'),  # 955bae89a, pre-B6
    ('631444ee9df75ea394b74ff18b41dcae1a69ee83c3801d3c818a0b034105927a','STUDENT_COMMANDS'),  # 52f126077, #301
    ('edcb726bd3a33cfe47a32997a8dc11e91bc50aec4b23ee8677e373db06afcc78','STUDENT_NATIVE_COMMANDS'),  # f89cb0d6e, B07
    ('be88bcc94c17ca1ea2705ca2f0673e23cbbcdbc8b5061bb765c02e2d5c392da4','STUDENT_NATIVE_COMMANDS'))  # 7e3d588, main after #326
BACKUP='.assisthub-student-identity-v1-backup'


def audit_school_plugin(distribution):
    """Bind this patch to exactly audited plugin bytes, never infer a new hash.

    B07 owns the plugin. Its final delta requires a deliberate B15 hash update
    and installed callback acceptance; old bytes are not a final vNext receipt.
    """
    path = _path(Path(distribution), 'plugins/school_ingress/__init__.py')
    if hashlib.sha256(path.read_bytes()).hexdigest() != SCHOOL_PLUGIN_SHA256:
        raise ValueError('student_school_plugin_audit_mismatch')

FEISHU_HELPERS='''
    # assisthub-student-identity-v1: one gate owns enqueue, timer pop and barrier dispatch.
    def _student_text_gate(self, key):
        gates = getattr(self, "_student_text_gates", None)
        if gates is None:
            gates = self._student_text_gates = {}
        return gates.setdefault(key, asyncio.Lock())

    @staticmethod
    def _student_text_boundary(event):
        return isinstance(event.text, str) and event.text.startswith(("student ", "/student ", "school select ", "school cancel ", "school process "))

    async def _student_flush_text_locked(self, key):
        event = self._pop_text_batch(key)
        if event is not None:
            await self._dispatch_text_batch(event)

    async def _enqueue_text_event(self, event):
        key = self._text_batch_key(event)
        async with self._student_text_gate(key):
            if self._student_text_boundary(event):
                # Do not cancel an already-popped timer/dispatch; its gate finishes first.
                await self._student_flush_text_locked(key)
                await self._handle_message_with_guards(event)
                return
            await self._student_enqueue_text_locked(event)

    async def _flush_text_batch_now(self, key):
        async with self._student_text_gate(key):
            await self._student_flush_text_locked(key)

    async def _student_timer_flush(self, key, owner):
        async with self._student_text_gate(key):
            current = self._pending_text_batch_tasks.get(key)
            if current is not None and current is not owner:
                return
            if current is owner:
                self._pending_text_batch_tasks.pop(key, None)
            await self._student_flush_text_locked(key)

    async def _flush_text_batch(self, key):
        owner = asyncio.current_task()
        try:
            await asyncio.sleep(self._text_batch_delay_for(self._pending_text_batches.get(key)))
            # The child retains the gate even if a superseded timer is cancelled after pop.
            await asyncio.shield(self._student_timer_flush(key, owner))
        except asyncio.CancelledError:
            pass
        finally:
            if self._pending_text_batch_tasks.get(key) is owner:
                self._pending_text_batch_tasks.pop(key, None)

'''

# WeCom delegates ordinary batching to the synchronous base implementation and
# dispatches through handle_message (it has no Feishu per-chat guard wrapper).
WECOM_HELPERS=FEISHU_HELPERS.replace('await self._handle_message_with_guards(event)',
                                    'await self.handle_message(event)')

INBOUND_HELPERS='''
    # assisthub-student-identity-v1: admitted terminal, never a model or generic hook fallback.
    @staticmethod
    def _hm_student_boundary(event, normal=False):
        text = getattr(event, "text", None)
        return isinstance(text, str) and text.startswith("student " if normal else ("student ", "/student "))

    @staticmethod
    def _hm_student_reply(state):
        return {"completed": "Student completed.", "refused": "Student refused; no business effect.",
                "unknown": "Student unknown; original claim retained; no automatic retry.",
                "queued": "Student queued as the original event; not completed."}[state]

    @staticmethod
    def _hm_student_arguments_valid(operation, args):
        if operation != "import_student_ics":
            return True  # Existing broker validator owns the other exact schemas.
        import re
        return (isinstance(args, dict) and set(args) == {"input_selector"} and
                isinstance(args["input_selector"], str) and
                re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", args["input_selector"]) is not None)

    @staticmethod
    def _hm_student_receipt_state(receipt):
        if not isinstance(receipt, dict):
            raise ValueError("student_terminal_receipt_invalid")
        status = receipt.get("status")
        # A partial receipt can contain durable effects, even if applied is false.
        if status in ("partial", "unknown", "failed", "unavailable"):
            return "unknown"
        if status not in (None, "ok", "unchanged", "stale"):
            raise ValueError("student_terminal_status_unsupported")
        return "refused" if receipt.get("applied") is False else "completed"

    def _hm_student_blocked(self, event, source, key):
        from gateway.run import _AGENT_PENDING_SENTINEL
        if (getattr(event, "internal", False) or event.allow_gateway_control is not True or
                event.source is not source or not isinstance(event.message_id, str) or not event.message_id or
                source.message_id != event.message_id or event.media_urls or event.media_types or
                getattr(self, "_draining", False) or getattr(self, "_external_drain_active", False) or
                key in getattr(self, "_student_unknown_sessions", ())):
            return True
        try:
            from agent.estop import paused_reply
            if paused_reply() is not None:
                return True
        except Exception:
            return True
        state = self._peek_session_state(key)
        if state is not None and state.turn.agent is _AGENT_PENDING_SENTINEL:
            return True
        return False

    async def _hm_student_bound_callback(self, event, source, key):
        import hashlib
        import inspect
        import sys
        from pathlib import Path
        from types import SimpleNamespace
        from adapters.secretary_school.school_commands import parse_command, STUDENT_NATIVE_COMMANDS
        from adapters.secretary_school.turn_auth import canonical
        parsed = parse_command(event.text)
        if (parsed is None or parsed[0] not in STUDENT_NATIVE_COMMANDS or
                not self._hm_student_arguments_valid(parsed[0], parsed[1])):
            return self._hm_student_reply("refused"), "refused"
        try:
            from hermes_cli.plugins import iter_hook_callbacks
            candidates = []
            for callback in iter_hook_callbacks("pre_command"):
                module = sys.modules.get(getattr(callback, "__module__", ""))
                origin = Path(getattr(module, "__file__", ""))
                if origin.parts[-3:] == ("plugins", "school_ingress", "__init__.py"):
                    candidates.append((callback, module, origin))
            if len(candidates) != 1:
                raise ValueError("unique_loaded_school_callback_required")
            callback, module, origin = candidates[0]
            if (origin.is_symlink() or not origin.is_file() or
                    hashlib.sha256(origin.read_bytes()).hexdigest() != "SCHOOL_HASH_PENDING" or
                    callback is not getattr(module, "pre_command", None) or
                    not inspect.iscoroutinefunction(callback) or callback.__name__ != "pre_command" or
                    Path(callback.__code__.co_filename).resolve() != origin.resolve()):
                raise ValueError("audited_school_callback_required")
            from gateway.session_identity import identity_of
            identity = identity_of(source)
            if identity is None or identity.runtime_profile != "school" or source.profile != "school":
                raise ValueError("canonical_school_identity_required")
            expected_binding = (source.user_id, source.chat_id, "secretary-school", event.message_id, event.text,
                                source.platform.value, source.message_id, identity.runtime_profile)
        except Exception:
            return self._hm_student_reply("refused"), "refused"
        try:
            tokens = self._set_session_env(SimpleNamespace(source=source, session_key=key))
        except Exception:
            return self._hm_student_reply("refused"), "refused"
        try:
            # Only this actually loaded async callback; no broadcast, import or fail-open dispatcher.
            outcome = await asyncio.wait_for(callback(surface="gateway", command="student",
                native_student_event=event, native_student_admitted=True), timeout=2.5)
            if (type(outcome) is not getattr(module, "StudentTerminalOutcome", None) or
                    outcome.operation != parsed[0] or outcome.args_json != canonical(parsed[1]).decode() or
                    outcome.event_binding != expected_binding or outcome.state not in ("completed", "refused", "unknown")):
                raise ValueError("student_terminal_binding_mismatch")
            if outcome.receipt is not None:
                from adapters.secretary_school.broker import _validate_student_response
                _validate_student_response(parsed[0], parsed[1], outcome.receipt)
                expected = self._hm_student_receipt_state(outcome.receipt)
                if outcome.state != expected:
                    raise ValueError("student_terminal_receipt_mismatch")
            elif outcome.state == "completed":
                raise ValueError("student_terminal_receipt_required")
            state = outcome.state
        except (Exception, asyncio.CancelledError):
            # Cancellation cannot establish that a broker/server effect was undone.
            state = "unknown"
        finally:
            with suppress(Exception):
                self._clear_session_env(tokens)
        if state == "unknown":
            # Freeze the SAME original claim even when a late callback/receipt completes.
            # Replacing the provisional cell prevents the callback's identity-CAS from
            # upgrading an outcome that native dispatch already reported as unknown.
            with module._events_lock:
                original_key = expected_binding[:4]
                previous = module._results.get(original_key)
                if (type(previous) is module.StudentTerminalOutcome and
                        previous.event_binding == expected_binding and previous.operation == parsed[0] and
                        previous.args_json == canonical(parsed[1]).decode()):
                    module._results[original_key] = module.StudentTerminalOutcome(
                        "unknown", parsed[0], canonical(parsed[1]).decode(), expected_binding)
            unknown = getattr(self, "_student_unknown_sessions", None)
            if unknown is None:
                unknown = self._student_unknown_sessions = set()
            unknown.add(key)
        return self._hm_student_reply(state), state

    async def _hm_student_terminal_dispatch(self, event, source):
        key = self._session_key_for_source(source)
        async def isolated():
            # No clearing/reset in the parent task: native session ContextVars are not nest-restoring.
            return await self._hm_student_bound_callback(event, source, key)
        return await asyncio.create_task(isolated())

    async def _hm_student_route(self, event, source):
        key = self._session_key_for_source(source)
        # An unknown original can be read from its claim; new Student effects stay blocked.
        unknown = key in getattr(self, "_student_unknown_sessions", ())
        if unknown:
            try:
                from hermes_cli.plugins import iter_hook_callbacks
                callbacks = iter_hook_callbacks("pre_command")
                import sys
                original = [sys.modules.get(getattr(cb, "__module__", "")) for cb in callbacks]
                # No callback invoked here: dispatch still audits it and validates the exact binding.
                cached = any(getattr(mod, "_results", {}).get((source.user_id, source.chat_id, "secretary-school", event.message_id))
                             is not None for mod in original if mod is not None)
            except Exception:
                cached = False
            if not cached:
                return self._hm_student_reply("refused")
        if not unknown and self._hm_student_blocked(event, source, key):
            return self._hm_student_reply("refused")
        adapter = self._delivery_adapter_for(source)
        if not unknown and self._is_session_running(key):
            state = self._peek_session_state(key)
            if (self._effective_busy_input_mode(source) != "queue" or state is None or state.turn.agent is None or
                    adapter is None or not isinstance(getattr(adapter, "_pending_messages", None), dict) or
                    self._queue_depth(key, adapter=adapter) >= self._BUSY_QUEUE_MAX_PENDING):
                return self._hm_student_reply("refused")
            self._queue_or_replace_pending_event(key, event)
            return self._hm_student_reply("queued") if event._gateway_accepted is True else self._hm_student_reply("refused")
        if not unknown and adapter is not None and self._queue_depth(key, adapter=adapter):
            return self._hm_student_reply("refused")
        reply, _state = await self._hm_student_terminal_dispatch(event, source)
        return reply

'''

TURN_HELPERS='''
    # assisthub-student-identity-v1: FIFO originals are re-admitted in isolated tasks.
    async def _run_student_queued_event(self, event, expected_key):
        async def isolated():
            admitted = await self._hm_admit_event(event)
            if admitted is None or admitted[0] is not event or admitted[2]:
                return self._hm_student_reply("refused"), "refused"
            original, source, _internal = admitted
            key = self._session_key_for_source(source)
            if (key != expected_key or self._effective_busy_input_mode(source) != "queue" or
                    self._hm_estop_gate(original, source, False) is not None or
                    self._hm_student_blocked(original, source, key)):
                return self._hm_student_reply("refused"), "refused"
            return await self._hm_student_terminal_dispatch(original, source)
        try:
            return await asyncio.create_task(isolated())
        except (Exception, asyncio.CancelledError):
            return self._hm_student_reply("unknown"), "unknown"

    async def _run_student_queued_chain(self, turn_ctx, adapter, event, response, result, stream_task):
        # Use native parent-delivery bookkeeping; skip it only after this invocation performed it.
        if not result.get("interrupted") and not result.get("_student_parent_delivery_done"):
            await self._run_agent_deliver_first_response(turn_ctx, adapter, response, result, stream_task)
        result = dict(result, _student_parent_delivery_done=True)
        key = turn_ctx.session_key
        while event is not None and self._hm_student_boundary(event, normal=True):
            reply, state = await self._run_student_queued_event(event, key)
            try:
                await self._send_busy_reply(event, adapter, reply)
            except Exception:
                # A refused send is not evidence of business failure/success; no Student resend.
                pass
            if state == "unknown":
                unknown = getattr(self, "_student_unknown_sessions", None)
                if unknown is None:
                    unknown = self._student_unknown_sessions = set()
                unknown.add(key)
                # Already promoted later ordinary head/overflow remain intact, without a completion claim.
                return result
            event, pending = await self._run_agent_drain_pending(result, adapter, turn_ctx.source, key)
        if event is not None or pending:
            return await self._run_agent_queued_followup(turn_ctx, adapter, pending, event, response, result, stream_task)
        return result

'''


def _stop_reference():
    from types import SimpleNamespace
    namespace={'__name__':'assisthub_student_stop_reference'}
    path=HERE/'patch_hermes_school_stop.py'
    # Compile the read-only reference directly: even --check must not write a pyc.
    exec(compile(path.read_text(),str(path),'exec'),namespace)
    return SimpleNamespace(**namespace)


def _once(source,old,new):
    if source.count(old)!=1:raise ValueError('student_exact_anchor_required')
    return source.replace(old,new,1)


def _method(source,class_name,name):
    cls=next(node for node in ast.parse(source).body if isinstance(node,ast.ClassDef) and node.name==class_name)
    node=next(node for node in cls.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name==name)
    return ast.get_source_segment(source,node)


def _edits(relative,original):
    if relative==WECOM_TARGET:
        enqueue=_method(original,'WeComAdapter','_enqueue_text_event')
        moved=enqueue.replace('def _enqueue_text_event(', 'async def _student_enqueue_text_locked(',1)
        cls='class WeComAdapter(WeComStreamMixin, WeComMediaMixin, ChatSendQueueMixin, OwnAccessPolicyMixin, BasePlatformAdapter):\n'
        anchor='        # Only plain text is batched, EXCEPT attachment-only messages, which are held so the\n'
        return [(cls,cls+WECOM_HELPERS),(enqueue,moved),
                ('            self._enqueue_text_event(event)\n','            await self._enqueue_text_event(event)\n'),
                (anchor,'        if self._student_text_boundary(event):\n            await self._enqueue_text_event(event)\n            return\n'+anchor)]
    if relative=='plugins/platforms/feishu/adapter.py':
        enqueue=_method(original,'FeishuAdapter','_enqueue_text_event')
        moved=enqueue.replace('async def _enqueue_text_event(', 'async def _student_enqueue_text_locked(',1).replace(
            'await self._flush_text_batch_now(key)','await self._student_flush_text_locked(key)')
        anchor='        if event.message_type == MessageType.TEXT and not event.is_command():\n'
        return [('class FeishuAdapter(BasePlatformAdapter):\n','class FeishuAdapter(BasePlatformAdapter):\n'+FEISHU_HELPERS),
                (enqueue,moved),(anchor,'        if self._student_text_boundary(event):\n            await self._enqueue_text_event(event)\n            return\n'+anchor)]
    if relative=='gateway/run_inbound.py':
        anchor='        _quick_key = self._session_key_for_source(source)\n        _reply = await self._hm_pending_reply_intercepts(event, source, _quick_key)\n'
        merge='        if adapter:\n            merge_pending_message_event(adapter._pending_messages, _quick_key, event, merge_text=merge_text)\n'
        busy='        _handled, _result = await self._hm_busy_slash_or_photo(event, source, _quick_key)\n'
        return [('class GatewayInboundMixin:\n','class GatewayInboundMixin:\n'+INBOUND_HELPERS.replace('SCHOOL_HASH_PENDING',SCHOOL_PLUGIN_SHA256)),
                (anchor,'        if self._hm_student_boundary(event, normal=True):\n            return await self._hm_student_route(event, source)\n\n'+anchor),
                (merge,'        if adapter:\n            existing = adapter._pending_messages.get(_quick_key)\n            if self._hm_student_boundary(event) or self._hm_student_boundary(existing):\n                self._queue_or_replace_pending_event(_quick_key, event)\n                return\n            merge_pending_message_event(adapter._pending_messages, _quick_key, event, merge_text=merge_text)\n'),
                (busy,'        if self._hm_student_boundary(event, normal=True):\n            return await self._hm_student_route(event, source)\n'+busy)]
    if relative=='gateway/run_busy.py':
        anchor='            same_security_context\n            and MessageType.PHOTO in merge_types\n'
        return [('class GatewayBusySessionMixin:\n','class GatewayBusySessionMixin:\n    # '+MARKER+': Student boundaries never merge into photo/text heads.\n'),
                (anchor,'            same_security_context\n            and not self._hm_student_boundary(existing)\n            and not self._hm_student_boundary(event)\n            and MessageType.PHOTO in merge_types\n')]
    if relative=='gateway/run_turn.py':
        cls='class GatewayTurnMixin:\n'
        followup='        from gateway.run import _preserve_queued_followup_history_offset\n'
        interrupt='        _peek_event = adapter._pending_messages.get(session_key)\n        pending_text = None\n'
        drain='        pending_event = None\n        pending = None\n        if result and adapter and session_key:\n'
        early='            elif pending_event:\n                # Transcribe audio BEFORE it becomes the next user turn (real transcript, not a path).\n'
        parent='        if not result.get("interrupted"):\n            await self._run_agent_deliver_first_response(turn_ctx, adapter, response, result, stream_task)\n'
        return [(cls,cls+TURN_HELPERS),(followup,followup+
                '        if pending_event is None and isinstance(pending, str) and pending.startswith("student "):\n'
                '            # No original native event: do not reconstruct identity or enter AIAgent.\n'
                '            return dict(result, _student_terminal_state="refused",\n'
                '                        _student_terminal_reply=self._hm_student_reply("refused"))\n'
                '        if self._hm_student_boundary(pending_event, normal=True):\n            return await self._run_student_queued_chain(turn_ctx, adapter, pending_event, response, result, stream_task)\n'),
                (interrupt,'        _peek_event = adapter._pending_messages.get(session_key)\n        if self._hm_student_boundary(_peek_event):\n            return\n        pending_text = None\n'),
                (drain,'        pending_event = None\n        pending = None\n        if session_key in getattr(self, "_student_unknown_sessions", ()):\n            return None, None\n        if result and adapter and session_key:\n'),
                (early,'            elif pending_event:\n                if self._hm_student_boundary(pending_event, normal=True):\n                    return pending_event, pending_event.text\n                # Transcribe audio BEFORE it becomes the next user turn (real transcript, not a path).\n'),
                (parent,'        if not result.get("interrupted") and not result.get("_student_parent_delivery_done"):\n            await self._run_agent_deliver_first_response(turn_ctx, adapter, response, result, stream_task)\n')]
    raise ValueError('student_unowned_target')


def _base_source(relative,source):
    original=source
    stop=None
    if relative=='gateway/run_inbound.py':
        stop=_stop_reference()
        for marker, block in ((stop.MARKER, stop.BLOCK), (stop.V3_MARKER, stop.V3_BLOCK)):
            if marker in original:
                original=_once(original,stop.ANCHOR+block,stop.ANCHOR)
        if any(marker in original for marker in (stop.MARKER,stop.V3_MARKER,stop.V2_MARKER,stop.LEGACY_MARKER)):
            raise ValueError('student_stop_composition_drift')
    data=original.encode()
    blob=hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()
    expected={WECOM_BLOB} if relative==WECOM_TARGET else {BLOBS[relative]}
    if relative=='gateway/run_turn.py':expected.add(SNAPSHOT_TURN_BLOB)
    if blob not in expected:raise ValueError('student_pin_or_function_body_drift:'+relative)
    return original


def patched_source(relative,source):
    if relative=='gateway/run_inbound.py' and 'assisthub-native-material-authority-v1' in source:
        import importlib.util
        reference=Path(__file__).resolve().with_name('patch_hermes_material_authority.py')
        spec=importlib.util.spec_from_file_location('_material_composition',reference)
        material=importlib.util.module_from_spec(spec);spec.loader.exec_module(material)
        plain=material.strip_source(source)
        return material.patched_source(patched_source(relative,plain))

    if relative not in BLOBS and relative!=WECOM_TARGET:raise ValueError('student_unowned_target')
    if relative=='gateway/run_inbound.py' and MARKER in source:
        # Only the complete immediately preceding helper is an upgrade input;
        # no arbitrary hash or historical command-set combinations are admitted.
        new=INBOUND_HELPERS.replace('SCHOOL_HASH_PENDING',SCHOOL_PLUGIN_SHA256)
        for previous_hash in (PREVIOUS_308_SCHOOL_PLUGIN_SHA256,PREVIOUS_CURRENT_SCHOOL_PLUGIN_SHA256,PREVIOUS_ASR_SCHOOL_PLUGIN_SHA256):
            old=INBOUND_HELPERS.replace('SCHOOL_HASH_PENDING',previous_hash)
            if source.count(old)==1:
                source=_once(source,old,new)
    # Decode by the exact inverse transformations, not marker stripping or inferred source repair.
    if 'assisthub-student-identity-' in source and source.count(MARKER)!=1:
        raise ValueError('student_unknown_or_partial_patch')
    if MARKER in source:
        # Moved Feishu method supplies its original body for exact inverse validation.
        plain=source
        if relative==WECOM_TARGET:
            moved=_method(source,'WeComAdapter','_student_enqueue_text_locked')
            prior=moved.replace('async def _student_enqueue_text_locked(', 'def _enqueue_text_event(',1)
            plain=_once(plain,moved,prior)
            cls='class WeComAdapter(WeComStreamMixin, WeComMediaMixin, ChatSendQueueMixin, OwnAccessPolicyMixin, BasePlatformAdapter):\n'
            plain=_once(plain,cls+WECOM_HELPERS,cls)
            anchor='        # Only plain text is batched, EXCEPT attachment-only messages, which are held so the\n'
            plain=_once(plain,'        if self._student_text_boundary(event):\n            await self._enqueue_text_event(event)\n            return\n'+anchor,anchor)
            plain=_once(plain,'            await self._enqueue_text_event(event)\n','            self._enqueue_text_event(event)\n')
        elif relative==next(iter(BLOBS)):
            moved=_method(source,'FeishuAdapter','_student_enqueue_text_locked')
            prior=moved.replace('async def _student_enqueue_text_locked(', 'async def _enqueue_text_event(',1).replace(
                'await self._student_flush_text_locked(key)','await self._flush_text_batch_now(key)')
            plain=_once(plain,moved,prior)
            plain=_once(plain,'class FeishuAdapter(BasePlatformAdapter):\n'+FEISHU_HELPERS,'class FeishuAdapter(BasePlatformAdapter):\n')
            anchor='        if event.message_type == MessageType.TEXT and not event.is_command():\n'
            plain=_once(plain,'        if self._student_text_boundary(event):\n            await self._enqueue_text_event(event)\n            return\n'+anchor,anchor)
        else:
            # Edits for these three targets do not depend on original function text.
            edits=_edits(relative,'')
            old,new=edits[0]
            plain=_once(plain,new,old)  # remove helpers before reversing call-site snippets
            for old,new in reversed(edits[1:]):
                plain=_once(plain,new,old)
        base=_base_source(relative,plain)
        expected=plain
        for old,new in _edits(relative,base):expected=_once(expected,old,new)
        if expected!=source:raise ValueError('student_partial_or_changed_patch')
        compile(source,relative,'exec')
        return source
    base=_base_source(relative,source)
    result=source
    for old,new in _edits(relative,base):result=_once(result,old,new)
    compile(result,relative,'exec')
    return result


def _path(root,relative):
    root=Path(root).absolute()
    if not root.is_dir():raise ValueError('student_root_required')
    path=root/relative
    for node in (path,*path.parents):
        if node.is_symlink():raise ValueError('student_regular_nonsymlink_required')
        if node==root:break
    if not path.is_file() or not stat.S_ISREG(path.stat().st_mode):raise ValueError('student_regular_source_required')
    return path


def _digest(data):return hashlib.sha256(data).hexdigest()


def _replace(path,data):
    fd,temporary=tempfile.mkstemp(prefix='.student-terminal-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
        os.chmod(temporary,path.stat().st_mode & 0o777)
        os.replace(temporary,path)
    finally:
        if os.path.exists(temporary):os.unlink(temporary)


def _targets(platform):
    if platform=='feishu':return tuple(BLOBS)
    if platform=='wecom':return (WECOM_TARGET,*tuple(BLOBS)[1:])
    raise ValueError('student_unsupported_platform')


def install(root,*,check=False,platform='feishu'):
    audit_school_plugin(HERE)
    root=Path(root).absolute()
    paths={relative:_path(root,relative) for relative in _targets(platform)}
    original={relative:path.read_bytes() for relative,path in paths.items()}
    marked=[MARKER.encode() in data for data in original.values()]
    if any(marked) and not all(marked):raise ValueError('student_partial_install_activation_HOLD')
    prepared={relative:patched_source(relative,data.decode()).encode() for relative,data in original.items()}
    if check:return 'validated; activation HOLD'
    if prepared==original:return 'already present; activation HOLD'
    backup=root/BACKUP
    if backup.exists() or backup.is_symlink():raise ValueError('student_existing_backup_requires_review')
    backup.mkdir(mode=0o700)
    manifest={'pin':PIN,'marker':MARKER,'files':{}}
    for relative,data in original.items():
        saved=backup/relative;saved.parent.mkdir(parents=True,exist_ok=True);saved.write_bytes(data);saved.chmod(0o600)
        manifest['files'][relative]={'before':_digest(data),'installed':_digest(prepared[relative])}
    manifest_path=backup/'manifest.json';manifest_path.write_text(json.dumps(manifest,sort_keys=True));manifest_path.chmod(0o600)
    # Re-read all sources and backups before the first replacement to catch concurrent drift.
    for relative,path in paths.items():
        if path.read_bytes()!=original[relative] or (backup/relative).read_bytes()!=original[relative]:
            raise ValueError('student_prewrite_drift_activation_HOLD')
    try:
        for relative,path in paths.items():_replace(path,prepared[relative])
    except Exception as exc:
        raise RuntimeError('student_partial_replacement_activation_HOLD; explicit verified rollback required') from exc
    return 'installed; four replacements non-atomic; activation HOLD'


def _historical_inbound_source(installed):
    """Undo exactly B15's validation delta for historical rollback comparison.

    This never installs old code or changes current plugin admission. Historical
    output must still match one complete template and its hash/command pair.
    """
    start=INBOUND_HELPERS.index('    @staticmethod\n    def _hm_student_arguments_valid')
    end=INBOUND_HELPERS.index('    def _hm_student_blocked',start)
    candidate=_once(installed,INBOUND_HELPERS[start:end],'')
    candidate=_once(candidate,
        '        if (parsed is None or parsed[0] not in STUDENT_NATIVE_COMMANDS or\n'
        '                not self._hm_student_arguments_valid(parsed[0], parsed[1])):\n',
        '        if parsed is None or parsed[0] not in STUDENT_NATIVE_COMMANDS:\n')
    return _once(candidate,
        '                expected = self._hm_student_receipt_state(outcome.receipt)\n',
        '                expected = ("unknown" if outcome.receipt.get("status") in ("failed", "unavailable") else\n'
        '                            "refused" if outcome.receipt.get("applied") is False else "completed")\n')


def rollback(root,*,check=False):
    root=Path(root).absolute();backup=root/BACKUP
    manifest=json.loads(_path(root,BACKUP+'/manifest.json').read_text())
    if (set(manifest)!={'pin','marker','files'} or manifest['pin']!=PIN or manifest['marker']!=MARKER or
            set(manifest['files']) not in (set(_targets('feishu')),set(_targets('wecom')))):
        raise ValueError('student_backup_manifest_invalid')
    images={};paths={}
    for relative,record in manifest['files'].items():
        path=_path(root,relative);saved=_path(root,BACKUP+'/'+relative).read_bytes()
        if set(record)!={'before','installed'} or _digest(saved)!=record['before']:
            raise ValueError('student_backup_integrity_invalid')
        installed=patched_source(relative,saved.decode())
        accepted={_digest(installed.encode())}
        # Current output is accepted above; historical output must match one
        # installer version's exact callback hash AND command gate together.
        if relative=='gateway/run_inbound.py' and installed.count(SCHOOL_PLUGIN_SHA256)==1:
            previous308=installed.replace(SCHOOL_PLUGIN_SHA256,PREVIOUS_308_SCHOOL_PLUGIN_SHA256,1)
            accepted.add(_digest(previous308.encode()))
            previous=installed.replace(SCHOOL_PLUGIN_SHA256,PREVIOUS_CURRENT_SCHOOL_PLUGIN_SHA256,1)
            accepted.add(_digest(previous.encode()))
            previous_asr=installed.replace(SCHOOL_PLUGIN_SHA256,PREVIOUS_ASR_SCHOOL_PLUGIN_SHA256,1)
            accepted.add(_digest(previous_asr.encode()))
            historical_source=_historical_inbound_source(installed)
            for historical,commands in HISTORICAL_SCHOOL_PLUGIN_SHA256:
                candidate=historical_source.replace(SCHOOL_PLUGIN_SHA256,historical,1)
                candidate=candidate.replace('STUDENT_NATIVE_COMMANDS',commands)
                accepted.add(_digest(candidate.encode()))
        if record['installed'] not in accepted:
            raise ValueError('student_backup_install_binding_invalid')
        if _digest(path.read_bytes()) not in (record['before'],record['installed']):
            raise ValueError('student_rollback_current_drift_activation_HOLD')
        images[relative]=saved;paths[relative]=path
    if check:return 'rollback validated; activation HOLD'
    try:
        for relative,path in paths.items():
            if path.read_bytes()!=images[relative]:_replace(path,images[relative])
    except Exception as exc:raise RuntimeError('student_partial_rollback_activation_HOLD') from exc
    # Keep verified backups/manifest for audit; no automatic deletion/reactivation.
    return 'rolled back; activation HOLD; verified backups retained'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source_root',type=Path);parser.add_argument('--check',action='store_true');parser.add_argument('--rollback',action='store_true')
    parser.add_argument('--platform',choices=('feishu','wecom'),default='feishu')
    args=parser.parse_args()
    print(rollback(args.source_root,check=args.check) if args.rollback else install(args.source_root,check=args.check,platform=args.platform))


if __name__=='__main__':main()
