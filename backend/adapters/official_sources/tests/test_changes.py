import copy
import unittest
from unittest.mock import patch
from adapters.capability_contracts import CapabilityResult, MaterialRef, EvidenceItem
from adapters.official_sources.tests.fakes import NOW, RULE, NOTICE, profile, html, response, Fetch, Sink


class ChangesTests(unittest.TestCase):
    def setUp(self):
        from adapters.official_sources.changes import check_updates, FetchError
        self.check, self.error = check_updates, FetchError
        self.network = patch('socket.socket', side_effect=AssertionError('real network forbidden'))
        self.network.start()
        self.addCleanup(self.network.stop)
        self.sink = Sink()

    def run_check(self, responses, checkpoint=None, source=None):
        self.fetch = Fetch(responses)
        return self.check(source or profile(), checkpoint or {}, fetch_port=self.fetch,
                          snapshot_sink=self.sink, host_ctx={'owner': 'trusted'}, clock=lambda: NOW)

    def first(self, source=None, responses=None):
        return self.run_check(responses or {RULE: response()}, source=source).to_dict()['data']['next_checkpoint']

    def test_changed_paragraph_revision_chain_and_evidence(self):
        checkpoint = self.first()
        previous = copy.deepcopy(checkpoint)
        result = self.run_check({RULE: response(html('Submit by Monday'))}, checkpoint)
        data = result.to_dict()['data']
        self.assertEqual(result.status, 'ok')
        change = data['changes'][0]
        self.assertEqual(change['change'], 'new_version')
        self.assertNotEqual(change['material_ref']['revision'], checkpoint[RULE]['revision'])
        self.assertIn(checkpoint[RULE]['revision'], data['next_checkpoint'][RULE]['revision_chain'])
        self.assertTrue(change['sections_changed'])
        MaterialRef.from_dict(change['material_ref'])
        for item in change['evidence_items']:
            EvidenceItem.from_dict(item)
            self.assertIn(item['locator']['kind'], ('paragraph', 'table_cell', 'dom_path'))
        self.assertEqual(checkpoint, previous)

    def test_navigation_noise_empty_contract(self):
        checkpoint = self.first()
        result = self.run_check({RULE: response(html(menu='New menu', footer='2026', updated='Today', tracking='two'))}, checkpoint)
        self.assertEqual(result.status, 'empty')
        self.assertEqual(result.gaps, ())
        self.assertIsNone(result.data)  # F0 forbids rich empty data; reported integration gap.
        self.assertEqual(len(self.sink.calls), 1)
        from adapters.official_sources.normalize import extract_html
        self.assertEqual(extract_html(html(), RULE)['revision'],
            extract_html(html(menu='New', footer='2026', updated='Today', tracking='two'), RULE)['revision'])

    def test_404_preserves_checkpoint_single_and_partial(self):
        checkpoint = self.first()
        result = self.run_check({RULE: response(status=404)}, checkpoint)
        self.assertEqual(result.status, 'unavailable')
        self.assertIn('http_404', result.gaps)
        self.assertEqual(result.to_dict()['data']['next_checkpoint'][RULE], checkpoint[RULE])
        self.assertEqual(result.data['changes'][0]['change'], 'unreachable')
        source = profile(official_urls=(RULE, 'https://school.example/other'))
        result = self.run_check({RULE: response(status=410), source.official_urls[1]: response(final_url=source.official_urls[1])}, checkpoint, source)
        self.assertEqual(result.status, 'partial')
        self.assertIn('http_404', result.gaps)
        self.assertEqual(result.to_dict()['data']['next_checkpoint'][RULE], checkpoint[RULE])

    def test_unknown_dates_and_explicit_dates(self):
        result = self.run_check({RULE: response()}).to_dict()['data']['changes'][0]
        self.assertIsNone(result['published_at'])
        self.assertIsNone(result['effective_at'])
        self.assertEqual(result['retrieved_at'], NOW)
        meta = '<meta name="datePublished" content="2026-09-01T00:00:00Z"><meta name="dateEffective" content="2026-10-01T00:00:00Z">'
        change = self.run_check({RULE: response(html(meta=meta))}).data['changes'][0]
        self.assertEqual(change['published_at'], '2026-09-01T00:00:00Z')
        self.assertEqual(change['effective_at'], '2026-10-01T00:00:00Z')

    def test_notice_conflict_does_not_replace_rule(self):
        checkpoint = self.first()
        source = profile(official_urls=(RULE, NOTICE))
        body = html('Submit by Monday', meta='<meta name="type" content="announcement">',
                    extra='<p><a href="/rule">Rule</a></p>')
        result = self.run_check({RULE: response(), NOTICE: response(body, final_url=NOTICE)}, checkpoint, source)
        data = result.to_dict()['data']
        self.assertEqual(data['next_checkpoint'][RULE]['revision'], checkpoint[RULE]['revision'])
        self.assertEqual(len(data['notices']), 1)
        self.assertEqual(data['notices'][0]['relates_to'], RULE)
        self.assertTrue(data['conflicts'])
        self.assertEqual([x['url'] for x in data['changes']], [RULE])

    def test_notice_without_link_has_no_relation(self):
        source = profile(topic='notice', official_urls=(NOTICE,))
        result = self.run_check({NOTICE: response(html('Policy deadline Monday'), final_url=NOTICE)}, source=source)
        self.assertIsNone(result.data['notices'][0]['relates_to'])
        self.assertFalse(result.data['conflicts'])

    def test_no_verified_url_no_fetch(self):
        result = self.run_check({}, source=profile(official_urls=(), reviewed_at=None))
        self.assertEqual(result.status, 'unavailable')
        self.assertIn('no_verified_official_url', result.gaps)
        self.assertEqual(self.fetch.calls, [])

    def test_blocked_redirect_and_original_url(self):
        for target in ('http://127.0.0.1/private', 'https://other.example/rule',
                       'https://school.example:8443/rule', 'https://user:pass@school.example/rule'):
            with self.subTest(target=target):
                result = self.run_check({RULE: response(final_url=target)})
                self.assertIn('blocked_redirect', result.gaps)
        result = self.run_check({}, source=profile(official_urls=('http://127.0.0.1/rule',)))
        self.assertEqual(self.fetch.calls, [])
        self.assertEqual(result.status, 'unavailable')
        self.assertEqual(self.sink.calls, [])

    def test_failures_empty_body_and_unchanged_distinct(self):
        checkpoint = self.first()
        for kind in ('timeout', 'network', 'too_large', 'blocked_redirect'):
            result = self.run_check({RULE: self.error(kind)}, checkpoint)
            self.assertEqual(result.status, 'unavailable')
            self.assertIn(kind, result.gaps)
            self.assertEqual(result.to_dict()['data']['next_checkpoint'], checkpoint)
        for payload, gap in ((response(b'<html><nav>Menu</nav></html>'), 'body_unread'),
                             (response(status=503), 'http_503'),
                             (response(content_type='application/pdf'), 'unsupported_content_type')):
            result = self.run_check({RULE: payload}, checkpoint)
            self.assertEqual(result.status, 'unavailable')
            self.assertIn(gap, result.gaps)
        self.assertEqual(self.run_check({RULE: response()}, checkpoint).status, 'empty')

    def test_checkpoint_and_profile_host_binding_rejected(self):
        for arg in ('checkpoint', 'source'):
            with self.subTest(arg=arg), self.assertRaises(ValueError):
                if arg == 'checkpoint':
                    self.run_check({RULE: response()}, {'owner': 'forged'})
                else:
                    self.run_check({RULE: response()}, source=dict(profile().to_dict(), chat_id='forged'))
        self.assertEqual(self.sink.calls, [])

    def test_table_locators_and_section_added_removed(self):
        checkpoint = self.first()
        body = html(extra='<h2>Fees</h2><table><tr><th>Type</th><th>Fee</th></tr><tr><td>New</td><td>20</td></tr></table>')
        result = self.run_check({RULE: response(body)}, checkpoint).to_dict()['data']
        change = result['changes'][0]
        self.assertTrue(change['sections_added'])
        cells = [x for x in change['evidence_items'] if x['locator']['kind'] == 'table_cell']
        self.assertTrue(cells)
        self.assertEqual(cells[-1]['locator'], dict(kind='table_cell', table=1, row=2, column=2))
        removed = self.run_check({RULE: response()}, result['next_checkpoint']).data['changes'][0]
        self.assertTrue(removed['sections_removed'])

    def test_sink_failure_does_not_advance(self):
        checkpoint = self.first()
        with patch.object(self.sink, 'put', side_effect=OSError('synthetic full disk')):
            result = self.run_check({RULE: response(html('Monday'))}, checkpoint)
        self.assertEqual(result.status, 'unavailable')
        self.assertIn('snapshot_failed', result.gaps)
        self.assertEqual(result.to_dict()['data']['next_checkpoint'], checkpoint)

    def test_structural_normalization_cookie_nested_and_real_link_changes(self):
        from adapters.official_sources.normalize import extract_html
        original = extract_html(html(), RULE)
        noisy = extract_html(html(extra='<div id="cookie-banner"><p>Cookie consent</p><div><p>Accept</p></div></div>'), RULE)
        self.assertEqual(original['revision'], noisy['revision'])
        different = extract_html(html().replace(b'/help?', b'/different?'), RULE)
        self.assertNotEqual(original['revision'], different['revision'])
        self.assertFalse(any('Cookie' in s['text'] for s in noisy['sections']))

    def test_partial_unchanged_success_can_advance(self):
        checkpoint = self.first()
        source = profile(official_urls=(RULE, NOTICE))
        later = '2026-10-04T00:00:00Z'
        result = self.check(source, checkpoint, fetch_port=Fetch({RULE: response(), NOTICE: response(status=404, final_url=NOTICE)}),
            snapshot_sink=self.sink, host_ctx={}, clock=lambda: later)
        self.assertEqual(result.status, 'partial')
        self.assertEqual(result.data['changes'][0]['change'], 'unchanged')
        self.assertEqual(result.data['next_checkpoint'][RULE]['revision'], checkpoint[RULE]['revision'])
        self.assertEqual(result.data['next_checkpoint'][RULE]['last_success_at'], later)

    def test_input_checkpoint_immutable_and_first_seen(self):
        checkpoint = {}
        result = self.run_check({RULE: response()}, checkpoint)
        self.assertEqual(checkpoint, {})
        self.assertIsInstance(result, CapabilityResult)
        self.assertEqual(result.data['changes'][0]['change'], 'first_seen')

    def test_real_paragraph_and_table_indices_include_noise_blocks(self):
        from adapters.official_sources.normalize import extract_html
        body = b'<nav><p>Menu</p><table><tr><td>Noise</td></tr></table></nav><main><h1>Policy</h1><p>Body</p><table><tr><td>Value</td></tr></table></main>'
        sections = extract_html(body, RULE)['sections']
        self.assertEqual(next(s['locator'] for s in sections if s['text'] == 'Body'), dict(kind='paragraph', paragraph=2))
        self.assertEqual(next(s['locator'] for s in sections if s['text'] == 'Value'), dict(kind='table_cell', table=2, row=1, column=1))

    def test_notice_heading_diff_still_flags_linked_deadline(self):
        source = profile(official_urls=(RULE, NOTICE))
        notice = html('Submit by Monday', extra='<p><a href="/rule">Rule</a></p>').replace(b'<h1>Policy</h1>', b'<h1>Announcement</h1>')
        data = self.run_check({RULE: response(), NOTICE: response(notice, final_url=NOTICE)}, source=source).to_dict()['data']
        self.assertEqual(data['notices'][0]['relates_to'], RULE)
        self.assertTrue(data['conflicts'])

    def test_fixture_body_and_snapshot_sha_are_real(self):
        import hashlib
        from pathlib import Path
        body = (Path(__file__).parent / 'fixtures' / 'rule.html').read_bytes()
        item = self.run_check({RULE: response(body)}).to_dict()['data']['changes'][0]
        self.assertEqual(item['material_ref']['sha256'], hashlib.sha256(body).hexdigest())
        self.assertEqual(self.sink.calls[0][0], body)

    def test_success_body_exceeds_limit_is_not_read_or_saved(self):
        result = self.run_check({RULE: response(b'x' * (2 * 1024 * 1024 + 1))})
        self.assertIn('too_large', result.gaps)
        self.assertEqual(result.status, 'unavailable')
        self.assertEqual(self.sink.calls, [])

    def test_notice_relation_survives_rule_unreachable(self):
        checkpoint = self.first()
        source = profile(official_urls=(RULE, NOTICE))
        body = html(meta='<meta name="type" content="announcement">', extra='<p><a href="/rule">Rule</a></p>')
        data = self.run_check({RULE: response(status=404), NOTICE: response(body, final_url=NOTICE)}, checkpoint, source).to_dict()['data']
        self.assertEqual(data['notices'][0]['relates_to'], RULE)
        self.assertEqual(data['next_checkpoint'][RULE], checkpoint[RULE])
