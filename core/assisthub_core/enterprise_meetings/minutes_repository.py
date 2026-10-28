"""In-memory fixture port only; no independent database or durable guarantees."""
from copy import deepcopy
from threading import Lock

class FakeMinutesRepository:
    def __init__(self):
        self._records = {}
        self._lock = Lock()

    def get(self, domain_id, key):
        with self._lock:
            return deepcopy(self._records.get((domain_id, key)))

    def put_if_absent(self, domain_id, key, record):
        if record.get('domain_id') != domain_id or record.get('request', {}).get('domain_id') != domain_id:
            raise ValueError('domain_id mismatch')
        with self._lock:
            existing = self._records.get((domain_id, key))
            if existing is not None:
                if existing['transcript'] != record['transcript'] or existing['request'] != record['request']:
                    raise ValueError('idempotency key conflict')
                return deepcopy(existing)
            self._records[(domain_id, key)] = deepcopy(record)
            return deepcopy(record)


class SQLiteMinutesRepository:
    """Persist records on a caller-owned connection; never commit or close it.

    The caller installs the approved schema and owns transaction boundaries.
    """
    def __init__(self, connection):
        self.connection = connection

    def get(self, domain_id, key):
        import json
        row = self.connection.execute(
            'SELECT record_json FROM enterprise_minutes WHERE domain_id = ? AND retry_key = ?', (domain_id, key)
        ).fetchone()
        return None if row is None else json.loads(row[0])

    def put_if_absent(self, domain_id, key, record):
        import json
        if not self.connection.in_transaction:
            raise RuntimeError('caller must start a transaction')
        if record.get('domain_id') != domain_id or record.get('request', {}).get('domain_id') != domain_id:
            raise ValueError('domain_id mismatch')
        encoded = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        self.connection.execute(
            'INSERT INTO enterprise_minutes (domain_id, retry_key, record_json) VALUES (?, ?, ?) '
            'ON CONFLICT(domain_id, retry_key) DO NOTHING', (domain_id, key, encoded)
        )
        existing = self.get(domain_id, key)
        if existing['transcript'] != record['transcript'] or existing['request'] != record['request']:
            raise ValueError('idempotency key conflict')
        return existing
