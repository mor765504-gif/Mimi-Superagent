"""Host-bound argv contracts. Authentication stays with the existing Codex CLI.

These bindings are trusted host configuration, never model-supplied wire payloads.
Same-UID access and native CLI parent survival remain ADVISORY / COLD.
"""
from __future__ import annotations

from dataclasses import dataclass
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


@dataclass(frozen=True, kw_only=True)
class RunnerBinding:
    runner_ref: str
    argv: tuple[str, ...]
    cwd: Path
    model_id: str
    effort: str
    kind: str = 'synthetic'
    cancel_grants: tuple[str, ...] = ()
    environment: tuple[tuple[str, str], ...] = ()
    acceptance_source: str | None = None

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
        if self.acceptance_source is not None:
            source = Path(self.acceptance_source)
            workspace = self.cwd.resolve()
            if (self.kind != 'codex' or self.model_id != 'gpt-6-luna'
                    or not source.is_absolute() or not source.is_dir()
                    or source.resolve().is_relative_to(workspace)
                    or workspace.is_relative_to(source.resolve())):
                raise ValueError('acceptance source must be outside writable workspace')
        if self.kind == 'codex':
            sandbox = ('read-only' if self.model_id == 'gpt-6-luna' and self.acceptance_source is None
                       else 'workspace-write')
            if (self.model_id not in ('gpt-6.1-sol', 'gpt-6-luna') or self.effort != 'high'
                    or self.argv != (self.argv[0], 'exec', '--model', self.model_id,
                        '-c', 'model_reasoning_effort="high"', '--sandbox', sandbox,
                        *(_ACCEPTANCE_POLICY if self.acceptance_source is not None else ()), '--cd', str(self.cwd), '--json', '--', self.argv[-1])):
                raise ValueError('model, effort or sandbox binding mismatch')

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
                  effort: str, prompt: str, cancel_grants: tuple[str, ...] = (),
                  environment: tuple[tuple[str, str], ...] = (),
                  acceptance_source: Path | None = None) -> RunnerBinding:
    """CLI 0.160.0 argv (locally verified help); no model call or account fallback.

    Existing CLI configuration remains enabled: provider, upstream URL and account
    are left to the host-approved route. Snapshot HOME/CODEX_HOME path selectors
    so environment scrubbing does not redirect config/auth lookup. Explicit host
    environment selectors take precedence; no config/auth file is read or copied.
    Scrubbing is not evidence that the upstream route/account is known or isolated.
    Host must verify the configured route and actual model/version/support before
    enabling a real run. This remains ADVISORY / COLD.
    """
    if (model_id not in ('gpt-6.1-sol', 'gpt-6-luna') or effort != 'high'
            or not isinstance(prompt, str) or not prompt or prompt == '-'):
        raise ValueError('unsupported explicit model/effort or empty prompt')
    sandbox = ('read-only' if model_id == 'gpt-6-luna' and acceptance_source is None
               else 'workspace-write')
    if not isinstance(environment, tuple):
        raise ValueError('explicit host environment must be immutable')
    # Preserve only existing configuration-location selectors by default. Do not
    # inherit credential values or invent a provider/profile/configuration file.
    selected = {'HOME': os.environ.get('HOME', str(Path.home()))}
    if 'CODEX_HOME' in os.environ:
        selected['CODEX_HOME'] = os.environ['CODEX_HOME']
    explicit_keys = {key for key, _ in environment}
    environment = tuple((key, value) for key, value in selected.items()
                        if key not in explicit_keys) + environment
    argv = (str(cli_path), 'exec', '--model', model_id,
            '-c', 'model_reasoning_effort="high"', '--sandbox', sandbox,
            *(_ACCEPTANCE_POLICY if acceptance_source is not None else ()),
            '--cd', str(cwd), '--json', '--', prompt)
    return RunnerBinding(runner_ref=runner_ref, argv=argv, cwd=cwd,
                         model_id=model_id, effort=effort, kind='codex',
                         cancel_grants=cancel_grants, environment=environment,
                         acceptance_source=None if acceptance_source is None else str(acceptance_source.resolve()))
