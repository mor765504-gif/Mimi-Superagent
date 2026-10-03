"""RW-S3 direct page-version assertions; all pages and ports are synthetic."""
import copy
import unittest
from unittest.mock import patch

from adapters.capability_contracts import MaterialRef
from adapters.official_sources.changes import check_updates
from adapters.official_sources.tests.fakes import NOW, RULE, NOTICE, profile, html, response, Fetch, Sink


class PageVersionTests(unittest.TestCase):
    def test_same_url_new_academic_year_preserves_old_revision_and_notice_rule(self):
        with patch('socket.socket', side_effect=AssertionError('real network forbidden')):
            sink = Sink()
            source = profile(official_urls=(RULE, NOTICE))
            old_body = html('Academic year 2026: Submit by Friday')
            old_notice = html('Notice for 2026', meta='<meta name="type" content="announcement">',
                              extra='<p><a href="/rule">Rule</a></p>')
            def run(rule_body, notice_body, checkpoint):
                return check_updates(source, checkpoint, fetch_port=Fetch({
                    RULE: response(rule_body), NOTICE: response(notice_body, final_url=NOTICE)}),
                    snapshot_sink=sink, host_ctx={}, clock=lambda: NOW).to_dict()
            first = run(old_body, old_notice, {})
            checkpoint = first['data']['next_checkpoint']
            unchanged_input = copy.deepcopy(checkpoint)
            old_material = MaterialRef.from_dict(first['data']['changes'][0]['material_ref'])
            new_body = html('Academic year 2027: Submit by Monday')
            new_notice = html('Academic year 2027: Submit by Tuesday',
                              meta='<meta name="type" content="announcement">',
                              extra='<p><a href="/rule">Rule</a></p>')
            result = run(new_body, new_notice, checkpoint)
            self.assertEqual(result['status'], 'ok')
            data = result['data']
            change = data['changes'][0]
            new_material = MaterialRef.from_dict(change['material_ref'])
            self.assertEqual(change['url'], RULE)
            self.assertEqual(change['change'], 'new_version')
            self.assertNotEqual(new_material.revision, old_material.revision)
            self.assertEqual(data['next_checkpoint'][RULE]['revision_chain'],
                             [old_material.revision, new_material.revision])
            self.assertEqual(checkpoint, unchanged_input)
            self.assertEqual([body for body, _ in sink.calls],
                             [old_body, old_notice, new_body, new_notice])
            self.assertEqual(data['notices'][0]['relates_to'], RULE)
            self.assertNotEqual(data['next_checkpoint'][NOTICE]['revision'], new_material.revision)
            self.assertTrue(data['conflicts'])
            self.assertTrue(all(c['resolution'] == 'unresolved' for c in data['conflicts']))
            self.assertEqual(data['next_checkpoint'][RULE]['revision'], new_material.revision)
            self.assertIsNone(change['published_at'])
            self.assertIsNone(change['effective_at'])
            self.assertEqual(change['retrieved_at'], NOW)
