"""Host-side transcript ingestion. Requires trusted fenced archive scope."""
import hashlib
import json
from decimal import Decimal, InvalidOperation
from adapters.capability_contracts import MaterialRef
from adapters.multimodal.asr import _evidence_result
from assisthub_core.enterprise_meetings.transcript import Segment, save_revision_result
from assisthub_core.enterprise_meetings.transcript_repository import SQLiteTranscriptRepository

class ASRIntentConflict(ValueError):
    pass


class ASRAudioBoundsError(ValueError):
    pass


class ASRRevisionConflict(ValueError):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)

def digest(value):
    return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()

def ms(value):
    if type(value) not in (int, float): raise ValueError('invalid seconds')
    try:
        n = Decimal(str(value)) * 1000
        if not n.is_finite() or n < 0 or n != n.to_integral_value(): raise ValueError('unrepresentable milliseconds')
        return int(n)
    except InvalidOperation as exc: raise ValueError('invalid seconds') from exc

def text(value):
    return isinstance(value, str) and bool(value) and value == value.strip()

def checked_bounds(value):
    if not isinstance(value, dict) or set(value) != {'total_frames', 'sample_rate'}:
        raise ValueError('trusted original audio bounds required')
    frames, rate = value['total_frames'], value['sample_rate']
    if type(frames) is not int or type(rate) is not int or frames <= 0 or rate <= 0:
        raise ValueError('invalid original audio bounds')
    return frames, rate

def prepare(t):
    """Values are host-produced and must remain fenced through transaction commit."""
    for key in ('store_id', 'attempt_id', 'task_ref', 'domain', 'transcript_id'):
        if not text(t[key]): raise ValueError('invalid identity')
    expected = t['expected_revision']
    if type(expected) is not int or expected < 0: raise ValueError('invalid expected revision')
    original = t['original']
    ref = MaterialRef.from_dict(original)
    ref.validate()
    if ref.kind != 'original' or ref.sha256 != ref.sha256.lower(): raise ValueError('invalid original')
    raw = t['archived_result']
    if raw.status != 'ok' or raw.gaps or raw.job_ref != t['attempt_id']:
        raise ValueError('invalid completion binding')
    archived = raw.to_dict()['data']
    job = archived['job']
    if (job.get('attempt_id') != t['attempt_id'] or job.get('task_ref') != t['task_ref']
            or job.get('state') != 'succeeded' or not job.get('artifact_refs')
            or tuple(job['artifact_refs']) != tuple(raw.evidence_refs)):
        raise ValueError('invalid job binding')
    completion_hash = digest(archived['provider_result'])
    if completion_hash != t['completion_sha256']: raise ValueError('archive digest mismatch')
    if t.get('complete_original_timeline') is not True: raise ValueError('coverage not proven')
    frames, rate = checked_bounds(t.get('original_audio_bounds'))
    result = _evidence_result(raw, ref, t.get('language'))
    if result.status != 'ok' or result.gaps or not result.evidence_refs: raise ValueError('incomplete evidence')
    data = result.to_dict()['data']
    items = [x for x in data['items'] if x.get('evidence_kind') == 'transcript_raw']
    if len(items) < 2 or items[0].get('locator') is not None or items[0].get('excerpt') != data.get('transcript_raw'):
        raise ValueError('missing original or timed sentences')
    segments = []
    for index, item in enumerate(items):
        if item.get('material_ref') != original or item.get('evidence_id') not in result.evidence_refs: raise ValueError('source evidence mismatch')
        if index == 0: continue
        loc = item.get('locator')
        if not isinstance(loc, dict) or set(loc) != {'kind', 'start_s', 'end_s'} or loc['kind'] != 'time_range': raise ValueError('source time unavailable')
        start, end = ms(loc['start_s']), ms(loc['end_s'])
        if start * rate > frames * 1000 or end * rate > frames * 1000:
            raise ASRAudioBoundsError('segment exceeds original audio bounds')
        segments.append(Segment(item.get('excerpt'), start, end))
    if any(a.start_ms > b.start_ms for a, b in zip(segments, segments[1:])): raise ValueError('unordered source')
    intent = dict(version='asr-transcript-intent/1', store_id=t['store_id'], attempt_id=t['attempt_id'], task_ref=t['task_ref'], job_ref=raw.job_ref, domain=t['domain'], transcript_id=t['transcript_id'], expected_revision=expected, original=original, completion_sha256=completion_hash, evidence_refs=list(result.evidence_refs), speaker_status='unknown', segments=[dict(text=s.text, start_ms=s.start_ms, end_ms=s.end_ms) for s in segments])
    return intent, tuple(segments)

def apply_completed(store, fenced_completion_scope, selector):
    """The host scope MUST fence completion and all current authority through commit."""
    with fenced_completion_scope(selector) as trusted:
        trusted['check']()
        intent, segments = prepare(trusted)
        intent_hash = digest(intent)
        with store._lock:
            conn = store.conn
            if conn.in_transaction: raise RuntimeError('outermost transaction required')
            if conn.execute('PRAGMA foreign_keys').fetchone()[0] != 1: raise RuntimeError('foreign keys required')
            conn.execute('BEGIN IMMEDIATE')
            try:
                trusted['check']()
                row = conn.execute('SELECT intent_sha256, transcript_id, revision FROM enterprise_asr_transcript_receipts WHERE store_id=? AND attempt_id=?', (intent['store_id'], intent['attempt_id'])).fetchone()
                if row:
                    if row[0] != intent_hash: raise ASRIntentConflict('attempt intent conflict')
                    response = dict(outcome='replayed', transcript_id=row[1], revision=row[2])
                else:
                    saved = save_revision_result(SQLiteTranscriptRepository(conn, intent['domain']), intent['transcript_id'], intent['expected_revision'], segments, version='c-m/1.0')
                    if saved['outcome'] != 'success': raise ASRRevisionConflict('transcript revision conflict')
                    revision = saved['payload']['revision']
                    conn.execute('INSERT INTO enterprise_asr_transcript_receipts (store_id,attempt_id,task_ref,job_ref,domain_id,transcript_id,expected_revision,revision,intent_sha256,original_material_json,original_sha256,completion_sha256,evidence_json,speaker_status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)', (intent['store_id'], intent['attempt_id'], intent['task_ref'], intent['job_ref'], intent['domain'], intent['transcript_id'], intent['expected_revision'], revision, intent_hash, canonical(intent['original']), intent['original']['sha256'], intent['completion_sha256'], canonical(intent['evidence_refs']), 'unknown'))
                    response = dict(outcome='saved', transcript_id=intent['transcript_id'], revision=revision)
                trusted['check']()
                conn.commit()
                return response
            except BaseException:
                conn.rollback()
                raise
