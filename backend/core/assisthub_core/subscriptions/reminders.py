"""Versioned, one-shot reminder policies projected into the existing jobs queue.

Renewal dates come only from asset facts; lead_days is explicit user policy.
Queue insertion is in the same Store transaction as each policy/fact change.
"""
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from ..contracts import CONTRACT_VERSION, canonical_json
from . import contracts as c, repository as r

JOB_KIND = 'subscription_reminder'


def latest_balance(conn, aid, now, currency):
    row = conn.execute("SELECT * FROM subscription_observations WHERE asset_id=? AND kind='balance' "
                       'ORDER BY observed_at DESC,rowid DESC LIMIT 1', (aid,)).fetchone()
    if row is None or not row['identity_key'].startswith('host:') or row['source_type'] != 'official_api' or row['verification'] != 'verified':
        return None
    if row['original_value'] is None or row['original_currency'] != currency:
        return None
    if (now-datetime.fromisoformat(row['observed_at'])).total_seconds() > c.STALE_SECONDS:
        return None
    return r.observation(row)


def eligibility(conn, asset, rem, now):
    if asset['status'] != 'active':
        return None, 'asset_not_active', None
    if rem['reminder_type'] == 'renewal':
        if asset['renewal_at'] is None:
            return None, 'renewal_unknown', None
        return (datetime.fromisoformat(asset['renewal_at'])-timedelta(days=rem['lead_days'])).isoformat(), None, None
    balance = latest_balance(conn, asset['asset_id'], now, rem['currency'])
    if balance is None:
        return None, 'balance_unavailable', None
    if Decimal(balance['original_value']) > Decimal(rem['threshold_value']):
        return None, 'above_threshold', balance
    return now.isoformat(), None, balance


def queue(conn, rem, now):
    if rem['status'] != 'active' or rem['next_notification'] is None:
        return
    event_key = 'subscription:%s:%s:%s' % (rem['reminder_id'], rem['version'], rem['source_version'])
    payload = dict(reminder_id=rem['reminder_id'], reminder_version=rem['version'],
                   source_version=rem['source_version'], event_key=event_key)
    conn.execute("INSERT OR IGNORE INTO jobs (kind,dedupe_key,input_version,payload_json,state,max_attempts,run_after,updated_at) "
                 "VALUES (?,?,?,?,'queued',5,?,?)", (JOB_KIND, event_key, CONTRACT_VERSION, canonical_json(payload),
                                                    rem['next_notification'], now.isoformat()))


def save(conn, rem):
    conn.execute('INSERT INTO subscription_reminders ('+','.join(rem)+') VALUES ('+','.join('?' for _ in rem)+') '
                 'ON CONFLICT(reminder_id) DO UPDATE SET '+','.join(k+'=excluded.'+k for k in rem if k != 'reminder_id'),
                 list(rem.values()))


def refresh_asset(conn, asset, now):
    for row in conn.execute('SELECT * FROM subscription_reminders WHERE asset_id=?', (asset['asset_id'],)).fetchall():
        rem = dict(row)
        attempted = conn.execute('SELECT 1 FROM subscription_notifications WHERE reminder_id=? AND reminder_version=?',
                                 (rem['reminder_id'], rem['version'])).fetchone() is not None
        prior_attempt = conn.execute('SELECT 1 FROM subscription_notifications WHERE reminder_id=? LIMIT 1',
                                     (rem['reminder_id'],)).fetchone() is not None
        already_notified = attempted or (prior_attempt and rem['next_notification'] is None)
        prior_due = rem['due_at']
        rem['source_version'] = asset['version']
        rem['version'] += 1
        if asset['status'] == 'cancelled':
            rem['status'] = 'cancelled'
        due, reason, _ = eligibility(conn, asset, rem, now)
        if rem['reminder_type'] == 'balance' and rem['status'] == 'active' and not reason:
            due = prior_due  # an asset edit does not start a new low-balance episode
        rem['due_at'] = due
        if rem['status'] not in ('paused', 'cancelled'):
            rem['status'] = 'blocked' if reason else 'active'
        rem['next_notification'] = due if rem['status'] == 'active' else None
        if already_notified and prior_due == due:
            rem['next_notification'] = None
        rem['updated_at'] = now.isoformat()
        save(conn, rem)
        queue(conn, rem, now)


def refresh_balance(conn, asset, observation_id, now):
    # Late old reads remain history; they must not undo the latest provider state.
    latest = conn.execute("SELECT observation_id FROM subscription_observations WHERE asset_id=? AND kind='balance' "
                          "ORDER BY observed_at DESC,rowid DESC LIMIT 1", (asset['asset_id'],)).fetchone()
    if latest is None or latest[0] != observation_id:
        return
    for row in conn.execute("SELECT * FROM subscription_reminders WHERE asset_id=? AND reminder_type='balance' "
                            "AND status IN ('active','blocked')", (asset['asset_id'],)).fetchall():
        rem = dict(row)
        due, reason, _ = eligibility(conn, asset, rem, now)
        status = 'blocked' if reason else 'active'
        if status == rem['status']:
            continue  # same threshold episode: no repeat notifications while still low
        rem.update(status=status, due_at=due, next_notification=due, version=rem['version']+1,
                   source_version=asset['version'], updated_at=now.isoformat())
        save(conn, rem)
        queue(conn, rem, now)


