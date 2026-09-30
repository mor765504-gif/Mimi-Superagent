"""Bounded DDG HTML search. Query/result URLs never select an HTTP destination."""
import asyncio
from dataclasses import dataclass
from html.parser import HTMLParser
import math
import os
import re
import shutil
from urllib.parse import parse_qs, urlencode, urlsplit

from adapters.public_research.evidence import public_url, source

ENDPOINT = 'https://html.duckduckgo.com/html/'
HEADER_LIMIT = 32768
BODY_LIMIT = 200000
RESULT_LIMIT = 10
HEADERS = {
    'Content-Type': 'application/x-www-form-urlencoded',
    'Accept': 'text/html', 'Accept-Encoding': 'identity',
    'User-Agent': 'AssistHub-WebSearch/1.0',
}


@dataclass(frozen=True)
class HTTPResponse:
    status: int
    headers: dict
    body: bytes


class _Unavailable(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


class DDGHTTP:
    """Async curl subprocess, no shell/config/proxy/cookies/redirects/retries.

    --max-time covers curl phases; the outer deadline kills/reaps a stalled child.
    Read at most HEADER_LIMIT + max_bytes + 1 bytes, regardless of curl version
    or Content-Length. No payloads/diagnostics are persisted or logged.
    """
    async def post(self, url, *, headers, data, timeout_s, max_bytes):
        if url != ENDPOINT or headers != HEADERS:
            raise _Unavailable('search_transport_error')
        curl = shutil.which('curl')
        if curl is None:
            raise _Unavailable('search_transport_unavailable')
        args = [curl, '-q', '--silent', '--show-error', '--include',
                '--proxy', '', '--noproxy', '*', '--proto', '=https',
                '--max-time', str(timeout_s), '--connect-timeout', str(timeout_s),
                '--max-filesize', str(max_bytes), '--request', 'POST',
                '--data-binary', '@-', '--url', ENDPOINT]
        for name, value in headers.items():
            args.extend(['--header', name + ': ' + value])
        child = await asyncio.create_subprocess_exec(
            *args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, env={'PATH': os.defpath, 'LC_ALL': 'C'},
            limit=HEADER_LIMIT + max_bytes + 1)
        try:
            child.stdin.write(data)
            await child.stdin.drain()
            child.stdin.close()
            # StreamReader.read(n) may return a short chunk before EOF.
            cap, chunks, count = HEADER_LIMIT + max_bytes + 1, [], 0
            while count < cap:
                chunk = await child.stdout.read(cap - count)
                if not chunk:
                    break
                chunks.append(chunk)
                count += len(chunk)
            if count >= cap:
                raise _Unavailable('search_body_limit')
            code = await child.wait()
            if code:
                raise _Unavailable({28: 'search_timeout', 63: 'search_body_limit'}.get(code, 'search_transport_error'))
            raw = b''.join(chunks)
            offset = 0
            while True:
                end = raw.find(b'\r\n\r\n', offset)
                if end < 0 or end + 4 > HEADER_LIMIT:
                    raise _Unavailable('search_response_invalid')
                lines = raw[offset:end].decode('iso-8859-1').split('\r\n')
                match = re.fullmatch(r'HTTP/\S+ (\d{3})(?: .*)?', lines[0])
                if not match:
                    raise _Unavailable('search_response_invalid')
                status = int(match.group(1))
                offset = end + 4
                if status >= 200:
                    break
            parsed_headers = {}
            for line in lines[1:]:
                name, separator, value = line.partition(':')
                if not separator:
                    raise _Unavailable('search_response_invalid')
                parsed_headers[name.lower()] = value.strip()
            body = raw[offset:]
            if len(body) > max_bytes:
                raise _Unavailable('search_body_limit')
            return HTTPResponse(status, parsed_headers, body)
        finally:
            child.stdin.close()
            if child.returncode is None:
                try:
                    child.kill()
                except ProcessLookupError:
                    pass
            # wait() can depend on stdout EOF when the StreamReader has paused
            # its pipe transport. SIGKILL leaves finite buffered data: discard it
            # in bounded chunks so EOF can be delivered before reaping.
            while await child.stdout.read(65536):
                pass
            await child.wait()


class _Results(HTMLParser):
    """Only result anchors/snippets; script/style contents are always ignored."""
    VOID = frozenset(('area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
                      'link', 'meta', 'param', 'source', 'track', 'wbr'))

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.rows = [], []
        self.row, self.root, self.field = None, None, None
        self.no_results, self.challenge = False, False

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        classes = set(attr.get('class', '').split())
        if ('no-results' in classes or 'result--no-result' in classes):
            self.no_results = True
        if (attr.get('id') in ('challenge-form', 'anomaly-form')
                or any(c.startswith('anomaly-modal') for c in classes)):
            self.challenge = True
        if tag in self.VOID:
            if tag == 'br':
                self.handle_data(' ')
            return
        self.stack.append(tag)
        depth = len(self.stack)
        if 'result' in classes and self.row is None:
            self.row = {'url': '', 'title': '', 'snippet': ''}
            self.root = depth
        if self.row is not None:
            if tag == 'a' and 'result__a' in classes:
                self.row['url'] = attr.get('href', '')[:4097]
                self.field = ('title', depth)
            elif 'result__snippet' in classes:
                self.field = ('snippet', depth)

    def handle_endtag(self, tag):
        if tag not in self.stack:
            return
        depth = len(self.stack) - self.stack[::-1].index(tag)
        if self.field and self.field[1] >= depth:
            self.field = None
        if self.row is not None and self.root >= depth:
            self.rows.append(self.row)
            self.row, self.root = None, None
        del self.stack[depth - 1:]

    def handle_data(self, data):
        if self.row is not None and self.field and not any(t in ('script', 'style') for t in self.stack):
            field = self.field[0]
            limit = 1200 if field == 'title' else 4000
            self.row[field] += data[:max(0, limit - len(self.row[field]))]


def _result_url(raw):
    if not isinstance(raw, str) or len(raw) > 4096 or any(ord(c) <= 32 for c in raw):
        return None
    raw = 'https:' + raw if raw.startswith('//') else raw
    p = urlsplit(raw)
    if p.hostname in ('duckduckgo.com', 'html.duckduckgo.com'):
        if p.path != '/l/' or p.username or p.password or p.port not in (None, 443) or p.scheme != 'https':
            return None
        targets = parse_qs(p.query).get('uddg', [])
        if len(targets) != 1:
            return None
        raw = targets[0]
    if (len(raw) > 4096 or any(ord(c) <= 32 for c in raw) or not public_url(raw)
            or urlsplit(raw).hostname in ('duckduckgo.com', 'html.duckduckgo.com')):
        return None
    return raw


def _failure(status, code):
    return {'status': status, 'results': [], 'sources': [], 'coverage_gaps': [code]}


class DuckDuckGoSearch:
    def __init__(self, http=None):
        self.http = http if http is not None else DDGHTTP()

    async def search(self, query, *, allowed_domains=(), max_results=5,
                     timeout_s=10, max_bytes=BODY_LIMIT):
        """No key/config reading; only query is sent. Host-only policies stay local.

        All operational failures return fixed codes. Task cancellation propagates.
        Search snippets describe the search response, never a verified target page.
        """
        try:
            if (not isinstance(query, str) or not query.strip() or len(query) > 8000 or '!' in query
                    or any(ord(c) < 32 for c in query)
                    or type(max_results) is not int or not 1 <= max_results <= RESULT_LIMIT
                    or type(timeout_s) not in (int, float) or not math.isfinite(timeout_s) or not 0 < timeout_s <= 30
                    or type(max_bytes) is not int or not 1 <= max_bytes <= BODY_LIMIT
                    or not isinstance(allowed_domains, (tuple, list)) or len(allowed_domains) > 20):
                return _failure('unavailable', 'search_invalid_arguments')
            domains = []
            for d in allowed_domains:
                if (not isinstance(d, str) or not re.fullmatch(r'[A-Za-z0-9.-]+', d)
                        or not public_url('https://' + d)):
                    return _failure('unavailable', 'search_invalid_arguments')
                domains.append(d.lower().rstrip('.'))
            response = await asyncio.wait_for(self.http.post(ENDPOINT, headers=dict(HEADERS),
                data=urlencode({'q': query}).encode('ascii'), timeout_s=timeout_s, max_bytes=max_bytes), timeout_s)
            if type(response.status) is not int:
                return _failure('unavailable', 'search_response_invalid')
            if response.status in (202, 429):
                return _failure('rate_limited', 'search_challenge' if response.status == 202 else 'search_rate_limited')
            if 300 <= response.status < 400:
                return _failure('unavailable', 'search_redirect_rejected')
            if response.status != 200:
                return _failure('unavailable', 'search_http_error')
            if not isinstance(response.body, bytes) or not isinstance(response.headers, dict):
                return _failure('unavailable', 'search_response_invalid')
            if len(response.body) > max_bytes:
                return _failure('unavailable', 'search_body_limit')
            headers = {k.lower(): v for k, v in response.headers.items()}
            if headers.get('content-type', '').split(';')[0].strip().lower() != 'text/html':
                return _failure('unavailable', 'search_content_type')
            if headers.get('content-encoding', 'identity').lower() not in ('', 'identity'):
                return _failure('unavailable', 'search_content_encoding')
            try:
                html = response.body.decode('utf-8', errors='strict')
            except UnicodeError:
                return _failure('unavailable', 'search_response_invalid')
            parser = _Results()
            parser.feed(html)
            parser.close()
            if parser.challenge or 'Unfortunately, bots use DuckDuckGo too' in html:
                return _failure('rate_limited', 'search_challenge')
            if not parser.rows and not parser.no_results:
                return _failure('unavailable', 'search_response_unrecognized')
            results, sources, seen = [], [], set()
            for row in parser.rows:
                try:
                    url = _result_url(row['url'])
                except ValueError:
                    url = None
                title = ' '.join(row['title'].split())[:300]
                if not url or not title or not public_url(url, domains) or url in seen:
                    continue
                seen.add(url)
                # No excerpt: search snippets are not matched target-page content.
                src = source(url, 'duckduckgo_html_search', 'search_result', title=title)
                sources.append(src)
                results.append(dict(url=url, title=title, snippet=' '.join(row['snippet'].split())[:1000],
                                    source_id=src['source_id']))
                if len(results) >= max_results:
                    break
            gaps = [] if results else ['search_no_results' if parser.no_results else 'search_results_filtered']
            return {'status': 'ok', 'results': results, 'sources': sources, 'coverage_gaps': gaps}
        except _Unavailable as error:
            return _failure('unavailable', error.code)
        except (asyncio.TimeoutError, TimeoutError):
            return _failure('unavailable', 'search_timeout')
        except Exception:
            # Arbitrary provider/parser/process text may include a query or private body.
            return _failure('unavailable', 'search_transport_error')
