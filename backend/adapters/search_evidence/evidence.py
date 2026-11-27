"""Source-preserving evidence packs, using capability/v1 without a second store."""
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
import hashlib
import json
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from adapters.capability_contracts import CapabilityResult, EvidenceItem, EvidencePack, MaterialRef
from adapters.public_research.evidence import public_url
from .ranking import authorized

_READ_RANGE_FIELDS = frozenset(('start_block', 'end_block', 'total_blocks', 'returned_chars', 'total_chars', 'truncated'))
_RETRACTION_GAP_CODES = frozenset(('source_retracted', 'source_not_found'))


def _parse_ts(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def _relation_targets(value):
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    if isinstance(value, (list, tuple)):
        return [v.strip() for v in value if isinstance(v, str) and v.strip()]
    return []


def _extract_read_range(raw):
    if not isinstance(raw, Mapping) or not (_READ_RANGE_FIELDS <= set(raw)):
        return None
    rr = {k: raw[k] for k in ('start_block', 'end_block', 'total_blocks', 'returned_chars', 'total_chars', 'truncated')}
    if (any(type(rr[k]) is not int or rr[k] < 0 for k in ('start_block', 'end_block', 'total_blocks', 'returned_chars', 'total_chars'))
            or type(rr['truncated']) is not bool):
        return None
    return rr


def _item_status_flags(item, *, retracted_gap_by_url=None, keep_params=()):
    is_retracted = False
    is_superseded = False
    for ref in item.derivation_refs:
        if isinstance(ref, Mapping):
            kind = ref.get('kind')
            if kind == 'retracted_by':
                is_retracted = True
            elif kind == 'superseded_by':
                is_superseded = True
    if not is_retracted and retracted_gap_by_url:
        item_url = item.material_ref.source_ref.get('url')
        if isinstance(item_url, str):
            try:
                canon = canonical_url(item_url, keep_params=keep_params)
            except ValueError:
                canon = None
            if canon in retracted_gap_by_url:
                item_ts = _parse_ts(item.retrieved_at) or _parse_ts(item.material_ref.fetched_at)
                for gap_entry in retracted_gap_by_url[canon]:
                    gap_ts = gap_entry.get('ts')
                    if item_ts is None or gap_ts is None or gap_ts >= item_ts:
                        is_retracted = True
                        break
    return is_retracted, is_superseded


def _collect_retraction_gaps(gaps, *, keep_params=()):
    by_url = {}
    for gap in gaps:
        if not isinstance(gap, Mapping):
            continue
        code = gap.get('code')
        if code not in _RETRACTION_GAP_CODES:
            continue
        gap_url = (gap.get('source_ref') or {}).get('url') if isinstance(gap.get('source_ref'), Mapping) else None
        if not isinstance(gap_url, str):
            continue
        try:
            canon = canonical_url(gap_url, keep_params=keep_params)
        except ValueError:
            continue
        by_url.setdefault(canon, []).append({
            'code': code,
            'canonical_url': canon,
            'retrieved_at': gap.get('retrieved_at') if isinstance(gap.get('retrieved_at'), str) else None,
            'ts': _parse_ts(gap.get('retrieved_at')),
        })
    return by_url


def evidence_pack_validity(pack, *, keep_params=()):
    """Compute pack-level revision/retraction validity state from an EvidencePack."""
    if isinstance(pack, Mapping):
        pack = EvidencePack.from_dict(dict(pack))
    elif not isinstance(pack, EvidencePack):
        raise ValueError('invalid_evidence_pack')
    retracted_gaps = _collect_retraction_gaps(pack.missing_items, keep_params=keep_params)
    active_revs, superseded_revs, retracted_revs, retracted_urls = set(), set(), set(), set(retracted_gaps)
    for item in pack.items:
        rev = item.material_ref.revision
        is_ret, is_sup = _item_status_flags(item, retracted_gap_by_url=retracted_gaps, keep_params=keep_params)
        item_url = item.material_ref.source_ref.get('url')
        canon = None
        if isinstance(item_url, str):
            try:
                canon = canonical_url(item_url, keep_params=keep_params)
            except ValueError:
                canon = None
        if is_ret:
            if rev:
                retracted_revs.add(rev)
            if canon:
                retracted_urls.add(canon)
        elif is_sup:
            if rev:
                superseded_revs.add(rev)
        else:
            if rev:
                active_revs.add(rev)
    if retracted_revs or retracted_urls:
        state = 'retracted' if not active_revs else 'has_retracted'
    elif pack.conflicts:
        state = 'conflicted'
    elif superseded_revs:
        state = 'superseded' if not active_revs else 'has_superseded'
    elif active_revs:
        state = 'active'
    else:
        state = 'empty'
    return {
        'status': state,
        'active_revisions': sorted(active_revs),
        'superseded_revisions': sorted(superseded_revs),
        'retracted_revisions': sorted(retracted_revs),
        'retracted_urls': sorted(retracted_urls),
    }


def canonical_url(url, *, keep_params=()):
    """Drop known tracking only; unknown/content parameters remain intact."""
    if not public_url(url) or any(ord(c) < 32 for c in url):
        raise ValueError('unsafe_url')
    parts = urlsplit(url)
    keep = set(keep_params)
    pairs = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if k in keep or not (k.lower().startswith('utm_')
                                  or k.lower() in ('fbclid', 'gclid', 'msclkid', 'dclid'))]
    host = parts.hostname.lower().rstrip('.')
    if ':' in host:
        host = '[' + host + ']'
    port = parts.port
    if port is not None and not ((parts.scheme.lower() == 'https' and port == 443)
                                 or (parts.scheme.lower() == 'http' and port == 80)):
        host += ':' + str(port)
    # Stable sorting by key preserves order of repeated values (which may matter).
    return urlunsplit((parts.scheme.lower(), host, parts.path or '/',
                       urlencode(sorted(pairs, key=lambda pair: pair[0])), ''))


