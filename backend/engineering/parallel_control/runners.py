"""Host-bound argv contracts. Authentication stays with the existing Codex CLI.

These bindings are trusted host configuration, never model-supplied wire payloads.
Same-UID access and native CLI parent survival remain ADVISORY / COLD.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import Protocol

from .contracts import Attempt, ProcessRef

# No ambient credentials, proxies, PYTHONPATH, SSH agent or shell startup variables.
# https://github.com/openai/codex/blob/main/codex-rs/sandboxing/src/manager.rs
_ACCEPTANCE_POLICY = ('-c', 'sandbox_workspace_write.exclude_slash_tmp=true',
                      '-c', 'sandbox_workspace_write.exclude_tmpdir_env_var=true')

_ENV_KEYS = frozenset(('PATH', 'HOME', 'CODEX_HOME', 'TMPDIR', 'LC_ALL',
                       'SSL_CERT_FILE', 'SSL_CERT_DIR', 'PYTHONDONTWRITEBYTECODE'))


def _explicit_choice(value: object) -> bool:
    # Availability belongs to the host/CLI. Only reject malformed or option-like
    # tokens here; never infer a model, effort, tier or permission from a role.
    return (isinstance(value, str) and bool(value) and value.isprintable()
            and not any(char.isspace() for char in value) and not value.startswith('-'))


def _codex_argv(*, cli_path: str, cwd: Path, model_id: str, effort: str,
                service_tier: str, sandbox: str, prompt: str,
                acceptance: bool, multi_agent: bool | None = None,
                ephemeral: bool = False,
                output_schema: Path | None = None,
                skip_git_repo_check: bool = False) -> tuple[str, ...]:
    # Fixed keys plus TOML-compatible string encoding prevent config injection.
    extra: list[str] = []
    if multi_agent is not None:
        extra.extend(('-c', 'features.multi_agent=' + ('true' if multi_agent else 'false')))
    if ephemeral:
        extra.append('--ephemeral')
    if skip_git_repo_check:
        extra.append('--skip-git-repo-check')
    if output_schema is not None:
        extra.extend(('--output-schema', str(output_schema)))
    return (cli_path, 'exec', '--model', model_id,
            '-c', 'model_reasoning_effort=' + json.dumps(effort, ensure_ascii=False),
            '-c', 'service_tier=' + json.dumps(service_tier, ensure_ascii=False),
            *extra,
            '--sandbox', sandbox, *(_ACCEPTANCE_POLICY if acceptance else ()),
            '--cd', str(cwd), '--json', '--', prompt)


@dataclass(frozen=True, kw_only=True)
class RunnerBinding:
    runner_ref: str
    argv: tuple[str, ...]
    cwd: Path
    model_id: str
    effort: str
    service_tier: str | None = None
    sandbox: str | None = None
    kind: str = 'synthetic'
    cancel_grants: tuple[str, ...] = ()
    environment: tuple[tuple[str, str], ...] = ()
    acceptance_source: str | None = None
    multi_agent: bool | None = None
    ephemeral: bool = False
    output_schema: str | None = None
    skip_git_repo_check: bool = False

    def __post_init__(self):
        if (not self.runner_ref or not isinstance(self.argv, tuple) or not self.argv
                or any(not isinstance(a, str) or '\x00' in a for a in self.argv)
                or not Path(self.argv[0]).is_absolute()
                or not os.access(self.argv[0], os.X_OK)
                or not isinstance(self.cwd, Path) or not self.cwd.is_absolute()
                or not self.cwd.is_dir() or not self.model_id or not self.effort
                or self.kind not in ('synthetic', 'codex')):
            raise ValueError('invalid host runner binding')
        if (not isinstance(self.environment, tuple) or
                any(k not in _ENV_KEYS or not isinstance(v, str) or '\x00' in v
                    for k, v in self.environment)
                or any(k == 'PYTHONDONTWRITEBYTECODE' and v != '1' for k, v in self.environment)
                or len(dict(self.environment)) != len(self.environment)):
            raise ValueError('environment must be explicitly bound without credentials')
        if not isinstance(self.cancel_grants, tuple) or any(not isinstance(g, str) or not g for g in self.cancel_grants):
            raise ValueError('cancel grants must be immutable host references')
        if self.kind == 'codex':
            if (not all(_explicit_choice(value) for value in (self.model_id, self.effort, self.service_tier))
                    or self.sandbox not in ('read-only', 'workspace-write')
                    or not self.argv[-1] or self.argv[-1] == '-'):
                raise ValueError('explicit model, effort, service tier, sandbox and literal prompt required')
        if self.acceptance_source is not None:
            if not isinstance(self.acceptance_source, str):
                raise ValueError('acceptance source must be an absolute path')
            source = Path(self.acceptance_source)
            workspace = self.cwd.resolve()
            if (self.kind != 'codex' or self.sandbox != 'workspace-write'
                    or not source.is_absolute() or not source.is_dir()
                    or source.resolve().is_relative_to(workspace)
                    or workspace.is_relative_to(source.resolve())):
                raise ValueError('acceptance source must be outside writable workspace')
        if self.kind == 'codex':
            schema_path = Path(self.output_schema) if self.output_schema is not None else None
            if schema_path is not None and (not schema_path.is_absolute() or not schema_path.is_file()):
                raise ValueError('output_schema must be an existing absolute file path')
            if self.argv != _codex_argv(cli_path=self.argv[0], cwd=self.cwd,
                    model_id=self.model_id, effort=self.effort, service_tier=self.service_tier,
                    sandbox=self.sandbox, prompt=self.argv[-1],
                    acceptance=self.acceptance_source is not None,
                    multi_agent=self.multi_agent, ephemeral=self.ephemeral,
                    output_schema=schema_path,
                    skip_git_repo_check=self.skip_git_repo_check):
                raise ValueError('model, effort, service tier or sandbox binding mismatch')

    def env(self) -> dict[str, str]:
        return dict({'PATH': os.defpath, 'LC_ALL': 'C', 'PYTHONDONTWRITEBYTECODE': '1'}, **dict(self.environment))


@dataclass(frozen=True, kw_only=True)
class ProcessObservation:
    process_ref: ProcessRef | None
    state: str
    exit_code: int | None = None
    result_refs: tuple[str, ...] = ()
    reason: str | None = None

    @property
    def confirmed_terminal(self) -> bool:
        return self.state in ('EXITED', 'CANCELLED', 'FAILED') and self.exit_code is not None


@dataclass(frozen=True, kw_only=True)
class CancelReceipt:
    process_ref: ProcessRef
    state: str
    confirmed: bool
    reason: str | None = None


class RunnerPort(Protocol):
    def start(self, attempt: Attempt, binding: RunnerBinding) -> ProcessRef: ...
    def inspect(self, process: ProcessRef) -> ProcessObservation: ...
    def cancel(self, process: ProcessRef, grant_ref: str) -> CancelReceipt: ...


def codex_binding(*, cli_path: Path, cwd: Path, runner_ref: str, model_id: str,
                  effort: str, service_tier: str, sandbox: str, prompt: str,
                  cancel_grants: tuple[str, ...] = (),
                  environment: tuple[tuple[str, str], ...] = (),
                  acceptance_source: Path | None = None,
                  multi_agent: bool | None = None,
                  ephemeral: bool = False,
                  output_schema: Path | None = None,
                  skip_git_repo_check: bool = False) -> RunnerBinding:
    """Explicit task choices for the host-approved CLI; no model/account fallback.

    Existing CLI configuration remains enabled: provider, upstream URL and account
    are left to the host-approved route. Snapshot HOME/CODEX_HOME path selectors
    so environment scrubbing does not redirect config/auth lookup. Explicit host
    environment selectors take precedence; no config/auth file is read or copied.
    Scrubbing is not evidence that the upstream route/account is known or isolated.
    Host must verify the configured route and actual model/version/effort/tier
    support before enabling a real run. Unsupported choices must surface through
    the host/CLI, never a silent substitute. This remains ADVISORY / COLD.
    """
    if (not all(_explicit_choice(value) for value in (model_id, effort, service_tier))
            or sandbox not in ('read-only', 'workspace-write')
            or not isinstance(prompt, str) or not prompt or prompt == '-'):
        raise ValueError('explicit model, effort, service tier, sandbox and literal prompt required')
    if not isinstance(environment, tuple):
        raise ValueError('explicit host environment must be immutable')
    resolved_schema = None
    if output_schema is not None:
        if not isinstance(output_schema, Path) or not output_schema.is_absolute() or not output_schema.is_file():
            raise ValueError('output_schema must be an existing absolute file path')
        resolved_schema = output_schema.resolve()
    # Preserve only existing configuration-location selectors by default. Do not
    # inherit credential values or invent a provider/profile/configuration file.
    selected = {'HOME': os.environ.get('HOME', str(Path.home()))}
    if 'CODEX_HOME' in os.environ:
        selected['CODEX_HOME'] = os.environ['CODEX_HOME']
    explicit_keys = {key for key, _ in environment}
    environment = tuple((key, value) for key, value in selected.items()
                        if key not in explicit_keys) + environment
    argv = _codex_argv(cli_path=str(cli_path), cwd=cwd, model_id=model_id,
        effort=effort, service_tier=service_tier, sandbox=sandbox, prompt=prompt,
        acceptance=acceptance_source is not None, multi_agent=multi_agent,
        ephemeral=ephemeral, output_schema=resolved_schema,
        skip_git_repo_check=skip_git_repo_check)
    return RunnerBinding(runner_ref=runner_ref, argv=argv, cwd=cwd,
                         model_id=model_id, effort=effort, service_tier=service_tier,
                         sandbox=sandbox, kind='codex',
                         cancel_grants=cancel_grants, environment=environment,
                         acceptance_source=None if acceptance_source is None else str(acceptance_source.resolve()),
                         multi_agent=multi_agent, ephemeral=ephemeral,
                         output_schema=None if resolved_schema is None else str(resolved_schema),
                         skip_git_repo_check=skip_git_repo_check)
