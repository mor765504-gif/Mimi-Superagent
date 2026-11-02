import asyncio
import copy
import json
from pathlib import Path
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest

from adapters.intelligence import ExecutionContext
from adapters.intelligence.openrouter_client import HTTPResponse
from adapters.intelligence.ports import make_port, map_budget
from adapters.ebook_acquire import make_execution_port as ebook_port
from adapters.ebook_acquire.identity import resolve, IDENTITY_SCHEMA
from adapters.ebook_acquire.contracts import ExecutionRequest as EbookRequest, ExecutionContext as EbookContext
from adapters.public_research.intelligence import make_execution_port as research_port
from adapters.public_research.github import GitHubAdapter
from adapters.public_research.web import WebAdapter
from adapters.secretary_school import make_execution_port as school_port
from adapters.secretary_school.service import ExecutionRequest as NoteRequest
from adapters.secretary_school.notes import BOOK_NOTE_SCHEMA, check_note, strict_locator
from adapters.secretary_school.skills import ExecutionRequest as SkillRequest, draft_skill
from adapters.secretary_school.tests.test_skill_candidates import document

ENV = {'LUNA_MODEL': 'fixture/semantic', 'OPENROUTER_API_KEY': 'synthetic-key'}


def reply(payload):
    return HTTPResponse(200, {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(payload)}}]})


def tool_reply(name, args, count=1):
    return HTTPResponse(200, {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [
        {'id': 'call-' + str(i), 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)}}
        for i in range(count)]}}]})


class Transport:
    def __init__(self, *steps): self.steps, self.calls = list(steps), []
    async def __call__(self, url, headers, body, timeout):
        self.calls.append(copy.deepcopy(body))
        step = self.steps.pop(0)
        if isinstance(step, Exception): raise step
        return step(body) if callable(step) else step


class Base:
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.context = ExecutionContext('owner', 'fixture', 'scope', {'search_repositories', 'fetch_public_text'})
        self.usage = []
    def options(self, transport, **extra):
        return dict(context=self.context, env=ENV, transport=transport,
                    spool_dir=Path(self.temp.name)/'usage', submit_usage=lambda r: self.usage.append(r) or True, **extra)
    def ebook_request(self, budget=None):
        return EbookRequest('e', 'w', 'entity_resolve', {}, budget or {'max_requests': 2},
                            ('source:one',), output_schema=IDENTITY_SCHEMA)


