import unittest
from adapters.capability_contracts.models import EngineeringRole
from adapters.capability_contracts.ui26_dispatch import select_seat, DispatchRejected

class SeatContractTests(unittest.TestCase):
    def setUp(self):
        self.identity={'authenticated':True,'principal':'trusted','profile':'isolated','allowed_seats':['a','b']}
        self.registry={'version':'v1','seats':[{'seat_id':'a','name':'same','status':'active','role_id':'role-a'},
                                                {'seat_id':'b','name':'same','status':'active','role_id':'role-b'}]}
        self.roles=[EngineeringRole('role-a','model-a','high',True,'2026-10-26T00:00:00Z'),
                    EngineeringRole('role-b','model-b','high',True,'2026-10-26T00:00:00Z')]
    def test_stable_id_selects_exact_verified_role(self):
        target=select_seat(self.registry,'b','v1',self.identity,self.roles)
        self.assertEqual((target['seat_id'],target['role_id'],target['model_id']),('b','role-b','model-b'))
    def test_ambiguous_role_is_explicit_rejection(self):
        with self.assertRaises(DispatchRejected) as error:
            select_seat(self.registry,'a','v1',self.identity,self.roles+[self.roles[0]])
        self.assertEqual(error.exception.code,'ROLE_INVALID')
    def test_unverified_and_unavailable_never_select_a_model(self):
        for available,verified in [(None,None),(False,'2026-10-26T00:00:00Z'),(True,None)]:
            with self.subTest(available=available),self.assertRaises(DispatchRejected) as error:
                select_seat(self.registry,'a','v1',self.identity,[EngineeringRole('role-a','model-a','high',available,verified)])
            self.assertEqual(error.exception.code,'ROLE_UNAVAILABLE')

if __name__=='__main__':unittest.main()
