import unittest
from dataclasses import replace
from adapters.secretary_school.identity import SchoolObjectRef
from adapters.mapping.moodle import map_moodle_assignment

NOW = '2026-10-07T04:00:00Z'


class IdentityTests(unittest.TestCase):
    def test_all_dimensions_and_native_namespace(self):
        ref = SchoolObjectRef('site', 'account', None, 'CS1', 'course_module', '007', 'B')
        for changes in ({'site_ref':'other'}, {'account_ref':'other'}, {'term_ref':'2027'},
                        {'course_ref':'other'}, {'kind':'assignment'}, {'object_id':7}, {'cohort_ref':'A'}):
            self.assertNotEqual(ref.identity_key, replace(ref, **changes).identity_key)
        self.assertIsNone(ref.to_dict()['term_ref'])
        self.assertEqual(SchoolObjectRef.from_dict(ref.to_dict()), ref)
        self.assertEqual(ref.to_moodle_ref()['object_id'], '007')

    def test_invalid_dimensions_and_gateway_roundtrip(self):
        for changes in ({'site_ref':''}, {'term_ref':''}, {'cohort_ref':''}, {'object_id':True}):
            with self.assertRaises(ValueError):
                replace(SchoolObjectRef('site','account',None,'C','assignment',7), **changes)
        native = dict(site_ref='site',account_ref='account',course_id=4,kind='assignment',object_id=7)
        ref = SchoolObjectRef.from_moodle_ref(native, term_ref='T', cohort_ref='B')
        self.assertEqual(ref.to_moodle_ref(), native)
        with self.assertRaises(ValueError):
            SchoolObjectRef.from_dict(dict(ref.to_dict(), owner_ref='forged'))

    def test_mapper_keeps_historical_cmid_and_opt_in_binding(self):
        item = dict(externalId='007',courseExternalId='C',title='Assignment',dueAt=NOW)
        legacy = map_moodle_assignment(item, NOW)
        self.assertEqual(legacy['source_event_id'], '007')
        self.assertNotIn('school_object_ref', legacy['payload'])
        ref = SchoolObjectRef('other-university','student',None,'C','course_module','007','B')
        enriched = map_moodle_assignment(item, NOW, school_ref=ref)
        self.assertEqual(enriched['source_event_id'], '007')
        self.assertEqual(enriched['idempotency_key'], 'moodle:007')
        self.assertEqual(enriched['payload']['school_object_ref'], ref.to_dict())
        with self.assertRaises(ValueError):
            map_moodle_assignment(item,NOW,school_ref=replace(ref,kind='assignment'))
        with self.assertRaises(ValueError):
            map_moodle_assignment(item,NOW,school_ref=replace(ref,object_id=7))

    def test_explicit_generic_mapper_namespace_preserves_all_instances(self):
        ref=SchoolObjectRef('site','student','T1','C','course_module','007','B')
        item={'externalId':'007','courseExternalId':'C','dueAt':NOW}
        refs=[ref,replace(ref,site_ref='site2'),replace(ref,account_ref='student2'),
              replace(ref,term_ref='T2'),replace(ref,cohort_ref='A')]
        events=[map_moodle_assignment(item,NOW,school_ref=r,namespace='school/v1') for r in refs]
        self.assertEqual(len({e['idempotency_key'] for e in events}),5)
        self.assertEqual(map_moodle_assignment(item,NOW)['idempotency_key'],'moodle:007')
        self.assertEqual(events[0],map_moodle_assignment(item,NOW,school_ref=ref,namespace='school/v1'))
        with self.assertRaises(ValueError):map_moodle_assignment(item,NOW,namespace='school/v1')
