"""Tool/event projection and message-metadata recovery for VNext16 media evidence.

Binds native Hermes web/search/image tool outputs into host-issued scoped refs
(`src:<12hex>`, `img:<12hex>`, `evd:<12hex>`), projects canonical `mimi-ui/1`
events, and persists/restores selected bindings inside existing native
`messages.display_metadata['mimi_media_evidence_v1']` (zero second SQLite DB,
zero Core schema rewrite).
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from datetime import datetime, timezone
import importlib
import json
import re
from typing import Any

from adapters.search_evidence.evidence import bind_evidence_pack_refs
from adapters.search_evidence.ref_binding import (
    BINDING_SCHEMA_VERSION,
    RefScope,
    ScopedRefRegistry,
    normalize_scope,
    parse_ref_id,
)

META_KEY = BINDING_SCHEMA_VERSION  # 'mimi_media_evidence_v1'
UI_CONTRACT = 'mimi-ui/1'

_SCOPED_TOKEN_RE = re.compile(r'(?<![A-Za-z0-9_-])((?:src|img|evd):[0-9a-f]{12})(?![A-Za-z0-9_-])')
_LOOSE_REF_TOKEN_RE = re.compile(r'(?<![A-Za-z0-9_-])((?:src|img|evd):[A-Za-z0-9_-]{4,64})(?![A-Za-z0-9_-])')

_WEB_SEARCH_TOOLS = frozenset(('web_search', 'search_sources'))
_WEB_EXTRACT_TOOLS = frozenset(('web_extract', 'read_source'))
_IMAGE_SEARCH_TOOLS = frozenset(('image_search',))
_EVIDENCE_BUILD_TOOLS = frozenset(('build_evidence',))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical_tool_name(tool_name: str) -> str:
    if not isinstance(tool_name, str):
        return ''
    name = tool_name.strip()
    for prefix in ('mcp__search-evidence__', 'mcp__search_evidence__', 'mimi_media_evidence__'):
        if name.startswith(prefix):
            return name[len(prefix):]
    return name


def _lazy_extract_page_images():
    try:
        mod = importlib.import_module('adapters.search_evidence.providers.page_images')
        return getattr(mod, 'extract_page_images', None)
    except ImportError:
        return None


def _parse_tool_payload(result: Any) -> tuple[Any, bool]:
    """Return `(parsed_obj, was_json_string)` without raising on raw text."""
    if isinstance(result, Mapping):
        return deepcopy(dict(result)), False
    if isinstance(result, str):
        stripped = result.strip()
        if stripped.startswith('{') or stripped.startswith('['):
            try:
                parsed = json.loads(stripped)
                if isinstance(parsed, (dict, list)):
                    return parsed, True
            except (ValueError, TypeError):
                pass
    return result, False


def _unwrap_capability_data(payload: Any) -> Mapping[str, Any] | None:
    if not isinstance(payload, Mapping):
        return None
    data = payload.get('data')
    if isinstance(data, Mapping):
        cap = data.get('capability_result')
        if isinstance(cap, Mapping) and isinstance(cap.get('data'), Mapping):
            return cap['data']
        return data
    cap = payload.get('capability_result')
    if isinstance(cap, Mapping) and isinstance(cap.get('data'), Mapping):
        return cap['data']
    return payload


def extract_referenced_refs(text: str) -> dict[str, list[str]]:
    """Extract canonical and malformed ref tokens mentioned in assistant output."""
    if not isinstance(text, str) or not text:
        return {'canonical': [], 'malformed': []}
    canonical: list[str] = []
    malformed: list[str] = []
    seen_canon: set[str] = set()
    seen_bad: set[str] = set()
    for match in _LOOSE_REF_TOKEN_RE.finditer(text):
        token = match.group(1)
        if parse_ref_id(token) is not None:
            if token not in seen_canon:
                seen_canon.add(token)
                canonical.append(token)
        else:
            if token not in seen_bad:
                seen_bad.add(token)
                malformed.append(token)
    return {'canonical': canonical, 'malformed': malformed}


class MediaEvidenceProjector:
    """Binds tool results -> scoped refs -> `mimi-ui/1` events & message metadata."""

    def __init__(
        self,
        registry: ScopedRefRegistry | None = None,
        *,
        hmac_key: bytes | None = None,
        current_authority: Callable[[RefScope], bool] | None = None,
        material_exists: Callable[[Any], bool] | None = None,
        site_icon_resolver: Any | None = None,
    ) -> None:
        self.registry = registry if registry is not None else ScopedRefRegistry(
            hmac_key=hmac_key,
            current_authority=current_authority,
            material_exists=material_exists,
        )
        self.site_icon_resolver = site_icon_resolver

    def _enrich_source_presentation(self, rec: Mapping[str, Any], scope: RefScope) -> dict[str, Any]:
        out = dict(rec)
        if self.site_icon_resolver is None or out.get('kind') != 'source':
            return out
        ref_id = out.get('ref')
        if not isinstance(ref_id, str) or not ref_id:
            return out
        try:
            pres = None
            if callable(getattr(self.site_icon_resolver, 'for_presentation', None)):
                pres = self.site_icon_resolver.for_presentation(ref_id, scope=scope)
            elif callable(getattr(self.site_icon_resolver, 'resolve', None)):
                pres = self.site_icon_resolver.resolve(ref_id, scope=scope)
            if isinstance(pres, Mapping):
                if isinstance(pres.get('favicon_host'), str) and pres['favicon_host']:
                    out['favicon_host'] = pres['favicon_host']
                if isinstance(pres.get('cached_favicon_url'), str) and pres['cached_favicon_url']:
                    out['cached_favicon_url'] = pres['cached_favicon_url']
        except Exception:
            pass
        return out

    def _bind_web_search_items(self, payload: Any, scope: RefScope, *, query: str = '') -> list[dict[str, Any]]:
        inner = _unwrap_capability_data(payload)
        rows: list[Mapping[str, Any]] = []
        if isinstance(inner, Mapping):
            for key in ('candidates', 'results', 'items', 'sources'):
                raw = inner.get(key)
                if isinstance(raw, list):
                    rows = [r for r in raw if isinstance(r, Mapping)]
                    if rows:
                        break
        elif isinstance(payload, list):
            rows = [r for r in payload if isinstance(r, Mapping)]

        issued: list[dict[str, Any]] = []
        for idx, row in enumerate(rows, 1):
            url = row.get('source_url') or row.get('url') or row.get('link')
            if not isinstance(url, str) or not url.strip():
                continue
            snippet = row.get('snippet') or row.get('description') or row.get('content') or ''
            depth = 'snippet' if isinstance(snippet, str) and snippet.strip() else 'discovered'
            try:
                rec = self.registry.issue_source_ref(
                    {
                        'source_url': url,
                        'title': row.get('title') or '',
                        'snippet': snippet if isinstance(snippet, str) else '',
                        'provider': row.get('provider') or 'web_search',
                        'engine': row.get('engine'),
                        'query': row.get('query') or query,
                        'provider_rank': row.get('provider_rank', row.get('rank', idx)),
                        'retrieved_at': row.get('retrieved_at') or row.get('observed_at'),
                        'occurrences': row.get('occurrences'),
                    },
                    scope=scope,
                    read_depth=depth,
                )
                issued.append(rec)
            except ValueError:
                continue
        return issued

    def _extract_unavailable_gaps(self, payload: Any, inner: Any) -> list[Mapping[str, Any]]:
        collected: list[Mapping[str, Any]] = []
        candidates = []
        if isinstance(inner, Mapping):
            candidates.append(inner.get('gaps'))
        if isinstance(payload, Mapping):
            candidates.append(payload.get('gaps'))
            candidates.append(payload.get('coverage_gaps'))
            err = payload.get('error')
            if isinstance(err, Mapping):
                cap = err.get('capability_result')
                if isinstance(cap, Mapping):
                    candidates.append(cap.get('gaps'))
        for raw_list in candidates:
            if isinstance(raw_list, (list, tuple)):
                for entry in raw_list:
                    if isinstance(entry, Mapping):
                        collected.append(entry)
        return collected

    def _error_reason_for_page(self, page: Mapping[str, Any]) -> str | None:
        status_code = page.get('status_code')
        raw_err = page.get('error')
        err_text = ''
        if isinstance(raw_err, str):
            err_text = raw_err.strip()
        elif isinstance(raw_err, Mapping):
            err_text = str(raw_err.get('code') or raw_err.get('message') or 'remote_fetch_failed').strip()
        if status_code == 410 or (err_text and '410' in err_text):
            return 'source_retracted'
        if status_code == 404 or (err_text and '404' in err_text):
            return 'source_not_found'
        if type(status_code) is int and status_code >= 400:
            return f'http_{status_code}'
        if err_text:
            return err_text[:128]
        return None

    def _bind_web_extract_items(self, payload: Any, scope: RefScope, *, query: str = '') -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        inner = _unwrap_capability_data(payload)
        pages: list[Mapping[str, Any]] = []
        if isinstance(inner, Mapping):
            if isinstance(inner.get('results'), list):
                pages = [r for r in inner['results'] if isinstance(r, Mapping)]
            elif isinstance(inner.get('pages'), list):
                pages = [r for r in inner['pages'] if isinstance(r, Mapping)]
            elif inner.get('url') or inner.get('source_url') or inner.get('material_ref'):
                pages = [inner]
        elif isinstance(payload, list):
            pages = [r for r in payload if isinstance(r, Mapping)]

        src_refs: list[dict[str, Any]] = []
        seen_src_refs: set[str] = set()
        img_refs: list[dict[str, Any]] = []
        evd_refs: list[dict[str, Any]] = []
        extract_imgs = _lazy_extract_page_images()

        def _append_src(rec: dict[str, Any]) -> None:
            if rec['ref'] in seen_src_refs:
                for i, existing in enumerate(src_refs):
                    if existing['ref'] == rec['ref']:
                        src_refs[i] = rec
                        return
            else:
                seen_src_refs.add(rec['ref'])
                src_refs.append(rec)

        for page in pages:
            page_url = page.get('url') or page.get('source_url')
            if not page_url and isinstance(page.get('material_ref'), Mapping):
                page_url = (page['material_ref'].get('source_ref') or {}).get('url')
            if not isinstance(page_url, str) or not page_url.strip():
                continue

            has_body = (
                page.get('body_read') is True
                or (isinstance(page.get('text'), str) and bool(page['text'].strip()))
                or (isinstance(page.get('content'), str) and bool(page['content'].strip()))
                or (isinstance(page.get('markdown'), str) and bool(page['markdown'].strip()))
            )
            err_reason = self._error_reason_for_page(page)
            page_retrieved_at = (
                page.get('retrieved_at')
                or page.get('fetched_at')
                or ((page.get('material_ref') or {}).get('fetched_at')
                    if isinstance(page.get('material_ref'), Mapping) else None)
            )
            if err_reason is not None and (not has_body or page.get('status_code') in (404, 410)):
                try:
                    base_rec = self.registry.issue_source_ref(
                        {
                            'source_url': page_url,
                            'provider': page.get('provider') or 'web_extract',
                            'retrieved_at': page_retrieved_at,
                        },
                        scope=scope,
                        read_depth='discovered',
                    )
                    unavail = self.registry.mark_remote_unavailable(
                        base_rec['ref'],
                        scope=scope,
                        reason=err_reason,
                    )
                    _append_src(unavail if unavail is not None else base_rec)
                except ValueError:
                    pass
                continue

            depth = 'extracted' if has_body else 'discovered'
            try:
                src_rec = self.registry.issue_source_ref(
                    {
                        'source_url': page_url,
                        'title': page.get('title') or '',
                        'snippet': (page.get('text') or page.get('content') or page.get('markdown') or '')[:1000]
                        if isinstance(page.get('text') or page.get('content') or page.get('markdown'), str) else '',
                        'provider': page.get('provider') or 'web_extract',
                        'body_read': has_body,
                        'content_fingerprint': page.get('content_fingerprint'),
                        'revision': (page.get('material_ref') or {}).get('revision')
                        if isinstance(page.get('material_ref'), Mapping) else page.get('revision'),
                        'material_ref': page.get('material_ref'),
                        'retrieved_at': page_retrieved_at,
                    },
                    scope=scope,
                    read_depth=depth,
                )
                _append_src(src_rec)
            except ValueError:
                continue

            # Bind located EvidenceItems if present (e.g., from read_source).
            raw_items = page.get('items')
            if isinstance(raw_items, list):
                for item in raw_items:
                    if not isinstance(item, Mapping):
                        continue
                    try:
                        ev_rec = self.registry.issue_evidence_ref(
                            item,
                            scope=scope,
                            read_depth='extracted',
                            source_ref=src_rec['ref'],
                            claim_support='extracted',
                        )
                        evd_refs.append(ev_rec)
                    except (ValueError, KeyError, TypeError):
                        continue

            # Bind in-page images (explicit list or extracted from HTML snapshot) BEFORE any image_search.
            page_images: list[Mapping[str, Any]] = []
            if isinstance(page.get('images'), list):
                page_images.extend(img for img in page['images'] if isinstance(img, Mapping))
            raw_html = page.get('html')
            if isinstance(raw_html, str) and raw_html.strip() and callable(extract_imgs):
                try:
                    page_images.extend(extract_imgs(raw_html, page_url, query=query))
                except Exception:
                    pass

            for img in page_images:
                img_payload = dict(img)
                img_payload.setdefault('source_url', page_url)
                img_payload.setdefault('provider', 'page_extract')
                try:
                    img_rec = self.registry.issue_image_ref(img_payload, scope=scope, read_depth='extracted')
                    img_refs.append(img_rec)
                except ValueError:
                    continue

        # Also handle gap-only read_source / extract.read 410/404/error envelopes.
        for gap in self._extract_unavailable_gaps(payload, inner):
            code = gap.get('code')
            status_code = gap.get('status_code')
            if code not in ('source_retracted', 'source_not_found', 'fetch_failed', 'fetch_or_parse_failed') and not (
                type(status_code) is int and status_code >= 400
            ):
                continue
            gap_source = gap.get('source_ref')
            gap_url = gap_source.get('url') if isinstance(gap_source, Mapping) else None
            if not isinstance(gap_url, str) or not gap_url.strip():
                continue
            reason = code if isinstance(code, str) and code.strip() else f'http_{status_code}'
            try:
                base_rec = self.registry.issue_source_ref(
                    {
                        'source_url': gap_url,
                        'provider': 'read_source',
                        'retrieved_at': gap.get('retrieved_at'),
                    },
                    scope=scope,
                    read_depth='discovered',
                )
                unavail = self.registry.mark_remote_unavailable(
                    base_rec['ref'],
                    scope=scope,
                    reason=reason,
                )
                _append_src(unavail if unavail is not None else base_rec)
            except ValueError:
                continue

        return src_refs, img_refs, evd_refs

    def _bind_image_search_items(self, payload: Any, scope: RefScope, *, query: str = '') -> list[dict[str, Any]]:
        inner = _unwrap_capability_data(payload)
        rows: list[Mapping[str, Any]] = []
        if isinstance(inner, Mapping):
            for key in ('candidates', 'images', 'results'):
                raw = inner.get(key)
                if isinstance(raw, list):
                    rows = [r for r in raw if isinstance(r, Mapping)]
                    if rows:
                        break
        elif isinstance(payload, list):
            rows = [r for r in payload if isinstance(r, Mapping)]

        issued: list[dict[str, Any]] = []
        for idx, row in enumerate(rows, 1):
            enriched = dict(row)
            enriched.setdefault('provider', 'image_search')
            enriched.setdefault('provider_rank', idx)
            enriched.setdefault('query', query)
            try:
                rec = self.registry.issue_image_ref(enriched, scope=scope)
                issued.append(rec)
            except ValueError:
                continue
        return issued

    def _bind_evidence_pack(self, payload: Any, scope: RefScope) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        inner = _unwrap_capability_data(payload)
        if not isinstance(inner, Mapping):
            return [], [], []
        try:
            bound = bind_evidence_pack_refs(inner, scope=scope, registry=self.registry)
            return bound['source_refs'], bound['evidence_refs'], bound['candidate_refs']
        except Exception:
            return [], [], []

    def bind_tool_result(
        self,
        tool_name: str,
        result: Any,
        *,
        scope: RefScope | Mapping[str, Any],
        args: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Bind a Hermes/MCP tool result to scoped refs and emit a `mimi-ui/1` event."""
        sc = normalize_scope(scope)
        canon_tool = _canonical_tool_name(tool_name)
        parsed, was_json_str = _parse_tool_payload(result)
        query = str((args or {}).get('query') or '') if isinstance(args, Mapping) else ''

        src_refs: list[dict[str, Any]] = []
        img_refs: list[dict[str, Any]] = []
        evd_refs: list[dict[str, Any]] = []
        cand_refs: list[dict[str, Any]] = []

        if canon_tool in _WEB_SEARCH_TOOLS:
            src_refs = self._bind_web_search_items(parsed, sc, query=query)
            cand_refs = list(src_refs)
        elif canon_tool in _WEB_EXTRACT_TOOLS:
            src_refs, img_refs, evd_refs = self._bind_web_extract_items(parsed, sc, query=query)
        elif canon_tool in _IMAGE_SEARCH_TOOLS:
            img_refs = self._bind_image_search_items(parsed, sc, query=query)
            for rec in img_refs:
                linked = self.registry.resolve_ref(rec['source_ref'], scope=sc)
                if linked is not None and not any(s['ref'] == linked['ref'] for s in src_refs):
                    src_refs.append(linked)
        elif canon_tool in _EVIDENCE_BUILD_TOOLS:
            src_refs, evd_refs, cand_refs = self._bind_evidence_pack(parsed, sc)
        else:
            return {'handled': False, 'result': result, 'issued_refs': [], 'event': None}

        # Annotate model-visible result with host-issued refs without stripping original fields.
        mimi_refs_summary = {
            'sources': [
                {
                    'ref': r['ref'],
                    'url': r['source_url'],
                    'title': r.get('title', ''),
                    'read_depth': r['read_depth'],
                    'status': r['status'],
                }
                for r in src_refs
            ],
            'images': [
                {
                    'ref': r['ref'],
                    'source_ref': r['source_ref'],
                    'image_url': r['image_url'],
                    'source_url': r['source_url'],
                    'title': r.get('title', ''),
                    'caption': r.get('caption', ''),
                    'visual_category': r.get('visual_category'),
                    'read_depth': r['read_depth'],
                    'visual_verified': r['visual_verified'],
                    'status': r['status'],
                }
                for r in img_refs
            ],
            'evidence': [
                {
                    'ref': r['ref'],
                    'source_ref': r['source_ref'],
                    'source_url': r['source_url'],
                    'locator': r.get('locator'),
                    'read_depth': r['read_depth'],
                    'claim_support': r.get('claim_support'),
                }
                for r in evd_refs
            ],
        }

        annotated = parsed
        if isinstance(parsed, dict):
            annotated = deepcopy(parsed)
            annotated['mimi_refs'] = mimi_refs_summary
            # Also attach `ref` / `source_ref` inline on matching candidates if present.
            inner = _unwrap_capability_data(annotated)
            if isinstance(inner, dict):
                img_by_url = {(r['image_url'], r['source_url']): r for r in img_refs}
                src_by_url = {r['source_url']: r for r in src_refs}
                for list_key in ('candidates', 'results', 'images'):
                    entries = inner.get(list_key)
                    if not isinstance(entries, list):
                        continue
                    for entry in entries:
                        if not isinstance(entry, dict):
                            continue
                        img_u = entry.get('image_url') or entry.get('img_src')
                        src_u = entry.get('source_url') or entry.get('url')
                        if img_u and src_u and (img_u, src_u) in img_by_url:
                            hit = img_by_url[(img_u, src_u)]
                            entry['ref'] = hit['ref']
                            entry['source_ref'] = hit['source_ref']
                            entry['read_depth'] = hit['read_depth']
                        elif src_u and src_u in src_by_url and 'ref' not in entry:
                            hit = src_by_url[src_u]
                            entry['ref'] = hit['ref']
                            entry['read_depth'] = hit['read_depth']

        out_result = json.dumps(annotated, ensure_ascii=False) if was_json_str and isinstance(annotated, (dict, list)) else annotated

        all_issued = src_refs + img_refs + evd_refs
        presentation_sources = [self._enrich_source_presentation(r, sc) for r in src_refs]
        presentation_bindings = {
            r['ref']: (self._enrich_source_presentation(r, sc) if r.get('kind') == 'source' else r)
            for r in all_issued
        }
        # Canonical mimi-ui/1 tool.status event compatible with mimi-ui-events.js.
        event = {
            'contract': UI_CONTRACT,
            'type': 'tool.status',
            'timestamp': _utc_now(),
            'session_id': sc.session_id,
            'run_id': sc.run_id,
            'message_id': sc.message_id,
            'tool_name': canon_tool,
            'status': 'completed',
            'sources': [
                {
                    'ref': r['ref'],
                    'url': r['source_url'],
                    'title': r.get('title', ''),
                    'read_depth': r['read_depth'],
                    'is_candidate': r.get('is_candidate', False),
                    **({'favicon_host': r['favicon_host']} if r.get('favicon_host') else {}),
                    **({'cached_favicon_url': r['cached_favicon_url']} if r.get('cached_favicon_url') else {}),
                }
                for r in presentation_sources
            ],
            'search': {
                'tool': canon_tool,
                'query': query,
                'source_refs': [r['ref'] for r in src_refs],
                'image_refs': [r['ref'] for r in img_refs],
                'evidence_refs': [r['ref'] for r in evd_refs],
                'candidate_refs': [r['ref'] for r in cand_refs],
                'bindings': presentation_bindings,
            },
        }
        return {
            'handled': True,
            'result': out_result,
            'issued_refs': all_issued,
            'source_refs': src_refs,
            'image_refs': img_refs,
            'evidence_refs': evd_refs,
            'event': event,
        }

    def finalize_message_evidence(
        self,
        assistant_text: str,
        *,
        scope: RefScope | Mapping[str, Any],
        explicit_claim_refs: Sequence[str] = (),
        explicit_media_refs: Sequence[str] = (),
    ) -> dict[str, Any]:
        """Verify refs in final assistant output, separate citations/media, and export metadata."""
        sc = normalize_scope(scope)
        extracted = extract_referenced_refs(assistant_text or '')

        claim_refs: list[str] = []
        media_refs: list[str] = []
        unverified_refs: list[dict[str, str]] = []

        for bad in extracted['malformed']:
            unverified_refs.append({'ref': bad, 'reason': 'invalid_ref_format'})

        combined = list(extracted['canonical'])
        for ref in list(explicit_claim_refs) + list(explicit_media_refs):
            if isinstance(ref, str) and ref not in combined:
                combined.append(ref)

        for ref_id in combined:
            resolved = self.registry.resolve_ref(ref_id, scope=sc, return_unverified=True)
            if not resolved or resolved.get('unverified') is True or resolved.get('verified') is not True:
                unverified_refs.append({
                    'ref': ref_id,
                    'reason': (resolved or {}).get('reason', 'unverified'),
                })
                continue
            if resolved['kind'] == 'image':
                # Strictly reject an image ref passed as a factual claim citation.
                if ref_id in explicit_claim_refs and ref_id not in explicit_media_refs:
                    unverified_refs.append({'ref': ref_id, 'reason': 'image_ref_not_claim_citation'})
                    continue
                if ref_id not in media_refs:
                    media_refs.append(ref_id)
            elif resolved['kind'] in ('source', 'evidence'):
                if ref_id in explicit_media_refs and ref_id not in explicit_claim_refs:
                    unverified_refs.append({'ref': ref_id, 'reason': 'source_ref_not_media_ref'})
                    continue
                if ref_id not in claim_refs:
                    claim_refs.append(ref_id)

        # Remaining session refs not cited stay strictly classified as process candidates.
        session_refs = self.registry.list_session_refs(sc)
        candidate_refs = [
            r['ref'] for r in session_refs
            if r['ref'] not in claim_refs and r['ref'] not in media_refs
        ]

        if sc.message_id:
            self.registry.bind_message_selection(
                sc,
                claim_citations=claim_refs,
                media_refs=media_refs,
                candidate_refs=candidate_refs,
            )

        exported = self.registry.export_message_bindings(
            sc,
            claim_citations=claim_refs,
            media_refs=media_refs,
            candidate_refs=candidate_refs,
        )
        if self.site_icon_resolver is not None and isinstance(exported.get('bindings'), dict):
            exported = dict(exported)
            exported['bindings'] = {
                k: (self._enrich_source_presentation(v, sc) if isinstance(v, Mapping) and v.get('kind') == 'source' else v)
                for k, v in exported['bindings'].items()
            }

        event = {
            'contract': UI_CONTRACT,
            'type': 'genui.state',
            'timestamp': _utc_now(),
            'session_id': sc.session_id,
            'run_id': sc.run_id,
            'message_id': sc.message_id,
            'state_key': META_KEY,
            'state': {
                'schema': BINDING_SCHEMA_VERSION,
                'claim_citations': exported['claim_citations'],
                'media_refs': exported['media_refs'],
                'candidate_refs': exported['candidate_refs'],
                'unverified_refs': unverified_refs,
                'bindings': exported['bindings'],
            },
        }
        return {
            'metadata': exported,
            'claim_citations': exported['claim_citations'],
            'media_refs': exported['media_refs'],
            'candidate_refs': exported['candidate_refs'],
            'unverified_refs': unverified_refs,
            'event': event,
        }

    def restore_from_message_metadata(
        self,
        display_metadata: Mapping[str, Any] | str | None,
        *,
        scope: RefScope | Mapping[str, Any],
        verify_digest: bool = True,
    ) -> dict[str, Any]:
        """Restore `mimi_media_evidence_v1` from a message's `display_metadata` without re-search."""
        if isinstance(display_metadata, str):
            try:
                display_metadata = json.loads(display_metadata)
            except (ValueError, TypeError):
                return {'ok': False, 'reason': 'invalid_metadata_json', 'restored_refs': [],
                        'claim_citations': [], 'media_refs': [], 'candidate_refs': []}
        if not isinstance(display_metadata, Mapping) or META_KEY not in display_metadata:
            return {'ok': False, 'reason': 'metadata_absent', 'restored_refs': [],
                    'claim_citations': [], 'media_refs': [], 'candidate_refs': []}
        return self.registry.restore_message_bindings(
            display_metadata[META_KEY],
            scope=scope,
            verify_digest=verify_digest,
        )

    def persist_to_session_db(
        self,
        session_db: Any,
        *,
        session_id: str,
        message_id: int,
        metadata_payload: Mapping[str, Any],
    ) -> bool:
        """Persist `mimi_media_evidence_v1` onto an existing native `messages.display_metadata` row.

        Preserves all other metadata domains (`ui26_chat_identity_v1`,
        `ui26_signed_user_source_v1`, etc.) without creating a second database.
        """
        if session_db is None or not isinstance(session_id, str) or not session_id or type(message_id) is not int:
            return False

        def _commit(conn):
            row = conn.execute(
                "SELECT display_metadata, display_kind FROM messages WHERE id=? AND session_id=? AND active=1",
                (message_id, session_id),
            ).fetchone()
            if row is None:
                return False
            raw_meta = row['display_metadata'] if isinstance(row, Mapping) or hasattr(row, 'keys') else row[0]
            display_kind = row['display_kind'] if isinstance(row, Mapping) or hasattr(row, 'keys') else row[1]
            if display_kind == 'hidden':
                return False
            existing = json.loads(raw_meta) if isinstance(raw_meta, str) and raw_meta.strip() else {}
            if not isinstance(existing, dict):
                return False
            existing[META_KEY] = deepcopy(dict(metadata_payload))
            conn.execute(
                "UPDATE messages SET display_metadata=? WHERE id=? AND session_id=?",
                (json.dumps(existing, ensure_ascii=False), message_id, session_id),
            )
            return True

        if callable(getattr(session_db, '_execute_write', None)):
            return bool(session_db._execute_write(_commit))
        return False

    def load_from_session_db(
        self,
        session_db: Any,
        *,
        session_id: str,
        scope: RefScope | Mapping[str, Any],
        verify_digest: bool = True,
    ) -> dict[str, Any]:
        """Restore all message evidence bindings for a session from existing native `SessionDB`."""
        sc = normalize_scope(scope)
        if session_db is None or sc.session_id != session_id:
            return {'ok': False, 'reason': 'scope_or_db_mismatch', 'restored_refs': [], 'messages': 0}

        rows: list[Any] = []
        if callable(getattr(session_db, '_read_all', None)):
            rows = list(session_db._read_all(
                "SELECT id, display_metadata FROM messages WHERE session_id=? AND active=1 AND COALESCE(display_kind,'')!='hidden' ORDER BY id ASC",
                (session_id,),
            ))
        elif hasattr(session_db, '_conn') and session_db._conn is not None:
            rows = list(session_db._conn.execute(
                "SELECT id, display_metadata FROM messages WHERE session_id=? AND active=1 AND COALESCE(display_kind,'')!='hidden' ORDER BY id ASC",
                (session_id,),
            ).fetchall())
        else:
            return {'ok': False, 'reason': 'session_db_unreadable', 'restored_refs': [], 'messages': 0}

        restored_all: list[str] = []
        restored_messages = 0
        for row in rows:
            mid = row['id'] if isinstance(row, Mapping) or hasattr(row, 'keys') else row[0]
            raw_meta = row['display_metadata'] if isinstance(row, Mapping) or hasattr(row, 'keys') else row[1]
            if not raw_meta:
                continue
            msg_scope = RefScope(
                owner_ref=sc.owner_ref,
                profile_id=sc.profile_id,
                session_id=sc.session_id,
                run_id=sc.run_id,
                message_id=str(mid),
            )
            res = self.restore_from_message_metadata(raw_meta, scope=msg_scope, verify_digest=verify_digest)
            if res.get('ok'):
                restored_messages += 1
                for ref_id in res.get('restored_refs') or ():
                    if ref_id not in restored_all:
                        restored_all.append(ref_id)

        return {
            'ok': True,
            'reason': None,
            'restored_refs': sorted(restored_all),
            'messages': restored_messages,
        }

    def build_followup_context(self, scope: RefScope | Mapping[str, Any], *, max_items: int = 12) -> str | None:
        """Build a compact read-only inventory of bound refs for zero-re-search follow-up turns."""
        sc = normalize_scope(scope)
        refs = self.registry.list_session_refs(sc)
        if not refs:
            return None
        # Prioritize verified/extracted evidence & sources and selected images.
        order = {'evidence': 0, 'source': 1, 'image': 2}
        refs.sort(key=lambda r: (order.get(r.get('kind', ''), 9), r.get('is_candidate', False), r.get('ref', '')))
        lines = ['[已绑定会话引用（可直接在追问与 mimi-ui 中复用，勿猜测 URL 或自造 ref）]']
        for rec in refs[:max_items]:
            label = rec.get('title') or rec.get('caption') or rec.get('source_url') or ''
            status_note = ' [remote_unavailable:保留原出处，勿换图]' if rec.get('status') == 'remote_unavailable' else ''
            extra = f" source_ref={rec['source_ref']}" if rec.get('kind') == 'image' and rec.get('source_ref') else ''
            lines.append(
                f"- {rec['ref']} ({rec['kind']}, depth={rec['read_depth']}){extra}: {label[:120]}{status_note}"
            )
        return '\n'.join(lines)

    def build_resolve_ref_callback(self, scope: RefScope | Mapping[str, Any]) -> Callable[[str, Mapping[str, Any] | None], dict[str, Any] | None]:
        """Return a W07/W08/W11-compatible `resolveRef(ref, caller_scope)` callback."""
        bound_scope = normalize_scope(scope)

        def _resolve(ref_id: str, caller_scope: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
            if isinstance(caller_scope, Mapping):
                for key in ('owner_ref', 'profile_id', 'session_id'):
                    val = caller_scope.get(key)
                    if isinstance(val, str) and val.strip() and val.strip() != getattr(bound_scope, key):
                        return {
                            'ref': str(ref_id),
                            'status': 'unverified',
                            'verified': False,
                            'unverified': True,
                            'scope_mismatch': True,
                            'reason': 'scope_mismatch',
                        }
            resolved = self.registry.resolve_ref(ref_id, scope=bound_scope, return_unverified=True)
            if isinstance(resolved, Mapping) and resolved.get('kind') == 'source' and resolved.get('verified') is True:
                return self._enrich_source_presentation(resolved, bound_scope)
            return resolved

        return _resolve
