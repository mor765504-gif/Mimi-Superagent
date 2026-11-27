"""Deterministic selection from current Core facts; no I/O or durable state.

Lexical scores are ranking signals, not confidence in a fact. Core alone decides
whether a fact is current. A budget omission never closes or evicts its row.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Sequence
import unicodedata


PROMPT_BUDGET = 2000
COMPACTION_CONTEXT_BUDGET = 2000
MAX_EXPRESSION_SUMMARY = 500
EXPRESSION_CLASS = 'persona_expression'
EXPRESSION_SUBJECT_PREFIX = 'persona_expression:'
FORBIDDEN_FACT_CLASSES = frozenset(('business_fact', 'user_fact'))
_IMPORTANCE = {'high': 0, 'medium': 1, 'low': 2}
_WORDS = re.compile(r'[a-z0-9]+(?:[_-][a-z0-9]+)*')
_CJK = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff]+')
_PATHS = re.compile(r'[a-z0-9_./:\\-]+[/\\.][a-z0-9_./:\\-]+')
_NATIVE_SOURCE = re.compile(r'mimi-native-user:v1:turn_[0-9a-f]{32}\.[1-9][0-9]{0,18}'
                            r'\.[0-9a-f]{1,8}-[0-9a-f]{1,3}\.[0-9a-f]{64}')
_STOP_WORDS = frozenset(('a', 'an', 'and', 'are', 'as', 'at', 'be', 'by', 'for',
                         'from', 'in', 'is', 'it', 'of', 'on', 'or', 'please',
                         'the', 'this', 'to', 'with'))


def is_native_source_ref(ref: object) -> bool:
    return isinstance(ref, str) and _NATIVE_SOURCE.fullmatch(ref) is not None


def is_expression_row(fact: dict) -> bool:
    """True when a Core row belongs to persona_expression rather than factual memory."""
    if not isinstance(fact, dict):
        return False
    if fact.get('domain') == EXPRESSION_CLASS:
        return True
    subject = str(fact.get('subject_key') or '').strip().lower()
    if subject.startswith(EXPRESSION_SUBJECT_PREFIX):
        return True
    summary = fact.get('summary')
    if isinstance(summary, str) and summary.lstrip().startswith('{'):
        try:
            parsed = json.loads(summary)
        except ValueError:
            return False
        if isinstance(parsed, dict) and (parsed.get('class') == EXPRESSION_CLASS
                                         or parsed.get('category') == EXPRESSION_CLASS):
            return True
    return False


def _normalize_tags(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        items = raw.split(',')
    elif isinstance(raw, (list, tuple, set)):
        items = raw
    else:
        raise ValueError('invalid_tone_tags')
    seen: set[str] = set()
    tags: list[str] = []
    for item in items:
        if not isinstance(item, str):
            raise ValueError('invalid_tone_tags')
        tag = ' '.join(item.split()).casefold()
        if tag and tag not in seen:
            seen.add(tag)
            tags.append(tag)
    return tags


def _compact_expression_summary(payload: dict) -> str:
    """Serialize expression payload to compact JSON within Core's 500-char limit."""
    def encode(data: dict) -> str:
        return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'))

    candidate = dict(payload)
    encoded = encode(candidate)
    if len(encoded) <= MAX_EXPRESSION_SUMMARY:
        return encoded
    tags = list(candidate.get('tone_tags') or ())
    while tags and len(encoded) > MAX_EXPRESSION_SUMMARY:
        tags.pop()
        candidate['tone_tags'] = tags
        encoded = encode(candidate)
    for field in ('style_pattern', 'situation_cue'):
        while len(encoded) > MAX_EXPRESSION_SUMMARY and len(candidate[field]) > 16:
            over = len(encoded) - MAX_EXPRESSION_SUMMARY
            cut = max(16, len(candidate[field]) - over - 3)
            candidate[field] = candidate[field][:cut].rstrip()
            encoded = encode(candidate)
    if len(encoded) > MAX_EXPRESSION_SUMMARY:
        raise ValueError('expression_entry_too_large')
    return encoded


