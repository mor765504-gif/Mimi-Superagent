import copy
import json
from pathlib import Path
import tempfile
import unittest
from adapters.capability_contracts import SourceProfile, CapabilityResult
from adapters.official_sources.tests.fakes import entry, NOW

FIXTURES = Path(__file__).resolve().parents[3] / 'tests' / 'fixtures'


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


class PackVersionTests(unittest.TestCase):
    """Versioned packs use synthetic profiles, including retained removals."""

    setUp = CatalogTests.setUp
    custom = CatalogTests.custom

    def pack(self, version='v1', reviewed_at=NOW, entries=None, **metadata):
        return dict(pack_id='synthetic-school', version=version, reviewed_at=reviewed_at,
                    valid_from=None, valid_to=None,
                    entries=[entry('rule', academic_year='2026'), entry('removed')]
                    if entries is None else entries) | metadata

    def versioned(self, packs, *, previous=None, now=NOW):
        with tempfile.TemporaryDirectory(dir=FIXTURES) as tmp:
            root = Path(tmp)
            (root / 'regions.json').write_text(json.dumps(dict(
                status='pending_c0_confirmation', regions=[], note='Synthetic')))
            for index, pack in enumerate(packs):
                (root / f'pack-{index}.json').write_text(json.dumps(pack))
            return self.load(root, previous=previous, clock=lambda: now)

    def test_reload_retains_removed_entries_and_metadata_differences(self):
        old_pack = self.pack()
        old_pack['entries'][0].update(status='verified', empty_reason=None, verification=dict(
            checked_by='synthetic', checked_at=NOW, evidence_note='Synthetic old review'))
        old_pack['entries'][0]['profile'].update(official_urls=['https://school.example/rule'], reviewed_at=NOW)
        previous = self.versioned([old_pack])
        before = copy.deepcopy(previous.history)
        changed = entry('rule', academic_year='2027')
        changed.update(status='verified', empty_reason=None, verification=dict(
            checked_by='synthetic', checked_at='2026-10-04T00:00:00Z', evidence_note='Synthetic new review'))
        changed['profile'].update(valid_from='2026-10-04T00:00:00Z',
                                  official_urls=['https://school.example/rule'],
                                  reviewed_at='2026-10-04T00:00:00Z')
        new_pack = self.pack('v2', '2026-10-04T00:00:00Z', [changed],
                             valid_from='2026-10-04T00:00:00Z',
                             valid_to='2027-10-04T00:00:00Z')
        current = self.versioned([new_pack], previous=previous, now='2026-10-04T00:00:00Z')
        self.assertEqual(previous.history, before)
        self.assertEqual(current.history, [old_pack, new_pack])
        self.assertEqual([e['profile']['source_id'] for e in current.entries], ['rule'])
        difference = current.pack_changes[0]
        self.assertEqual(difference['previous_version'], 'v1')
        self.assertEqual(difference['version'], 'v2')
        self.assertEqual(difference['entries_removed'], ['removed'])
        for field in ('version', 'reviewed_at', 'valid_from', 'valid_to'):
            self.assertEqual(difference['metadata'][field],
                             {'before': old_pack[field], 'after': new_pack[field]})
        self.assertEqual(difference['entries_changed'][0]['scope']['academic_year'],
                         {'before': '2026', 'after': '2027'})
        self.assertEqual(difference['entries_changed'][0]['profile']['valid_from'],
                         {'before': None, 'after': '2026-10-04T00:00:00Z'})
        self.assertEqual(difference['entries_changed'][0]['profile']['reviewed_at'],
                         {'before': NOW, 'after': '2026-10-04T00:00:00Z'})
        self.assertEqual(current.resolve({'academic_year': '2026'}).status, 'unavailable')

    def test_versions_in_one_directory_choose_review_time_not_filename(self):
        old, new = self.pack('v9'), self.pack('v10', '2026-10-04T00:00:00Z', [entry('new')])
        catalog = self.versioned([new, old])
        self.assertEqual(catalog.history, [old, new])
        self.assertEqual([e['profile']['source_id'] for e in catalog.entries], ['new'])
        # Reloading only a stale pack cannot roll back the current version.
        stale = self.versioned([old], previous=catalog)
        self.assertEqual(stale.entries, catalog.entries)
        self.assertEqual(stale.pack_changes, [])

    def test_scope_changes_are_readable_for_campus_course_and_year(self):
        for field, before, after in (('campus', 'Malaysia', 'Australia'),
                                     ('course', 'SYN101', 'SYN102'),
                                     ('academic_year', '2026', '2027')):
            with self.subTest(field=field):
                old = self.pack(entries=[entry('rule', **{field: before})])
                new = self.pack('v2', '2026-10-04T00:00:00Z', [entry('rule', **{field: after})])
                catalog = self.versioned([old, new])
                self.assertEqual(catalog.pack_changes[0]['entries_changed'][0]['scope'][field],
                                 {'before': before, 'after': after})

    def test_expired_and_future_profiles_stay_in_history_only(self):
        expired, future, active = entry('expired'), entry('future'), entry('active')
        expired['profile']['valid_to'] = '2026-10-02T23:59:59Z'
        future['profile']['valid_from'] = '2026-10-04T00:00:00Z'
        active['profile'].update(valid_from=NOW, valid_to=NOW)
        pack = self.pack(entries=[expired, future, active])
        catalog = self.versioned([pack])
        self.assertEqual([e['profile']['source_id'] for e in catalog.entries], ['active'])
        self.assertEqual(catalog.history[0]['entries'], pack['entries'])
        self.assertEqual(catalog.coverage_report()['unverified'], 1)
        later = self.versioned([pack], now='2026-10-04T00:00:00Z')
        self.assertEqual([e['profile']['source_id'] for e in later.entries], ['future'])

    def test_clock_rechecks_validity_without_reloading(self):
        item = entry('rule')
        item['profile']['valid_to'] = NOW
        pack = self.pack(entries=[item])
        with tempfile.TemporaryDirectory(dir=FIXTURES) as tmp:
            root = Path(tmp)
            (root / 'regions.json').write_text(json.dumps(dict(
                status='pending_c0_confirmation', regions=[], note='Synthetic')))
            (root / 'sample.json').write_text(json.dumps(pack))
            now = [NOW]
            catalog = self.load(root, clock=lambda: now[0])
            self.assertEqual(catalog.resolve({}).status, 'ok')
            now[0] = '2026-10-03T00:00:01Z'
            self.assertEqual(catalog.entries, [])
            self.assertEqual(catalog.resolve({}).status, 'unavailable')
            self.assertEqual(catalog.history[0]['entries'], [item])

    def test_pack_valid_from_filters_and_revision_review_time_compares_instants(self):
        old = self.pack('v1', '2026-10-03T08:00:00+08:00')
        new = self.pack('v2', '2026-10-03T01:00:00Z', [entry('new')],
                        valid_from='2026-10-04T00:00:00Z')
        catalog = self.versioned([old, new])
        self.assertEqual(catalog.entries, [])
        self.assertEqual(catalog.history[-1], new)
        self.assertEqual(self.versioned([new], now='2026-10-04T00:00:00Z').entries, new['entries'])

    def test_expired_current_pack_never_falls_back_to_old_version(self):
        old = self.pack()
        new = self.pack('v2', '2026-10-04T00:00:00Z', [entry('new')], valid_to=NOW)
        catalog = self.versioned([old, new], now='2026-10-05T00:00:00Z')
        self.assertEqual(catalog.entries, [])
        self.assertEqual(catalog.resolve({}).status, 'unavailable')
        self.assertEqual(len(catalog.history), 2)

    def test_missing_pack_on_reload_remains_available_with_history(self):
        previous = self.versioned([self.pack()])
        current = self.versioned([], previous=previous)
        self.assertEqual(current.entries, previous.entries)
        self.assertEqual(current.history, previous.history)
        self.assertEqual(current.pack_changes, [])

    def test_history_and_differences_are_defensive_copies(self):
        catalog = self.versioned([self.pack(), self.pack('v2', '2026-10-04T00:00:00Z', [])])
        catalog.history[0]['entries'].clear()
        catalog.pack_changes[0]['entries_removed'].clear()
        self.assertEqual(len(catalog.history[0]['entries']), 2)
        self.assertEqual(catalog.pack_changes[0]['entries_removed'], ['removed', 'rule'])

    def test_reject_conflicting_identity_and_invalid_version_metadata(self):
        original = self.pack()
        modified = self.pack(entries=[entry('different')])
        for packs in ([original, original], [original, modified],
                      [original, self.pack('v2')], [self.pack(version='')],
                      [self.pack(reviewed_at=None)], [self.pack(reviewed_at='2026-10-03')],
                      [self.pack(valid_from='2027-01-01T00:00:00Z', valid_to=NOW)],
                      [self.pack(owner='forged')]):
            with self.subTest(packs=packs), self.assertRaises(ValueError):
                self.versioned(packs)
        previous = self.versioned([original])
        with self.assertRaises(ValueError):
            self.versioned([modified], previous=previous)

    def test_legacy_profiles_also_obey_validity(self):
        expired = entry('expired')
        expired['profile']['valid_to'] = '2000-01-01T00:00:00Z'
        self.assertEqual(self.custom([expired]).entries, [])
