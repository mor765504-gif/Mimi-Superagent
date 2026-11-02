"""Raw observation gathering (I/O). Every check is isolated: one failure is one unknown."""
from __future__ import annotations

import json
import shutil
import subprocess
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, List, Optional, Tuple

from . import checks
from .checks import Health, UnitState

TIMERS = {  # component_id -> (unit base name, max seconds since last trigger)
    'shadow-discovery': ('assisthub-shadow-discovery', 300),
    'strategy-discovery': ('assisthub-strategy-discovery', 26 * 3600),
    'api-healthcheck': ('assisthub-api-healthcheck', 900),
}
SHADOW_WORKER_UNITS = ('assisthub-shadow-worker@1', 'assisthub-shadow-worker@2')


@dataclass
class Config:
    wa_health: str = '/var/lib/assisthub/whatsapp/health.json'
    moodle_health: str = '/var/lib/assisthub/moodle/health.json'
    api_url: str = 'http://127.0.0.1:8787/health'


def parse_show(text: str) -> dict:
    out = {}
    for line in (text or '').splitlines():
        key, sep, value = line.partition('=')
        if sep:
            out[key.strip()] = value.strip()
    return out


def _trigger(value: Optional[str]) -> Optional[datetime]:
    """systemd prints '@<unix>' or, on 255 even with --timestamp=unix, 'Mon 2026-09-14 07:57:37 UTC' (we force TZ=UTC)."""
    if not value or value in ('n/a', '0'):
        return None
    if value.startswith('@'):
        seconds = int(value[1:].split('.')[0])
        return datetime.fromtimestamp(seconds, tz=timezone.utc) if seconds > 0 else None
    parts = value.split()
    if len(parts) == 4 and parts[3] == 'UTC':
        return datetime.strptime(f'{parts[1]} {parts[2]}', '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc)
    return None


def unit_state_from(timer_or_unit: dict, service: dict) -> UnitState:
    status = service.get('ExecMainStatus')
    return UnitState(active_state=timer_or_unit.get('ActiveState', 'unknown'),
                     result=service.get('Result', ''),
                     exit_status=int(status) if status not in (None, '') and status.lstrip('-').isdigit() else None,
                     last_trigger=_trigger(timer_or_unit.get('LastTriggerUSec')))


@dataclass
class System:
    show: Callable[[str], dict]
    http_json: Callable[[str], Tuple[Optional[dict], Optional[str]]]
    usage: Callable[[], Tuple[float, float]]


def _systemctl_show(unit: str, run=subprocess.run) -> dict:
    result = run(['systemctl', 'show', unit, '--timestamp=unix', '--no-pager',
                  '-p', 'ActiveState,Result,ExecMainStatus,LastTriggerUSec'],
                 capture_output=True, text=True, timeout=15, check=False,
                 env={'TZ': 'UTC', 'LC_ALL': 'C', 'PATH': '/usr/bin:/bin'})
    return parse_show(result.stdout)


def _http_json(url: str):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=15) as response:
            return json.loads(response.read(65536)), None
    except Exception as exc:  # noqa: BLE001
        return None, type(exc).__name__


def _usage():
    disk = shutil.disk_usage('/')
    meminfo = parse_show(open('/proc/meminfo').read().replace(':', '='))
    total = int(meminfo['MemTotal'].split()[0])
    available = int(meminfo['MemAvailable'].split()[0])
    return disk.used / disk.total * 100, available / total * 100


def real_system() -> System:
    return System(show=_systemctl_show, http_json=_http_json, usage=_usage)


def read_json(path: str) -> Optional[dict]:
    try:
        with open(path) as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def guarded(component_id: str, fn: Callable[[], Health]) -> Health:
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 - a broken check must not stop the others
        return Health(component_id, 'unknown', 'probe_error', 'probe could not evaluate this component',
                      {'error_type': type(exc).__name__})


def gather_local(system: System, cfg: Config, now: datetime) -> List[Health]:
    def timer(base):
        return (unit_state_from(system.show(f'{base}.timer'), system.show(f'{base}.service')),
                unit_state_from(system.show(f'{base}.service'), system.show(f'{base}.service')))

    def extractor_without_db():
        t, s = timer('assisthub-attendance-extract')
        return checks.check_attendance_extractor(t, s, None, now)

    results = [
        guarded('whatsapp-collector', lambda: checks.check_whatsapp(read_json(cfg.wa_health), now)),
        guarded('moodle-full-sync', lambda: checks.check_moodle_full_sync(read_json(cfg.moodle_health), now)),
        guarded('attendance-watcher', lambda: checks.check_attendance_watcher(read_json(cfg.moodle_health), now)),
        guarded('attendance-extractor', extractor_without_db),
        guarded('secretary-api', lambda: checks.check_api(*system.http_json(cfg.api_url))),
        guarded('host', lambda: checks.check_host(*system.usage())),
    ]
    for component_id, (base, max_age) in TIMERS.items():
        results.append(guarded(component_id, lambda b=base, m=max_age, c=component_id: checks.check_timer(c, *timer(b), m, now)))
    return results


