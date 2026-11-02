import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from candidate import score_candidate

P = Path(os.environ.get('F02_P_ROOT', '/Users/run176504/Documents/Codex/assisthub-wt/d03-f02-p-20261029'))
R = Path(os.environ.get('F02_R_ROOT', '/Users/run176504/Documents/Codex/assisthub-wt/d03-f02-r-20261029'))
CONTRACT = Path(os.environ.get('CF_CONTRACT', '/Users/run176504/Documents/Workspace/control-plane/briefs/d03-20261029/fixed-plan/enterprise_contracts-r3.py'))


class CrossBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Copy only producer modules into an isolated tree: no producer source writes.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for src, dest in [(P / 'adapters/enterprise_finance/parser.py', 'adapters/enterprise_finance/parser.py'),
                              (P / 'core/assisthub_core/enterprise_finance/parsing.py', 'core/assisthub_core/enterprise_finance/parsing.py'),
                              (R / 'core/assisthub_core/enterprise_finance/facts.py', 'core/assisthub_core/enterprise_finance/facts.py'),
                              (R / 'core/assisthub_core/enterprise_finance/rules.py', 'core/assisthub_core/enterprise_finance/rules.py'),
                              (CONTRACT, 'core/assisthub_core/enterprise_contracts.py'),
                              (Path(os.environ.get('ID_CONTRACTS', '/Users/run176504/Documents/Codex/assisthub-wt/d03-i-d-20261029/core/assisthub_core/contracts.py')), 'core/assisthub_core/contracts.py')]:
                target = root / dest
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, target)
                print(f'producer snapshot {dest} sha256={hashlib.sha256(target.read_bytes()).hexdigest()}', flush=True)
            script = '''
import json
from adapters.enterprise_finance.parser import SyntheticDocument, SyntheticFinancialParser
from assisthub_core.enterprise_finance.facts import FinancialFact, SourcedFact
from assisthub_core.enterprise_finance.rules import calculate_with_lineage
from assisthub_core.enterprise_contracts import validate_cf_cell, validate_cf_fact
cells = SyntheticFinancialParser().parse('synthetic-ledger', 'r1', SyntheticDocument((((('120', '80'),),),))).cells
left = SourcedFact('revenue', FinancialFact('120', 'USD', 'million', 'FY2025'), cells[0].to_cf_cell())
right = SourcedFact('cost', FinancialFact('80', 'USD', 'million', 'FY2025'), cells[1].to_cf_cell())
for item in (left, right):
    validate_cf_cell(item.cell)
    validate_cf_fact(item.fact.to_wire())
validate_cf_fact(calculate_with_lineage('subtract', left, right)['result'])
print(json.dumps({'facts': {'revenue': {'fact': left.fact.to_wire(), 'cell': left.cell}, 'cost': {'fact': right.fact.to_wire(), 'cell': right.cell}}, 'calculation': calculate_with_lineage('subtract', left, right), 'citations': ['synthetic-ledger']}))
'''
            env = dict(os.environ, PYTHONPATH=os.pathsep.join((str(root), str(root / 'core'))), PYTHONDONTWRITEBYTECODE='1')
            completed = subprocess.run([os.sys.executable, '-c', script], cwd=root, env=env, capture_output=True, text=True)
            if completed.returncode:
                raise AssertionError(completed.stderr)
            cls.candidate = json.loads(completed.stdout)
        def cell(column, text):
            return {'document_id': 'synthetic-ledger', 'revision': 'r1', 'page': 1, 'table': 1, 'row': 1, 'column': column, 'text': text, 'verification_status': 'unverified'}
        def fact(value):
            return {'value': value, 'currency': 'USD', 'unit': 'million', 'period': 'FY2025'}
        cls.key = {'facts': {'revenue': {'fact': fact('120'), 'cell': cell(1, '120'), 'source': 'synthetic-ledger'}, 'cost': {'fact': fact('80'), 'cell': cell(2, '80'), 'source': 'synthetic-ledger'}}, 'calculation': {'operation': 'subtract', 'operands': ['revenue', 'cost'], 'result': fact('40')}}
        cls.sources = {'synthetic-ledger': {'rights': 'synthetic'}}

    def test_actual_producers_match_independent_standard(self):
        self.assertTrue(score_candidate(self.key, self.candidate, self.sources)['pass'])

    def test_mutations_fail_relevant_boundary(self):
        for kind in ('value', 'currency', 'period', 'cell', 'verification', 'result', 'lineage', 'formula', 'citation', 'extra'):
            with self.subTest(kind=kind):
                candidate = copy.deepcopy(self.candidate)
                entry = candidate['facts']['revenue']
                category = 'facts'
                if kind == 'value': entry['fact']['value'] = '999'
                elif kind == 'currency': entry['fact']['currency'] = 'EUR'
                elif kind == 'period': entry['fact']['period'] = 'FY2024'
                elif kind == 'cell': entry['cell']['column'] = 2; category = 'cells'
                elif kind == 'verification': entry['cell']['verification_status'] = 'verified'; category = 'cells'
                elif kind == 'result': candidate['calculation']['result']['value'] = '41'; category = 'calculation'
                elif kind == 'lineage': candidate['calculation']['inputs'].reverse(); category = 'calculation'
                elif kind == 'formula': candidate['calculation']['formula']['operation'] = 'add'; category = 'calculation'
                elif kind == 'citation': candidate['citations'] = ['unknown']; category = 'citations'
                else: candidate['facts']['invented'] = copy.deepcopy(entry)
                result = score_candidate(self.key, candidate, self.sources)
                self.assertFalse(result['pass'])
                self.assertFalse(result['categories'][category])

    def test_unknown_rights_fail(self):
        self.assertFalse(score_candidate(self.key, self.candidate, {'synthetic-ledger': {'rights': 'unknown'}})['categories']['citations'])


