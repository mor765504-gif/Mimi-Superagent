"""Host-side attendance extraction run (oneshot, systemd timer).

1. linked documents -> DOCX -> Week heading <-> image assets
2. pending assets -> text parser / vision gate / vision -> validation -> attendance_codes
3. retry assets whose batch misses the student's expected row
4. notification outbox (current week only, deduplicated)
"""
from __future__ import annotations

import contextvars
import hashlib
import importlib
import json
import logging
import os
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import List, Optional

from .docx_map import DocxError, map_docx
from .documents import DocumentUnreadable, canonical_document_url, fetch_docx, google_file_id
from .query import get_my_attendance_codes, today_local
from .text_parser import parse_post_text
from .validate import TeachingWeek, Validation, decide_code_write, merge_consensus, validate_extraction, week_of_date
from .vision import VisionFailure

MAX_VISION_ATTEMPTS = 3  # lifetime per asset version (initial + retries across runs)

log = logging.getLogger(__name__)

# Column order of the attendance_codes INSERT in write_candidates().
_CODE_COLUMNS = ('teaching_period', 'course_code', 'week', 'activity_type', 'tutorial_group', 'tutorial_group_raw',
                 'class_date', 'class_time', 'attendance_code', 'confidence', 'status', 'source_kind', 'source_post_url',
                 'source_asset_url', 'source_asset_id', 'source_asset_sha256', 'source_modified_at')


# Rows written inside a not-yet-committed transaction wait here and are spooled
# only after the commit, so a rolled-back write never reaches the Core.
_PENDING_SPOOL = contextvars.ContextVar('attendance_pending_spool', default=None)


def _spool_code(params) -> None:
    """Optional Lean Core spool copy of one attendance_codes write.

    Off unless ASSISTHUB_SPOOL_DIR is set (writer imported lazily). Postgres
    stays the primary write; any spool error is logged and swallowed.
    """
    if not os.environ.get('ASSISTHUB_SPOOL_DIR'):
        return
    row = {k: (v.isoformat() if isinstance(v, (date, datetime)) else float(v) if isinstance(v, Decimal) else v)
           for k, v in zip(_CODE_COLUMNS, params)}
    pending = _PENDING_SPOOL.get()
    if pending is not None:
        pending.append(row)
    else:
        _append_spool(row)


def _append_spool(row) -> None:
    try:
        lean_spool = importlib.import_module('.lean_spool', __package__)
        envelope = lean_spool.map_attendance_code(row, datetime.now(timezone.utc).isoformat())
        lean_spool.append_envelope(os.environ['ASSISTHUB_SPOOL_DIR'], 'attendance', envelope)
    except Exception as exc:  # noqa: BLE001 - the spool must never break extraction
        log.warning('attendance_spool_append_failed %s: %s', type(exc).__name__, exc)


@contextmanager
def _spooling_transaction(conn):
    """conn.transaction() whose attendance_codes spool copies are written only after COMMIT."""
    pending = []
    token = _PENDING_SPOOL.set(pending)
    try:
        with conn.transaction():
            yield
    finally:
        _PENDING_SPOOL.reset(token)
    for row in pending:
        _append_spool(row)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_calendar(conn, period) -> List[TeachingWeek]:
    return [TeachingWeek(r['week'], r['starts_on'], r['ends_on'], r['source'])
            for r in conn.execute('SELECT * FROM teaching_weeks WHERE teaching_period=%s ORDER BY week', (period,)).fetchall()]


def period_year(period: str) -> int:
    return int(period.split()[-1])


# The same support contract as query.py and migration 015. Historical facts
# remain stored, while coverage decisions require current extracted evidence.
_CODE_SUPPORT_JOINS = """JOIN attendance_assets a ON a.id=c.source_asset_id
    LEFT JOIN attendance_assets parent ON parent.id=a.parent_asset_id"""
_CODE_SUPPORT_LIVE = """a.fetch_status='fetched' AND a.extraction_status='extracted'
    AND a.sha256=c.source_asset_sha256
    AND (a.parent_asset_id IS NULL OR parent.extraction_status='container')"""