def manage_subscription_reminder(conn, args, now):
    c.fields(args, ('action', 'asset_id', 'reminder_id', 'reminder_type', 'lead_days',
                    'threshold_value', 'currency', 'expected_version', 'request_key'))
    action = args.get('action')
    c.require(action in ('create', 'update', 'pause', 'resume', 'cancel', 'list'), 'invalid reminder action')
    if action == 'list':
        c.fields(args, ('action', 'asset_id'))
        sql = 'SELECT * FROM subscription_reminders'
        rows = conn.execute(sql+' WHERE asset_id=?' if args.get('asset_id') else sql,
                            (args['asset_id'],) if args.get('asset_id') else ())
        reminders = []
        for row in rows.fetchall():
            item = dict(row)
            last = conn.execute('SELECT status,message_id,prepared_at,finished_at,source_version,reminder_version '
                                'FROM subscription_notifications WHERE reminder_id=? ORDER BY rowid DESC LIMIT 1',
                                (item['reminder_id'],)).fetchone()
            item['last_delivery'] = dict(last) if last else None
            reminders.append(item)
        return {'reminders': reminders}
    replay = r.replay(conn, 'manage_subscription_reminder', args)
    if replay is not None:
        return replay
    if action == 'create':
        c.require(args.get('reminder_id') is None and args.get('expected_version') is None, 'create has no version/id')
        aid = c.text(args.get('asset_id'), 'asset_id')
        asset = r.asset(conn, aid)
        if asset is None:
            return r.receipt(False, 'not_found', reminder=None)
        rem = dict(reminder_id=uuid.uuid4().hex, asset_id=aid, reminder_type=args.get('reminder_type', 'renewal'),
                   due_at=None, status='active', source_version=asset['version'], version=1,
                   lead_days=args.get('lead_days'), threshold_value=args.get('threshold_value'), currency=args.get('currency'),
                   last_notification=None, next_notification=None, updated_at=now.isoformat())
    else:
        c.fields(args, ('action', 'reminder_id', 'lead_days', 'threshold_value', 'currency', 'expected_version', 'request_key'))
        rem = r.reminder(conn, c.text(args.get('reminder_id'), 'reminder_id'))
        c.integer(args.get('expected_version'), 'expected_version', 1)
        if rem is None:
            return r.receipt(False, 'not_found', reminder=None)
        if rem['version'] != args['expected_version']:
            return r.receipt(False, 'version_conflict', reminder=rem)
        if rem['status'] == 'cancelled':
            return r.receipt(False, 'already_cancelled', reminder=rem)
        asset = r.asset(conn, rem['asset_id'])
        if action == 'update':
            rem.update({k: args[k] for k in ('lead_days', 'threshold_value', 'currency') if k in args})
        else:
            c.require(not any(k in args for k in ('lead_days', 'threshold_value', 'currency')), 'policy changes require update')
        rem['version'] += 1
        rem['source_version'] = asset['version']
        rem['updated_at'] = now.isoformat()
        rem['status'] = {'pause': 'paused', 'resume': 'active', 'cancel': 'cancelled'}.get(action, rem['status'])
    c.require(rem['reminder_type'] in ('renewal', 'balance'), 'invalid reminder_type')
    if rem['reminder_type'] == 'renewal':
        c.integer(rem['lead_days'], 'lead_days')
        c.require(rem['lead_days'] <= 3660, 'lead_days too large')
        c.require(rem['threshold_value'] is None and rem['currency'] is None, 'renewal has no balance threshold')
    else:
        c.require(rem['lead_days'] is None, 'balance has no lead_days')
        c.decimal(rem['threshold_value'], 'threshold_value')
        c.require(rem['threshold_value'] is not None and Decimal(rem['threshold_value']) >= 0, 'threshold_value required and nonnegative')
        c.currency(rem['currency'])
        c.require(rem['currency'] is not None, 'threshold requires currency')
    due, reason, _ = eligibility(conn, asset, rem, now)
    if action in ('create', 'resume') and reason and reason != 'above_threshold':
        return r.receipt(False, reason, reminder=None if action == 'create' else r.reminder(conn, rem['reminder_id']))
    rem['due_at'] = due
    if rem['status'] not in ('paused', 'cancelled'):
        rem['status'] = 'blocked' if reason else 'active'
    rem['next_notification'] = due if rem['status'] == 'active' else None
    save(conn, rem)
    queue(conn, rem, now)
    return r.remember(conn, 'manage_subscription_reminder', args, r.receipt(True, None, reminder=rem))
