"""Narrow installer payload: accepted code bytes, no profiles/data/private overlay."""
from pathlib import Path

from .config import safe_path

CLI_FILES = ('__init__.py', '__main__.py', 'config.py', 'doctor.py', 'install.py',
             'status.py', 'payload.py', 'uninstall.py', 'update.py', 'recovery.py', 'capabilities.py')
PLUGIN_FILES = ('__init__.py', 'core_port.py', 'provider.py', 'plugin.yaml')
CORE_ASSETS = ('travel/airport_timezones.json', 'travel/AIRPORT_DATA_LICENSE.txt')
CAPABILITY_FILES = ('__init__.py', 'models.py', 'mapping.py')


def payload(root, profile):
    """Package Core code/SQL/assets, capability types, CLI and native plugin files.

    Source is this CLI's distribution root: checkout or installed app. No ambient
    HOME, entire-repository copy, symlink source, persona/session/config harvesting.
    Core's registry/service imports require its package; non-code domain assets and
    domain deployment adapters are outside this memory-runtime foundation.
    """
    root = safe_path(root)
    distribution = Path(__file__).resolve().parents[2]
    core = distribution/'core/assisthub_core'
    if not core.is_dir():
        raise ValueError('payload_core_source_missing')
    result = {}

    def include(source, target):
        source = safe_path(source)
        if not source.is_file():
            raise ValueError('payload_source_missing')
        result[safe_path(target)] = source.read_bytes()

    for source in sorted(core.rglob('*')):
        relative = source.relative_to(core)
        if source.suffix not in ('.py', '.sql') or any(p.startswith('.') or p in ('tests', '__pycache__') for p in relative.parts):
            continue
        include(source, root/'app/core/assisthub_core'/relative)
    if not result:
        raise ValueError('payload_core_source_empty')
    # Required at server import time; retain the data's upstream license verbatim.
    for name in CORE_ASSETS:
        include(core/name, root/'app/core/assisthub_core'/name)
    for name in CAPABILITY_FILES:
        include(distribution/'adapters/capability_contracts'/name,
                root/'app/adapters/capability_contracts'/name)
    for name in CLI_FILES:
        include(distribution/'deploy/mimi_cli'/name, root/'app/deploy/mimi_cli'/name)
    for name in PLUGIN_FILES:
        source = distribution/'deploy/hermes/plugins/mimi_memory'/name
        include(source, root/'app/deploy/hermes/plugins/mimi_memory'/name)
        include(source, root/'profiles'/profile/'plugins/mimi_memory'/name)
    return result