def normalize_expression_entry(entry: dict, *, fallback_scope: str = '') -> tuple[str, dict, str]:
    """Validate and normalize a SEAM-03 persona_expression entry without touching Core."""
    if not isinstance(entry, dict):
        raise ValueError('invalid_expression_entry')
    cls = entry.get('class')
    cat = entry.get('category')
    for value in (cls, cat):
        if value is not None:
            if not isinstance(value, str) or not value.strip():
                raise ValueError('invalid_expression_class')
            norm = value.strip()
            if norm in FORBIDDEN_FACT_CLASSES or norm != EXPRESSION_CLASS:
                raise ValueError('forbidden_expression_class')
    if entry.get('promote_to_business_fact') or entry.get('is_business_fact'):
        raise ValueError('business_fact_promotion_forbidden')

    situation = ' '.join(str(entry.get('situation_cue') or entry.get('situation') or '').split())
    style = ' '.join(str(entry.get('style_pattern') or entry.get('style') or '').split())
    if not situation or not style:
        raise ValueError('empty_situation_or_style')

    raw_cue = entry.get('cue_id') or entry.get('id')
    if raw_cue is not None:
        if not isinstance(raw_cue, str) or not raw_cue.strip():
            raise ValueError('invalid_cue_id')
        cue_id = raw_cue.strip().lower()
        if cue_id.startswith(EXPRESSION_SUBJECT_PREFIX):
            cue_id = cue_id[len(EXPRESSION_SUBJECT_PREFIX):]
        if not cue_id or any(c.isspace() for c in cue_id):
            raise ValueError('invalid_cue_id')
    else:
        digest_src = json.dumps([situation, style], ensure_ascii=False)
        cue_id = 'expr-' + hashlib.sha256(digest_src.encode('utf-8')).hexdigest()[:12]

    raw_tags = entry.get('tone_tags')
    if raw_tags is None:
        raw_tags = entry.get('context_tags')
    tone_tags = _normalize_tags(raw_tags)

    source_scope = ' '.join(str(entry.get('source_scope') or entry.get('source_id') or fallback_scope or 'unknown').split())
    if not source_scope:
        source_scope = 'unknown'

    try:
        weight = round(max(0.1, min(5.0, float(entry.get('weight', 1.0)))), 4)
    except (TypeError, ValueError) as exc:
        raise ValueError('invalid_expression_weight') from exc
    try:
        last_used_turn = max(0, int(entry.get('last_used_turn', 0) or 0))
    except (TypeError, ValueError) as exc:
        raise ValueError('invalid_last_used_turn') from exc

    timestamp = str(entry.get('timestamp') or '').strip()
    withdrawn = bool(entry.get('withdrawn', False))
    subject_key = EXPRESSION_SUBJECT_PREFIX + cue_id
    payload = {
        'class': EXPRESSION_CLASS,
        'cue_id': cue_id,
        'situation_cue': situation,
        'style_pattern': style,
        'source_scope': source_scope,
        'tone_tags': tone_tags,
        'timestamp': timestamp,
        'weight': weight,
        'last_used_turn': last_used_turn,
        'withdrawn': withdrawn,
    }
    summary = _compact_expression_summary(payload)
    return subject_key, payload, summary


def parse_expression_row(row: dict, *, tombstones: set[str] | frozenset[str] = frozenset()) -> dict | None:
    """Decode one Core snapshot row into a SEAM-03 expression entry, or None if excluded."""
    if not isinstance(row, dict) or not is_expression_row(row):
        return None
    if row.get('lifecycle') in ('withdrawn', 'historical'):
        return None
    subject_key = str(row.get('subject_key') or '').strip().lower()
    bare_key = subject_key[len(EXPRESSION_SUBJECT_PREFIX):] if subject_key.startswith(EXPRESSION_SUBJECT_PREFIX) else subject_key
    if not subject_key or subject_key in tombstones or bare_key in tombstones:
        return None
    try:
        parsed = json.loads(row.get('summary') or '')
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    cls = str(parsed.get('class') or parsed.get('category') or EXPRESSION_CLASS).strip()
    if cls != EXPRESSION_CLASS or cls in FORBIDDEN_FACT_CLASSES or parsed.get('withdrawn'):
        return None
    situation = ' '.join(str(parsed.get('situation_cue') or parsed.get('situation') or '').split())
    style = ' '.join(str(parsed.get('style_pattern') or parsed.get('style') or '').split())
    if not situation or not style:
        return None
    cue_id = str(parsed.get('cue_id') or bare_key).strip().lower()
    raw_tags = parsed.get('tone_tags')
    if raw_tags is None:
        raw_tags = parsed.get('context_tags')
    try:
        tone_tags = _normalize_tags(raw_tags)
    except ValueError:
        tone_tags = []
    source_scope = str(parsed.get('source_scope') or parsed.get('source_id') or row.get('scope') or 'unknown').strip()
    timestamp = str(parsed.get('timestamp') or row.get('updated_at') or row.get('created_at') or '').strip()
    weight = float(parsed.get('weight', 1.0) or 1.0)
    last_used_turn = int(parsed.get('last_used_turn', 0) or 0)
    return {
        'class': EXPRESSION_CLASS,
        'category': EXPRESSION_CLASS,
        'cue_id': cue_id,
        'subject_key': subject_key,
        'style_pattern': style,
        'situation_cue': situation,
        'source_scope': source_scope,
        'tone_tags': tone_tags,
        'timestamp': timestamp,
        'withdrawn': False,
        'weight': weight,
        'last_used_turn': last_used_turn,
        'version': row.get('version'),
    }


