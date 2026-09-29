"""Local-tested semantic execution via explicitly configured OpenRouter model.

Set PYTHONPATH=.:core (same Core contract dependency as usage_bridge). Construct
ClientConfig.from_env(), OpenRouterClient, UsageSink(CoreClient.record_usage,
private_spool_dir), and call execute(..., client=client). No import-time I/O.
Host owns trusted context, read-only handlers, credentials and cross-process
concurrency (recommended two slots). No global concurrency claim is made here.
Only the documented closed JSON-schema subset in policy.py is supported.
"""
from .contracts import Budget, ExecutionContext, ExecutionRequest, ExecutionResult, Status, TaskKind
from .openrouter_client import ClientConfig, OpenRouterClient
from .policy import ReadTool, ReadToolRegistry
from .runner import execute
from .usage import UsageSink

__all__ = ['Budget', 'ExecutionContext', 'ExecutionRequest', 'ExecutionResult', 'Status',
           'TaskKind', 'ClientConfig', 'OpenRouterClient', 'ReadTool', 'ReadToolRegistry',
           'execute', 'UsageSink']
