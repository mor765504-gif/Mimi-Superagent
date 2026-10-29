"""Score provisional C-F candidates against a bounded synthetic answer key.

The key supplies the fact-to-cell association; it is not a verification service.
"""
from decimal import Decimal, InvalidOperation


def _number(value):
    try:
        number = Decimal(value) if isinstance(value, str) else None
        return number if number is not None and number.is_finite() else None
    except InvalidOperation:
        return None


def score_candidate(key, candidate, sources):
    """Compare explicitly keyed synthetic cells/facts and a lineage calculation.

    Both arguments are fixture-owned inputs. No implied mapping from an arbitrary
    live question or extracted text is attempted.
    """
    checks = {name: True for name in ('cells', 'facts', 'calculation', 'citations')}
    expected = key['facts']
    entries = candidate.get('facts')
    if not isinstance(entries, dict) or set(entries) != set(expected):
        entries = entries if isinstance(entries, dict) else {}
        checks['facts'] = False
    for name, answer in expected.items():
        entry = entries.get(name)
        if not isinstance(entry, dict) or set(entry) != {'fact', 'cell'}:
            checks['facts'] = checks['cells'] = False
            continue
        fact, cell = entry['fact'], entry['cell']
        target = answer['fact']
        if not isinstance(fact, dict) or set(fact) != {'value', 'currency', 'unit', 'period'}:
            checks['facts'] = False
        else:
            actual_num, expected_num = _number(fact['value']), _number(target['value'])
            if actual_num is None or expected_num is None or actual_num != expected_num or any(fact[x] != target[x] for x in ('currency', 'unit', 'period')):
                checks['facts'] = False
        # The standard answer contains the expected exact source coordinates and text.
        if not isinstance(cell, dict) or cell != answer['cell'] or cell.get('verification_status') != 'unverified':
            checks['cells'] = False
    calc = candidate.get('calculation')
    answer_calc = key['calculation']
    refs = answer_calc['operands']
    try:
        if len(refs) != 2 or any(ref not in expected for ref in refs):
            raise ValueError('invalid answer key operands')
        left, right = (expected[ref]['fact'] for ref in refs)
        if any(left[x] != right[x] for x in ('currency', 'unit', 'period')):
            raise ValueError('incompatible answer facts')
        a, b = _number(left['value']), _number(right['value'])
        if a is None or b is None:
            raise ValueError('invalid answer values')
        # Explicit expected result supports the producer's stated rounding policy.
        result = answer_calc['result']
        if not isinstance(calc, dict) or set(calc) != {'result', 'inputs', 'formula', 'rounding'}:
            raise ValueError('invalid calculation')
        if calc['formula'] != {'operation': answer_calc['operation'], 'operands': [0, 1]}:
            raise ValueError('formula mismatch')
        if calc['rounding'] != {'precision': 28, 'mode': 'ROUND_HALF_EVEN', 'emin': -999999, 'emax': 999999}:
            raise ValueError('rounding mismatch')
        expected_inputs = [{'fact_ref': ref, **entries[ref]} for ref in refs]
        if calc['inputs'] != expected_inputs:
            raise ValueError('lineage mismatch')
        actual_result = calc['result']
        if not isinstance(actual_result, dict) or set(actual_result) != {'value', 'currency', 'unit', 'period'}:
            raise ValueError('result shape')
        actual_num, expected_num = _number(actual_result['value']), _number(result['value'])
        if actual_num is None or expected_num is None or actual_num != expected_num or any(actual_result[x] != result[x] for x in ('currency', 'unit', 'period')):
            raise ValueError('result mismatch')
    except (KeyError, TypeError, ValueError):
        checks['calculation'] = False
    citations = candidate.get('citations')
    required = {answer['source'] for answer in expected.values()}
    if not isinstance(citations, list) or not all(isinstance(x, str) for x in citations) or not required.issubset(citations) or not citations or any(sources.get(x, {}).get('rights') != 'synthetic' for x in citations):
        checks['citations'] = False
    return {'categories': checks, 'pass': all(checks.values())}


