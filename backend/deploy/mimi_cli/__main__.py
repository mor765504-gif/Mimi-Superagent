"""python -m deploy.mimi_cli install|doctor|status|uninstall|ops|ota --root <absolute-path>."""
import argparse
import json
from pathlib import Path
import sqlite3

from .doctor import observe
from .install import FakeExecutor, install, install_fence
from .status import status


def _extract_ops_env(ops_args):
    env_name = 'sandbox'
    for idx, tok in enumerate(ops_args):
        if tok == '--env' and idx + 1 < len(ops_args):
            env_name = ops_args[idx + 1]
        elif tok.startswith('--env='):
            env_name = tok.split('=', 1)[1]
    return env_name


def _run_ota_subcommand(ota_args):
    from datetime import datetime, timezone
    from .ota_client import (
        OtaClient,
        OtaClientError,
        OtaMigrationError,
        _atomic_symlink,
        _atomic_write_bytes,
        enforce_platform_ota_guard,
    )
    from .ota_publisher import AdminAuthRegistry, OtaPublisher, OtaPublisherError
    from .ota_tuf import VALID_CHANNELS, TufError, canonical_json, format_utc_timestamp

    cleaned = list(ota_args)
    if cleaned and cleaned[0] == '--':
        cleaned = cleaned[1:]

    ota_parser = argparse.ArgumentParser(prog='mimi-cli ota')
    ota_sub = ota_parser.add_subparsers(dest='ota_command', required=True)

    for cname in ('status', 'check', 'install'):
        p = ota_sub.add_parser(cname)
        p.add_argument('--root', type=Path, required=True)
        p.add_argument('--repo', action='append', default=[])
        p.add_argument('--channel', choices=VALID_CHANNELS, default=None)
        p.add_argument('--platform', default=None)
        p.add_argument('--arch', default=None)
        if cname == 'check':
            p.add_argument('--allow-downgrade', action='store_true')
        if cname == 'install':
            p.add_argument('--auto', action='store_true')

    p_rb = ota_sub.add_parser('rollback')
    p_rb.add_argument('--root', type=Path, required=True)

    p_cfg = ota_sub.add_parser('config')
    p_cfg.add_argument('--root', type=Path, required=True)
    p_cfg.add_argument('--auto-update', choices=('true', 'false'), default=None)
    p_cfg.add_argument('--channel', choices=VALID_CHANNELS, default=None)

    def _add_pub_common(p):
        p.add_argument('--repo-dir', type=Path, required=True)
        p.add_argument('--state-dir', type=Path, required=True)
        p.add_argument('--offline-keys-dir', type=Path, required=True)
        p.add_argument('--online-keys-dir', type=Path, required=True)
        p.add_argument('--actor', required=True)
        p.add_argument('--token', required=True)
        p.add_argument('--idempotency-key', required=True)

    p_init = ota_sub.add_parser('publish-init')
    _add_pub_common(p_init)

    p_pub = ota_sub.add_parser('publish')
    _add_pub_common(p_pub)
    p_pub.add_argument('--artifact', type=Path, required=True)
    p_pub.add_argument('--version', required=True)
    p_pub.add_argument('--channel', choices=VALID_CHANNELS, default='alpha')
    p_pub.add_argument('--platform', required=True)
    p_pub.add_argument('--arch', required=True)
    p_pub.add_argument('--candidate-sha', required=True)
    p_pub.add_argument('--paired-sha', required=True)
    p_pub.add_argument('--min-compatible-version', required=True)
    p_pub.add_argument('--db-schema-version', type=int, default=1)
    p_pub.add_argument('--migration-id', default='mig-1')
    p_pub.add_argument('--release-notes', default='')

    for cname in ('pause', 'resume'):
        p = ota_sub.add_parser(cname)
        _add_pub_common(p)
        p.add_argument('--channel', choices=VALID_CHANNELS, required=True)

    oargs = ota_parser.parse_args(cleaned)

    def _load_client(root: Path, repo=None, channel=None, platform=None, arch=None) -> OtaClient:
        cfg_path = root / 'tuf_state' / 'ota_config.json'
        saved = json.loads(cfg_path.read_text(encoding='utf-8')) if cfg_path.is_file() else {}
        urls = list(repo) if repo else list(saved.get('repo_urls') or ['http://127.0.0.1:0'])
        eff_channel = channel or saved.get('channel') or 'alpha'
        return OtaClient(
            install_root=root,
            repo_urls=urls,
            channel=eff_channel,
            platform=platform,
            arch=arch,
        )

    try:
        if oargs.ota_command == 'status':
            client = _load_client(oargs.root, oargs.repo, oargs.channel, oargs.platform, oargs.arch)
            try:
                ver = client.current_version()
            except OtaClientError:
                ver = None
            out = {
                'current_version': ver,
                'channel': client.channel,
                'auto_update': client.auto_update_enabled,
                'platform': client.platform,
                'arch': client.arch,
                'repo_urls': client.repo_urls,
            }
        elif oargs.ota_command == 'check':
            client = _load_client(oargs.root, oargs.repo, oargs.channel, oargs.platform, oargs.arch)
            cand = client.check_for_update(allow_downgrade=oargs.allow_downgrade)
            out = (
                {'update_available': False, 'candidate': None}
                if cand is None
                else {'update_available': True, 'target_name': cand.target_name, 'custom': cand.custom,
                      'eligibility_reason': cand.eligibility_reason}
            )
        elif oargs.ota_command == 'install':
            client = _load_client(oargs.root, oargs.repo, oargs.channel, oargs.platform, oargs.arch)
            out = client.apply_update(manual=not oargs.auto)
        elif oargs.ota_command == 'rollback':
            client = _load_client(oargs.root)
            enforce_platform_ota_guard(client.platform)
            interrupted = client.recover_interrupted_update()
            if interrupted is not None:
                out = interrupted
            else:
                with client._update_lock():
                    if not client.previous_link.is_symlink():
                        raise OtaClientError('no_rollback_target', 'no previous local LKG install available')
                    prev_dir = client.previous_link.resolve()
                    manifest_path = prev_dir / 'manifest.json'
                    if not prev_dir.is_dir() or not manifest_path.is_file():
                        raise OtaClientError('invalid_rollback_target', 'previous release directory or manifest missing')
                    prev_manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
                    prev_ver = str(prev_manifest['version'])
                    cur_ver = client.current_version()
                    live_schema, _ = client.store.schema_info()
                    prev_schema = int(prev_manifest.get('db_schema_version', 1))
                    if prev_schema < live_schema:
                        backups = sorted(
                            client.backups_dir.glob(f'{prev_ver}-to-{cur_ver}-*.sqlite3'),
                            key=lambda p: p.stat().st_mtime,
                            reverse=True,
                        )
                        if not backups:
                            raise OtaMigrationError(
                                'irreversible_schema_downgrade_refused',
                                f'no DB backup available to revert schema {live_schema} -> {prev_schema}',
                            )
                        client.store.restore_from(backups[0])
                    _atomic_symlink(prev_dir, client.current_link)
                    client.store.set_dispatch_mode('active')
                    now_ts = format_utc_timestamp(datetime.now(timezone.utc))
                    lkg = {
                        'version': prev_ver,
                        'release_path': str(prev_dir),
                        'db_schema_version': prev_schema,
                        'migration_id': str(prev_manifest.get('migration_id', 'rollback')),
                        'rolled_back_at': now_ts,
                    }
                    _atomic_write_bytes(client.lkg_path, canonical_json(lkg), mode=0o644)
                    client._record_history(
                        {
                            'event': 'manual_rollback',
                            'from_version': cur_ver,
                            'restored_version': prev_ver,
                            'timestamp': now_ts,
                        }
                    )
                    out = {
                        'status': 'rolled_back',
                        'from_version': cur_ver,
                        'active_version': prev_ver,
                        'release_path': str(prev_dir),
                    }
        elif oargs.ota_command == 'config':
            client = _load_client(oargs.root)
            cfg = client._load_config()
            if oargs.auto_update is not None:
                val = oargs.auto_update == 'true'
                client.set_auto_update(val)
                cfg['auto_update'] = val
            if oargs.channel is not None:
                cfg['channel'] = oargs.channel
            _atomic_write_bytes(client.config_path, canonical_json(cfg), mode=0o600)
            out = cfg
        else:
            auth = AdminAuthRegistry()
            auth.register(
                oargs.actor,
                oargs.token,
                ('repo:init', 'release:publish', 'channel:promote', 'rollout:manage', 'channel:pause', 'release:revoke'),
            )
            pub = OtaPublisher(
                repo_dir=oargs.repo_dir,
                state_dir=oargs.state_dir,
                offline_keys_dir=oargs.offline_keys_dir,
                online_keys_dir=oargs.online_keys_dir,
                auth_registry=auth,
            )
            if oargs.ota_command == 'publish-init':
                out = pub.initialize_repo(actor=oargs.actor, token=oargs.token, idempotency_key=oargs.idempotency_key)
            elif oargs.ota_command == 'publish':
                out = pub.publish_release(
                    actor=oargs.actor,
                    token=oargs.token,
                    artifact_path=oargs.artifact,
                    version=oargs.version,
                    channel=oargs.channel,
                    platform=oargs.platform,
                    arch=oargs.arch,
                    candidate_sha=oargs.candidate_sha,
                    paired_sha=oargs.paired_sha,
                    min_compatible_version=oargs.min_compatible_version,
                    db_schema_version=oargs.db_schema_version,
                    migration_id=oargs.migration_id,
                    release_notes=oargs.release_notes,
                    idempotency_key=oargs.idempotency_key,
                )
            elif oargs.ota_command == 'pause':
                out = pub.pause_channel(actor=oargs.actor, token=oargs.token, channel=oargs.channel,
                                        idempotency_key=oargs.idempotency_key)
            else:
                out = pub.resume_channel(actor=oargs.actor, token=oargs.token, channel=oargs.channel,
                                         idempotency_key=oargs.idempotency_key)
        print(json.dumps(out, sort_keys=True, ensure_ascii=False, default=str))
        return 0
    except (OtaClientError, OtaPublisherError, TufError, OSError, ValueError) as exc:
        print(json.dumps({'state': 'failed', 'code': getattr(exc, 'code', type(exc).__name__), 'reason': str(exc)}))
        return 2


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
    ops = commands.add_parser('ops', help='Role-separated commercial operations controller.')
    ops.add_argument('--root', type=Path, required=True)
    ops.add_argument('--db-path', type=Path)
    ops.add_argument('ops_args', nargs=argparse.REMAINDER)
    ota = commands.add_parser('ota', help='TUF-verified OTA client & publisher operations.')
    ota.add_argument('ota_args', nargs=argparse.REMAINDER)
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
    if args.command == 'ops':
        from .commercial_ops import CommercialOpsController, run_ops_cli
        from .hosted_metering import AccountBillingLedger, HostedMeteringError

        ops_args = list(args.ops_args)
        if ops_args and ops_args[0] == '--':
            ops_args = ops_args[1:]
        env_name = _extract_ops_env(ops_args)
        root = args.root.expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
        db_path = args.db_path.expanduser().resolve() if args.db_path else (root / 'commercial_billing.sqlite3')
        conn = sqlite3.connect(str(db_path))
        try:
            ledger = AccountBillingLedger(conn, default_environment=env_name)
            controller = CommercialOpsController(ledger, environment=env_name)
            out = run_ops_cli(ops_args, controller=controller)
            print(json.dumps(out, sort_keys=True, ensure_ascii=False, default=str))
            return 0
        except (HostedMeteringError, ValueError, OSError) as exc:
            print(json.dumps({'state': 'failed', 'code': getattr(exc, 'code', type(exc).__name__), 'reason': str(exc)}))
            return 2
        finally:
            conn.close()
    if args.command == 'ota':
        return _run_ota_subcommand(args.ota_args)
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
