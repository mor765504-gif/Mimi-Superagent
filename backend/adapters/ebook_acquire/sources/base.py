"""Metadata transports return fixture-shaped API objects; no built-in HTTP client."""
from dataclasses import dataclass
from typing import Protocol


class MetadataPort(Protocol):
    def get(self, endpoint: str, params: dict) -> dict: ...


@dataclass
class Page:
    candidates: list
    next_cursor: str = None


class Source(Protocol):
    source_id: str
    def search(self, query: dict, cursor: str = None) -> Page: ...


def discover(sources, query, max_pages=3):
    if not 1<=max_pages<=20:
        raise ValueError('page_limit')
    candidates, coverage = [], []
    for source in sources:
        cursor, seen, count = None, set(), 0
        status, reason = 'ok', None
        try:
            for _ in range(max_pages):
                page = source.search(query,cursor)
                if not isinstance(page,Page) or len(page.candidates)>100:
                    raise ValueError('invalid_page')
                if any(not isinstance(c,dict) or not isinstance(c.get('candidate_id'),str)
                       or not c['candidate_id'] or c.get('access_kind') not in
                       ('direct_download','borrow','preview','purchase','login_required','metadata_only','unknown')
                       for c in page.candidates):
                    raise ValueError('invalid_candidate')
                candidates.extend(page.candidates)
                count+=len(page.candidates)
                cursor=page.next_cursor
                if cursor is None:
                    break
                if cursor in seen:
                    status,reason='partial','repeated_cursor'
                    break
                seen.add(cursor)
            else:
                status,reason='partial','page_budget'
        except Exception:
            status,reason=('partial' if count else 'failed'),'source_unavailable'
        coverage.append({'source_id':source.source_id,'status':status,'count':count if status!='failed' else None,'reason':reason})
    # Source failure never means a fully covered empty result.
    status='ok' if coverage and all(x['status']=='ok' for x in coverage) else ('partial' if candidates else 'unknown')
    unique={c['candidate_id']:c for c in candidates}
    return {'status':status,'candidates':list(unique.values()),'sources':coverage}
