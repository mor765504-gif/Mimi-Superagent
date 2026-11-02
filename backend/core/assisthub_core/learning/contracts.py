"""P5 validation shared with its bounded worker; no model output grants authority."""
import hashlib
import json
import re
import unicodedata


class LearningError(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise LearningError(reason)


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def normalized(text):
    return unicodedata.normalize('NFKC', text).casefold()


def terms(text):
    text = normalized(text)
    words = set(re.findall(r'[a-z0-9]+', text))
    for run in re.findall(r'[\u3400-\u9fff]+', text):
        words.update(run[i:i+2] for i in range(max(1, len(run)-1)))
    return words


NOTE_FIELDS = {'source_ref', 'locator', 'author_claim', 'supporting_excerpt', 'method',
               'conditions', 'exceptions', 'example', 'secretary_application_proposal',
               'disagreements', 'unknowns'}


def validate_note(note, text, source_ref, locator):
    require(isinstance(note, dict) and set(note) == NOTE_FIELDS, 'invalid_note_shape')
    require(note['source_ref'] == source_ref and note['locator'] == locator, 'source_locator_mismatch')
    for field in NOTE_FIELDS - {'locator', 'disagreements', 'unknowns'}:
        require(note[field] is None or isinstance(note[field], str), 'invalid_note_field')
        require(note[field] is None or len(note[field]) <= 8000, 'note_too_large')
    for field in ('disagreements', 'unknowns'):
        require(isinstance(note[field], list) and len(note[field]) <= 50 and
                all(isinstance(s, str) and len(s) <= 2000 for s in note[field]), 'invalid_note_list')
    quote = note['supporting_excerpt']
    require(bool(quote) and quote.strip() and quote in text, 'excerpt_not_in_unit')
    # An exact quote proves occurrence, not the semantics of a paraphrase.
    # Keep interpretation explicitly unverified, and application proposals separate.
    result = dict(note)
    result['verification_level'] = 'excerpt_matched'
    result['author_claim_verification'] = 'quote_exact' if note['author_claim'] == quote else 'unverified_interpretation'
    result['excerpt_hash'] = digest(quote)
    return result