class PDFCandidateTests(unittest.TestCase):
    def setUp(self):
        from types import SimpleNamespace
        self.data = b'portable fixed test bytes'
        self.gold = {'document_id': 'doc', 'revision': hashlib.sha256(self.data).hexdigest(),
                     'pdf_page': 1, 'currency_symbol': '$', 'fields': [{'label': 'Sales', 'decimal_value': '1234'},
                                               {'label': 'Income', 'decimal_value': '56'}]}
        class Cell:
            def __init__(self, row, column, text):
                self.row, self.column, self.text = row, column, text
            def to_cf_cell(cell):
                return {'document_id': 'doc', 'revision': self.gold['revision'], 'page': 1,
                        'table': 1, 'row': cell.row, 'column': cell.column,
                        'text': cell.text, 'verification_status': 'unverified'}
        self.doc = SimpleNamespace(document_id='doc', revision=self.gold['revision'],
                                   cells=[Cell(1, 1, 'Sales'), Cell(1, 2, '1,234 $'),
                                          Cell(2, 1, 'Income'), Cell(2, 2, '$ 56')])
        self.mapping = {'Sales': ((1, 1, 1, 1), (1, 1, 1, 2)),
                        'Income': ((1, 1, 2, 1), (1, 1, 2, 2))}

    def score(self):
        from candidate import score_pdf_candidate
        return score_pdf_candidate(self.gold, self.doc, self.mapping, self.data)

    def test_wrapper_binds_bytes_and_checks_provider_payload(self):
        from types import ModuleType
        from unittest.mock import patch
        from candidate import score_pdf_source
        calls = []
        doc = self.doc
        class PDFSource:
            def __init__(self, data, pages): self.data, self.pages = data, pages
        class Parser:
            def parse(self, document_id, revision, source):
                calls.append((document_id, revision, source.data, source.pages))
                return doc
        module = ModuleType('adapters.enterprise_finance.pdf_parser')
        module.PDFSource, module.PDFFinancialParser = PDFSource, Parser
        refs = {label: {'value': value, 'currency': 'USD', 'unit': 'million', 'period': '2025'}
                for label, value in [('Sales', '1234'), ('Income', '56')]}
        facts = {label: {'fact_ref': label, 'fact': dict(ref), 'cell': self.doc.cells[index].to_cf_cell()}
                 for (label, ref), index in zip(refs.items(), (1, 3))}
        with patch.dict('sys.modules', {'adapters.enterprise_finance.pdf_parser': module}):
            result = score_pdf_source(self.gold, self.data, self.mapping, facts, refs)
            self.assertTrue(result['pass'])
            self.assertEqual(calls[0], ('doc', self.gold['revision'], self.data, (1,)))
            for kind in ('period', 'cell', 'extra'):
                with self.subTest(kind=kind):
                    bad = copy.deepcopy(facts)
                    if kind == 'period': bad['Sales']['fact']['period'] = '2024'
                    elif kind == 'cell': bad['Sales']['cell']['column'] = 4
                    else: bad['extra'] = bad['Sales']
                    self.assertFalse(score_pdf_source(self.gold, self.data, self.mapping, bad, refs)['pass'])
            with self.assertRaises(ValueError):
                score_pdf_source(self.gold, self.data + b'x', self.mapping)

    def _review66_inputs(self):
        from types import ModuleType
        doc = self.doc
        class Source:
            def __init__(self, data, pages): self.data, self.pages = data, pages
        class Parser:
            def parse(self, document_id, revision, source): return doc
        module = ModuleType('adapters.enterprise_finance.pdf_parser')
        module.PDFSource, module.PDFFinancialParser = Source, Parser
        refs = {label: {'value': value, 'currency': 'USD', 'unit': 'million', 'period': '2025'}
                for label, value in [('Sales', '1234'), ('Income', '56')]}
        facts = {label: {'fact_ref': label, 'fact': dict(ref), 'cell': self.doc.cells[index].to_cf_cell()}
                 for (label, ref), index in zip(refs.items(), (1, 3))}
        return module, refs, facts

    def test_epoch5_reject_coordinate_type_aliases(self):
        from unittest.mock import patch
        from candidate import score_pdf_source
        module, refs, facts = self._review66_inputs()
        with patch.dict('sys.modules', {'adapters.enterprise_finance.pdf_parser': module}):
            for field in ('page', 'table', 'row', 'column'):
                for alias_type in (bool, float):
                    with self.subTest(kind='provider', field=field, alias=alias_type.__name__):
                        bad = copy.deepcopy(facts)
                        original = bad['Sales']['cell'][field]
                        bad['Sales']['cell'][field] = alias_type(original)
                        result = score_pdf_source(self.gold, self.data, self.mapping, bad, refs)
                        self.assertFalse(result['provider_facts']['Sales'])
                        self.assertFalse(result['pass'])
            for locator_index in (0, 1):
                for index in range(4):
                    for alias_type in (bool, float):
                        with self.subTest(kind='association', locator=locator_index, coordinate=index, alias=alias_type.__name__):
                            mapping = copy.deepcopy(self.mapping)
                            pair = [list(loc) for loc in mapping['Sales']]
                            original = pair[locator_index][index]
                            pair[locator_index][index] = alias_type(original)
                            mapping['Sales'] = tuple(tuple(loc) for loc in pair)
                            result = score_pdf_source(self.gold, self.data, mapping, facts, refs)
                            self.assertFalse(result['fields']['Sales'])
                            self.assertFalse(result['provider_facts']['Sales'])
                            self.assertFalse(result['pass'])

    def test_epoch5_empty_association_returns_failed_scores(self):
        from unittest.mock import patch
        from candidate import score_pdf_source
        module, refs, facts = self._review66_inputs()
        mapping = copy.deepcopy(self.mapping)
        mapping['Sales'] = ()
        with patch.dict('sys.modules', {'adapters.enterprise_finance.pdf_parser': module}):
            result = score_pdf_source(self.gold, self.data, mapping, facts, refs)
        self.assertFalse(result['fields']['Sales'])
        self.assertFalse(result['provider_facts']['Sales'])
        self.assertFalse(result['pass'])

    def test_reject_repeated_currency_symbol(self):
        self.doc.cells[1].text = '$1,234$'
        self.assertFalse(self.score()['fields']['Sales'])

    def test_caller_supplied_parse_is_not_source_authenticated(self):
        result = self.score()
        self.assertFalse(result['source'])
        self.assertFalse(result['pass'])

    def test_fixed_associations_and_uncertainty(self):
        result = self.score()
        self.assertFalse(result['pass'])
        self.assertTrue(all(result['fields'].values()))
        self.assertEqual(result['verification_status'], 'unverified')
        self.assertEqual(result['units_period'], 'not assessed from extracted cells')

    def test_label_currency_symbol_is_only_accepted_when_declared(self):
        self.doc.cells[2].text = 'Income $'
        del self.gold['currency_symbol']
        self.assertFalse(self.score()['fields']['Income'])
        self.gold['currency_symbol'] = '$'
        self.assertTrue(self.score()['fields']['Income'])

    def test_reject_wrong_source_value_row_label_or_extra_association(self):
        for mutation in ('source', 'value', 'row', 'label', 'extra', 'duplicate'):
            with self.subTest(mutation=mutation):
                self.setUp()
                if mutation == 'source': self.data += b'x'
                elif mutation == 'value': self.doc.cells[1].text = '1234 and 999'
                elif mutation == 'row': self.mapping['Sales'] = ((1, 1, 1, 1), (1, 1, 2, 2))
                elif mutation == 'label': self.doc.cells[0].text = 'Other'
                elif mutation == 'extra': self.mapping['extra'] = self.mapping['Sales']
                else: self.doc.cells.append(self.doc.cells[1])
                result = self.score()
                if mutation == 'source': self.assertFalse(result['source'])
                elif mutation == 'extra': self.assertFalse(result['associations'])
                else: self.assertFalse(all(result['fields'].values()))


if __name__ == '__main__':
    unittest.main()
