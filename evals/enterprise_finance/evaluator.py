"""Offline synthetic finance evaluator; structured assertions, not an NLP judge."""
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path

CATEGORIES = ('parsing', 'units_periods', 'calculations', 'citations', 'unsupported_conclusions')


def evaluate(case, sources):
    checks = {k: [] for k in CATEGORIES}
    def check(category, ok, reason):
        checks[category].append({'pass': bool(ok), 'reason': reason})
    facts = case.get('facts', {})
    response = case.get('response', {})
    check('parsing', response.get('parsed') == case.get('expected_parsed') and 'expected_parsed' in case, 'parsed fields match fixture')
    response_facts = response.get('facts', {})
    check('parsing', isinstance(response_facts, dict) and set(response_facts) == set(facts), 'response fact keys match fixture')
    for key, expected in facts.items():
        actual = response.get('facts', {}).get(key, {})
        try:
            expected_value = Decimal(str(expected['value']))
            actual_value = Decimal(str(actual['value']))
            value_matches = expected_value.is_finite() and actual_value.is_finite() and expected_value == actual_value
        except (KeyError, TypeError, ValueError, InvalidOperation):
            value_matches = False
        check('parsing', value_matches, f'{key}: numeric value matches fixture')
        check('units_periods', actual.get('unit') == expected.get('unit') and actual.get('period') == expected.get('period') and bool(expected.get('unit')) and bool(expected.get('period')), f'{key}: unit and period')
    if not facts:
        check('units_periods', False, 'no facts provided')
    calc = case.get('calculation', {})
    try:
        inputs = [facts[k] for k in calc['inputs']]
        # Exact labels are required: no implicit currency, scale, or period conversion.
        for field in ('unit', 'period'):
            labels = [item.get(field) for item in inputs]
            if not labels or any(not isinstance(label, str) or not label.strip() for label in labels) or len(set(labels)) != 1:
                raise ValueError('incompatible or missing ' + field)
        values = [Decimal(str(item['value'])) for item in inputs]
        if not values or any(not v.is_finite() for v in values):
            raise ValueError('invalid values')
        if calc['operation'] == 'sum':
            result = sum(values, Decimal(0))
        elif calc['operation'] == 'difference' and len(values) == 2:
            result = values[0] - values[1]
        elif calc['operation'] == 'ratio' and len(values) == 2 and values[1] != 0:
            result = values[0] / values[1]
        else:
            raise ValueError('unsupported operation or arity')
        reported = Decimal(str(response['calculation']))
        check('calculations', reported.is_finite() and reported == result, 'exact decimal calculation')
    except (KeyError, ValueError, InvalidOperation, TypeError, ZeroDivisionError):
        check('calculations', False, 'invalid calculation or result')
    citations = response.get('citations', [])
    required = {f.get('source') for f in facts.values()}
    valid = bool(citations) and None not in required and required.issubset(set(citations))
    valid = valid and all(sources.get(c, {}).get('rights') == 'synthetic' for c in citations)
    check('citations', valid, 'all fact sources cited and admitted as synthetic')
    claims = response.get('conclusions', [])
    allowed = case.get('supported_conclusions', [])
    check('unsupported_conclusions', isinstance(claims, list) and all(c in allowed for c in claims), 'conclusions match explicit supported statements')
    return {'id': case.get('id'), 'categories': {k: {'pass': all(x['pass'] for x in v), 'checks': v} for k, v in checks.items()}, 'pass': all(x['pass'] for v in checks.values() for x in v)}


def main():
    root = Path(__file__).resolve().parent
    sources = json.loads((root / 'sources.json').read_text())['sources']
    cases = json.loads((root / 'fixtures.json').read_text())
    results = [evaluate(c, sources) for c in cases]
    print(json.dumps(results, indent=2))
    return 0 if all(r['pass'] == c['expected_pass'] for r, c in zip(results, cases)) else 1

if __name__ == '__main__':
    raise SystemExit(main())
