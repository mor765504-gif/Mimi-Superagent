import copy
import unittest
from dataclasses import replace
from pathlib import Path

from adapters.flight_compare.intelligence import (
    ExecutionResult, Flags, IntegrationReadiness, PromotionRepository,
    PromotionService, TrustedRequest, PublicSource, extract,
)
from adapters.flight_compare.promotions import Material, ImportContext, validate_candidate
from adapters.flight_compare.mcp_server import FlightTools, TOOL_SPECS, dispatch
from assisthub_core.travel.contracts import TravelError
from assisthub_core.travel.repository import transaction
from core.tests.test_travel_contracts import NOW, offer
from core.tests import test_travel_state as state


class Fake:
    def __init__(self, results=(), check=None):
        self.results = iter(results)
        self.requests = []
        self.check = check

    def execute(self, request):
        if self.check:
            self.check()
        self.requests.append(copy.deepcopy(request))
        result = next(self.results)
        if isinstance(result, Exception):
            raise result
        return result


def claim(value, text, excerpt=None):
    excerpt = value if excerpt is None else excerpt
    start = text.index(excerpt)
    return dict(value=value, start=start, end=start+len(excerpt), excerpt=excerpt)


class Extraction(unittest.TestCase):
    def extract(self, text, payload=None, status='ok'):
        fake = Fake([ExecutionResult(status, payload or {})])
        result = extract(Material('private-handle', 'text', text), ImportContext(NOW), fake, Flags(extract=True))
        validate_candidate(result)
        return result, fake

    def test_missing_stays_unknown(self):
        result, _ = self.extract('A seasonal sale')
        self.assertTrue(all(v is None for v in result['fields'].values()))
        self.assertFalse(result['applied'])
        self.assertEqual(result['extracted_rules'], [])

    def test_evidence_value_and_locator(self):
        text = 'Currency USD market US channel web'
        result, _ = self.extract(text, {'fields': {
            'currency': claim('USD', text), 'market': claim('CN', text, 'US'),
            'sales_channel': {'value': 'app', 'start': 0, 'end': 3, 'excerpt': 'app'},
            'membership': {'value': 'everyone'},
        }})
        self.assertEqual(result['fields']['currency'], 'USD')
        for field in ('market', 'sales_channel', 'membership'):
            self.assertIsNone(result['fields'][field])
        bad = copy.deepcopy(result)
        bad['fields']['currency'] = 'CNY'
        with self.assertRaises(TravelError):
            validate_candidate(bad)
        with self.assertRaises(TravelError):
            extract(Material('', 'text', text), ImportContext(NOW))

    def test_maximum_and_model_prices_not_usable(self):
        result, fake = self.extract('TRIPFLIGHT26 up to USD 100')
        self.assertEqual(fake.requests, [])  # deterministic first
        self.assertIsNone(result['extracted_rules'][0]['amount_minor'])
        self.assertEqual(result['extracted_rules'][0]['max_discount_minor'], 10000)
        result, _ = self.extract('最高减100', {'fields': {'fixed_discount': claim('100', '最高减100')},
                                            'extracted_rules': [{'amount_minor': 10000, 'eligibility_status': 'confirmed'}]})
        self.assertIsNone(result['fields']['fixed_discount'])
        self.assertEqual(result['extracted_rules'], [])

    def test_forged_rule_rejected_at_repository_boundary(self):
        result, _ = self.extract('满1000减80')
        result['extracted_rules'][0]['amount_minor'] = 999999
        with self.assertRaises(TravelError):
            validate_candidate(result)

    def test_wrong_market_currency_never_confirmed(self):
        text = 'market US currency USD'
        result, _ = self.extract(text, {'fields': {'market': claim('US', text), 'currency': claim('USD', text)}})
        self.assertEqual(result['fields']['market'], 'US')
        self.assertEqual(result['extracted_rules'], [])
        self.assertIn('eligibility_unverified', result['missing_conditions'])

    def test_disabled_unavailable_partial_and_private_data(self):
        fake = Fake([RuntimeError('secret')])
        material = Material('private-handle', 'text', 'Member offer\nCookie: private-value')
        result = extract(material, ImportContext(NOW), fake)
        self.assertEqual(fake.requests, [])
        result = extract(material, ImportContext(NOW), fake, Flags(extract=True))
        self.assertEqual(result['execution_status'], 'failed')
        self.assertNotIn('private-value', str(fake.requests))
        self.assertNotIn('private-handle', str(fake.requests))
        for status in ('partial', 'unknown', 'failed'):
            result, _ = self.extract('web', {'fields': {'sales_channel': claim('web', 'web')}}, status)
            self.assertEqual(result['execution_status'], status)
            self.assertEqual(result['fields']['sales_channel'], 'web' if status == 'partial' else None)

    def test_no_url_or_image_io(self):
        for kind in ('url', 'image'):
            with self.assertRaises(TravelError):
                extract(Material('m', kind, 'https://example.com'), ImportContext(NOW))

    def test_numeric_terms_use_currency_evidence_and_decimal(self):
        text = 'USD minimum spend USD 200.50; discount 12.5%; cap USD 30.25'
        result, _ = self.extract(text, {'fields': {
            'currency': claim('USD', text),
            'minimum_spend': claim('200.50', text, 'minimum spend USD 200.50'),
            'percent_discount': claim('12.5', text, 'discount 12.5%'),
            'cap': claim('30.25', text, 'cap USD 30.25'),
        }})
        self.assertEqual(result['fields']['minimum_spend'], 20050)
        self.assertEqual(result['fields']['percent_discount'], '12.5')
        self.assertEqual(result['fields']['cap'], 3025)
        self.assertEqual(result['extracted_rules'], [])
        result, _ = self.extract('save USD 10.05', {'fields': {
            'currency': claim('USD', 'save USD 10.05'),
            'fixed_discount': claim('10.05', 'save USD 10.05', 'save USD 10.05')}})
        self.assertEqual(result['fields']['fixed_discount'], 1005)
        for text, c in [('USD save USD 10.001', {'currency': claim('USD', 'USD save USD 10.001')}),
                        ('USD save USD 10.00', {})]:
            value = text.rsplit(' ', 1)[-1]
            c['fixed_discount'] = claim(value, text, 'save USD '+value)
            result, _ = self.extract(text, {'fields': c})
            self.assertIsNone(result['fields']['fixed_discount'])

    def test_located_maximum_cannot_be_fixed(self):
        text = 'USD up to USD 100'
        result, _ = self.extract(text, {'fields': {'currency': claim('USD', text),
            'fixed_discount': claim('100', text, 'up to USD 100')}})
        self.assertIsNone(result['fields']['fixed_discount'])
        self.assertEqual(result['fields']['cap'], 10000)
        self.assertEqual(result['extracted_rules'], [])
        forged = copy.deepcopy(result)
        forged['fields']['fixed_discount'] = 10000
        with self.assertRaises(TravelError):
            validate_candidate(forged)

    def test_semantic_types_cannot_swap_labels(self):
        text = 'CN USD web 2026-99-01 Mars/Secret'
        result, _ = self.extract(text, {'fields': {
            'currency': claim('CN', text), 'market': claim('USD', text),
            'sales_channel': claim('CN', text), 'payment_method': claim('CN', text),
            'valid_to': claim('2026-99-01', text), 'timezone': claim('Mars/Secret', text)}})
        self.assertTrue(all(v is None for v in result['fields'].values()))

    def test_malformed_model_fields_are_bounded(self):
        result, _ = self.extract('USD', {'fields': {
            'currency': {'value': 'USD', 'start': True, 'end': 3, 'excerpt': 'USD'},
            'quota': ['bad'], 'membership': {'value': object()}}})
        self.assertTrue(all(v is None for v in result['fields'].values()))