def normalized_text(text):
    return ' '.join(unicodedata.normalize('NFC', text).split())


def content_fingerprint(text):
    return hashlib.sha256(normalized_text(text).encode()).hexdigest()


def source_revision(url, fingerprint):
    return 'web:' + hashlib.sha256((url + '\n' + fingerprint).encode()).hexdigest()


def build_evidence_pack(task_ref, candidates, policy, *, host_ctx) -> EvidencePack:
    """Candidates are trusted S1 rows, S2 read results, or enriched read.data rows.

    Enriched row = read.data + url/access/owner_ref/access_scope and optional
    corrects/revises references. Only successfully read contract items become
    evidence; snippets never do. Same text joins a syndication group while every
    distinct source/locator stays available. Explicit corrections/revisions have
    independent groups. checked_within_scope is a host-reviewed coverage flag,
    never a heuristic based on result count. No persistent revision state here.
    """
    if (not isinstance(host_ctx, Mapping) or host_ctx.get('task_ref') != task_ref
            or not isinstance(host_ctx.get('owner_ref'), str) or not host_ctx['owner_ref'].strip()):
        raise ValueError('trusted_task_owner_required')
    if not isinstance(policy, Mapping) or not isinstance(policy.get('scope'), str) or not policy['scope'].strip():
        raise ValueError('declared_scope_required')
    missing, conflicts, rows, items = [], [], [], []

    def add_gap(gap):
        if isinstance(gap, Mapping) and isinstance(gap.get('source_ref'), Mapping):
            if not authorized(gap['source_ref'], host_ctx):
                gap = {'code': 'access_denied'}
        if gap not in missing:
            missing.append(gap)

    def unpack(value):
        if isinstance(value, CapabilityResult):
            for gap in value.to_dict()['gaps']:
                add_gap(gap)
            data = value.to_dict()['data']
            if isinstance(data, dict):
                if 'candidates' in data:
                    rows.extend(data['candidates'])
                elif 'material_ref' in data:
                    rows.append(data)
            if value.status not in ('ok', 'empty') and not value.gaps:
                missing.append({'code': value.status})
        elif isinstance(value, Mapping):
            rows.append(dict(value))
        else:
            raise ValueError('invalid_candidate')

    if isinstance(candidates, CapabilityResult):
        unpack(candidates)
    else:
        for candidate in candidates:
            unpack(candidate)
    seen = set()
    versions, superseded, retracted = {}, set(), set()
    superseded_by_rev, superseded_by_url = {}, {}
    retracted_by_rev, retracted_by_url = {}, {}
    keep_params = policy.get('keep_params', ())
    read_urls = set()
    for row in rows:
        if row.get('body_read') is True and row.get('items') and authorized(row, host_ctx):
            try:
                read_urls.add(canonical_url(row.get('url') or row['material_ref']['source_ref']['url'],
                                           keep_params=keep_params))
            except (ValueError, KeyError, TypeError):
                pass
    for index, row in enumerate(rows):
        source = row.get('material_ref', {}).get('source_ref', {})
        # Material's private bindings cannot be downgraded by an outer public row.
        acl = source if source.get('access') == 'private' else row
        if not authorized(acl, host_ctx):
            missing.append({'code': 'access_denied', 'candidate_index': index})
            continue
        for gap in row.get('gaps', ()):
            add_gap(gap)
        if row.get('body_read') is not True or not row.get('items') or not isinstance(row.get('text'), str):
            try:
                if canonical_url(row.get('url'), keep_params=keep_params) in read_urls:
                    continue
            except ValueError:
                pass
            missing.append({'code': 'body_unread', 'source_ref': {'url': row.get('url')}})
            continue
        try:
            material = MaterialRef.from_dict(row['material_ref'])
            url = canonical_url(material.source_ref.get('url') or row.get('url'),
                                keep_params=keep_params)
            fingerprint = row.get('content_fingerprint')
            if not isinstance(fingerprint, str) or re.fullmatch('[0-9a-f]{64}', fingerprint) is None:
                raise ValueError('read_fingerprint_required')
            if row.get('body_complete') is True and fingerprint != content_fingerprint(row['text']):
                raise ValueError('body_fingerprint_mismatch')
            if row.get('body_complete') is not True and not row.get('gaps'):
                missing.append({'code': 'body_incomplete', 'candidate_index': index})
            revision = source_revision(url, fingerprint)
            # Do not normalize away the raw snapshot hash or fetched_at.
            material = replace(material, revision=revision)
            relations = [{'kind': kind, 'source_ref': row[kind]}
                         for kind in ('corrects', 'revises', 'retracts') if row.get(kind)]
            independent = bool(relations)
            versions.setdefault(url, set()).add(revision)
            for target in _relation_targets(row.get('revises')):
                superseded.add(target)
                note = {'kind': 'superseded_by', 'revision': revision, 'canonical_url': url}
                superseded_by_rev.setdefault(target, []).append(note)
                try:
                    t_url = canonical_url(target, keep_params=keep_params)
                    superseded_by_url.setdefault(t_url, []).append((revision, note))
                except ValueError:
                    pass
            for target in _relation_targets(row.get('retracts')):
                retracted.add(target)
                note = {'kind': 'retracted_by', 'revision': revision, 'canonical_url': url}
                retracted_by_rev.setdefault(target, []).append(note)
                try:
                    t_url = canonical_url(target, keep_params=keep_params)
                    retracted_by_url.setdefault(t_url, []).append((revision, note))
                except ValueError:
                    pass
            row_read_range = _extract_read_range(row.get('read_range'))
            group = fingerprint if not independent else hashlib.sha256(
                json.dumps([url, revision, relations], sort_keys=True).encode()).hexdigest()
            for raw in row['items']:
                item = raw if isinstance(raw, EvidenceItem) else EvidenceItem.from_dict(raw)
                if item.material_ref.sha256 != material.sha256 or item.material_ref.source_ref != material.source_ref:
                    raise ValueError('item_material_mismatch')
                if item.locator is not None and item.locator not in material.locators:
                    raise ValueError('unobserved_locator')
                identity = json.dumps([url, revision, item.locator and dict(item.locator),
                                       item.excerpt, item.evidence_kind, relations], sort_keys=True)
                if identity in seen:
                    continue
                refs = list(item.to_dict()['derivation_refs'])
                refs.extend(relations)
                refs.append({'kind': 'syndication', 'group_id': group,
                             'canonical_url': url, 'content_fingerprint': fingerprint})
                if row_read_range is not None:
                    rr_ref = {'kind': 'read_range', **row_read_range}
                    if rr_ref not in refs:
                        refs.append(rr_ref)
                new_item = replace(item, evidence_id=hashlib.sha256(identity.encode()).hexdigest(),
                                   material_ref=material, derivation_refs=tuple(refs))
                items.append(new_item)
                seen.add(identity)
        except (ValueError, TypeError, KeyError, AttributeError):
            missing.append({'code': 'invalid_read_evidence', 'candidate_index': index})

    # Annotate superseded and retracted items cleanly (including URL-level 410/404 gaps).
    retraction_gaps = _collect_retraction_gaps(missing, keep_params=keep_params)
    annotated_items = []
    for item in items:
        refs = list(item.to_dict()['derivation_refs'])
        rev = item.material_ref.revision
        item_url = item.material_ref.source_ref.get('url')
        try:
            canon = canonical_url(item_url, keep_params=keep_params) if isinstance(item_url, str) else None
        except ValueError:
            canon = None
        for note in superseded_by_rev.get(rev, ()):
            if note not in refs:
                refs.append(note)
        if canon in superseded_by_url:
            for actor_rev, note in superseded_by_url[canon]:
                if actor_rev != rev:
                    superseded.add(rev)
                    if note not in refs:
                        refs.append(note)
        for note in retracted_by_rev.get(rev, ()):
            if note not in refs:
                refs.append(note)
        if canon in retracted_by_url:
            for actor_rev, note in retracted_by_url[canon]:
                if actor_rev != rev:
                    retracted.add(rev)
                    if note not in refs:
                        refs.append(note)
        if canon in retraction_gaps:
            item_ts = _parse_ts(item.retrieved_at) or _parse_ts(item.material_ref.fetched_at)
            for gap_entry in retraction_gaps[canon]:
                gap_ts = gap_entry.get('ts')
                if item_ts is None or gap_ts is None or gap_ts >= item_ts:
                    retracted.add(rev)
                    note = {
                        'kind': 'retracted_by',
                        'code': gap_entry['code'],
                        'canonical_url': canon,
                    }
                    if gap_entry.get('retrieved_at'):
                        note['retrieved_at'] = gap_entry['retrieved_at']
                    if note not in refs:
                        refs.append(note)
        annotated_items.append(replace(item, derivation_refs=tuple(refs)))
    items = annotated_items

    conflicts.extend(policy.get('conflicts', ()))
    for url, revisions in versions.items():
        if len(revisions - superseded - retracted) > 1:
            conflicts.append({'code': 'multiple_source_revisions', 'canonical_url': url,
                              'revisions': sorted(revisions)})
    status = ('partial' if missing or conflicts else
              'complete' if policy.get('checked_within_scope') is True else 'unknown')
    return EvidencePack(task_ref, tuple(items), tuple(conflicts), tuple(missing),
                        {'status': status, 'scope': policy['scope']}, host_ctx.get('as_of'))


