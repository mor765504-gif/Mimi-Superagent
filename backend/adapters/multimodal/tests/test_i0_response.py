"""Response projection across the existing public MCP path; synthetic ports only."""
import unittest


class I0OutcomeBoundaryTests(unittest.TestCase):
    def test_all_eight_outcomes_survive_public_call_and_mcp_text(self):
        import contextlib
        import io
        import json
        from unittest.mock import patch
        from adapters.capability_contracts import CapabilityResult
        from adapters.capability_contracts.models import CAPABILITY_STATUSES
        from adapters.grounding.mcp_server import serve
        from adapters.multimodal import mcp_server as m
        from adapters.capability_contracts import MaterialRef
        for status in CAPABILITY_STATUSES:
            with self.subTest(status=status):
                raw = CapabilityResult(status, None if status == 'empty' else {'value': 7},
                                       (), (), ('usage:synthetic',),
                                       'job:synthetic' if status == 'running' else None)
                ref = MaterialRef({'source_id': 'synthetic'}, 'r1', 'a'*64, 'text/plain', 'synthetic.txt', 'blob:synthetic', '2026-10-05T00:00:00Z', (), 'original')
                name, args = 'inspect_media', {'material_ref': ref.to_dict()}
                ctx = {'owner_ref': 'synthetic', 'task_ref': 'task-a', 'blob_root': '/tmp', 'resolve_blob': lambda ref: None}
                seam = patch.object(m.intake, 'inspect_media', return_value=raw)
                with seam:
                    request = {'id': 1, 'method': 'tools/call',
                               'params': {'name': name, 'arguments': args}}
                    out = io.StringIO()
                    with patch('sys.stdin', io.StringIO(json.dumps(request)+'\n')), contextlib.redirect_stdout(out):
                        serve('synthetic-boundary', m.tools_list,
                              lambda name, args: m.call_tool(name, args, host_ctx=ctx))
                reply = json.loads(out.getvalue())['result']
                result = json.loads(reply['content'][0]['text'])
                self.assertEqual(result['capability_outcome'], status)
                nested = result['error'] if result['status'] == 'unavailable' else result['data']
                self.assertEqual(nested['capability_result'], raw.to_dict())
                self.assertEqual(reply['isError'], result['status'] == 'unavailable')
                if result['status'] == 'unavailable':
                    self.assertIsNone(result['data'])
