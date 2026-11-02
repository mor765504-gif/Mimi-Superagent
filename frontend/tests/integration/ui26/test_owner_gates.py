"""Required joint paths that must stay red until ORIGINAL owners supply repairs.

This file asserts the promised final behavior. No expected-failure/skip markers,
no test-only producer patches and no direct observe() calls close these gates.
"""
from test_candidate import CandidateCase


class OwnerGates(CandidateCase):
    def test_u01_stream_is_persisted_in_u13_before_control(self):
        status,raw=self.request('/api/features/target_role/sessions/session-a/chat/stream',dict(message='Persist a generated control'))
        self.assertEqual(status,200)
        self.assertIn(b'event: assistant.completed',raw)
        records=self.ok('/api/features/gu_renderer/blocks?session_id=session-a')['records']
        self.assertTrue(records,'U01 native event observation never reaches U13 CoreBlockRepository')
        self.assertTrue(records[0]['blocks'][0]['actions_enabled'])

    def test_u17_routes_actual_u18_tasks(self):
        # register(app) must reach the same U17 sole workshop_control, with the
        # actual U18 companion bound by the trusted root. No patched test adapter.
        self.ok('/api/features/workshop_redo/tasks')
