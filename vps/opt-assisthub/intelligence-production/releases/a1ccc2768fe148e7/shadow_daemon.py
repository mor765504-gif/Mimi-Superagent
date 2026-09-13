"""Single-owner incremental dispatch; safe discovery runs independently of LLMs."""
from contextlib import contextmanager
from datetime import datetime, timezone
from copy import deepcopy
import argparse
import json
import os
import signal
import time

from compute_policy import BudgetExceeded, hard_limits
from prompt_bundle import get_prompts
from shadow_pipeline import prepare
from shadow_runner import ShadowRunner, exact_counter
from shadow_store import ShadowStore
from shadow_queue import ShadowQueue
from shared_ledger import SharedLedger
from source_batches import read_course_batches, stable_source_hash
from worker import connect


class QueueLedger:
    def __init__(self, queue, job, ledger):
        self.queue, self.job, self.ledger = queue, job, ledger

    def reserve(self, key, route, body, quote):
        if key != self.job['request_key'] or quote.request_hash != self.job['request_hash']:
            raise ValueError('queued_request_changed')
        @contextmanager
        def guarded():
            with self.ledger.connection_factory() as conn:
                self.queue.lock_claim(conn, self.job)
                yield conn
        return SharedLedger(guarded, self.ledger.limits).reserve(key, route, body, quote)

    def settle(self, *args, **kwargs):
        # Account for a sent request even if its job lease has subsequently expired.
        return self.ledger.settle(*args, **kwargs)


class QueueTransport:
    def __init__(self, queue, job, transport, verify_source):
        self.queue, self.job, self.transport = queue, job, transport
        self.verify_source = verify_source

    def generate(self, body):
        with self.queue.factory() as conn:
            self.queue.lock_claim(conn, self.job)
        self.verify_source(self.job)
        return self.transport.generate(body)


class SourceSnapshotChanged(Exception):
    # Program-owned proof that this attempt stopped before entering HTTP generate.
    meta = {'generation_terminal': True}


def verify_source_snapshot(connection_factory, job):
    if job['role'] == 'astra' and not job['periodic']:
        from strategy_sources import read_daily_strategy_batch
        with connection_factory() as conn:
            conn.commit()
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            live = read_daily_strategy_batch(conn, as_of=job['payload']['as_of'])
        if (live.get('deferred_reason')
                or stable_source_hash(live['payload']) != stable_source_hash(job['payload'])):
            raise SourceSnapshotChanged('authorized_strategy_snapshot_changed')
        return True
    if job['role'] != 'course':
        raise SourceSnapshotChanged('source_adapter_not_available')
    with connection_factory() as conn:
        batches = read_course_batches(conn, as_of=job['payload'].get('as_of') or datetime.now(timezone.utc).date().isoformat())
    live = next((batch for batch in batches if batch['scope_key'] == job['scope_key']), None)
    if (live is None or live.get('deferred_reason')
            or stable_source_hash(live['payload']) != stable_source_hash(job['payload'])):
        raise SourceSnapshotChanged('authorized_source_snapshot_changed')
    return True


def discover(queue, connection_factory=connect, as_of=None):
    with connection_factory() as conn:
        batches = read_course_batches(conn, as_of=as_of or datetime.now(timezone.utc).date().isoformat())
    counts = {'seen': len(batches), 'enqueued': 0, 'unchanged': 0, 'deferred': 0}
    for batch in batches:
        row = queue.enqueue(batch['scope_key'], batch['role'], batch['payload'],
                            periodic=batch['periodic'], deferred_reason=batch.get('deferred_reason'))
        counts['enqueued' if row else 'unchanged'] += 1
        counts['deferred'] += bool(batch.get('deferred_reason'))
    # This is reached only after a complete successful source read and enqueue.
    counts['invalidated'] = queue.invalidate_missing_scopes([b['scope_key'] for b in batches])
    return counts


