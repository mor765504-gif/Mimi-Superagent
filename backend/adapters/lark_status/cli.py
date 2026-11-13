"""`python -m adapters.lark_status`: one status-card refresh, or with --brief the daily brief.

Default is a dry run: fetch the snapshot (or read --fixture), print the cards and the
transitions that would be pushed, touch neither Lark nor the state file. Only --send
talks to Lark, and it needs every setting below.

Environment:
  ASSISTHUB_CORE_SOCKET            Core socket (get_system_overview)
  ASSISTHUB_LARK_STATUS_CHAT_ID    the private chat that receives the cards (--send)
  ASSISTHUB_LARK_STATUS_STATE      adapter state file (--send)
  FEISHU_APP_ID / FEISHU_APP_SECRET / FEISHU_DOMAIN
                                   the existing Lark app (same names Hermes uses);
                                   FEISHU_DOMAIN defaults to lark. Never printed.

Exit codes: 0 ok (including delivery-unknown; WeCom recovery only reconciles); 1 a delivery
was rejected; 2 bad configuration.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable

from . import brief, card, views
from .lark import LarkRejected, LarkUnknown
from adapters.notify.factory import get_notifier, as_notifier, is_wecom, backend_name
from .state import StateStore, detect_transitions, is_older


def _uuid(*parts):
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:32]


def fetch_snapshot(core, now):
    try:
        return views.build_snapshot(core.tool("get_system_overview"), now=now)
    except (CoreUnavailable, CoreError) as exc:
        return views.build_snapshot(None, error="Core 不可达：%s" % type(exc).__name__, now=now)


def plan(snapshot, notified, now):
    transitions, colours = detect_transitions(notified, views.notifiable_items(snapshot))
    current = card.render_current(snapshot, now)
    notification = card.render_notification(transitions, snapshot, now) if transitions else None
    return current, notification, transitions, colours


def _record(state, now, kind, outcome, message_id=None, detail=None, as_of=None):
    state["deliveries"].append({"at": now.isoformat(), "kind": kind, "outcome": outcome,
                                "message_id": message_id, "detail": detail, "snapshot_as_of": as_of})


def _status_intent(kind, chat_id, body, uuid, as_of, now, **facts):
    return dict(kind=kind, chat_id=chat_id, card=body, uuid=uuid, as_of=as_of,
                first_attempt_at=now.isoformat(), at=now.isoformat(),
                retry_deadline=(now + BRIEF_RETRY_WINDOW).isoformat(),
                outcome="pending", had_unknown=False, **facts)


def _send_status_intent(state, lark, store, chat_id, pending, now, started, *, fresh=False):
    # A persisted pending row may have reached the provider before process exit.
    # An unbound legacy pending row cannot acquire a new target or retry clock.
    if (pending.get("chat_id") != chat_id or not _nonblank(pending.get("uuid"))
            or not isinstance(pending.get("card"), dict) or not pending["card"]):
        return "unknown", None
    effective_now = now + timedelta(seconds=max(0, time.monotonic() - started))
    if _brief_retry_reason(pending, effective_now):
        return "unknown", None
    if not fresh:
        pending["had_unknown"] = True
        pending.setdefault("first_unknown", {"at": pending["at"],
                                             "detail": "persisted_attempt_without_durable_receipt"})
    pending["at"] = effective_now.isoformat()
    pending["outcome"] = "pending"
    # Both the exact request and its ambiguity survive a crash in send_card.
    store.save(state)
    effective_now = now + timedelta(seconds=max(0, time.monotonic() - started))
    if _brief_retry_reason(pending, effective_now):
        return "unknown", None
    try:
        mid = lark.send_card(pending["card"], to="chat:" + pending["chat_id"],
                             dedupe_key=pending["uuid"])
    except LarkUnknown as exc:
        pending.setdefault("first_unknown", {"at": pending["at"], "detail": str(exc)})
        pending.update(outcome="unknown", had_unknown=True, detail=str(exc))
        _record(state, effective_now, pending["kind"], "unknown", None, str(exc), pending["as_of"])
        return "unknown", None
    except LarkRejected as exc:
        # Rejection of this retry cannot disprove an earlier remote acceptance.
        outcome = "unknown" if pending["had_unknown"] else "rejected"
        pending.update(outcome=outcome, detail=str(exc), last_attempt_outcome="rejected")
        _record(state, effective_now, pending["kind"], "rejected", None, str(exc), pending["as_of"])
        return outcome, None
    pending.update(outcome="ok", message_id=mid)
    _record(state, effective_now, pending["kind"], "ok", mid, as_of=pending["as_of"])
    return "ok", mid


def _deliver_current(state, lark, chat_id, current_card, as_of, now, *, store, started):
    """PATCH an existing message; durably bind any new-message effect first."""
    pending = state.get("pending_current")
    fresh = pending is None
    if fresh:
        ref = state["current"]
        if ref:
            try:
                lark.update_card(ref["message_id"], current_card)
                _record(state, now, "current_update", "ok", ref["message_id"], as_of=as_of)
                return "ok"
            except LarkUnknown as exc:
                _record(state, now, "current_update", "unknown", ref["message_id"], str(exc), as_of)
                return "unknown"
            except LarkRejected as exc:
                _record(state, now, "current_update", "rejected", ref["message_id"], str(exc), as_of)
                if not exc.replaceable:
                    return "rejected"
        # Legacy v1 logged UNKNOWN without its body/target/clock. Preserve that
        # evidence outside the bounded delivery log instead of inventing a send.
        unknown, resolved = [], set()
        for row in reversed(state["deliveries"]):
            if row.get("kind") not in ("current_send", "current_replace"):
                continue
            identity = (row["kind"], row.get("snapshot_as_of"))
            if row.get("outcome") == "ok":
                resolved.add(identity)
            elif row.get("outcome") == "unknown" and identity not in resolved:
                unknown.append(row)
        if unknown:
            state["pending_current"] = {"outcome": "unknown", "legacy_deliveries": unknown}
            store.save(state)
            return "unknown"
        kind = "current_replace" if ref else "current_send"
        pending = _status_intent(kind, chat_id, current_card,
                                 _uuid(kind, chat_id, as_of or ""), as_of, now)
        state["pending_current"] = pending
    outcome, mid = _send_status_intent(state, lark, store, chat_id, pending, now, started, fresh=fresh)
    if outcome == "ok":
        state["current"] = {"message_id": mid, "sent_at": pending["first_attempt_at"]}
    if outcome in ("ok", "rejected"):
        state["pending_current"] = None
    return outcome


def _deliver_notification(state, lark, chat_id, pending, now, *, store, started, fresh=False):
    outcome, _ = _send_status_intent(state, lark, store, chat_id, pending, now, started, fresh=fresh)
    return outcome


def run_once(core, lark, store, chat_id, now=None):
    """One serialized refresh. Returns a summary dict (no card bodies, no secrets)."""
    lark = as_notifier(lark, chat_id=chat_id)
    if is_wecom(lark):
        return _run_wecom_status(core, lark, store, now)
    started = time.monotonic()
    now = now or datetime.now(timezone.utc)
    if not isinstance(now, datetime) or now.utcoffset() is None:
        return {"action": "recovery_blocked", "blocked": True, "detail": "retry_host_time_invalid"}
    with store.locked():
        state = store.load()
        reason = store.recovery_check(state, chat_id, now, kind='current', lark=lark)
        if reason:
            return {'action':'recovery_blocked','blocked':True,'detail':reason}
        # Recover the frozen current send before rendering newer Core data. A
        # successful replay restores its reference, then normal PATCH can resume.
        recovered_current = None
        if state.get("pending_current") is not None:
            outcome = _deliver_current(state, lark, chat_id, None, None, now,
                                       store=store, started=started)
            store.save(state)
            if outcome != "ok":
                recovered_current = outcome
        snapshot = fetch_snapshot(core, now)
        # Pending notifications must still reconcile when Core repeats an as_of
        # whose current-card PATCH was already durably saved before notification.
        if (snapshot["available"] and is_older(snapshot["as_of"], state["last_as_of"])
                and state["pending_notification"] is None):
            return {"action": "stale_skipped", "as_of": snapshot["as_of"], "last_as_of": state["last_as_of"]}

        current_card, notification, transitions, colours = plan(snapshot, state["notified"], now)
        summary = {"as_of": snapshot["as_of"], "available": snapshot["available"],
                   "transitions": [(t["key"], t["from"], t["to"]) for t in transitions]}

        # Never PATCH older content just to reconcile a pending notification.
        stale = snapshot["available"] and is_older(snapshot["as_of"], state["last_as_of"])
        summary["current"] = (recovered_current or ("stale_skipped" if stale else
            _deliver_current(state, lark, chat_id, current_card, snapshot["as_of"], now,
                             store=store, started=started)))
        if summary["current"] == "ok" and snapshot["available"]:
            state["last_as_of"] = snapshot["as_of"]

        pending = state["pending_notification"]
        fresh = pending is None
        if fresh and notification is not None:
            pending = _status_intent("notify", chat_id, notification,
                _uuid("notify", chat_id, snapshot["as_of"] or "", json.dumps(summary["transitions"])),
                snapshot["as_of"], now, colours=colours)
            state["pending_notification"] = pending
        if pending is not None:
            summary["notification"] = _deliver_notification(state, lark, chat_id, pending, now,
                store=store, started=started, fresh=fresh)
            state["pending_notification"] = pending if summary["notification"] == "unknown" else None
            if summary["notification"] == "ok":
                state["notified"] = dict(state["notified"] or {}, **pending["colours"])
        elif state["notified"] is None or not transitions:
            state["notified"] = dict(state["notified"] or {}, **colours)
        store.save(state)
        return summary


def _card_markdown(value):
    """WeCom presentation only; preserve the original card for Lark delivery."""
    from .wecom_markdown import card_markdown
    return card_markdown(value)


def _run_wecom_status(core, notifier, store, now):
    now = now or datetime.now(timezone.utc)
    with store.locked():
        state = store.load()
        if store.restore_receipt(state) is not None:
            return {'action':'recovery_blocked', 'blocked':True, 'detail':'recovery_old_effects_unresolved'}
        snapshot = fetch_snapshot(core, now)
        if snapshot['available'] and is_older(snapshot['as_of'], state.get('wecom_last_as_of')):
            return {'action':'stale_skipped'}
        items = views.notifiable_items(snapshot)
        previous = state.get('wecom_notified')
        colours = {item['key']:item['color'] for item in items}
        events = state.setdefault('wecom_events', {})
        changed = []
        if previous is not None:
            for item in items:
                key, colour = item['key'], item['color']
                if colour not in ('green','yellow','red') or previous.get(key) == colour: continue
                sequence = events.get(key, 0) + 1
                # A retry, including one with a fresher snapshot, reuses the event id.
                dedupe = 'status:%s:%s' % (key, sequence)
                text = '%s：%s → %s\n%s' % (item['label'], previous.get(key, 'unknown'), colour, item.get('reason') or '')
                notifier.send_markdown(text[:4000], dedupe_key=dedupe)
                events[key] = sequence
                changed.append(key)
        state['wecom_notified'] = (colours if snapshot['available'] else
                                   dict(previous or {}, **{'core': colours['core']}))
        if snapshot['available']: state['wecom_last_as_of'] = snapshot['as_of']
        store.save(state)
        return {'action':'enqueued' if changed else 'unchanged', 'changes':changed, 'current':'unchanged'}


MAX_BRIEF_RECORDS = 14
BRIEF_RETRY_WINDOW = timedelta(hours=1)


def fetch_brief(core):
    try:
        return core.tool("get_brief")
    except (CoreUnavailable, CoreError):
        return None


def _nonblank(value):
    return isinstance(value, str) and bool(value.strip())


def _brief_key(briefs, date, chat_id):
    """Keep the original date slot while isolating another target's daily receipt."""
    primary = briefs.get(date)
    if primary is None or primary.get("chat_id") == chat_id:
        return date
    return date + ":" + _uuid("brief-target", chat_id)


