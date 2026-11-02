# mimi_capabilities (R1)

Native capability wording for Hermes pin `c07501ec`, implemented from AssistHub
baseline `db8474f7`. `register(ctx)` installs the callable system prompt section
`mimi.capabilities` (Hermes default `after_memory`, 4000 characters) and the
`transform_tool_result` hook. No tools or per-turn routing hooks are registered.
Hermes freezes the rendered section into a new session's system prompt; existing
sessions retain their stored prompt until the host starts a new session.

The callable checks the active registry's `get_entry` / `check_fn` for
`delegate_task`, `web_search`, `mcp__research_export__research_export`, and actual
registered names under `mcp__scholar_raw__`. Missing entries, false checks and
probe exceptions fail closed per capability. Delegate model and fallback settings
come only from `load_config_readonly()`; the plugin never mutates its cached mapping.
Availability reflects host registration/checks at prompt construction, not a live
provider canary or proof that every tool is visible to the model in every profile.

`policy.py` exports pure functions:

- `capability_statement(availability: Mapping, session: Mapping) -> str`
- `delegation_fallback_is_silent(delegation_cfg: Mapping) -> bool`
- `annotate_delegate_result(result: str, expected_model: str | None) -> str | None`

These APIs consume the ticket's mappings and Hermes JSON. They do not introduce
cross-line result types or replace `adapters.capability_contracts` (`capability/v1`).
No contract change is needed for this package.

The section describes semantic delegation, the current provider/model, user model
choice, unavailable capabilities, and exporting existing results without new
research. It does not execute or guarantee a model's semantic decision.

## Verified delegate model provenance

In pinned Hermes, `agent/chat_completion_helpers.py:2076` updates
`agent.model` when fallback activates. `agent/turn_context.py:1022` restores the
primary runtime at the start of a new turn, not after a turn's completion.
`tools/delegate_tool_child_run.py:858` runs the child's conversation;
the result builder at `:598` reads its then-current `child.model`.
`tools/delegate_tool_dispatch.py:206` returns entries under `results`.
This source check supports registering the result hook. It is not a paid model
experiment. Schema-retry runs may involve more than one model; the final field
reports the child's last model, not full per-call provenance.

The hook preserves the complete original JSON text and appends a disclosure when
an entry's model differs from the configured model. Same/missing models, malformed
JSON and unknown expected model leave the result unchanged (`None`). Only
`delegate_task` results are eligible. Model slugs are compared exactly; a provider
change using the same model slug cannot be detected from this field. Background
completion paths are only covered if Hermes delivers them through this hook.

## Atomic integration required (I0-B, D005)

**Do not deploy this package independently before I0-B wiring.** This package
removes the school keyword route and its unconditional per-turn Opus declaration;
school `pre_llm_call` now preserves only learning context. In the same integration
commit, I0-B must add `mimi_capabilities` to school `plugins.enabled` and to the
`adapters/secretary_school/preflight.py` plugin allowlist. D005 also assigns I0-B
the school sample `delegation.fallback_providers: []` change. This package performs
none of those configuration edits.

Keep `tools.tool_search` off per D005. Its `tool_call` execution bridge remains
blocked by school allowlist; enabling discovery needs a separate C0 decision.
Authentication, event binding, signing, stop handling and research allowlist are
unchanged. Provider usage and R1-CTX high/low effort, 128K/160K and compressed
context replay require separate budget approval and are not covered here.

## Offline checks

Run from the repository root:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:.:deploy/hermes/plugins/mimi_capabilities ~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s deploy/hermes/plugins/mimi_capabilities/tests -v
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s adapters/secretary_school/tests -t . -v
```

Plugin tests import the fixed Hermes source only with `HERMES_HOME` set to a
`TemporaryDirectory`; registry/config probes use synthetic fakes. No paid API,
network, private configuration, session or credential is read. Tests use file-based
importlib loading; do not add `tests/__init__.py` or a `deploy/hermes/__init__.py`.

In this sandbox, school Unix socket binds are denied and `pypdf` is absent. Full
school and patch regressions must retain these failures and be rerun by I0 in an
authorized environment; passing plugin unit checks does not close that gate.

## Rollback

I0 removes this plugin directory and restores the school plugin and its one
changed ingress test from `db8474f7`. Production rollback also restores profile
`plugins.enabled` and the preflight allowlist. Deployment is outside R1 authority.
