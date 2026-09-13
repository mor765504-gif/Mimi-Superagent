"""Read-only RA shadow batches from authorized immutable snapshots.

Caller supplies a fresh ACL-filtered mapping-row connection and an explicitly
versioned minimal profile. The existing registry is single-owner, not new ACLs.
Source enabled authorizes retrieval, never proves vacancy validity. One existing
opportunity per batch; page-to-opportunity links are imported associations, not
verified segmentation. No network, model, canonical writes or invented identity.
"""
from copy import deepcopy
from datetime import date, datetime
from hashlib import sha256
from source_batches import MAX_BATCH_BYTES, _json, stable_source_hash

_OPPORTUNITIES = '''SELECT id,legacy_id,normalized,selected,contact_state,personal_revision
 FROM ra_opportunities ORDER BY id'''
_SOURCES = '''SELECT id,enabled,access_status,fetch_metadata FROM ra_sources ORDER BY id'''
_DOCUMENTS = '''SELECT DISTINCT ON (d.source_id) d.id,d.source_id,d.content_hash,
 d.parser_version,d.body,d.text_content,d.text_hash,d.title,d.final_url,d.headers,d.fetched_at
 FROM ra_documents d JOIN ra_sources s ON s.id=d.source_id
 WHERE s.enabled AND (s.fetch_metadata->>'latest_document_id' IS NULL
 OR d.id::text=s.fetch_metadata->>'latest_document_id')
 ORDER BY d.source_id,d.fetched_at DESC,d.created_at DESC,d.id DESC'''


def _iso(value):
    return value.isoformat() if isinstance(value, (datetime, date)) else value


def read_ra_batches(conn, *, as_of, profile=None, max_bytes=MAX_BATCH_BYTES):
    """Return one bounded role=ra batch per existing authorized opportunity.

    profile is trusted explicit {'version': nonempty str, 'fields': dict}; fields
    must contain only the caller's necessary confirmed/unknown profile values.
    Missing/invalid profile, disabled/missing source, missing/invalid snapshot,
    or size overflow sets deferred_reason, never silently removes body text.
    Only enabled sources' documents enter payload. Failed sources retain their
    last snapshot with freshness='stale_after_failed_fetch'. No clock-only reruns:
    source access status/error changes, evidence and profile/state changes do rerun.
    Caller MUST honor deferred_reason before preparing or queueing a model call.
    Requires SELECT ra_opportunities,ra_sources,ra_documents; no transaction writes.
    """
    if not isinstance(as_of, str) or not as_of.strip():
        raise ValueError('explicit_as_of_required')
    datetime.fromisoformat(as_of.replace('Z', '+00:00'))
    if type(max_bytes) is not int or max_bytes <= 0:
        raise ValueError('invalid_batch_size_limit')
    profile_valid = (isinstance(profile, dict) and isinstance(profile.get('version'), str)
                     and bool(profile['version'].strip()) and isinstance(profile.get('fields'), dict))
    opportunities = conn.execute(_OPPORTUNITIES).fetchall()
    sources, documents = {}, {}
    for source in conn.execute(_SOURCES).fetchall():
        sid = str(source['id'])
        if sid in sources:
            raise ValueError('duplicate_source_id')
        sources[sid] = source
    for document in conn.execute(_DOCUMENTS).fetchall():
        sid = str(document['source_id'])
        if sid in documents:
            raise ValueError('duplicate_latest_document')
        documents[sid] = document
    batches, seen = [], set()
    for row in opportunities:
        oid = str(row['id'])
        if oid in seen:
            raise ValueError('duplicate_opportunity_id')
        seen.add(oid)
        normalized = row['normalized']
        scope = 'opportunity:' + oid
        source_ids = normalized.get('source_ids', [])
        if not isinstance(source_ids, list) or any(not isinstance(s, str) or not s for s in source_ids):
            raise ValueError('invalid_opportunity_source_links')
        facts, source_states, reasons = [], [], []
        if not profile_valid:
            reasons.append('explicit_versioned_profile_required')
        if not source_ids:
            reasons.append('opportunity_source_required')
        for sid in sorted(set(source_ids)):
            source = sources.get(sid)
            if not source or source.get('enabled') is not True:
                reasons.append('source_authorization_required')
                source_states.append({'source_id': sid, 'enabled': False})
                continue
            status = source.get('access_status', 'unknown')
            error = (source.get('fetch_metadata') or {}).get('error_code')
            source_states.append({'source_id': sid, 'enabled': True,
                                  'access_status': status, 'error_code': error})
            document = documents.get(sid)
            if document is None:
                reasons.append('source_snapshot_required')
                continue
            body, text = document.get('body'), document.get('text_content')
            if (not isinstance(body, (bytes, memoryview)) or not isinstance(text, str)
                    or not text.strip() or sha256(body).hexdigest() != document.get('content_hash')
                    or sha256(text.encode()).hexdigest() != document.get('text_hash')):
                reasons.append('snapshot_hash_mismatch')
                continue
            did = str(document['id'])
            facts.append({'fact_id': 'ra-document:' + did + ':' + scope, 'scope_key': scope,
                'kind': 'ra_document', 'document_id': did, 'source_id': sid,
                'text': text, 'content_hash': document['content_hash'], 'text_hash': document['text_hash'],
                'parser_version': document['parser_version'], 'source_fetched_at': _iso(document['fetched_at']),
                'title': document.get('title'), 'final_url': document['final_url'],
                'source_headers': deepcopy(document.get('headers', {})),
                'freshness': 'stale_after_failed_fetch' if status == 'failed' else 'snapshot_pending_content_review',
                'association': 'imported_source_link_not_verified_segment',
                'current_application_verified': False})
        # Legacy assessment is context, never a fact or evidence quote source.
        payload = {'scope_key': scope, 'focus_units': [scope], 'context_units': [],
            'focus_fact_ids': sorted(f['fact_id'] for f in facts), 'facts': sorted(facts,key=lambda f:f['fact_id']),
            'as_of': as_of, 'timezone': 'Asia/Hong_Kong', 'user_identity': 'unknown',
            'profile': deepcopy(profile) if profile_valid else None,
            'opportunity_id': oid, 'legacy_id': row['legacy_id'],
            'legacy_context': {'provenance': 'workbook_import_not_fresh_evidence',
                'baseline_as_of': normalized.get('baseline_as_of'),
                'title': normalized.get('title'), 'opportunity_type': normalized.get('opportunity_type'),
                'imported_assessment': deepcopy(normalized.get('imported_assessment')),
                'review_notes': deepcopy(normalized.get('review_notes', []))},
            'personal_state': {'selected': row['selected'], 'contact_state': row['contact_state'],
                               'revision': row['personal_revision']},
            'source_states': source_states,
            'coverage': 'linked_pages_only_not_verified_opportunity_segments_or_complete_pagination'}
        if len(_json(payload).encode()) > max_bytes:
            reasons.append('evidence_batch_too_large')
        batch = {'scope_key': scope, 'role': 'ra', 'periodic': False, 'payload': payload,
                 'source_digest': stable_source_hash(payload)}
        if reasons:
            batch['deferred_reason'] = reasons[0]
            batch['deferred_reasons'] = sorted(set(reasons))
        batches.append(batch)
    return sorted(batches, key=lambda b:b['scope_key'])
