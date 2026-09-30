from core.tests.travel_fixture import travel_write
from datetime import timedelta
import unittest
from . import test_travel_state as state_tests
from .test_travel_contracts import offer,query,NOW
from assisthub_core.travel.contracts import TravelError

class Watch(unittest.TestCase):
    setUp=state_tests.State.setUp
    tearDown=state_tests.State.tearDown
    start=state_tests.State.start
    def create_watch(self):
        c=self.start();return travel_write(self.service.call, 'manage_watch', dict(operation='create',comparison_id=c['comparison_id'],condition={'currency':'CNY','below_minor':130000},schedule={'interval_hours':6,'quiet_hours':[]},expires_at='2026-10-15T00:00:00+08:00',request_key='watch-1'), owner='owner')
    def test_W01_S01_persist_idempotent_and_restart(self):
        w=self.create_watch(); self.assertEqual(w['watch_id'],self.create_watch()['watch_id'])
        due=self.service.call('due_watches',{'max_jobs':1});self.assertEqual(len(due),1)
        self.assertEqual(self.service.call('due_watches',{'max_jobs':1}),[])
        self.assertEqual(len(travel_write(self.service.call, 'manage_watch', {'operation':'list'}, owner='owner')['watches']),1)
    def test_W02_W03_stale_baggage(self):
        w=self.create_watch();o=offer();o['observed_at']='2026-09-26T00:00:00+08:00'
        self.assertFalse(self.service.call('watch_candidate',dict(w,offer=o))['notify'])
        o=offer();o['baggage']={};self.assertFalse(self.service.call('watch_candidate',dict(w,offer=o))['notify'])
    def test_W04_unknown_no_resend(self):
        w=self.create_watch();candidate=self.service.call('watch_candidate',dict(w,offer=offer()));self.assertTrue(candidate['notify'])
        claim=self.service.call('claim_delivery',candidate);self.assertTrue(claim['claimed'])
        self.service.call('record_delivery',dict(delivery_id=claim['delivery_id'],status='unknown'))
        self.assertFalse(self.service.call('claim_delivery',candidate)['claimed'])
        self.assertFalse(self.service.call('watch_candidate',dict(w,offer=offer()))['notify'])
    def test_W05_cancel_rechecks_before_send(self):
        w=self.create_watch(); candidate=self.service.call('watch_candidate',dict(w,offer=offer()))
        travel_write(self.service.call, 'manage_watch', dict(operation='cancel',watch_id=w['watch_id'],expected_version=w['version'],request_key='cancel'), owner='owner')
        with self.assertRaises(TravelError): self.service.call('claim_delivery',candidate)
    def test_W06_sent_baseline_debounce(self):
        w=self.create_watch();candidate=self.service.call('watch_candidate',dict(w,offer=offer()));claim=self.service.call('claim_delivery',candidate)
        self.service.call('record_delivery',dict(delivery_id=claim['delivery_id'],status='sent',message_id='fake-message'))
        self.assertFalse(self.service.call('watch_candidate',dict(w,offer=offer()))['notify'])
        o=offer();o['charges']['base_fare_minor']-=5000;o['version']=2
        self.assertTrue(self.service.call('watch_candidate',dict(w,offer=o))['notify'])
    def test_strict_branches_pause_resume_expiry(self):
        with self.assertRaises(TravelError): travel_write(self.service.call, 'manage_watch', dict(operation='create',request_key='bad'), owner='owner')
        w=self.create_watch()
        with self.assertRaises(TravelError): travel_write(self.service.call, 'manage_watch', dict(operation='update',watch_id=w['watch_id'],expected_version=1,request_key='bad2'), owner='owner')
        p=travel_write(self.service.call, 'manage_watch', dict(operation='pause',watch_id=w['watch_id'],expected_version=1,request_key='pause'), owner='owner')
        self.assertEqual(p['status'],'paused');self.assertEqual(self.service.call('due_watches',{'max_jobs':1}),[])
        r=travel_write(self.service.call, 'manage_watch', dict(operation='resume',watch_id=w['watch_id'],expected_version=p['version'],request_key='resume'), owner='owner')
        self.assertEqual(r['status'],'active');self.now+=timedelta(days=30)
        self.assertEqual(self.service.call('due_watches',{'max_jobs':1}),[])
