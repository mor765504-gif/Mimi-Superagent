"""mimi_tavern — Hermes ContextEngine that assembles 秘秘's Character Card V3 persona
per request (world info, depth slots, examples, turn state) on top of the built-in
ContextCompressor. Selected with ``context: {engine: mimi_tavern}``.

The card/lorebook/compiler/state/planner/runtime modules do not import Hermes, so
build.py and the offline tests can use them outside the Hermes venv.
"""

from .expression import ExpressionLearner, ExpressionSelector, SourceFilterPolicy
from .interaction import (IncomingEvent, InteractionKind, MessageBatch, MessageBatcher,
                          ReplyDecision, ReplyTimingPolicy, is_explicit_task_request)
from .memory_port import (EXPRESSION_CATEGORY, FORBIDDEN_FACT_CATEGORIES, ExpressionCandidate,
                          InMemoryPersonaMemoryPort, MimiMemoryPortAdapter, PersonaMemoryPort,
                          adapt_memory_port)

try:
    from .engine import MimiContextEngine
except ImportError:  # outside Hermes (build/tests): pure modules only
    MimiContextEngine = None


def register(ctx):
    if MimiContextEngine is None:
        raise ImportError("mimi_tavern needs the Hermes runtime (agent.context_compressor)")
    ctx.register_context_engine(MimiContextEngine())


__all__ = [
    "MimiContextEngine",
    "register",
    "ExpressionLearner",
    "ExpressionSelector",
    "SourceFilterPolicy",
    "IncomingEvent",
    "InteractionKind",
    "MessageBatch",
    "MessageBatcher",
    "ReplyDecision",
    "ReplyTimingPolicy",
    "is_explicit_task_request",
    "EXPRESSION_CATEGORY",
    "FORBIDDEN_FACT_CATEGORIES",
    "ExpressionCandidate",
    "InMemoryPersonaMemoryPort",
    "MimiMemoryPortAdapter",
    "PersonaMemoryPort",
    "adapt_memory_port",
]
