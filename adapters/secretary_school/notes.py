"""Reject unsupported quotes; Core repeats validation at the canonical boundary."""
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


def check_note(payload, source):
    if isinstance(payload, dict) and payload.get('locator') == strict_locator(source['locator']):
        payload = dict(payload, locator=dict(source['locator']))
    validate_note(payload, source['text'], source['source_ref'], source['locator'])
    return payload
