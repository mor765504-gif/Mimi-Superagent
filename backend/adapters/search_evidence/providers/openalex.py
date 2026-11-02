"""Native OpenAlex works metadata with cursor pages; never scholarly state."""
from collections.abc import Mapping
from adapters.public_research.evidence import public_url
from ._academic import NativeAcademicProvider, doi_value, doi_url


def abstract_snippet(index):
    if index is None:
        return ''
    if not isinstance(index, Mapping) or len(index) > 10000:
        raise ValueError('invalid_abstract')
    positions = {}
    for term, offsets in index.items():
        if not isinstance(term, str) or len(term) > 1000 or not isinstance(offsets, list) or len(offsets) > 10000:
            raise ValueError('invalid_abstract')
        for offset in offsets:
            if type(offset) is not int or not 0 <= offset < 10000 or offset in positions:
                raise ValueError('invalid_abstract')
            positions[offset] = term
    return ' '.join(positions[p] for p in sorted(positions))[:1000]


class OpenAlexProvider(NativeAcademicProvider):
    name = 'openalex'
    endpoint = 'https://api.openalex.org/works'

    def params(self, query, cursor, maximum):
        return {'search': query, 'cursor': cursor, 'per-page': maximum}

    def parse_page(self, payload, cursor, maximum, stamp):
        self.envelope(payload)
        meta = payload.get('meta')
        if not isinstance(meta, Mapping) or type(meta.get('count')) is not int or meta['count'] < 0:
            raise ValueError('invalid_meta')
        gaps, rows = [], []
        items = self.bounded_rows(payload.get('results'), maximum, gaps)
        next_cursor = meta.get('next_cursor')
        if 'next_cursor' not in meta:
            gaps.append(self.gap('pagination_unconfirmed'))
        if not items and meta['count'] > 0 and next_cursor is not None:
            gaps.append(self.gap('nonterminal_empty_page'))
        for rank, item in enumerate(items, 1):
            try:
                if not isinstance(item, Mapping):
                    raise ValueError('invalid_work')
                sid, title = item.get('id'), item.get('display_name') or item.get('title')
                if not isinstance(sid, str) or not sid.startswith('https://openalex.org/W') or not public_url(sid):
                    raise ValueError('invalid_source_id')
                if not isinstance(title, str) or not title.strip():
                    raise ValueError('invalid_title')
                doi = doi_value(item.get('doi'))
                location = item.get('primary_location') or {}
                url = doi_url(doi) if doi else location.get('landing_page_url') if isinstance(location, Mapping) else None
                if not public_url(url):
                    url = sid
                row = dict(source_id=sid, url=url, title=title, snippet='',
                           retrieved_at=stamp, observed_at=stamp, rank=rank, page_or_cursor=cursor)
                try:
                    row['snippet'] = abstract_snippet(item.get('abstract_inverted_index'))
                except ValueError:
                    gaps.append(self.gap('abstract_invalid'))
                if doi:
                    row['doi'] = doi
                rows.append(row)
            except (ValueError, TypeError, KeyError):
                gaps.append(self.gap('work_invalid'))
        return rows, next_cursor, gaps, not items and next_cursor is None and 'next_cursor' in meta
