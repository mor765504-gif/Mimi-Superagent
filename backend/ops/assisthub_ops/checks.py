"""Pure health rules. Inputs are raw observations; outputs are Health verdicts.

Vocabulary: healthy / degraded / failed / unknown / not_applicable. No I/O here.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Dict, Optional

VALID_SECONDS = 180  # probe runs every minute; three missed runs -> unknown


@dataclass
class Health:
    component_id: str
    health: str
    reason_code: str
    summary: str
    detail: dict = field(default_factory=dict)
    user_action: bool = False
    valid_seconds: int = VALID_SECONDS


@dataclass
class UnitState:
    active_state: str
    result: str
    exit_status: Optional[int]
    last_trigger: Optional[datetime]


def parse_time(value) -> Optional[datetime]:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def age_s(value, now: datetime) -> Optional[float]:
    at = parse_time(value)
    return None if at is None else (now - at).total_seconds()


def _mins(seconds) -> str:
    return 'never' if seconds is None else f'{int(seconds // 60)} min'


# ------------------------------------------------------------------ whatsapp
def check_whatsapp(health_json: Optional[dict], now: datetime) -> Health:
    cid = 'whatsapp-collector'
    if not health_json:
        return Health(cid, 'unknown', 'health_file_missing', 'WhatsApp health file not readable')
    status, age = health_json.get('status'), age_s(health_json.get('at'), now)
    detail = {'status': status, 'heartbeat_age_s': age, 'allowlisted_chats': health_json.get('allowlistedChats')}
    if status in ('awaiting_qr', 'auth_failure'):
        return Health(cid, 'failed', 'login_required', 'WhatsApp linked device logged out; scan the QR again', detail, user_action=True)
    if age is not None and age < 0:
        return Health(cid, 'unknown', 'timestamp_in_future', 'WhatsApp heartbeat timestamp is in the future', detail)
    if status == 'ready':
        if age is not None and age <= 12 * 60:
            return Health(cid, 'healthy', 'connected', f'connected, heartbeat {_mins(age)} ago', detail)
        return Health(cid, 'failed', 'heartbeat_stale', f'no heartbeat for {_mins(age)} (collector hung or container down)', detail)
    if status in ('reconnecting', 'starting', 'degraded'):
        reason = 'reconnecting' if status != 'degraded' else str(health_json.get('reason') or 'degraded')
        detail['reason'] = health_json.get('reason')
        if age is not None and age > 12 * 60:
            return Health(cid, 'failed', 'heartbeat_stale', f'stuck in {status} for {_mins(age)}', detail)
        return Health(cid, 'degraded', reason, f'{status} ({health_json.get("reason") or "no reason"})', detail)
    return Health(cid, 'unknown', 'unrecognized_status', f'unrecognized status {status!r}', detail)


# -------------------------------------------------------------------- moodle
def check_moodle_full_sync(health_json: Optional[dict], now: datetime) -> Health:
    cid = 'moodle-full-sync'
    if not health_json:
        return Health(cid, 'unknown', 'health_file_missing', 'Moodle health file not readable')
    status, age = health_json.get('status'), age_s(health_json.get('at'), now)
    detail = {'status': status, 'age_s': age}
    if status == 'login_required':
        return Health(cid, 'failed', 'login_required', 'Moodle login expired; log in via noVNC', detail, user_action=True)
    if age is not None and age < 0:
        return Health(cid, 'unknown', 'timestamp_in_future', 'Moodle sync timestamp is in the future', detail)
    if age is None or age > 35 * 60:
        return Health(cid, 'failed', 'sync_stale', f'last full sync status {status!r} {_mins(age)} ago', detail)
    if status == 'ready':
        return Health(cid, 'healthy', 'synced', f'full sync {_mins(age)} ago ({health_json.get("courses")} courses)', detail)
    if status == 'error':
        detail['error'] = str(health_json.get('error') or '')[:200]
        return Health(cid, 'degraded', 'sync_error', 'last full sync failed', detail)
    if status == 'starting':
        return Health(cid, 'degraded', 'starting', 'collector starting', detail)
    return Health(cid, 'unknown', 'unrecognized_status', f'unrecognized status {status!r}', detail)


def check_attendance_watcher(health_json: Optional[dict], now: datetime) -> Health:
    cid = 'attendance-watcher'
    block = (health_json or {}).get('attendance_watch')
    if not block:
        return Health(cid, 'unknown', 'watcher_not_reporting', 'no attendance_watch block in Moodle health')
    status, last = block.get('status'), age_s(block.get('last_success'), now)
    errors = [str(e)[:120] for e in (block.get('errors') or [])]
    captured = block.get('discussions') or 0
    detail = {'status': status, 'last_success_age_s': last, 'targets': block.get('targets'),
              'discussions': captured, 'new_assets': block.get('new_assets'),
              'error_sample': errors[:3], 'error_sample_truncated': len(errors) >= 5}
    if status == 'login_required':
        return Health(cid, 'failed', 'login_required', 'watcher paused: Moodle login expired', detail, user_action=True)
    if last is not None and last < 0:
        return Health(cid, 'unknown', 'timestamp_in_future', 'watcher success timestamp is in the future', detail)
    if last is None or last > 8 * 60:
        return Health(cid, 'failed', 'watcher_stale', f'no successful watcher pass for {_mins(last)}', detail)
    if status == 'ok':
        # The watcher reports 'ok' whenever a pass completes, including a pass in
        # which every capture failed. attendance_capture.mjs increments
        # stats.discussions only after a capture succeeds and pushes to
        # stats.errors when one fails, so `discussions` is an exact success count.
        # `errors` is truncated to five entries upstream, so its length means
        # nothing -- but nothing succeeding is unambiguous.
        if errors and not captured:
            return Health(cid, 'failed', 'capture_failing',
                          f'watcher running but no capture succeeded ({len(errors)}+ errors)', detail)
        if errors:
            return Health(cid, 'degraded', 'capture_errors',
                          f'{captured} captured, {len(errors)}+ failed', detail)
        return Health(cid, 'healthy', 'scanning', f'last pass {_mins(last)} ago, {block.get("targets")} forums', detail)
    return Health(cid, 'degraded', str(status or 'unknown_status'), f'watcher status {status}', detail)


# ------------------------------------------------------------------- systemd
def _timer_problem(timer: UnitState, service: UnitState, max_age_s: int, now: datetime):
    if timer.active_state != 'active':
        return 'timer_inactive', f'timer {timer.active_state}'
    if timer.last_trigger is None:
        return 'never_ran', 'timer has never triggered'
    if service.result not in ('success', '') or (service.exit_status not in (0, None)):
        return 'last_run_failed', f'last run result {service.result} exit {service.exit_status}'
    age = age_s(timer.last_trigger, now)
    if age < 0:
        return 'timestamp_in_future', 'timer trigger timestamp is in the future'
    if age > max_age_s:
        return 'run_overdue', f'last run {_mins(age)} ago'
    return None, f'last run {_mins(age)} ago'


def check_timer(component_id: str, timer: UnitState, service: UnitState, max_age_s: int, now: datetime) -> Health:
    problem, text = _timer_problem(timer, service, max_age_s, now)
    detail = {'timer': timer.active_state, 'result': service.result, 'exit_status': service.exit_status,
              'last_trigger': timer.last_trigger.isoformat() if timer.last_trigger else None}
    if problem:
        return Health(component_id, 'unknown' if problem == 'timestamp_in_future' else 'failed', problem, text, detail)
    return Health(component_id, 'healthy', 'on_schedule', text, detail)


def check_attendance_extractor(timer: UnitState, service: UnitState, backlog: Optional[dict], now: datetime) -> Health:
    base = check_timer('attendance-extractor', timer, service, 5 * 60, now)
    if base.health != 'healthy':
        return base
    if backlog and backlog.get('count'):
        base.detail['pending'] = backlog['count']
        base.detail['oldest_pending_age_s'] = backlog.get('age_s')
        if backlog.get('quota_blocked'):
            return replace(base, health='degraded', reason_code='model_quota_exhausted',
                           summary='vision model quota exhausted; assets waiting')
        if (backlog.get('age_s') or 0) > 20 * 60:
            return replace(base, health='degraded', reason_code='backlog_not_draining',
                           summary=f'{backlog["count"]} assets pending for {_mins(backlog["age_s"])}')
    if backlog and backlog.get('unreadable_documents'):
        base.detail['unreadable_documents'] = backlog['unreadable_documents']
        return replace(base, health='degraded', reason_code='document_unreadable', user_action=True,
                       summary=f'{backlog["unreadable_documents"]} attendance document(s) unreadable for over 2 h')
    return base


def check_api(body: Optional[dict], error: Optional[str]) -> Health:
    cid = 'secretary-api'
    if error or body is None:
        return Health(cid, 'failed', 'unreachable', f'/health unreachable ({str(error)[:80]})')
    detail = {k: body.get(k) for k in ('status', 'database', 'query_database')}
    if body.get('status') != 'ok':
        return Health(cid, 'failed', 'status_not_ok', f'/health status {body.get("status")}', detail)
    if any(body.get(k) not in (None, 'ok') for k in ('database', 'query_database')):
        return Health(cid, 'failed', 'database_not_ok', 'API up but database check failing', detail)
    return Health(cid, 'healthy', 'ok', '/health ok', detail)


def check_shadow_workers(units: Dict[str, UnitState], queue: Optional[dict]) -> Health:
    cid = 'shadow-workers'
    down = sorted(name for name, u in units.items() if u.active_state != 'active')
    q = queue or {}
    detail = {'units': {n: u.active_state for n, u in units.items()},
              **{k: q.get(k) for k in ('pending', 'running', 'uncertain', 'stale_leases', 'oldest_pending_age_s')}}
    if down:
        return Health(cid, 'failed', 'worker_unit_inactive', f'{", ".join(down)} not active', detail)
    if queue is None:
        return Health(cid, 'unknown', 'queue_unreadable', 'workers active; queue not readable', detail)
    if q.get('uncertain'):
        return Health(cid, 'failed', 'queue_uncertain_rows',
                      f'{q["uncertain"]} uncertain queue rows occupy worker slots; needs reconciliation', detail)
    if q.get('stale_leases'):
        return Health(cid, 'degraded', 'stale_lease', f'{q["stale_leases"]} running jobs past their lease', detail)
    if q.get('pending') and not q.get('running') and (q.get('oldest_pending_age_s') or 0) > 3600:
        return Health(cid, 'degraded', 'backlog_not_draining',
                      f'{q["pending"]} pending, none running, oldest {_mins(q["oldest_pending_age_s"])}', detail)
    return Health(cid, 'healthy', 'processing', f'{q.get("pending", 0)} pending, {q.get("running", 0)} running', detail)


def check_host(disk_used_pct: float, mem_available_pct: float) -> Health:
    detail = {'disk_used_pct': round(disk_used_pct, 1), 'mem_available_pct': round(mem_available_pct, 1)}
    if disk_used_pct >= 95:
        return Health('host', 'failed', 'disk_full', f'disk {disk_used_pct:.0f}% used', detail)
    if disk_used_pct >= 85:
        return Health('host', 'degraded', 'disk_high', f'disk {disk_used_pct:.0f}% used', detail)
    if mem_available_pct < 5:
        return Health('host', 'degraded', 'memory_low', f'{mem_available_pct:.0f}% memory available', detail)
    return Health('host', 'healthy', 'ok', f'disk {disk_used_pct:.0f}%, memory available {mem_available_pct:.0f}%', detail)


# ------------------------------------------------------------------------ ra
def check_ra(desired_state: str, stats: dict, now: datetime, fetch_interval_s: int = 24 * 3600) -> Health:
    cid = 'ra-monitor'
    last = parse_time(stats.get('last_fetch_at'))
    detail = {'sources_total': stats.get('total'), 'enabled': stats.get('enabled'),
              'last_fetch_at': last.isoformat() if last else None}
    if desired_state != 'active':
        return Health(cid, 'not_applicable', f'desired_{desired_state}',
                      f'RA monitoring {desired_state}: {stats.get("enabled")}/{stats.get("total")} sources enabled', detail)
    if not stats.get('enabled'):
        return Health(cid, 'failed', 'config_drift', 'RA monitoring should run but no source is enabled', detail)
    if last is not None and (now - last).total_seconds() < 0:
        return Health(cid, 'unknown', 'timestamp_in_future', 'RA fetch timestamp is in the future', detail)
    if last is None or (now - last).total_seconds() > 2 * fetch_interval_s:
        return Health(cid, 'failed', 'run_overdue', f'no RA fetch since {detail["last_fetch_at"]}', detail)
    return Health(cid, 'healthy', 'on_schedule', f'{stats["enabled"]} sources, last fetch {_mins((now - last).total_seconds())} ago', detail)


def apply_desired_state(health: Health, desired_state: str) -> Health:
    if desired_state in (None, 'active') or health.reason_code == f'desired_{desired_state}':
        return health  # active, or the check already accounted for the desired state (ra-monitor)
    detail = dict(health.detail, observed_health=health.health, observed_reason=health.reason_code)
    return replace(health, health='not_applicable', reason_code=f'desired_{desired_state}',
                   summary=f'{desired_state}; observed {health.health} ({health.reason_code})', detail=detail, user_action=False)
