"""UI26 chat_identity.v1: exact native saved-row evidence, no message store.

I0 applies patched_sources() to an isolated pinned Hermes source tree and copies
this module to its root. No import side effects, installation or runtime patching.
"""
from pathlib import Path
import json

MARK = '# ui26-chat-identity-v1'
META = 'ui26_chat_identity_v1'


def bind_turn(agent, *, origin_session_id, run_id, stream_message_id):
    agent._ui26_identity_context = dict(origin_session_id=origin_session_id,
        run_id=run_id, stream_message_id=stream_message_id)
    agent._ui26_final_message = None
    agent._ui26_user_message = None


def select_final_message(agent, message):
    """Called by native tail finalization with the row it explicitly closes."""
    agent._ui26_final_message = message


def select_user_message(agent, message):
    """Native _stage_turn_user_message passes THIS turn's exact user object."""
    agent._ui26_user_message = message if isinstance(message, dict) and message.get('role') == 'user' else None


def saved_identity(agent, *, run_status=None):
    """Commit links on existing native rows via SessionDB's transaction API.

    _row_id is supplied by append_messages_batch -> sync_flushed_message_markers,
    never inferred from final text, chronology, or the newest SQLite row.
    """
    context = getattr(agent, '_ui26_identity_context', None)
    db = getattr(agent, '_session_db', None)
    sid = getattr(agent, 'session_id', None)
    if not context or db is None or not sid:
        return {}
    from agent.context_compressor import _DB_PERSISTED_MARKER
    candidates = {}
    for role, attr in (('assistant', '_ui26_final_message'), ('user', '_ui26_user_message')):
        msg = getattr(agent, attr, None)
        if isinstance(msg, dict) and msg.get('role') == role and msg.get(_DB_PERSISTED_MARKER) and type(msg.get('_row_id')) is int:
            candidates[role] = msg['_row_id']
    if not candidates:
        return {}
    def commit(conn):
        evidence = {}
        for role, mid in candidates.items():
            row = conn.execute('SELECT display_metadata,display_kind FROM messages WHERE id=? AND session_id=? AND role=? AND active=1',
                               (mid, sid, role)).fetchone()
            if row is None or row['display_kind'] == 'hidden':
                continue
            meta = json.loads(row['display_metadata']) if row['display_metadata'] else {}
            # No replacement of other domains' metadata or an older turn binding.
            link = {**context, 'session_id':sid, 'message_id':mid, 'native_identity':'verified', 'role':role, **({'run_status':run_status} if run_status in ('completed','failed','cancelled') else {})}
            previous = meta.get(META)
            if previous is not None and previous != link:
                continue
            meta[META] = link
            conn.execute('UPDATE messages SET display_metadata=? WHERE id=? AND session_id=?',
                         (json.dumps(meta), mid, sid))
            evidence[role] = link
        return evidence
    return db._execute_write(commit)


def project_identity(message):
    """Expose only a validated native metadata link, not arbitrary metadata."""
    meta = message.get('display_metadata') or {}
    link = meta.get(META) if isinstance(meta, dict) else None
    if (not isinstance(link, dict) or link.get('native_identity') != 'verified'
        or link.get('message_id') != message.get('id') or link.get('session_id') != message.get('session_id')
        or link.get('role') != message.get('role') or message.get('display_kind') == 'hidden'
        or not all(isinstance(link.get(k), str) and link[k] for k in ('origin_session_id','run_id','stream_message_id'))):
        return {}
    return {'native_message_identity':dict(link)}


def _edit(source, edits, filename):
    for old, new in edits:
        if source.count(new) == 1:
            continue
        if source.count(old) != 1:
            raise ValueError(f'{filename}: identity anchor missing/ambiguous')
        source = source.replace(old, new, 1)
    compile(source, filename, 'exec')
    return source


