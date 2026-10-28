"""Fixture-level grounded minutes; generation and authority are injected.

References establish provenance, not semantic entailment or factual accuracy.
No task creation or production authority is implemented here.
"""
from copy import deepcopy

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
