"""Select the paired runtime; cross-worktree sources must be explicit."""
import os
from pathlib import Path


def runtime_source(ui_frontend, env=None):
    env = os.environ if env is None else env
    value = env.get('UI26_PROFILE_RUNTIME_ROOT')
    if value:
        candidate = Path(value).expanduser()
        if not candidate.is_absolute():
            raise ValueError('UI26_PROFILE_RUNTIME_ROOT must be an absolute repository root')
        return candidate.resolve(), 'explicit-override'
    return Path(ui_frontend).resolve().parent, 'paired-repository'