def select_expressions(snapshot: dict, *, situation: str | Sequence[str] | None = None,
                       context_tags: Sequence[str] | None = None, limit: int = 8) -> list[dict]:
    """Query active persona_expression entries from a fresh snapshot, honoring tombstones."""
    if type(limit) is not int or limit <= 0:
        return []
    tombstones = {
        str(t.get('subject_key') or '').strip().lower()
        for t in (snapshot.get('tombstones') or ())
        if isinstance(t, dict)
    }
    query_parts: list[str] = []
    tag_tokens: set[str] = set()
    if isinstance(situation, str) and situation.strip():
        query_parts.append(situation)
        tag_tokens.update(_normalize_tags(situation.replace(',', ' ').split()))
    elif isinstance(situation, (list, tuple, set)):
        norm = _normalize_tags(list(situation))
        tag_tokens.update(norm)
        query_parts.extend(norm)
    if context_tags:
        norm = _normalize_tags(list(context_tags))
        tag_tokens.update(norm)
        query_parts.extend(norm)
    q_words, q_pairs, q_paths = _terms(' '.join(query_parts))

    scored: list[tuple[int, float, str, dict]] = []
    for row in snapshot.get('facts') or ():
        entry = parse_expression_row(row, tombstones=tombstones)
        if entry is None:
            continue
        score = 0
        if q_words or q_pairs or q_paths or tag_tokens:
            entry_tags = set(entry['tone_tags'])
            tag_hits = len(tag_tokens & entry_tags)
            text = ' '.join((entry['situation_cue'], entry['style_pattern'], ' '.join(entry['tone_tags'])))
            words, pairs, paths = _terms(text)
            score = 4 * tag_hits + 3 * len(q_words & words) + len(q_pairs & pairs) + 8 * len(q_paths & paths)
        scored.append((score, entry['weight'], entry['cue_id'], entry))
    scored.sort(key=lambda item: (-item[0], -item[1], item[2]))
    return [item[3] for item in scored[:limit]]


