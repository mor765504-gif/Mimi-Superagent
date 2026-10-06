"""Literal env export and isolated exec for host-configured P3/P4 stdio MCP.

No shell evaluation, ambient credential fallback or production integration.
Export creates a NEW owner-only file; root installs it with the desired group.
"""
import argparse
import os
from pathlib import Path
import re
import stat
import sys

from .client import client_from_env, normalize_env

COMMON = ('LUNA_PROVIDER', 'LUNA_MODEL', 'LUNA_REASONING_EFFORT')
PROVIDERS = {
    'openrouter': ('OPENROUTER_API_KEY', 'OPENROUTER_BASE_URL'),
    'azure': ('AZURE_OPENAI_API_KEY', 'AZURE_OPENAI_ENDPOINT'),
    'agy': ('AGY_SOCKET', 'LUNA_FALLBACK_MODEL', 'LUNA_FALLBACK_REASONING_EFFORT', 'OPENROUTER_API_KEY',
            'OPENROUTER_BASE_URL', 'LUNA_PROVIDER_ORDER', 'LUNA_REQUIRE_PARAMETERS'),
    'codex': ('LUNA_CODEX_AUTH_FILE', 'LUNA_CODEX_PROXY', 'LUNA_FALLBACK_MODEL',
              'LUNA_FALLBACK_REASONING_EFFORT', 'OPENROUTER_API_KEY', 'OPENROUTER_BASE_URL',
              'LUNA_PROVIDER_ORDER', 'LUNA_REQUIRE_PARAMETERS'),
}
REQUIRED = {'openrouter': ('OPENROUTER_API_KEY',),
            'azure': ('AZURE_OPENAI_API_KEY', 'AZURE_OPENAI_ENDPOINT'),
            'codex': ('LUNA_CODEX_AUTH_FILE',), 'agy': ('AGY_SOCKET',)}
SERVERS = {'public-research': 'adapters.public_research.mcp_server',
           'ebook-acquire': 'adapters.ebook_acquire.mcp_server'}
MAX_ENV_BYTES = 64 * 1024


def _read(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise RuntimeError('env file must be regular')
            # Only owner read/write and group read; no world access or group writes.
            if info.st_mode & 0o137 or info.st_uid not in (0, os.geteuid()):
                raise RuntimeError('unsafe permissions on env file')
            data = stream.read(MAX_ENV_BYTES + 1)
            if len(data) > MAX_ENV_BYTES:
                raise RuntimeError('env file exceeds size limit')
            return data.decode('utf-8')
    except (OSError, UnicodeError):
        raise RuntimeError('unreadable env file') from None


def _parse(body):
    result = {}
    for line in body.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        key, separator, value = line.partition('=')
        if not separator or not re.fullmatch(r'[A-Z][A-Z0-9_]*', key):
            raise RuntimeError('invalid env assignment')
        if key in result:
            raise RuntimeError('duplicate env variable')
        value = value.strip()
        if value.startswith(('"', "'")):
            if len(value) < 2 or value[-1] != value[0]:
                raise RuntimeError('invalid quoted env value')
            value = value[1:-1]
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise RuntimeError('invalid env value')
        result[key] = value
    return result


def selected_luna_env(values, *, strict=False):
    """Validate only the chosen provider; never build/call a model transport."""
    try:
        values = normalize_env(values)
    except ValueError:
        raise RuntimeError('conflicting INTELLIGENCE_* and LUNA_* variables') from None
    provider = values.get('LUNA_PROVIDER', '' if strict else 'openrouter')
    if provider not in PROVIDERS:
        raise RuntimeError('LUNA_PROVIDER must be openrouter, azure, codex or agy')
    allowed = set(COMMON + PROVIDERS[provider])
    if strict and set(values) - allowed:
        raise RuntimeError('unsupported variable in dedicated env file')
    selected = {'LUNA_PROVIDER': provider}
    selected.update({key: values[key] for key in COMMON + PROVIDERS[provider] if key in values})
    for key in ('LUNA_MODEL',) + REQUIRED[provider]:
        if not selected.get(key):
            raise RuntimeError('missing required variable: ' + key)
    try:
        client_from_env(selected)
    except (ValueError, TypeError):
        raise RuntimeError('invalid selected provider configuration') from None
    return selected


def load_luna_env(path, *, inherited=None):
    # inherited is deliberately ignored: credentials are exclusively file-bound.
    return selected_luna_env(_parse(_read(path)), strict=True)


def export_luna_env(source, target):
    selected = selected_luna_env(_parse(_read(source)))
    # Literal single-quoted values round-trip through our parser, not a shell.
    body = ''.join(key + "='" + value + "'\n" for key, value in selected.items())
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        raise RuntimeError('output already exists; choose a new staging file') from None
    except OSError:
        raise RuntimeError('cannot create export output') from None
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(body)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError:
        # Never leave a partial credential file presented as an export.
        os.unlink(target)
        raise RuntimeError('cannot write export output') from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='operation', required=True)
    export = commands.add_parser('export')
    export.add_argument('--source', required=True)
    export.add_argument('--output', required=True)
    launch = commands.add_parser('launch')
    launch.add_argument('--env-file', required=True)
    launch.add_argument('--server', required=True, choices=tuple(SERVERS))
    launch.add_argument('--bootstrap', required=True)
    launch.add_argument('--socket', required=True)
    launch.add_argument('--scope', required=True, choices=('secretary', 'frugal'))
    launch.add_argument('--host-path', help='Trusted, root-owned bootstrap module directory')
    args = parser.parse_args(argv)
    try:
        if args.operation == 'export':
            export_luna_env(args.source, args.output)
            return 0
        env = load_luna_env(args.env_file)
        root = Path(__file__).resolve().parents[2]
        paths = [str(root / 'core'), str(root)]
        if args.host_path:
            paths.append(str(Path(args.host_path).resolve()))
        # No os.environ merge: remove Hermes/Lark/Core/GitHub secrets, sessions,
        # proxies and Python injection variables before importing host code.
        env.update(PATH=os.defpath, PYTHONPATH=os.pathsep.join(paths),
                   PYTHONDONTWRITEBYTECODE='1', PYTHONUNBUFFERED='1')
        command = [sys.executable, '-m', SERVERS[args.server], '--bootstrap', args.bootstrap,
                   '--socket', args.socket, '--scope', args.scope]
        os.execve(sys.executable, command, env)
    except (RuntimeError, OSError) as error:
        message = str(error) if isinstance(error, RuntimeError) else 'cannot exec stdio MCP'
        print('p34wire startup: ' + message, file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
