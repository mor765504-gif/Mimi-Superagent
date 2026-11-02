"""Explainable local fusion. Host grants are checked before any scorer sees data."""
from collections.abc import Mapping
from datetime import datetime
from urllib.parse import urlsplit
import math
import re


def _material_source(candidate):
    material = candidate.get('material_ref')
    if isinstance(material, Mapping):
        return material.get('source_ref', {})
    return getattr(material, 'source_ref', {})


def authorized(candidate, host_ctx):
    """Input is a trusted adapter/index row, never a model grant.

    S1 rows without an access field are public by its candidate-only contract.
    Private index rows must carry owner_ref and access_scope explicitly.
    """
    if not isinstance(candidate, Mapping) or not isinstance(host_ctx, Mapping):
        return False
    if not isinstance(host_ctx.get('owner_ref'), str) or not host_ctx['owner_ref'].strip():
        return False
    nested = _material_source(candidate)
    if nested.get('access', 'public') != 'public' and not authorized(nested, host_ctx):
        return False
    access = candidate.get('access', 'public')
    if access == 'private':
        return (candidate.get('owner_ref') == host_ctx['owner_ref']
                and isinstance(candidate.get('access_scope'), str)
                and candidate['access_scope'] in host_ctx.get('allowed_access_scopes', ()))
    return access == 'public'


def _terms(text):
    return re.findall(r'\w+', str(text or '').casefold())


def _date(value):
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return parsed if parsed.utcoffset() is not None else None
    except (ValueError, AttributeError, TypeError):
        return None


def rank_candidates(query, candidates, *, host_ctx, policy=None,
                    embedding=None, reranker=None):
    """Return [{candidate, score, components, contributions, plugin_gaps}].

    Optional synchronous plugins: (query, authorized_rows) -> scores in [0,1].
    They require host allow_external_ranking for private queries/rows. Missing,
    failed or malformed plugins leave the local score intact. Nothing in this
    module calls an external service or resolves a credential.
    """
    policy = policy or {}
    rows = [dict(row) for row in candidates if authorized(row, host_ctx)]
    terms = set(_terms(query))
    now = _date(host_ctx.get('as_of'))
    authority = policy.get('authority_by_domain', {})
    weights = dict(structure=0.3, fulltext=0.4, authority=0.2, freshness=0.1,
                   embedding=0.1, reranker=0.1)
    weights.update(policy.get('weights', {}))
    if any(k not in ('structure', 'fulltext', 'authority', 'freshness', 'embedding', 'reranker')
           or type(v) not in (int, float) or not math.isfinite(v) or v < 0
           for k, v in weights.items()):
        raise ValueError('invalid_ranking_weights')
    components = []
    for row in rows:
        structure = set(_terms(row.get('title'))) | set(_terms(row.get('headings')))
        text = _terms(row.get('text') or row.get('snippet'))
        count = sum(t in terms for t in text)
        domain = urlsplit(row.get('url', '')).hostname
        auth = authority.get(domain, 0)
        if type(auth) not in (int, float) or not math.isfinite(auth) or not 0 <= auth <= 1:
            raise ValueError('invalid_source_authority')
        # Never use retrieved_at as the age of a publication/effective rule.
        date = _date(row.get('published_at'))
        age = (now - date).total_seconds() / 86400 if now and date else None
        fresh = 1 / (1 + age / 365) if age is not None and age >= 0 else 0
        components.append(dict(structure=len(terms & structure) / max(len(terms), 1),
                               fulltext=count / (count + 1), authority=auth,
                               freshness=fresh, embedding=0., reranker=0.))
    gaps = []
    private = (host_ctx.get('query_access') == 'private'
               or host_ctx.get('scope', {}).get('access') == 'private'
               or any(r.get('access') == 'private'
                      or _material_source(r).get('access') == 'private' for r in rows))
    for name, plugin in (('embedding', embedding), ('reranker', reranker)):
        if plugin is None or not rows:
            continue
        if private and host_ctx.get('allow_external_ranking') is not True:
            gaps.append(name + '_not_authorized')
            continue
        try:
            scores = plugin(query, [dict(row) for row in rows])
            if (not isinstance(scores, (list, tuple)) or len(scores) != len(rows)
                    or any(type(s) not in (int, float) or not math.isfinite(s) or not 0 <= s <= 1 for s in scores)):
                raise ValueError('invalid_plugin_scores')
            for comp, score in zip(components, scores):
                comp[name] = score
        except Exception:
            gaps.append(name + '_unavailable')
    ranked = []
    for row, comp in zip(rows, components):
        contributions = {name: value * weights[name] for name, value in comp.items()}
        ranked.append(dict(candidate=row, score=sum(contributions.values()), components=comp,
                           contributions=contributions, plugin_gaps=list(gaps)))
    return sorted(ranked, key=lambda row: -row['score'])
