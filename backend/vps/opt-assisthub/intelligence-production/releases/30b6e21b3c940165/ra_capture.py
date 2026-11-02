"""Owner-only recording of approved RA source fetches; never verifies vacancies."""
from datetime import datetime
from hashlib import sha256
import json
from uuid import UUID, uuid4

from ra_fetch import _target

PARSER_VERSION = 'ra-visible-text-v1'


def validate_result(result):
    if result.get('status') not in ('fetched', 'failed'):
        raise ValueError('invalid_fetch_status')
    started, finished = (datetime.fromisoformat(result[key]) for key in ('started_at', 'finished_at'))
    if started.tzinfo is None or finished.tzinfo is None or finished < started:
        raise ValueError('invalid_fetch_timestamps')
    # Only the fetcher's syntactic URL normalization is allowed; no network call.
    requested = _target(result['requested_url'])[0]
    if requested != result['requested_url']:
        raise ValueError('noncanonical_requested_url')
    if result.get('current_application_verified') is not False:
        raise ValueError('transport_cannot_verify_application')
    body, text = result.get('body'), result.get('text')
    if result['status'] == 'fetched':
        if not isinstance(body, bytes) or not isinstance(text, str) or not text.strip():
            raise ValueError('missing_snapshot_content')
        if result.get('http_status') != 200 or not result.get('final_url'):
            raise ValueError('invalid_transport_success')
        if sha256(body).hexdigest() != result.get('content_hash'):
            raise ValueError('content_hash_mismatch')
        text_hash = sha256(text.encode()).hexdigest()
        if result.get('text_hash') not in (None, text_hash):
            raise ValueError('text_hash_mismatch')
    else:
        if any(result.get(key) is not None for key in ('body', 'text', 'content_hash')):
            raise ValueError('failed_fetch_contains_snapshot')
        text_hash = None
    if result.get('final_url'):
        _target(result['final_url'])
    metadata = {key: value for key, value in result.items() if key not in ('body', 'text')}
    metadata.update(text_hash=text_hash, parser_version=PARSER_VERSION)
    result_hash = sha256(json.dumps(metadata, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return started, finished, metadata, result_hash


def record_fetch(conn, source_id, result, attempt_id):
    """Record one fetch atomically; retrying identical attempt is a no-op.

    Requires registered canonical URL match and an owner connection. Source
    enabled is never modified or used as implicit approval: callers must already
    have explicit permission for the requested source. HTTP success stays pending
    semantic/pagination review; last_success_at is never changed here.
    """
    from psycopg.rows import tuple_row
    from psycopg.types.json import Jsonb
    source_id, attempt_id = str(UUID(str(source_id))), str(UUID(str(attempt_id)))
    started, finished, metadata, result_hash = validate_result(result)
    with conn.transaction():
        with conn.cursor(row_factory=tuple_row) as cur:
            cur.execute('SELECT canonical_url FROM ra_sources WHERE id=%s FOR UPDATE', (source_id,))
            source = cur.fetchone()
            if not source:
                raise ValueError('unknown_source')
            if _target(source[0])[0] != result['requested_url']:
                raise ValueError('source_url_mismatch')
            cur.execute('SELECT source_id::text,result_hash,document_id::text FROM ra_fetch_runs WHERE attempt_id=%s', (attempt_id,))
            previous = cur.fetchone()
            if previous:
                if previous[:2] != (source_id, result_hash):
                    raise ValueError('attempt_identity_conflict')
                return {'attempt_id': attempt_id, 'document_id': previous[2], 'recorded': False, 'source_state_updated': False}
            document_id = None
            if result['status'] == 'fetched':
                headers = result.get('headers') or {key: result.get(value) for key, value in
                    [('content-type', 'content_type'), ('etag', 'etag'), ('last-modified', 'last_modified')] if result.get(value) is not None}
                # fetch_public_page currently exposes only these retained headers.
                cur.execute('''INSERT INTO ra_documents(id,source_id,content_hash,parser_version,body,text_content,text_hash,title,final_url,headers,fetched_at)
                  VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                  ON CONFLICT(source_id,content_hash,parser_version) DO NOTHING RETURNING id::text''',
                  (str(uuid4()), source_id, result['content_hash'], PARSER_VERSION, result['body'], result['text'],
                   metadata['text_hash'], result.get('title'), result['final_url'], Jsonb(headers), finished))
                inserted = cur.fetchone()
                if inserted:
                    document_id = inserted[0]
                else:
                    cur.execute('SELECT id::text,text_hash FROM ra_documents WHERE source_id=%s AND content_hash=%s AND parser_version=%s',
                                (source_id, result['content_hash'], PARSER_VERSION))
                    existing = cur.fetchone()
                    if existing[1] != metadata['text_hash']:
                        raise ValueError('parser_output_conflict')
                    document_id = existing[0]
            status = 'fetched_pending_review' if document_id else 'failed'
            cur.execute('''INSERT INTO ra_fetch_runs(attempt_id,source_id,document_id,requested_url,final_url,status,error_code,http_status,started_at,finished_at,result_hash,metadata)
              VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
              (attempt_id, source_id, document_id, result['requested_url'], result.get('final_url'), status,
               result.get('error_code'), result.get('http_status'), started, finished, result_hash, Jsonb(metadata)))
            state_metadata = {'latest_attempt_id': attempt_id, 'error_code': result.get('error_code'), 'finished_at': result['finished_at']}
            if document_id:
                state_metadata['latest_document_id'] = document_id
            cur.execute('''UPDATE ra_sources SET last_attempt_at=%s,access_status=%s,final_url=%s,http_status=%s,
              fetch_metadata=fetch_metadata || %s,updated_at=now()
              WHERE id=%s AND (last_attempt_at IS NULL OR last_attempt_at<%s)''',
              (started, status, result.get('final_url'), result.get('http_status'), Jsonb(state_metadata), source_id, started))
            updated = cur.rowcount == 1
    return {'attempt_id': attempt_id, 'document_id': document_id, 'recorded': True, 'source_state_updated': updated}
