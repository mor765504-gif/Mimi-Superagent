"""Reject unsupported quotes; Core repeats validation at the canonical boundary."""
from assisthub_core.learning.contracts import NOTE_FIELDS, validate_note

BOOK_NOTE_SCHEMA = {
    'type':'object', 'additionalProperties':False,
    'required':sorted(NOTE_FIELDS),
    'properties':{
        name: ({'type':'object'} if name=='locator' else
               {'type':'array','items':{'type':'string'}} if name in ('unknowns','disagreements') else
               {'type':['string','null']}) for name in NOTE_FIELDS
    },
}


def check_note(payload, source):
    validate_note(payload, source['text'], source['source_ref'], source['locator'])
    return payload
