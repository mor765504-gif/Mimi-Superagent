"""Host-selected adapters over the single P2 runner; no Core/MCP wiring.

Factories require a bound trusted context and durable usage submit/spool (or an
explicit sink). Only explicit factory invocation reads process configuration.
P3 web_calls replaces its legacy local allowance: all exposed tools are public
reads and consume that one counter, never web+local and never provider plugins.
Sync consumers must run outside an event loop, or await execute_async themselves.
"""
import asyncio
import copy
from dataclasses import replace
from uuid import uuid4

from .contracts import Budget, ExecutionContext, ExecutionRequest, ExecutionResult, Status
from .openrouter_client import ClientConfig, OpenRouterClient
from .policy import ReadToolRegistry, check_schema
from .runner import execute
from .usage import UsageSink

DOMAINS = ('public_research', 'ebook_acquire', 'book_note', 'skill_draft', 'flight_compare')
STATUS = {Status.COMPLETED: 'ok', Status.PARTIAL: 'partial',
          Status.UNCERTAIN: 'unknown', Status.BUDGET_EXHAUSTED: 'unknown',
          Status.UNAVAILABLE: 'unknown', Status.CANCELLED: 'unknown'}
ALIASES = {'model_calls': 'model_calls', 'model_requests': 'model_calls',
           'max_requests': 'model_calls', 'max_model_calls': 'model_calls', 'requests': 'model_calls',
           'local_calls': 'local_calls', 'max_local_calls': 'local_calls', 'tool_calls': 'local_calls',
           'output_tokens': 'output_tokens', 'max_output_tokens': 'output_tokens',
           'timeout_seconds': 'timeout_seconds', 'builtin_calls': 'builtin_calls'}


def map_budget(raw, domain):
    mapped = {}
    web = None
    for key, value in raw.items():
        if key in ('web_calls', 'max_web_calls'):
            if type(value) is not int or not 0 <= value <= 16:
                raise ValueError('web_calls_out_of_range_0_16')
            if web is not None and web != value:
                raise ValueError('conflicting_web_budgets')
            web = value
            continue
        if key not in ALIASES:
            raise ValueError('unsupported_budget_field')
        target = ALIASES[key]
        if target in mapped and mapped[target] != value:
            raise ValueError('conflicting_budget_aliases')
        mapped[target] = value
    # Validate the original allowance as well; do not mask an invalid host budget.
    Budget(**mapped)
    if web is not None:
        if domain != 'public_research' and web:
            raise ValueError('web_tools_not_allowed_for_task')
        if domain == 'public_research':
            mapped['local_calls'] = web
    return Budget(**mapped)


def diagnostics(result):
    return (('p2_status:' + result.status.value,) +
            tuple('p2_error:' + e for e in result.errors) +
            tuple('p2_unknown:' + u for u in result.unknowns))


