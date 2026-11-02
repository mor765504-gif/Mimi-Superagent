"""User Feed state, using the existing Core single writer and source ACL.

Host injects its existing Store and U06 FeedService. No implicit DB creation or
schema migration. identity is a host-only argument; payload never carries owner.
"""
from datetime import datetime, timezone
from .resources.repository import transaction, dumps, loads


class FeedStateError(ValueError):
    pass


def require(condition, code):
    if not condition:
        raise FeedStateError(code)


class FeedStateService:
    OPERATIONS = frozenset(('get_feed_states', 'mark_feed_read', 'set_feed_rating'))

    def __init__(self, store, content_source, clock=None):
        self.store, self.content_source = store, content_source
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def call(self, operation, payload, identity):
        require(isinstance(identity, dict) and identity.get('authenticated') is True
                and isinstance(identity.get('principal'), str) and bool(identity['principal'].strip()),
                'trusted_identity_required')
        require(operation in self.OPERATIONS and isinstance(payload, dict), 'invalid_operation')
        allowed = {'content_ids'} if operation == 'get_feed_states' else (
            {'content_ids', 'request_key', 'expected_versions'} if operation == 'mark_feed_read'
            else {'content_id', 'rating', 'request_key', 'expected_version'})
        require(not (payload.keys() - allowed), 'untrusted_or_unknown_fields')
        ids = payload.get('content_ids') if operation != 'set_feed_rating' else [payload.get('content_id')]
        require(isinstance(ids, list) and len(ids) <= 1000 and
                all(isinstance(i, str) and 0 < len(i) <= 2048 for i in ids), 'invalid_content_ids')
        require(len(ids) == len(set(ids)), 'duplicate_content_ids')
        ids = sorted(ids)
        # All source authorization occurs before the DB transaction, including
        # replay; cached receipts never bypass changed content permissions.
        for cid in ids:
            item = self.content_source.detail(identity, cid)
            require(isinstance(item, dict) and item.get('content_id') == cid, 'content_unavailable')
        owner = identity['principal']
        command = {'operation': operation, **payload}
        if operation != 'get_feed_states':
            key = payload.get('request_key')
            require(isinstance(key, str) and 0 < len(key) <= 256, 'request_key_required')
            if operation == 'mark_feed_read':
                versions = payload.get('expected_versions')
                require(isinstance(versions, dict) and set(versions) == set(ids), 'expected_versions_required')
            else:
                require('rating' in payload and payload['rating'] in ('up', 'down', None), 'invalid_rating')
                versions = {ids[0]: payload.get('expected_version')}
            require(all(type(v) is int and v >= 0 for v in versions.values()), 'invalid_expected_version')
            if operation == 'mark_feed_read':
                command['content_ids'] = ids
        with transaction(self.store) as conn:
            states = [self._state(conn, owner, cid) for cid in ids]
            if operation == 'get_feed_states':
                return self._projection(ids, states)
            encoded = dumps(command)
            previous = conn.execute('SELECT command_json, receipt_json FROM feed_state_requests '
                                    'WHERE owner=? AND request_key=?', (owner, key)).fetchone()
            if previous:
                require(previous[0] == encoded, 'request_key_conflict')
                return {**loads(previous[1]), 'replayed': True}
            conflicts = [s['content_id'] for s in states if s['version'] != versions[s['content_id']]]
            if conflicts:
                return {'applied': False, 'reason': 'version_conflict', 'request_key': key,
                        'conflicts': conflicts, **self._projection(ids, states)}
            stamp = self.clock().isoformat()
            for state in states:
                read_at = state['read_at'] or stamp if operation == 'mark_feed_read' else state['read_at']
                rating = payload['rating'] if operation == 'set_feed_rating' else state['rating']
                if read_at == state['read_at'] and rating == state['rating']:
                    continue
                conn.execute('INSERT INTO feed_states VALUES (?,?,?,?,?,?) '
                             'ON CONFLICT(owner,content_id) DO UPDATE SET '
                             'read_at=excluded.read_at,rating=excluded.rating,version=excluded.version,'
                             'updated_at=excluded.updated_at',
                             (owner, state['content_id'], read_at, rating, state['version'] + 1, stamp))
            states = [self._state(conn, owner, cid) for cid in ids]
            receipt = {'applied': True, 'reason': None, 'request_key': key,
                       'replayed': False, **self._projection(ids, states)}
            conn.execute('INSERT INTO feed_state_requests VALUES (?,?,?,?)', (owner, key, encoded, dumps(receipt)))
            return receipt

    @staticmethod
    def _state(conn, owner, cid):
        row = conn.execute('SELECT content_id,read_at,rating,version,updated_at FROM feed_states '
                           'WHERE owner=? AND content_id=?', (owner, cid)).fetchone()
        return dict(zip(('content_id', 'read_at', 'rating', 'version', 'updated_at'), row)) if row else {
            'content_id': cid, 'read_at': None, 'rating': None, 'version': 0, 'updated_at': None}

    @staticmethod
    def _projection(ids, states):
        return {'content_ids': ids, 'states': states,
                'unread_count': sum(s['read_at'] is None for s in states), 'scope': 'explicit_content_ids'}
