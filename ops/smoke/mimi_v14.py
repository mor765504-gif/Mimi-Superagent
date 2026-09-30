#!/usr/bin/env python3
"""Offline-only schema >=14 checks over the service-group socket and read-only SQLite.

No Core imports: importing/starting Store or server could migrate a database.
Every IPC send passes the explicit policy below, including nested tool names.
"""
import argparse
import contextlib
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import socket
import sqlite3
import time
import uuid


MIN_SCHEMA = 14
CONTRACT_VERSION = '1.0'
MAX_LINE_BYTES = 8 * 1024 * 1024
# Audited at e949810. A read/get prefix is NOT an authorization rule.
READ_ONLY_OPS = frozenset(('ping', 'tool', 'learning'))
READ_ONLY_TOOLS = (
    'get_source_health', 'get_system_overview', 'get_ai_cost', 'get_tasks',
    'get_waiting', 'get_schedule', 'get_actions', 'get_inbox', 'get_context',
    'get_subscriptions',
)
READ_ONLY_OPERATIONS = frozenset((('learning', 'query_records'),))
NEW_TABLES = {
    9: ('subscription_assets', 'subscription_asset_versions', 'subscription_observations',
        'subscription_requests', 'subscription_reminders', 'subscription_notifications'),
    10: ('research_requests', 'research_results', 'research_attempt_usage'),
    11: ('resource_requests', 'resource_snapshots', 'resource_acquisitions',
         'resource_artifacts', 'resource_deliveries'),
    12: ('school_artifacts', 'school_units', 'school_authorizations', 'school_enrollments',
         'school_unit_jobs', 'school_records', 'school_attempts'),
    13: ('secretary_skill_candidates', 'secretary_skill_approvals', 'secretary_skill_releases',
         'secretary_skill_heads', 'secretary_skill_locks', 'secretary_skill_revoked_sources',
         'secretary_skill_receipts', 'secretary_skill_withdrawals', 'secretary_skill_reviews',
         'secretary_skill_proposals'),
    14: ('p7_requests', 'p7_candidates'),
    15: ('day_plans',),
}
TOOL_FIELDS = frozenset(('tool', 'contract_version', 'status', 'as_of', 'freshness_s',
                         'coverage_gaps', 'pending_count', 'data', 'evidence', 'error'))


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    reason: str
    skipped: bool = False


class SmokeError(Exception):
    """Messages are fixed local reason codes, never raw peer/SQLite messages."""


class ReadOnlyViolation(SmokeError):
    pass


def authorize_request(op, args):
    """Deny before socket creation. Only the fixed smoke recipes are permitted."""
    if not isinstance(op, str) or op not in READ_ONLY_OPS or not isinstance(args, dict):
        raise ReadOnlyViolation('read_only_policy_rejected')
    if op == 'ping' and args == {}:
        return
    if op == 'tool' and set(args) == {'name', 'args'}:
        if args['name'] in READ_ONLY_TOOLS and args['args'] == {}:
            return
    if op == 'learning' and set(args) == {'scope', 'operation', 'args'}:
        if (isinstance(args['operation'], str) and (op, args['operation']) in READ_ONLY_OPERATIONS
                and args['scope'] == 'secretary-school'):
            if args['args'] == {'query': 'v14 smoke', 'limit': 1}:
                return
    raise ReadOnlyViolation('read_only_policy_rejected')