def _bound_brief(record, chat_id, test):
    """A retry needs the original complete binding, never a freshly rendered body."""
    return (isinstance(record, dict) and record.get("chat_id") == chat_id
            and record.get("test") is test and _nonblank(record.get("uuid"))
            and isinstance(record.get("card"), dict) and bool(record["card"])
            and "revision" in record
            and (record["revision"] is None or _nonblank(record["revision"])))


def _brief_reconcile(date, test, reason):
    # No effect was attempted, so do not manufacture a successful delivery receipt
    # or overwrite a legacy unknown request with a new body.
    return {"brief": "unknown", "date": date, "test": test,
            "core": "unknown", "detail": reason}


def _brief_timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def _brief_retry_reason(record, now):
    first = _brief_timestamp(record.get("first_attempt_at"))
    deadline = _brief_timestamp(record.get("retry_deadline"))
    last = _brief_timestamp(record.get("at"))
    if first is None or deadline is None or last is None:
        return "retry_timing_missing_or_invalid"
    if not timedelta(0) < deadline - first <= BRIEF_RETRY_WINDOW:
        return "retry_deadline_invalid"
    if first > now or last > now or last < first:
        return "retry_clock_rollback_or_future_skew"
    if last >= deadline or now >= deadline:
        return "retry_window_expired"
    return None


