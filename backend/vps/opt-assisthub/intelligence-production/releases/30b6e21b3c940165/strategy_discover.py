"""Daily highest-level discovery, with an atomic per-local-day queue gate."""
from datetime import datetime
from zoneinfo import ZoneInfo
import json
from shadow_queue import ShadowQueue
from strategy_sources import read_daily_strategy_batch
from worker import connect


def discover_strategy(queue, connection_factory=connect, *, now=None, timezone='Asia/Kuala_Lumpur'):
    clock = now or datetime.now(ZoneInfo(timezone))
    with connection_factory() as conn:
        # connect() has already checked the role in a read transaction.
        conn.commit()
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        batch = read_daily_strategy_batch(conn, as_of=clock.isoformat())
    if batch.get('deferred_reason') == 'original_project_evidence_required':
        return {'status': 'deferred', 'reason': batch['deferred_reason'], 'enqueued': 0}
    row = queue.enqueue(batch['scope_key'], batch['role'], batch['payload'], periodic=False,
        deferred_reason=batch.get('deferred_reason'), daily_timezone=timezone)
    return {'status': 'queued' if row else 'unchanged_or_daily_limit', 'enqueued': int(row is not None),
            'projects': len(batch['payload']['projects']),
            'reviews': len(batch['payload']['course_reviews']),
            'excluded_reviews': batch['excluded_review_count'],
            'deferred_reason': batch.get('deferred_reason')}


if __name__ == '__main__':
    try:
        print(json.dumps(discover_strategy(ShadowQueue(connect))))
    except Exception as exc:
        print(json.dumps({'status': 'failed', 'error_type': type(exc).__name__}))
        raise SystemExit(1)