def _source_is_current(conn, asset, lock_post=False):
    """Fence final publication against replacement after parsing/model work.

    Lock the selected asset before publishing. Capture's competing update waits
    for this transaction, or completes first and is observed here. Document
    expansion also locks its post before touching parent/child rows.
    """
    if lock_post and asset.get('post_id') is not None:
        conn.execute('SELECT id FROM attendance_posts WHERE id=%s FOR UPDATE', (asset['post_id'],))
    row = conn.execute("""SELECT a.sha256, a.fetch_status, a.extraction_status,
                                 a.parent_asset_id, parent.extraction_status AS parent_status
                          FROM attendance_assets a LEFT JOIN attendance_assets parent ON parent.id=a.parent_asset_id
                          WHERE a.id=%s FOR UPDATE OF a""", (asset['id'],)).fetchone()
    return bool(row and row['sha256'] == asset['sha256'] and row['fetch_status'] == 'fetched'
                and row['extraction_status'] != 'superseded'
                and (row['parent_asset_id'] is None or row['parent_status'] == 'container'))


# ---------------------------------------------------------------- documents
def process_linked_documents(conn, period: str, fetcher=fetch_docx, recheck_minutes: int = None) -> dict:
    if recheck_minutes is None:
        recheck_minutes = int(os.environ.get('ATTENDANCE_DOC_RECHECK_MINUTES', '30'))
    stats = {'documents': 0, 'unreadable': 0, 'new_images': 0}
    docs = conn.execute(
        '''SELECT DISTINCT ON (source_url) id, post_id, course_code, source_url FROM attendance_assets
           WHERE teaching_period=%s AND source_kind='linked_document' AND extraction_status<>'superseded' ORDER BY source_url, id DESC''', (period,)).fetchall()
    seen_files = set()
    for doc in docs:
        file_key = google_file_id(doc['source_url']) or doc['source_url']
        if file_key in seen_files:
            continue  # several posts link the same document
        seen_files.add(file_key)
        doc = dict(doc, source_url=canonical_document_url(doc['source_url']))
        stats['documents'] += 1
        recent = conn.execute(
            '''SELECT 1 FROM attendance_document_checks WHERE document_url=%s  -- fetched or unreadable: same cadence
               AND checked_at > now() - make_interval(mins => %s) LIMIT 1''', (doc['source_url'], recheck_minutes)).fetchone()
        if recent:
            stats['skipped_recent'] = stats.get('skipped_recent', 0) + 1
            continue
        try:
            data = fetcher(doc['source_url'])
            mapped = map_docx(data)
        except (DocumentUnreadable, DocxError) as exc:
            stats['unreadable'] += 1
            with conn.transaction():
                if not _source_is_current(conn, dict(doc, sha256=''), lock_post=True):
                    continue
                conn.execute("UPDATE attendance_assets SET extraction_status='resource_unreadable' WHERE id=%s AND extraction_status<>'superseded'", (doc['id'],))
                conn.execute('''INSERT INTO attendance_document_checks(teaching_period,course_code,document_url,status,error)
                                VALUES(%s,%s,%s,'unreadable',%s)''', (period, doc['course_code'], doc['source_url'], str(exc)[:300]))
            continue
        sha = _sha(data)
        with conn.transaction():
            if not _source_is_current(conn, dict(doc, sha256=''), lock_post=True):
                continue
            conn.execute('''INSERT INTO attendance_document_checks(teaching_period,course_code,document_url,status,sha256,weeks_found)
                            VALUES(%s,%s,%s,'fetched',%s,%s)''',
                         (period, doc['course_code'], doc['source_url'], sha, sorted(set(mapped.headings))))
            conn.execute("UPDATE attendance_assets SET extraction_status='container', last_seen_at=now() WHERE id=%s", (doc['id'],))
            for img in mapped.images:
                if img.week is None:
                    continue  # images before any Week heading (logos etc.)
                # Locator is document structure (week + ordinal under heading),
                # never the media filename.
                locator = f'week:{img.week}:n:{img.ordinal_in_week}'
                row = conn.execute(
                    '''INSERT INTO attendance_assets(post_id,parent_asset_id,teaching_period,course_code,source_kind,source_url,locator,
                         week_hint,week_hint_source,heading_text,doc_position,mime,bytes,sha256,byte_length,fetch_status)
                       VALUES(%s,%s,%s,%s,'docx_image',%s,%s,%s,'docx_heading',%s,%s,%s,%s,%s,%s,'fetched')
                       ON CONFLICT(source_url,locator,sha256) DO UPDATE SET last_seen_at=now(), doc_position=EXCLUDED.doc_position,
                         parent_asset_id=EXCLUDED.parent_asset_id,heading_text=EXCLUDED.heading_text,
                         week_hint=EXCLUDED.week_hint,week_hint_source=EXCLUDED.week_hint_source,
                         extraction_status=CASE WHEN attendance_assets.extraction_status='superseded'
                           OR attendance_assets.heading_text IS DISTINCT FROM EXCLUDED.heading_text
                           OR attendance_assets.week_hint IS DISTINCT FROM EXCLUDED.week_hint
                           THEN 'pending' ELSE attendance_assets.extraction_status END
                       RETURNING id,(xmax=0) AS inserted''',
                    (doc['post_id'], doc['id'], period, doc['course_code'], doc['source_url'], locator, img.week,
                     img.heading, img.position, img.mime, img.bytes, _sha(img.bytes), len(img.bytes))).fetchone()
                if row['inserted']:
                    stats['new_images'] += 1
                conn.execute('''UPDATE attendance_assets SET extraction_status='superseded'
                                    WHERE source_url=%s AND locator=%s AND id<>%s AND extraction_status<>'superseded' ''',
                                 (doc['source_url'], locator, row['id']))
            locators = [f'week:{img.week}:n:{img.ordinal_in_week}' for img in mapped.images if img.week is not None]
            conn.execute("""UPDATE attendance_assets SET extraction_status='superseded'
                            WHERE parent_asset_id=%s AND locator<>ALL(%s::text[])
                              AND extraction_status<>'superseded'""", (doc['id'], locators))
    return stats


