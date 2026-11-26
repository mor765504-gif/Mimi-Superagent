"""Jeon/Mimi headless Core operations CLI, not a second service or scheduler.

The only invocable surface in v1 is the *reviewed* Core named-tool subset.
Every call uses the existing installed Core UDS plus its current, host-created
invocation binding. This module does not open a Store, start Hermes, import the
UI, mint an identity, or make host-only service operations callable.
"""
import argparse
import json
import os
from pathlib import Path
import stat
import sys

CONTRACT = 'mimi-backend-cli/1'
_MAX_JSON = 1024 * 1024


class CliRefusal(ValueError):
    """Finite machine-readable refusal; never include caller data or secrets."""


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise CliRefusal('duplicate_json_key')
        result[key] = value
    return result


def _invalid_constant(_value):
    raise CliRefusal('non_finite_json_number')


def _json_object(raw):
    if len(raw) > _MAX_JSON:
        raise CliRefusal('json_input_too_large')
    try:
        value = json.loads(raw, object_pairs_hook=_unique_object,
                           parse_constant=_invalid_constant)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CliRefusal('invalid_json_input') from exc
    if type(value) is not dict:
        raise CliRefusal('json_object_required')
    return value


def _private_path(path, *, directory):
    try:
        info = path.lstat()
    except OSError as exc:
        raise CliRefusal('private_runtime_path_missing') from exc
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if (not expected(info.st_mode) or info.st_uid != os.getuid()
            or (info.st_mode & 0o077)):
        raise CliRefusal('private_owned_runtime_path_required')


def _binding(state_root):
    """Use only the product's owner-created native invocation receipt, not UI input.

    This is an operator CLI for the locally trusted account. Do not hand its
    arguments, reference or state-root access to a model-controlled process.
    """
    root = Path(state_root).expanduser()
    if not root.is_absolute() or '..' in root.parts:
        raise CliRefusal('absolute_state_root_required')
    _private_path(root, directory=True)
    # ProductRuntime canonicalizes state-root before writing its socket receipt.
    root = root.resolve(strict=True)
    _private_path(root, directory=True)
    authority = root / 'authority'
    _private_path(authority, directory=True)
    binding_path = authority / 'native-binding.json'
    _private_path(binding_path, directory=False)
    try:
        raw = binding_path.read_bytes()
        binding = _json_object(raw)
        contexts = binding.get('contexts')
        owner = contexts.get('owner') if type(contexts) is dict else None
        expected_socket = str(root / 'core.sock')
        if (type(owner) is not dict or type(owner.get('reference')) is not str
                or len(owner['reference']) < 32 or owner.get('socket') != expected_socket):
            raise CliRefusal('native_binding_invalid')
        return expected_socket, owner['reference']
    except OSError as exc:
        raise CliRefusal('native_binding_unreadable') from exc


def _surface():
    """Code inventory only; an implementation is not live host availability."""
    from assisthub_core.tools.registry import IMPLEMENTED_TOOLS
    from assisthub_core.tools import EXPOSED_TOOLS
    from assisthub_core.tools.authority import CAPABILITIES
    from assisthub_core.contracts import NAMED_TOOLS
    from assisthub_core.core_protocol import UI26_HOST_OPS, ENTERPRISE_HOST_OPS
    return (tuple(IMPLEMENTED_TOOLS), frozenset(EXPOSED_TOOLS),
            dict(CAPABILITIES), dict(NAMED_TOOLS),
            tuple(UI26_HOST_OPS), tuple(ENTERPRISE_HOST_OPS))


def catalogue():
    implemented, reviewed, capabilities, levels, ui26, enterprise = _surface()
    return {
        'contract': CONTRACT,
        'evidence_scope': 'checkout_code_inventory_not_runtime_health',
        'core_tools': [
            dict(name=name, authority_domain=(capabilities[name][0] if name in capabilities else None),
                 permission_level=levels.get(name),
                 cli_policy=('reviewed' if name in reviewed else 'not_exposed'))
            for name in implemented],
        'host_only': [dict(domain=name, cli_policy='not_exposed',
                           reason='requires_domain_specific_current_host_adapter')
                      for name in (*ui26, *enterprise)],
        'other_surfaces': [
            dict(domain='hermes_native_sessions', cli_policy='not_exposed',
                 reason='requires_native_session_and_lineage_port'),
            dict(domain='mimi_execution', cli_policy='not_exposed',
                 reason='requires_execution_port_and_current_authority'),
            dict(domain='product_lifecycle', cli_policy='separate_existing_cli',
                 command='python -m deploy.mimi_cli.mimi_harness'),
            dict(domain='foundation_lifecycle', cli_policy='separate_existing_cli',
                 command='python -m deploy.mimi_cli')],
    }


def _client(state_root, client_factory=None):
    socket_path, ref = _binding(state_root)
    if client_factory is None:
        from assisthub_core.core_protocol import CoreClient
        client_factory = CoreClient
    # The trusted Core host minted and renews this ref. No local alias grant.
    return client_factory(socket_path, binding_ref=ref)


