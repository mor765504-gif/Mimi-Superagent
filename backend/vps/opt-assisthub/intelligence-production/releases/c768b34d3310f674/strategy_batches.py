"""Pure daily Astra assembly; callers perform current ACL retrieval before use.

Project facts are explicit trusted source records, never synthetic course summaries.
Review records are persisted shadow-store rows (not approved canonical tasks).
No database reads, scheduling, model calls, or canonical writes occur here.
"""
from copy import deepcopy
from datetime import datetime
from zoneinfo import ZoneInfo
from source_batches import MAX_BATCH_BYTES, _json, stable_source_hash
from contracts_v2 import validate_result


def daily_strategy_batch(current_course_batches, *, projects, review_records=(),
                         as_of, timezone='Asia/Kuala_Lumpur', max_bytes=MAX_BATCH_BYTES):
    """Return one daily Astra batch; missing project evidence defers execution.

    projects: trusted ACL-filtered [{project_id, facts, source_scope_keys}]. Each
    project must provide >=1 original fact already scoped project:<project_id>.
    source_scope_keys refer to current course payload focus/context scopes.
    review_records: persisted rows with role, status, input_payload and result.
    Rows must match a current batch digest and pass fresh deterministic validation;
    all others are excluded. Reviews remain explicitly unapproved model output.
    max_bytes bounds serialized payload; oversized evidence is retained and deferred.
    """
    if type(max_bytes) is not int or max_bytes <= 0:
        raise ValueError('invalid_strategy_size_limit')
    if not isinstance(as_of, str) or not as_of.strip():
        raise ValueError('explicit_as_of_required')
    datetime.fromisoformat(as_of.replace('Z', '+00:00'))
    ZoneInfo(timezone)
    facts, batches = {}, {}

    def add_fact(fact):
        if (not isinstance(fact, dict) or not isinstance(fact.get('text'), str)
                or any(not isinstance(fact.get(k), str) or not fact[k]
                       for k in ('fact_id', 'scope_key'))):
            raise ValueError('invalid_source_fact')
        key = fact['fact_id']
        if key in facts and _json(facts[key]) != _json(fact):
            raise ValueError('conflicting_fact_versions')
        facts[key] = deepcopy(fact)

    for batch in current_course_batches:
        if batch.get('role') != 'course':
            raise ValueError('course_batch_required')
        payload = batch['payload']
        key = payload['scope_key']
        if key in batches and stable_source_hash(batches[key]) != stable_source_hash(payload):
            raise ValueError('conflicting_course_batches')
        batches[key] = deepcopy(payload)
        for fact in payload['facts']:
            add_fact(fact)
    course_scopes = {f['scope_key'] for f in facts.values()}
    mappings, primary = {}, []
    for project in projects:
        pid = project.get('project_id')
        if not isinstance(pid, str) or not pid or pid in mappings:
            raise ValueError('invalid_or_duplicate_project_id')
        scope = 'project:' + pid
        sources = project.get('source_scope_keys')
        if (not isinstance(sources, list) or any(not isinstance(s, str) for s in sources)
                or not set(sources).issubset(course_scopes)):
            raise ValueError('project_source_scope_not_current')
        rows = project.get('facts')
        if not isinstance(rows, list) or not rows:
            raise ValueError('original_project_evidence_required')
        for fact in rows:
            if not isinstance(fact, dict) or fact.get('scope_key') != scope:
                raise ValueError('project_fact_scope_mismatch')
            add_fact(fact)
            primary.append(fact['fact_id'])
        mappings[pid] = {'project_id': pid, 'scope_key': scope,
                         'source_scope_keys': sorted(set(sources)),
                         'fact_ids': sorted({f['fact_id'] for f in rows})}
    reviews, excluded = {}, 0
    for record in review_records:
        original = record.get('input_payload')
        current = batches.get(original.get('scope_key')) if isinstance(original, dict) else None
        try:
            admissible = (record.get('role') == 'course' and record.get('status') == 'review'
                          and current is not None
                          and stable_source_hash(original) == stable_source_hash(current)
                          and validate_result('course', record.get('result'), current)['valid'])
        except (KeyError, TypeError, ValueError):
            admissible = False
        if not admissible:
            excluded += 1
            continue
        review = {'scope_key': current['scope_key'],
                  'source_digest': stable_source_hash(current),
                  'status': 'review', 'semantic_approval': False,
                  'analysis_as_of': original.get('as_of', original.get('as_of_date_utc')),
                  'analysis_timezone': original.get('timezone'),
                  'result': deepcopy(record['result'])}
        reviews[_json(review)] = review
    payload = {'scope_key': 'astra:daily', 'as_of': as_of, 'timezone': timezone,
               'user_identity': 'unknown', 'focus_units': sorted('project:' + p for p in mappings),
               'focus_fact_ids': sorted(set(primary)), 'context_units': sorted(course_scopes),
               'facts': [facts[k] for k in sorted(facts)],
               'projects': [mappings[k] for k in sorted(mappings)],
               'source_batches': [{'scope_key': k, 'source_digest': stable_source_hash(batches[k])}
                                  for k in sorted(batches)],
               'course_reviews': [reviews[k] for k in sorted(reviews)]}
    batch = {'scope_key': 'astra:daily', 'role': 'astra', 'periodic': False,
             'payload': payload, 'source_digest': stable_source_hash(payload),
             'excluded_review_count': excluded}
    if not mappings:
        batch['deferred_reason'] = 'original_project_evidence_required'
    elif len(_json(payload).encode()) > max_bytes:
        batch['deferred_reason'] = 'evidence_batch_too_large'
    return batch