def _brief_retry_blocked(date, test, outcome, reason):
    result = _brief_reconcile(date, test, reason)
    # A known API rejection remains a rejection; a closed window supplies no
    # successful receipt and does not turn it into an ambiguous delivery.
    if outcome == "rejected":
        result["brief"] = "rejected"
    return result


def _prune_briefs(briefs, protected=()):
    for key in sorted(briefs)[:-MAX_BRIEF_RECORDS]:
        if key not in protected and briefs[key].get("outcome") not in ("pending", "queued", "unknown"):
            del briefs[key]


def _reconcile_wecom_brief(state, record, lark, now, test):
    from adapters.notify.receipts import iter_receipts, read_receipt, successful_receipt
    mid = record.get('outbox_id') or record.get('message_id')
    outcome, detail, remote = 'unknown', 'outbox_receipt_unverified', None
    try:
        if mid is None:
            # A crash after enqueue but before saving its UUID still retains
            # the original logical key. Only reconcile one exact terminal row.
            matches = [row for row in iter_receipts(lark.spool_dir, source=lark.source)
                       if row.get('to') == 'owner' and row.get('dedupe_key') == record['uuid']]
            if len(matches) != 1:
                raise ValueError('outbox_locator_unknown')
            mid = matches[0]['id']
        row = read_receipt(mid, lark.spool_dir)
        ack = successful_receipt(mid, lark.spool_dir,
            expected={'to':'owner', 'source':lark.source, 'dedupe_key':record['uuid']})
        if ack is not None:
            outcome, detail, remote = 'ok', None, ack['remote_receipt_id']
        elif row is None:
            outcome, detail = 'queued', 'outbox_pending'
        elif row['status'] in ('failed', 'rejected'):
            outcome, detail = 'rejected', 'outbox_' + row['status']
        else:
            outcome, detail = 'unknown', 'outbox_delivery_unknown'
    except (ValueError, OSError, TypeError):
        pass
    record.update(outcome=outcome, at=now.isoformat(), detail=detail,
                  outbox_id=mid, message_id=remote)
    if not test and outcome == 'ok' and record['revision'] is not None:
        state.setdefault('brief_last_success', {})[record['chat_id']] = {
            'revision':record['revision'], 'message_id':remote,
            'date':record['date'], 'at':now.isoformat()}
    _record(state, now, 'brief_test' if test else 'brief', outcome, remote, detail, record.get('as_of'))
    return {'brief':outcome, 'date':record['date'], 'test':test,
            'core':record.get('core', 'unknown'), 'material_change':record.get('material_change')}


