"""Evidence-first work/edition identity. Model suggestions remain ambiguities."""
import hashlib
import json
import re
import unicodedata
import uuid
from .contracts import ExecutionRequest


IDENTITY_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['suggestions', 'isbn'],
    'properties': {
        'isbn': {'type': ['string', 'null']},
        'suggestions': {'type': 'array', 'items': {
            'type': 'object', 'additionalProperties': False, 'required': ['merge', 'isbn'],
            'properties': {'merge': {'type': ['boolean', 'null']},
                           'isbn': {'type': ['string', 'null']}}}}}}


def normalized(value):
    return ' '.join(unicodedata.normalize('NFKC', str(value or '')).casefold().split())


def identity_id(prefix, parts):
    return prefix + ':' + hashlib.sha256(json.dumps(parts,ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:24]


def isbn(value):
    digits = re.sub(r'[-\s]', '', str(value or '')).upper()
    if len(digits)==13 and digits.startswith(('978','979')) and digits.isdigit() and sum(int(v)*(1 if i%2==0 else 3) for i,v in enumerate(digits))%10==0:
        return digits
    if len(digits)==10 and digits[:9].isdigit() and (digits[-1].isdigit() or digits[-1]=='X'):
        if sum((10-i)*(10 if v=='X' else int(v)) for i,v in enumerate(digits))%11==0:
            return digits
    return None


def merge_editions(records):
    works, editions = {}, {}
    for raw in records:
        r = dict(raw)
        refs = list(r.get('source_refs') or [])
        authors = sorted(normalized(x) for x in r.get('authors',[]) if normalized(x))
        # Missing author does not establish same-work identity. Source identity may
        # establish original/translation relation, never a title-only model guess.
        work_key = [normalized(r.get('original_title') or r.get('title')),authors]
        if not authors:
            work_key.append(r.get('source_record_id') or refs or r)
        wid = identity_id('work',work_key)
        works.setdefault(wid,{'work_id':wid,'title':r.get('original_title') or r.get('title'),
                              'authors':r.get('authors',[]),'aliases':[],'source_refs':[]})
        for title in (r.get('title'),r.get('original_title')):
            if title and title not in works[wid]['aliases']:
                works[wid]['aliases'].append(title)
        works[wid]['source_refs']=sorted(set(works[wid]['source_refs']+refs))
        numbers = sorted({n for x in r.get('isbns',[]) if (n:=isbn(x))}) if refs else []
        fields = [normalized(r.get(k)) for k in ('language','script','translator','publisher','year','edition_statement')]
        # Incomplete metadata cannot prove two records are the same edition.
        incomplete = not all(r.get(k) for k in ('language','publisher','year'))
        eid = identity_id('edition',[wid,fields,numbers, (r.get('source_record_id') or refs) if incomplete else None])
        entry = editions.setdefault(eid,dict(r,work_id=wid,edition_id=eid,isbns=numbers,source_refs=refs))
        entry['source_refs']=sorted(set(entry['source_refs']+refs))
    return {'works':list(works.values()),'editions':list(editions.values()),'ambiguities':[]}


async def resolve(records, *, executor=None, context=None, workflow_id='ebook'):
    result = merge_editions(records)
    if executor is None or len(result['works'])<2:
        return result
    request = ExecutionRequest(uuid.uuid4().hex,workflow_id,'entity_resolve',
        {'candidates':result['editions']}, {'max_requests':2,'max_output_tokens':4096},
        tuple(sorted({ref for r in records for ref in r.get('source_refs',[])})),
        output_schema=IDENTITY_SCHEMA)
    response = await executor.execute(request,context)
    if response.execution_id!=request.execution_id:
        result['ambiguities']=[{'status':'unknown','reason':'execution_id_mismatch'}]
        return result
    # No response field overwrites source metadata, ISBN or confirmed identities.
    result['ambiguities']=[{'status':response.status,'suggestions':response.payload.get('suggestions',[]),
                           'evidence':list(response.evidence),'usage_refs':list(response.usage_refs),
                           'unknowns':list(response.unknowns),'errors':list(response.errors)}]
    return result
