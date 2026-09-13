"""Unwired v2 shadow contracts. Validation NEVER authorizes canonical writes.

Payload is assembled by trusted retrieval: focus_units=[scope_key,...], facts=[
{fact_id,text,scope_key,official_due_at?}], existing=[{canonical_key,scope_key}],
verified_identity={verified: True, user_id: str} (optional). Optional context_units
explicitly permits supporting scopes, never candidate scopes; focus_fact_ids
anchors each item to a current primary fact in its own focus scope. Missing both
fields preserves the original focus-only behavior. No real data needed.
These checks prove shape/reference integrity, not semantic entailment or ACLs.
Callers must filter retrieval by ACL before calling and preserve pending cursors.
"""
from copy import deepcopy
from datetime import datetime
from jsonschema import Draft202012Validator

SCHEMA_VERSION = 'assisthub-shadow-v2.0.0'


def obj(properties):
    return {'type': 'object', 'properties': properties,
            'required': list(properties), 'additionalProperties': False}


def string(limit=400):
    return {'type': 'string', 'minLength': 1, 'maxLength': limit}


def choice(*values):
    return {'type': 'string', 'enum': list(values)}


def nullable(schema):
    return {'anyOf': [schema, {'type': 'null'}]}


def array(items, maximum, minimum=0):
    return {'type': 'array', 'items': items, 'minItems': minimum, 'maxItems': maximum}


EVIDENCE = array(obj({'fact_id': string(), 'quote': string(600)}), 8, 1)
BASE = {'scope_key': string(), 'title': string(), 'basis': string(600),
        'evidence': EVIDENCE}
COURSE = obj({**BASE, 'kind': choice('task', 'context', 'event', 'relationship'),
              'owner_kind': choice('user', 'other', 'group', 'unknown'),
              'owner_id': nullable(string()),
              'canonical_key': nullable(string()),
              'official_due_fact_id': nullable(string()),
              'internal_due_at': nullable(string(64)),
              'relationship': choice('none', 'depends_on', 'answers', 'supersedes', 'duplicate'),
              'related_fact_ids': {**array(string(), 8), 'uniqueItems': True}})
RA = obj({**BASE, 'opportunity_id': string(),
          'assessment': choice('potential_match', 'not_match', 'unknown', 'expired')})
RA_SUGGESTION = obj({**BASE, 'opportunity_id': string(),
                     'next_step': string(400), 'requires_user_selection': {'const': True}})
PRIORITY = obj({**BASE, 'project_id': string(), 'next_step': string(400)})
SCHEMAS = {
    'course': obj({'schema_version': {'const': SCHEMA_VERSION}, 'role': {'const': 'course'},
                   'candidates': array(COURSE, 40)}),
    'ra': obj({'schema_version': {'const': SCHEMA_VERSION}, 'role': {'const': 'ra'},
               'assessments': array(RA, 40), 'personal_suggestions': array(RA_SUGGESTION, 3)}),
    'astra': obj({'schema_version': {'const': SCHEMA_VERSION}, 'role': {'const': 'astra'},
                  'priorities': array(PRIORITY, 3)})}


def schema_for(role):
    """Return an isolated strict schema; unknown roles are programmer errors."""
    if role not in SCHEMAS:
        raise ValueError('unknown_role')
    return deepcopy(SCHEMAS[role])


