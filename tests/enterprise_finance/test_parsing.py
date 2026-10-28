import unittest
import json
import os
import subprocess
import sys
import tempfile

from adapters.enterprise_finance.parser import SyntheticDocument, SyntheticFinancialParser
from core.assisthub_core.enterprise_finance.parsing import CellProvenance


class ParsingTests(unittest.TestCase):
    def test_candidate_wire_against_independent_cf_validator(self):
        authority = os.environ.get("ID_AUTHORITY_CORE")
        if not authority:
            self.skipTest("set ID_AUTHORITY_CORE to the independent I-D core directory")
        source = SyntheticDocument(pages=(
            (((" raw ",),), (("second",),)),
            ((("third", " (50) "),),),
        ))
        cells = SyntheticFinancialParser().parse(" doc ", " r1 ", source).cells
        wire = json.dumps([cell.to_cf_cell() for cell in cells])
        expected = [
            dict(document_id="doc", revision="r1", page=1, table=1, row=1, column=1, text=" raw ", verification_status="unverified"),
            dict(document_id="doc", revision="r1", page=1, table=2, row=1, column=1, text="second", verification_status="unverified"),
            dict(document_id="doc", revision="r1", page=2, table=1, row=1, column=1, text="third", verification_status="unverified"),
            dict(document_id="doc", revision="r1", page=2, table=1, row=1, column=2, text=" (50) ", verification_status="unverified"),
        ]
        self.assertEqual(json.loads(wire), expected)
        code = """import json, sys
from assisthub_core.enterprise_contracts import validate_cf_cell
from assisthub_core.contracts import ContractError
cells = json.load(sys.stdin)
for cell in cells:
    validate_cf_cell(cell)
    cell['verification_status'] = 'verified'
    try:
        validate_cf_cell(cell)
    except ContractError:
        continue
    raise AssertionError('verified extraction accepted')
"""
        env = dict(os.environ, PYTHONPATH=authority, PYTHONDONTWRITEBYTECODE="1")
        with tempfile.TemporaryDirectory() as cwd:
            subprocess.run([sys.executable, "-c", code], input=wire, text=True,
                           cwd=cwd, env=env, check=True, capture_output=True)

    def test_provenance_revision_and_unverified_values(self):
        source = SyntheticDocument(pages=(
            ((("Revenue", "1,234"),),),
            ((("(50)",),),),
        ))
        parser = SyntheticFinancialParser()
        first = parser.parse("doc", "r1", source)
        second = parser.parse("doc", "r2", source)
        self.assertEqual([c.text for c in first.cells], ["Revenue", "1,234", "(50)"])
        self.assertEqual(first.cells[1].provenance, CellProvenance("doc", "r1", 1, 1, 1, 2))
        self.assertEqual(first.cells[2].provenance.page, 2)
        self.assertTrue(all(c.verification_status == "unverified" for c in first.cells))
        self.assertEqual(second.cells[1].provenance.revision, "r2")
        self.assertNotEqual(first.cells[1].provenance, second.cells[1].provenance)

    def test_malformed_containers_are_rejected(self):
        parser = SyntheticFinancialParser()
        malformed = [
            (("AB",),),  # missing row level: formerly invented A/B rows
            "pages", [()], ("page",), ([()],),
            (("table",),), (([()],),), ((("row",),),),
            (((["cell"],),),),
        ]
        for pages in malformed:
            with self.subTest(pages=pages), self.assertRaises(TypeError):
                parser.parse("doc", "1", SyntheticDocument(pages))

    def test_cf_mapping_without_external_validator(self):
        source = SyntheticDocument(((((" raw ", "B"),),),))
        cells = SyntheticFinancialParser().parse(" doc ", " r1 ", source).cells
        self.assertEqual([cell.to_cf_cell() for cell in cells], [
            dict(document_id="doc", revision="r1", page=1, table=1, row=1, column=1, text=" raw ", verification_status="unverified"),
            dict(document_id="doc", revision="r1", page=1, table=1, row=1, column=2, text="B", verification_status="unverified"),
        ])

    def test_invalid_inputs_fail_closed(self):
        parser = SyntheticFinancialParser()
        with self.assertRaises(ValueError): parser.parse("doc", "", SyntheticDocument(()))
        with self.assertRaises(TypeError): parser.parse("doc", "1", object())
        with self.assertRaises(TypeError): parser.parse("doc", "1", SyntheticDocument(((((123,),),),)))
        with self.assertRaises(ValueError): CellProvenance("doc", "1", True, 1, 1, 1)


if __name__ == "__main__": unittest.main()
