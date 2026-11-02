"""P4 ports. P2/P3 implementations are injected by the integration host.

The user-selected local status vocabulary overrides the older EXECUTION draft.
An integration shim must translate P2 statuses explicitly, never by truthiness.
"""
from dataclasses import dataclass, field
from typing import Protocol, Mapping, Any


@dataclass(frozen=True)
class ExecutionRequest:
    execution_id: str
    workflow_id: str
    task_kind: str
    input_payload: Mapping[str, Any]
    budget: Mapping[str, int]
    source_refs: tuple = ()
    policy_role: str = 'cheap_semantic'
    output_schema: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ExecutionContext:
    owner: str
    profile: str
    task_scope: str
    cancel_token: Any = None


@dataclass(frozen=True)
class ExecutionResult:
    execution_id: str
    status: str
    payload: Mapping[str, Any] = field(default_factory=dict)
    evidence: tuple = ()
    sources: tuple = ()
    unknowns: tuple = ()
    errors: tuple = ()
    usage_refs: tuple = ()

    def __post_init__(self):
        if self.status not in ('ok','partial','unknown','failed'):
            raise ValueError('invalid_execution_status')


class ExecutionPort(Protocol):
    async def execute(self, request: ExecutionRequest, context: ExecutionContext) -> ExecutionResult: ...


class PublicSearchPort(Protocol):
    def search(self, query: dict, cursor: str = None) -> dict: ...


class CoreResourcePort(Protocol):
    def call(self, operation: str, args: dict) -> dict: ...
    def artifact_content(self, artifact_id: str) -> bytes: ...


class DocumentPort(Protocol):
    def upload_document(self, content: bytes, media_type: str, delivery_id: str) -> str: ...
    def send_document(self, file_id: str, chat_id: str, delivery_id: str) -> dict: ...
    def readback(self, delivery_id: str, chat_id: str) -> dict: ...


class FakeExecutor:
    """Injectable deterministic test double; never imports intelligence."""
    def __init__(self, result):
        self.result, self.requests = result, []

    async def execute(self, request, context):
        self.requests.append((request, context))
        return self.result(request) if callable(self.result) else self.result
