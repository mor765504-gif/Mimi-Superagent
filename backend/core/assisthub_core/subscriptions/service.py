"""Subscription commands and query. All facts remain local to Core."""
import uuid
from decimal import Decimal
from datetime import datetime, timezone
from ..contracts import canonical_json, content_hash
from . import contracts as c, repository as r


def _decimal_key(value):
    """Exact decimal identity without Decimal.normalize context rounding."""
    if value is None:
        return None
    number = Decimal(value)
    if number == 0:
        return "0"
    value = format(number, "f")
    return value.rstrip("0").rstrip(".") if "." in value else value


def record_subscription(conn, args, now):
    c.fields(args, c.ASSET_FIELDS + ('asset_id', 'expected_version', 'source_ref', 'request_key'))
    replay = r.replay(conn, 'record_subscription', args)
    if replay is not None:
        return replay
    source = c.text(args.get('source_ref'), 'source_ref')
    changes = c.asset_changes(args)
    asset_id = args.get('asset_id')
    if asset_id is not None:
        c.text(asset_id, 'asset_id')
        c.integer(args.get('expected_version'), 'expected_version', 1)
        item = r.asset(conn, asset_id)
        if item is None:
            return r.receipt(False, 'not_found', asset=None)
        if item['version'] != args['expected_version']:
            return r.receipt(False, 'version_conflict', asset=item)
        item.update(changes)
        item['version'] += 1
        item['source_refs'] = list(dict.fromkeys(item['source_refs'] + [source]))
    else:
        c.require(args.get('expected_version') is None, 'new asset has no expected_version')
        c.text(changes.get('service_name'), 'service_name')
        asset_id = uuid.uuid4().hex
        item = dict.fromkeys(c.ASSET_FIELDS)
        item.update(status='unknown', **{k: v for k, v in changes.items() if k != 'status'})
        item['status'] = changes.get('status', 'unknown')
        item.update(asset_id=asset_id, version=1, source_refs=[source])
    c.require(item['recurring_amount_minor'] is None or item['billing_currency'] is not None,
              'recurring amount requires billing currency')
    stamp = now.astimezone(timezone.utc).isoformat()
    item['updated_at'] = stamp
    if item['status'] == 'cancelled' and item['cancelled_at'] is None:
        item['cancelled_at'] = stamp
    columns = ('asset_id',) + c.ASSET_FIELDS + ('version', 'updated_at', 'source_refs_json')
    values = dict(item, source_refs_json=canonical_json(item['source_refs']))
    conn.execute('INSERT INTO subscription_assets ('+','.join(columns)+') VALUES ('+','.join('?' for _ in columns)+') '
                 'ON CONFLICT(asset_id) DO UPDATE SET '+','.join(k+'=excluded.'+k for k in columns if k != 'asset_id'),
                 [values[k] for k in columns])
    conn.execute('INSERT INTO subscription_asset_versions VALUES (?,?,?)', (asset_id, item['version'], canonical_json(item)))
    from .reminders import refresh_asset
    refresh_asset(conn, item, now)
    return r.remember(conn, 'record_subscription', args, r.receipt(True, None, asset=item))


def record_subscription_observation(conn, args, now):
    # Validate authority before replaying even historical public receipts.
    obs = c.observation(args, now)
    _require_public_candidate(obs)
    return _record_observation(conn, args, obs, now, 'record_subscription_observation')


def _require_public_candidate(obs):
    c.require(obs.get('source_type') in ('manual', 'document'), 'trusted source requires host evidence')
    c.require(obs.get('verification') in ('unverified', 'unknown', 'unavailable'),
              'verified observation requires host evidence')


