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
    backend = commands.add_parser('backend', help='Headless, currently authorized Core operations.')
    backend.add_argument('backend_args', nargs=argparse.REMAINDER)
    plugins = commands.add_parser('plugins', help='Unified plugin gateway management with shared Core authority.')
    plugins.add_argument('--root', type=Path, required=True)
    plugins.add_argument('--principal', default='owner')
    plugins.add_argument('--profile', default='default')
    plugins.add_argument('--account', default='local')
    plugins.add_argument('plugin_args', nargs=argparse.REMAINDER)
    chat = commands.add_parser('chat', help='Standalone natural-language CLI.')
    chat.add_argument('chat_args', nargs=argparse.REMAINDER)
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
    backup = commands.add_parser('backup', help='Offline Core or Core+Lark bytes; no full-product backup.')
    backup_scope = backup.add_mutually_exclusive_group(required=True)
    backup_scope.add_argument('--core-only', action='store_true')
    backup_scope.add_argument('--core-lark', action='store_true')
    backup_scope.add_argument('--full', action='store_true')
    backup.add_argument('--root', type=Path, required=True)
    backup.add_argument('--destination', type=Path, required=True)
    backup.add_argument('--lark-state', type=Path)
    backup.add_argument('--lark-chat-id')
    restore = commands.add_parser('restore', help='Isolated offline restore or explicit NEW daily Brief authorization.')
    restore_scope = restore.add_mutually_exclusive_group(required=True)
    restore_scope.add_argument('--core-only', action='store_true')
    restore_scope.add_argument('--core-lark', action='store_true')
    restore_scope.add_argument('--full', action='store_true')
    restore.add_argument('--offline', action='store_true')
    restore.add_argument('--snapshot', type=Path)
    restore.add_argument('--target', type=Path, required=True)
    restore.add_argument('--authorize-new-brief', action='store_true',
                         help='Explicit current-host authorization of NEW daily Briefs only; no effects.')
    restore.add_argument('--host-config', type=Path)
    args = parser.parse_args(argv)
    if args.command == 'backend':
        from .backend_ops import main as backend_main
        return backend_main(args.backend_args)
    if args.command == 'plugins':
        from adapters.plugin_gateway.cli_surface import handle_cli_command
        from adapters.plugin_gateway.gateway import UnifiedPluginGateway
        plugin_args = [a for a in args.plugin_args if a != '--'] if args.plugin_args and args.plugin_args[0] == '--' else list(args.plugin_args)
        gateway = UnifiedPluginGateway(state_root=args.root.expanduser().resolve())
        try:
            identity = {
                'authenticated': True,
                'principal': args.principal,
                'profile': args.profile,
                'account': args.account,
            }
            out = handle_cli_command(gateway, identity, plugin_args)
        finally:
            gateway.shutdown()
        print(json.dumps(out, sort_keys=True, ensure_ascii=False))
        return 0 if out.get('ok', True) else 1
    if args.command == 'chat':
        from .chat_cli import main as chat_main
        return chat_main(args.chat_args)
    if args.command == 'backup':
        if args.core_lark and (args.lark_state is None or not args.lark_chat_id):
            parser.error('--core-lark backup requires --lark-state and --lark-chat-id')
        if not args.core_lark and (args.lark_state is not None or args.lark_chat_id is not None):
            parser.error('Lark inputs require --core-lark')
    if args.command == 'restore':
        if args.authorize_new_brief:
            if not args.core_lark or args.host_config is None or args.snapshot is not None or args.offline:
                parser.error('--authorize-new-brief requires --core-lark --host-config and no --snapshot/--offline')
        elif not args.offline or args.snapshot is None or args.host_config is not None:
            parser.error('isolated restore requires --offline --snapshot and no --host-config')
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
            with install_fence(args.root) as fence:
                if args.full:
                    from .capabilities import recovery_operation
                    result = recovery_operation('backup', root=args.root,
                                                destination=args.destination, fence=fence)
                else:
                    from .recovery import backup_core, backup_core_lark
                    result = (backup_core(args.root, args.destination, fence=fence) if args.core_only else
                          backup_core_lark(args.root,args.destination,fence=fence,
                              lark_state=args.lark_state,lark_chat_id=args.lark_chat_id))
        elif args.command == 'restore':
            if args.full:
                result = dict(state='blocked', scope='full', reason='offline_restore_unavailable',
                              full_ready=False, runtime_activated=False, activation_status='blocked')
            else:
                from .recovery import restore_core_isolated, restore_core_lark_isolated, authorize_lark_brief
                result = (authorize_lark_brief(args.target,args.host_config) if args.authorize_new_brief else
                      restore_core_isolated(args.snapshot,args.target) if args.core_only else
                      restore_core_lark_isolated(args.snapshot,args.target))
        else:
            result = observe(args.root) if args.command == 'doctor' else status(args.root)
        print(json.dumps(result, sort_keys=True))
        if args.command in ('backup', 'restore'):
            if args.full:
                from .capabilities import full_operation_succeeded
                return 0 if full_operation_succeeded(result, args.command) else 1
            expected = ('backed_up_core' if args.command == 'backup' else 'restored_offline_core')
            if args.core_lark:
                expected = ('backed_up_core_lark' if args.command == 'backup' else
                            'authorized_new_daily_brief' if args.authorize_new_brief else 'restored_offline_core_lark')
            return 0 if (result.get('state') == expected and result.get('scope') == ('core_lark' if args.core_lark else 'core_only')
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
