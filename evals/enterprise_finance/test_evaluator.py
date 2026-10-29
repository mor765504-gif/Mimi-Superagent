import json
import unittest
from pathlib import Path
from evaluator import evaluate, CATEGORIES

ROOT = Path(__file__).resolve().parent

class EvaluationTests(unittest.TestCase):
    def test_fixture_categories(self):
        cases = json.loads((ROOT / 'fixtures.json').read_text())
        sources = json.loads((ROOT / 'sources.json').read_text())['sources']
        expected = {'parse':'parsing', 'unit':'units_periods', 'period':'units_periods', 'calculation':'calculations', 'missing citation':'citations', 'unknown rights':'citations', 'unlicensed':'citations', 'unsupported':'unsupported_conclusions', 'zero division':'calculations'}
        for case in cases:
            with self.subTest(case=case['id']):
                result = evaluate(case, sources)
                self.assertEqual(set(result['categories']), set(CATEGORIES))
                self.assertEqual(result['pass'], case['expected_pass'])
                if case['id'] in expected:
                    self.assertFalse(result['categories'][expected[case['id']]]['pass'])

    def test_fact_values_are_required_and_numeric(self):
        import copy
        cases = json.loads((ROOT / 'fixtures.json').read_text())
        sources = json.loads((ROOT / 'sources.json').read_text())['sources']
        self.assertTrue(evaluate(cases[0], sources)['pass'])
        for value in (None, '999', 'NaN', 'Infinity', 'not-a-number'):
            with self.subTest(value=value):
                case = copy.deepcopy(cases[0])
                if value is None:
                    del case['response']['facts']['revenue']['value']
                else:
                    case['response']['facts']['revenue']['value'] = value
                result = evaluate(case, sources)
                self.assertFalse(result['pass'])
                self.assertFalse(result['categories']['parsing']['pass'])
                self.assertTrue(all(result['categories'][name]['pass'] for name in CATEGORIES if name != 'parsing'))
        case = copy.deepcopy(cases[0])
        case['response']['facts']['revenue']['value'] = '120.00'
        self.assertTrue(evaluate(case, sources)['pass'])

    def test_extra_response_fact_is_rejected(self):
        cases = json.loads((ROOT / 'fixtures.json').read_text())
        sources = json.loads((ROOT / 'sources.json').read_text())['sources']
        case = cases[0]
        self.assertTrue(evaluate(case, sources)['pass'])
        case['response']['facts']['invented'] = {'value': 999}
        result = evaluate(case, sources)
        self.assertFalse(result['pass'])
        self.assertFalse(result['categories']['parsing']['pass'])
        self.assertTrue(all(result['categories'][name]['pass'] for name in CATEGORIES if name != 'parsing'))

    def test_incompatible_inputs_fail_calculation(self):
        import copy
        cases = json.loads((ROOT / 'fixtures.json').read_text())
        sources = json.loads((ROOT / 'sources.json').read_text())['sources']
        for operation, field, value in [('sum', 'period', 'FY2024'),
                                        ('difference', 'unit', 'EUR million'),
                                        ('ratio', 'unit', 'USD thousand'),
                                        ('ratio', 'period', '' )]:
            with self.subTest(operation=operation, field=field, value=value):
                case = copy.deepcopy(cases[0])
                case['calculation']['operation'] = operation
                case['response']['calculation'] = {'sum': '200', 'difference': '40', 'ratio': '1.5'}[operation]
                case['facts']['cost'][field] = value
                case['response']['facts']['cost'][field] = value
                self.assertFalse(evaluate(case, sources)['categories']['calculations']['pass'])

if __name__ == '__main__':
    unittest.main()
