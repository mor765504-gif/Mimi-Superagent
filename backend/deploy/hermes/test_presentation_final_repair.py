"""F9: explicit host views survive automatic final staging; local transport only."""
from copy import deepcopy
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

import test_feishu_ui_delivery as runtime
from test_feishu_evidence_views import fixture


class FinalPresentationRepairTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = runtime.RuntimeTests.asyncSetUp
    bind = runtime.RuntimeTests.bind
    context = runtime.EvidenceRuntimeTests.context

    def transcript(self):
        result, pack, _ = fixture(3)
        result['data']['evidence_pack'] = pack
        return dict(messages=[dict(role='user', content='current'),
                              dict(role='tool', content=json.dumps(result))])

    async def test_explicit_views_and_export_metadata_survive_installed_final_wrapper(self):
        for choice in ('timing', 'export', 'evidence'):
            with self.subTest(choice=choice):
                b = self.bind()
                b = replace(b, turn=replace(b.turn, turn=choice))
                result, pack, export = fixture(3)
                resolved = dict(result=result, pack=pack, export=export)
                output = self.transcript()
                test = self

                class Turns:
                    def _delivery_adapter_for(inner, source): return test.adapter
                    async def _hmwa_prepare_turn(inner, *args): return None, []
                    async def _run_agent(inner, message, context_prompt, history, source, session_id, **kw):
                        response = json.loads(test.ui.present_evidence(dict(result_ref='local', view=choice)))
                        test.assertEqual(response['status'], 'staged')
                        return output
                    def _run_agent_display_settings(inner, *args): pass
                    def _proxy_stream_consumer(inner, *args): pass
                    async def _run_agent_inactivity_warning(inner, *args): pass
                    async def _run_agent_notify_long_running(inner, *args): pass
                    def _hmwa_prepend_reasoning(inner, *args): pass
                    def _hmwa_runtime_footer_line(inner, *args): pass

                self.ui.install_turn(Turns)
                with self.context(b, lambda ref: resolved), patch.object(self.ui, 'bind_turn', return_value=b):
                    await Turns()._run_agent('local', '', [], self.source, 'sid')
                memory = self.ui._memory(b)
                self.assertEqual(memory['evidence_delivery']['view'], choice)
                self.assertEqual(memory['evidence_delivery']['resolved']['export'], export)
                staged = deepcopy(memory['view'])
                sent = []
                async def send(kind, payload, *args):
                    sent.append((kind, json.loads(payload)))
                    return dict(status='delivered', message_id='local')
                async def read(*args): return None
                async def update(*args): return True
                with runtime.patch_runtime_transport(self.ui, send, read, update):
                    receipt = await self.ui.final_card(b, 'tail')
                    await self.ui.final_card(b, 'duplicate')
                self.assertEqual(receipt['status'], 'delivered')
                self.assertEqual(memory['view'], staged)
                self.assertEqual(len(sent), 1)
                self.assertEqual(sent[0][0], 'interactive')
                from feishu_result_cards import render_result
                self.assertEqual(sent[0][1], render_result(staged))

    async def test_failed_explicit_does_not_block_auto_and_turn_scope_isolated(self):
        b = self.bind()
        for resolution in (None, {'invalid': 'host'}):
            def resolver(ref):
                if resolution is None: raise PermissionError('local')
                return resolution
            with self.context(b, resolver):
                self.assertIn(json.loads(self.ui.present_evidence(dict(result_ref='r', view='timing')))['status'],
                              ('unavailable', 'invalid'))
            self.assertTrue(self.ui.stage_agent_evidence(b, self.transcript()))
        result, pack, export = fixture(3)
        with self.context(b, lambda ref: dict(result=result, pack=pack, export=export)):
            self.assertEqual(json.loads(self.ui.present_evidence(dict(result_ref='r', view='export')))['status'], 'staged')
        for field in ('turn', 'session', 'user', 'chat', 'profile', 'app', 'root_message_id'):
            other = replace(b, turn=replace(b.turn, **{field: 'other'}))
            self.assertTrue(self.ui.stage_agent_evidence(other, self.transcript()))
            self.assertEqual(self.ui._memory(other)['evidence_delivery']['view'], 'evidence')
        self.assertEqual(self.ui._memory(b)['evidence_delivery']['view'], 'export')

    async def test_stale_tool_output_and_consumed_turn_cannot_stage(self):
        b = self.bind()
        stale = self.transcript()
        stale['messages'].append(dict(role='user', content='next'))
        self.assertFalse(self.ui.stage_agent_evidence(b, stale))
        self.assertIsNone(self.ui._memory(b)['view'])
        self.ui._memory(b)['finished'] = True
        self.assertFalse(self.ui.stage_agent_evidence(b, self.transcript()))