def patched_sources(sources):
    """Return all validated copies; caller writes only after every anchor passes."""
    api = 'gateway/platforms/api_server.py'
    finalizer = 'agent/turn_finalizer.py'
    context = 'agent/turn_context.py'
    api_edits = [
      ('        result, usage = await self._run_agent(conversation_history=history, **ctx["run_kwargs"])',
       '        ui26_turn = {"origin_session_id":request.match_info["session_id"], "run_id":f"run_{uuid.uuid4().hex}", "stream_message_id":f"msg_{uuid.uuid4().hex}"}  # ui26-chat-identity-v1\n        result, usage = await self._run_agent(conversation_history=history, ui26_identity=ui26_turn, **ctx["run_kwargs"])'),
      ('                conversation_history=history, resume_unanswered_turn=True, **ctx["run_kwargs"])',
       '                conversation_history=history, resume_unanswered_turn=True, ui26_identity=ui26_turn, **ctx["run_kwargs"])  # ui26-chat-identity-v1'),
      ('             "runtime": self._effective_turn_runtime(ctx["runtime_request"], result, usage)},',
       '             "runtime": self._effective_turn_runtime(ctx["runtime_request"], result, usage),\n             "native_message_identity":result.get("native_message_identities", {}).get("assistant") if is_dict else None,\n             "native_user_message_identity":result.get("native_message_identities", {}).get("user") if is_dict else None,\n             "ui26_terminal_fields":{k:bool(result[k]) for k in ("cancelled","interrupted","unfinished","failed","error") if k in result} if is_dict else {}},  # ui26-chat-identity-v1'),
      ('        return {key: message.get(key) for key in safe_keys if key in message}',
       '        from ui26_message_identity import project_identity  '+MARK+'\n        return {**{key: message.get(key) for key in safe_keys if key in message}, **project_identity(message)}'),
      ('                    active_run_id=run_id, **ctx["run_kwargs"])',
       '                    active_run_id=run_id, ui26_identity={"origin_session_id":request.match_info["session_id"], "run_id":run_id, "stream_message_id":message_id}, **ctx["run_kwargs"])  '+MARK),
      ('        resume_unanswered_turn: bool = False) -> tuple:',
       '        resume_unanswered_turn: bool = False, ui26_identity: Optional[dict] = None) -> tuple:  '+MARK),
      ('                    if agent_ref is not None:\n',
       '                    if ui26_identity is not None:  '+MARK+'\n                        from ui26_message_identity import bind_turn\n                        bind_turn(agent, **ui26_identity)\n                    if agent_ref is not None:\n'),
      ('        return result, usage\n\n    async def _run_agent(',
       '        if getattr(agent, "_ui26_identity_context", None):  '+MARK+'\n            from ui26_message_identity import saved_identity\n            try:\n                result["native_message_identities"] = saved_identity(agent, run_status=_api_runs.terminal_run_status(result)[0])\n            except Exception:\n                logger.warning("UI26 native identity pending", exc_info=True)\n        return result, usage\n\n    async def _run_agent('),
      ('                is_dict = isinstance(result, dict)\n',
       '                is_dict = isinstance(result, dict)\n                identities = result.get("native_message_identities", {}) if is_dict else {}  '+MARK+'\n                identity_fields = {"native_message_identity":identities.get("assistant"), "native_user_message_identity":identities.get("user")}\n'),
      ('                    "content": final_response, **fields, "runtime": effective_runtime}))',
       '                    "content": final_response, **identity_fields, **fields, "runtime": effective_runtime}))  '+MARK),
      ('                    "session_id": effective_session_id, "message_id": message_id, **fields,\n',
       '                    "session_id": effective_session_id, "message_id": message_id, **identity_fields, **fields,  '+MARK+'\n'),
      ('                    output=final_response, usage=usage,\n',
       '                    output=final_response, usage=usage, **identity_fields,  '+MARK+'\n'),
    ]
    fin_edits = [
      ('        _tail = messages[-1] if messages else None\n',
       '        _tail = messages[-1] if messages else None\n        from ui26_message_identity import select_final_message  '+MARK+'\n        select_final_message(agent, _tail)\n'),
      ('            append_message(messages, {"role": "assistant", "content": final_response})\n',
       '            _ui26_final = {"role": "assistant", "content": final_response}  '+MARK+'\n            append_message(messages, _ui26_final)\n            select_final_message(agent, _ui26_final)\n'),
    ]
    context_edits = [('    return user_msg, pending_cli_message\n',
        '    from ui26_message_identity import select_user_message  '+MARK+'\n    select_user_message(agent, user_msg)\n    return user_msg, pending_cli_message\n')]
    return {api:_edit(sources[api], api_edits, api), finalizer:_edit(sources[finalizer], fin_edits, finalizer),
            context:_edit(sources[context], context_edits, context)}


def apply_isolated(root):
    """Explicit I0 source-copy operation; never called by import or these tests."""
    root = Path(root).resolve()
    if root == Path.home()/'.hermes/hermes-agent':
        raise ValueError('Official/installed Hermes is outside this patch operation')
    paths = ('gateway/platforms/api_server.py', 'agent/turn_finalizer.py', 'agent/turn_context.py')
    updated = patched_sources({p:(root/p).read_text() for p in paths})
    for path, source in updated.items():
        (root/path).write_text(source)
    (root/'ui26_message_identity.py').write_text(Path(__file__).read_text())