class ReadOnlyClient:
    def __init__(self, socket_path, timeout=5.0):
        self.socket_path, self.timeout = str(socket_path), timeout

    def call(self, op, args=None):
        # Snapshot the payload before checking: the validated bytes are the sent bytes.
        try:
            args = json.loads(json.dumps({} if args is None else args, allow_nan=False))
        except (TypeError, ValueError):
            raise ReadOnlyViolation('read_only_policy_rejected') from None
        authorize_request(op, args)
        request_id = uuid.uuid4().hex
        payload = (json.dumps(dict(v='1', id=request_id, op=op, args=args)) + '\n').encode()
        deadline = time.monotonic() + self.timeout
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
                peer.settimeout(self.timeout)
                peer.connect(self.socket_path)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise SmokeError('socket_timeout')
                peer.settimeout(remaining)
                peer.sendall(payload)
                received = bytearray()
                while not received.endswith(b'\n'):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise SmokeError('socket_timeout')
                    peer.settimeout(remaining)
                    chunk = peer.recv(min(65536, MAX_LINE_BYTES + 1 - len(received)))
                    if not chunk:
                        raise SmokeError('socket_incomplete_response')
                    received.extend(chunk)
                    if len(received) > MAX_LINE_BYTES:
                        raise SmokeError('socket_response_too_large')
        except socket.timeout:
            raise SmokeError('socket_timeout') from None
        except OSError:
            raise SmokeError('socket_unreachable_or_permission_denied') from None
        try:
            response = json.loads(received)
        except (ValueError, UnicodeDecodeError):
            raise SmokeError('invalid_socket_json') from None
        if not isinstance(response, dict) or set(response) != {'v', 'id', 'ok', 'result', 'error'}:
            raise SmokeError('invalid_socket_envelope')
        if response['v'] != '1' or response['id'] != request_id or type(response['ok']) is not bool:
            raise SmokeError('invalid_socket_envelope')
        if not response['ok']:
            error = response['error']
            if (response['result'] is not None or not isinstance(error, dict)
                    or set(error) != {'code', 'message'}
                    or not isinstance(error['code'], str) or not isinstance(error['message'], str)):
                raise SmokeError('invalid_socket_envelope')
            # Match fixed protocol values only; never forward peer error text.
            if (op == 'learning' and error == {'code': 'SERVICE_UNAVAILABLE',
                                               'message': 'service_scope_unconfigured'}):
                raise SmokeError('school_scope_unconfigured')
            classifications = {
                'SERVICE_UNAVAILABLE': 'core_service_unavailable',
                'SERVICE_REJECTED': 'core_service_rejected',
                'BAD_REQUEST': 'core_bad_request',
                'UNKNOWN_OP': 'core_unknown_operation',
                'INTERNAL': 'core_internal_error',
            }
            raise SmokeError(classifications.get(error['code'], 'core_rejected_request'))
        if response['error'] is not None:
            raise SmokeError('invalid_socket_envelope')
        return response['result']


def _healthy_or_disabled(row):
    return (isinstance(row, dict) and
            (row.get('color') == 'green' or
             (row.get('color') == 'grey' and row.get('reason_code') == 'desired_disabled')))


def _ra_maintenance(component_id, row):
    # ops.check_ra explicitly reports this retired monitor as not_applicable.
    # Core maps that to grey; this does not authorize other maintenance gaps.
    return (component_id == 'ra-monitor' and isinstance(row, dict)
            and row.get('color') == 'grey' and row.get('reason_code') == 'desired_maintenance')


def _source_healthy_or_disabled(row):
    if not _healthy_or_disabled(row):
        return False
    components = row.get('components')
    # A disabled aggregate requires explicit component evidence. Validate any
    # returned components even when the aggregate claims green.
    if components is None:
        return row['color'] == 'green' and 'components' not in row
    if (not isinstance(components, list) or not components
            or not all(_healthy_or_disabled(component) for component in components)):
        return False
    aggregate = 'grey' if any(c['color'] == 'grey' for c in components) else 'green'
    return row['color'] == aggregate


