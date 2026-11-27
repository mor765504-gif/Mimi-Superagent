"""Exact additive seams for c07501e after U01/U11 composition; all-or-none plan."""
from pathlib import Path
import hashlib

COMPOSED_API_SHA256 = 'e97621f3f12f360e3cd0ce59bb38b30ffa24636152c31e569ce550229b49b728'

COMPOSED_RUNS_SHA256 = '3dfd89c34bded1100ccfbfc13389df2c895f99c6dd680cf4b737a8b7b620dc6c'

MARK = '# ui26-native-turn-v1'
EDITS = [('        gateway_session_key, key_err = self._parse_session_key_header(request)\n',
  '        from ui26_native_turn import admit  # ui26-native-turn-v1\n'
  '        try:\n'
  '            ui26_native_binding = await admit(self, request, _api_request_profile.get())\n'
  '        except Exception as exc:\n'
  '            status = 503 if getattr(exc, "status", None) == 503 else 403\n'
  '            return None, _error_response("Native admission denied or unavailable", status, code="native_admission_denied")\n'
  '        gateway_session_key, key_err = self._parse_session_key_header(request)\n'),
 ('        run_kwargs = dict(\n', '        run_kwargs = dict(ui26_native_binding=ui26_native_binding,  # ui26-native-turn-v1\n'),
 ('        handed_off = await self._answer_through_live_bot_chat(ctx)\n',
  '        handed_off = None if ctx["run_kwargs"].get("ui26_native_binding") else await self._answer_through_live_bot_chat(ctx)  # '
  'ui26-native-turn-v1\n'),
 ('        handed_off = await self._stream_through_live_bot_chat(request, ctx)\n',
  '        from ui26_native_turn import prepare_stream  # ui26-native-turn-v1\n'
  '        try:\n'
  '            await prepare_stream(self, ctx)\n'
  '        except Exception as exc:\n'
  '            return _error_response("Native stream continuity unavailable", 503 if getattr(exc, "status", None) == 503 else 409, '
  'code="native_stream_head_changed")\n'
  '        handed_off = None if ctx["run_kwargs"].get("ui26_native_binding") else await self._stream_through_live_bot_chat(request, ctx)  '
  '# ui26-native-turn-v1\n'),
 ('ui26_identity: Optional[dict] = None) -> tuple:',
  'ui26_identity: Optional[dict] = None, ui26_native_binding=None) -> tuple:  # ui26-native-turn-v1'),
 ('            with self._profile_scope(request_profile):\n                tokens = self._bind_api_server_session(',
  '            with self._profile_scope(request_profile):\n'
  '                from ui26_native_turn import executor_context, conversation, observe_lineage  # ui26-native-turn-v1\n'
  '                ui26_native_turn = executor_context(ui26_native_binding, request_profile, self._ensure_session_db() if '
  'getattr(ui26_native_binding, "stream_head", None) else None)\n'
  '                if ui26_native_turn is not None:\n'
  '                    native_session_id = ui26_native_turn.session_id\n'
  '                    native_session_key = ui26_native_turn.session_key\n'
  '                else:\n'
  '                    native_session_id, native_session_key = session_id, gateway_session_key\n'
  '                tokens = self._bind_api_server_session('),
 ('                    chat_id=session_id or "", session_key=gateway_session_key or session_id or "",\n'
  '                    session_id=session_id or "", profile=request_profile or "",',
  '                    chat_id=(ui26_native_turn.source.chat_id if ui26_native_turn else session_id or ""), session_key=native_session_key '
  'or native_session_id or "",\n'
  '                    session_id=native_session_id or "", profile=request_profile or "",  # ui26-native-turn-v1'),
 ('                        ephemeral_system_prompt=ephemeral_system_prompt, session_id=session_id,\n',
  '                        ephemeral_system_prompt=ephemeral_system_prompt, session_id=native_session_id,  # ui26-native-turn-v1\n'),
 ('                        gateway_session_key=gateway_session_key, requested_model=requested_model,\n',
  '                        gateway_session_key=native_session_key, requested_model=requested_model,  # ui26-native-turn-v1\n'),
 ('                    with notification_turn(agent, muted=muted, session_id=session_id or ""):\n',
  '                    with conversation(ui26_native_binding, ui26_native_turn, agent), notification_turn(agent, muted=muted, '
  'session_id=session_id or ""):  # ui26-native-turn-v1\n'),
 ('                    result, usage = self._finish_turn_result(\n',
  '                    observe_lineage(ui26_native_binding, agent)  # ui26-native-turn-v1\n'
  '                    result, usage = self._finish_turn_result(\n'),
 ('        headers = self._session_headers(effective_session_id or session_id, gateway_session_key)\n',
  '        from ui26_native_turn import release  # ui26-native-turn-v1\n'
  '        await release(ctx, terminal="completed")\n'
  '        headers = self._session_headers(effective_session_id or session_id, gateway_session_key)\n'),
 ('                await response.write(_sse_frame(payload, event=name, ensure_ascii=False))\n',
  '                from ui26_native_turn import release  # ui26-native-turn-v1\n'
  '                await release(ctx, terminal=name[4:] if name in ("run.completed", "run.failed", "run.cancelled") else None)\n'
  '                await response.write(_sse_frame(payload, event=name, ensure_ascii=False))\n'),
 ('                    session_id=native_session_id or "", profile=request_profile or "",  # ui26-native-turn-v1',
  '                    session_id=native_session_id or "", profile=(ui26_native_turn.source.profile if ui26_native_turn else '
  'request_profile or ""),  # ui26-native-turn-v1'),
 ('            run_id, "queued", session_id=session_id, model=ctx["body"].get("model", self._model_name))',
  '            run_id, "queued", session_id=session_id, model=ctx["body"].get("model", self._model_name),\n'
  '            ui26_turn_ref=ctx["run_kwargs"]["ui26_native_binding"].reference if ctx["run_kwargs"].get("ui26_native_binding") else '
  'None)  # ui26-native-turn-v1'),
 ('        room_execution_policy: Optional[Dict[str, Any]] = None) -> Any:',
  '        room_execution_policy: Optional[Dict[str, Any]] = None, ui26_native_turn=None) -> Any:  # ui26-native-turn-v1'),
 ('        agent = AIAgent(**agent_kwargs)\n',
  '        from ui26_native_turn import factory_kwargs  # ui26-native-turn-v1\n'
  '        agent_kwargs.update(factory_kwargs(ui26_native_turn))\n'
  '        agent = AIAgent(**agent_kwargs)\n'),
 ('                        session_model=session_model, confirmed_runtime_lock=confirmed_runtime_lock)\n',
  '                        session_model=session_model, confirmed_runtime_lock=confirmed_runtime_lock, ui26_native_turn=ui26_native_turn)  '
  '# ui26-native-turn-v1\n'),
 ('                    session_history_delivery=session_history_delivery)\n',
  '                    session_history_delivery=session_history_delivery)\n'
  '                if ui26_native_turn is not None and session_id != native_session_id:  # ui26-native-turn-v1\n'
  '                    clear_session_vars(tokens)\n'
  '                    raise PermissionError("CURRENT_HEAD_CHANGED")\n'),
 ('                except Exception as exc:\n                    if muted:',
  '                except Exception as exc:\n'
  '                    if ui26_native_binding is not None and agent is not None:  # ui26-native-turn-v1\n'
  '                        try:\n'
  '                            observe_lineage(ui26_native_binding, agent)\n'
  '                        except Exception:\n'
  '                            pass  # Never mask the original error or grant an unverified alias.\n'
  '                    if muted:'),
 ('\n        history = await self._conversation_history_for_session(session_id)\n',
  '\n        from ui26_native_turn import current_history  # ui26-native-turn-v1\n        history = await current_history(self, ctx)\n'),
 ('\n            history = await self._conversation_history_for_session(session_id)\n',
  '\n'
  '            from ui26_native_turn import current_history  # ui26-native-turn-v1\n'
  '            history = await current_history(self, ctx)\n'),
 ('\n                history = await self._conversation_history_for_session(session_id)\n',
  '\n'
  '                from ui26_native_turn import stream_history  # ui26-native-turn-v1\n'
  '                history = await stream_history(self, ctx)\n'),
 ('        session_history_delivery: str = "") -> list:',
  '        session_history_delivery: str = "", user_id="", message_id="", cwd="") -> list:  # ui26-native-turn-v1'),
 ('            profile=profile, browser_control_principal=browser_control_principal,',
  '            profile=profile, user_id=user_id, message_id=message_id, cwd=cwd, browser_control_principal=browser_control_principal,  # '
  'ui26-native-turn-v1'),
 ('                    session_history_delivery=session_history_delivery)\n',
  '                    session_history_delivery=session_history_delivery,\n'
  '                    **(dict(user_id=ui26_native_turn.source.user_id, message_id=ui26_native_turn.inbound_message_id, '
  'cwd=ui26_native_turn.cwd or "") if ui26_native_turn else {}))  # ui26-native-turn-v1\n')]


