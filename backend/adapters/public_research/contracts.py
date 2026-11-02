from dataclasses import dataclass, field
from typing import Protocol, Mapping, Any


@dataclass(frozen=True)
class ExecutionRequest:
    execution_id: str
    workflow_id: str
    task_kind: str
    policy_role: str
    input_payload: Mapping[str, Any]
    source_refs: tuple = ()
    output_schema: Mapping[str, Any] = field(default_factory=dict)
    budget: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class ExecutionResult:
    execution_id: str
    status: str  # ok | partial | unknown | failed (P2 integration maps provider states)
    payload: Mapping[str, Any] = field(default_factory=dict)
    sources: tuple = ()
    unknowns: tuple = ()
    errors: tuple = ()
    usage_refs: tuple = ()

    @property
    def evidence(self):
        return self.sources


class ExecutionPort(Protocol):
    async def execute(self, request: ExecutionRequest) -> ExecutionResult: ...


class PersistencePort(Protocol):
    # Bound to trusted owner/profile by the Core host, never MCP arguments.
    def create_research_request(self, operation, request_key, payload): ...
    def begin_attempt(self, execution_id, expected_generation=0): ...
    def attempt_active(self, execution_id, attempt_id, generation): ...
    def record_research_result(self, execution_id, attempt_id, generation, result): ...
    def record_usage_refs(self, execution_id, attempt_id, generation, usage_refs): ...
    def read_research_result(self, execution_id): ...


class FakeExecutionPort:
    def __init__(self, respond):
        self.respond, self.requests = respond, []

    async def execute(self, request):
        self.requests.append(request)
        return self.respond(request)


class GitHubHTTPPort(Protocol):
    # Response: status:int, body:dict. No redirects; bounded bytes/time; GET only.
    def get(self, url, *, headers, timeout_s, max_bytes): ...


class PublicTextPort(Protocol):
    # Resolve/check every DNS target and redirect before I/O; public addresses only.
    async def fetch_public_text(self, url, *, max_bytes, timeout_s) -> Mapping[str, Any]: ...
