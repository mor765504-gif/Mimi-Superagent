"""Directed regressions for the two U03 Luna source findings."""
from test_adapter import CoreCase, NOW, IDENTITY
from core.tests.authority_fixture import trusted_tools
from server.features.mimi_today_brief.adapter import BriefAdapter, BoundCoreTools
from assisthub_core.contracts import make_tool_response
from assisthub_core.tools.registry import ToolContext
import unittest


class CoreOutageTest(unittest.TestCase):
    def adapter(self, core):
        class Provider:
            def __init__(self, value):
                self.value = value

            def read(self, identity):
                return self.value.copy()

        self.sources = {
            'feed': {'status': 'ok', 'as_of': '2026-10-25T22:00:00Z',
                     'unread_count': 2, 'items': [], 'version': 7},
            'goals': {'status': 'empty', 'as_of': '2026-10-25T21:00:00Z', 'items': []},
            'morning': {'status': 'unknown', 'as_of': '2026-10-25T20:00:00Z',
                        'error': 'next run not reported'},
        }
        return BriefAdapter(core, feed=Provider(self.sources['feed']),
                            goals=Provider(self.sources['goals']),
                            job=Provider(self.sources['morning']), clock=lambda: NOW)

    def assert_outage(self, result, error, as_of):
        for name, expected in self.sources.items():
            self.assertEqual(result[name], expected, name)
        for name in ('tasks', 'waiting', 'schedule', 'actions'):
            with self.subTest(section=name):
                self.assertEqual(result[name], {
                    'status': 'unavailable', 'error': error, 'as_of': as_of})
        self.assertEqual(result['status'], 'unavailable')
        self.assertEqual(result['as_of'], as_of)
        self.assertEqual(result['error'], error)

    def test_returned_unavailable_preserves_error_and_source_time(self):
        response = make_tool_response('get_brief', 'unavailable', NOW.isoformat(),
                                      error='canonical_snapshot_unavailable')

        class Core:
            def call(self, name, payload, identity):
                return response

        self.assert_outage(self.adapter(Core()).today(IDENTITY),
                           response['error'], response['as_of'])

    def test_native_registry_reader_exception_preserves_its_unavailable_envelope(self):
        def broken_reader():
            raise OSError('isolated snapshot unreadable')

        core = BoundCoreTools({('test-owner', 'test-profile'): ToolContext(
            broken_reader, {}, now=lambda: NOW, owner_ref='test-owner', scope='test-profile',
            **trusted_tools(principal='test-owner', scope='test-profile'))})
        self.assert_outage(self.adapter(core).today(IDENTITY),
                           'canonical_snapshot_unavailable', NOW.isoformat())

    def test_transport_exception_does_not_invent_source_time(self):
        class Core:
            def call(self, name, payload, identity):
                raise OSError('Core socket closed')

        self.assert_outage(self.adapter(Core()).today(IDENTITY), 'Core socket closed', None)

    def test_malformed_brief_is_unavailable_and_other_sections_survive(self):
        class Core:
            def call(self, name, payload, identity):
                return {'status': 'ok', 'as_of': NOW.isoformat(), 'data': ['invalid']}

        self.assert_outage(self.adapter(Core()).today(IDENTITY),
                           'Core brief returned no data object', NOW.isoformat())

    def test_one_failed_section_keeps_other_core_sections_independent(self):
        sections = {
            'tasks': {'status': 'unavailable', 'error': 'task read failed',
                      'as_of': '2026-10-25T19:00:00Z'},
            'waiting': {'status': 'empty', 'waiting_count': 0},
            'schedule': {'status': 'ok', 'today_commitments': [{'event_id': 'native'}]},
            'actions': {'status': 'unknown', 'gaps': ['coverage unknown']},
        }

        class Core:
            def call(self, name, payload, identity):
                return make_tool_response('get_brief', 'unknown', NOW.isoformat(), data=sections)

        result = self.adapter(Core()).today(IDENTITY)
        for name, expected in sections.items():
            self.assertEqual(result[name], {'as_of': NOW.isoformat(), **expected})
        for name, expected in self.sources.items():
            self.assertEqual(result[name], expected)


class TodayRetiredOriginTest(CoreCase):
    def test_actual_core_task_origins_are_filtered_before_today_projection(self):
        retired = self.store.command('record_task', {
            'title': 'Retired assignment', 'origin': 'moodle', 'due': '2026-10-26'}, NOW)['task']
        retained = [self.store.command('record_task', {
            'title': origin + ' Moodle follow-up', 'origin': origin, 'due': '2026-10-26'}, NOW)['task']
                    for origin in ('manual', 'gmail', 'hermes')]
        before = list(self.store.conn.iterdump())
        result = self.adapter.today(IDENTITY)
        self.assertEqual({t['task_id'] for t in result['tasks']['today']},
                         {t['task_id'] for t in retained})
        self.assertNotIn(retired['task_id'], str(result['tasks']))
        self.assertEqual(before, list(self.store.conn.iterdump()))