def run_brief(core, lark, store, chat_id, now=None, test=False):
    """One scheduled daily brief per target/date, independent of material revision.

    Persist card/revision/target/UUID and the original one-hour interval before
    the effect. Lark unknown/crash recovery replays that binding only inside the
    original interval; WeCom only looks up its queued intent. Tests have separate pending state and never
    advance normal success. Core receives no delivery-state/model arguments.
    """
    lark = as_notifier(lark, chat_id=chat_id)
    started = time.monotonic()
    now = now or datetime.now(timezone.utc)
    if not isinstance(now, datetime) or now.utcoffset() is None:
        return _brief_reconcile(None, test, "retry_host_time_invalid")
    date = now.astimezone(brief.LOCAL_TZ).date().isoformat()
    with store.locked():
        state = store.load()
        reason = store.recovery_check(state, chat_id, now,
            kind='brief_test' if test else 'brief', lark=lark)
        if reason:
            return dict(_brief_reconcile(date, test, reason), blocked=True)
        protected = (store.restore_receipt(state)[1]['protected']['briefs']
                     if '_recovery_restore' in state else ())
        briefs = state.get("briefs", {}) if test else state.setdefault("briefs", {})
        if test:
            records = state.setdefault("brief_tests", {})
            key = chat_id
            record = records.get(key)
        else:
            primary = briefs.get(date)
            if primary and primary.get("chat_id") != chat_id:
                if primary.get("outcome") in ("pending", "queued", "unknown"):
                    return _brief_reconcile(date, test, "pending_target_unbound_or_changed")
                if not primary.get("chat_id") and primary.get("outcome") == "ok":
                    return _brief_reconcile(date, test, "legacy_success_target_unbound")
            records = briefs
            key = _brief_key(briefs, date, chat_id)
            record = records.get(key)

        outcome = (record or {}).get("outcome")
        if is_wecom(lark) and record:
            # Upgrade legacy "ok/outbox_enqueued" without retaining its false
            # success revision. Queue ids are only locators for reconciliation.
            if record.get('detail') == 'outbox_enqueued':
                record['outbox_id'] = record.get('outbox_id') or record.get('message_id')
                outcome = record['outcome'] = 'queued'
                previous = state.get('brief_last_success', {}).get(chat_id, {})
                if previous.get('message_id') == record['outbox_id']:
                    state['brief_last_success'].pop(chat_id, None)
            if outcome in ('queued', 'pending', 'unknown', 'rejected'):
                if not _bound_brief(record, chat_id, test):
                    return _brief_reconcile(date, test, 'pending_original_binding_unavailable')
                result = _reconcile_wecom_brief(state, record, lark, now, test)
                store.save(state)
                return result
        if outcome in ("pending", "unknown", "rejected"):
            if not _bound_brief(record, chat_id, test):
                return _brief_reconcile(date, test, "pending_original_binding_unavailable")
        elif outcome == "ok":
            if not _bound_brief(record, chat_id, test) or not _nonblank(record.get("message_id")):
                return _brief_reconcile(date, test, "success_receipt_unverified")
            if not test or record["uuid"] == _uuid("brief-test", chat_id, now.isoformat()):
                return {"brief": "already_sent", "date": date, "test": test}
            record = None  # a new explicit test invocation, isolated from daily state

        if not test and not brief.in_send_window(now):
            if record is None:
                records[key] = {"outcome": "missed_window", "at": now.isoformat(),
                                "uuid": None, "chat_id": chat_id, "test": False}
                store.save(state)
            return {"brief": "outside_window", "date": date}

        if outcome in ("pending", "unknown", "rejected"):
            reason = _brief_retry_reason(record, now)
            if reason:
                return _brief_retry_blocked(date, test, outcome, reason)

        if record is None or outcome not in ("pending", "unknown", "rejected"):
            response = fetch_brief(core)
            if '_recovery_restore' in state and (not response or response.get('status')=='unavailable'):
                return dict(_brief_reconcile(date, test, 'recovery_current_core_unavailable'), blocked=True)
            revision = ((response or {}).get("data") or {}).get("revision")
            revision = revision if _nonblank(revision) else None
            last_success = state.get("brief_last_success", {}).get(chat_id) or {}
            record = {"outcome": "pending", "at": now.isoformat(), "date": date,
                      "first_attempt_at": now.isoformat(),
                      "retry_deadline": (now + BRIEF_RETRY_WINDOW).isoformat(),
                      "uuid": _uuid("brief-test" if test else "brief", chat_id,
                                    now.isoformat() if test else date),
                      "chat_id": chat_id, "test": test,
                      "card": brief.render_brief(response, now, test=test), "revision": revision,
                      "as_of": (response or {}).get("as_of"),
                      "core": "ok" if response and response.get("status") != "unavailable" else "unavailable",
                      "material_change": revision is not None and revision != last_success.get("revision")}
        # Lock waits, Core reads and rendering consume the original interval.
        reason = _brief_retry_reason(record, now + timedelta(seconds=time.monotonic() - started))
        if reason:
            return _brief_retry_blocked(date, test, outcome, reason)
        reason = (store.recovery_check(state, chat_id, now + timedelta(seconds=time.monotonic()-started),
            kind='brief_test' if test else 'brief', lark=lark) if '_recovery_restore' in state else None)
        if reason:
            return dict(_brief_reconcile(date, test, reason), blocked=True)
        original_record = records.get(key)
        record = dict(record, outcome="pending", at=now.isoformat())
        records[key] = record
        store.save(state)  # durable bound intent BEFORE any network effect
        reason = _brief_retry_reason(record, now + timedelta(seconds=time.monotonic() - started))
        if reason:
            if original_record is not None:
                records[key] = original_record
                store.save(state)  # restore the original receipt, without a delivery log entry
            return _brief_retry_blocked(date, test, outcome, reason)
        kind = "brief_test" if test else "brief"
        reason = (store.recovery_check(state, chat_id, now + timedelta(seconds=time.monotonic()-started),
            kind='brief_test' if test else 'brief', lark=lark, observe=True) if '_recovery_restore' in state else None)
        if reason:
            return dict(_brief_reconcile(date, test, reason), blocked=True)
        # Recovery receipt fsync also consumes the original retry interval.
        reason = _brief_retry_reason(record, now + timedelta(seconds=time.monotonic() - started))
        if reason:
            if original_record is not None:
                records[key] = original_record
                store.save(state)
            return _brief_retry_blocked(date, test, outcome, reason)
        try:
            message_id = (lark.send_markdown(_card_markdown(record["card"]), dedupe_key=record["uuid"])
                          if is_wecom(lark) else lark.send_card(record["card"], to="chat:"+record["chat_id"], dedupe_key=record["uuid"]))
            if not _nonblank(message_id):
                raise LarkUnknown("send response has no nonblank message_id")
            outcome, detail = ("queued", "outbox_enqueued") if is_wecom(lark) else ("ok", None)
        except (KeyError, TypeError):
            # Existing LarkClient indexes code-0 data.message_id. Missing/null data
            # is uncertain delivery, not success or a safe new UUID/body request.
            message_id, outcome, detail = None, "unknown", "send response lacks a valid message receipt"
        except LarkUnknown as exc:
            message_id, outcome, detail = None, "unknown", str(exc)
        except LarkRejected as exc:
            message_id, outcome, detail = None, "rejected", str(exc)
        _record(state, now, kind, outcome, message_id, detail, record.get("as_of"))
        record.update(outcome=outcome, at=now.isoformat(), message_id=message_id, detail=detail)
        if is_wecom(lark):
            record['outbox_id'] = message_id
            record['message_id'] = None
        if not test and outcome == "ok" and record["revision"] is not None:
            state.setdefault("brief_last_success", {})[record["chat_id"]] = {
                "revision": record["revision"], "message_id": message_id,
                "date": record["date"], "at": now.isoformat()}
        if not test:
            _prune_briefs(briefs, protected)
        store.save(state)
        return {"brief": outcome, "date": date, "test": test,
                "core": record.get("core", "unknown"), "material_change": record.get("material_change")}


