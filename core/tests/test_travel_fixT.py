from datetime import timedelta
from .test_travel_watch import Watch
from .test_travel_contracts import offer
from assisthub_core.travel.contracts import TravelError

class WatchFences(Watch):
    def test_invalidated_watch_cannot_run_or_return(self):
        for operation in ('cancel','pause','update','expire'):
            with self.subTest(operation=operation):
                w=self.create_watch()
                c=self.service.call('due_watches',{'max_jobs':1})[0]
                lease=self.service.call('lease_job',c)
                if operation=='expire': self.now+=timedelta(days=30)
                else:
                    args=dict(operation=operation,watch_id=w['watch_id'],expected_version=w['version'],request_key=operation)
                    if operation=='update':args['condition']={'currency':'CNY','below_minor':120000}
                    self.service.call('manage_watch',args)
                with self.assertRaises(TravelError):self.service.call('acquire_resource',dict(lease,resource='browser'))
                with self.assertRaises(TravelError):self.service.call('record_provider_result',dict(lease,provider_id='synthetic_ota_a',status='success',offers=[offer()]))
                self.assertIsNone(self.service.call('lease_job',c))
                self.assertNotIn(c['comparison_id'],[x['comparison_id'] for x in self.service.call('pending_comparisons',{'max_jobs':10})])
            self.tearDown();self.setUp()
