import unittest
from server.features.enterprise_access.feature import _project
from server.shared.transport import ApiError
class Projection(unittest.TestCase):
 def test_boolean_proof_is_projected_without_configuration_grant(self):
  base=dict(version='enterprise-context/1',session_id='s',customer_id='c',principal_id='A',capabilities=dict(finance='available',meetings='unconfigured',browser='unconfigured'))
  self.assertNotIn('permissions',_project(base,dict(principal='A')))
  self.assertEqual(_project(dict(base,permissions={'finance':{'revise':False}}),dict(principal='A'))['permissions'],{'finance':{'revise':False}})
  for bad in [{'revise':'true'},{'revise':1},{1:True},[]]:
   with self.assertRaises(ApiError):_project(dict(base,permissions={'finance':bad}),dict(principal='A'))
