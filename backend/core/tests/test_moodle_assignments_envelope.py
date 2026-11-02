import json
import unittest
from datetime import datetime, timezone
from assisthub_core.contracts import validate_tool_response
from assisthub_core.tools.moodle_assignments import get_moodle_assignments


class MoodleEnvelopeTests(unittest.TestCase):
    def test_all_explicit_ids_missing_are_unknown(self):
        response = get_moodle_assignments({'assignment_ids':['404', '405']}, 'https://fixture.invalid', '',
            lambda *args:(200, json.dumps({'assignments':[]}).encode()), datetime.now(timezone.utc))
        self.assertEqual(response['status'], 'unknown')
        self.assertEqual(response['coverage_gaps'], ['not found: 404, 405'])
        validate_tool_response(response)

    def test_covered_empty_stays_empty(self):
        response = get_moodle_assignments({}, 'https://fixture.invalid', '',
            lambda *args:(200, b'{"assignments":[]}'), datetime.now(timezone.utc))
        self.assertEqual(response['status'], 'empty')
        validate_tool_response(response)
