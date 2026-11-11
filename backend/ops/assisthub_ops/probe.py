"""One probe cycle: observations -> current health -> incidents -> notifications.

The store is an interface so the whole cycle is testable without a database
(MemoryStore) and runs against Neon in production (store.PgStore).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Dict, List, Optional

from .checks import Health, apply_desired_state
from .incidents import Policy, format_open, format_resolve, next_since, plan_incident

PROBE_VERSION = 'ops-probe-0.1'
MAX_NOTIFY_ATTEMPTS = 60  # per-minute retries for an hour, then every 15 minutes


def _order(components: List[dict]) -> List[dict]:
    """Parents before children so inhibition sees this cycle's parent incidents."""
    by_id = {c['component_id']: c for c in components}
    done, out = set(), []

    def visit(c, stack=()):
        cid = c['component_id']
        if cid in done or cid in stack:
            return
        for parent in c.get('depends_on') or []:
            if parent in by_id:
                visit(by_id[parent], stack + (cid,))
        done.add(cid)
        out.append(c)
    for c in components:
        visit(c)
    return out


def run_cycle(store, observations: List[Health], telegram, now: datetime, probe_version: str = PROBE_VERSION) -> dict:
    components = {c['component_id']: c for c in store.components()}
    by_id: Dict[str, Health] = {}
    unregistered = []
    for h in observations:
        (by_id.__setitem__(h.component_id, h) if h.component_id in components else unregistered.append(h.component_id))

    summary = {'observed': 0, 'opened': [], 'resolved': [], 'notified': 0, 'notify_errors': [], 'unregistered': unregistered}
    for component in _order(list(components.values())):
        cid = component['component_id']
        health = by_id.get(cid)
        if health is None:
            continue  # not observed this cycle: its row expires to unknown via valid_until
        health = apply_desired_state(health, component.get('desired_state'))
        previous = store.current_health(cid)
        since, transition = next_since(previous, health.health, now)
        store.upsert_current({
            'component_id': cid, 'health': health.health, 'reason_code': health.reason_code, 'summary': health.summary[:500],
            'detail': health.detail, 'user_action': health.user_action, 'since': since, 'observed_at': now,
            'valid_until': now + timedelta(seconds=health.valid_seconds), 'probe_version': probe_version})
        if transition:
            store.add_transition({'component_id': cid, 'from_health': previous['health'] if previous else None,
                                  'to_health': health.health, 'reason_code': health.reason_code, 'summary': health.summary[:500], 'at': now})
        summary['observed'] += 1

        parent_open = any(store.open_incident(p) for p in component.get('depends_on') or [])
        incident = store.open_incident(cid)
        view = None if incident is None else {'severity': incident['severity'], 'reason_code': incident['reason_code'],
                                              'inhibited': incident.get('inhibited', False),
                                              'notified': incident.get('notified_at') is not None}
        current = {'health': health.health, 'reason_code': health.reason_code, 'since': since, 'user_action': health.user_action}
        for action, args in plan_incident(current, view, parent_open, Policy.from_expectations(component.get('expectations')), now):
            if action == 'open':
                store.insert_incident({'component_id': cid, 'status': 'open', 'severity': args['severity'],
                                       'reason_code': args['reason_code'], 'summary': health.summary[:500],
                                       'user_action': args['user_action'], 'inhibited': not args['notify'],
                                       'opened_at': now, 'last_seen_at': now, 'notify_pending': args['notify'],
                                       'evidence': {'detail': health.detail, 'since': since.isoformat()}})
                summary['opened'].append(cid)
            elif action == 'update':
                fields = {'severity': args['severity'], 'reason_code': args['reason_code'], 'summary': health.summary[:500],
                          'user_action': args['user_action'], 'last_seen_at': now}
                if args['notify']:
                    fields.update(notify_pending=True, inhibited=False, notify_attempts=0)
                store.update_incident(incident['id'], fields)
            elif action == 'touch':
                store.update_incident(incident['id'], {'last_seen_at': now, 'summary': health.summary[:500]})
            elif action == 'resolve':
                store.update_incident(incident['id'], {'status': 'resolved', 'resolved_at': now, 'last_seen_at': now,
                                                       'notify_pending': False, 'resolve_notify_pending': args['notify']})
                summary['resolved'].append(cid)

    for incident in store.pending_notifications():
        component = components.get(incident['component_id'], {})
        name = component.get('display_name') or incident['component_id']
        if incident.get('notify_attempts', 0) >= MAX_NOTIFY_ATTEMPTS and now.minute % 15:
            continue  # after an hour of failures, retry every 15 minutes instead of every minute
        if incident['resolve_notify_pending']:
            text, field = format_resolve(name, incident, now), 'resolve'
        else:
            hint = (component.get('expectations') or {}).get('action_hint') if incident.get('user_action') else None
            text = format_open(name, incident) + (f'\n{hint}' if hint else '')
            field = 'open'
        ok, error = telegram.send(text)
        if ok:
            summary['notified'] += 1
            store.update_incident(incident['id'], {'notify_attempts': 0, 'last_notify_error': None,
                                                   **({'resolve_notify_pending': False, 'resolve_notified_at': now} if field == 'resolve'
                                                      else {'notify_pending': False, 'notified_at': now})})
        else:
            summary['notify_errors'].append(error)
            store.update_incident(incident['id'], {'notify_attempts': incident.get('notify_attempts', 0) + 1, 'last_notify_error': error})
    return summary


class MemoryStore:
    """In-memory store with the same contract as store.PgStore (tests, dry runs)."""

    def __init__(self, components: List[dict]):
        self._components = components
        self.current: Dict[str, dict] = {}
        self.transitions: List[dict] = []
        self.incidents: List[dict] = []

    def components(self):
        return self._components

    def current_health(self, cid) -> Optional[dict]:
        return self.current.get(cid)

    def upsert_current(self, row):
        self.current[row['component_id']] = dict(row)

    def add_transition(self, row):
        self.transitions.append(dict(row))

    def open_incident(self, cid) -> Optional[dict]:
        return next((i for i in self.incidents if i['component_id'] == cid and i['status'] == 'open'), None)

    def insert_incident(self, row):
        base = {'id': len(self.incidents) + 1, 'notified_at': None, 'resolve_notify_pending': False, 'resolve_notified_at': None,
                'notify_attempts': 0, 'last_notify_error': None, 'resolved_at': None}
        self.incidents.append({**base, **row})

    def update_incident(self, incident_id, fields):
        next(i for i in self.incidents if i['id'] == incident_id).update(fields)

    def pending_notifications(self):
        return [i for i in self.incidents if i['notify_pending'] or i['resolve_notify_pending']]
