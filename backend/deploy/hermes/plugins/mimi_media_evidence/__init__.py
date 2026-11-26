"""Hermes plugin: host-bound media/evidence ref binding and native image_search tools.

Preserves Parallel default web backend and `mimi_search_strategy` pure-context
constraints. Never creates a second SQLite DB, never trusts model-supplied scope
or credentials, and fails closed when no host turn scope is bound.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import json
import logging
import os
from typing import Any

from adapters.search_evidence import mcp_server as search_mcp
from adapters.search_evidence.ref_binding import RefScope, normalize_scope

try:
    from .projector import META_KEY, MediaEvidenceProjector
except ImportError:
    import importlib.util
    from pathlib import Path

    _spec = importlib.util.spec_from_file_location(
        'mimi_media_evidence_projector',
        Path(__file__).resolve().parent / 'projector.py',
    )
    _mod = importlib.util.module_from_spec(_spec)
    assert _spec is not None and _spec.loader is not None
    _spec.loader.exec_module(_mod)
    META_KEY = _mod.META_KEY
    MediaEvidenceProjector = _mod.MediaEvidenceProjector

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class TurnMediaContext:
    scope: RefScope
    projector: MediaEvidenceProjector
    host_ctx: Mapping[str, Any]
    event_sink: Callable[[dict[str, Any]], None] | None = None


_CURRENT_TURN: ContextVar[TurnMediaContext | None] = ContextVar('mimi_media_evidence_turn', default=None)
_DEFAULT_PROJECTOR = MediaEvidenceProjector()


def default_projector() -> MediaEvidenceProjector:
    return _DEFAULT_PROJECTOR


def current_turn_context() -> TurnMediaContext | None:
    return _CURRENT_TURN.get()


@contextmanager
def bind_turn_scope(
    scope: RefScope | Mapping[str, Any] | None,
    *,
    projector: MediaEvidenceProjector | None = None,
    host_ctx: Mapping[str, Any] | None = None,
    event_sink: Callable[[dict[str, Any]], None] | None = None,
):
    """Bind the active Hermes turn scope for ref issuance/resolution.

    Passing `scope=None` explicitly masks any outer context so unsigned or nested
    calls can never inherit another turn's or session's refs.
    """
    if scope is None:
        token = _CURRENT_TURN.set(None)
        try:
            yield None
        finally:
            _CURRENT_TURN.reset(token)
        return

    sc = normalize_scope(scope)
    proj = _DEFAULT_PROJECTOR if projector is None else projector
    ctx = TurnMediaContext(
        scope=sc,
        projector=proj,
        host_ctx=dict(host_ctx) if isinstance(host_ctx, Mapping) else {},
        event_sink=event_sink,
    )
    token = _CURRENT_TURN.set(ctx)
    try:
        yield ctx
    finally:
        _CURRENT_TURN.reset(token)


def _emit(turn: TurnMediaContext, event: dict[str, Any] | None) -> None:
    if event is not None and callable(turn.event_sink):
        try:
            turn.event_sink(event)
        except Exception:
            _LOG.warning('mimi_media_evidence event_sink failed')


def _build_tool_host_ctx(turn: TurnMediaContext) -> dict[str, Any]:
    ctx = dict(turn.host_ctx)
    ctx['owner_ref'] = turn.scope.owner_ref
    ctx.setdefault('task_ref', turn.scope.run_id or turn.scope.session_id)
    ctx['ref_registry'] = turn.projector.registry
    ctx['ref_scope'] = turn.scope
    return ctx


def handle_image_search(args: Any, **_kwargs) -> str:
    """Native Hermes tool handler for `image_search`."""
    turn = _CURRENT_TURN.get()
    if turn is None:
        return json.dumps({
            'status': 'unavailable',
            'data': None,
            'error': {'code': 'media_evidence_scope_unbound'},
        }, ensure_ascii=False)
    arguments = dict(args) if isinstance(args, Mapping) else {}
    raw = search_mcp.call_tool('image_search', arguments, host_ctx=_build_tool_host_ctx(turn))
    projected = turn.projector.bind_tool_result('image_search', raw, scope=turn.scope, args=arguments)
    _emit(turn, projected['event'])
    return json.dumps(projected['result'], ensure_ascii=False)


def handle_resolve_media_ref(args: Any, **_kwargs) -> str:
    """Native Hermes tool handler for `resolve_media_ref`."""
    turn = _CURRENT_TURN.get()
    if turn is None:
        return json.dumps({
            'status': 'unavailable',
            'data': None,
            'error': {'code': 'media_evidence_scope_unbound'},
        }, ensure_ascii=False)
    arguments = dict(args) if isinstance(args, Mapping) else {}
    raw = search_mcp.call_tool('resolve_media_ref', arguments, host_ctx=_build_tool_host_ctx(turn))
    return json.dumps(raw, ensure_ascii=False)


def transform_tool_result(tool_name: str = '', args: Any = None, result: Any = None, **_kwargs):
    """Hermes observer/transform hook: bind search/extract/image outputs to scoped refs."""
    if os.environ.get('MIMI_MEDIA_EVIDENCE_DISABLED', '').strip().lower() in ('1', 'true', 'yes'):
        return None
    turn = _CURRENT_TURN.get()
    if turn is None:
        return None
    try:
        projected = turn.projector.bind_tool_result(
            tool_name,
            result,
            scope=turn.scope,
            args=args if isinstance(args, Mapping) else None,
        )
        if not projected['handled']:
            return None
        _emit(turn, projected['event'])
        return projected['result']
    except Exception:
        _LOG.warning('mimi_media_evidence transform_tool_result failed')
        return None


def pre_llm_call(user_message=None, **_kwargs):
    """Pure read-only hook: surface already-bound session refs on follow-up turns."""
    if os.environ.get('MIMI_MEDIA_EVIDENCE_DISABLED', '').strip().lower() in ('1', 'true', 'yes'):
        return None
    turn = _CURRENT_TURN.get()
    if turn is None:
        return None
    try:
        context = turn.projector.build_followup_context(turn.scope)
        if not context:
            return None
        return {'context': context}
    except Exception:
        _LOG.warning('mimi_media_evidence pre_llm_call failed')
        return None


def _hermes_tool_schema(mcp_spec: Mapping[str, Any]) -> dict[str, Any]:
    return {
        'name': mcp_spec['name'],
        'description': mcp_spec['description'],
        'parameters': mcp_spec['inputSchema'],
    }


def register(ctx) -> None:
    """Register native media-evidence tools and observer hooks on Hermes PluginContext."""
    handlers = {
        'image_search': handle_image_search,
        'resolve_media_ref': handle_resolve_media_ref,
    }
    for spec in search_mcp.media_tools_list():
        name = spec['name']
        if callable(getattr(ctx, 'register_tool', None)):
            ctx.register_tool(
                name=name,
                toolset='mimi_media_evidence',
                schema=_hermes_tool_schema(spec),
                handler=handlers[name],
            )
    if callable(getattr(ctx, 'register_hook', None)):
        ctx.register_hook('transform_tool_result', transform_tool_result)
        ctx.register_hook('pre_llm_call', pre_llm_call)


__all__ = [
    'META_KEY',
    'MediaEvidenceProjector',
    'TurnMediaContext',
    'bind_turn_scope',
    'current_turn_context',
    'default_projector',
    'handle_image_search',
    'handle_resolve_media_ref',
    'pre_llm_call',
    'register',
    'transform_tool_result',
]
