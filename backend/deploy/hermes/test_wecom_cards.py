"""Offline card wire contracts; unittest only."""
import base64
import copy
import importlib
import importlib.util
import json
import unittest
from adapters.flight_compare.card import render_wecom_decision


class CardTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('wecom_cards'), 'B3 builders missing')
        self.c = importlib.import_module('wecom_cards')

    def test_result_notice_has_real_navigation_and_bounded_character_fields(self):
        with self.assertRaises(ValueError):
            self.c.result_card('用户' * 100, '好' * 200, url='https://example.invalid/result')
        card = self.c.result_card('标题', '正文', url='https://example.invalid/result')
        self.assertEqual(card['card_type'], 'text_notice')
        self.assertEqual(card['card_action'], {'type': 1, 'url': 'https://example.invalid/result'})
        self.assertLessEqual(len(card['main_title']['title']), 26)
        self.assertLessEqual(len(card['sub_title_text']), 112)
        json.dumps(card, ensure_ascii=False).encode('utf8')
        with self.assertRaises(ValueError):
            self.c.result_card('title', 'body', url='javascript:alert(1)')

    def test_selection_preserves_keys_and_does_not_mutate_inputs(self):
        buttons = [{'text': '继续', 'key': 'ui:choose:e30', 'style': 1}]
        before = copy.deepcopy(buttons)
        card = self.c.selection_card('选择', '详细说明', buttons, task_id='task')
        self.assertEqual(card['card_type'], 'button_interaction')
        self.assertEqual(card['task_id'], 'task')
        self.assertEqual(card['button_list'][0]['key'], 'ui:choose:e30')
        self.assertEqual(card['button_list'][0]['text'], '继续')
        self.assertEqual(buttons, before)

    def test_invalid_keys_and_interaction_counts_fail_without_silent_truncation(self):
        for key in ('oops', 'ui:choose:', 'UI:choose:x', 'ui:choose:x\n/approve', 'ui:choose:' + '用户' * 340):
            with self.subTest(key=key[:20]), self.assertRaises(ValueError):
                self.c.selection_card('a', 'b', [{'text': 'ok', 'key': key}], task_id='t')
        for buttons in ([], [{'text': 'ok', 'key': 'ui:choose:e30'}] * 7):
            with self.assertRaises(ValueError):
                self.c.selection_card('a', 'b', buttons, task_id='t')
        with self.assertRaises(ValueError):
            self.c.selection_card('a', 'b', [{'text': 'ok', 'key': 'ui:choose:e30'}], task_id='用户' * 43)

    def test_official_character_budgets_preserve_cjk_and_bound_ascii(self):
        for char in ('a', '用户'):
            with self.subTest(char=char):
                with self.assertRaises(ValueError):
                    self.c.selection_card(char * 27, char * 113,
                        [{'text': char * 11, 'key': 'ui:choose:e30'}],
                        task_id='task', description=char * 30)
                card = self.c.selection_card(char * 26, char * 112,
                    [{'text': char * 10, 'key': 'ui:choose:e30'}],
                    task_id='task', description=char * 30)
                self.assertEqual(card['main_title'], {'title': char * 26, 'desc': char * 30})
                self.assertEqual(card['sub_title_text'], char * 112)
                self.assertEqual(card['button_list'][0]['text'], char * 10)
                result = self.c.result_card(char * 26, char * 112, url='https://example.invalid')
                self.assertEqual(result['main_title']['title'], char * 26)
                self.assertEqual(result['sub_title_text'], char * 112)
                approval = self.c.approval_card(char * 112, char * 30, [('once', 'once', '')], token='t')
                self.assertEqual(approval['sub_title_text'], char * 112)
                companion, card = self.c.approval_card(char * 113, '', [('once', 'once', '')], token='t')
                self.assertIn(char * 113, companion)
                self.assertEqual(card['sub_title_text'], '详情见上一条')

    def test_overlong_description_is_refused_without_truncation(self):
        for description in ('a' * 31, '用户' * 31):
            with self.subTest(description=description), self.assertRaises(ValueError):
                self.c.selection_card('a', 'b', [{'text': 'ok', 'key': 'ui:choose:e30'}], task_id='t', description=description)
            companion, card = self.c.approval_card('command', description, [('once', 'once', '')], token='t')
            self.assertIn(description, companion)
            self.assertEqual(card['main_title'], {'title': '请确认'})

    def test_task_id_uses_only_documented_ascii_alphabet_and_128_bytes(self):
        def build(task):
            return self.c.selection_card('a', 'b', [{'text': 'ok', 'key': 'ui:choose:e30'}], task_id=task)
        for task in ('a' * 128, '09AZaz_-@'):
            self.assertEqual(build(task)['task_id'], task)
        for task in ('a' * 129, '用户', 'has space', 'a.b', 'a:b', 'a/b', 'x\n', ''):
            with self.subTest(task=task), self.assertRaises(ValueError):
                build(task)

    def test_approval_only_offers_prompt_choices_with_bound_token(self):
        card = self.c.approval_card('下模拟单', '需要确认', [('同意这一次', 'once', 'primary'), ('拒绝', 'deny', 'danger')], token='opaque')
        wire = [b['key'].split(':') for b in card['button_list']]
        self.assertEqual([(ns, action) for ns, action, _ in wire], [('approval', 'once'), ('approval', 'deny')])
        values = [json.loads(base64.urlsafe_b64decode(token + '=' * (-len(token) % 4))) for _, _, token in wire]
        self.assertEqual(values, [{'approval': 'once', 'token': 'opaque'}, {'approval': 'deny', 'token': 'opaque'}])
        self.assertEqual(card['task_id'], 'opaque')
        with self.assertRaises(ValueError):
            self.c.approval_card('x', 'y', [('永远', 'unknown', '')], token='t')

    def test_approval_refuses_to_hide_order_details_past_display_budget(self):
        companion, card = self.c.approval_card('x' * 161, 'reason', [('once', 'once', 'primary')], token='t')
        self.assertIn('x' * 161, companion)
        self.assertEqual(card['sub_title_text'], '详情见上一条')

    def test_share_actions_round_trip_to_existing_payload_convention(self):
        pset = {'snapshot_id': 's1', 'proposal_set_hash': 'h1', 'proposals': [
            {'proposal_id': 'p1', 'title': '加入日程', 'recommended': True},
            {'proposal_id': 'p2', 'title': '待讨论', 'recommended': False}]}
        old = copy.deepcopy(pset)
        companion, card = self.c.share_card(pset)
        self.assertEqual([b['text'] for b in card['button_list']], ['确认', '调整', '忽略'])
        values = [self.c.parse_button_key(b['key'])[2] for b in card['button_list']]
        self.assertEqual(values, [
            {'share_intake': 'apply', 'snapshot_id': 's1', 'proposal_set_hash': 'h1', 'proposal_ids': ['p1']},
            {'share_intake': 'adjust', 'snapshot_id': 's1', 'proposal_set_hash': 'h1'},
            {'share_intake': 'ignore', 'snapshot_id': 's1', 'proposal_set_hash': 'h1'}])
        self.assertEqual(pset, old)
        for b in card['button_list']:
            self.assertLessEqual(len(b['key'].encode()), 1024)

    def test_button_json_is_unpadded_base64url_and_refuses_oversize_keys(self):
        self.assertTrue(callable(getattr(self.c, 'encode_button_key', None)), 'generic JSON encoder missing')
        value = {'share_intake': 'apply', 'title': '用户', 'proposal_ids': ['p1']}
        key = self.c.encode_button_key('share', 'apply', value)
        token = base64.urlsafe_b64encode(json.dumps(value, ensure_ascii=True,
            separators=(',', ':')).encode()).decode().rstrip('=')
        self.assertEqual(key, 'share:apply:' + token)
        self.assertEqual(self.c.parse_button_key(key), ('share', 'apply', value))
        # 759 payload bytes -> 1012 base64 chars + 12 prefix bytes = 1024.
        key = self.c.encode_button_key('share', 'apply', {'x': 'a' * 751})
        self.assertEqual(len(key.encode()), 1024)
        self.c.selection_card('a', 'b', [{'text': 'ok', 'key': key}], task_id='t')
        with self.assertRaises(ValueError):
            self.c.encode_button_key('share', 'apply', {'x': 'a' * 752})
        with self.assertRaises(ValueError):
            self.c.selection_card('a', 'b', [{'text': 'ok', 'key': key + 'A'}], task_id='t')
        for token in ('garbage', 'W10', 'e30=', 'e30!', 'bnVsbA'):
            with self.subTest(token=token), self.assertRaises(ValueError):
                self.c.parse_button_key('ui:choose:' + token)

    def test_share_with_no_recommendations_never_offers_apply_and_oversize_refuses(self):
        pset = {'snapshot_id': 's', 'proposal_set_hash': 'h', 'proposals': []}
        _companion, card = self.c.share_card(pset)
        self.assertEqual([b['text'] for b in card['button_list']], ['调整', '忽略'])
        pset['snapshot_id'] = 's' * 2000
        with self.assertRaises(ValueError): self.c.share_card(pset)
        for key in ('share:apply:garbage', 'ui:choose:abc'):
            with self.assertRaises(ValueError): self.c.parse_button_key(key)

    def test_share_ten_proposals_are_all_listed_before_card_and_button_ids_match(self):
        pset = {'snapshot_id': 's', 'proposal_set_hash': 'h', 'proposals': [
            {'proposal_id': f'p{i}', 'title': f'建议 {i}', 'recommended': True}
            for i in range(10)]}
        companion, card = self.c.share_card(pset)
        self.assertLessEqual(len(companion), 4000)
        self.assertIn('共 10 项，完整清单见上一条', card['sub_title_text'])
        apply_value = next(self.c.parse_button_key(b['key'])[2]
                           for b in card['button_list'] if b['text'] == '确认')
        self.assertEqual(apply_value['proposal_ids'], [f'p{i}' for i in range(10)])
        for proposal_id in apply_value['proposal_ids']:
            self.assertIn(proposal_id, companion)

    def test_share_companion_over_4000_characters_is_rejected(self):
        pset = {'snapshot_id': 's', 'proposal_set_hash': 'h', 'proposals': [
            {'proposal_id': f'p{i}', 'title': '详细' * 600, 'recommended': True}
            for i in range(4)]}
        with self.assertRaisesRegex(ValueError, 'over_4000'):
            self.c.share_card(pset)

    def test_frugal_decision_card_preserves_lark_values_and_complete_context(self):
        snapshot = {'comparison_id': 'comparison-1', 'revision': 7,
            'parsed_query': {'origin_airports': ['PEK'], 'destination_airports': ['KIX'],
                'outbound_dates': ['2026-11-01'], 'return_dates': [], 'adults': 1,
                'children_ages': [], 'infants': 0, 'cabin': 'economy'},
            'offers': [{'offer_id': 'offer-1', 'segments': [], 'currency': 'CNY',
                'cash_due_now_estimate': 10000}]}
        actions = {'offer-1': [
            {'action': 'verify', 'action_ref': 'opaque-verify'},
            {'action': 'promotions', 'action_ref': 'opaque-promotions'},
            {'action': 'watch_prompt', 'action_ref': 'opaque-watch'}]}
        built = render_wecom_decision(snapshot, actions)
        card = built[1] if isinstance(built, tuple) else built
        self.assertEqual(card['card_type'], 'button_interaction')
        self.assertEqual([self.c.parse_button_key(b['key'])[2] for b in card['button_list']], [
            {'frugal_action_ref': 'opaque-verify'},
            {'frugal_action_ref': 'opaque-promotions'},
            {'frugal_action_ref': 'opaque-watch'}])
        self.assertLessEqual(len(card['button_list']), 6)
        self.assertTrue(all(len(b['text']) <= 10 for b in card['button_list']))
        self.assertIn('PEK', str(built))

    def test_frugal_decision_card_refuses_action_overflow_without_dropping_buttons(self):
        snapshot = {'comparison_id': 'comparison-1', 'revision': 7,
            'parsed_query': {}, 'offers': [{'offer_id': f'offer-{i}'} for i in range(7)]}
        actions = {f'offer-{i}': [{'action': 'verify', 'action_ref': f'ref{i}'}]
                   for i in range(7)}
        with self.assertRaisesRegex(ValueError, 'button_count_1_to_6_required'):
            render_wecom_decision(snapshot, actions)

    def test_frugal_decision_card_rejects_unknown_currency(self):
        for currency in ('', 'XYZ'):
            snapshot = {'comparison_id': 'comparison-1', 'revision': 7,
                'parsed_query': {}, 'offers': [{'offer_id': 'offer-1', 'currency': currency,
                    'cash_due_now_estimate': 100}]}
            actions = {'offer-1': [{'action': 'verify', 'action_ref': 'ref1'}]}
            with self.subTest(currency=currency), self.assertRaisesRegex(ValueError, '^unknown_currency$'):
                render_wecom_decision(snapshot, actions)

    def test_overlong_titles_and_button_labels_are_rejected(self):
        with self.assertRaises(ValueError):
            self.c.result_card('标题' * 14, '正文', url='https://example.invalid')
        with self.assertRaises(ValueError):
            self.c.selection_card('标题', '正文', [{'text': '确认' * 6,
                'key': 'ui:choose:e30'}], task_id='t')

    def test_approval_long_description_is_preserved_by_companion(self):
        detail = '操作原因：' + '详细内容' * 20
        companion, card = self.c.approval_card(
            '执行危险操作', detail, [('Allow Once', 'once', 'primary')], token='t')
        self.assertTrue(companion)
        self.assertIn(detail, companion)
        self.assertIn('详情见上一条', card['sub_title_text'])
        self.assertLessEqual(len(card['sub_title_text']), 112)

    def test_button_json_escapes_unicode_line_separators(self):
        injected = 'a\u2028b\u2029c\u0085d'
        key = self.c.encode_button_key('ui', 'choose', {'text': injected})
        token = key.rsplit(':', 1)[1]
        raw = base64.urlsafe_b64decode(token + '=' * (-len(token) % 4)).decode()
        self.assertNotIn('\u2028', raw)
        self.assertNotIn('\u2029', raw)
        self.assertNotIn('\u0085', raw)
        self.assertEqual(self.c.parse_button_key(key)[2]['text'], injected)


if __name__ == '__main__':
    unittest.main()
