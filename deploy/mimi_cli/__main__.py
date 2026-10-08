"""python -m deploy.mimi_cli install|doctor|status|uninstall --root <absolute-path>."""
import argparse
import json
from pathlib import Path

from .doctor import observe
from .install import FakeExecutor, install, install_fence
from .status import status


def main(argv=None):
    parser = argparse.ArgumentParser(description='Mimi local foundation; service activation is a later gate.')
    commands = parser.add_subparsers(dest='command', required=True)
    setup = commands.add_parser('install')
    setup.add_argument('--root', type=Path, required=True)
    setup.add_argument('--config', type=Path, required=True)
    setup.add_argument('--executor', choices=('plan', 'fake'), default='plan')
    setup.add_argument('--fake-fail', choices=('daemon-reload', 'enable:mimi-core.service'))
    successor = commands.add_parser('update')
    successor.add_argument('--root', type=Path, required=True)
    successor.add_argument('--config', type=Path, required=True)
    successor.add_argument('--backup-dir', type=Path, required=True)
    successor.add_argument('--synthetic-core', action='store_true')
    for command in ('doctor', 'status'):
        commands.add_parser(command).add_argument('--root', type=Path, required=True)
    removal = commands.add_parser('uninstall')
    removal.add_argument('--root', type=Path, required=True)
    removal.add_argument('--inventory', type=Path)
    removal.add_argument('--executor', choices=('plan', 'fake'), default='plan')
    removal.add_argument('--fake-fail', choices=('stop:mimi-core.service', 'disable:mimi-core.service',
                                               'remove:mimi-core.service', 'daemon-reload'))
    removal.add_argument('--wipe-data', action='store_true')
    removal.add_argument('--confirm-wipe-data', action='store_true')
    backup = commands.add_parser('backup', help='Offline Core bytes only; no full-product backup.')
    backup.add_argument('--core-only', action='store_true', required=True)
    backup.add_argument('--root', type=Path, required=True)
    backup.add_argument('--destination', type=Path, required=True)
    restore = commands.add_parser('restore', help='Restore Core bytes into a new isolated target only.')
    restore.add_argument('--core-only', action='store_true', required=True)
    restore.add_argument('--offline', action='store_true', required=True)
    restore.add_argument('--snapshot', type=Path, required=True)
    restore.add_argument('--target', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == 'install':
            if args.fake_fail and args.executor != 'fake':
                raise ValueError('fake_failure_requires_fake_executor')
            result = install(args.root, args.config,
                             executor=FakeExecutor(args.fake_fail) if args.executor == 'fake' else None)
        elif args.command == 'update':
            from .update import update
            result = update(args.root, args.config, args.backup_dir, synthetic_core=args.synthetic_core)
        elif args.command == 'uninstall':
            from .uninstall import uninstall
            if args.fake_fail and args.executor != 'fake':
                raise ValueError('fake_failure_requires_fake_executor')
            result = uninstall(args.root, args.inventory,
                               executor=FakeExecutor(args.fake_fail) if args.executor == 'fake' else None,
                               wipe_data=args.wipe_data, confirm_wipe_data=args.confirm_wipe_data)
        elif args.command == 'backup':
            from .recovery import backup_core
            with install_fence(args.root) as fence:
                result = backup_core(args.root, args.destination, fence=fence)
        elif args.command == 'restore':
            from .recovery import restore_core_isolated
            result = restore_core_isolated(args.snapshot, args.target)
        else:
            result = observe(args.root) if args.command == 'doctor' else status(args.root)
        print(json.dumps(result, sort_keys=True))
        if args.command in ('backup', 'restore'):
            expected = 'backed_up_core' if args.command == 'backup' else 'restored_offline_core'
            return 0 if (result.get('state') == expected and result.get('scope') == 'core_only'
                         and result.get('full_ready') is False and result.get('runtime_activated') is False
                         and result.get('activation_status') == 'blocked') else 1
        if (args.command == 'update' and args.synthetic_core
                and result['state'] == 'updated_local_core' and result.get('full_ready') is False
                and result.get('health_scope') == 'synthetic_core'):
            return 0
        return 0 if result['state'] in ('prepared', 'healthy', 'uninstalled') else 1
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        # Emit finite local reasons only; never dump JSON values, secret paths or remote text.
        reason = str(exc) if isinstance(exc, ValueError) and str(exc).replace('_', '').isalnum() else type(exc).__name__
        print(json.dumps({'state': 'failed', 'reason': reason}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