# ---------------------------------------------------------------- database
def attendance_backlog(conn) -> dict:
    row = conn.execute(
        """SELECT count(*) AS count, EXTRACT(EPOCH FROM now() - min(created_at)) AS age_s,
                  bool_or(extraction_error = 'model_quota_exhausted') AS quota_blocked
           FROM attendance_assets WHERE fetch_status = 'fetched' AND extraction_status = 'pending'""").fetchone()
    # Linked documents still being checked (last day) whose latest check failed and that
    # have not been fetched for 2 h -- e.g. a Google Doc blocked by its owner or by Google.
    # A doc is superseded, not unreadable, when the same course fetched another doc in the
    # last 2 h covering every week the dead one last had (MGW3681 swapped docs on 09-23).
    docs = conn.execute(
        """SELECT count(*) AS n FROM (
             SELECT DISTINCT ON (document_url) document_url, course_code, teaching_period, status
             FROM attendance_document_checks
             WHERE checked_at > now() - interval '1 day' ORDER BY document_url, checked_at DESC) d
           WHERE d.status = 'unreadable' AND NOT EXISTS (
             SELECT 1 FROM attendance_document_checks f WHERE f.document_url = d.document_url
               AND f.status = 'fetched' AND f.checked_at > now() - interval '2 hours')
           AND NOT EXISTS (
             SELECT 1 FROM attendance_document_checks r
             WHERE r.course_code = d.course_code AND r.teaching_period = d.teaching_period
               AND r.document_url <> d.document_url AND r.status = 'fetched'
               AND r.checked_at > now() - interval '2 hours'
               AND r.weeks_found @> coalesce((
                 SELECT o.weeks_found FROM attendance_document_checks o
                 WHERE o.document_url = d.document_url AND o.status = 'fetched'
                 ORDER BY o.checked_at DESC LIMIT 1), ARRAY[]::int[]))""").fetchone()
    return {'count': row['count'], 'age_s': float(row['age_s']) if row['age_s'] is not None else None,
            'quota_blocked': bool(row['quota_blocked']), 'unreadable_documents': docs['n']}


def shadow_queue(conn) -> dict:
    row = conn.execute(
        """SELECT count(*) FILTER (WHERE status = 'pending') AS pending,
                  count(*) FILTER (WHERE status = 'running') AS running,
                  count(*) FILTER (WHERE status = 'uncertain') AS uncertain,
                  count(*) FILTER (WHERE status = 'running' AND lease_until < now() - interval '10 minutes') AS stale_leases,
                  EXTRACT(EPOCH FROM now() - min(available_at) FILTER (WHERE status = 'pending' AND available_at <= now())) AS oldest_pending_age_s
           FROM ai_shadow_queue""").fetchone()
    out = dict(row)
    out['oldest_pending_age_s'] = float(out['oldest_pending_age_s']) if out['oldest_pending_age_s'] is not None else None
    return out


def ra_stats(conn) -> dict:
    row = conn.execute(
        """SELECT (SELECT count(*) FROM ra_sources) AS total,
                  (SELECT count(*) FROM ra_sources WHERE enabled) AS enabled,
                  (SELECT max(finished_at) FROM ra_fetch_runs) AS last_fetch_at""").fetchone()
    return dict(row)


def gather_db(conn, system: System, now: datetime, local: List[Health], desired: dict, expectations: dict) -> List[Health]:
    """Refines local observations with database facts; appends DB-only components."""
    out = list(local)

    def extractor():
        base = next(h for h in local if h.component_id == 'attendance-extractor')
        if base.health != 'healthy':
            return base
        t = unit_state_from(system.show('assisthub-attendance-extract.timer'), system.show('assisthub-attendance-extract.service'))
        s = unit_state_from(system.show('assisthub-attendance-extract.service'), system.show('assisthub-attendance-extract.service'))
        return checks.check_attendance_extractor(t, s, attendance_backlog(conn), now)

    def workers():
        units = {u: unit_state_from(system.show(f'{u}.service'), {}) for u in SHADOW_WORKER_UNITS}
        return checks.check_shadow_workers(units, shadow_queue(conn))

    def ra():
        interval = int((expectations.get('ra-monitor') or {}).get('fetch_interval_s', 86400))
        return checks.check_ra(desired.get('ra-monitor', 'maintenance'), ra_stats(conn), now, interval)

    out = [guarded('attendance-extractor', extractor) if h.component_id == 'attendance-extractor' else h for h in out]
    out.append(guarded('shadow-workers', workers))
    out.append(guarded('ra-monitor', ra))
    return out