# ------------------------------------------------------------------ assets
def _record_run(conn, asset_id, attempt, outcome, meta=None, raw=None, notes=None):
    conn.execute('''INSERT INTO attendance_extraction_runs(asset_id,attempt,model,response_id,outcome,usage,raw_output,notes)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s)''',
                 (asset_id, attempt, (meta or {}).get('model'), (meta or {}).get('response_id'), outcome,
                  json.dumps((meta or {}).get('usage')), json.dumps(raw) if raw is not None else None, json.dumps(notes or [])))


def _asset_context(asset) -> dict:
    return {'course_code': asset['course_code'], 'week_from_post_or_heading': asset['week_hint'],
            'document_heading': asset.get('heading_text'), 'post_title': asset.get('post_title')}


def write_candidates(conn, asset, validation: Validation, payload) -> dict:
    counts = {'verified': 0, 'ambiguous': 0, 'kept': 0, 'changed': 0}
    for cand in validation.candidates:
        existing = conn.execute(
            f'''SELECT c.*, ({_CODE_SUPPORT_LIVE}) IS TRUE AS source_live FROM attendance_codes c {_CODE_SUPPORT_JOINS}
               WHERE c.teaching_period=%s AND c.course_code=%s AND c.week=%s AND c.activity_type=%s AND c.tutorial_group=%s FOR UPDATE OF c''',
            (asset['teaching_period'], cand.course_code, cand.week, cand.activity_type, cand.tutorial_group)).fetchone()
        live = bool(existing) and existing['source_asset_id'] != asset['id'] and existing.get('source_live', False)
        action, previous = decide_code_write(existing, cand, existing_asset_live=live)
        if action == 'keep':
            counts['kept'] += 1
            continue
        if action == 'touch' and existing['source_asset_sha256'] == asset['sha256'] and existing['source_asset_id'] == asset['id']:
            continue  # same announcement seen again: no duplicate, no churn (test I)
        params = (asset['teaching_period'], cand.course_code, cand.week, cand.activity_type, cand.tutorial_group, cand.tutorial_group_raw,
                  cand.class_date, cand.class_time, cand.attendance_code, round(cand.confidence, 3), cand.status, asset['source_kind'],
                  asset.get('post_url'), asset['source_url'], asset['id'], asset['sha256'], asset.get('source_modified_at'),
                  json.dumps({'row': cand.raw, 'payload_notes': payload.get('notes') if isinstance(payload, dict) else None}),
                  json.dumps(validation.notes + cand.notes), previous)
        conn.execute(
            '''INSERT INTO attendance_codes(teaching_period,course_code,week,activity_type,tutorial_group,tutorial_group_raw,class_date,class_time,
                 attendance_code,confidence,status,source_kind,source_post_url,source_asset_url,source_asset_id,source_asset_sha256,
                 source_modified_at,raw_extraction_json,validation_notes,previous_code)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT(teaching_period,course_code,week,activity_type,tutorial_group) DO UPDATE SET
                 tutorial_group_raw=EXCLUDED.tutorial_group_raw,class_date=EXCLUDED.class_date,class_time=EXCLUDED.class_time,
                 attendance_code=EXCLUDED.attendance_code,confidence=EXCLUDED.confidence,status=EXCLUDED.status,source_kind=EXCLUDED.source_kind,
                 source_post_url=EXCLUDED.source_post_url,source_asset_url=EXCLUDED.source_asset_url,source_asset_id=EXCLUDED.source_asset_id,
                 source_asset_sha256=EXCLUDED.source_asset_sha256,source_modified_at=EXCLUDED.source_modified_at,extracted_at=now(),
                 raw_extraction_json=EXCLUDED.raw_extraction_json,validation_notes=EXCLUDED.validation_notes,previous_code=EXCLUDED.previous_code,
                 updated_at=now()''', params)
        _spool_code(params)
        counts[cand.status] += 1
        if previous and existing and previous == existing['attendance_code'] and previous != cand.attendance_code:
            counts['changed'] += 1
    return counts


