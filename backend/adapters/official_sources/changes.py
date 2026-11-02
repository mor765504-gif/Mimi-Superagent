"""Offline directional change detection, using host-owned injected I/O ports."""
import hashlib
from collections.abc import Mapping
from urllib.parse import urlsplit

from adapters.capability_contracts import CapabilityResult, SourceProfile, MaterialRef, EvidenceItem
from adapters.capability_contracts.models import timestamp
from adapters.public_research.evidence import public_url
from .catalog import reject_bindings
from .normalize import extract_html, clean_url

TIMEOUT_S = 30
MAX_BYTES = 2 * 1024 * 1024


class FetchError(Exception):
    def __init__(self, kind):
        if kind not in ('timeout', 'network', 'too_large', 'blocked_redirect'):
            raise ValueError('undeclared fetch failure kind')
        self.kind = kind
        super().__init__(kind)


def _checkpoint(payload):
    cleaned = reject_bindings(payload)
    if not isinstance(cleaned, dict):
        raise ValueError('checkpoint must be URL-keyed object')
    required = {'revision', 'section_hashes', 'last_success_at', 'revision_chain'}
    for url, item in cleaned.items():
        if not public_url(url) or not isinstance(item, dict) or set(item) != required:
            raise ValueError('invalid checkpoint shape')
        if not isinstance(item['section_hashes'], dict) or not isinstance(item['revision_chain'], list):
            raise ValueError('invalid section hashes/revision chain')
        values = [item['revision'], *item['section_hashes'].values(), *item['revision_chain']]
        if any(not isinstance(v, str) or len(v) != 64 or any(c not in '0123456789abcdef' for c in v) for v in values):
            raise ValueError('invalid checkpoint fingerprint')
        timestamp(item['last_success_at'], 'last_success_at', nullable=False)
    return cleaned