def _available(client):
    implemented, reviewed, *_ = _surface()
    actual = client.tool_discovery()  # Host revalidates identity, permit and lease.
    if type(actual) is not list or any(type(name) is not str for name in actual):
        raise CliRefusal('core_discovery_invalid')
    current = set(actual)
    return [name for name in implemented if name in reviewed and name in current]


def _read_arguments(args):
    if args.args_json is not None:
        return _json_object(args.args_json.encode('utf-8'))
    if args.args_file is None:
        return {}
    try:
        if args.args_file == '-':
            raw = sys.stdin.buffer.read(_MAX_JSON + 1)
        else:
            with open(args.args_file, 'rb') as stream:
                raw = stream.read(_MAX_JSON + 1)
    except OSError as exc:
        raise CliRefusal('json_argument_file_unreadable') from exc
    return _json_object(raw)


def _emit(out, value):
    out.write(json.dumps(value, ensure_ascii=False, sort_keys=True) + '\n')


def _node_seam_status(state_root):
    root = Path(state_root).expanduser()
    if not root.is_absolute() or '..' in root.parts:
        raise CliRefusal('absolute_state_root_required')
    _private_path(root, directory=True)
    root = root.resolve(strict=True)
    _private_path(root, directory=True)
    seam_dir = root / 'node-seam'
    if not seam_dir.exists() and not seam_dir.is_symlink():
        return {
            'contract': CONTRACT,
            'source': 'local_node_seam_registry',
            'initialized': False,
            'nodes': {},
            'leases': {},
            'artifacts': {},
        }
    from .mimi_node_seam import NodeSeamError, NodeSeamRegistry
    try:
        snap = NodeSeamRegistry(root).snapshot()
    except NodeSeamError as exc:
        raise CliRefusal(exc.code) from exc
    return {
        'contract': CONTRACT,
        'source': 'local_node_seam_registry',
        'initialized': True,
        **snap,
    }


def main(argv=None, *, client_factory=None, out=None):
    out = out if out is not None else sys.stdout
    parser = argparse.ArgumentParser(prog='mimi backend', description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('catalog', help='Inspect source registered operations; no runtime claim.')
    window = commands.add_parser('console', help='Interactive local operator window; no new authority.')
    window.add_argument('--state-root', required=True)
    live = commands.add_parser('list', help='Show reviewed Core operations currently authorized.')
    live.add_argument('--state-root', required=True)
    nodes = commands.add_parser('nodes', help='Inspect local node seam registrations, leases, and artifacts.')
    nodes.add_argument('--state-root', required=True)
    invoke = commands.add_parser('call', help='Call one reviewed, currently authorized Core tool.')
    invoke.add_argument('name')
    invoke.add_argument('--state-root', required=True)
    arguments = invoke.add_mutually_exclusive_group()
    arguments.add_argument('--args-json', help='JSON object; prefer --args-file for private data.')
    arguments.add_argument('--args-file', help='JSON object file, or - for stdin.')
    args = parser.parse_args(argv)
    try:
        if args.command == 'console':
            from .console import run
            return run(args.state_root, output=out, client_factory=client_factory)
        if args.command == 'catalog':
            _emit(out, catalogue())
            return 0
        if args.command == 'nodes':
            _emit(out, _node_seam_status(args.state_root))
            return 0
        client = _client(args.state_root, client_factory)
        names = _available(client)
        if args.command == 'list':
            _emit(out, dict(contract=CONTRACT, source='live_core_authority',
                            operations=names))
            return 0
        if args.name not in names:
            raise CliRefusal('operation_not_reviewed_or_currently_authorized')
        arguments = _read_arguments(args)
        # Do not special-case approvals, side effects or replay: Core owns them.
        response = client.tool(args.name, arguments)
        _emit(out, dict(contract=CONTRACT, operation=args.name, response=response))
        # An unknown or partial business outcome is not a successful invocation.
        outcome = response.get('capability_outcome') if type(response) is dict else None
        return 0 if (type(response) is dict and response.get('status') in ('ok', 'empty')
                     and outcome in (None, 'ok', 'empty')) else 1
    except CliRefusal as exc:
        _emit(out, dict(contract=CONTRACT, state='refused', reason=str(exc)))
        return 2
    except (OSError, ValueError, ImportError, TypeError, RuntimeError) as exc:
        # CoreError/CoreUnavailable are RuntimeError/Exception subclasses in
        # some releases; never serialize their message or caller input.
        _emit(out, dict(contract=CONTRACT, state='unavailable', reason=type(exc).__name__))
        return 3
    except Exception as exc:  # Native socket exception and CoreError variants.
        _emit(out, dict(contract=CONTRACT, state='unavailable', reason=type(exc).__name__))
        return 3


if __name__ == '__main__':
    raise SystemExit(main())
