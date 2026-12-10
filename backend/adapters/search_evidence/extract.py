"""Bounded native reading through a host port; never creates an HTTP client.

Port (async): fetch(url, *, host_ctx, budget) / read(MaterialRef, *, host_ctx,
budget). Reply mapping: status_code, body(bytes), mime, retrieved_at, blob_ref,
final_url, redirect_chain. Host stores the raw bytes and supplies blob_ref;
port must enforce DNS/IP/redirect safety BEFORE I/O, byte/time limits while
streaming, and current material ownership. We also reject unsafe reply URLs.
No arbitrary filesystem path, auth session, model API or credential is read.
"""
import asyncio
from collections.abc import Mapping
from dataclasses import replace
import hashlib
from html.parser import HTMLParser
import math
import re

from adapters.capability_contracts import CapabilityResult, EvidenceItem, MaterialRef
from adapters.public_research.evidence import public_url
from .evidence import canonical_url, content_fingerprint, normalized_text, source_revision
from .ranking import authorized

PARSER_VERSION = 'native-html/v1'


class _BodyParser(HTMLParser):
    """Observe physical paragraph/table-cell positions, never infer page numbers."""
    _noise = {'head', 'script', 'style', 'nav', 'footer', 'header', 'aside', 'template', 'noscript'}
    _void = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.root_counts = {}
        self.blocks = []
        self.active = None
        self.paragraph = 0
        self.table = 0
        self.tables = []

    def _flush(self):
        if self.active:
            block = self.active
            block['text'] = normalized_text(''.join(block.pop('parts')))
            if block['text']:
                self.blocks.append(block)
            self.active = None

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        counts = self.stack[-1]['children'] if self.stack else self.root_counts
        counts[tag] = counts.get(tag, 0) + 1
        parent = self.stack[-1]['path'] if self.stack else ''
        path = parent + '/' + tag + '[' + str(counts[tag]) + ']'
        style = re.sub(r'\s+', '', attr.get('style') or '').lower()
        hidden = ('hidden' in attr or (attr.get('aria-hidden') or '').lower() == 'true'
                  or 'display:none' in style or 'visibility:hidden' in style)
        skip = tag in self._noise or hidden or bool(self.stack and self.stack[-1]['skip'])
        if tag == 'p':
            self.paragraph += 1
        if tag == 'table':
            self.table += 1
            self.tables.append({'table': self.table, 'row': 0, 'column': 0})
        if tag == 'tr' and self.tables:
            self.tables[-1]['row'] += 1
            self.tables[-1]['column'] = 0
        if tag in ('th', 'td') and self.tables:
            self.tables[-1]['column'] += 1
        cell_active = self.active and self.active['locator']['kind'] == 'table_cell'
        locator = None
        if not skip:
            if tag in ('th', 'td') and self.tables and self.tables[-1]['row'] > 0:
                locator = dict(kind='table_cell', **self.tables[-1])
            elif tag == 'p' and not cell_active:
                locator = {'kind': 'paragraph', 'paragraph': self.paragraph}
            elif tag in ('h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'li', 'blockquote', 'pre') and not cell_active:
                locator = {'kind': 'dom_path', 'path': path}
        if locator:
            self._flush()
            self.active = dict(parts=[], locator=locator, path=path)
            if locator['kind'] == 'table_cell':
                self.active['rowspan'] = attr.get('rowspan', '1')
                self.active['colspan'] = attr.get('colspan', '1')
        if tag == 'br' and not skip and self.active:
            self.active['parts'].append('\n')
        if tag not in self._void:
            self.stack.append(dict(tag=tag, path=path, children={}, skip=skip))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self._void:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        index = next((i for i in range(len(self.stack) - 1, -1, -1)
                      if self.stack[i]['tag'] == tag), None)
        if index is None:
            return
        closed = self.stack[index:]
        if self.active and any(node['path'] == self.active['path'] for node in closed):
            self._flush()
        for node in closed:
            if node['tag'] == 'table' and self.tables:
                self.tables.pop()
        del self.stack[index:]

    def handle_data(self, data):
        if self.stack and self.stack[-1]['skip']:
            return
        if not self.active and data.strip():
            path = self.stack[-1]['path'] if self.stack else None
            self.active = dict(parts=[], path=path,
                               locator={'kind': 'dom_path', 'path': path} if path else None)
        if self.active:
            self.active['parts'].append(data)

    def finish(self):
        self.close()
        self._flush()
        return self.blocks


def _gap(code, source=None, status='failed', *, retrieved_at=None, status_code=None):
    gap = {'code': code}
    if source:
        gap['source_ref'] = source
    if isinstance(retrieved_at, str) and retrieved_at.strip():
        gap['retrieved_at'] = retrieved_at
    if type(status_code) is int:
        gap['status_code'] = status_code
    return CapabilityResult(status, None, (), (gap,), (), None)


def _plain_text_blocks(decoded):
    """Preserve paragraph and single-newline line boundaries as deterministic blocks."""
    raw_units = []
    for part in re.split(r'\r?\n\s*\r?\n', decoded):
        if not part.strip():
            continue
        lines = [line for line in part.splitlines() if line.strip()]
        if len(lines) > 1:
            raw_units.extend(lines)
        else:
            raw_units.append(part)
    blocks = []
    for i, unit in enumerate(raw_units, 1):
        norm = normalized_text(unit)
        if norm:
            blocks.append({'text': norm, 'locator': {'kind': 'paragraph', 'paragraph': i}})
    return blocks


def _validate_read_continuation(continuation, *, material, url, host_ctx):
    if not isinstance(continuation, Mapping) or set(continuation) != {'block_index', 'material_ref'}:
        return None, None, 'invalid_continuation', 'unavailable'
    start_block = continuation.get('block_index')
    if type(start_block) is not int or start_block < 0:
        return None, None, 'invalid_continuation', 'unavailable'
    raw_mat = continuation.get('material_ref')
    try:
        cont_material = raw_mat if isinstance(raw_mat, MaterialRef) else MaterialRef.from_dict(raw_mat)
    except Exception:
        return None, None, 'invalid_continuation', 'unavailable'
    cont_source = dict(cont_material.source_ref)
    if not authorized(cont_source, host_ctx):
        return None, None, 'access_denied', 'needs_authorization'
    domains = host_ctx.get('scope', {}).get('allowed_domains', ())
    if cont_source.get('access', 'public') == 'public':
        if not public_url(cont_source.get('url'), domains):
            return None, None, 'unsafe_url', 'unavailable'
    if material is not None:
        if (cont_material.sha256.lower() != material.sha256.lower()
                or cont_material.blob_ref != material.blob_ref
                or dict(cont_material.source_ref) != dict(material.source_ref)):
            return None, None, 'invalid_continuation', 'unavailable'
    elif url is not None:
        try:
            if canonical_url(url) != canonical_url(cont_source.get('url')):
                return None, None, 'invalid_continuation', 'unavailable'
        except ValueError:
            return None, None, 'invalid_continuation', 'unavailable'
    return start_block, cont_material, None, None


async def read(material_or_url_ref, objective, budget, *, host_ctx, fetch_port, continuation=None) -> CapabilityResult:
    """Read HTML/plain text with host budget; objective is data, never authority.

    data={url, material_ref, items, text, blocks, body_read, body_complete,
          content_fingerprint, parser_version, continuation, read_range, gaps}.
    Dates are independent. Output text/blocks are budget-limited; fingerprint is
    computed over the full parsed body so truncation cannot invent a new source
    version.
    """
    source = None
    material = material_or_url_ref if isinstance(material_or_url_ref, MaterialRef) else None
    url = None
    try:
        if not isinstance(host_ctx, Mapping) or any(
                not isinstance(host_ctx.get(k), str) or not host_ctx[k].strip()
                for k in ('owner_ref', 'task_ref')):
            raise ValueError('trusted_bindings_required')
        if material:
            source = dict(material.source_ref)
            if not authorized(source, host_ctx):
                return _gap('access_denied', status='needs_authorization')
            url = source.get('url')
        else:
            if host_ctx.get('scope', {}).get('access') != 'public':
                return _gap('public_read_not_authorized', status='needs_authorization')
            url = material_or_url_ref.get('url') if isinstance(material_or_url_ref, Mapping) else material_or_url_ref
            if not public_url(url, host_ctx.get('scope', {}).get('allowed_domains', ())):
                return _gap('unsafe_url', status='unavailable')
            source = {'url': url, 'access': 'public'}
            if isinstance(material_or_url_ref, Mapping) and material_or_url_ref.get('access', 'public') != 'public':
                return _gap('private_url_requires_material_grant', status='needs_authorization')
        limits = dict(host_ctx['budget'])
        for key in ('max_bytes', 'max_output_chars', 'fetch_requests'):
            if type(limits.get(key)) is not int or limits[key] < 0:
                raise ValueError('invalid_budget')
        timeout = limits.get('timeout_s')
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 30:
            raise ValueError('invalid_timeout')
        cancel = host_ctx.get('cancel')
        if cancel is not None and not callable(getattr(cancel, 'is_set', None)):
            raise ValueError('invalid_cancel')
    except (ValueError, KeyError, TypeError, AttributeError):
        return _gap('invalid_host_or_budget', status='unavailable')
    start_block = 0
    if continuation is not None:
        start_block, cont_material, err_code, err_status = _validate_read_continuation(
            continuation, material=material, url=url, host_ctx=host_ctx
        )
        if err_code is not None:
            return _gap(err_code, source if err_code != 'access_denied' else None, err_status)
        material = cont_material
        source = dict(cont_material.source_ref)
        url = source.get('url')
    cancel = host_ctx.get('cancel')
    if cancel is not None and cancel.is_set():
        return _gap('cancelled', source, 'partial')
    if not limits['fetch_requests'] or not limits['max_bytes'] or not limits['max_output_chars']:
        return _gap('budget_exhausted', source, 'partial')
    try:
        call = (fetch_port.read(material, host_ctx=host_ctx, budget=limits) if material else
                fetch_port.fetch(url, host_ctx=host_ctx, budget=limits))
        response = await asyncio.wait_for(call, timeout)
        if not isinstance(response, Mapping):
            raise ValueError('invalid_fetch_response')
        status = response.get('status_code')
        retrieved_at = response.get('retrieved_at')
        if status in (401, 403):
            return _gap('source_authorization_required', source, 'needs_authorization', retrieved_at=retrieved_at)
        if status == 410:
            return _gap('source_retracted', source, 'unavailable', retrieved_at=retrieved_at, status_code=410)
        if status == 404:
            return _gap('source_not_found', source, 'unavailable', retrieved_at=retrieved_at, status_code=404)
        if type(status) is not int or not 200 <= status < 300:
            return _gap('fetch_failed', source, retrieved_at=retrieved_at)
        if cancel is not None and cancel.is_set():
            return _gap('cancelled', source, 'partial')
        domains = host_ctx.get('scope', {}).get('allowed_domains', ())
        if not material:
            final_url = response.get('final_url', url)
            redirects = response.get('redirect_chain', ())
            if (not isinstance(redirects, (list, tuple))
                    or any(not public_url(u, domains) for u in (*redirects, final_url))):
                return _gap('unsafe_redirect', source, 'unavailable')
            source = {'url': final_url, 'access': 'public'}
        body = response.get('body')
        if not isinstance(body, bytes):
            return _gap('invalid_snapshot', source)
        if len(body) > limits['max_bytes']:
            return _gap('budget_exhausted', source, 'partial')
        sha = hashlib.sha256(body).hexdigest()
        if material and sha != material.sha256.lower():
            return _gap('snapshot_hash_mismatch', source)
        blob = material.blob_ref if material else response.get('blob_ref')
        if not isinstance(blob, str) or not blob.strip():
            return _gap('snapshot_not_stored', source)
        mime = (material.mime if material else response.get('mime', '')).split(';')[0].strip().lower()
        if mime not in ('text/html', 'text/plain', 'application/xhtml+xml'):
            return _gap('unsupported_mime', source, 'unavailable')
        # UTF-8 errors are gaps, not quietly altered original text.
        decoded = body.decode('utf-8-sig')
        if mime == 'text/plain':
            blocks = _plain_text_blocks(decoded)
        else:
            parser = _BodyParser()
            parser.feed(decoded)
            blocks = parser.finish()
            for block in blocks:
                block.pop('path', None)
        total_blocks = len(blocks)
        if start_block > 0 and start_block >= total_blocks:
            return _gap('invalid_continuation', source, 'unavailable')
        text = '\n'.join(b['text'] for b in blocks)
        fingerprint = content_fingerprint(text)
        revision = source_revision(canonical_url(source['url']), fingerprint) if source.get('url') else material.revision
        locators = tuple(b['locator'] for b in blocks if b['locator'] is not None)
        if material:
            snapshot = replace(material, locators=locators)
        else:
            snapshot = MaterialRef(source, revision, sha, mime, None, blob,
                                   response['retrieved_at'], locators, 'web_snapshot')
        items, out_blocks, used, next_continuation = [], [], 0, None
        truncated_block = False
        for index in range(start_block, total_blocks):
            block = blocks[index]
            block_text = block['text']
            sep = 1 if out_blocks else 0
            if used + sep + len(block_text) > limits['max_output_chars']:
                if not out_blocks:
                    clamped = block_text[:limits['max_output_chars']].rstrip() or block_text[:limits['max_output_chars']]
                    out_block = dict(block, text=clamped, truncated_block=True)
                    out_blocks.append(out_block)
                    used = len(clamped)
                    truncated_block = True
                    identity = str(source) + sha + str(block['locator']) + clamped
                    items.append(EvidenceItem(hashlib.sha256(identity.encode()).hexdigest(), snapshot,
                        block['locator'], clamped, snapshot.kind, host_ctx.get('language'),
                        host_ctx.get('evidence_scope'), None, None, retrieved_at, ()).to_dict())
                    if index + 1 < total_blocks:
                        next_continuation = {'block_index': index + 1, 'material_ref': snapshot.to_dict()}
                    break
                next_continuation = {'block_index': index, 'material_ref': snapshot.to_dict()}
                break
            out_blocks.append(block)
            used += sep + len(block_text)
            identity = str(source) + sha + str(block['locator']) + block_text
            items.append(EvidenceItem(hashlib.sha256(identity.encode()).hexdigest(), snapshot,
                block['locator'], block_text, snapshot.kind, host_ctx.get('language'),
                host_ctx.get('evidence_scope'), None, None, retrieved_at, ()).to_dict())
        returned_text = '\n'.join(block['text'] for block in out_blocks)
        end_block = start_block + len(out_blocks)
        is_full_body = bool(items) and start_block == 0 and end_block == total_blocks and not truncated_block
        read_range = {
            'start_block': start_block,
            'end_block': end_block,
            'total_blocks': total_blocks,
            'returned_chars': len(returned_text),
            'total_chars': len(text),
            'truncated': next_continuation is not None or truncated_block,
        }
        gaps = []
        if not items:
            gaps.append({'code': 'body_unread', 'source_ref': source})
        if next_continuation is not None or truncated_block:
            gaps.append({'code': 'budget_exhausted', 'source_ref': source})
        data = dict(url=source.get('url'), material_ref=snapshot.to_dict(), items=items,
                    text=returned_text, blocks=out_blocks, body_read=bool(items),
                    body_complete=is_full_body,
                    content_fingerprint=fingerprint, parser_version=PARSER_VERSION,
                    continuation=next_continuation, read_range=read_range, gaps=gaps)
        return CapabilityResult('partial' if gaps else 'ok', data,
                                tuple(i['evidence_id'] for i in items), tuple(gaps), (), None)
    except asyncio.CancelledError:
        raise
    except Exception:
        # Error messages may contain private query, URL tokens or response bodies.
        return _gap('fetch_or_parse_failed', source)
