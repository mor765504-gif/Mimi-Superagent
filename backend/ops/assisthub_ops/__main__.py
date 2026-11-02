"""CLI: python -m assisthub_ops {run|status|migrate|test-alert}

run         one probe cycle (systemd timer, every minute). Zero model calls.
status      print the ops_health view.
migrate     apply ops/migrations/*.sql (owner role).
test-alert  send one Telegram message to verify the channel.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import collect
from .localstate import LocalState
from .notify import Healthchecks, Telegram
from .probe import run_cycle

MIGRATIONS = sorted((Path(__file__).resolve().parents[1] / 'migrations').glob('*.sql'))


def _connect(url, autocommit=True):
    import psycopg
    from psycopg.rows import dict_row
    return psycopg.connect(url, row_factory=dict_row, autocommit=autocommit, connect_timeout=10,
                           keepalives=1, keepalives_idle=30)


def _channels():
    telegram = Telegram(os.environ.get('TELEGRAM_BOT_TOKEN', ''), os.environ.get('TELEGRAM_CHAT_ID', ''))
    try:
        hc = Healthchecks(os.environ.get('HEALTHCHECKS_PING_URL', ''))
    except ValueError:
        hc = Healthchecks('')
    return telegram, hc


def cmd_run() -> int:
    now = datetime.now(timezone.utc)
    telegram, hc = _channels()
    state = LocalState(Path(os.environ.get('STATE_DIRECTORY', '/var/lib/assisthub-ops')) / 'state.json')
    system, cfg = collect.real_system(), collect.Config(
        wa_health=os.environ.get('OPS_WA_HEALTH', collect.Config.wa_health),
        moodle_health=os.environ.get('OPS_MOODLE_HEALTH', collect.Config.moodle_health),
        api_url=os.environ.get('OPS_API_URL', collect.Config.api_url))
    local = collect.gather_local(system, cfg, now)
    try:
        with _connect(os.environ['DATABASE_URL']) as conn:
            from .store import PgStore
            store = PgStore(conn)
            components = store.components()
            desired = {c['component_id']: c['desired_state'] for c in components}
            expectations = {c['component_id']: c['expectations'] for c in components}
            observations = collect.gather_db(conn, system, now, local, desired, expectations)
            summary = run_cycle(store, observations, telegram, now)
    except Exception as exc:  # noqa: BLE001 - database down must still alert
        failed = [f'{h.component_id}:{h.reason_code}' for h in local if h.health == 'failed']
        if state.record_db_failure() == 'alert':
            ok, _ = telegram.send('🔴 AssistHub · 巡检无法连接 Neon 数据库\n'
                                  + (f'本机发现故障：{", ".join(failed)[:400]}' if failed else '本机其他检查正常'))
            if not ok:
                state.undo_alert_flag()
        hc.ping(fail=True, message=f'database_unreachable:{type(exc).__name__}')
        print(json.dumps({'at': now.isoformat(), 'database': 'unreachable', 'error_type': type(exc).__name__, 'local_failed': failed}))
        return 1
    if state.record_db_success() == 'recovered':
        telegram.send('✅ AssistHub · 巡检已恢复连接 Neon 数据库')
    hc.ping()
    quiet = not (summary['opened'] or summary['resolved'] or summary['notified'] or summary['notify_errors'] or summary['unregistered'])
    if not quiet or now.minute % 15 == 0:
        print(json.dumps({'at': now.isoformat(), **summary}))
    return 0


def cmd_status() -> int:
    with _connect(os.environ['DATABASE_URL']) as conn:
        from .store import PgStore
        for row in PgStore(conn).health_view():
            incident = f"  incident#{row['open_incident_id']} {row['incident_severity']}" if row['open_incident_id'] else ''
            print(f"{row['health']:<15}{row['component_id']:<22}{row['reason_code']:<28}{(row['summary'] or '')[:70]}{incident}")
    return 0


def cmd_migrate() -> int:
    with _connect(os.environ['DATABASE_URL'], autocommit=True) as conn:
        with conn.transaction():  # SET LOCAL cannot leak through the Neon pooler
            conn.execute('SET LOCAL search_path TO public')
            for migration in MIGRATIONS:
                conn.execute(migration.read_text())
                print('migrated', migration.name)
    return 0


def cmd_test_alert() -> int:
    telegram, _ = _channels()
    ok, error = telegram.send('🧪 AssistHub 巡检测试消息（可以忽略）')
    print('sent' if ok else f'failed {error}')
    return 0 if ok else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog='assisthub_ops')
    parser.add_argument('command', choices=['run', 'status', 'migrate', 'test-alert'])
    args = parser.parse_args(argv)
    return {'run': cmd_run, 'status': cmd_status, 'migrate': cmd_migrate, 'test-alert': cmd_test_alert}[args.command]()


if __name__ == '__main__':
    sys.exit(main())
