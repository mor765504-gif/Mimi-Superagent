"""Host-owned contracts. Model content is data, never execution authority."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from threading import Event
from typing import Any
import math


class TaskKind(str, Enum):
    PUBLIC_RESEARCH = 'public_research'
    CANDIDATE_SCREEN = 'candidate_screen'
    ENTITY_RESOLVE = 'entity_resolve'
    SOURCE_EXTRACT = 'source_extract'
    BOOK_NOTE = 'book_note'
    SKILL_DRAFT = 'skill_draft'


class Status(str, Enum):
    COMPLETED = 'completed'
    PARTIAL = 'partial'
    BUDGET_EXHAUSTED = 'budget_exhausted'
    UNAVAILABLE = 'unavailable'
    CANCELLED = 'cancelled'
    UNCERTAIN = 'uncertain'


@dataclass(frozen=True)
class Budget:
    model_calls: int = 2
    local_calls: int = 0
    builtin_calls: int = 0
    output_tokens: int = 4096
    timeout_seconds: float = 30

    def __post_init__(self):
        for name, minimum, maximum in [('model_calls', 1, 8), ('local_calls', 0, 16),
                                       ('builtin_calls', 0, 0), ('output_tokens', 1, 8192)]:
            value = getattr(self, name)
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError('invalid budget: ' + name)
        if (type(self.timeout_seconds) not in (int, float)
                or not math.isfinite(self.timeout_seconds) or not 0 < self.timeout_seconds <= 300):
            raise ValueError('invalid timeout budget')


@dataclass(frozen=True)
class ExecutionRequest:
    execution_id: str
    workflow_id: str
    task_kind: TaskKind
    policy_role: str
    input_payload: dict[str, Any]
    source_refs: tuple[str, ...]
    output_schema: dict[str, Any]
    budget: Budget = field(default_factory=Budget)
    # Host-selected first tool round only; None/auto preserve existing behavior.
    tool_choice: str | dict[str, Any] | None = None

    def __post_init__(self):
        object.__setattr__(self, 'task_kind', TaskKind(self.task_kind))
        if self.policy_role not in ('cheap_semantic', 'public_research'):
            raise ValueError('unknown policy role')
        if not self.execution_id or not self.workflow_id or not isinstance(self.budget, Budget):
            raise ValueError('invalid execution identity/budget')
        if not isinstance(self.input_payload, dict):
            raise ValueError('input_payload must be an object')
        if not isinstance(self.source_refs, tuple) or not all(isinstance(x, str) for x in self.source_refs):
            raise ValueError('source_refs must be a tuple of host source identifiers')
        choice = self.tool_choice
        if choice is not None and choice not in ('auto', 'required'):
            if (not isinstance(choice, dict) or set(choice) != {'type', 'function'}
                    or choice['type'] != 'function' or not isinstance(choice['function'], dict)
                    or set(choice['function']) != {'name'}
                    or not isinstance(choice['function']['name'], str) or not choice['function']['name']):
                raise ValueError('tool_choice must be auto, required, or a named function')


@dataclass(frozen=True)
class ExecutionContext:
    owner: str
    profile: str
    task_scope: str
    allowed_tools: frozenset[str] = frozenset()
    cancel_token: Event = field(default_factory=Event, compare=False, repr=False)

    def __post_init__(self):
        if not all(isinstance(x, str) and x for x in (self.owner, self.profile, self.task_scope)):
            raise ValueError('trusted context required')
        object.__setattr__(self, 'allowed_tools', frozenset(self.allowed_tools))


@dataclass(frozen=True)
class ExecutionResult:
    execution_id: str
    status: Status
    payload: Any = None
    sources: tuple[str, ...] = ()
    unknowns: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    usage_refs: tuple[str, ...] = ()

    def __post_init__(self):
        object.__setattr__(self, 'status', Status(self.status))
