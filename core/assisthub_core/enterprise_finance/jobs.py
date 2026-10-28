"""Fixture processing operations over a Core-writer-compatible fake port."""
from decimal import Decimal, InvalidOperation


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def save_revision(repo, document_id, expected, revision, cells):
    if not _text(document_id) or not isinstance(cells, list):
        raise ValueError('invalid document or cells')
    fields = {'document_id', 'revision', 'page', 'table', 'row', 'column', 'text', 'verification_status'}
    seen = set()
    for cell in cells:
        if not isinstance(cell, dict) or set(cell) != fields or cell['document_id'] != document_id or cell['revision'] != revision:
            raise ValueError('invalid cell identity or fields')
        coords = tuple(cell[k] for k in ('page', 'table', 'row', 'column'))
        if any(type(n) is not int or n < 1 for n in coords) or coords in seen or not isinstance(cell['text'], str) or cell['verification_status'] != 'unverified':
            raise ValueError('invalid cell')
        seen.add(coords)
    repo.create_revision(document_id, expected, revision, cells)


def begin_processing(repo, key, document_id, revision):
    if not _text(key):
        raise ValueError('invalid key')
    return repo.begin(key, document_id, revision)


def edit_cell(repo, request):
    """Apply or replay an F03-D revision request on the Core writer."""
    if not isinstance(request, dict) or set(request) != {'document_id', 'revision', 'cell', 'text', 'request_key'}:
        raise ValueError('invalid edit request')
    if not all(_text(request[k]) for k in ('document_id', 'revision', 'request_key')) or not isinstance(request['text'], str):
        raise ValueError('invalid edit identity or text')
    cell = request['cell']
    coords = ('page', 'table', 'row', 'column')
    if not isinstance(cell, dict) or any(type(cell.get(k)) is not int or cell[k] < 1 for k in coords):
        raise ValueError('invalid cell locator')
    if cell.get('document_id') != request['document_id'] or cell.get('revision') != request['revision']:
        raise ValueError('cell identity mismatch')
    return repo.edit_cell(request)


def complete_processing(repo, key, attempt, facts):
    if not isinstance(facts, list):
        raise ValueError('invalid facts')
    for fact in facts:
        if not isinstance(fact, dict) or set(fact) != {'value', 'currency', 'unit', 'period'} or not all(_text(fact[k]) for k in ('currency', 'unit', 'period')):
            raise ValueError('invalid fact')
        value = fact['value']
        if value is not None:
            if not _text(value):
                raise ValueError('invalid value')
            try:
                if not Decimal(value).is_finite():
                    raise ValueError('invalid value')
            except InvalidOperation as exc:
                raise ValueError('invalid value') from exc
    return repo.complete(key, attempt, facts)


def complete_sourced_processing(repo, key, attempt, document_id, revision, facts):
    """Complete with caller-associated C-F sources; association is unverified.

    Each fact is {id, payload, sources}. The repository validates the exact
    job binding and source cells atomically with completion.
    """
    if not all(_text(x) for x in (key, document_id, revision)) or type(attempt) is not int or attempt < 1:
        raise ValueError('invalid completion binding')
    return repo.complete(key, attempt, {'type': 'sourced-evidence/1', 'job_key': key,
                         'document_id': document_id, 'revision': revision,
                         'attempt': attempt, 'facts': facts})


def validate_sourced_result(result, key, attempt, document_id, revision, cells):
    """Validate stored associations against the exact saved C-F cells."""
    from .answers import _snapshot
    if (type(attempt) is not int or attempt < 1 or not isinstance(result, dict) or set(result) != {'type', 'job_key', 'document_id', 'revision', 'attempt', 'facts'}
            or result['type'] != 'sourced-evidence/1' or result['job_key'] != key
            or result['document_id'] != document_id or result['revision'] != revision
            or type(result['attempt']) is not int or result['attempt'] != attempt):
        raise ValueError('invalid evidence binding')
    class Snapshot:
        def read_revision(self, customer, document, rev):
            return {'document_id': document_id, 'revision': revision, 'facts': result['facts']}
    snapshot = _snapshot(Snapshot(), None, document_id, revision)
    if not isinstance(cells, list):
        raise ValueError('revision is not a cell list')
    for fact in snapshot['facts']:
        for source in fact['sources']:
            if source not in cells:
                raise ValueError('source is not a saved cell')
    return snapshot