def _reuse_context(asset, kwargs):
    # Stable inputs to interpretation and validation, independent of attempts
    # and current fact rows (which another version may have overwritten).
    return dict(asset={key: asset.get(key) for key in (
        'id', 'sha256', 'teaching_period', 'course_code', 'source_kind', 'mime',
        'week_hint', 'week_hint_source', 'heading_text', 'post_title', 'locator', 'doc_position')},
        calendar=[dict(week=w.week, starts_on=w.starts_on.isoformat(), ends_on=w.ends_on.isoformat(), source=w.source)
                  for w in kwargs['calendar']], period_year=kwargs['period_year'])


def _reuse_extraction(conn, asset, kwargs):
    if not isinstance(asset.get('bytes'), (bytes, bytearray, memoryview)) or _sha(bytes(asset['bytes'])) != asset['sha256']:
        return None
    # Existing provider response cap is 2 MB/read, with at most three consensus
    # reads. Examine at most the lifetime consensus budget of successful proofs.
    rows = conn.execute("""SELECT id, raw_output FROM attendance_extraction_runs
                           WHERE asset_id=%s AND outcome='validated_extraction'
                             AND octet_length(raw_output::text)<=6001000
                           ORDER BY id DESC LIMIT 9""", (asset['id'],)).fetchall()
    for row in rows:
        try:
            proof = row['raw_output']
            if isinstance(proof, str):
                proof = json.loads(proof)
            if not isinstance(proof, dict) or proof.get('context') != _reuse_context(asset, kwargs):
                continue
            reads = proof['reads']
            if not isinstance(reads, list) or not 1 <= len(reads) <= MAX_CONSENSUS_READS_PER_RUN:
                continue
            validations = [validate_extraction(payload, **kwargs) for payload in reads]
            if proof.get('consensus') is True:
                validation, needs_more = merge_consensus(validations)
                if needs_more:
                    continue
                payload = {'reads': reads, 'notes': 'consensus'}
            elif proof.get('consensus') is False and len(reads) == 1:
                validation, payload = validations[0], reads[0]
            else:
                continue
            if validation.structural_error or validation.needs_retry or any(c.status != 'verified' for c in validation.candidates):
                continue
            return payload, validation, row['id']
        except (ValueError, TypeError, KeyError, OverflowError):
            continue
    return None


