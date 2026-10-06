"""Sanitized provider usage -> existing Core ledger, with durable usage spool.

The generic ingest spool deliberately is not used: usage has a different contract.
A record is persisted before submit; replay after an ambiguous Core acknowledgement
is safe because Core deduplicates attempt_id. No prompt, response body or key stored.
"""
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
from uuid import uuid4

from assisthub_core.contracts import USAGE_FIELDS, validate_usage
from assisthub_core.usage import pricing


def new_attempt():
    return str(uuid4()), datetime.now(timezone.utc).isoformat()


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _text(value):
    return value if isinstance(value, str) and 0 < len(value) <= 256 else None


def map_usage(response, *, attempt_id, started_at, requested_model, outcome, http_status=None,
              gateway='openrouter'):
    if gateway not in ('openrouter', 'azure', 'codex', 'agy'):
        raise ValueError('unsupported usage gateway')
    response = response if isinstance(response, dict) else {}
    usage = response.get('usage')
    usage = usage if isinstance(usage, dict) else {}
    prompt_details = usage.get('prompt_tokens_details')
    completion_details = usage.get('completion_tokens_details')
    prompt_details = prompt_details if isinstance(prompt_details, dict) else {}
    completion_details = completion_details if isinstance(completion_details, dict) else {}
    cost = usage.get('cost') if gateway == 'openrouter' else None
    cost = cost if type(cost) in (int, float) and math.isfinite(cost) and cost >= 0 else None
    record = dict.fromkeys(USAGE_FIELDS)
    record.update(attempt_id=attempt_id, subsystem='intelligence',
                  provider='azure' if gateway == 'azure' else 'openai-codex' if gateway == 'codex'
                  else 'google-agy' if gateway == 'agy' else _text(response.get('provider')) or 'unknown',
                  requested_model=requested_model, response_model=_text(response.get('model')),
                  billing_mode='subscription' if gateway in ('codex', 'agy') else 'api', request_id=_text(response.get('id')), started_at=started_at,
                  input_tokens=_count(usage.get('prompt_tokens')),
                  cached_input_tokens=_count(prompt_details.get('cached_tokens')),
                  output_tokens=_count(usage.get('completion_tokens')),
                  cost_usd=cost, cost_status='known' if cost is not None else 'unknown',
                  pricing_version='openrouter:response.usage.cost:USD' if cost is not None else None,
                  raw_usage={'gateway': gateway, 'outcome': outcome, 'http_status': http_status,
                             'reasoning_tokens': _count(completion_details.get('reasoning_tokens'))})
    if gateway == 'azure':
        record = pricing.price(record)
    validate_usage(record)
    return record


def _sync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class UsageSink:
    """Single-host locked, bounded, 0700/0600 write-ahead queue.

    submit is CoreClient.record_usage (False means already accepted). Exceptions
    retain the record. Queue exhaustion/disk failure propagates: never silently lose
    accounting. Use a dedicated private directory, not a shared ingest spool.
    """
    def __init__(self, submit, spool_dir, *, max_files=1000, max_bytes=4 * 1024 * 1024):
        if max_files < 1 or max_bytes < 1:
            raise ValueError('invalid spool limits')
        self.submit = submit
        self.directory = Path(spool_dir)
        self.directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        if self.directory.is_symlink() or self.directory.stat().st_mode & 0o077:
            raise ValueError('usage spool must be private (0700)')
        self.max_files, self.max_bytes = max_files, max_bytes

    def record(self, record):
        validate_usage(record)
        data = json.dumps(record, allow_nan=False, sort_keys=True).encode()
        name = hashlib.sha256(record['attempt_id'].encode()).hexdigest() + '.json'
        with self._lock():
            path = self.directory / name
            if path.exists():
                if path.read_bytes() != data:
                    raise ValueError('conflicting attempt record')
            else:
                files = list(self.directory.glob('*.json'))
                if len(files) >= self.max_files or sum(p.stat().st_size for p in files) + len(data) > self.max_bytes:
                    raise OSError('usage spool capacity exhausted')
                fd, temp = tempfile.mkstemp(dir=self.directory, suffix='.tmp')
                try:
                    with os.fdopen(fd, 'wb') as out:
                        out.write(data)
                        out.flush()
                        os.fsync(out.fileno())
                    os.replace(temp, path)
                    _sync_dir(self.directory)
                finally:
                    if os.path.exists(temp):
                        os.unlink(temp)
            self._submit(path, record)
        return record['attempt_id']

    def _lock(self):
        from contextlib import contextmanager
        @contextmanager
        def locked():
            fd = os.open(self.directory / '.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, 'a') as stream:
                fcntl.flock(stream, fcntl.LOCK_EX)
                yield
        return locked()

    def _submit(self, path, record):
        try:
            accepted = self.submit(record)
            if type(accepted) is not bool:
                return False
        except Exception:
            return False
        path.unlink()
        _sync_dir(self.directory)
        return True

    def replay(self):
        count = 0
        with self._lock():
            for path in sorted(self.directory.glob('*.json')):
                record = json.loads(path.read_text())
                validate_usage(record)
                if not self._submit(path, record):
                    break
                count += 1
        return count
