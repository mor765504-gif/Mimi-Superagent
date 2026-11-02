"""Native Crossref works metadata. Empty item page terminates deep paging."""
from collections.abc import Mapping
from html import unescape
import re
from ._academic import NativeAcademicProvider, doi_value, doi_url
from ..occurrence import valid_cursor


class CrossrefProvider(NativeAcademicProvider):
    name = 'crossref'
    endpoint = 'https://api.crossref.org/works'

    def params(self, query, cursor, maximum):
        return {'query': query, 'cursor': cursor, 'rows': maximum}

    def parse_page(self, payload, cursor, maximum, stamp):
        self.envelope(payload)
        message = payload.get('message')
        if (payload.get('status') != 'ok' or not isinstance(message, Mapping)
                or type(message.get('total-results')) is not int or message['total-results'] < 0):
            raise ValueError('invalid_message')
        gaps, rows = [], []
        items = self.bounded_rows(message.get('items'), maximum, gaps)
        if not items:
            return [], None, gaps, True
        next_cursor = message.get('next-cursor')
        if not valid_cursor(next_cursor):
            gaps.append(self.gap('cursor_invalid'))
            next_cursor = None
        # Crossref returns a cursor on some terminal pages. The raw item count,
        # before filtering bad works or domains, is the documented stopping rule.
        if len(items) < maximum:
            next_cursor = None
        elif not next_cursor:
            gaps.append(self.gap('pagination_unconfirmed'))
        for rank, item in enumerate(items, 1):
            try:
                if not isinstance(item, Mapping):
                    raise ValueError('invalid_work')
                doi, titles = doi_value(item.get('DOI')), item.get('title')
                if not doi or not isinstance(titles, list) or not titles or not isinstance(titles[0], str) or not titles[0].strip():
                    raise ValueError('invalid_work')
                abstract = item.get('abstract', '')
                if not isinstance(abstract, str):
                    abstract = ''
                    gaps.append(self.gap('abstract_invalid'))
                rows.append(dict(source_id='doi:' + doi, doi=doi, url=doi_url(doi),
                    title=titles[0], snippet=unescape(re.sub(r'<[^>]*>', ' ', abstract))[:1000],
                    retrieved_at=stamp, observed_at=stamp, rank=rank, page_or_cursor=cursor))
            except (ValueError, TypeError, KeyError):
                gaps.append(self.gap('work_invalid'))
        return rows, next_cursor, gaps, False