def extract_asset(conn, asset, vision, calendar, period, force_retry=False) -> str:
    """Process one asset; returns the new extraction_status."""
    year = period_year(period)
    kwargs = dict(course_code=asset['course_code'], week_hint=asset['week_hint'], week_hint_source=asset.get('week_hint_source'),
                  period_year=year, calendar=calendar)
    reused = None
    if asset['source_kind'] != 'moodle_text' and asset['attempts'] and not force_retry:
        reused = _reuse_extraction(conn, asset, kwargs)
    if reused:
        payload, validation, reused_run = reused
        attempt = asset['attempts']
    elif asset['source_kind'] == 'moodle_text':
        body = json.loads(bytes(asset['bytes']).decode())
        payload = parse_post_text(body.get('text', ''), body.get('tables', []))
        validation = validate_extraction(payload, **kwargs)
        attempt = asset['attempts'] + 1
        _record_run(conn, asset['id'], attempt, 'text_parser', {'model': None}, payload, validation.notes)
    elif getattr(vision, 'readers', None):
        payload, validation, attempt = _consensus_read(conn, asset, vision, kwargs)
        if validation is None:
            return 'pending' if payload == 'retry_later' else 'failed'
    else:
        if vision is None:
            return 'pending'
        payload, validation = None, None
        attempt = asset['attempts']
        tries_left = 2 if not force_retry else 1
        while tries_left and attempt < MAX_VISION_ATTEMPTS:
            attempt += 1
            tries_left -= 1
            try:
                payload, meta = vision.extract(bytes(asset['bytes']), asset['mime'], _asset_context(asset))
            except VisionFailure as exc:
                if str(exc) == 'model_quota_exhausted':
                    # Billing problem, not an extraction attempt: stay pending, burn no retries.
                    conn.execute('UPDATE attendance_assets SET extraction_error=%s WHERE id=%s', ('model_quota_exhausted', asset['id']))
                    raise
                _record_run(conn, asset['id'], attempt, f'vision_failure:{exc}')
                conn.execute('UPDATE attendance_assets SET attempts=%s, extraction_error=%s WHERE id=%s', (attempt, str(exc)[:300], asset['id']))
                if exc.retryable and attempt < MAX_VISION_ATTEMPTS:
                    return 'pending'
                conn.execute("UPDATE attendance_assets SET extraction_status='failed' WHERE id=%s", (asset['id'],))
                return 'failed'
            validation = validate_extraction(payload, **kwargs)
            _record_run(conn, asset['id'], attempt, 'structural_error' if validation.structural_error else 'ok', meta, payload,
                        validation.notes + ([validation.structural_error] if validation.structural_error else []))
            # Retry (same model) only for '?' or structurally invalid output.
            if not validation.needs_retry:
                break
        conn.execute('UPDATE attendance_assets SET attempts=%s WHERE id=%s', (attempt, asset['id']))
        if validation is None:
            conn.execute("UPDATE attendance_assets SET extraction_status='failed', extraction_error='attempts_exhausted' WHERE id=%s", (asset['id'],))
            return 'failed'

    if not _source_is_current(conn, asset):
        _record_run(conn, asset['id'], attempt, 'source_superseded')
        return 'superseded'
    if reused:
        current = conn.execute(ASSET_SELECT + ' WHERE a.id=%s', (asset['id'],)).fetchone()
        if not current or _reuse_context(current, kwargs) != _reuse_context(asset, kwargs):
            _record_run(conn, asset['id'], attempt, 'source_context_changed')
            return 'pending'
    if validation.structural_error:
        status, error = 'extraction_ambiguous', validation.structural_error
    elif not validation.candidates:
        status, error = 'not_attendance', None
    else:
        write_candidates(conn, asset, validation, payload)
        status = 'extraction_ambiguous' if any(c.status != 'verified' for c in validation.candidates) else 'extracted'
        error = None if status == 'extracted' else ';'.join(sorted({n for c in validation.candidates for n in c.notes}))[:300]
    if reused:
        _record_run(conn, asset['id'], attempt, 'revalidated_extraction',
                    raw={'source_run_id': reused_run}, notes=['no_provider_call'])
    elif asset['source_kind'] != 'moodle_text' and status in ('extracted', 'not_attendance'):
        _record_run(conn, asset['id'], attempt, 'validated_extraction', raw={
            'context': _reuse_context(asset, kwargs),
            'reads': payload['reads'] if getattr(vision, 'readers', None) else [payload],
            'consensus': bool(getattr(vision, 'readers', None))})
    conn.execute('UPDATE attendance_assets SET extraction_status=%s, extraction_error=%s, extracted_at=now() WHERE id=%s',
                 (status, error, asset['id']))
    return status


MAX_CONSENSUS_READS_PER_RUN = 3
MAX_CONSENSUS_ATTEMPTS = 9  # lifetime reads per asset version


