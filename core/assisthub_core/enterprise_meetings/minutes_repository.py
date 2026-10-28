"""In-memory fixture port only; no independent database or durable guarantees."""
from copy import deepcopy
from threading import Lock

class FakeMinutesRepository:
    def __init__(self):
        self._records = {}
        self._lock = Lock()

    def get(self, key):
        with self._lock:
            return deepcopy(self._records.get(key))

    def put_if_absent(self, key, record):
        with self._lock:
            existing = self._records.get(key)
            if existing is not None:
                if existing['transcript'] != record['transcript'] or existing['request'] != record['request']:
                    raise ValueError('idempotency key conflict')
                return deepcopy(existing)
            self._records[key] = deepcopy(record)
            return deepcopy(record)


class SQLiteMinutesRepository:
    """Persist records on a caller-owned connection; never commit or close it.

    The caller installs the approved schema and owns transaction boundaries.
    """
    def __init__(self, connection):
        self.connection = connection

    def get(self, key):
        import json
        row = self.connection.execute(
            'SELECT record_json FROM enterprise_minutes WHERE retry_key = ?', (key,)
        ).fetchone()
        return None if row is None else json.loads(row[0])

    def put_if_absent(self, key, record):
        import json
        encoded = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        self.connection.execute(
            'INSERT INTO enterprise_minutes (retry_key, record_json) VALUES (?, ?) '
            'ON CONFLICT(retry_key) DO NOTHING', (key, encoded)
        )
        existing = self.get(key)
        if existing['transcript'] != record['transcript'] or existing['request'] != record['request']:
            raise ValueError('idempotency key conflict')
        return existing
