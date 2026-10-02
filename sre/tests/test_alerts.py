import json
import re
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'agent'))
import alerts  # noqa: E402

TZ = timezone(timedelta(hours=8))
T0 = datetime(2026, 10, 2, 14, 0, tzinfo=TZ)
HEALTH = ('host                     degraded       disk_high        disk 86%, memory available 70%\n'
          'moodle-full-sync         degraded       sync_error       last full sync failed\n')


def step(state, problems, minutes, last_change=None, drift=0, health=HEALTH):
    now = T0 + timedelta(minutes=minutes)
    return alerts.plan(state, problems, now, last_change=last_change, drift=drift, health_text=health)


def card_text(card):
    return json.dumps(card, ensure_ascii=False)


class AlertPlanTests(unittest.TestCase):
    def test_a_problem_is_pushed_only_after_ten_minutes(self):
        state = {}
        for minute in range(0, 10):
            cards, state = step(state, ['core host degraded'], minute)
            self.assertEqual(cards, [], minute)
        cards, state = step(state, ['core host degraded'], 10)
        self.assertEqual(len(cards), 1)
        text = card_text(cards[0])
        self.assertIn('主机资源', text)
        self.assertIn('disk 86%', text)  # the concrete reason, not just "degraded"
        self.assertNotIn('core host degraded', text)
        cards, state = step(state, ['core host degraded'], 11)
        self.assertEqual(cards, [])  # once per incident

    def test_flapping_below_ten_minutes_never_pushes(self):
        state = {}
        for minute in range(0, 60):
            problems = ['core host degraded'] if minute % 4 < 2 else []
            cards, state = step(state, problems, minute)
            self.assertEqual(cards, [], minute)

    def test_recovery_is_pushed_only_for_pushed_problems_after_ten_stable_minutes(self):
        state = {}
        for minute in range(0, 11):
            cards, state = step(state, ['core moodle-full-sync degraded'], minute)
        for minute in range(11, 20):
            cards, state = step(state, [], minute)
            self.assertEqual(cards, [], minute)
        cards, state = step(state, ['core moodle-full-sync degraded'], 20)  # came back: no recovery yet
        self.assertEqual(cards, [])
        for minute in range(21, 30):
            cards, state = step(state, [], minute)
            self.assertEqual(cards, [], minute)
        cards, state = step(state, [], 31)
        self.assertEqual(len(cards), 1)
        self.assertIn('已恢复', card_text(cards[0]))
        self.assertIn('Moodle', card_text(cards[0]))
        self.assertEqual(state['open'], {})

    def test_transient_unit_states_are_ignored(self):
        state = {}
        for minute in range(0, 30):
            cards, state = step(state, ['unit not active: hermes-gateway-7944f2ae.service (deactivating)',
                                        'unit not active: assisthub-core.service (activating)'], minute)
            self.assertEqual(cards, [], minute)

    def test_construction_quiet_defers_ordinary_but_not_urgent_problems(self):
        state = {}
        change = T0 + timedelta(minutes=5)
        problems = ['core moodle-full-sync degraded', 'node AI-REALITY-V4 fail']
        sent = []
        for minute in range(0, 40):
            cards, state = step(state, problems, minute, last_change=change)
            sent += [(minute, card_text(c)) for c in cards]
        self.assertEqual(sent[0][0], 10)
        self.assertIn('AI-REALITY-V4', sent[0][1])
        self.assertNotIn('Moodle', sent[0][1])
        self.assertEqual(sent[1][0], 25)  # 20 minutes after the last configuration change
        self.assertIn('Moodle', sent[1][1])
        self.assertEqual(len(sent), 2)

    def test_drift_changes_are_not_pushed(self):
        state = {}
        for minute, drift in enumerate([0, 3, 5, 0, 2]):
            cards, state = step(state, [], minute, drift=drift)
            self.assertEqual(cards, [])

    def test_daily_digest_only_when_something_is_open_or_drifting(self):
        nine = T0.replace(hour=9, minute=0)
        cards, state = alerts.plan({}, [], nine, drift=0, health_text='')
        self.assertEqual(cards, [])
        cards, state = alerts.plan({}, [], nine, drift=2, health_text='')
        self.assertEqual(len(cards), 1)
        self.assertIn('2 个文件', card_text(cards[0]))
        cards, state = alerts.plan(state, [], nine + timedelta(minutes=1), drift=2, health_text='')
        self.assertEqual(cards, [])  # once a day

    def test_digest_lists_long_running_problems_even_if_already_pushed(self):
        state = {}
        start = T0.replace(hour=8, minute=0)
        for minute in range(0, 61):
            cards, state = alerts.plan(state, ['unit failed: assisthub-pg-backup.service'],
                                       start + timedelta(minutes=minute), drift=0, health_text='')
        self.assertEqual(len(cards), 1)
        self.assertIn('日报', card_text(cards[0]))
        self.assertIn('assisthub-pg-backup', card_text(cards[0]))


class CardTests(unittest.TestCase):
    def test_card_is_a_lark_interactive_card_with_a_colour_per_kind(self):
        card = alerts.alert_card([alerts.describe('node HK-HY2 fail', '')], [], T0)
        self.assertEqual(card['header']['template'], 'red')
        self.assertEqual(card['schema'], '2.0')
        self.assertEqual(card['header']['icon']['tag'], 'standard_icon')
        self.assertEqual(card['body']['elements'][0]['icon']['token'], 'error_filled')
        card = alerts.alert_card([], [alerts.describe('core host degraded', HEALTH)], T0)
        self.assertEqual(card['header']['template'], 'green')

    def test_cards_use_lark_icons_not_emoji(self):
        emoji = re.compile('[\\U0001F300-\\U0001FAFF\\u2300-\\u23FF\\u2600-\\u27BF\\u2B50]')
        problems = [alerts.describe(p, HEALTH) for p in ('core host degraded', 'node HK-HY2 fail')]
        for card in (alerts.alert_card(problems, problems[:1], T0), alerts.alert_card([], problems, T0),
                     alerts.digest_card([(problems[0], '10-02 08:00')], 2, T0)):
            text = json.dumps(card, ensure_ascii=False)
            self.assertEqual(emoji.findall(text), [], text)
            tokens = set(re.findall(r'"token": "([^"]+)"', text))
            self.assertLessEqual(tokens, {'error_filled', 'warning_outlined', 'succeed_filled', 'info_outlined'})

    def test_every_known_problem_shape_gets_a_chinese_title(self):
        for problem in ['disk 91%', 'unit failed: x.service', 'unit not active: x.service (inactive)',
                        'core attendance-watcher failed', 'core health unreadable',
                        'runcaihub-healthcheck not success', 'node HK-HY2 fail timeout',
                        'core quick_check: malformed', 'core schema 15 != contracts 16']:
            d = alerts.describe(problem, HEALTH)
            self.assertRegex(d['title'], r'[一-鿿]', problem)


if __name__ == '__main__':
    unittest.main()