def validate_result(role, result, payload):
    """Return structure_valid, valid, errors, review, status, shadow_only.

    valid means deterministic checks passed, NEVER semantic approval. Every valid
    result requires semantic review; even empty output cannot prove no tasks.
    Input IDs must be unique. RA/project identities use scope_key values
    opportunity:<id>/project:<id> in focus_units, with evidence in that scope.
    """
    schema = schema_for(role)
    errors = []
    review = []

    def error(code, path=''):
        errors.append({'code': code, 'path': path})

    for issue in Draft202012Validator(schema).iter_errors(result):
        error('schema_' + str(issue.validator), '/'.join(map(str, issue.absolute_path)))
    structure_valid = not errors
    if not structure_valid:
        return {'structure_valid': False, 'valid': False, 'errors': errors,
                'review': [], 'status': 'rejected', 'shadow_only': True}

    # Reject ambiguous/malformed trusted payloads instead of silently losing IDs.
    if not isinstance(payload, dict):
        payload = {}
    focus = payload.get('focus_units')
    raw_facts = payload.get('facts')
    existing = payload.get('existing', [])
    if not isinstance(focus, list) or not focus or any(not isinstance(x, str) or not x for x in focus):
        error('invalid_focus_units'); focus = []
    if len(set(focus)) != len(focus):
        error('duplicate_focus_units')
    if not isinstance(raw_facts, list):
        error('invalid_facts'); raw_facts = []
    facts = {}
    for fact in raw_facts:
        if (not isinstance(fact, dict) or not isinstance(fact.get('text'), str)
                or any(not isinstance(fact.get(k), str) or not fact[k] for k in ('fact_id', 'scope_key'))):
            error('invalid_fact'); continue
        if fact['fact_id'] in facts:
            error('duplicate_fact_id'); continue
        facts[fact['fact_id']] = fact
    context = payload.get('context_units', [])
    if not isinstance(context, list) or any(not isinstance(x, str) or not x for x in context):
        error('invalid_context_units'); context = []
    if len(set(context)) != len(context):
        error('duplicate_context_units')
    allowed_evidence_scopes = set(focus) | set(context)
    primary_ids = None
    if 'focus_fact_ids' in payload:
        primary_ids = payload['focus_fact_ids']
        if not isinstance(primary_ids, list) or any(not isinstance(x, str) or not x for x in primary_ids):
            error('invalid_focus_fact_ids'); primary_ids = []
        if len(set(primary_ids)) != len(primary_ids):
            error('duplicate_focus_fact_ids')
        for fact_id in primary_ids:
            if fact_id not in facts:
                error('unknown_focus_fact_id')
            elif facts[fact_id]['scope_key'] not in focus:
                error('focus_fact_not_in_focus')
        primary_ids = set(primary_ids)
    known = {}
    if not isinstance(existing, list):
        error('invalid_existing'); existing = []
    for entry in existing:
        if not isinstance(entry, dict) or any(not isinstance(entry.get(k), str) or not entry[k]
                                             for k in ('canonical_key', 'scope_key')):
            error('invalid_existing'); continue
        if entry['canonical_key'] in known:
            error('duplicate_canonical_key')
        known[entry['canonical_key']] = entry['scope_key']
    identity = payload.get('verified_identity', {})
    if not isinstance(identity, dict):
        identity = {}

    fields = {'course': ['candidates'], 'ra': ['assessments', 'personal_suggestions'],
              'astra': ['priorities']}[role]
    seen_opportunities = set()
    for field in fields:
        for n, item in enumerate(result[field]):
            path = f'{field}/{n}'
            scope = item['scope_key']
            if scope not in focus:
                error('scope_not_in_focus', path)
            ids = set()
            for evidence in item['evidence']:
                fact = facts.get(evidence['fact_id'])
                if fact is None:
                    error('unknown_evidence_id', path); continue
                if evidence['quote'] not in fact['text']:
                    error('quote_not_exact', path)
                if fact['scope_key'] not in allowed_evidence_scopes:
                    # Retain the legacy error code for old consumers.
                    error('evidence_scope_not_in_focus', path)
                ids.add(fact['fact_id'])
            if not any(facts[i]['scope_key'] == scope for i in ids):
                error('missing_scope_evidence', path)
            if primary_ids is not None and not any(
                    i in primary_ids and facts[i]['scope_key'] == scope for i in ids):
                error('missing_focus_fact_evidence', path)
            if role == 'course':
                owner = item['owner_kind']
                owner_id = item['owner_id']
                if owner == 'user' and not (identity.get('verified') is True
                        and isinstance(identity.get('user_id'), str)
                        and bool(identity['user_id']) and owner_id == identity['user_id']):
                    error('user_identity_unverified', path)
                if owner in ('unknown', 'group') and owner_id is not None:
                    error('unexpected_owner_id', path)
                key = item['canonical_key']
                if key is not None and key not in known:
                    error('unknown_canonical_key', path)
                elif key is not None and known[key] != scope:
                    error('canonical_scope_mismatch', path)
                related = set(item['related_fact_ids'])
                if not related.issubset(ids):
                    error('related_fact_without_evidence', path)
                if item['relationship'] != 'none' and (len(ids) < 2 or len(related) < 2):
                    error('relationship_requires_two_facts', path)
                official_id = item['official_due_fact_id']
                if official_id is not None:
                    official = facts.get(official_id)
                    if (official_id not in ids or official is None
                            or official.get('scope_key') != scope or not official.get('official_due_at')):
                        error('invalid_official_due_reference', path)
                due = item['internal_due_at']
                if due is not None:
                    try:
                        dt = datetime.fromisoformat(due.replace('Z', '+00:00'))
                        if dt.tzinfo is None:
                            raise ValueError()
                    except (TypeError, ValueError):
                        error('invalid_internal_due_at', path)
                    # An official-only excerpt cannot justify an internal date.
                    if not any(not facts[i].get('official_due_at') for i in ids):
                        error('internal_due_requires_separate_evidence', path)
                    review.append({'code': 'internal_date_entailment_required', 'path': path})
            if role == 'ra':
                opportunity_id = item['opportunity_id']
                if scope != 'opportunity:' + opportunity_id:
                    error('opportunity_scope_mismatch', path)
                if field == 'assessments':
                    if opportunity_id in seen_opportunities:
                        error('duplicate_opportunity_assessment', path)
                    seen_opportunities.add(opportunity_id)
                elif opportunity_id not in seen_opportunities:
                    error('suggestion_without_assessment', path)
            if role == 'astra':
                if scope != 'project:' + item['project_id']:
                    error('project_scope_mismatch', path)
                registry_ids = {fid for fid, fact in facts.items()
                                if fact['scope_key'] == scope
                                and fact.get('kind') == 'course_registry'
                                and fact.get('grouping_origin') == 'source-derived'}
                if registry_ids:
                    # A registry establishes grouping only, never an actionable
                    # claim. Require original evidence mapped to this project.
                    projects = payload.get('projects', [])
                    mapped = [p for p in projects if isinstance(p, dict)
                              and p.get('project_id') == item['project_id']
                              and p.get('scope_key') == scope] if isinstance(projects, list) else []
                    source_scopes = mapped[0].get('source_scope_keys') if len(mapped) == 1 else None
                    source_scopes = (set(source_scopes) if isinstance(source_scopes, list)
                                     and all(isinstance(s, str) for s in source_scopes) else set())
                    if not ids.intersection(registry_ids):
                        error('missing_project_registry_evidence', path)
                    if not any(facts[i].get('kind') != 'course_registry'
                               and facts[i]['scope_key'] in source_scopes for i in ids):
                        error('missing_project_source_evidence', path)
            review.append({'code': 'semantic_review_required', 'path': path})
    if not any(result[field] for field in fields):
        review.append({'code': 'empty_result_not_coverage_proof', 'path': ''})
    return {'structure_valid': True, 'valid': not errors, 'errors': errors,
            'review': review, 'status': 'review' if not errors else 'rejected', 'shadow_only': True}
