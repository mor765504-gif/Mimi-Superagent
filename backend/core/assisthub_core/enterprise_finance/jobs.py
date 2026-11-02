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


def _initial_import_identity(binding, request_key, intent, document_id):
    """Validate the host-projected identity; generation is never a receipt key."""
    import json
    if type(binding) is not dict or set(binding) != {'customer','principal','profile','session','generation'}:
        raise ValueError('invalid_import_binding')
    if any(not _text(binding[k]) or len(binding[k]) > 256 for k in ('customer','principal','profile','session')):
        raise ValueError('invalid_import_binding')
    if type(binding['generation']) is not int or binding['generation'] < 1:
        raise ValueError('invalid_import_binding')
    if not _text(request_key) or len(request_key) > 256 or not _text(document_id):
        raise ValueError('invalid_import_identity')
    if type(intent) is not dict or set(intent) != {'upload_key','material','pages'}:
        raise ValueError('invalid_import_intent')
    pages = intent['pages']
    if (not _text(intent['upload_key']) or type(intent['material']) is not dict or not intent['material']
            or type(pages) is not list or not 1 <= len(pages) <= 10
            or any(type(p) is not int or p < 1 for p in pages) or len(set(pages)) != len(pages)):
        raise ValueError('invalid_import_intent')
    # Only a complete, registered UI26 AttachmentMaterials original shape is
    # admissible. This validates identity, not native or enterprise authority.
    import hashlib
    import re
    from adapters.capability_contracts import MaterialRef
    material = intent['material']
    try:
        ref = MaterialRef.from_dict(material)
        ref.validate()
        canonical_ref = ref.to_dict()
    except (ValueError, TypeError, KeyError) as exc:
        raise ValueError('invalid_initial_import_material') from exc
    source = canonical_ref['source_ref']
    upload_key = intent['upload_key']
    name = canonical_ref['original_name']
    if (canonical_ref != material or type(source) is not dict or
            set(source) != {'surface','session_id','request_key'} or
            source['surface'] != 'ui26-attachments' or
            not _text(source['session_id']) or len(source['session_id']) > 256 or
            not re.fullmatch(r'[A-Za-z0-9_-]{1,160}', upload_key) or
            source['request_key'] != upload_key or canonical_ref['revision'] != upload_key or
            canonical_ref['kind'] != 'original' or canonical_ref['mime'] != 'application/pdf' or
            canonical_ref['locators'] != [] or type(name) is not str or not name.strip() or
            len(name) > 255 or any(ord(c) < 32 or c in '/\\' for c in name) or
            not re.fullmatch(r'[0-9a-f]{64}', canonical_ref['sha256'])):
        raise ValueError('invalid_initial_import_material')
    # Match the existing AttachmentMaterials scope-derived immutable blob_ref.
    scoped = json.dumps([binding['principal'],binding['profile'],source['session_id'],
                         upload_key,canonical_ref['sha256']], ensure_ascii=False,
                        sort_keys=True,separators=(',', ':'))
    expected_blob = 'blob:ui26-attachments/' + hashlib.sha256(scoped.encode('utf-8')).hexdigest()
    if canonical_ref['blob_ref'] != expected_blob:
        raise ValueError('invalid_initial_import_material_scope')
    encoded = json.dumps(intent,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
    if json.loads(encoded) != intent:
        raise ValueError('invalid_import_intent')
    return (binding['customer'],binding['principal'],binding['profile'],request_key), encoded


def _initial_authorize(check_authority, binding, intent):
    from copy import deepcopy
    if not callable(check_authority) or check_authority(deepcopy(binding),deepcopy(intent)) is not True:
        raise PermissionError('initial_import_authorization_denied')


def initial_import_status(repo, binding, request_key, intent, document_id, check_authority):
    """Lookup only with a caller-held current native authority fence; never parse."""
    import json
    from copy import deepcopy
    from .repository import SQLiteRepository
    binding = deepcopy(binding)
    identity, encoded = _initial_import_identity(binding,request_key,intent,document_id)
    intent = json.loads(encoded)
    with repo._transaction():
        owned = SQLiteRepository(repo.store,caller_owned=True)
        _initial_authorize(check_authority,binding,intent)
        result = owned.lookup_initial_import(identity,encoded,document_id)
        _initial_authorize(check_authority,binding,intent)
        return result


def first_import(repo, binding, request_key, intent, document_id, revision, produce, check_authority):
    """Commit parser output and receipt atomically; caller holds authority fence.

    produce(doc, revision) must return actual parser-derived (cells, sourced facts).
    Caller acknowledges the returned receipt only after the outermost commit.
    If repo is caller-owned, the caller retains that commit responsibility.
    """
    import hashlib
    import json
    from copy import deepcopy
    from .answers import evidence_digest
    from .repository import SQLiteRepository
    binding = deepcopy(binding)
    identity, encoded = _initial_import_identity(binding,request_key,intent,document_id)
    intent = json.loads(encoded)
    if not _text(revision) or not callable(produce):
        raise ValueError('invalid_initial_import_producer')
    with repo._transaction():
        owned = SQLiteRepository(repo.store,caller_owned=True)
        _initial_authorize(check_authority,binding,intent)
        prior = owned.lookup_initial_import(identity,encoded,document_id)
        if prior is not None:
            _initial_authorize(check_authority,binding,intent)
            return prior
        # An existing document without this exact committed receipt must never
        # be used to backfill or manufacture an initial import receipt.
        if repo.store.conn.execute('SELECT 1 FROM finance_documents WHERE document_id=?',(document_id,)).fetchone():
            raise ValueError('initial_import_existing_document')
        cells, facts = produce(document_id,revision)
        if (not isinstance(cells, list) or not cells or
                any(not isinstance(cell, dict) or cell.get('page') not in intent['pages'] for cell in cells)):
            raise ValueError('initial_import_unapproved_page')
        save_revision(owned,document_id,None,revision,cells)
        key_bytes = owned._json(list(identity)).encode('utf-8')
        job_key = 'first-import/1:' + hashlib.sha256(key_bytes).hexdigest()
        job = begin_processing(owned,job_key,document_id,revision)
        if job['attempt'] != 1 or job['state'] != 'running':
            raise ValueError('initial_import_partial_state')
        complete_sourced_processing(owned,job_key,1,document_id,revision,facts)
        evidence = owned.read_completed_evidence(document_id,revision,job_key)
        receipt = owned.record_initial_import(identity,encoded,document_id,revision,job_key,1,evidence_digest(evidence))
        _initial_authorize(check_authority,binding,intent)
        return receipt