class AsyncPorts(Base, unittest.IsolatedAsyncioTestCase):
    async def test_ebook_actual_identity_consumer_and_usage(self):
        transport = Transport(reply({'isbn': '9780306406157', 'suggestions': [{'merge': True, 'isbn': '9780306406157'}]}))
        port = ebook_port(**self.options(transport))
        result = await resolve([{'title': 'A', 'authors': ['One'], 'source_refs': ['source:a']},
                                {'title': 'B', 'authors': ['Two'], 'source_refs': ['source:b']}], executor=port,
                               context=EbookContext('owner', 'fixture', 'scope'))
        self.assertEqual(len(result['works']), 2)
        self.assertEqual(result['ambiguities'][0]['status'], 'ok')
        self.assertEqual(result['ambiguities'][0]['evidence'], ['source:a', 'source:b'])
        self.assertEqual(len(self.usage), 1)
        self.assertIsNone(self.usage[0]['cost_usd'])
        self.assertEqual(self.usage[0]['attempt_id'], result['ambiguities'][0]['usage_refs'][0])
        self.assertEqual(list((Path(self.temp.name)/'usage').glob('*.json')), [])

    async def test_book_note_descriptors_and_sparse_locator_roundtrip(self):
        loc = {'format': 'pdf', 'page_index': 2, 'part': 0, 'text_hash': 'host-hash'}
        source = dict(text='Read this exact text', source_ref='book:one', locator=loc)
        desc = dict(source_ref='book:one', revision='rev-1', locator=loc)
        note = {key: None for key in BOOK_NOTE_SCHEMA['properties']}
        note.update(source_ref='book:one', locator=strict_locator(loc), supporting_excerpt=source['text'], unknowns=[], disagreements=[])
        transport = Transport(reply(note))
        request = NoteRequest('n', 'enrollment', 'book_note', 'cheap_semantic', source, [desc], BOOK_NOTE_SCHEMA,
                              dict(max_model_calls=3, max_web_calls=0, max_local_calls=6, max_output_tokens=8192))
        result = await school_port(**self.options(transport)).execute(request)
        self.assertEqual(result.status, 'ok')
        self.assertEqual(result.sources, [desc])
        self.assertEqual(check_note(result.payload, source)['locator'], loc)
        wire = json.loads(transport.calls[0]['messages'][1]['content'])
        self.assertEqual(wire['input']['source_descriptors'], [desc])
        self.assertEqual(wire['source_refs'], ['book:one'])
        self.assertNotIn('source_descriptors', source)

    async def test_public_fetch_actual_web_consumer_no_fabricated_evidence(self):
        fetched = []
        class Pages:
            async def fetch_public_text(self, url, **limits):
                fetched.append((url, limits)); return {'url': url, 'text': 'version three'}
        def answer(body):
            output = json.loads(body['messages'][-1]['content'])
            return reply({'claims': [{'claim': 'version three', 'source_ids': [output['source']['source_id']],
                                     'qualification': 'observed'}], 'conflicts': []})
        transport = Transport(tool_reply('fetch_public_text', {'url': 'https://example.org/releases'}), answer)
        port = research_port(public_text=Pages(), **self.options(transport))
        result = await WebAdapter(port).research('r', {'question': '版本？', 'allowed_domains': ['example.org']})
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(len(result['sources']), 1)
        self.assertEqual(result['sources'][0]['verification_level'], 'source_linked')
        self.assertEqual(len(result['usage_refs']), 2)
        self.assertEqual(fetched[0][1], {'max_bytes': 200000, 'timeout_s': 15})
        self.assertEqual(transport.calls[0]['tool_choice'], 'required')
        self.assertNotIn('plugins', str(transport.calls))
        self.assertNotIn('response_format', transport.calls[0])
        self.assertTrue(transport.calls[1]['response_format']['json_schema']['strict'])

    async def test_public_search_uses_existing_public_transport_and_isolation(self):
        calls = []
        class HTTP:
            def get(self, url, **kwargs):
                calls.append((url, kwargs))
                return SimpleNamespace(status=200, body={'items': [{'private': False, 'full_name': 'org/repo'}],
                                                          'total_count': 1, 'incomplete_results': False})
        def answer(body):
            out = json.loads(body['messages'][-1]['content'])
            return reply({'claims': [{'claim': 'repository found', 'source_ids': [out['sources'][0]['source_id']],
                                     'qualification': 'reported'}], 'conflicts': []})
        transport = Transport(tool_reply('search_repositories', {'query': 'fixture'}), answer,
                              tool_reply('search_repositories', {'query': 'fixture'}),
                              reply({'claims': [{'claim': 'invented', 'source_ids': ['invented'], 'qualification': 'observed'}], 'conflicts': []}))
        port = research_port(github=GitHubAdapter(HTTP(), environ={}), **self.options(transport))
        first = await WebAdapter(port).research('one', {'question': 'public repository'})
        second = await WebAdapter(port).research('two', {'question': 'public repository'})
        self.assertEqual(first['status'], 'ok')
        self.assertEqual(second['status'], 'partial')
        self.assertEqual(second['claims'][0]['source_ids'], [])
        self.assertEqual(len(second['sources']), 1)
        self.assertNotIn('Authorization', calls[0][1]['headers'])
        self.assertIn('is%3Apublic', calls[0][0])

    async def test_unavailable_invalid_budget_and_host_context_no_calls(self):
        transport = Transport()
        for port, request, reason in (
            (ebook_port(context=self.context, env={}), self.ebook_request(), 'model_configuration_unavailable'),
            (make_port('ebook_acquire', context=self.context, env=ENV, transport=transport), self.ebook_request(), 'usage_sink_unavailable'),
            (ebook_port(**self.options(transport)), self.ebook_request({'max_requests': 2, 'typo': 1}), 'unsupported_budget_field')):
            result = await port.execute(request)
            self.assertEqual(result.status, 'unknown'); self.assertIn(reason, result.errors)
        result = await ebook_port(**self.options(transport)).execute(self.ebook_request(), EbookContext('other', 'fixture', 'scope'))
        self.assertIn('host_context_mismatch', result.errors)
        self.assertEqual(transport.calls, [])
        self.assertEqual(self.usage, [])

    async def test_invalid_schema_and_sync_loop_are_explicit_unavailable(self):
        from dataclasses import replace
        transport = Transport()
        port = ebook_port(**self.options(transport))
        result = await port.execute(replace(self.ebook_request(), output_schema={'required': ['x']}))
        self.assertEqual(result.status, 'unknown')
        self.assertIn('invalid_host_execution_request', result.errors)
        sync = school_port(task_kind='skill_draft', **self.options(transport))
        result = sync.execute(SimpleNamespace(execution_id='sync'))
        self.assertEqual(result.status, 'unknown')
        self.assertIn('p2_error:sync_port_requires_worker_thread', result.unknowns)
        self.assertEqual(transport.calls, [])

    async def test_statuses_usage_timeout_cancel_and_partial(self):
        for step, original, error in [(TimeoutError(), 'uncertain', 'provider_execution_unknown'),
                (HTTPResponse(403, {}), 'unavailable', 'http_403'),
                (HTTPResponse(200, {'choices': [{'message': {}, 'finish_reason': 'length'}]}), 'partial', 'output_truncated')]:
            transport = Transport(step)
            result = await ebook_port(**self.options(transport)).execute(self.ebook_request())
            self.assertEqual(result.status, 'partial' if original == 'partial' else 'unknown')
            self.assertIn('p2_status:' + original, result.unknowns)
            self.assertIn(error, result.errors)
            self.assertEqual(len(result.usage_refs), 1)
        token = Event(); token.set()
        transport = Transport()
        result = await ebook_port(**self.options(transport)).execute(self.ebook_request(), EbookContext('owner', 'fixture', 'scope', token))
        self.assertIn('p2_status:cancelled', result.unknowns)
        self.assertEqual(transport.calls, [])
        self.assertEqual(result.usage_refs, ())

    async def test_usage_core_unavailable_retains_spool_without_replay_model(self):
        transport = Transport(reply({'isbn': None, 'suggestions': []}))
        options = self.options(transport)
        options['submit_usage'] = lambda r: None
        port = ebook_port(**options)
        result = await port.execute(self.ebook_request())
        files = list((Path(self.temp.name)/'usage').glob('*.json'))
        self.assertEqual(len(files), 1)
        record = json.loads(files[0].read_text())
        self.assertEqual(record['attempt_id'], result.usage_refs[0])
        self.assertNotIn('synthetic-key', files[0].read_text())
        self.assertNotIn('suggestions', files[0].read_text())
        port.usage_sink.submit = lambda r: True
        self.assertEqual(port.usage_sink.replay(), 1)
        self.assertEqual(len(transport.calls), 1)

    async def test_public_budget_batch_rejected_before_any_tool(self):
        class Pages:
            async def fetch_public_text(self, *a, **k): raise AssertionError('must not run')
        transport = Transport(tool_reply('fetch_public_text', {'url': 'https://example.org'}, count=5))
        result = await WebAdapter(research_port(public_text=Pages(), **self.options(transport))).research('r', {'question': 'q'})
        self.assertEqual(result['status'], 'unknown')
        self.assertIn('local_call_budget', result['errors'])
        self.assertIn('p2_status:budget_exhausted', result['unknowns'])
        self.assertEqual(len(transport.calls), 1)

    async def test_public_budget_17_explicit_error_before_provider(self):
        from adapters.public_research.contracts import ExecutionRequest
        from adapters.public_research.web import RESEARCH_SCHEMA
        transport = Transport()
        port = research_port(**self.options(transport))
        request = ExecutionRequest('r', 'w', 'public_research', 'public_research', {},
                                   output_schema=RESEARCH_SCHEMA, budget={'web_calls': 17, 'local_calls': 16})
        result = await port.execute(request)
        self.assertEqual(result.status, 'unknown')
        self.assertIn('web_calls_out_of_range_0_16', result.errors)
        self.assertEqual(transport.calls, [])

    async def test_public_without_bridge_unavailable(self):
        transport = Transport()
        result = await WebAdapter(research_port(**self.options(transport))).research('r', {'question': 'q'})
        self.assertEqual(result['status'], 'unknown')
        self.assertIn('public_read_tools_unavailable', result['errors'])
        self.assertEqual(transport.calls, [])