def check_tool(name, result, schema_version=None):
    label = 'socket/tool/' + name
    if (not isinstance(result, dict) or set(result) != TOOL_FIELDS
            or result.get('tool') != name or result.get('contract_version') != CONTRACT_VERSION
            or not isinstance(result.get('coverage_gaps'), list)
            or any(not isinstance(gap, str) for gap in result['coverage_gaps'])
            or not isinstance(result.get('evidence'), list)):
        return Check(label, False, 'invalid_tool_envelope')
    status = result.get('status')
    health = name in ('get_source_health', 'get_system_overview')
    if status not in ('ok', 'empty') and not (health and status == 'unknown'):
        return Check(label, False, 'status_not_ok_or_empty')
    if result['error'] is not None or (result['coverage_gaps'] and not health):
        return Check(label, False, 'tool_error_or_coverage_gaps')
    data = result.get('data')
    if not isinstance(data, dict):
        return Check(label, False, 'invalid_tool_data')
    if name == 'get_subscriptions':
        # Registry moves coverage_gaps to the envelope, outside actual data.
        if 'coverage_gaps' in data and data['coverage_gaps'] != []:
            return Check(label, False, 'subscription_coverage_gaps')
        if not isinstance(data.get('assets'), list) or not isinstance(data.get('upcoming_renewals'), list):
            return Check(label, False, 'invalid_subscription_data')
    disabled = False
    maintenance = False
    if health:
        sources = data.get('sources')
        if (not isinstance(sources, dict)
                or not {'attendance', 'moodle', 'whatsapp'} <= sources.keys()):
            return Check(label, False, 'invalid_health_sources')
        if not all(_source_healthy_or_disabled(row) for row in sources.values()):
            return Check(label, False, 'sources_not_healthy_or_desired_disabled')
        expected_gaps = [f"{source}: grey (desired_disabled)"
                         for source, row in sources.items() if row['color'] == 'grey']
        if (sorted(result['coverage_gaps']) != sorted(expected_gaps)
                or status != ('unknown' if expected_gaps else 'ok')):
            return Check(label, False, 'unexplained_health_gaps')
        disabled = bool(expected_gaps)
    if name == 'get_system_overview':
        engineering, tools = data.get('engineering'), data.get('tools')
        if (not isinstance(engineering, dict)
                or not all(_healthy_or_disabled(row) or _ra_maintenance(component_id, row)
                           for component_id, row in engineering.items())):
            return Check(label, False, 'engineering_not_healthy_or_declared_inactive')
        # Match the real overview tiers: CORE sources retain their severity;
        # IMPORTANT/OPTIONAL sources can only raise the parent to yellow.
        parent = ('grey' if any(sources[key]['color'] == 'grey'
                               for key in ('attendance', 'moodle'))
                  else ('yellow' if disabled else 'green'))
        if data.get('parent_color') != parent:
            return Check(label, False, 'unexplained_parent_color')
        if not isinstance(tools, dict) or any(tools.get(tool) is not True for tool in READ_ONLY_TOOLS):
            return Check(label, False, 'read_tool_registry_incomplete')
        maintenance = any(_ra_maintenance(component_id, row) for component_id, row in engineering.items())
        disabled = disabled or any(row['color'] == 'grey' for row in engineering.values())
    if name == 'get_schedule' and schema_version is not None and schema_version >= 15:
        if (not isinstance(data.get('day_plans'), dict)
                or any(not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows)
                       for rows in data['day_plans'].values())
                or any(not isinstance(data.get(key), list) for key in
                       ('commitments', 'unfinished_yesterday', 'changed_locked_days', 'unplaced'))
                or any(not isinstance(data.get(key), str) or not data[key] for key in ('from', 'to'))
                or 'last_plan_run' not in data
                or (data['last_plan_run'] is not None and not isinstance(data['last_plan_run'], dict))):
            return Check(label, False, 'invalid_v15_schedule_data')
    if maintenance:
        return Check(label, True, 'healthy_except_desired_disabled_or_desired_maintenance; overview_status=' + status)
    if disabled:
        return Check(label, True, 'healthy_except_desired_disabled')
    return Check(label, True, 'healthy' if health else ('empty_read_ok' if status == 'empty' else 'read_ok'))


def socket_checks(client):
    schema_version = None
    try:
        result = client.call('ping')
        good = (isinstance(result, dict) and type(result.get('schema_version')) is int
                and result['schema_version'] >= MIN_SCHEMA
                and result.get('contract_version') == CONTRACT_VERSION
                and isinstance(result.get('sqlite_version'), str) and bool(result['sqlite_version']))
        if good:
            schema_version = result['schema_version']
        yield Check('socket/ping', good, f'schema_version={schema_version}' if good else 'schema_or_contract_mismatch')
    except SmokeError as exc:
        yield Check('socket/ping', False, str(exc))
    for name in READ_ONLY_TOOLS:
        try:
            yield check_tool(name, client.call('tool', {'name': name, 'args': {}}), schema_version)
        except SmokeError as exc:
            yield Check('socket/tool/' + name, False, str(exc))
    try:
        result = client.call('learning', {'scope': 'secretary-school', 'operation': 'query_records',
                                         'args': {'query': 'v14 smoke', 'limit': 1}})
        good = (isinstance(result, dict) and isinstance(result.get('records'), list)
                and len(result['records']) <= 1 and result.get('retrieval') == 'lexical')
        yield Check('socket/learning/query_records', good, 'read_query_ok' if good else 'invalid_learning_result')
    except SmokeError as exc:
        skip = str(exc) == 'school_scope_unconfigured'
        yield Check('socket/learning/query_records', False, str(exc), skipped=skip)