def assess_citation_readback(pack, *, url=None, quote=None, keep_params=()):
    """Verify citations and optional verbatim quotes strictly against an EvidencePack.

    Returns evidence strength matched to actual readback coverage:
    - 'verified_full': active body-read evidence item(s) match (and quote matches if given),
      zero conflicts/missing items, and coverage.status == 'complete'.
    - 'verified_partial': active body-read evidence item(s) match (and quote matches if given),
      but coverage is partial/unknown or gaps exist.
    - 'superseded': matching item(s) exist, but all matching items have been superseded by a newer revision.
    - 'retracted': matching item(s) exist, but all matching items have been retracted/removed.
    - 'conflicted': matching active item(s) exist, but source revision conflicts affect the pack/URL.
    - 'snippet_only': no verified read item matches, only body_unread/discovery gap exists.
    - 'unverified': no verified read item or quote match supports the assertion.
    """
    if isinstance(pack, Mapping):
        pack = EvidencePack.from_dict(dict(pack))
    elif not isinstance(pack, EvidencePack):
        raise ValueError('invalid_evidence_pack')

    target_url = canonical_url(url, keep_params=keep_params) if url is not None else None
    norm_quote = normalized_text(quote) if isinstance(quote, str) and quote.strip() else None
    if quote is not None and norm_quote is None:
        raise ValueError('invalid_quote')

    retraction_gaps = _collect_retraction_gaps(pack.missing_items, keep_params=keep_params)
    matching_items = []
    for item in pack.items:
        item_url = item.material_ref.source_ref.get('url')
        if target_url is not None:
            try:
                if canonical_url(item_url, keep_params=keep_params) != target_url:
                    continue
            except ValueError:
                continue
        if norm_quote is not None and norm_quote not in normalized_text(item.excerpt):
            continue
        matching_items.append(item)

    active_items, superseded_items, retracted_items = [], [], []
    for item in matching_items:
        is_ret, is_sup = _item_status_flags(item, retracted_gap_by_url=retraction_gaps, keep_params=keep_params)
        if is_ret:
            retracted_items.append(item)
        elif is_sup:
            superseded_items.append(item)
        else:
            active_items.append(item)

    relevant_conflicts = [
        c for c in pack.conflicts
        if target_url is None or c.get('canonical_url') in (None, target_url)
    ]
    unread_for_target = False
    for gap in pack.missing_items:
        if gap.get('code') != 'body_unread':
            continue
        if target_url is None:
            unread_for_target = True
            break
        gap_url = (gap.get('source_ref') or {}).get('url')
        if gap_url:
            try:
                if canonical_url(gap_url, keep_params=keep_params) == target_url:
                    unread_for_target = True
                    break
            except ValueError:
                pass

    coverage_status = pack.coverage.get('status', 'unknown')
    if not matching_items:
        strength = 'snippet_only' if (unread_for_target and norm_quote is None) else 'unverified'
        verdict_items = []
    elif not active_items:
        if retracted_items:
            strength = 'retracted'
            verdict_items = retracted_items
        else:
            strength = 'superseded'
            verdict_items = superseded_items
    elif relevant_conflicts:
        strength = 'conflicted'
        verdict_items = active_items
    elif coverage_status == 'complete' and not pack.missing_items and not pack.conflicts:
        strength = 'verified_full'
        verdict_items = active_items
    else:
        strength = 'verified_partial'
        verdict_items = active_items

    matched_revisions = sorted({
        item.material_ref.revision
        for item in verdict_items
        if isinstance(item.material_ref.revision, str) and item.material_ref.revision
    })
    read_ranges = []
    seen_ranges = set()
    for item in verdict_items:
        found_rr = False
        for ref in item.derivation_refs:
            if isinstance(ref, Mapping) and ref.get('kind') == 'read_range':
                rr = _extract_read_range(ref)
                if rr is not None:
                    found_rr = True
                    key = json.dumps(rr, sort_keys=True)
                    if key not in seen_ranges:
                        seen_ranges.add(key)
                        read_ranges.append(rr)
        if not found_rr and item.material_ref.locators:
            total = len(item.material_ref.locators)
            rr = {
                'start_block': 0,
                'end_block': total,
                'total_blocks': total,
                'returned_chars': len(item.excerpt or ''),
                'total_chars': len(item.excerpt or ''),
                'truncated': coverage_status != 'complete',
            }
            key = json.dumps(rr, sort_keys=True)
            if key not in seen_ranges:
                seen_ranges.add(key)
                read_ranges.append(rr)

    return {
        'strength': strength,
        'verified': strength in ('verified_full', 'verified_partial'),
        'citation_urls': sorted({
            item.material_ref.source_ref.get('url')
            for item in verdict_items
            if isinstance(item.material_ref.source_ref.get('url'), str)
        }),
        'matched_locators': [dict(item.locator) for item in verdict_items if item.locator is not None],
        'matched_revisions': matched_revisions,
        'read_ranges': read_ranges,
        'validity': evidence_pack_validity(pack, keep_params=keep_params),
        'coverage_status': coverage_status,
        'gaps': list(pack.missing_items),
        'conflicts': list(relevant_conflicts),
    }


