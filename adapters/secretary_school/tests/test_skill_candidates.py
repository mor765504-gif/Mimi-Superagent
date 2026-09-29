import copy
import unittest
from adapters.secretary_school.skills import (candidate, revise, validate, FakeReadingRecords,
    ExecutionRequest, ExecutionResult, FakeExecution, draft_skill, SCENARIOS)


def document():
    return dict(skill_id='meeting-brief', trigger='已授权会议准备', inputs='议题与参与者资料',
                procedure='读取已提供材料，标明缺口，形成简报。', required_tools=['read_calendar'],
                outputs='带来源的简报', stop_rules='资料不足则停止', provenance=['record-1'],
                applicability='已有会议与材料', counterexample='闲聊不触发')


class Scenarios:
    def run(self, draft, scenario):
        return {'status': 'ok', 'observed': SCENARIOS[scenario], 'evidence': ['fixture:' + scenario]}


def records():
    return FakeReadingRecords({'record-1': {'source_id': 'source-1', 'revision': 'r1', 'active': True, 'verified': True}})


class CandidateTests(unittest.TestCase):
    def test_required_source_tools_and_scenarios(self):
        d = candidate(document())
        self.assertEqual(validate(d, records(), [], Scenarios())['capability'], 'blocked_by_capability')
        no_source = document(); no_source['provenance'] = []
        self.assertEqual(validate(candidate(no_source), records(), ['read_calendar'], Scenarios())['state'], 'returned_for_revision')
        good = validate(d, records(), ['read_calendar'], Scenarios())
        self.assertEqual(good['state'], 'tested')
        self.assertEqual({k: r['observed'] for k, r in good['validation']['scenarios'].items()}, SCENARIOS)

    def test_every_scenario_is_required_not_model_opinion(self):
        for kind in SCENARIOS:
            class Bad(Scenarios):
                def run(self, draft, scenario):
                    return {'status': 'ok', 'observed': 'looks good', 'evidence': []} if scenario == kind else super().run(draft, scenario)
            self.assertEqual(validate(candidate(document()), records(), ['read_calendar'], Bad())['state'], 'returned_for_revision')

    def test_revision_and_untrusted_fields(self):
        first = candidate(document())
        second = revise(first, document())
        self.assertNotEqual(first['content_hash'], second['content_hash'])
        self.assertEqual(second['version'], 2)
        for key in ('approval', 'state', 'path', 'profile'):
            with self.assertRaises(ValueError):
                candidate(dict(document(), **{key: 'approved'}))
        bad = document(); bad['skill_id'] = '../MEMORY'
        with self.assertRaises(ValueError): candidate(bad)

    def test_execution_unknown_preserved_and_no_api(self):
        req = ExecutionRequest('exec', 'workflow', 'skill_draft', 'cheap_semantic', {}, (), {}, {'requests': 1})
        for state in ('partial', 'unknown', 'failed'):
            runner = FakeExecution(ExecutionResult('exec', state, document()))
            draft, result = draft_skill(req, runner)
            self.assertIsNone(draft)
            self.assertIsNone(result.usage_refs)
            self.assertEqual(result.status, state)
        self.assertEqual(draft_skill(req, FakeExecution(ExecutionResult('exec', 'ok', document())))[0]['state'], 'draft')
