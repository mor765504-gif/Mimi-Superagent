import json
import unittest
from copy import deepcopy
from pathlib import Path

from assisthub_core.contracts import ContractError
from assisthub_core.enterprise_contracts import fixture_matches_allow, make_ca_response, validate_ca_response


class CAContractTest(unittest.TestCase):
    def test_producer_consumer_outcomes(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/enterprise/ca.json').read_text())
        request = fixture['request']
        for item in fixture['outcomes']:
            with self.subTest(item=item):
                response = make_ca_response(request, **item)
                wire = json.loads(json.dumps(response))
                validate_ca_response(wire)
                self.assertEqual(fixture_matches_allow(request, wire), item['outcome'] == 'allow')
                changed = deepcopy(request)
                changed['customer']['id'] = 'other'
                self.assertFalse(fixture_matches_allow(changed, wire))
                changed = deepcopy(request)
                changed['object']['id'] = 'other'
                self.assertFalse(fixture_matches_allow(changed, wire))

    def test_invalid_responses_fail_closed(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/enterprise/ca.json').read_text())
        request = fixture['request']
        for response in (None, {}, {'version': 'future'},
                         dict(version='c-a/1.0', request=request, outcome='allow', reason='oops'),
                         dict(version='c-a/1.0', request=request, outcome='unknown', reason=None)):
            self.assertFalse(fixture_matches_allow(request, response))
        with self.assertRaises(ContractError):
            make_ca_response(request, 'other', 'reason')


class FakeAuthority:
    """Simulation only: the real trust and atomicity mechanism is unspecified."""
    def __init__(self, response):
        self.response = response
        self.current = True
        self.available = True

    def at_effect_boundary(self, request, effect):
        if self.available and self.current and fixture_matches_allow(request, self.response):
            effect()


class IndependentConsumer:
    def __init__(self, authority):
        self.authority = authority
        self.effects = []

    def execute(self, request):
        try:
            self.authority.at_effect_boundary(request, lambda: self.effects.append('effect'))
        except Exception:
            pass


class ConsumerBoundaryTest(unittest.TestCase):
    def setUp(self):
        self.request = json.loads((Path(__file__).parent / 'fixtures/enterprise/ca.json').read_text())['request']
        self.allow = make_ca_response(self.request, 'allow')

    def test_no_effect_for_non_authority_and_replay(self):
        for response in [None, {}, make_ca_response(self.request, 'deny', 'denied'),
                         make_ca_response(self.request, 'failure', 'failed'),
                         make_ca_response(self.request, 'unknown', 'unknown')]:
            authority = FakeAuthority(response)
            consumer = IndependentConsumer(authority)
            consumer.execute(self.request)
            self.assertEqual(consumer.effects, [])
        for state in ('unavailable', 'revoked', 'expired', 'replaced'):
            authority = FakeAuthority(self.allow)
            consumer = IndependentConsumer(authority)
            if state == 'unavailable':
                authority.available = False
            else:
                authority.current = False
            consumer.execute(self.request)
            self.assertEqual(consumer.effects, [], state)
        authority = FakeAuthority(self.allow)
        consumer = IndependentConsumer(authority)
        consumer.execute(self.request)
        authority.current = False
        consumer.execute(self.request)
        self.assertEqual(consumer.effects, ['effect'])

    def test_binding_and_mutations(self):
        for path in [('customer', 'id'), ('principal', 'id'), ('object', 'kind'),
                     ('object', 'id'), ('action',), ('version',)]:
            changed = deepcopy(self.request)
            target = changed
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = 'different'
            consumer = IndependentConsumer(FakeAuthority(self.allow))
            consumer.execute(changed)
            self.assertEqual(consumer.effects, [], path)
        variants = []
        for key in self.request:
            changed = deepcopy(self.request)
            del changed[key]
            variants.append(changed)
        changed = deepcopy(self.request)
        changed['extra'] = 'x'
        variants.append(changed)
        changed = deepcopy(self.request)
        changed['principal']['id'] = ' '
        variants.append(changed)
        for changed in variants:
            self.assertFalse(fixture_matches_allow(changed, self.allow))
        for mutation in ('missing', 'extra', 'malformed', 'changed'):
            response = deepcopy(self.allow)
            if mutation == 'missing':
                del response['outcome']
            elif mutation == 'extra':
                response['extra'] = True
            elif mutation == 'malformed':
                response['request']['object'] = None
            else:
                response['request']['principal']['id'] = 'other'
            consumer = IndependentConsumer(FakeAuthority(response))
            consumer.execute(self.request)
            self.assertEqual(consumer.effects, [], mutation)


class FragmentConsumer:
    """Independent fake consumer: only validated success is rendered."""
    def __init__(self, version, validator):
        self.version, self.validator = version, validator
        self.rendered = []

    def receive(self, response):
        from assisthub_core.enterprise_contracts import validate_fragment_result
        try:
            validate_fragment_result(response, self.version, self.validator)
            if response['outcome'] == 'success':
                self.rendered.append(deepcopy(response['payload']))
        except (ContractError, TypeError, KeyError):
            pass


class FragmentContractTest(unittest.TestCase):
    def test_calculation_lineage_shape_and_mutations(self):
        from assisthub_core.enterprise_contracts import validate_cf_calculation_lineage
        fact = dict(value='1.25', currency='USD', unit='million', period='2025')
        cell = dict(document_id='doc', revision='r1', page=1, table=1, row=1, column=1, text='1.25', verification_status='unverified')
        item = dict(fact_ref='fact-1', fact=fact, cell=cell)
        envelope = dict(result=deepcopy(fact), inputs=[deepcopy(item), deepcopy(item)],
                        formula=dict(operation='add', operands=[0, 1]),
                        rounding=dict(precision=28, mode='ROUND_HALF_EVEN', emin=-999999, emax=999999))
        self.assertEqual(validate_cf_calculation_lineage(json.loads(json.dumps(envelope))), envelope)
        variants = []
        bad = deepcopy(envelope); bad['inputs'].pop(); variants.append(bad)
        bad = deepcopy(envelope); bad['inputs'][0]['fact_ref'] = ' '; variants.append(bad)
        bad = deepcopy(envelope); bad['inputs'][0]['cell']['verification_status'] = 'verified'; variants.append(bad)
        bad = deepcopy(envelope); bad['formula']['operands'] = [1, 0]; variants.append(bad)
        bad = deepcopy(envelope); bad['formula']['operands'] = [False, True]; variants.append(bad)
        bad = deepcopy(envelope); bad['rounding']['precision'] = 27; variants.append(bad)
        bad = deepcopy(envelope); bad['result']['value'] = 'NaN'; variants.append(bad)
        bad = deepcopy(envelope); bad['extra'] = 1; variants.append(bad)
        for bad in variants:
            with self.subTest(bad=bad), self.assertRaises(ContractError):
                validate_cf_calculation_lineage(bad)

    def test_wire_fixtures_and_independent_consumer(self):
        from assisthub_core.enterprise_contracts import validate_cf_cell, validate_cf_fact, validate_cm_transcript
        for name, version, validator in (('cf-cell', 'c-f/1.0', validate_cf_cell), ('cf-fact', 'c-f/1.0', validate_cf_fact), ('cm-transcript', 'c-m/1.0', validate_cm_transcript)):
            fixtures = json.loads((Path(__file__).parent / 'fixtures/enterprise' / (name + '.json')).read_text())
            consumer = FragmentConsumer(version, validator)
            for result in fixtures:
                consumer.receive(json.loads(json.dumps(result)))
            self.assertEqual(consumer.rendered, [fixtures[0]['payload']])
            bad = deepcopy(fixtures[0]); bad['version'] = 'future'
            consumer.receive(bad)
            bad = deepcopy(fixtures[0]); bad['payload'] = None
            consumer.receive(bad)
            self.assertEqual(len(consumer.rendered), 1)

    def test_fragment_edge_cases(self):
        from assisthub_core.enterprise_contracts import validate_cf_cell, validate_cf_fact, validate_cm_transcript
        fact = dict(value=None, currency='USD', unit='million', period='2025')
        validate_cf_fact(fact)
        for value in ('NaN', 'Infinity', 'bad', 1.2):
            with self.assertRaises(ContractError):
                validate_cf_fact(dict(fact, value=value))
        with self.assertRaises(ContractError):
            validate_cf_cell(dict(document_id='d', revision='r', page=0, table=1, row=1, column=1, text='', verification_status='unverified'))
        transcript = dict(transcript_id='t', revision=1, segments=[dict(text='a', start_ms=0, end_ms=10), dict(text='b', start_ms=5, end_ms=15)])
        validate_cm_transcript(transcript)
        transcript['segments'].reverse()
        with self.assertRaises(ContractError):
            validate_cm_transcript(transcript)


class BrowserOperationalFixtureTest(unittest.TestCase):
    class Authority:
        def __init__(self, ref):
            self.ref, self.closed = deepcopy(ref), False
        def current(self):
            return deepcopy(self.ref), self.closed
        def apply(self, ref, closed):
            self.ref, self.closed = deepcopy(ref), closed

    def setUp(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/enterprise/cb-operational.json').read_text())
        self.ref, self.other = fixture['session'], fixture['other_actor']
        self.authority = self.Authority(self.ref)

    def call(self, operation, actor, ref=None):
        from assisthub_core.enterprise_contracts import cb_fixture_operation
        return cb_fixture_operation(self.authority, dict(operation=operation, actor=actor, session=deepcopy(ref or self.authority.ref), closed=self.authority.closed))

    def test_transitions_and_denials(self):
        owner = self.ref['control_owner']
        self.assertEqual(self.call('observe', self.other)['session'], self.ref)
        self.assertEqual(self.call('input', self.other)['reason'], 'not_owner')
        self.assertEqual(self.call('input', owner)['outcome'], 'success')
        self.assertEqual(self.call('takeover', owner)['reason'], 'already_owner')
        taken = self.call('takeover', self.other)['session']
        self.assertEqual((taken['control_owner'], taken['generation']), (self.other, 2))
        self.assertEqual(self.call('release', owner)['reason'], 'not_owner')
        released = self.call('release', self.other)['session']
        self.assertEqual((released['control_owner'], released['generation']), (owner, 3))
        self.assertEqual(self.call('close', self.other)['reason'], 'not_owner')
        closed = self.call('close', owner)
        self.assertTrue(closed['closed'])
        self.assertEqual(closed['session']['generation'], 4)
        for operation in ('observe', 'input', 'takeover', 'release', 'close'):
            self.assertEqual(self.call(operation, owner)['reason'], 'closed')

    def test_stale_and_unsafe_references(self):
        self.call('takeover', self.other)
        for key in ('generation', 'control_owner'):
            stale = deepcopy(self.authority.ref)
            stale[key] = self.ref[key]
            with self.assertRaises(ContractError):
                self.call('input', self.other, stale)
        for value in ('password=secret', 'opaque:secret', 'opaque:' + 'a' * 31):
            bad = deepcopy(self.authority.ref)
            bad['profile_ref'] = value
            with self.assertRaises(ContractError):
                self.call('observe', self.other, bad)
            with self.assertRaises(ContractError):
                self.call('observe', value)


class BrowserIndependentConsumerTest(BrowserOperationalFixtureTest):
    def test_wire_fixture_consumer(self):
        from assisthub_core.enterprise_contracts import validate_cb_result
        fixtures = json.loads((Path(__file__).parent / 'fixtures/enterprise/cb.json').read_text())
        self.assertEqual(len(fixtures), 10)
        for response in fixtures:
            validate_cb_result(response, response['request'])

    def test_response_binding_and_illegal_transitions(self):
        from assisthub_core.enterprise_contracts import validate_cb_result
        request = dict(operation='takeover', actor=self.other, session=deepcopy(self.ref), closed=False)
        response = self.call('takeover', self.other)
        validate_cb_result(json.loads(json.dumps(response)), request)
        for field, value in (('version', 'future'), ('outcome', 'unknown'), ('reason', 'secret'), ('closed', True)):
            bad = deepcopy(response); bad[field] = value
            with self.assertRaises(ContractError): validate_cb_result(bad, request)
        for field in ('control_owner', 'generation', 'identity'):
            bad = deepcopy(response); bad['session'][field] = self.ref[field]
            if field == 'identity': bad['session'][field] = self.other
            with self.assertRaises(ContractError): validate_cb_result(bad, request)
        changed = deepcopy(request); changed['actor'] = self.ref['control_owner']
        with self.assertRaises(ContractError): validate_cb_result(response, changed)
        for outcome in ('failure', 'unknown'):
            non = dict(version='c-b/1.0', request=deepcopy(request), outcome=outcome, reason='unavailable', session=deepcopy(self.ref), closed=False)
            validate_cb_result(non, request)
            non['session']['generation'] += 1
            with self.assertRaises(ContractError): validate_cb_result(non, request)
