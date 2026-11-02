"""SQL helpers; mutations run only inside Store.command's writer transaction."""
import json
from ..contracts import canonical_json, content_hash
from .contracts import text


def asset(conn, asset_id):
    row = conn.execute('SELECT * FROM subscription_assets WHERE asset_id=?', (asset_id,)).fetchone()
    if row is None:
        return None
    item = dict(row)
    item['source_refs'] = json.loads(item.pop('source_refs_json'))
    item['auto_renew'] = None if item['auto_renew'] is None else bool(item['auto_renew'])
    return item


def observation(row):
    item = dict(row)
    item['normalized'] = json.loads(item.pop('normalized_json'))
    item.pop('fact_hash', None)
    item.pop('identity_key', None)
    return item


def reminder(conn, reminder_id):
    row = conn.execute('SELECT * FROM subscription_reminders WHERE reminder_id=?', (reminder_id,)).fetchone()
    return dict(row) if row else None


def receipt(applied, reason, **data):
    return dict(applied=applied, reason=reason, **data)


def replay(conn, operation, args):
    key = text(args.get('request_key'), 'request_key')
    row = conn.execute('SELECT * FROM subscription_requests WHERE operation=? AND request_key=?', (operation, key)).fetchone()
    if row:
        if row['payload_hash'] != content_hash(args):
            return receipt(False, 'request_conflict')
        result = json.loads(row['response_json'])
        return dict(result, applied=False, reason='already_recorded')
    return None


def remember(conn, operation, args, result):
    conn.execute('INSERT INTO subscription_requests VALUES (?,?,?,?)',
                 (operation, args['request_key'].strip(), content_hash(args), canonical_json(result)))
    return result
