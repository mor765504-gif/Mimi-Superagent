"""Deterministic selection from current Core facts; no I/O or durable state.

Lexical scores are ranking signals, not confidence in a fact. Core alone decides
whether a fact is current. A budget omission never closes or evicts its row.
"""
from __future__ import annotations

import json
import re
import unicodedata


PROMPT_BUDGET = 2000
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
    rows = [(scope, fact) for scope in binding['read_scopes'] for fact in snapshots[scope]['facts']]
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