def check_updates(source_profile, checkpoint, *, fetch_port, snapshot_sink, host_ctx, clock) -> CapabilityResult:
    """No persistence; host must save successful returned snapshots/checkpoints."""
    if isinstance(source_profile, SourceProfile):
        source_profile.validate()
        profile = source_profile
    else:
        profile = SourceProfile.from_dict(reject_bindings(source_profile))
    if not isinstance(host_ctx, Mapping):
        raise ValueError('host_ctx must be a trusted host mapping')
    next_checkpoint = _checkpoint(checkpoint)
    data = dict(changes=[], next_checkpoint=next_checkpoint, notices=[], conflicts=[])
    if not profile.official_urls:
        return CapabilityResult('unavailable', data, (), ('no_verified_official_url',), (), None)
    now = clock()
    timestamp(now, 'retrieved_at', nullable=False)
    gaps, evidence_refs, successful, changed, parsed_pages = [], [], 0, False, {}
    for url in profile.official_urls:
        old = next_checkpoint.get(url)
        notice = (profile.topic or '').lower() in ('notice', 'announcement', 'notices', 'announcements', '通告', '公告')
        item = dict(url=url, change='unreachable', sections_added=[], sections_removed=[], sections_changed=[],
            published_at=None, effective_at=None, retrieved_at=None, material_ref=None, evidence_items=[])
        try:
            if not public_url(url):
                raise FetchError('blocked_redirect')
            response = fetch_port.fetch(url, timeout_s=TIMEOUT_S, max_bytes=MAX_BYTES)
            final_url = response['final_url']
            if not public_url(final_url) or urlsplit(final_url).hostname.lower().rstrip('.') != urlsplit(url).hostname.lower().rstrip('.'):
                raise FetchError('blocked_redirect')
            status = response['status']
            if status in (404, 410):
                raise FetchErrorForResult('http_404')
            if type(status) is not int or not 200 <= status < 300:
                raise FetchErrorForResult('http_' + str(status))
            item['retrieved_at'] = now
            media_type = response['content_type'].split(';', 1)[0].strip().lower()
            if media_type not in ('text/html', 'application/xhtml+xml'):
                raise FetchErrorForResult('unsupported_content_type')
            body = response['body']
            if not isinstance(body, bytes):
                raise FetchErrorForResult('body_unread')
            if len(body) > MAX_BYTES:
                raise FetchError('too_large')
            parsed = extract_html(body, final_url)
            if not parsed['sections']:
                raise FetchErrorForResult('body_unread')
            notice = notice or parsed['is_notice']
            parsed_pages[url] = (parsed, notice)
            hashes = parsed['section_hashes']
            previous_hashes = old['section_hashes'] if old else {}
            item.update(change=('first_seen' if old is None else
                'unchanged' if old['revision'] == parsed['revision'] else 'new_version'),
                published_at=parsed['published_at'], effective_at=parsed['effective_at'],
                sections_added=[key for key in hashes if key not in previous_hashes],
                sections_removed=[key for key in previous_hashes if key not in hashes],
                sections_changed=[key for key in hashes if key in previous_hashes and hashes[key] != previous_hashes[key]])
            if item['change'] != 'unchanged':
                try:
                    blob_ref = snapshot_sink.put(body, media_type)
                    material = MaterialRef(source_ref=dict(source_id=profile.source_id, url=url),
                        revision=parsed['revision'], sha256=hashlib.sha256(body).hexdigest(), mime=media_type,
                        original_name=None, blob_ref=blob_ref, fetched_at=now,
                        locators=tuple(s['locator'] for s in parsed['sections']), kind='web_snapshot')
                except (OSError, ValueError):
                    raise FetchErrorForResult('snapshot_failed') from None
                item['material_ref'] = material.to_dict()
                for section in parsed['sections']:
                    evidence = EvidenceItem(evidence_id=hashlib.sha256((url + parsed['revision'] + section['key']).encode()).hexdigest(),
                        material_ref=material, locator=section['locator'], excerpt=section['text'],
                        evidence_kind='web_snapshot', language=profile.language, scope=profile.campus,
                        published_at=parsed['published_at'], effective_at=parsed['effective_at'], retrieved_at=now,
                        derivation_refs=())
                    item['evidence_items'].append(evidence.to_dict())
                    evidence_refs.append(evidence.to_dict())
                changed = True
            chain = list(old['revision_chain']) if old else []
            if old and old['revision'] not in chain:
                chain.append(old['revision'])
            if parsed['revision'] not in chain:
                chain.append(parsed['revision'])
            next_checkpoint[url] = dict(revision=parsed['revision'], section_hashes=hashes,
                                        last_success_at=now, revision_chain=chain)
            successful += 1
        except (FetchError, FetchErrorForResult) as exc:
            gaps.append(exc.kind)
            parsed_pages.pop(url, None)
            item.update(change='unreachable', sections_added=[], sections_removed=[], sections_changed=[],
                        material_ref=None, evidence_items=[])
        if notice:
            item['relates_to'] = None
            data['notices'].append(item)
        else:
            data['changes'].append(item)
    # Only observed links establish relations. Divergent matching blocks are
    # reported as potential conflicts, never interpreted as a rule replacement.
    for item in data['notices']:
        current = parsed_pages.get(item['url'])
        if current is None:
            continue
        parsed = current[0]
        rule_urls = [change['url'] for change in data['changes']]
        related = [url for url in rule_urls if clean_url(url) in parsed['links']]
        if len(related) == 1:
            item['relates_to'] = related[0]
        for rule_url in related:
            if rule_url not in parsed_pages:
                continue  # Link relation survives failure; conflict needs read text.
            def local_key(key):
                hierarchy, tag, ordinal = key.rsplit('|', 2)
                return hierarchy.rsplit(' / ', 1)[-1], tag, ordinal
            rules = {local_key(key): fingerprint for key, fingerprint in
                     parsed_pages[rule_url][0]['section_hashes'].items()}
            divergent = [key for key, fingerprint in parsed['section_hashes'].items()
                         if local_key(key) in rules and fingerprint != rules[local_key(key)]]
            if divergent:
                data['conflicts'].append(dict(rule_url=rule_url, notice_url=item['url'],
                    sections=divergent, kind='potential_content_conflict', resolution='unresolved'))
    if gaps:
        status = 'partial' if successful else 'unavailable'
    else:
        status = 'ok' if changed else 'empty'
    # capability/v1 prohibits data on empty. Never forge an alternative contract
    # or smuggle checkpoints through evidence_refs; I0/C0 must resolve this gap.
    return CapabilityResult(status, None if status == 'empty' else data,
                            tuple(evidence_refs), tuple(gaps), (), None)


class FetchErrorForResult(Exception):
    """Internal non-transport failure; no exception text enters result data."""
    def __init__(self, kind):
        self.kind = kind
        super().__init__(kind)
