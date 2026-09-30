"""Local-tested semantic execution via configured OpenRouter or Azure OpenAI v1.

Set PYTHONPATH=.:core (same Core contract dependency as usage_bridge). Use
ports.make_port(...) for domain consumers, or client_from_env() with
execute(..., client=client). No import-time I/O or configuration file loading.
LUNA_PROVIDER defaults to openrouter; OpenRouter still requires LUNA_MODEL and
OPENROUTER_API_KEY (optional OPENROUTER_BASE_URL retains its existing default).
For azure, require AZURE_OPENAI_ENDPOINT (full HTTPS /openai/v1/ base URL without
credentials, query or fragment), AZURE_OPENAI_API_KEY, and LUNA_MODEL (deployment
name). LUNA_REASONING_EFFORT defaults to low. Invalid configuration returns an
unavailable port, never an alternate provider. ClientConfig/OpenRouterClient
remain explicit OpenRouter constructors for existing callers.
Azure uses api-key, max_completion_tokens and reasoning_effort. Its usage is
priced by Core pricing, currently unknown with no Azure prices configured.
Construct UsageSink(CoreClient.record_usage, private_spool_dir) for durability.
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
from .azure_client import AzureClient, AzureClientConfig
from .client import client_from_env
from .contracts import Budget, ExecutionContext, ExecutionRequest, ExecutionResult, Status, TaskKind
from .openrouter_client import ClientConfig, OpenRouterClient
from .policy import ReadTool, ReadToolRegistry
from .runner import execute
from .usage import UsageSink

__all__ = ['Budget', 'ExecutionContext', 'ExecutionRequest', 'ExecutionResult', 'Status',
           'TaskKind', 'ClientConfig', 'OpenRouterClient', 'ReadTool', 'ReadToolRegistry',
           'execute', 'UsageSink', 'AzureClient', 'AzureClientConfig', 'client_from_env']