def _consensus_read(conn, asset, vision, kwargs):
    """Run independent reads until two agree (max 3 per run). Returns (payload, Validation|None, attempts)."""
    attempt = asset['attempts']
    reads, payloads = [], []
    queue = list(vision.readers)
    while queue and attempt < MAX_CONSENSUS_ATTEMPTS:
        reader = queue.pop(0)
        attempt += 1
        try:
            payload, meta = reader.extract(bytes(asset['bytes']), asset['mime'], _asset_context(asset))
        except VisionFailure as exc:
            if str(exc) == 'model_quota_exhausted':
                raise
            _record_run(conn, asset['id'], attempt, f'vision_failure:{exc}', {'model': getattr(reader, 'model', None)})
            conn.execute('UPDATE attendance_assets SET attempts=%s, extraction_error=%s WHERE id=%s', (attempt, str(exc)[:300], asset['id']))
            if exc.retryable and attempt < MAX_CONSENSUS_ATTEMPTS:
                return 'retry_later', None, attempt
            conn.execute("UPDATE attendance_assets SET extraction_status='failed' WHERE id=%s", (asset['id'],))
            return 'failed', None, attempt
        meta = dict(meta, reasoning=getattr(reader, 'effort', None))
        v = validate_extraction(payload, **kwargs)
        _record_run(conn, asset['id'], attempt, 'structural_error' if v.structural_error else 'ok', meta, payload,
                    v.notes + ([v.structural_error] if v.structural_error else []))
        reads.append(v)
        payloads.append(payload)
        if not queue:
            merged, needs_more = merge_consensus(reads)
            if needs_more and len(reads) < MAX_CONSENSUS_READS_PER_RUN:
                queue.append(vision.tiebreaker)
    conn.execute('UPDATE attendance_assets SET attempts=%s WHERE id=%s', (attempt, asset['id']))
    if not reads:
        conn.execute("UPDATE attendance_assets SET extraction_status='failed', extraction_error='attempts_exhausted' WHERE id=%s", (asset['id'],))
        return 'failed', None, attempt
    merged, _ = merge_consensus(reads)
    return {'reads': payloads, 'notes': 'consensus'}, merged, attempt


# ------------------------------------------------------------ vision gate
# An image reaches the vision model only when no program rule settles it.
# Everything before this (post filter, text/table parser, docx mapping) is
# deterministic and costs no tokens. A skipped image is marked superseded with
# extraction_error 'skipped:<rule>' and an audit row in attendance_extraction_runs.
#   same_image_already_read  same course, week and bytes already read to a final result
#   past_week                week_hint is before the current teaching week
#   post_text_has_my_code    this post's own text already gave each of my classes a verified code
def vision_skip_reason(asset, *, current_week: Optional[int], same_image_read: bool, post_text_has_my_code: bool) -> Optional[str]:
    """Pure decision: the rule that makes a model read unnecessary, else None."""
    if asset['source_kind'] == 'moodle_text':
        return None  # parser path, never a model call
    if same_image_read:
        return 'same_image_already_read'
    if current_week is not None and asset['week_hint'] is not None and asset['week_hint'] < current_week:
        return 'past_week'
    if post_text_has_my_code:
        return 'post_text_has_my_code'
    return None


def _skip_facts(conn, asset, period) -> dict:
    same = conn.execute(
        '''SELECT 1 FROM attendance_assets a LEFT JOIN attendance_assets parent ON parent.id=a.parent_asset_id
           WHERE a.teaching_period=%s AND a.course_code=%s AND a.sha256=%s AND a.sha256<>'' AND a.id<>%s
             AND a.week_hint IS NOT DISTINCT FROM %s AND a.fetch_status='fetched'
             AND a.extraction_status IN ('extracted','not_attendance')
             AND (a.parent_asset_id IS NULL OR parent.extraction_status='container') LIMIT 1''',
        (period, asset['course_code'], asset['sha256'], asset['id'], asset['week_hint'])).fetchone()
    covered = False
    if asset.get('post_url') and asset['week_hint'] is not None:
        mine = conn.execute('SELECT activity_type, tutorial_group FROM student_class_map WHERE teaching_period=%s AND course_code=%s',
                            (period, asset['course_code'])).fetchall()
        from_text = {(r['activity_type'], r['tutorial_group']) for r in conn.execute(
            f'''SELECT c.activity_type, c.tutorial_group FROM attendance_codes c {_CODE_SUPPORT_JOINS}
                 WHERE c.teaching_period=%s AND c.course_code=%s AND c.week=%s
                 AND c.status='verified' AND c.source_kind='moodle_text' AND c.source_post_url=%s
                 AND {_CODE_SUPPORT_LIVE}''',
            (period, asset['course_code'], asset['week_hint'], asset['post_url'])).fetchall()}
        covered = bool(mine) and all((m['activity_type'], m['tutorial_group']) in from_text for m in mine)
    return {'same_image_read': bool(same), 'post_text_has_my_code': covered}