def _dry_run(snapshot, now, notified=None):
    current_card, notification, transitions, _ = plan(snapshot, notified, now)
    return {"current_card": current_card, "notification_card": notification,
            "transitions": transitions, "snapshot": snapshot}


def main(argv=None, env=None, core=None, lark=None, *, binding_ref=None):
    # Only trusted host assembly supplies binding_ref; Core rechecks it per call.
    env = os.environ if env is None else env
    parser = argparse.ArgumentParser(prog="python -m adapters.lark_status")
    parser.add_argument("--send", action="store_true", help="deliver to Lark and update the state file")
    parser.add_argument("--fixture", help="render from a saved tool response (dry run only)")
    parser.add_argument("--brief", action="store_true", help="the daily brief instead of the status card")
    parser.add_argument("--test", action="store_true", help="with --brief --send: a marked test brief, "
                        "sent now and not counted as the day's brief")
    args = parser.parse_args(argv)
    now = datetime.now(timezone.utc)
    if args.test and not (args.brief and args.send):
        print("--test only applies to --brief --send", file=sys.stderr)
        return 2

    if args.brief and args.fixture:
        with open(args.fixture, encoding="utf-8") as f:
            response = json.load(f)
        at = card._dt(response.get("as_of")) or now
        print(json.dumps(brief.render_brief(response, at), ensure_ascii=False, indent=1))
        return 0

    if args.fixture:
        if args.send:
            print("--fixture is preview only; it cannot be combined with --send", file=sys.stderr)
            return 2
        with open(args.fixture, encoding="utf-8") as f:
            response = json.load(f)
        snapshot = views.build_snapshot(response, now=now)
        # a fixture is a moment in the past: show ages relative to it, not to today
        as_of = card._dt(snapshot["as_of"]) or now
        print(json.dumps(_dry_run(snapshot, as_of), ensure_ascii=False, indent=1))
        return 0

    socket_path = env.get("ASSISTHUB_CORE_SOCKET")
    if core is None and not socket_path:
        print("ASSISTHUB_CORE_SOCKET is not set", file=sys.stderr)
        return 2
    core = core or CoreClient(socket_path, binding_ref=binding_ref)
    if args.brief and not args.send:
        print(json.dumps(brief.render_brief(fetch_brief(core), now), ensure_ascii=False, indent=1))
        return 0
    if not args.send:
        print(json.dumps(_dry_run(fetch_snapshot(core, now), now), ensure_ascii=False, indent=1))
        return 0

    wecom = backend_name(env) == "wecom"
    required = (("ASSISTHUB_LARK_STATUS_STATE",) if wecom else
                ("ASSISTHUB_LARK_STATUS_CHAT_ID", "ASSISTHUB_LARK_STATUS_STATE"))
    chat_id = "owner" if wecom else env.get("ASSISTHUB_LARK_STATUS_CHAT_ID")
    missing = [name for name in required if not env.get(name)]
    if missing:
        print("missing settings: %s" % ", ".join(missing), file=sys.stderr)
        return 2
    store = StateStore(env["ASSISTHUB_LARK_STATUS_STATE"])
    try:
        with store.locked():
            host = None if wecom else store.current_recovery_host(store.load())
        if wecom:
            lark = lark or get_notifier(source='lark_status', environ=env)
        elif host is not None:
            config, credentials = host
            if env['ASSISTHUB_LARK_STATUS_CHAT_ID'] != config['chat_id']:
                raise ValueError('recovery_target_changed')
            lark = lark or get_notifier(source='lark_status', environ={'FEISHU_APP_ID':credentials['app_id'], 'FEISHU_APP_SECRET':credentials['app_secret'], 'FEISHU_DOMAIN':config['domain']}, chat_id=chat_id)
        else:
            if not all(env.get(k) for k in ('FEISHU_APP_ID','FEISHU_APP_SECRET')):
                print('missing settings: FEISHU_APP_ID / FEISHU_APP_SECRET', file=sys.stderr)
                return 2
            lark = lark or get_notifier(source='lark_status', environ=env, chat_id=chat_id)
    except (OSError,ValueError,TypeError,KeyError,RuntimeError):
        print('recovery guard or current authority unavailable', file=sys.stderr)
        return 2
    if args.brief:
        summary = run_brief(core, lark, store, chat_id, now, test=args.test)
        print(json.dumps(summary, ensure_ascii=False))
        return 1 if summary.get('blocked') or summary.get("brief") == "rejected" else 0
    summary = run_once(core, lark, store, chat_id, now)
    print(json.dumps(summary, ensure_ascii=False))
    return 1 if summary.get('blocked') or "rejected" in (summary.get("current"), summary.get("notification")) else 0
