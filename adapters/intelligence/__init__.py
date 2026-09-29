"""Local-tested semantic execution via explicitly configured OpenRouter model.

Set PYTHONPATH=.:core (same Core contract dependency as usage_bridge). Construct
ClientConfig.from_env(), OpenRouterClient, UsageSink(CoreClient.record_usage,
private_spool_dir), and call execute(..., client=client). No import-time I/O.
Host owns trusted context, read-only handlers, credentials and cross-process
concurrency (recommended two slots). No global concurrency claim is made here.
Only the documented closed JSON-schema subset in policy.py is supported.

ExecutionRequest.tool_choice defaults to None (implicit auto). Set 'required'
or {'type': 'function', 'function': {'name': 'lookup'}} to require the first
tool round, with local_calls >= 1 and model_calls >= 2. That round and its HTTP
retries omit response_format; after successful tool results, subsequent calls
omit tool_choice (auto) and restore json_schema. A skipped/mismatched required
tool returns unavailable/required_tool_not_called without an answer payload.

Each HTTP attempt records raw_usage.outcome (success/http_error/uncertain) and
raw_usage.http_status (null only if no HTTP response was received). These are
stored in Core's raw_usage_json, not top-level ledger columns. 'success' here
means HTTP 200, not successful schema validation or task completion.
"""
from .contracts import Budget, ExecutionContext, ExecutionRequest, ExecutionResult, Status, TaskKind
from .openrouter_client import ClientConfig, OpenRouterClient
from .policy import ReadTool, ReadToolRegistry
from .runner import execute
from .usage import UsageSink

__all__ = ['Budget', 'ExecutionContext', 'ExecutionRequest', 'ExecutionResult', 'Status',
           'TaskKind', 'ClientConfig', 'OpenRouterClient', 'ReadTool', 'ReadToolRegistry',
           'execute', 'UsageSink']