MEMORY_CALL = '            return provider.handle_tool_call(tool_name, args, **kwargs)'
MEMORY_CALL_WITH_EVIDENCE = """            if provider.name == 'mimi_memory' and tool_name in ('mimi_memory_remember', 'mimi_memory_recall'):
                from ui26_message_identity import memory_evidence_for  # ui26-memory-evidence-v1
                evidence = memory_evidence_for(self)
                if evidence is not None:
                    kwargs['memory_evidence'] = evidence
            return provider.handle_tool_call(tool_name, args, **kwargs)"""


def patch_memory_manager(source):
    if '# ui26-memory-evidence-v1' in source:
        if source.count(MEMORY_CALL_WITH_EVIDENCE) != 1 or source.count('# ui26-memory-evidence-v1') != 1:
            raise ValueError('changed_native_memory_evidence_seam')
        return source
    if source.count(MEMORY_CALL) != 1:
        raise ValueError('missing_native_memory_evidence_seam')
    updated = source.replace(MEMORY_CALL, MEMORY_CALL_WITH_EVIDENCE, 1)
    compile(updated, 'agent/memory_manager.py', 'exec')
    return updated


def unpatch(source):
    if MARK not in source:
        return source
    for old, new in reversed(EDITS):
        if source.count(new) != 1:
            raise ValueError('changed_native_turn_patch:' + old[:70])
        source = source.replace(new, old, 1)
    return source


