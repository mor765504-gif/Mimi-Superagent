"""Reject unsupported quotes; Core repeats validation at the canonical boundary."""
from copy import deepcopy
from assisthub_core.learning.contracts import NOTE_FIELDS, validate_note

# Union of the fields actually emitted by reader.read_book. Absent locator fields
# travel as null for strict output; check_note restores the exact host locator.
LOCATOR_TYPES = {'format': 'string', 'page_index': 'integer', 'spine_index': 'integer',
                 'href': 'string', 'heading_path': 'array', 'section': 'integer',
                 'part': 'integer', 'text_hash': 'string', 'content_format': 'string',
                 'converter': 'string', 'source_text_hash': 'string', 'page_markdown_hash': 'string'}
LOCATOR_SCHEMA = {
    'type': 'object', 'additionalProperties': False, 'required': list(LOCATOR_TYPES),
    'properties': {key: dict(type=[kind, 'null'], **(
        {'items': {'type': 'string'}} if kind == 'array' else {}))
        for key, kind in LOCATOR_TYPES.items()}}


def strict_locator(locator):
    if set(locator) - set(LOCATOR_TYPES):
        raise ValueError('unsupported_locator_field')
    return {key: locator.get(key) for key in LOCATOR_TYPES}


BOOK_NOTE_SCHEMA = {
    'type':'object', 'additionalProperties':False,
    'required':sorted(NOTE_FIELDS),
    'properties':{
        name: (LOCATOR_SCHEMA if name=='locator' else
               {'type':'array','items':{'type':'string'}} if name in ('unknowns','disagreements') else
               {'type':['string','null']}) for name in NOTE_FIELDS
    },
}
BOOK_NOTE_SCHEMA['properties']['source_ref']['description'] = (
    'Copy input.source_ref unchanged. Do not replace, abbreviate, translate or invent this host reference.')
BOOK_NOTE_SCHEMA['properties']['locator'] = dict(LOCATOR_SCHEMA, description=(
    'Copy input.locator unchanged, including null fields. Do not guess or recalculate page indices or hashes.'))
BOOK_NOTE_SCHEMA['properties']['supporting_excerpt']['description'] = (
    'Required nonempty exact contiguous substring of input.text, at most 8000 characters. '
    'Do not translate, paraphrase, normalize whitespace or punctuation, remove Markdown, '
    'join separate passages, or add ellipses. Preserve line breaks and spaces using JSON escaping. '
    'Keep interpretation and proposed applications in their separate fields.')
BOOK_NOTE_SCHEMA['properties']['supporting_excerpt']['type'] = 'string'
BOOK_NOTE_SCHEMA['properties']['author_claim']['description'] = (
    'State one substantive idea taught by the source, grounded in the selected excerpt. '
    'Do not merely describe the file, page, layout, or topic list. Use null if the source teaches no such idea.')
BOOK_NOTE_SCHEMA['properties']['secretary_application_proposal']['description'] = (
    'Propose a concrete secretary-work application of that idea, clearly as your proposal, '
    'not a quotation or verified author instruction. Use null when no supported application is possible.')


def book_note_schema(text):
    """Offer bounded verbatim choices; never fill or repair a model quotation."""
    if len(text) <= 240 and text.strip():
        excerpts = [text]
    else:
        # Keep original spacing/punctuation inside each candidate. Long lines
        # are sliced, not joined to other passages or normalized.
        excerpts = [line[start:start+240] for line in text.splitlines()
                    if not line.startswith('## PDF page ')
                    for start in range(0, len(line), 240)
                    if line[start:start+240].strip() and len(line[start:start+240].strip()) >= 20]
        if not excerpts:
            excerpts = [line[start:start+240] for line in text.splitlines()
                        if not line.startswith('## PDF page ')
                        for start in range(0, len(line), 240)
                        if line[start:start+240].strip()]
        excerpts = list(dict.fromkeys(excerpts))
        if len(excerpts) > 6:
            excerpts = [excerpts[i*(len(excerpts)-1)//5] for i in range(6)]
    schema = deepcopy(BOOK_NOTE_SCHEMA)
    if excerpts:
        prop = schema['properties']['supporting_excerpt']
        prop['enum'] = excerpts
        prop['description'] += ' Select one supplied verbatim excerpt of substantive book content to ground a concrete learning point; analyze the full input.text. Page/converter labels are not learning evidence.'
    return schema


def note_failure_codes(error, payload, source):
    """Persist only fixed validation reasons/field names, never rejected text or exception details."""
    codes = ['note_evidence_invalid']
    reason = str(error)
    if reason not in {'invalid_note_shape', 'source_locator_mismatch', 'invalid_note_field',
                      'note_too_large', 'invalid_note_list', 'excerpt_not_in_unit'}:
        return codes
    codes.append('note_validation:' + reason)
    fields = []
    if isinstance(payload, dict):
        if reason == 'source_locator_mismatch':
            if payload.get('source_ref') != source['source_ref']:
                fields.append('source_ref')
            if payload.get('locator') not in (source['locator'], strict_locator(source['locator'])):
                fields.append('locator')
        elif reason == 'excerpt_not_in_unit':
            fields.append('supporting_excerpt')
        elif reason in ('invalid_note_field', 'note_too_large'):
            for field in sorted(NOTE_FIELDS - {'locator', 'disagreements', 'unknowns'}):
                value = payload.get(field)
                if ((reason == 'invalid_note_field' and value is not None and not isinstance(value, str)) or
                        (reason == 'note_too_large' and isinstance(value, str) and len(value) > 8000)):
                    fields.append(field)
        elif reason == 'invalid_note_list':
            for field in ('disagreements', 'unknowns'):
                value = payload.get(field)
                if (not isinstance(value, list) or len(value) > 50 or
                        any(not isinstance(item, str) or len(item) > 2000 for item in value)):
                    fields.append(field)
    return codes + ['note_field:' + field for field in fields]


def check_note(payload, source):
    if isinstance(payload, dict) and payload.get('locator') == strict_locator(source['locator']):
        payload = dict(payload, locator=dict(source['locator']))
    validate_note(payload, source['text'], source['source_ref'], source['locator'])
    return payload