class SyncPorts(Base, unittest.TestCase):
    def skill_request(self):
        doc = document()
        schema = {'type': 'object', 'additionalProperties': False, 'required': list(doc),
                  'properties': {k: ({'type': 'array', 'items': {'type': 'string'}} if isinstance(v, list)
                                     else {'type': 'string'}) for k, v in doc.items()}}
        return SkillRequest('s', 'w', 'skill_draft', 'cheap_semantic', {}, ('record-1',), schema, {'requests': 3})

    def test_skill_draft_consumer_and_original_diagnostics(self):
        transport = Transport(reply(document()), HTTPResponse(403, {}))
        port = school_port(task_kind='skill_draft', **self.options(transport))
        draft, result = draft_skill(self.skill_request(), port)
        self.assertEqual(draft['state'], 'draft')
        self.assertEqual(result.evidence, ('record-1',))
        self.assertEqual(len(result.usage_refs), 1)
        draft, result = draft_skill(self.skill_request(), port)
        self.assertIsNone(draft)
        self.assertIn('p2_error:http_403', result.unknowns)
        self.assertIn('p2_status:unavailable', result.unknowns)

    def test_p7_discovery_disabled_missing_config_and_error_diagnostics(self):
        from adapters.flight_compare.intelligence import make_execution_port, ExecutionRequest, extract, Flags
        from adapters.flight_compare.promotions import Material, ImportContext
        from core.tests.test_travel_contracts import NOW
        transport = Transport(HTTPResponse(403, {}))
        port = make_execution_port(**self.options(transport))
        result = port.execute(ExecutionRequest('public_research', {'trip': {}}, {'tool_calls': 4}))
        self.assertEqual(result.status, 'unknown')
        self.assertIn('p2_error:promotion_discovery_bridge_unavailable', result.diagnostics)
        self.assertEqual(result.payload, {})
        self.assertEqual(transport.calls, [])
        candidate = extract(Material('material:one', 'text', 'Seasonal sale'), ImportContext(NOW), port, Flags(True))
        self.assertIn('p2_status:unavailable', candidate['execution_diagnostics'])
        self.assertIn('p2_error:http_403', candidate['execution_diagnostics'])
        self.assertEqual(candidate['extracted_rules'], [])
        self.assertEqual(candidate['execution_status'], 'unknown')
        missing = make_execution_port(context=self.context, env={})
        candidate = extract(Material('m', 'text', 'Seasonal sale'), ImportContext(NOW), missing, Flags(True))
        self.assertIn('p2_error:model_configuration_unavailable', candidate['execution_diagnostics'])

    def test_budget_web_replaces_legacy_allowance_never_adds(self):
        for web, local in [(4, 4), (12, 16), (16, 16)]:
            result = map_budget(dict(model_requests=3, web_calls=web, local_calls=local), 'public_research')
            self.assertEqual(result.local_calls, web)
            self.assertEqual(result.builtin_calls, 0)
        for web in (17, -1, True, 1.5):
            with self.assertRaisesRegex(ValueError, 'web_calls_out_of_range_0_16'):
                map_budget(dict(web_calls=web), 'public_research')
        with self.assertRaises(ValueError): map_budget(dict(web_calls=1), 'ebook_acquire')