def patched_source(source):
    original = source
    source = unpatch(source)
    if hashlib.sha256(source.encode()).hexdigest() != COMPOSED_API_SHA256:
        raise ValueError('unknown_native_api_source')
    for old, new in EDITS:
        if source.count(old) != 1:
            raise ValueError('native_turn_anchor_mismatch:' + old[:90])
        source = source.replace(old, new, 1)
    compile(source, 'gateway/platforms/api_server.py', 'exec')
    if MARK in original and source != original:
        raise ValueError('native_turn_reapplication_changed')
    return source


def install(root):
    root = Path(root).resolve()
    if not (root / '.ui26-isolated-native').is_file():
        raise ValueError('explicit_isolated_native_source_marker_required')
    path = root / 'gateway/platforms/api_server.py'
    source = patched_source(path.read_text())
    runs_path = root / 'gateway/platforms/api_server_runs.py'
    runs = patched_runs_source(runs_path.read_text())
    manager_path = root / 'agent/memory_manager.py'
    manager = patch_memory_manager(manager_path.read_text())
    identity = Path(__file__).with_name('ui26_message_identity.py').read_text()
    compile(identity, 'ui26_message_identity.py', 'exec')
    helper = Path(__file__).with_name('ui26_native_turn.py').read_text()
    compile(helper, 'ui26_native_turn.py', 'exec')
    path.write_text(source)
    runs_path.write_text(runs)
    manager_path.write_text(manager)
    (root / 'ui26_message_identity.py').write_text(identity)
    (root / 'ui26_native_turn.py').write_text(helper)


RUN_EDITS = [
    ('    return err or web.json_response(status)\n',
     '    from ui26_native_turn import release_run  # ui26-native-run-release-v1\n    if err is None:\n        await release_run(self, request)\n    return err or web.json_response(status)\n'),
    ('            await response.write(_api_server._sse_frame(event))\n',
     '            from ui26_native_turn import release_run  # ui26-native-run-release-v1\n            await release_run(self, request)\n            await response.write(_api_server._sse_frame(event))\n'),
]


def patched_runs_source(source):
    if '# ui26-native-run-release-v1' in source:
        for old, new in reversed(RUN_EDITS):
            if source.count(new) != 1:
                raise ValueError('changed_native_run_release')
            source = source.replace(new, old, 1)
    if hashlib.sha256(source.encode()).hexdigest() != COMPOSED_RUNS_SHA256:
        raise ValueError('unknown_native_runs_source')
    for old, new in RUN_EDITS:
        if new in source:
            if source.count(new) != 1:
                raise ValueError('changed_native_run_release')
            continue
        if source.count(old) != 1:
            raise ValueError('native_run_release_anchor_mismatch')
        source = source.replace(old, new, 1)
    compile(source, 'gateway/platforms/api_server_runs.py', 'exec')
    return source