def _sql_authorizer(action, first, second, database, source):
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_TRANSACTION and first in ('BEGIN', 'COMMIT', 'ROLLBACK'):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_PRAGMA and first in ('integrity_check', 'query_only') and second is None:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def open_readonly(path):
    # Percent encoding protects literal ?, # and % in the filename from URI options.
    conn = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=5.0)
    try:
        conn.execute('PRAGMA query_only=ON')
        conn.set_authorizer(_sql_authorizer)
        return conn
    except sqlite3.Error:
        conn.close()
        raise


def database_checks(path):
    names = ['sqlite/open_readonly', 'sqlite/schema_meta', 'sqlite/integrity_check']
    names += [f'sqlite/v{version}/{table}' for version, tables in NEW_TABLES.items()
              if version <= MIN_SCHEMA for table in tables]
    try:
        conn = open_readonly(path)
    except (sqlite3.Error, OSError, ValueError):
        return [Check(name, False, 'read_only_db_unavailable') for name in names]
    checks = []
    schema_version = None
    with contextlib.closing(conn):
        try:
            conn.execute('BEGIN')  # One WAL-aware read snapshot for the SQL checks.
            good = conn.execute('PRAGMA query_only').fetchone() == (1,)
            checks.append(Check(names[0], good, 'mode=ro; query_only; authorizer'))
            try:
                rows = conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchall()
                if (len(rows) == 1 and isinstance(rows[0][0], str)
                        and rows[0][0].isascii() and rows[0][0].isdigit()):
                    try:
                        schema_version = int(rows[0][0])
                    except ValueError:
                        pass
                good = schema_version is not None and schema_version >= MIN_SCHEMA
                reason = ('schema_version_invalid' if schema_version is None
                          else f'schema_version={schema_version}' + ('' if good else '; below_minimum'))
                checks.append(Check(names[1], good, reason))
            except sqlite3.Error:
                checks.append(Check(names[1], False, 'schema_meta_query_failed'))
            try:
                good = conn.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
                checks.append(Check(names[2], good, 'ok' if good else 'integrity_not_ok'))
            except sqlite3.Error:
                checks.append(Check(names[2], False, 'integrity_check_failed'))
            tables_by_version = {version: tables for version, tables in NEW_TABLES.items()
                                 if version <= MIN_SCHEMA or
                                 (schema_version is not None and version <= schema_version)}
            names += [f'sqlite/v{version}/{table}' for version, tables in tables_by_version.items()
                      if version > MIN_SCHEMA for table in tables]
            for version, tables in tables_by_version.items():
                for table in tables:
                    name = f'sqlite/v{version}/{table}'
                    try:
                        exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
                        if not exists:
                            checks.append(Check(name, False, 'table_missing'))
                            continue
                        # Names come only from NEW_TABLES, never user/database input.
                        conn.execute(f'SELECT 1 FROM "{table}" LIMIT 1').fetchone()
                        checks.append(Check(name, True, 'table_exists; read_query_ok'))
                    except sqlite3.Error:
                        checks.append(Check(name, False, 'table_query_failed'))
        except sqlite3.Error:
            done = {check.name for check in checks}
            checks.extend(Check(name, False, 'db_snapshot_failed') for name in names if name not in done)
    return checks


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--socket', default=os.environ.get('ASSISTHUB_CORE_SOCKET'))
    parser.add_argument('--db', default=os.environ.get('ASSISTHUB_DB_PATH'))
    parser.add_argument('--timeout', type=float, default=5.0, help='per socket call deadline, seconds (0 < value <= 60)')
    args = parser.parse_args(argv)
    if not args.socket or not args.db:
        print('FAIL configuration: ASSISTHUB_CORE_SOCKET and ASSISTHUB_DB_PATH required')
        return 2
    if not math.isfinite(args.timeout) or not 0 < args.timeout <= 60:
        print('FAIL configuration: invalid_timeout')
        return 2
    failed = 0
    for checks in (socket_checks(ReadOnlyClient(args.socket, args.timeout)), database_checks(args.db)):
        for check in checks:
            label = 'SKIP' if check.skipped else ('PASS' if check.passed else 'FAIL')
            print(f'{label} {check.name}: {check.reason}', flush=True)
            failed += not check.passed and not check.skipped
    print('NOTE v10/v11/v13/v14: SQL-only coverage; no pure-reader list on ordinary socket')
    print('NOTE learning query: SQL retrieval only; no enrollment, model, publication or delivery tested')
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
