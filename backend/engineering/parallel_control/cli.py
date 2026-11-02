"""P8 public host-bound CLI. No automatic dispatch, deployment or model calls.

A private host_binding.py defines bind(state_root) -> ControlHost. This is trusted
host code, not a descriptor field or a model-selected import. Same-UID bindings
remain ADVISORY. Command output is a bounded projection, never raw host config.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import stat
import sys

from . import ControlHost, FEATURES
from .contracts import Operation, from_wire
from .effects import EffectRejected
from .target_guard import TargetBusy, private_root

# Only fixed diagnostics may reach stderr. Host exceptions, decoder errors and
# KeyError messages can contain credentials or private descriptor values.
_SAFE_DIAGNOSTICS = frozenset((
    'invalid host feature binding', 'explicit host feature booleans required',
    'autonomous capabilities are not connected in P8',
    'host file must not use symlinks', 'host file requires host ownership and mode 0600',
    'host bind must return ControlHost', 'approved descriptor basename required',
    'host approval directories must already exist', 'invalid approved operation descriptor',
    'rollback needs the owning host writer and authority',
    'rollback requires the actual writer authority', 'host stop-new-writes failed',
    'controlled effects are off or unbound', 'effect sink must use the owning host authority',
    'approved descriptor controller binding is stale', 'explicit absolute host state root required',
    'physical target is still locked',
))


def _diagnostic(exc):
    if isinstance(exc, OSError) and type(exc.errno) is int:
        # Use the OS message, never an exception's private filename/host text.
        message = f'[Errno {exc.errno}] {os.strerror(exc.errno)}'
    elif str(exc) in _SAFE_DIAGNOSTICS:
        message = str(exc)
    else:
        message = '[private exception message redacted]'
    print(f'{type(exc).__name__}: {message}', file=sys.stderr)


def capability_manifest():
    """Per-surface facts; cooperative locks do not prove credential isolation."""
    guarded = ('controlled-run.sh', 'cli controlled-run')
    unguarded = ('vps-run.yml', 'deploy/gha/RUN', 'manual-ssh', 'direct-local-script')
    return {'enforcement_mode': 'ADVISORY', 'entrypoints': [
        {'entrypoint': name, 'guarded': name in guarded,
         'connected': name in guarded, 'enforcement_mode': 'ADVISORY'}
        for name in (*guarded, *unguarded)]}


def _private_file(path: Path):
    if path.resolve() != path:
        raise ValueError('host file must not use symlinks')
    info = path.stat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
        raise ValueError('host file requires host ownership and mode 0600')


def _load_host(root: Path):
    binding = root / 'host_binding.py'
    if not binding.exists():
        return None
    private_root(root)
    _private_file(binding)
    spec = importlib.util.spec_from_file_location('_parallel_control_host_binding', binding)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    host = module.bind(root)
    if not isinstance(host, ControlHost):
        raise ValueError('host bind must return ControlHost')
    return host


def _descriptor(root: Path, name: str):
    # A descriptor cannot supply argv, shell, credentials or a factory location.
    if not name or Path(name).name != name or name in ('.', '..'):
        raise ValueError('approved descriptor basename required')
    approved = root / 'approved'
    if not root.is_dir() or not approved.is_dir():
        raise ValueError('host approval directories must already exist')
    private_root(root)
    private_root(approved)
    path = approved / name
    _private_file(path)
    body = json.loads(path.read_text())
    if (not isinstance(body, dict)
            or set(body) != {'principal_ref', 'controller_epoch', 'operation'}
            or not isinstance(body['principal_ref'], str)
            or type(body['controller_epoch']) is not int):
        raise ValueError('invalid approved operation descriptor')
    return body, from_wire(Operation, body['operation'])


def _status(host):
    features = {name: False for name in FEATURES}
    mode = 'OBSERVE_ONLY'
    output = {'enforcement_mode': mode, 'features': features, 'state': 'unbound'}
    if host is not None:
        mode = host.authority.enforcement_mode if host.authority is not None else mode
        view = host.client.snapshot(host.repo_id)
        output.update(enforcement_mode=mode, state='bound', revision=view.revision,
                      controller_epoch=view.controller_epoch, counts={
                          'tasks': len(view.tasks), 'attempts': len(view.attempts),
                          'operations': len(view.operations),
                          'unknown_operations': sum(op.state == 'UNKNOWN' for op in view.operations),
                          'claims': len(view.claims)})
        features.update(host.features)
    return output


def _rollback(host):
    if host is None or host.store is None or host.authority is None:
        raise ValueError('rollback needs the owning host writer and authority')
    if host.store.authority is not host.authority:
        raise ValueError('rollback requires the actual writer authority')
    principal, epoch = host.authority._bootstrap
    result = host.store.stop_controller_writes(host.repo_id, principal, epoch,
                                              host_authority=host.authority)
    if result.status != 'ok':
        raise EffectRejected('host stop-new-writes failed')
    host.features.clear()
    return {'status': 'ok', 'controller_epoch': epoch, 'new_writes_allowed': False,
            'features': {name: False for name in FEATURES}}


def _controlled_run(host, body, operation):
    if (host is None or host.effects is None or host.authority is None
            or not host.features.get('controlled_effects', False)
            or host.authority.enforcement_mode == 'OBSERVE_ONLY'):
        raise ValueError('controlled effects are off or unbound')
    if host.effects.adapter.authority is not host.authority:
        raise ValueError('effect sink must use the owning host authority')
    context = host.authority.issue_context(body['principal_ref'])
    if context.repo_id != host.repo_id or context.controller_epoch != body['controller_epoch']:
        raise EffectRejected('approved descriptor controller binding is stale')
    prepared = host.effects.prepare(operation, context)
    current = host.effects.adapter.operation(operation.op_id)
    if current.state in ('SUCCEEDED', 'FAILED', 'UNKNOWN', 'RUNNING'):
        receipt = host.effects.reconcile(operation.op_id)
    else:
        receipt = host.effects.execute(prepared.prepared_ref)
    # Raw driver refs/reasons and descriptor contents stay private.
    return {'status': 'ok' if receipt.state == 'SUCCEEDED' else 'unknown' if receipt.state == 'UNKNOWN' else 'failed',
            'state': receipt.state}


def main(argv=None, *, host: ControlHost | None = None):
    parser = argparse.ArgumentParser(description='Development-side parallel control (capabilities default off)')
    parser.add_argument('--state-root', required=True, type=Path)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('status', 'capabilities', 'rollback'):
        commands.add_parser(name)
    run = commands.add_parser('controlled-run')
    run.add_argument('--descriptor', required=True, help='basename under private state-root/approved/')
    args = parser.parse_args(argv)
    owned = None
    try:
        if not args.state_root.is_absolute() or args.state_root.resolve() != args.state_root:
            raise ValueError('explicit absolute host state root required')
        descriptor = _descriptor(args.state_root, args.descriptor) if args.command == 'controlled-run' else None
        # Capabilities is a static entrypoint inventory, no host code or state I/O.
        if args.command != 'capabilities' and host is None:
            owned = host = _load_host(args.state_root)
        if args.command == 'status':
            result = _status(host)
        elif args.command == 'capabilities':
            result = capability_manifest()
        elif args.command == 'rollback':
            result = _rollback(host)
        else:
            result = _controlled_run(host, *descriptor)
        print(json.dumps(result, sort_keys=True))
        return 0 if result.get('status', 'ok') == 'ok' else 1
    except TargetBusy as exc:
        _diagnostic(exc)
        print(json.dumps({'status': 'blocked', 'reason': 'physical target is still locked'}))
        return 1
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, ImportError, AttributeError) as exc:
        _diagnostic(exc)
        print(json.dumps({'status': 'denied', 'reason': 'host binding unavailable or command denied'}))
        return 1
    finally:
        if owned is not None and owned.close is not None:
            owned.close()


if __name__ == '__main__':
    raise SystemExit(main())