def bind_evidence_pack_refs(pack, *, scope, registry=None):
    """Bind verified EvidencePack items into scoped `evd:` / `src:` refs.

    Verified/extracted body-read items receive `evd:<12hex>` claim citations;
    superseded/retracted items receive `claim_support='superseded'|'retracted'`
    (never `verified_full`); `body_unread` gaps remain `discovered` `src:<12hex>`
    candidates and are NEVER promoted to verified evidence refs.
    """
    from .ref_binding import ScopedRefRegistry, _DEFAULT_REGISTRY

    if isinstance(pack, Mapping):
        pack = EvidencePack.from_dict(dict(pack))
    elif not isinstance(pack, EvidencePack):
        raise ValueError('invalid_evidence_pack')

    target = _DEFAULT_REGISTRY if registry is None else registry
    if not isinstance(target, ScopedRefRegistry):
        raise ValueError('invalid_ref_registry')

    conflicted_urls = {
        c.get('canonical_url') for c in pack.conflicts
        if isinstance(c, Mapping) and isinstance(c.get('canonical_url'), str)
    }
    retraction_gaps = _collect_retraction_gaps(pack.missing_items)
    coverage_status = pack.coverage.get('status', 'unknown')

    evidence_refs = []
    source_refs = []
    seen_sources = set()
    for item in pack.items:
        item_url = item.material_ref.source_ref.get('url')
        try:
            canon = canonical_url(item_url) if isinstance(item_url, str) else None
        except ValueError:
            canon = None
        is_ret, is_sup = _item_status_flags(item, retracted_gap_by_url=retraction_gaps)
        is_conflicted = canon in conflicted_urls
        if is_ret:
            depth = 'extracted'
            support = 'retracted'
        elif is_sup:
            depth = 'extracted'
            support = 'superseded'
        elif is_conflicted:
            depth = 'extracted'
            support = 'conflicted'
        elif coverage_status == 'complete' and not pack.missing_items and not pack.conflicts:
            depth = 'verified'
            support = 'verified_full'
        else:
            depth = 'verified'
            support = 'verified_partial'
        ev_rec = target.issue_evidence_ref(item, scope=scope, read_depth=depth, claim_support=support)
        evidence_refs.append(ev_rec)
        if ev_rec['source_ref'] not in seen_sources:
            seen_sources.add(ev_rec['source_ref'])
            src_rec = target.resolve_ref(ev_rec['source_ref'], scope=scope)
            if src_rec is not None:
                source_refs.append(src_rec)

    candidate_refs = []
    for gap in pack.missing_items:
        if not isinstance(gap, Mapping) or gap.get('code') != 'body_unread':
            continue
        gap_url = (gap.get('source_ref') or {}).get('url')
        if not isinstance(gap_url, str):
            continue
        try:
            cand_rec = target.issue_source_ref(
                {'source_url': gap_url, 'provider': 'evidence_gap'},
                scope=scope,
                read_depth='discovered',
            )
            if cand_rec['ref'] not in seen_sources:
                candidate_refs.append(cand_rec)
        except ValueError:
            continue

    return {
        'evidence_refs': evidence_refs,
        'source_refs': source_refs,
        'candidate_refs': candidate_refs,
        'coverage': dict(pack.coverage),
        'validity': evidence_pack_validity(pack),
    }
