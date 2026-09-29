"""Host-only provider response ingestion; never register as a named/worker tool.

The caller must obtain the response through an authorized provider read, and bind
its asset, source, locator and timestamp outside model arguments. Only a separate
privileged transport may supply privileged=True. This package does no I/O itself.
"""
from datetime import datetime, timezone
from ..contracts import content_hash
from . import contracts as c
from .service import _record_observation


class ObservationService:
    def __init__(self, store, clock=None):
        self.store = store
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def record_provider_balance(self, args, *, privileged=False):
        c.require(privileged is True, 'host_only')
        c.fields(args, ('asset_id', 'source_ref', 'raw_locator', 'observed_at', 'request_key', 'response'))
        response = args.get('response')
        c.require(isinstance(response, dict), 'provider response required')
        status = response.get('status')
        c.require(status in ('ok', 'unknown', 'unavailable', 'failed'), 'invalid provider status')
        if status == 'ok':
            c.require(response.get('kind') == 'balance', 'provider did not return balance')
            c.require(response.get('value') is not None, 'available balance needs value')
        observation = {k: v for k, v in args.items() if k != 'response'}
        observation.update(kind='balance', source_type='official_api',
                           verification='verified' if status == 'ok' else ('unknown' if status == 'unknown' else 'unavailable'),
                           original_value=response.get('value') if status == 'ok' else None,
                           original_currency=response.get('currency') if status == 'ok' else None,
                           content_hash=content_hash(response))
        now = self.clock()
        obs = c.observation(observation, now)
        # No provider/file/network reads occur inside the writer transaction.
        with self.store._lock:
            self.store.conn.execute('BEGIN IMMEDIATE')
            try:
                result = _record_observation(self.store.conn, args, obs, now, 'record_provider_balance')
                self.store.conn.execute('COMMIT')
                return result
            except BaseException:
                self.store.conn.execute('ROLLBACK')
                raise
