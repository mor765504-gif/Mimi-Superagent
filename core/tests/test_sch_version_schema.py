"""Public scheduling version baselines remain optional and precisely described."""
import unittest
from assisthub_core.tools import mcp_server


class ScheduleVersionSchemaTest(unittest.TestCase):
    def test_public_version_baselines(self):
        specs = {s['name']: s['inputSchema'] for s in mcp_server.TOOL_SPECS}
        for name in ('confirm_event', 'cancel_event'):
            schema = specs[name]
            self.assertEqual(schema['properties']['expected_version'], {'type': ['integer', 'null'], 'minimum': 1})
            self.assertNotIn('expected_version', schema['required'])
            self.assertFalse(schema['additionalProperties'])
        schema = specs['move_day_plan']
        self.assertNotIn('expected_plans', schema['required'])
        self.assertFalse(schema['additionalProperties'])
        snapshots = schema['properties']['expected_plans']
        self.assertEqual(snapshots['type'], ['array', 'null'])
        item = snapshots['items']
        self.assertEqual(set(item['required']), {'plan_id', 'minutes', 'plan_run_id', 'status', 'updated_at'})
        self.assertEqual(set(item['properties']), set(item['required']))
        self.assertFalse(item['additionalProperties'])