def _score_pdf_parsed(gold, parsed, associations, pdf_bytes, bound):
    """Score explicitly associated extracted cells against a fixed independent key.

    associations maps each gold label to (label locator, value locator), where a
    locator is (physical page, table, row, column). No question interpretation,
    period inference, unit inference or verification of source facts is performed.
    """
    import hashlib
    import re

    fields = gold['fields']
    labels = [field['label'] for field in fields]
    if not labels or len(set(labels)) != len(labels):
        raise ValueError('gold labels must be nonempty and unique')
    source_ok = (bound and isinstance(pdf_bytes, bytes) and
                 hashlib.sha256(pdf_bytes).hexdigest() == gold['revision'] and
                 parsed.document_id == gold['document_id'] and parsed.revision == gold['revision'])
    indexed = {}
    duplicate = set()
    for item in parsed.cells:
        cell = item.to_cf_cell()
        loc = tuple(cell[x] for x in ('page', 'table', 'row', 'column'))
        if loc in indexed:
            duplicate.add(loc)
        indexed[loc] = cell
    results = {}
    for field in fields:
        label = field['label']
        ok = False
        try:
            label_loc, value_loc = associations[label]
            label_loc, value_loc = tuple(label_loc), tuple(value_loc)
            if any(len(loc) != 4 or any(type(x) is not int or x < 1 for x in loc)
                   for loc in (label_loc, value_loc)):
                raise ValueError('invalid association locator')
            label_cell, value_cell = indexed[label_loc], indexed[value_loc]
            raw = value_cell['text'].strip()
            # Do not interpret arbitrary surrounding prose or decimal scales.
            symbol = gold.get('currency_symbol')
            pattern = r'([0-9]{1,3}(?:,[0-9]{3})*|[0-9]+)'
            if isinstance(symbol, str) and symbol:
                sym = re.escape(symbol)
                pattern = rf'(?:{sym}\s*{pattern}|{pattern}\s*{sym}|{pattern})'
            match = re.fullmatch(pattern, raw)
            number = _number(next((x for x in match.groups() if x is not None), '').replace(',', '')) if match else None
            label_text = label_cell['text'].strip()
            symbol = gold.get('currency_symbol')
            if isinstance(symbol, str) and symbol and label_text.endswith(symbol):
                label_text = label_text[:-len(symbol)].rstrip()
            ok = (label_loc not in duplicate and value_loc not in duplicate and
                  len(label_loc) == len(value_loc) == 4 and label_loc[:3] == value_loc[:3] and
                  label_loc != value_loc and label_loc[0] == gold['pdf_page'] and
                  label_text == label and number is not None and
                  number == _number(field['decimal_value']) and
                  all(c['document_id'] == gold['document_id'] and c['revision'] == gold['revision'] and
                      c['verification_status'] == 'unverified' for c in (label_cell, value_cell)))
        except (KeyError, TypeError, ValueError):
            pass
        results[label] = bool(ok)
    mapping_ok = isinstance(associations, dict) and set(associations) == set(labels)
    return {'source': source_ok, 'fields': results, 'associations': mapping_ok,
            'pass': source_ok and mapping_ok and all(results.values()),
            'units_period': 'not assessed from extracted cells',
            'verification_status': 'unverified'}


def score_pdf_candidate(gold, parsed, associations, pdf_bytes):
    """Legacy caller-supplied parse: field comparison only, never source authentication."""
    return _score_pdf_parsed(gold, parsed, associations, pdf_bytes, False)


def score_pdf_source(gold, pdf_bytes, associations, provider_facts=None, fact_reference=None):
    """Parse these exact bytes and score fixed associations; optionally compare provider facts.

    Provider facts are SourcedFact.to_wire() payloads keyed by gold label. The
    independently supplied reference has value/currency/unit/period per label;
    dimensions are compared to that declaration, not inferred from the PDF.
    """
    import hashlib
    from adapters.enterprise_finance.pdf_parser import PDFFinancialParser, PDFSource

    if not isinstance(pdf_bytes, bytes) or hashlib.sha256(pdf_bytes).hexdigest() != gold['revision']:
        raise ValueError('PDF bytes do not match gold revision')
    parsed = PDFFinancialParser().parse(gold['document_id'], gold['revision'],
                                        PDFSource(pdf_bytes, (gold['pdf_page'],)))
    result = _score_pdf_parsed(gold, parsed, associations, pdf_bytes, True)
    result['source_scope'] = 'bytes matched gold revision and were passed to parser; source origin not authenticated'
    if provider_facts is not None or fact_reference is not None:
        labels = {f['label'] for f in gold['fields']}
        fields = {f['label']: f for f in gold['fields']}
        cells = {tuple(c.to_cf_cell()[k] for k in ('page', 'table', 'row', 'column')): c.to_cf_cell() for c in parsed.cells}
        checks = {}
        valid_maps = (isinstance(provider_facts, dict) and isinstance(fact_reference, dict)
                      and set(provider_facts) == labels and set(fact_reference) == labels)
        for label in labels:
            ok = False
            try:
                item, reference = provider_facts[label], fact_reference[label]
                fact = item['fact']
                expected_cell = cells[tuple(associations[label][1])]
                ok = (set(item) == {'fact_ref', 'fact', 'cell'} and item['fact_ref'] == label
                      and set(fact) == set(reference) == {'value', 'currency', 'unit', 'period'}
                      and _number(fact['value']) is not None
                      and _number(fact['value']) == _number(reference['value']) == _number(fields[label]['decimal_value'])
                      and all(isinstance(reference[k], str) and bool(reference[k].strip()) and fact[k] == reference[k] for k in ('currency', 'unit', 'period'))
                      and all(type(item['cell'][k]) is int and item['cell'][k] >= 1
                              for k in ('page', 'table', 'row', 'column'))
                      and item['cell'] == expected_cell and result['fields'][label])
            except (IndexError, KeyError, TypeError, ValueError):
                pass
            checks[label] = bool(ok)
        result['provider_facts'] = checks
        result['provider_scope'] = 'provider payload and cell compared to fixed reference; dimensions not established from PDF'
        result['pass'] = result['pass'] and valid_maps and all(checks.values())
    return result
