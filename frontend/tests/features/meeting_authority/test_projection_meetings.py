import unittest
from server.features.enterprise_access.feature import _project
from server.shared.transport import ApiError
class MeetingsProjection(unittest.TestCase):
 def test_domains_independent_boolean_proofs(self):
  base=dict(version='enterprise-context/1',session_id='s',customer_id='c',principal_id='p',capabilities=dict(finance='available',meetings='available',browser='unconfigured'))
  auth={'principal':'p'}
  self.assertNotIn('permissions',_project(base,auth))
  finance={'answer':False,'custom_legacy_operation':True}
  self.assertEqual(_project(dict(base,permissions={'finance':finance}),auth)['permissions'],{'finance':finance})
  proof={'receipt':True,'get_minutes':False,'asr_archive_commit':False}
  self.assertEqual(_project(dict(base,permissions={'meetings':proof,'finance':finance}),auth)['permissions'],{'meetings':proof,'finance':finance})
  self.assertEqual(_project(dict(base,permissions={'meetings':proof}),auth)['permissions'],{'meetings':proof})
  for invalid in [{'receipt':1},{'receipt':'true'},{'unknown':True},[],{'receipt':None}]:
   with self.assertRaises(ApiError):_project(dict(base,permissions={'meetings':invalid}),auth)
