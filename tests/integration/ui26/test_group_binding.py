"""U02 Core session authority composes with shared U07/U01/U13/U26 grants."""
from test_candidate import CandidateCase


class GroupBinding(CandidateCase):
    def test_new_group_session_is_trusted_then_revoked_from_actual_core_mapping(self):
        group=self.ok('/api/features/groups/items',dict(name='Isolated group',members=['mimi'],request_key='group-create'))['item']
        sid=group['session_id'];rid=group['resource_id']
        self.assertIn(sid,self.ok('/api/context')['auth']['allowed_sessions'])
        self.assertEqual(self.ok('/api/features/gu_injection/sessions/'+sid+'/capabilities')['capabilities']['supports_ui'],True)
        self.assertEqual(self.ok('/api/features/gu_renderer/blocks?session_id='+sid)['records'],[])
        self.ok('/api/features/groups/items/'+rid,dict(expected_version=group['version'],request_key='group-delete'),method='DELETE')
        self.assertNotIn(sid,self.ok('/api/context')['auth']['allowed_sessions'])
        status,_=self.request('/api/features/target_role/sessions/'+sid+'/messages')
        self.assertEqual(status,403)