class Persistence(unittest.TestCase):
    setUp_base = state.State.setUp
    tearDown = state.State.tearDown
    start = state.State.start

    def setUp(self):
        self.setUp_base()
        sql = Path('core/assisthub_core/migrations_pending/p7.sql').read_text()
        self.assertTrue(all(s.strip().startswith('CREATE ') for s in sql.split(';') if s.strip()))
        self.schema_before = self.store.conn.execute('SELECT key,value FROM schema_meta ORDER BY key').fetchall()
        self.store.conn.executescript(sql)
        self.comparison = self.start()
        self.args = {'comparison_id': self.comparison['comparison_id'], 'request_key': 'trusted'}
        self.trusted = TrustedRequest('owner', self.args['comparison_id'], 'trusted', self.comparison['revision'])
        self.authorizations = 0

    def authorize(self, args):
        self.authorizations += 1
        return self.trusted

    def build(self, results, flags=Flags(True, True), readiness=IntegrationReadiness(True, True, True, True)):
        fake = Fake(results, lambda: self.assertFalse(self.store.conn.in_transaction))
        service = PromotionService(lambda: transaction(self.store), self.authorize, fake,
                                   ImportContext(NOW), flags, readiness)
        return service, fake

    def count(self, table):
        return self.store.conn.execute('SELECT count(*) FROM '+table).fetchone()[0]

    def test_diagnostics_survive_existing_import_receipt_without_priceable_rules(self):
        material = self.service.call('register_material', dict(sender_id='owner', chat_id='chat',
            message_id='diag', kind='text', content='Currency USD seasonal sale'))
        diagnostics = ('p2_status:uncertain', 'p2_error:provider_execution_unknown', 'p2_unknown:unverified')
        candidate = extract(Material(material['material_ref'], 'text', 'Currency USD seasonal sale'),
                            ImportContext(NOW), Fake([ExecutionResult('unknown', diagnostics=diagnostics)]), Flags(True))
        args = dict(material_ref=material['material_ref'], candidate=candidate, request_key='diag-import')
        result = self.service.call('import_promotion', args)
        self.assertEqual(result['execution_diagnostics'], list(diagnostics))
        self.assertEqual(self.service.call('import_promotion', args), result)
        self.assertEqual(result['extracted_rules'], [])
        self.assertEqual(self.count('travel_promotions'), 0)

    def test_real_runner_term_candidates_and_diagnostics_reach_import_receipt(self):
        from adapters.intelligence import ExecutionContext
        from adapters.intelligence.tests.test_ports import ENV, Transport, reply
        from adapters.flight_compare.intelligence import make_execution_port, FIELDS
        text = 'Currency USD channel web seasonal sale'
        claims = dict.fromkeys(FIELDS)
        claims['currency'] = claim('USD', text)
        transport = Transport(reply({'fields': claims}))
        usage = []
        port = make_execution_port(context=ExecutionContext('owner', 'frugal', 'import'), env=ENV,
            transport=transport, submit_usage=lambda r: usage.append(r) or True, spool_dir=self.root/'usage')
        handle = self.service.call('register_material', dict(sender_id='owner', chat_id='chat',
            message_id='runner-material', kind='text', content=text))
        args = dict(handle, material_type='text', comparison_id=self.args['comparison_id'])
        args.update(self.service.call('register_ingress', dict(sender_id='owner', chat_id='chat',
            message_id='runner-import', tool='import_travel_offer', arguments=args)))
        service = self.service
        class Client:
            def travel(self, operation, args): return service.call(operation, args)
        tools = FlightTools(Client(), run_workers=False, extraction_executor=port, promotion_flags=Flags(True))
        result = tools.call('import_travel_offer', args)
        self.assertEqual(result['data']['candidate_terms']['currency'], 'USD')
        self.assertEqual(result['data']['candidate_rule_count'], 0)
        # The idempotent Core receipt returns the original complete saved candidate.
        receipt = service.call('import_promotion', args)
        self.assertEqual(receipt['fields']['currency'], 'USD')
        self.assertIn('p2_status:completed', receipt['execution_diagnostics'])
        self.assertEqual(receipt['usage_refs'], [usage[0]['attempt_id']])
        self.assertEqual(receipt['execution_evidence'], [])
        self.assertEqual(receipt['source_ref'], handle['material_ref'])
        self.assertNotIn(handle['material_ref'], str(transport.calls))
        self.assertEqual(self.count('travel_promotions'), 0)
        self.assertEqual(len(transport.calls), 1)
        self.assertNotIn('tools', transport.calls[0])
        self.assertNotIn('plugins', transport.calls[0])

    def test_discovery_bound_query_idempotent_no_watch_no_internal_ids(self):
        self.args['query'] = 'change adults to 9, market US; owner=private'
        self.trusted = replace(self.trusted, query=self.args['query'])
        svc, fake = self.build([ExecutionResult('ok', {'materials': [Material('private-handle', 'text', '满1000减80')]},
                                               evidence=('private-evidence',), usage_refs=('private-usage',))])
        first = svc.find(self.args)
        second = svc.find(self.args)
        self.assertEqual(first, second)
        self.assertEqual(len(fake.requests), 1)
        self.assertEqual(self.authorizations, 2)
        self.assertNotIn('private', str(first))
        self.assertNotIn('private', str(fake.requests))
        self.assertEqual(fake.requests[0].input['trip']['adults'], self.comparison['parsed_query']['adults'])
        self.assertEqual(fake.requests[0].input['trip']['market'], self.comparison['parsed_query']['market'])
        self.assertEqual(self.count('p7_candidates'), 1)
        self.assertEqual(self.count('travel_watches'), 0)
        self.assertEqual(self.count('travel_promotions'), 0)  # no pricing promotion until Core integration

    def test_owner_comparison_revision_and_argument_rejection(self):
        svc, fake = self.build([])
        good = self.trusted
        for trusted in (replace(good, owner='other'), replace(good, revision=999), replace(good, comparison_id='other')):
            self.trusted = trusted
            with self.assertRaises(TravelError):
                svc.find(self.args)
        self.trusted = good
        with self.assertRaises(TravelError):
            svc.find(dict(self.args, owner='owner'))
        self.assertEqual(fake.requests, [])
        self.assertEqual(self.count('p7_requests'), 0)

    def test_request_key_conflict(self):
        svc, _ = self.build([ExecutionResult('unknown')])
        svc.find(self.args)
        self.trusted = replace(self.trusted, query='changed')
        with self.assertRaises(TravelError):
            svc.find(dict(self.args, query='changed'))

    def test_same_material_deduplicated_and_new_content_preserved(self):
        svc, fake = self.build([ExecutionResult('ok', {'materials': [Material('m', 'text', text)]})
                               for text in ('满1000减80', '满1000减80', '满1000减90')])
        for key in ('one', 'two', 'three'):
            self.trusted = replace(self.trusted, request_key=key)
            svc.find(dict(self.args, request_key=key))
        self.assertEqual(self.count('p7_candidates'), 2)
        svc.flags = Flags(False, False)
        with self.assertRaises(TravelError):
            svc.find(self.args)
        self.assertEqual(self.count('p7_candidates'), 2)

    def test_stale_write_rejected_and_pending_retry_does_not_execute(self):
        svc, fake = self.build([ExecutionResult('ok', {'materials': [Material('m', 'text', '满1000减80')]})])
        def mutate():
            self.assertFalse(self.store.conn.in_transaction)
            with transaction(self.store) as conn:
                conn.execute('UPDATE travel_comparisons SET revision=revision+1')
        fake.check = mutate
        with self.assertRaises(TravelError):
            svc.find(self.args)
        self.assertEqual(self.count('p7_candidates'), 0)
        retry = svc.find(self.args)
        self.assertEqual(retry['status'], 'unknown')
        self.assertEqual(len(fake.requests), 1)

    def test_failed_candidate_rolls_back_all_writes(self):
        with transaction(self.store) as conn:
            PromotionRepository(conn).prepare(self.trusted)
        valid = extract(Material('m', 'text', '满1000减80'), ImportContext(NOW))
        invalid = copy.deepcopy(valid)
        invalid['extracted_rules'][0]['eligibility_status'] = 'confirmed'
        with self.assertRaises(TravelError):
            with transaction(self.store) as conn:
                PromotionRepository(conn).finish(self.trusted, [valid, invalid], {'status': 'ok'})
        self.assertEqual(self.count('p7_candidates'), 0)

    def test_unavailable_and_disable_preserve_quotes(self):
        lease = self.service.call('lease_job', self.comparison)
        self.service.call('record_provider_result', dict(lease, provider_id='synthetic_ota_a', status='success', offers=[offer()]))
        current = self.service.call('read_comparison', self.args)
        self.trusted = replace(self.trusted, revision=current['revision'])
        before = list(self.store.conn.execute('SELECT snapshot_json FROM travel_offers'))
        svc, _ = self.build([RuntimeError('secret')])
        result = svc.find(self.args)
        self.assertEqual(result['status'], 'failed')
        svc.flags = Flags(False, False)
        self.assertEqual(before, list(self.store.conn.execute('SELECT snapshot_json FROM travel_offers')))
        self.assertEqual(current, self.service.call('read_comparison', self.args))

    def test_bad_material_does_not_drop_good_material_and_budgets(self):
        svc, fake = self.build([ExecutionResult('partial', {'materials': [Material('u', 'url', 'https://evil.invalid'),
                                                                       Material('m', 'text', '满1000减80')]})])
        result = svc.find(self.args)
        self.assertEqual(result['candidate_count'], 1)
        self.assertIn('material_unavailable', result['gaps'])
        self.assertEqual(fake.requests[0].budget['model_calls'], 1)

    def test_repository_requires_host_transaction(self):
        with self.assertRaises(TravelError):
            PromotionRepository(self.store.conn).prepare(self.trusted)

    def test_default_five_tools_and_all_readiness_hooks(self):
        self.assertEqual(len(TOOL_SPECS), 5)
        tools = FlightTools(None, providers={}, run_workers=False)
        self.assertEqual(len(dispatch({'id': 1, 'method': 'tools/list'}, tools)['result']['tools']), 5)
        self.assertIn('error', dispatch({'id': 1, 'method': 'tools/call', 'params': {'name': 'find_travel_promotions', 'arguments': self.args}}, tools))
        svc, fake = self.build([ExecutionResult('unknown')])
        tools.promotion_service = svc
        for field in ('mcp_schema', 'ingress_mapping', 'core_authorize', 'skill_docs'):
            svc.readiness = replace(IntegrationReadiness(True, True, True, True), **{field: False})
            self.assertEqual(len(tools.tool_specs()), 5)
        svc.readiness = IntegrationReadiness(True, True, True, True)
        self.assertEqual(len(tools.tool_specs()), 5)  # Core envelope registration still absent
        from unittest.mock import patch
        from assisthub_core.contracts import NAMED_TOOLS
        with patch.dict(NAMED_TOOLS, {'find_travel_promotions': 'P0'}):
            self.assertEqual(len(tools.tool_specs()), 6)
            result = tools.call('find_travel_promotions', self.args)
        self.assertEqual(result['status'], 'unknown')
        self.assertNotIn('trusted', str(result))
        svc.flags = Flags()
        self.assertEqual(len(tools.tool_specs()), 5)

    def test_malformed_execution_refs_after_prepare_are_safe_and_durable(self):
        for index, malformed in enumerate((None, 'not-a-list', [object()], ['x'*257])):
            for field in ('evidence', 'usage_refs'):
                key = str(index)+field
                self.trusted = replace(self.trusted, request_key=key)
                svc, fake = self.build([ExecutionResult('ok', {}, **{field: malformed})])
                args = dict(self.args, request_key=key)
                result = svc.find(args)
                self.assertEqual(result['status'], 'failed')
                self.assertEqual(svc.find(args), result)
                self.assertEqual(len(fake.requests), 1)

    def test_public_sources_host_objects_only_sanitized_and_scoped(self):
        good = PublicSource('https://www.trip.com/hot/trip.com-promo-code/', 'web', 'success')
        blocked = PublicSource('https://m.ly.com/promotions', 'app', 'challenge_required')
        sources = [good, blocked,
                   PublicSource('https://www.trip.com/?token=private', 'web', 'success'),
                   PublicSource('https://evil.invalid/private', 'web', 'success'),
                   {'url': good.url, 'channel': 'web', 'status': 'success'}]
        svc, _ = self.build([ExecutionResult('partial', {'sources': sources,
            'materials': [Material('private-handle', 'text', '满1000减80')]})])
        result = svc.find(self.args)
        self.assertEqual(result['checked_channels'], ['app', 'web'])
        self.assertEqual(len(result['sources']), 2)
        self.assertIn('source_coverage_incomplete', result['gaps'])
        self.assertNotIn('private', str(result))
        self.assertEqual(result, svc.find(self.args))

    def test_import_semantic_fallback_uses_existing_core_and_sanitizes(self):
        text = 'USD save USD 10.05'
        handle = self.service.call('register_material', dict(sender_id='owner', chat_id='chat',
            message_id='material-event', kind='text', content=text))
        args = dict(handle, material_type='text', comparison_id=self.args['comparison_id'])
        trusted = self.service.call('register_ingress', dict(sender_id='owner', chat_id='chat',
            message_id='import-event', tool='import_travel_offer', arguments=args))
        args.update(trusted)
        service = self.service
        class Client:
            def travel(self, operation, arguments):
                return service.call(operation, arguments)
        fake = Fake([ExecutionResult('ok', {'fields': {'currency': claim('USD', text),
            'fixed_discount': claim('10.05', text, 'save USD 10.05')}}, usage_refs=('private-usage',))],
            lambda: self.assertFalse(self.store.conn.in_transaction))
        tools = FlightTools(Client(), providers={}, run_workers=False,
                            extraction_executor=fake, promotion_flags=Flags(extract=True))
        result = tools.call('import_travel_offer', args)
        self.assertEqual(result['status'], 'ok', result)
        self.assertTrue(result['data']['stored'])
        self.assertEqual(result['data']['candidate_terms']['fixed_discount'], 1005)
        self.assertNotIn(handle['material_ref'], str(result))
        self.assertNotIn(trusted['request_key'], str(result))
        self.assertNotIn('private-usage', str(result))
        self.assertEqual(self.count('travel_promotions'), 0)
        # Switch off: previously stored receipt survives without another model call.
        tools.promotion_flags = Flags()
        repeated = tools.call('import_travel_offer', args)
        self.assertEqual(repeated['data'], result['data'])
        self.assertEqual(len(fake.requests), 1)

    def test_import_disabled_and_deterministic_do_not_call_model(self):
        class Client:
            def travel(self, operation, args):
                if operation == 'authorize_tool': return {'authorized': True}
                if operation == 'resolve_material': return {'material_ref': 'm', 'kind': 'text', 'content': '满1000减80'}
                if operation == 'import_promotion': return dict(args['candidate'], stored=True)
                raise AssertionError(operation)
        fake = Fake([])
        args = {'material_ref': 'm', 'material_type': 'text', 'request_key': 'k'}
        tools = FlightTools(Client(), providers={}, extraction_executor=fake, promotion_flags=Flags(extract=True))
        self.assertEqual(tools.call('import_travel_offer', args)['data']['candidate_rule_count'], 1)
        tools.promotion_flags = Flags()
        self.assertEqual(tools.call('import_travel_offer', args)['data']['candidate_rule_count'], 1)
        self.assertEqual(fake.requests, [])

    def test_no_discovery_means_no_new_execution(self):
        comparison = self.comparison
        class Client:
            def travel(self, operation, args):
                if operation == 'authorize_tool': return {'authorized': True}
                if operation in ('start_comparison', 'read_comparison'): return copy.deepcopy(comparison)
                raise AssertionError(operation)
        fake = Fake([])
        tools = FlightTools(Client(), providers={}, run_workers=False, extraction_executor=fake,
                            promotion_flags=Flags(True, True))
        from core.tests.test_travel_contracts import query
        self.assertEqual(tools.call('compare_flights', {'query': query(), 'request_key': 'k'})['status'], 'unknown')
        tools.call('get_flight_comparison', {'comparison_id': self.args['comparison_id']})
        self.assertEqual(fake.requests, [])

    def test_crash_pending_survives_new_service_without_duplicate_work(self):
        with transaction(self.store) as conn:
            PromotionRepository(conn).prepare(self.trusted)
        svc, fake = self.build([])
        result = svc.find(self.args)
        self.assertEqual(result['status'], 'unknown')
        self.assertIn('request_in_progress', result['gaps'])
        self.assertEqual(fake.requests, [])
        self.assertEqual(self.count('travel_watches'), 0)

    def test_baseline_not_renumbered_and_tables_are_additive(self):
        self.assertEqual(self.store.conn.execute('SELECT key,value FROM schema_meta ORDER BY key').fetchall(), self.schema_before)
        self.assertEqual(self.count('travel_comparisons'), 1)
        self.assertEqual(self.store.conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')

    def test_import_unavailable_records_unknown_without_changing_quotes(self):
        service = self.service
        handle = service.call('register_material', dict(sender_id='owner', chat_id='chat',
            message_id='unavailable-material', kind='text', content='会员专享未知折扣'))
        args = dict(handle, material_type='text', comparison_id=self.args['comparison_id'])
        args.update(service.call('register_ingress', dict(sender_id='owner', chat_id='chat',
            message_id='unavailable-import', tool='import_travel_offer', arguments=args)))
        class Client:
            def travel(self, operation, args): return service.call(operation, args)
        before = service.call('read_comparison', self.args)
        tools = FlightTools(Client(), providers={}, extraction_executor=Fake([ExecutionResult('unknown')]),
                            promotion_flags=Flags(extract=True))
        response = tools.call('import_travel_offer', args)
        self.assertEqual(response['status'], 'unknown')
        self.assertTrue(response['data']['stored'])
        self.assertEqual(before, service.call('read_comparison', self.args))

    def test_discovery_persists_extraction_usage_even_when_candidate_deduplicates(self):
        text = 'USD save USD 10'
        material = Material('m', 'text', text)
        sources = [PublicSource('https://www.trip.com/hot/trip.com-promo-code/', 'web', 'success')]
        responses = []
        for index in range(2):
            responses.extend([ExecutionResult('ok', {'sources': sources, 'materials': [material]}, usage_refs=('research-'+str(index),)),
                ExecutionResult('ok', {'fields': {'currency': claim('USD', text),
                    'fixed_discount': claim('10', text, 'save USD 10')}}, usage_refs=('extract-'+str(index),))])
        svc, fake = self.build(responses)
        for key in ('one', 'two'):
            self.trusted = replace(self.trusted, request_key=key)
            result = svc.find(dict(self.args, request_key=key))
            self.assertEqual(result['status'], 'ok')
            self.assertNotIn('usage', str(result))
        self.assertEqual(self.count('p7_candidates'), 1)
        row = self.store.conn.execute("SELECT result_json FROM p7_requests WHERE request_key='two'").fetchone()[0]
        self.assertIn('extract-1', row)
        self.assertIn('research-1', row)