class RunnerPort:
    def __init__(self, domain, context, *, client=None, usage_sink=None,
                 tools=None, public_tools=None, unavailable=None):
        if domain not in DOMAINS or not isinstance(context, ExecutionContext):
            raise ValueError('host_domain_and_context_required')
        self.domain, self.context = domain, context
        self.client, self.usage_sink = client, usage_sink
        self.tools = tools or ReadToolRegistry()
        self.public_tools, self.unavailable = public_tools, unavailable

    def execute(self, request, context=None):
        if self.domain in ('skill_draft', 'flight_compare'):
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                return asyncio.run(self.execute_async(request, context))
            result = ExecutionResult(getattr(request, 'execution_id', 'unstarted'), Status.UNAVAILABLE,
                                     errors=('sync_port_requires_worker_thread',))
            return self._adapt(result, ())
        return self.execute_async(request, context)

    async def execute_async(self, request, context=None):
        eid = getattr(request, 'execution_id', None) or uuid4().hex
        descriptors, collected, gaps = (), [], []
        def failure(reason):
            return self._adapt(ExecutionResult(eid, Status.UNAVAILABLE, errors=(reason,)), descriptors)
        ctx = self.context
        if context is not None:
            if any(getattr(context, k, None) != getattr(ctx, k) for k in ('owner', 'profile', 'task_scope')):
                return failure('host_context_mismatch')
            if getattr(context, 'cancel_token', None) is not None:
                ctx = replace(ctx, cancel_token=context.cancel_token)
        # No JSON output from P2 is ever converted to Material/PublicSource.
        if self.domain == 'flight_compare' and request.task_kind != 'source_extract':
            return failure('promotion_discovery_bridge_unavailable')
        if self.unavailable:
            return failure(self.unavailable)
        if self.client is None or self.usage_sink is None:
            return failure('execution_dependencies_unavailable')
        try:
            budget = map_budget(request.budget, self.domain)
            allowed_kind = {'ebook_acquire': 'entity_resolve', 'book_note': 'book_note',
                            'skill_draft': 'skill_draft', 'public_research': 'public_research',
                            'flight_compare': 'source_extract'}
            if request.task_kind != allowed_kind[self.domain]:
                return failure('task_not_allowed_for_port')
            if self.domain == 'flight_compare':
                from adapters.flight_compare.intelligence import EXTRACTION_SCHEMA
                payload, schema = copy.deepcopy(request.input), EXTRACTION_SCHEMA
                refs = ()  # P7 private material handles remain in the host candidate/receipt.
                if budget.local_calls or ctx.allowed_tools:
                    # Extraction never exposes any read tools, regardless of the
                    # host's broader context used by other adapters.
                    ctx = replace(ctx, allowed_tools=frozenset())
                if budget.local_calls:
                    return failure('extraction_tools_not_allowed')
            else:
                payload, schema = copy.deepcopy(dict(request.input_payload)), dict(request.output_schema)
                descriptors = tuple(copy.deepcopy(request.source_refs))
                if self.domain == 'book_note':
                    # Preserve descriptors, never str(dict); restore them as evidence.
                    if any(not isinstance(r, dict) or not isinstance(r.get('source_ref'), str) for r in descriptors):
                        raise ValueError('invalid_host_source_descriptor')
                    refs = tuple(r['source_ref'] for r in descriptors)
                    payload['source_descriptors'] = copy.deepcopy(list(descriptors))
                    from adapters.secretary_school.notes import strict_locator
                    payload['locator'] = strict_locator(payload['locator'])
                else:
                    refs = descriptors
            check_schema(schema)
            if schema['type'] != 'object':
                return failure('structured_result_object_required')
            registry = self.tools
            choice = None
            if self.domain == 'public_research':
                if self.public_tools is None:
                    return failure('public_read_tools_unavailable')
                registry = self.public_tools(collected, gaps, payload.get('allowed_domains', []))
                if not registry.definitions(ctx):
                    return failure('public_read_tools_unavailable')
                choice = 'required'
            p2 = ExecutionRequest(eid, getattr(request, 'workflow_id', ctx.task_scope), request.task_kind,
                getattr(request, 'policy_role', 'cheap_semantic'), payload, tuple(refs), schema, budget, choice)
        except (ValueError, TypeError, KeyError) as exc:
            # Only our fixed budget errors are exposed; never arbitrary input/exception text.
            reason = str(exc) if isinstance(exc, ValueError) and str(exc) in (
                'web_calls_out_of_range_0_16', 'conflicting_web_budgets', 'unsupported_budget_field',
                'conflicting_budget_aliases', 'web_tools_not_allowed_for_task') else 'invalid_host_execution_request'
            return failure(reason)
        result = await execute(p2, ctx, registry, self.usage_sink, client=self.client)
        # Preserve cancellation at the final adapter handoff as well as in runner.
        if ctx.cancel_token.is_set():
            result = replace(result, status=Status.CANCELLED, payload=None)
        if self.domain == 'public_research':
            result = replace(result, sources=tuple(collected), unknowns=result.unknowns + tuple(gaps))
        elif self.domain == 'book_note':
            # Runner echoes host IDs; restore their full revision/locator descriptors.
            result = replace(result, sources=descriptors)
        return self._adapt(result, descriptors)

    def _adapt(self, result, descriptors):
        status = STATUS[result.status]
        unknowns = result.unknowns + (() if result.status == Status.COMPLETED else ('p2_status:' + result.status.value,))
        payload = result.payload if result.payload is not None else {}
        if self.domain == 'flight_compare':
            from adapters.flight_compare.intelligence import ExecutionResult as Output
            return Output(status, payload, result.sources, result.usage_refs, diagnostics(result))
        if self.domain == 'skill_draft':
            from adapters.secretary_school.skills import ExecutionResult as Output
            return Output(result.execution_id, status, result.payload, result.sources, result.usage_refs,
                          unknowns + tuple('p2_error:' + e for e in result.errors))
        if self.domain == 'book_note':
            from adapters.secretary_school.service import ExecutionResult as Output
            return Output(result.execution_id, status, result.payload, list(result.sources),
                          list(unknowns), list(result.errors), list(result.usage_refs))
        if self.domain == 'ebook_acquire':
            from adapters.ebook_acquire.contracts import ExecutionResult as Output
            return Output(result.execution_id, status, payload, result.sources, result.sources,
                          unknowns, result.errors, result.usage_refs)
        from adapters.public_research.contracts import ExecutionResult as Output
        return Output(result.execution_id, status, payload, result.sources, unknowns, result.errors, result.usage_refs)


def make_port(domain, *, context, env=None, transport=None, usage_sink=None,
              submit_usage=None, spool_dir=None, tools=None, public_tools=None):
    """Explicit host construction; absent config/accounting returns unavailable.

    env=None reads only ClientConfig's process variables. Tests pass a synthetic
    mapping and transport. No fake success, model default, or routing fallback.
    """
    options = dict(tools=tools, public_tools=public_tools)
    try:
        config = ClientConfig.from_env(env)
    except ValueError:
        return RunnerPort(domain, context, unavailable='model_configuration_unavailable', **options)
    if usage_sink is None:
        if submit_usage is None or spool_dir is None:
            return RunnerPort(domain, context, unavailable='usage_sink_unavailable', **options)
        usage_sink = UsageSink(submit_usage, spool_dir)
    client = OpenRouterClient(config, **({'transport': transport} if transport is not None else {}))
    return RunnerPort(domain, context, client=client, usage_sink=usage_sink, **options)
