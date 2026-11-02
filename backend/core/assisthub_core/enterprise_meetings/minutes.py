"""Grounded minutes; generation and authority are injected.

References establish provenance, not semantic entailment or factual accuracy.
No task creation or production authority is implemented here.
"""
from copy import deepcopy
import json

KINDS = ('decisions', 'disagreements', 'unresolved', 'actions')


def generate_minutes(transcript, request, authority, generator, repository, key):
    """Generate once for an immutable transcript snapshot; retry returns saved result.

    Authority must explicitly allow the exact request on each invocation, including
    retries. The caller supplies a trusted authority and a fixed revision snapshot.
    """
    t = deepcopy(transcript)
    if (not isinstance(t, dict) or set(t) != {'transcript_id', 'revision', 'segments'}
        or not isinstance(t['transcript_id'], str) or not t['transcript_id'].strip()
        or t['transcript_id'] != t['transcript_id'].strip()
        or type(t['revision']) is not int or t['revision'] < 1
        or not isinstance(t['segments'], list)):
        raise ValueError('invalid transcript')
    previous = -1
    for s in t['segments']:
        if (not isinstance(s, dict) or set(s) != {'text', 'start_ms', 'end_ms'}
            or not isinstance(s['text'], str) or not s['text'].strip()
            or type(s['start_ms']) is not int or type(s['end_ms']) is not int
            or s['start_ms'] < previous or s['end_ms'] < s['start_ms']):
            raise ValueError('invalid segment')
        previous = s['start_ms']
    if not isinstance(key, str) or not key.strip():
        raise ValueError('invalid key')
    domain_id = request.get('domain_id') if isinstance(request, dict) else None
    if not isinstance(domain_id, str) or not domain_id.strip() or domain_id != domain_id.strip():
        raise ValueError('invalid domain_id')
    expected = {'domain_id': domain_id, 'transcript_id': t['transcript_id'], 'revision': t['revision'], 'action': 'generate_minutes'}
    if request != expected or authority(deepcopy(expected)) is not True:
        raise PermissionError('authority did not allow exact request')
    prior = repository.get(domain_id, key)
    if prior is not None:
        if prior['transcript'] != t or prior['request'] != expected:
            raise ValueError('idempotency key conflict')
        return deepcopy(prior['minutes'])
    output = generator(deepcopy(t))
    if not isinstance(output, dict) or set(output) != set(KINDS):
        raise ValueError('invalid generation result')
    result = {kind: [] for kind in KINDS}
    for kind in KINDS:
        if not isinstance(output[kind], list):
            raise ValueError('invalid section')
        for item in output[kind]:
            if (not isinstance(item, dict) or set(item) != {'text', 'segment_indices'}
                or not isinstance(item['text'], str) or not item['text'].strip()
                or not isinstance(item['segment_indices'], list) or not item['segment_indices']
                or any(type(i) is not int or i < 0 or i >= len(t['segments']) for i in item['segment_indices'])
                or len(set(item['segment_indices'])) != len(item['segment_indices'])):
                raise ValueError('invalid source reference')
            result[kind].append({'text': item['text'], 'domain_id': domain_id, 'transcript_id': t['transcript_id'],
                                 'revision': t['revision'], 'segment_indices': list(item['segment_indices'])})
    record = {'domain_id': domain_id, 'transcript': t, 'request': expected, 'minutes': result}
    return repository.put_if_absent(domain_id, key, record)['minutes']


class MinutesUnconfigured(RuntimeError):
    """The host has not supplied a generation callable."""


class MinutesService:
    """Minutes port over domain-bound transcript and caller-owned minutes ports.

    The host authorizes each request and owns the connection, serialization and
    transaction (including commit/rollback). Both repositories must use that
    same authorized domain and connection. Only the current transcript revision
    is eligible. A generator is a trusted host callable, not a request field.
    load() never generates; generate() returns only after persistence succeeds.
    """
    def __init__(self, transcript_repository, minutes_repository, authority, generator=None):
        if not callable(authority) or (generator is not None and not callable(generator)):
            raise ValueError('invalid authority or generator')
        self.transcripts = transcript_repository
        self.minutes = minutes_repository
        self.authority = authority
        self.generator = generator

    def _selected(self, request, action):
        if (not isinstance(request, dict) or set(request) != {'transcript_id', 'revision'}
            or not isinstance(request['transcript_id'], str) or not request['transcript_id'].strip()
            or request['transcript_id'] != request['transcript_id'].strip()
            or type(request['revision']) is not int or request['revision'] < 1):
            raise ValueError('invalid minutes request')
        domain = self.transcripts.domain_id
        if not isinstance(domain, str) or not domain.strip() or domain != domain.strip():
            raise ValueError('invalid domain_id')
        authorized = dict(domain_id=domain, transcript_id=request['transcript_id'],
                          revision=request['revision'], action=action)
        if self.authority(deepcopy(authorized)) is not True:
            raise PermissionError('authority did not allow exact request')
        revision = self.transcripts.latest(request['transcript_id'])
        if revision is None or revision.revision != request['revision']:
            raise ValueError('current transcript revision not found')
        snapshot = {'transcript_id': revision.transcript_id, 'revision': revision.revision,
                    'segments': [{'text': s.text, 'start_ms': s.start_ms, 'end_ms': s.end_ms}
                                 for s in revision.segments]}
        key = json.dumps(['minutes', snapshot['transcript_id'], snapshot['revision']],
                         ensure_ascii=False, separators=(',', ':'))
        return domain, snapshot, key

    @staticmethod
    def _view(domain, snapshot, sections):
        # M03-A's sourcedMinutes consumes segmentIndexes; it derives source text
        # and timestamps from this exact snapshot, never from generator output.
        if not isinstance(sections, dict) or set(sections) != set(KINDS):
            raise ValueError('invalid stored sections')
        for kind in KINDS:
            if not isinstance(sections[kind], list):
                raise ValueError('invalid stored section')
            for item in sections[kind]:
                if (not isinstance(item, dict) or set(item) != {'text', 'domain_id', 'transcript_id', 'revision', 'segment_indices'}
                    or not isinstance(item['text'], str) or not item['text'].strip()
                    or item['domain_id'] != domain or item['transcript_id'] != snapshot['transcript_id']
                    or type(item['revision']) is not int or item['revision'] != snapshot['revision']
                    or not isinstance(item['segment_indices'], list) or not item['segment_indices']
                    or any(type(i) is not int or i < 0 or i >= len(snapshot['segments']) for i in item['segment_indices'])
                    or len(set(item['segment_indices'])) != len(item['segment_indices'])):
                    raise ValueError('invalid stored source reference')
        return {'transcript': deepcopy(snapshot), 'sections': {
            kind: [{'text': item['text'], 'segmentIndexes': list(item['segment_indices'])}
                   for item in sections[kind]] for kind in KINDS}}

    def load(self, request):
        domain, snapshot, key = self._selected(request, 'load_minutes')
        record = self.minutes.get(domain, key)
        if record is None:
            return None
        if record['transcript'] != snapshot:
            raise ValueError('stored transcript mismatch')
        return self._view(domain, snapshot, record['minutes'])

    def generate(self, request):
        domain, snapshot, key = self._selected(request, 'generate_minutes')
        expected = dict(domain_id=domain, transcript_id=snapshot['transcript_id'],
                        revision=snapshot['revision'], action='generate_minutes')
        def generate(value):
            if self.generator is None:
                raise MinutesUnconfigured('minutes generator unconfigured')
            return self.generator(value)
        sections = generate_minutes(snapshot, expected, self.authority, generate, self.minutes, key)
        return self._view(domain, snapshot, sections)
