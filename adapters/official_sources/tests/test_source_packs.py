import copy
import json
from pathlib import Path
import tempfile
import unittest
from adapters.capability_contracts import SourceProfile, CapabilityResult
from adapters.official_sources.tests.fakes import entry, NOW

FIXTURES = Path(__file__).parent / 'fixtures'


class CatalogTests(unittest.TestCase):
    def setUp(self):
        from adapters.official_sources.catalog import load_catalog
        self.load = load_catalog

    def custom(self, entries, regions=None):
        with tempfile.TemporaryDirectory(dir=FIXTURES) as tmp:
            root = Path(tmp)
            (root / 'sample.json').write_text(json.dumps(entries))
            (root / 'regions.json').write_text(json.dumps(regions or dict(
                status='pending_c0_confirmation', regions=[], note='待 C0')))
            return self.load(root)

    def test_delivered_packs_and_profiles(self):
        catalog = self.load()
        self.assertEqual(len(list(catalog.pack_dir.glob('*.json'))), 3)
        self.assertGreaterEqual(len(catalog.entries), 2)
        for item in catalog.entries:
            p = SourceProfile.from_dict(item['profile'])
            self.assertEqual(p.official_urls, ())
            self.assertIsNone(p.reviewed_at)
            self.assertTrue(item['empty_reason'].strip())
            self.assertIn(item['status'], ('unverified', 'pending_c0'))

    def test_url_verification_gate(self):
        for status, reviewed, verification in (
            ('unverified', None, None), ('verified', NOW, None),
            ('verified', None, dict(checked_by='fixture', checked_at=NOW, evidence_note='Synthetic'))):
            item = entry()
            item['profile']['official_urls'] = ['https://school.example/rule']
            item['profile']['reviewed_at'] = reviewed
            item['status'], item['verification'] = status, verification
            with self.subTest(status=status, reviewed=reviewed), self.assertRaises(ValueError):
                self.custom([item])

    def test_verified_synthetic_entry(self):
        item = entry()
        item.update(status='verified', empty_reason=None, verification=dict(
            checked_by='synthetic-verifier', checked_at=NOW, evidence_note='Synthetic fixture'))
        item['profile'].update(official_urls=['https://school.example/rule'], reviewed_at=NOW)
        self.assertEqual(self.custom([item]).coverage_report()['verified'], 1)

    def test_monash_jurisdictions(self):
        items = self.load().entries
        self.assertEqual({x['profile']['jurisdiction'] for x in items}, {'MY', 'AU'})
        self.assertEqual(len({x['profile']['source_id'] for x in items}), len(items))
        bad = entry()
        bad['profile']['jurisdiction'] = ['MY', 'AU']
        with self.assertRaises(ValueError):
            self.custom([bad])
        bad['profile']['jurisdiction'] = 'MY/AU'
        with self.assertRaises(ValueError):
            self.custom([bad])

    def test_duplicate_scope_identity_and_year_rule(self):
        with self.assertRaises(ValueError):
            self.custom([entry(), entry(academic_year='2026')])
        with self.assertRaises(ValueError):
            self.custom([entry(course='SYN101', academic_year='2026')])
        bad = entry(topic='academic_year_rules')
        with self.assertRaises(ValueError):
            self.custom([bad])
        self.assertEqual(len(self.custom([entry('course', course='SYN101'),
            entry('year', academic_year='2026', topic='academic_year_rules')]).entries), 2)

    def test_campus_resolution_no_national_fallback(self):
        catalog = self.load()
        result = catalog.resolve({'institution': 'Monash'})
        self.assertIsInstance(result, CapabilityResult)
        self.assertEqual(result.status, 'unknown')
        self.assertIn('campus', result.data['needs_clarification'])
        self.assertEqual(set(result.data['candidates']), {x['profile']['source_id'] for x in catalog.entries})
        campus = next(x['scope']['campus'] for x in catalog.entries if x['profile']['jurisdiction'] == 'MY')
        result = catalog.resolve({'institution': 'Monash', 'campus': campus}).to_dict()
        self.assertEqual(result['status'], 'ok')
        self.assertTrue(all(x['profile']['jurisdiction'] == 'MY' for x in result['data']['entries']))
        generic = entry('generic', institution=None, campus=None, region='MY')
        self.assertEqual(self.custom([generic]).resolve({'institution': 'Monash'}).status, 'unavailable')

    def test_year_clarification_and_exact_filters(self):
        catalog = self.custom([entry('year1', academic_year='2025'), entry('year2', academic_year='2026')])
        result = catalog.resolve({'institution': 'Monash', 'campus': 'Malaysia'})
        self.assertEqual(result.status, 'unknown')
        self.assertIn('academic_year', result.data['needs_clarification'])
        self.assertEqual(catalog.resolve({'institution': 'Monash', 'campus': 'Malaysia',
            'academic_year': '2026'}).data['entries'][0]['profile']['source_id'], 'year2')
        missing = catalog.resolve({'institution': 'Monash', 'course': 'OTHER'})
        self.assertEqual(missing.status, 'unavailable')
        self.assertIn('no_catalog_entry', missing.gaps)

    def test_region_pending_and_confirmed_limits(self):
        report = self.load().coverage_report()
        self.assertEqual(report['regions_confirmed'], 0)
        self.assertIn('待 C0', report['regions_note'])
        regions = dict(status='confirmed', note='Synthetic', regions=[dict(
            region_id=f'r{i}', name=f'Synthetic {i}', status='confirmed', empty_reason=None) for i in range(9)])
        self.assertEqual(self.custom([], regions).coverage_report()['regions_confirmed'], 9)
        for rows in (regions['regions'] + [dict(regions['regions'][0], region_id='r9')],
                     regions['regions'] + [], [regions['regions'][0]] * 2):
            if len(rows) == 9:
                rows = copy.deepcopy(rows)
                rows[1]['region_id'] = rows[0]['region_id']
            with self.subTest(rows=len(rows)), self.assertRaises(ValueError):
                self.custom([], dict(regions, regions=rows))

    def test_coverage_classes_are_independent(self):
        entries = [entry('a'), entry('b'), entry('c')]
        for item, kind in zip(entries, ('public_school', 'authorized_account', 'e2e_transaction')):
            item['coverage_class'] = kind
        report = self.custom(entries).coverage_report()
        self.assertEqual(report['coverage_classes'], dict(public_school=1, authorized_account=1, e2e_transaction=1))
        self.assertEqual(report['unverified'], 3)
        self.assertTrue(report['entries_are_not_service_completeness'])

    def test_invalid_scope_and_url_safety(self):
        for field, value in (('coverage_class', 'all'), ('empty_reason', ''), ('status', 'invented')):
            bad = entry()
            bad[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.custom([bad])
        bad = entry()
        bad['scope']['owner'] = 'forged'
        with self.assertRaises(ValueError):
            self.custom([bad])

    def test_model_bindings_rejected(self):
        with self.assertRaises(ValueError):
            self.load().resolve({'institution': 'Monash', 'owner': 'forged'})