def extract_compaction_anchors(session_scope: str, snapshot: dict) -> dict:
    """Extract SEAM-03 compaction anchors from a fresh snapshot without resurrecting tombstones."""
    tombstones = {
        str(t.get('subject_key') or '').strip().lower()
        for t in (snapshot.get('tombstones') or ())
        if isinstance(t, dict)
    }
    persona_anchor = ''
    active_task_anchor: list[dict] = []
    active_rule_anchor: list[dict] = []
    verbatim_anchors: list[dict] = []

    for row in snapshot.get('facts') or ():
        if not isinstance(row, dict):
            continue
        subject_key = str(row.get('subject_key') or '').strip().lower()
        if not subject_key or subject_key in tombstones or row.get('lifecycle') in ('withdrawn', 'historical'):
            continue
        if is_expression_row(row):
            continue
        summary = str(row.get('summary') or '').strip()
        if not summary:
            continue
        domain = str(row.get('domain') or '').strip().lower()
        item = {
            'subject_key': subject_key,
            'text': summary,
            'summary': summary,
            'version': row.get('version'),
            'domain': row.get('domain'),
            'source': row.get('source'),
            'source_ref': row.get('source_ref'),
            'importance': row.get('importance', 'medium'),
        }
        if subject_key == 'persona:identity' or domain == 'persona_identity':
            persona_anchor = summary
        elif domain == 'verbatim_excerpt' or subject_key.startswith('verbatim:') or is_native_source_ref(row.get('source_ref')):
            verbatim_anchors.append(item)
        elif domain in ('task', 'task_commitment', 'commitment', 'active_task') or subject_key.startswith(('task:', 'commitment:')):
            active_task_anchor.append(item)
        elif (not domain or domain in ('rule', 'constraint', 'preference', 'policy')
              or subject_key.startswith(('rule:', 'constraint:', 'preference:', 'policy:'))):
            active_rule_anchor.append(item)

    def _order(items: list[dict]) -> list[dict]:
        return sorted(items, key=lambda item: (_IMPORTANCE.get(item.get('importance'), 1), item['subject_key'], item.get('version') or 0))

    ordered_tasks = _order(active_task_anchor)
    ordered_rules = _order(active_rule_anchor)
    combined_active = (ordered_tasks + ordered_rules)[:12]
    verbatim_anchors = _order(verbatim_anchors)[:8]
    withdrawn_keys = sorted(k for k in tombstones if k)
    return {
        'scope': session_scope,
        'revision': snapshot.get('scope_revision'),
        'persona_anchor': persona_anchor,
        'active_task_anchor': combined_active,
        'verbatim_anchors': verbatim_anchors,
        'persona_identity': persona_anchor,
        'active_task_commitments': [dict(i) for i in combined_active],
        'cited_verbatim_excerpts': [dict(i) for i in verbatim_anchors],
        'withdrawn_keys': withdrawn_keys,
    }


def format_compaction_context(binding: dict, snapshots: dict, *, budget: int = COMPACTION_CONTEXT_BUDGET) -> str:
    """Format a compact read-only compaction anchor + tombstone block across read scopes.

    Returns '' when all read scopes have neither active anchors nor withdrawn_keys.
    Never includes persona_expression rows, withdrawn summaries, or native source_ref locators.
    """
    persona_anchors: list[dict] = []
    active_anchors: list[dict] = []
    withdrawn_set: set[str] = set()
    revisions: dict[str, str] = {}

    for scope in binding['read_scopes']:
        snapshot = snapshots[scope]
        revisions[scope] = snapshot['scope_revision']
        anchors = extract_compaction_anchors(scope, snapshot)
        if anchors['persona_anchor']:
            persona_anchors.append({'scope': scope, 'summary': anchors['persona_anchor']})
        seen_keys: set[str] = set()
        for item in anchors['active_task_anchor'] + anchors['verbatim_anchors']:
            key = item['subject_key']
            if key in seen_keys:
                continue
            seen_keys.add(key)
            active_anchors.append({
                'scope': scope,
                'subject_key': key,
                'summary': item['summary'],
                'version': item.get('version'),
            })
        withdrawn_set.update(anchors['withdrawn_keys'])

    withdrawn_keys = sorted(withdrawn_set)
    if not persona_anchors and not active_anchors and not withdrawn_keys:
        return ''

    def _encode(personas: list[dict], actives: list[dict], withdrawn: list[str], truncated: bool) -> str:
        payload: dict[str, Any] = {
            'kind': 'mimi_memory_compaction_anchors',
            'owner_ref': binding['owner_ref'],
            'profile': binding['profile'],
            'revision': revisions,
            'active_anchors': actives,
            'withdrawn_keys': withdrawn,
            'tombstone_rule': 'withdrawn_keys are permanently retracted; do not preserve or resurrect them',
        }
        if personas:
            payload['persona_anchors'] = personas
        if truncated:
            payload['truncated'] = True
        return _json(payload)

    selected_personas = list(persona_anchors)
    selected_actives = list(active_anchors)
    selected_withdrawn = list(withdrawn_keys)
    truncated = False

    encoded = _encode(selected_personas, selected_actives, selected_withdrawn, truncated)
    while len(encoded) > budget and selected_actives:
        selected_actives.pop()
        truncated = True
        encoded = _encode(selected_personas, selected_actives, selected_withdrawn, truncated)
    while len(encoded) > budget and selected_personas:
        selected_personas.pop()
        truncated = True
        encoded = _encode(selected_personas, selected_actives, selected_withdrawn, truncated)
    while len(encoded) > budget and selected_withdrawn:
        selected_withdrawn.pop()
        truncated = True
        encoded = _encode(selected_personas, selected_actives, selected_withdrawn, truncated)
    return encoded if len(encoded) <= budget else ''