def _record_observation(conn, args, obs, now, operation):
    replay = r.replay(conn, operation, args)
    if replay is not None:
        if operation == 'record_subscription_observation' and replay.get('observation') is not None:
            _require_public_candidate(replay['observation'])
        return replay
    asset = r.asset(conn, obs['asset_id'])
    if asset is None:
        return r.receipt(False, 'not_found', observation=None)
    if obs['external_id'] is not None:
        scope = (asset['service_name'], asset['account_alias']) if obs['kind'] == 'invoice' else (obs['asset_id'],)
        identity = (scope, obs['kind'], obs['source_ref'], obs['external_id'])
    elif obs['kind'] == 'invoice':
        identity = (asset['service_name'], asset['account_alias'], obs['billing_period'],
                    _decimal_key(obs['original_value']),
                    obs['original_currency'], obs['content_hash'])
    else:
        identity = (obs['asset_id'], obs['kind'], obs['source_ref'], obs['raw_locator'], obs['observed_at'])
    identity_key = ('host:' if operation == 'record_provider_balance' else '') + content_hash(identity)
    facts = {k: obs[k] for k in ('asset_id', 'kind', 'original_currency', 'original_value', 'normalized', 'billing_period')}
    if facts['original_value'] is not None:
        facts['original_value'] = _decimal_key(facts['original_value'])
    fact_hash = content_hash(facts)
    existing = conn.execute('SELECT * FROM subscription_observations WHERE identity_key=?', (identity_key,)).fetchone()
    if existing:
        if operation == 'record_subscription_observation':
            _require_public_candidate(r.observation(existing))
        reason = 'duplicate' if existing['fact_hash'] == fact_hash else 'source_conflict'
        return r.remember(conn, operation, args,
                          r.receipt(False, reason, observation=r.observation(existing)))
    obs.update(observation_id=uuid.uuid4().hex, recorded_at=now.isoformat())
    row = dict(obs, normalized_json=canonical_json(obs['normalized']), identity_key=identity_key, fact_hash=fact_hash)
    del row['normalized']
    conn.execute('INSERT INTO subscription_observations ('+','.join(row)+') VALUES ('+','.join('?' for _ in row)+')', list(row.values()))
    if obs['kind'] == 'balance':
        from .reminders import refresh_balance
        refresh_balance(conn, asset, obs['observation_id'], now)
    return r.remember(conn, operation, args, r.receipt(True, None, observation=obs))


def get_subscriptions(conn, args, now):
    c.fields(args, ('service', 'status', 'filter'))
    if args.get('status') is not None:
        c.require(args['status'] in c.STATUSES, 'invalid status')
    for key in ('service', 'filter'):
        if args.get(key) is not None:
            c.text(args[key], key)
    assets, upcoming, gaps = [], [], []
    for row in conn.execute('SELECT asset_id FROM subscription_assets ORDER BY service_name,asset_id'):
        item = r.asset(conn, row['asset_id'])
        if args.get('service') and args['service'].casefold() not in item['service_name'].casefold():
            continue
        if args.get('status') and args['status'] != item['status']:
            continue
        if args.get('filter') and args['filter'].casefold() not in ' '.join(str(item[k] or '') for k in ('service_name', 'account_alias', 'product_plan')).casefold():
            continue
        latest = {}
        for obsrow in conn.execute('SELECT * FROM subscription_observations WHERE asset_id=? ORDER BY observed_at DESC,rowid DESC', (item['asset_id'],)):
            obs = r.observation(obsrow)
            if obs['kind'] in latest:
                continue
            obs['stale'] = (now-datetime.fromisoformat(obs['observed_at'])).total_seconds() > c.STALE_SECONDS
            latest[obs['kind']] = obs
        item['latest_observations'] = latest
        item['unknown_fields'] = [k for k in c.ASSET_FIELDS if item[k] is None or item[k] == 'unknown']
        item['stale_fields'] = [kind for kind, obs in latest.items() if obs['stale']]
        item['unknown_observations'] = [kind for kind, obs in latest.items() if obs['verification'] in ('unknown', 'unavailable', 'unverified')]
        if not latest:
            item['unknown_observations'].append('no_observations')
        if item['unknown_fields'] or item['stale_fields'] or item['unknown_observations']:
            gaps.append(item['asset_id']+': unknown/stale fields; see asset details')
        if item['status'] == 'active' and item['renewal_at'] and datetime.fromisoformat(item['renewal_at']) >= now:
            upcoming.append({'asset_id': item['asset_id'], 'renewal_at': item['renewal_at']})
        assets.append(item)
    return {'assets': assets, 'upcoming_renewals': sorted(upcoming, key=lambda x: x['renewal_at']), 'coverage_gaps': gaps}


COMMANDS = {'record_subscription': record_subscription, 'record_subscription_observation': record_subscription_observation}

from .reminders import manage_subscription_reminder
COMMANDS["manage_subscription_reminder"] = manage_subscription_reminder
