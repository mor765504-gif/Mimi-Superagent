"""Core schedule -> Google Calendar, one reconcile pass.

Google is a projection, never the source of truth, and it is also a place the user
edits by hand. So:

  * Only events this adapter created are touched. Each carries a private
    extendedProperty assisthub_key, and its Google id is derived from that key, so a
    retried insert finds the event instead of duplicating it.
  * Before changing or deleting an event, its current etag is compared with the one
    recorded at the last write. A different etag, or an event that is gone, is drift:
    the user changed it on the phone. Drift is reported and that event is left alone;
    it is never overwritten and never promoted into Core.
  * After every write the response is read back (title, start, end). A mismatch is
    recorded as such, not as success.
  * Past events are history: they are not deleted when they drop out of the window.

Keys: a commitment is "event:<event_id>"; day work is "day:<task_id>:<date>".
Unchanged day assignments survive new planning run ids without calendar churn.
Legacy work blocks are no longer projected; their future projections are cleaned up.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, time, timedelta, timezone

from .google import GoogleConflict, GoogleNotFound, GooglePreconditionFailed, GoogleRejected, GoogleUnknown

LOCAL_TZ = timezone(timedelta(hours=8))
WINDOW_DAYS = 14
HISTORY_KEEP = timedelta(days=30)
MANAGED_NOTE = "由秘书（AssistHub）写入。在这里改动不会同步回秘书，秘书也不会覆盖你的改动。"


def _dt(ts):
    return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))


def google_id(key):
    # base32hex alphabet is 0-9a-v: lowercase hex is a valid subset
    return "ah" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:30]


def _body(key, summary, start, end, description):
    return {"id": google_id(key), "summary": summary, "status": "confirmed",
            "start": {"dateTime": _dt(start).astimezone(timezone.utc).isoformat()},
            "end": {"dateTime": _dt(end).astimezone(timezone.utc).isoformat()},
            "description": description,
            "extendedProperties": {"private": {"assisthub_key": key}},
            "reminders": {"useDefault": False, "overrides": []}}


def content_hash(body):
    fields = {k: body[k] for k in ("summary", "start", "end", "description")}
    return hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def desired_events(schedule):
    """get_schedule data -> {key: google event body}."""
    wanted = {}
    for e in schedule.get("commitments") or []:
        key = "event:%s" % e["event_id"]
        summary = e["title"] + ("（推断）" if e.get("source") == "timetable" else "")
        notes = "\n".join(x for x in (e.get("notes"), MANAGED_NOTE) if x)
        wanted[key] = _body(key, summary, e["starts_at"], e["ends_at"], notes)
    for day, plans in (schedule.get('day_plans') or {}).items():
        for plan in plans:
            if plan.get('status') not in ('planned', 'locked'):
                continue
            # Content identity survives replacement runs; minutes/title update in place.
            key = 'day:%s:%s' % (plan['task_id'], day)
            minutes = plan['minutes']
            duration = '%.1f 小时' % (minutes / 60) if minutes >= 60 else '%d 分钟' % minutes
            summary = '□ %s（约 %s）' % (plan['title'], duration)
            body = {'id': google_id(key), 'summary': summary, 'status': 'confirmed',
                    'start': {'date': day}, 'end': {'date': (date.fromisoformat(day) + timedelta(days=1)).isoformat()},
                    'description': MANAGED_NOTE,
                    'extendedProperties': {'private': {'assisthub_key': key}},
                    'reminders': {'useDefault': False, 'overrides': []}}
            if key in wanted:
                # Manual moves can leave multiple pieces of a task on the same date.
                total = wanted[key]['minutes'] + minutes
                duration = '%.1f 小时' % (total / 60) if total >= 60 else '%d 分钟' % total
                body['summary'] = '□ %s（约 %s）' % (plan['title'], duration)
                minutes = total
            wanted[key] = dict(body, minutes=minutes)
    for body in wanted.values():
        body.pop('minutes', None)
    return wanted


def _same_times(sent, got):
    try:
        for boundary in ('start', 'end'):
            if 'date' in sent[boundary]:
                if got[boundary].get('date') != sent[boundary]['date'] or 'dateTime' in got[boundary]:
                    return False
            elif _dt(got[boundary]['dateTime']) != _dt(sent[boundary]['dateTime']):
                return False
        return True
    except (KeyError, TypeError, ValueError):
        return False


def readback_ok(sent, got):
    try:
        return (got.get('summary') == sent['summary'] and got.get('status') != 'cancelled'
                and _same_times(sent, got))
    except (KeyError, TypeError):
        return False


def _owned_by(got, key):
    properties = got.get('extendedProperties', {})
    private = properties.get('private', {}) if isinstance(properties, dict) else {}
    return isinstance(private, dict) and private.get('assisthub_key') == key


def _current_projection(sent, got):
    # Recovery compares meanings, while stored hashes retain the original format.
    return readback_ok(sent, got) and got.get('description', '') == sent['description']


def _state_start(record):
    if len(record['start']) == 10:
        return datetime.combine(date.fromisoformat(record['start']), time(), LOCAL_TZ)
    return _dt(record['start'])


def _removable(record, now):
    if len(record['start']) == 10:
        return record['start'] >= now.astimezone(LOCAL_TZ).date().isoformat()
    return _state_start(record) > now


def plan_ops(state, wanted, now):
    """Pure: what a pass would do, without calling Google."""
    known = state.get("events", {})
    drift = state.get("drift", {})
    quarantined = (set(state.get("recovery", {}).get("quarantined", []))
                   | set(state.get('unknown', {})) | set(state.get('pending', {})))
    ops = []
    for key, body in wanted.items():
        if key in quarantined:
            ops.append(("skip_unknown", key))
        elif key in drift:
            ops.append(("skip_drift", key))
        elif key not in known:
            ops.append(("create", key))
        elif known[key]["hash"] != content_hash(body):
            ops.append(("update", key))
    for key, record in known.items():
        if key not in wanted and key not in drift and key not in quarantined and _removable(record, now):
            ops.append(("delete", key))
    return ops


class IncompatibleState(ValueError):
    """Keep an unreadable/incompatible sidecar intact and disable writes."""


class BindingError(ValueError):
    """A host identity is unavailable, unbound or different; no provider I/O."""

    def __init__(self, status):
        super().__init__(status)
        self.status = status


def _valid_binding(binding):
    return (isinstance(binding, dict) and set(binding) == {'host_ref', 'account_ref', 'calendar_id'}
            and all(isinstance(value, str) and value.strip() == value and value
                    for value in binding.values()) and binding['calendar_id'] != 'primary')


def current_identity(client, identity_provider):
    """Host-only port, called with the actual selected client, never operation args.

    The provider must attest current host/account metadata tied to that client's
    credentials. The CLI implements this using an external private host file.
    A stored binding, OAuth client id or an event marker is not such a provider.
    """
    if identity_provider is None:
        raise BindingError('unavailable')
    binding = identity_provider(client)
    if not _valid_binding(binding):
        raise BindingError('unavailable')
    if binding['calendar_id'] != getattr(client, 'calendar_id', None):
        raise BindingError('mismatch')
    return dict(binding)


def new_state(binding):
    if not _valid_binding(binding):
        raise BindingError('unavailable')
    return {'version': 2, 'binding': dict(binding), 'events': {}, 'drift': {}}


def require_binding(state, binding):
    validate_state(state)
    if state.get('version', 1) == 1:
        raise BindingError('unbound')
    if state['binding'] != binding:
        raise BindingError('mismatch')


def validate_state(state):
    if (not isinstance(state, dict) or type(state.get('version', 1)) is not int
            or state.get('version', 1) not in (1, 2)):
        raise IncompatibleState('unsupported state version')
    if state.get('version', 1) == 2:
        if not _valid_binding(state.get('binding')):
            raise IncompatibleState('invalid binding')
    elif 'binding' in state:
        raise IncompatibleState('legacy state contains a binding')
    for name in ('events', 'drift', 'unknown', 'pending'):
        records = state.get(name, {})
        if not isinstance(records, dict) or any(not isinstance(k, str) or not isinstance(v, dict)
                                               for k, v in records.items()):
            raise IncompatibleState('invalid ' + name)
    for key, record in state.get('events', {}).items():
        if (not all(isinstance(record.get(k), str) and record[k] for k in ('google_id', 'etag', 'hash', 'start'))
                or record['google_id'] != google_id(key)):
            raise IncompatibleState('invalid mapping')
        try:
            if _state_start(record).utcoffset() is None:
                raise ValueError('timezone missing')
        except (ValueError, TypeError):
            raise IncompatibleState('invalid mapping start') from None
    for name in ('unknown', 'pending'):
        for key, record in state.get(name, {}).items():
            if record.get('op') not in ('create', 'update', 'delete') or record.get('google_id', google_id(key)) != google_id(key):
                raise IncompatibleState('invalid ' + name)
            if name == 'pending' and (record.get('google_id') != google_id(key)
                    or not isinstance(record.get('at'), str)
                    or (record.get('etag') is not None and not isinstance(record['etag'], str))
                    or (record['op'] != 'delete' and not isinstance(record.get('hash'), str))):
                raise IncompatibleState('invalid pending')
    recovery = state.get('recovery', {})
    if (not isinstance(recovery, dict) or not isinstance(recovery.get('quarantined', []), list)
            or any(not isinstance(k, str) for k in recovery.get('quarantined', []))):
        raise IncompatibleState('invalid recovery')


def recover_state(state, wanted, client, now, adopt=(), *, identity_provider=None):
    """GET-only barrier for a loaded sidecar; no account/host source inference.

    CLI uses this on every load, so copying an already checked backup cannot
    bypass it. Coverage is exact event GETs, not an incomplete calendar listing.
    Old unknown keys stay quarantined even after 404 or matching readback.
    ``recovery`` is an observation, never durable permission to skip the barrier.
    Standalone recovery callers may supply pending-only state: it is covered by
    GET and quarantined without settling or discarding the original intent.
    """
    require_binding(state, current_identity(client, identity_provider))
    known, unknown, drift = state.setdefault('events', {}), state.setdefault('unknown', {}), state.setdefault('drift', {})
    quarantined = (set(state.get('recovery', {}).get('quarantined', [])) | set(unknown)
                   | set(state.get('pending', {})))
    keys = sorted((set(known) | set(wanted) | quarantined) - (set(drift) - set(adopt) - quarantined))
    receipt = {'status': 'partial', 'coverage': {'expected': len(keys), 'checked': 0, 'complete': False},
               'outcomes': {}, 'quarantined': sorted(quarantined), 'at': now.isoformat()}
    confirmed, new_drift, snapshots = {}, [], {}
    for key in keys:
        record = known.get(key)
        gid = record['google_id'] if record else google_id(key)
        try:
            current = client.get(gid)
        except GoogleNotFound:
            current = {'status': 'cancelled'}
        except (GoogleUnknown, GoogleRejected):
            receipt['outcomes'][key] = 'unavailable'
            continue
        if not isinstance(current, dict):
            receipt['outcomes'][key] = 'unavailable'
            continue
        if current.get('status') != 'cancelled' and (
                current.get('id') != gid or not isinstance(current.get('etag'), str) or not current['etag']
                or not _same_times(current, current)):
            receipt['outcomes'][key] = 'unavailable'
            continue
        receipt['coverage']['checked'] += 1
        snapshots[key] = current
        if key in quarantined:
            receipt['outcomes'][key] = 'not_found' if current.get('status') == 'cancelled' else 'unknown'
            continue
        kind = None
        if current.get('status') == 'cancelled':
            receipt['outcomes'][key] = 'not_found'
            if record:
                kind = 'deleted_on_google'
        elif not _owned_by(current, key):
            kind = 'id_taken_by_other_event'
        elif record:
            if (current['etag'] != record['etag'] or not isinstance(current.get('summary'), str)
                    or not isinstance(current.get('description', ''), str)):
                kind = 'edited_on_google'
            else:
                receipt['outcomes'][key] = 'verified'
        elif key in wanted and _current_projection(wanted[key], current):
            confirmed[key] = {'google_id': gid, 'etag': current['etag'], 'hash': content_hash(wanted[key]),
                              'start': wanted[key]['start'].get('dateTime', wanted[key]['start'].get('date'))}
            receipt['outcomes'][key] = 'confirmed_current'
        else:
            # A restored, unmapped old effect is not an insert retry authorization.
            unknown[key] = {'op': 'create', 'google_id': gid, 'detail': 'restored_unmapped_event', 'at': now.isoformat()}
            quarantined.add(key)
            receipt['outcomes'][key] = 'unknown'
        if kind:
            receipt['outcomes'][key] = 'drift'
            drift[key] = {'kind': kind, 'at': now.isoformat()}
            new_drift.append({'key': key, 'kind': kind})
    receipt['coverage']['complete'] = receipt['coverage']['checked'] == len(keys)
    receipt['quarantined'] = sorted(quarantined)
    if receipt['coverage']['complete']:
        known.update(confirmed)
        receipt['status'] = 'quarantined' if quarantined else 'ready'
    state['recovery'] = receipt
    return receipt, new_drift, snapshots


def reconcile(state, wanted, client, now, *, identity_provider=None, recovery=False, adopt=(), persist=None):
    """One pass; ``persist(state)`` checkpoints intent before each external write.

    File-backed callers must supply an atomic, durable callback, as CLI does.
    In-memory callers retain pending on interruption for their next pass.
    """
    # Check before even converting pending: a wrong target cannot rewrite receipts.
    binding = current_identity(client, identity_provider)
    require_binding(state, binding)
    # Restored unknowns cannot bypass the guard via the ordinary Python entry.
    recovery = recovery or bool(state.get('unknown')) or bool(state.get('recovery')) or bool(state.get('pending'))
    if recovery:
        validate_state(state)
    state.setdefault("events", {})
    state.setdefault("drift", {})
    for key, intent in state.get('pending', {}).items():
        state.setdefault('unknown', {}).setdefault(key, dict(intent, detail='interrupted_pending'))
    state.pop('pending', None)
    checkpoint = persist or (lambda current: None)
    mapped_adopt = set(adopt) & set(state['events'])
    summary = {"created": 0, "updated": 0, "deleted": 0, "unchanged": 0, "drift": [], "readback_mismatch": [],
               "unknown": [], "rejected": []}
    snapshots = {}
    if recovery:
        summary['recovery'], summary['drift'], snapshots = recover_state(
            state, wanted, client, now, adopt, identity_provider=lambda selected: binding)
        if not summary['recovery']['coverage']['complete']:
            return summary
    eligible_adopt = set(adopt) - set(state.get('recovery', {}).get('quarantined', [])) - set(state.get('unknown', {}))
    # Plan takeover as an insert retry, but retain the trusted mapping and drift
    # in every durable checkpoint until the takeover is confirmed.
    planning = dict(state, events={k: v for k, v in state['events'].items() if k not in eligible_adopt},
                    drift={k: v for k, v in state['drift'].items() if k not in eligible_adopt})
    ops = plan_ops(planning, wanted, now)
    summary["unchanged"] = len(wanted) - sum(1 for op, _ in ops if op in ("create", "update", "skip_drift", "skip_unknown"))

    def remember(key, body, got):
        state["events"][key] = {"google_id": body["id"], "etag": got.get("etag"), "hash": content_hash(body),
                                "start": body["start"].get("dateTime", body["start"].get("date"))}
        if key in eligible_adopt:
            state['drift'].pop(key, None)

    def drifted(key, kind):
        state["drift"][key] = {"kind": kind, "at": now.isoformat()}
        summary["drift"].append({"key": key, "kind": kind})

    def quarantine(key, op, detail):
        # Keep the attempted hash/etag/time, not the next pass's desired schedule.
        intent = dict(state.get('pending', {}).get(key, {}))
        intent.update(op=op, google_id=google_id(key), detail=detail)
        intent.setdefault('at', now.isoformat())
        state.setdefault('unknown', {})[key] = intent
        summary['unknown'].append({'key': key, 'op': op, 'detail': detail})
        if recovery:
            guard = state['recovery']
            guard['quarantined'] = sorted(set(guard['quarantined']) | {key})
            guard['status'] = 'quarantined'
            guard['outcomes'][key] = 'unknown'

    def begin_write(key, op, *, etag=None, body=None):
        intent = dict(op=op, google_id=google_id(key), etag=etag, at=now.isoformat())
        if body is not None:
            intent['hash'] = content_hash(body)
        state.setdefault('pending', {})[key] = intent
        checkpoint(state)  # Failure here prevents the request from being sent.

    for op, key in ops:
        settled = False
        try:
            if op in ("skip_drift", "skip_unknown"):
                continue
            if op == "create":
                body = wanted[key]
                confirms = _current_projection if key in mapped_adopt else readback_ok
                try:
                    begin_write(key, op, body=body)
                    got = client.insert(body)
                except GoogleConflict:
                    got = client.get(body["id"])  # a retried insert: adopt only if it is ours
                    if recovery and key not in mapped_adopt:
                        if (not isinstance(got, dict) or got.get('id') != body['id']
                                or not isinstance(got.get('etag'), str) or not got['etag']
                                or not isinstance(got.get('extendedProperties'), dict)
                                or not isinstance(got['extendedProperties'].get('private'), dict)
                                or got['extendedProperties']['private'].get('assisthub_key') != key
                                or not _current_projection(body, got)):
                            quarantine(key, op, 'restored_unmapped_event')
                            settled = True
                            continue
                        state['recovery']['outcomes'][key] = 'confirmed_current'
                    elif not _owned_by(got, key):
                        drifted(key, "id_taken_by_other_event")
                        settled = True
                        continue
                    if not confirms(body, got):
                        begin_write(key, 'update', etag=got.get('etag'), body=body)
                        got = client.update(body["id"], body, etag=got.get("etag"))
                if not confirms(body, got):
                    summary["readback_mismatch"].append(key)
                    if key in mapped_adopt:
                        settled = True
                        continue
                    quarantine(key, state.get('pending', {}).get(key, {}).get('op', op), 'readback_mismatch')
                    settled = True
                    continue
                remember(key, body, got)
                summary["created"] += 1
            elif op == "update":
                body, record = wanted[key], state["events"][key]
                try:
                    current = snapshots[key] if key in snapshots else client.get(record["google_id"])
                except GoogleNotFound:
                    current = {"status": "cancelled"}
                if current.get("status") == "cancelled":  # deleted on the phone
                    drifted(key, "deleted_on_google")
                    continue
                if current.get("etag") != record["etag"]:
                    drifted(key, "edited_on_google")
                    continue
                begin_write(key, op, etag=current.get('etag'), body=body)
                got = client.update(record["google_id"], body, etag=current.get("etag"))
                if not readback_ok(body, got):
                    summary["readback_mismatch"].append(key)
                    quarantine(key, op, 'readback_mismatch')
                    settled = True
                    continue
                remember(key, body, got)
                summary["updated"] += 1
            elif op == "delete":
                record = state["events"][key]
                try:
                    current = snapshots[key] if key in snapshots else client.get(record["google_id"])
                except GoogleNotFound:
                    current = {"status": "cancelled"}
                if current.get("status") == "cancelled":
                    state["events"].pop(key)  # already gone, nothing to protect
                    continue
                if current.get("etag") != record["etag"]:
                    drifted(key, "edited_on_google")
                    continue
                begin_write(key, op, etag=current.get('etag'))
                client.delete(record["google_id"], etag=current.get("etag"))
                state["events"].pop(key)
                summary["deleted"] += 1
            settled = True
        except GooglePreconditionFailed:
            drifted(key, "etag_changed_during_write")
            settled = True
        except GoogleUnknown as exc:
            quarantine(key, state.get('pending', {}).get(key, {}).get('op', op), str(exc))
            settled = True
        except GoogleRejected as exc:
            summary["rejected"].append({"key": key, "op": op, "detail": str(exc)})
            settled = True
        finally:
            if settled and key in state.get('pending', {}):
                state['pending'].pop(key)
                # Result/mapping and intent clearance become durable together.
                checkpoint(state)

    cutoff = now - HISTORY_KEEP
    for key in [k for k, r in state["events"].items() if _state_start(r) < cutoff
                and k not in state.get('unknown', {}) and k not in state['drift']
                and k not in state.get('recovery', {}).get('quarantined', [])]:
        state["events"].pop(key)
    return summary