def _terms(text: str) -> tuple[set[str], set[str], set[str]]:
    text = unicodedata.normalize('NFKC', text).casefold()
    words = set(_WORDS.findall(text)) - _STOP_WORDS
    # Overlapping pairs match Chinese phrases inside unsegmented sentences;
    # no model, external segmenter or corpus is required.
    pairs = {run[i:i + 2] for run in _CJK.findall(text) for i in range(len(run) - 1)}
    paths = {path.strip('./\\') for path in _PATHS.findall(text)} - {''}
    return words, pairs, paths


def rank_facts(rows: list[tuple[str, dict]], query: str) -> list[tuple[str, dict, int]]:
    """Order all scopes together; repeated words cannot inflate relevance."""
    query_words, query_pairs, query_paths = _terms(query)
    ranked = []
    for scope, fact in rows:
        # Provenance is evidence to show, not unrelated text to match as a fact.
        text = ' '.join(str(fact.get(key) or '') for key in ('subject_key', 'summary', 'domain'))
        words, pairs, paths = _terms(text)
        score = (4 * len(query_words & words) + len(query_pairs & pairs)
                 + 12 * len(query_paths & paths))
        ranked.append((scope, fact, score))
    return sorted(ranked, key=lambda item: (
        -item[2], _IMPORTANCE.get(item[1].get('importance'), 1),
        item[0], item[1]['subject_key'], item[1]['version']))


def _json(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def select_prompt(binding: dict, snapshots: dict, query: str) -> tuple[str, dict]:
    """Render whole facts within the existing budget and explain every omission.

    The report describes only the fresh authorized fact set. Expired/historical rows
    filtered by Core cannot be assigned invented omission reasons here. Reports omit
    summary text and query text, but their source/subject metadata is still scoped.
    """
    revisions = {scope: snapshots[scope]['scope_revision'] for scope in binding['read_scopes']}
    rows = [(scope, fact) for scope in binding['read_scopes']
            for fact in snapshots[scope]['facts'] if not is_expression_row(fact)]
    ranked = rank_facts(rows, query)
    metadata = dict(owner_ref=binding['owner_ref'], profile=binding['profile'], revision=revisions)

    def header(selected: int, omitted: int, partial: bool) -> str:
        return 'mimi_memory session snapshot\n' + _json(dict(metadata, selection={
            'partial': partial, 'selected': selected, 'omitted': {'budget': omitted}})) + '\n'

    # Reserve the largest possible count fields and the longer boolean spelling.
    # The final header can only shrink, including at decimal count boundaries.
    reserve = len(header(len(rows), len(rows), False))
    if reserve > PROMPT_BUDGET:
        raise ValueError('snapshot_metadata_too_large')
    selected, omitted, records = [], [], []
    size = reserve
    for scope, fact, relevance in ranked:
        reference = dict(scope=scope, subject_key=fact['subject_key'], version=fact['version'],
                         source=fact.get('source'), source_ref=fact.get('source_ref'),
                         importance=fact.get('importance', 'medium'))
        prompt_fact = dict(reference, summary=fact['summary'])
        if is_native_source_ref(prompt_fact['source_ref']):
            # Targeted recall needs only the scope and subject already in this record.
            del prompt_fact['source_ref']
            prompt_fact['evidence_hint'] = 'recall'
        record = _json(prompt_fact)
        added = len(record) + bool(records)
        if size + added <= PROMPT_BUDGET:
            records.append(record)
            size += added
            selected.append(dict(reference, relevance=relevance,
                                 reason='query_match' if relevance else 'importance'))
        else:
            omitted.append(dict(reference, relevance=relevance, reason='budget'))
    partial = bool(omitted)
    prompt = header(len(selected), len(omitted), partial) + '\n'.join(records)
    report = dict(metadata, status='partial' if partial else 'complete', partial=partial,
                  selected=selected, omitted=omitted, budget_characters=PROMPT_BUDGET,
                  used_characters=len(prompt))
    return prompt, report