ASSET_SELECT = '''SELECT a.*, p.post_url, p.title AS post_title FROM attendance_assets a LEFT JOIN attendance_posts p ON p.id=a.post_id'''


def requeue_no_longer_past_week(conn, period, current_week: Optional[int]) -> int:
    """past_week is only as right as the calendar. When teaching_weeks moves back
    (014: the seed ran a week ahead over the mid-semester break), images it
    skipped become current again and go back to the vision queue, unless a
    newer content version replaced them. Replacement preserves the old skip
    error; use the collector's post/locator or DOCX's URL/locator identity and
    insertion order, regardless of the replacement's extraction status. A
    removed resource must also have been observed in the latest post/container
    snapshot before calendar recovery can queue it again."""
    if current_week is None:
        return 0
    with conn.transaction():
        rows = conn.execute(
            '''UPDATE attendance_assets AS a SET extraction_status='pending', extraction_error=NULL
                WHERE a.teaching_period=%s AND a.extraction_status='superseded' AND a.extraction_error='skipped:past_week'
                  AND a.week_hint >= %s
                  AND ((a.source_kind='docx_image' AND EXISTS (
                         SELECT 1 FROM attendance_assets parent WHERE parent.id=a.parent_asset_id
                           AND parent.extraction_status='container' AND a.last_seen_at>=parent.last_seen_at))
                    OR (a.source_kind<>'docx_image' AND EXISTS (
                         SELECT 1 FROM attendance_posts p WHERE p.id=a.post_id AND a.last_seen_at>=p.captured_at)))
                  AND NOT EXISTS (
                    SELECT 1 FROM attendance_assets newer
                    WHERE newer.id > a.id AND newer.sha256<>'' AND newer.locator=a.locator
                      AND ((a.source_kind='docx_image' AND newer.source_url=a.source_url)
                        OR (a.source_kind<>'docx_image' AND newer.post_id=a.post_id)))
                RETURNING id, attempts''', (period, current_week)).fetchall()
        for row in rows:
            _record_run(conn, row['id'], row['attempts'], 'requeued:no_longer_past_week')
    return len(rows)


def process_pending_assets(conn, vision, period, limit=25, now: Optional[datetime] = None) -> dict:
    calendar = load_calendar(conn, period)
    current = week_of_date(today_local(now), calendar)
    current_week = current.week if current else None
    stats = {}
    requeued = requeue_no_longer_past_week(conn, period, current_week)
    if requeued:
        stats['requeued:no_longer_past_week'] = requeued
    rows = conn.execute(ASSET_SELECT + ''' WHERE a.teaching_period=%s AND a.extraction_status='pending' AND a.fetch_status='fetched'
                          AND a.source_kind IN ('moodle_text','moodle_image','docx_image')
                        ORDER BY a.week_hint DESC NULLS FIRST, a.id LIMIT %s''', (period, limit)).fetchall()
    for asset in rows:
        reason = None if asset['source_kind'] == 'moodle_text' else \
            vision_skip_reason(asset, current_week=current_week, **_skip_facts(conn, asset, period))
        if reason:
            with conn.transaction():
                _record_run(conn, asset['id'], asset['attempts'], f'skipped:{reason}')
                conn.execute("UPDATE attendance_assets SET extraction_status='superseded', extraction_error=%s WHERE id=%s",
                             (f'skipped:{reason}', asset['id']))
            stats[f'skipped:{reason}'] = stats.get(f'skipped:{reason}', 0) + 1
            continue
        try:
            with _spooling_transaction(conn):
                status = extract_asset(conn, asset, vision, calendar, period)
        except VisionFailure as exc:
            conn.execute('UPDATE attendance_assets SET extraction_error=%s WHERE id=%s', (str(exc), asset['id']))
            stats['blocked'] = str(exc)
            break
        stats[status] = stats.get(status, 0) + 1
    return stats


