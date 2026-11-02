"""Actual shared injection calls U07 current permission before U06 reads/cache."""
from test_candidate import CandidateCase
from isolated_host import AUTH,SCOPE


class SourcePermission(CandidateCase):
    def test_revocation_stops_actual_feed_consumer_and_discards_prior_cache(self):
        from adapters.ai_daily.ui26_feed import project_item
        class ExternalArtifactBoundary:
            # Fixture boundary only. U06 projection/cache and U07 gating are real.
            reads=0
            def read(self):
                self.reads+=1
                return dict(items=[project_item('bilibili','BVsynthetic',title='Protocol artifact',url='https://www.bilibili.com/video/BVsynthetic')],fetched_at=None,as_of=None)
        boundary=ExternalArtifactBoundary()
        self.app.services['mimi_feed_source'].providers[SCOPE]['bilibili']=boundary
        initial=self.ok('/api/features/mimi_feed_source/items')
        self.assertEqual(boundary.reads,0)
        self.assertFalse(any(i['provider']=='bilibili' for i in initial['items']))
        row=next(s for s in self.ok('/api/features/connections/sources')['sources'] if s['source']=='bilibili')
        self.ok('/api/features/connections/action',dict(source='bilibili',operation='connect',request_key='connect-bili',expected_version=row['version']))
        allowed=self.ok('/api/features/mimi_feed_source/items')
        self.assertTrue(any(i['provider']=='bilibili' for i in allowed['items']))
        self.assertGreater(boundary.reads,0)
        row=next(s for s in self.ok('/api/features/connections/sources')['sources'] if s['source']=='bilibili')
        self.ok('/api/features/connections/action',dict(source='bilibili',operation='disconnect',request_key='disconnect-bili',expected_version=row['version']))
        count=boundary.reads
        denied=self.ok('/api/features/mimi_feed_source/items')
        self.assertEqual(boundary.reads,count)
        self.assertFalse(any(i['provider']=='bilibili' for i in denied['items']))
