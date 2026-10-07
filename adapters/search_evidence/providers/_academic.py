"""One bounded native metadata page; transport is explicitly injected by the host."""
import asyncio
from collections.abc import Mapping
import json
import re
from urllib.parse import quote

from adapters.capability_contracts import CapabilityResult
from ..occurrence import valid_cursor
from .native_http import NativeHTTPError
from ._common import (authorization_error, cancelled, failure, positive_budget,
                      project_candidates, public_scope, retrieved_now, timeout_budget)


def doi_value(value):
    if not isinstance(value, str):
        return None
    for prefix in ('https://doi.org/', 'http://doi.org/', 'doi:'):
        if value.lower().startswith(prefix):
            value = value[len(prefix):]
            break
    value = value.strip().lower()
    return value if len(value) <= 2048 and re.fullmatch(r'10\.\d{4,9}/[^\s\x00-\x1f]+', value) else None


def doi_url(doi):
    return 'https://doi.org/' + quote(doi, safe='/')


def reject_constant(_):
    raise ValueError('invalid_json_constant')


class NativeAcademicProvider:
    def __init__(self, http=None):
        self.http = http

    def params(self, query, cursor, maximum):
        raise NotImplementedError

    def parse_page(self, payload, cursor, maximum, stamp):
        raise NotImplementedError

    async def search(self, query, scope, freshness, budget, *, cancel=None) -> CapabilityResult:
        if cancelled(cancel):
            return failure(self.name, 'cancelled', 'partial')
        if self.http is None:
            return failure(self.name, 'transport_unconfigured')
        try:
            if (not isinstance(query, str) or not query.strip() or len(query) > 8000
                    or any(ord(c) < 32 for c in query)):
                raise ValueError('invalid_query')
            domains = public_scope(scope)
            if not isinstance(budget, Mapping):
                raise ValueError('invalid_budget')
            positive_budget(budget, 'provider_requests', 1000000)
            maximum = positive_budget(budget, 'max_results', 100)
            max_bytes = positive_budget(budget, 'max_bytes', 200000)
            timeout = timeout_budget(budget)
            cursor = budget.get('cursor', '*')
            if cursor is None:
                cursor = '*'
            if not valid_cursor(cursor):
                raise ValueError('invalid_cursor')
        except (ValueError, TypeError, KeyError):
            return failure(self.name, 'invalid_request_or_budget')
        try:
            # No credential/environment lookup, redirects, retries or automatic pages.
            response = await asyncio.wait_for(self.http.get(self.endpoint,
                params=self.params(query, cursor, maximum),
                headers={'Accept': 'application/json', 'User-Agent': 'AssistHub-SearchEvidence/1.0'},
                timeout_s=timeout, max_bytes=max_bytes), timeout)
            status = response.status
            if status in (401, 403):
                return failure(self.name, 'needs_authorization', 'needs_authorization')
            if status == 429:
                return failure(self.name, 'rate_limited')
            if status != 200:
                return failure(self.name, 'http_error')
            body = response.body
            if not isinstance(body, bytes):
                raise ValueError('invalid_body')
            if len(body) > max_bytes:
                return failure(self.name, 'body_limit')
            payload = json.loads(body, parse_constant=reject_constant)
            rows, next_cursor, gaps, confirmed_empty = self.parse_page(payload, cursor, maximum, retrieved_now())
            candidates, rejected = project_candidates(self.name, rows, domains)
            gaps.extend(rejected)
            if freshness not in (None, 'any'):
                gaps.append({'provider': self.name, 'code': 'freshness_unverified'})
            if cancelled(cancel):
                gaps.append({'provider': self.name, 'code': 'cancelled'})
            if confirmed_empty and not gaps:
                return CapabilityResult('empty', None, (), (), (), None)
            if not candidates and not gaps:
                gaps.append({'provider': self.name, 'code': 'no_candidates_unconfirmed'})
            if next_cursor is not None and not valid_cursor(next_cursor):
                gaps.append({'provider': self.name, 'code': 'cursor_invalid'})
                next_cursor = None
            # A valid nonterminal page may contain zero usable rows; keep its cursor.
            status = 'partial' if gaps else 'ok'
            if not candidates and next_cursor is None:
                status = 'partial' if cancelled(cancel) else 'unavailable'
            return CapabilityResult(status, {'candidates': candidates, 'body_read': False,
                                              'cursor': next_cursor}, (), tuple(gaps), (), None)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            code = getattr(error, 'status_code', getattr(getattr(error, 'response', None), 'status_code', None))
            if authorization_error(error):
                return failure(self.name, 'needs_authorization', 'needs_authorization')
            if code == 429:
                return failure(self.name, 'rate_limited')
            if isinstance(error, TimeoutError):
                return failure(self.name, 'timeout')
            if isinstance(error, NativeHTTPError):
                return failure(self.name, error.code)
            return failure(self.name, 'transport_failed' if isinstance(error, OSError) else 'response_invalid')

    def envelope(self, payload):
        if not isinstance(payload, Mapping) or 'error' in payload or 'errors' in payload:
            raise ValueError('invalid_envelope')

    def bounded_rows(self, rows, maximum, gaps):
        if not isinstance(rows, list) or len(rows) > 100:
            raise ValueError('invalid_rows')
        if len(rows) > maximum:
            gaps.append({'provider': self.name, 'code': 'page_truncated'})
        return rows[:maximum]

    def gap(self, code):
        return {'provider': self.name, 'code': code}