def run_one(queue, ledger, transport, counter, store, verify_source=None):
    queue.recover_expired()
    job = queue.claim()
    if job is None:
        return {'status': 'idle'}
    verify_source = verify_source or (lambda selected: verify_source_snapshot(queue.factory, selected))
    try:
        # A prompt deployment cannot silently reinterpret an older queued request.
        prepared = prepare(job['role'], job['payload'],
                           *get_prompts(job['role'], periodic=job['periodic']), periodic=job['periodic'])
        if prepared['request_hash'] != job['request_hash']:
            queue.finish(job, {'status': 'failed'})
            return {'status': 'failed', 'error_code': 'queued_prompt_changed'}
        def guarded_count(body):
            with queue.factory() as conn:
                queue.lock_claim(conn, job)
            verify_source(job)
            return counter(body)
        runner = ShadowRunner(QueueLedger(queue, job, ledger), QueueTransport(queue, job, transport, verify_source),
                              store, guarded_count, get_prompts)
        outcome = runner.run(job['request_key'], job['role'], job['payload'], periodic=job['periodic'])
        queue.finish(job, outcome)
        return {key: outcome.get(key) for key in ('status', 'error_code', 'durable_result', 'reservation_id')}
    except SourceSnapshotChanged:
        queue.finish(job, {'status': 'failed'})
        return {'status': 'failed', 'error_code': 'authorized_source_snapshot_changed'}
    except BudgetExceeded as exc:
        try:
            queue.defer(job, str(exc), seconds=3600)
            return {'status': 'pending', 'error_code': str(exc)}
        except Exception:
            queue.finish(job, {'status': 'uncertain'})
            return {'status': 'uncertain', 'error_code': 'reservation_requires_inspection'}
    except Exception:
        # defer has its own atomic lease/ledger check. Never replay a sent request.
        try:
            queue.defer(job, 'dispatch_unavailable', seconds=300)
            return {'status': 'pending', 'error_code': 'dispatch_unavailable'}
        except Exception:
            queue.finish(job, {'status': 'uncertain'})
            return {'status': 'uncertain', 'error_code': 'dispatch_requires_inspection'}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('discover', 'status', 'recover', 'once', 'serve'))
    args = parser.parse_args(argv)
    queue = ShadowQueue(connect, max_inflight=int(os.environ.get('ASSISTHUB_SHADOW_CONCURRENCY', '2')))
    if args.command == 'status':
        with connect() as conn:
            rows = conn.execute('SELECT status,count(*) n FROM ai_shadow_queue GROUP BY status ORDER BY status').fetchall()
        print(json.dumps(rows)); return 0
    if args.command == 'discover':
        print(json.dumps(discover(queue))); return 0
    if args.command == 'recover':
        print(json.dumps(queue.recover_expired())); return 0
    if os.environ.get('INTELLIGENCE_SHADOW_ENABLED') != 'true':
        raise ValueError('shadow_runtime_not_enabled')
    if any(os.environ.get(k) is None for k in ('ASSISTHUB_BUDGET_MONTHLY_USD',
            'ASSISTHUB_BUDGET_DAILY_USD', 'ASSISTHUB_BUDGET_PER_RUN_USD')):
        raise ValueError('explicit_budget_limits_required')
    from response_transport import ResponsesTransport, safe_opener
    opener = safe_opener()
    base, key = os.environ.get('OPENAI_BASE_URL', 'https://api.openai.com'), os.environ.get('OPENAI_API_KEY', '')
    ledger, store = SharedLedger(connect, hard_limits()), ShadowStore(connect)
    transport, counter = ResponsesTransport(opener, base, key), exact_counter(opener, base, key)
    stopped = False
    def stop(*_):
        nonlocal stopped
        stopped = True
    signal.signal(signal.SIGTERM, stop); signal.signal(signal.SIGINT, stop)
    while not stopped:
        # Production can delegate discovery to its independent periodic timer.
        if args.command == 'serve' and os.environ.get('ASSISTHUB_SHADOW_DISCOVERY_EXTERNAL') != 'true':
            try: print(json.dumps({'discovery': discover(queue)}), flush=True)
            except Exception: print(json.dumps({'discovery_error': 'source_or_queue_unavailable'}), flush=True)
        result = run_one(queue, ledger, transport, counter, store)
        print(json.dumps(result), flush=True)
        if args.command == 'once': return 0
        for _ in range(30 if result['status'] == 'idle' else 1):
            if stopped: break
            time.sleep(1)


if __name__ == '__main__':
    try: raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({'status': 'failed', 'error_type': type(exc).__name__}))
        raise SystemExit(1)
