from __future__ import annotations

from typing import TYPE_CHECKING, Sequence

from .projection import EXPRESSION_CLASS

if TYPE_CHECKING:
    from .provider import MimiMemoryProvider


def _default_provider():
    from .core_port import socket_port_factory
    from .provider import MimiMemoryProvider
    provider = MimiMemoryProvider(socket_port_factory)
    if not provider.is_available():
        return None
    provider.initialize('seam03-facade', hermes_home=provider._home)
    return provider if provider._ready else None


def __getattr__(name: str):
    if name == 'MimiMemoryProvider':
        from .provider import MimiMemoryProvider
        return MimiMemoryProvider
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def query_expressions_report(scope: str, *, situation: str | Sequence[str] | None = None,
                             context_tags: Sequence[str] | None = None, limit: int = 8,
                             provider: MimiMemoryProvider | None = None) -> dict:
    """SEAM-03 facade: structured expression query distinguishing empty vs unavailable vs scope_denied."""
    active = _default_provider() if provider is None else provider
    if active is None:
        return {
            'status': 'unavailable',
            'ok': False,
            'scope': scope,
            'revision': None,
            'expressions': [],
            'reason': 'unavailable',
        }
    return active.query_expressions_report(scope, situation=situation, context_tags=context_tags, limit=limit)


def query_expressions(scope: str, *, situation: str | Sequence[str] | None = None,
                      context_tags: Sequence[str] | None = None, limit: int = 8,
                      strict: bool = False,
                      provider: MimiMemoryProvider | None = None) -> list[dict]:
    """SEAM-03 facade: read active persona_expression entries without returning tombstones."""
    active = _default_provider() if provider is None else provider
    if active is None:
        if strict:
            raise RuntimeError('unavailable')
        return []
    return active.query_expressions(scope, situation=situation, context_tags=context_tags,
                                    limit=limit, strict=strict)


def record_expression_observation(scope: str, entry: dict, *,
                                  provider: MimiMemoryProvider | None = None) -> dict:
    """SEAM-03 facade: record a persona_expression observation via Core's single writer."""
    active = _default_provider() if provider is None else provider
    if active is None:
        return {'recorded': False, 'applied': False, 'reason': 'unavailable'}
    return active.record_expression_observation(scope, entry)


def get_compaction_anchors(session_scope: str, *,
                           provider: MimiMemoryProvider | None = None) -> dict:
    """SEAM-03 facade: read compaction anchors without resurrecting withdrawn entries."""
    active = _default_provider() if provider is None else provider
    if active is None:
        return {
            'scope': session_scope,
            'revision': None,
            'persona_anchor': '',
            'active_task_anchor': [],
            'verbatim_anchors': [],
            'persona_identity': '',
            'active_task_commitments': [],
            'cited_verbatim_excerpts': [],
            'withdrawn_keys': [],
            'status': 'unavailable',
        }
    return active.get_compaction_anchors(session_scope)


def register(ctx):
    from .core_port import socket_port_factory
    from .provider import MimiMemoryProvider
    ctx.register_memory_provider(MimiMemoryProvider(socket_port_factory))


__all__ = [
    'EXPRESSION_CLASS',
    'MimiMemoryProvider',
    'get_compaction_anchors',
    'query_expressions',
    'query_expressions_report',
    'record_expression_observation',
    'register',
]
