"""Coarse permission stays independent of availability, view and document grants."""
import unittest
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot
from deploy.mimi_cli.enterprise_binding import TrustedProjection
from core.tests import test_enterprise_host as fixture_base

class FinanceOperationTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixture_base.EnterpriseSocketTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(self.fixture.tearDown)
        self.calls=[]
        self.service=self.fixture.bind(finance_key=lambda c,d:c+':'+d,
            material_listing=lambda c:self.calls.append(c) or [])

    def remove(self,*operations):
        f=self.fixture
        grants=tuple(g for g in f.value.authority.grants if not
                     (g.object_kind=='enterprise_finance' and g.object_id in operations))
        f.value=TrustedProjection(f.binding,'owner',AuthoritySnapshot('alice',True,grants))

    def test_configured_is_not_a_grant_and_view_cannot_grant(self):
        f=self.fixture
        self.remove('list_materials','revise','export')
        context=f.client.enterprise_access('trusted')
        self.assertEqual(context['operations']['list_materials'],'available')
        self.assertFalse(context['permissions']['finance']['list_materials'])
        self.assertTrue(context['permissions']['finance']['get_revision'])
        f.error('SERVICE_REJECTED',lambda:f.call('finance','list_materials'))
        f.error('SERVICE_REJECTED',lambda:f.call('finance','list_materials',{'view':'finance','role':'owner'}))
        self.assertEqual(self.calls,[])
        self.assertFalse(f.client.enterprise_access('trusted')['permissions']['finance']['list_materials'])

    def test_result_after_operation_revoke_is_withheld(self):
        f=self.fixture
        def listing(customer):
            self.calls.append(customer)
            self.remove('list_materials')
            return []
        self.service.material_listing=listing
        f.error('SERVICE_REJECTED',lambda:f.call('finance','list_materials'))
        self.assertEqual(self.calls,['customer-a'])
        f.error('SERVICE_REJECTED',lambda:f.call('finance','list_materials'))
        self.assertEqual(self.calls,['customer-a'])

if __name__=='__main__':unittest.main()