def retry_missing_expected_rows(conn, vision, period) -> dict:
    """Retry image assets once when the week's codes miss the student's group."""
    if vision is None:
        return {}
    calendar = load_calendar(conn, period)
    missing = conn.execute(
        f'''SELECT DISTINCT m.course_code, published.week FROM student_class_map m
           JOIN attendance_codes published ON published.teaching_period=m.teaching_period AND published.course_code=m.course_code
           WHERE m.teaching_period=%s AND NOT EXISTS (
             SELECT 1 FROM attendance_codes c {_CODE_SUPPORT_JOINS}
               WHERE c.teaching_period=m.teaching_period AND c.course_code=m.course_code
               AND c.week=published.week AND c.activity_type=m.activity_type AND c.tutorial_group=m.tutorial_group
               AND c.status='verified' AND {_CODE_SUPPORT_LIVE})''', (period,)).fetchall()
    stats = {'retried': 0}
    for item in missing:
        assets = conn.execute(ASSET_SELECT + ''' WHERE a.teaching_period=%s AND a.course_code=%s AND a.week_hint=%s
                                AND a.source_kind IN ('moodle_image','docx_image') AND a.extraction_status IN ('extracted','not_attendance')
                                AND a.attempts < 2 AND (a.parent_asset_id IS NULL OR EXISTS (
                                  SELECT 1 FROM attendance_assets parent WHERE parent.id=a.parent_asset_id AND parent.extraction_status='container'))''', (period, item['course_code'], item['week'])).fetchall()
        for asset in assets:
            with _spooling_transaction(conn):
                extract_asset(conn, asset, vision, calendar, period, force_retry=True)
            stats['retried'] += 1
    return stats


# ----------------------------------------------------------- notifications
def emit_notifications(conn, period, now: Optional[datetime] = None) -> List[dict]:
    # Lock posts then assets in ID order before reading current answers into
    # the durable outbox. All parsing/model work has already completed.
    conn.execute('SELECT id FROM attendance_posts WHERE teaching_period=%s ORDER BY id FOR UPDATE', (period,)).fetchall()
    conn.execute('SELECT id FROM attendance_assets WHERE teaching_period=%s ORDER BY id FOR UPDATE', (period,)).fetchall()
    result = get_my_attendance_codes(conn, None, period, now)
    week = result.get('week')
    created = []
    if week is None:
        return created
    for course in result['courses']:
        state = course['state']
        if state == 'code_verified':
            d = course['detail']
            changed_from = conn.execute(
                '''SELECT previous_code FROM attendance_codes WHERE teaching_period=%s AND course_code=%s AND week=%s
                   AND tutorial_group=%s AND activity_type=%s''',
                (period, course['course_code'], week, d['tutorial_group'], d['activity_type'])).fetchone()
            previous = changed_from['previous_code'] if changed_from else None
            kind = 'code_changed' if previous and previous != course['attendance_code'] else 'code_verified'
            key = f"{kind}:{period}:{course['course_code']}:w{week}:{d['tutorial_group']}:{course['attendance_code']}"
            message = f"{course['course_code']} Week {week} T{d['tutorial_group']} attendance code: {course['attendance_code']}" + \
                (f" (changed from {previous})" if kind == 'code_changed' else '')
        elif state in ('resource_unreadable', 'extraction_ambiguous'):
            kind = 'action_required'
            key = f"action:{period}:{course['course_code']}:w{week}:{state}:{'|'.join(course['reasons'])[:200]}"
            message = f"{course['course_code']} Week {week}: {state} ({'; '.join(course['reasons'][:2])})"
        else:
            continue
        row = conn.execute(
            '''INSERT INTO attendance_notifications(dedupe_key,kind,teaching_period,course_code,week,message,payload)
               VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(dedupe_key) DO NOTHING RETURNING id''',
            (key, kind, period, course['course_code'], week, message, json.dumps(course, default=str))).fetchone()
        if row:
            created.append({'kind': kind, 'message': message})
    return created


def run_once(conn, vision, period='S2 2026', fetcher=fetch_docx, limit=25, now: Optional[datetime] = None) -> dict:
    summary = {'at': datetime.now(timezone.utc).isoformat(), 'period': period}
    summary['documents'] = process_linked_documents(conn, period, fetcher)
    summary['assets'] = process_pending_assets(conn, vision, period, limit, now)
    summary['missing_row_retries'] = retry_missing_expected_rows(conn, vision, period)
    with conn.transaction():
        summary['notifications'] = emit_notifications(conn, period, now)
    return summary
