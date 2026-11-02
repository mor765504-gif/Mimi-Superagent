"""Dedicated source capture: real child/Core; systemd reads explicitly substituted.

INVOCATION_ID here is an explicit fixture. Real Linux proof is C0-only via the
separate disposable-unit script. This is never evidence of deployed Bili.
"""
from datetime import datetime, timezone
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

BACKEND=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(BACKEND),str(BACKEND/'core')]
from assisthub_core.store import Store
from assisthub_core.ui26_routines import RoutineService
from deploy.hermes.ui26_routines import RoutineConsumer, SystemdTimers
from deploy.hermes.ui26_routines_hook import capture_source_timer, SourceTimerHook

AUTH={'authenticated':True,'principal':'source-owner'}


class SourceTimerTests(unittest.TestCase):
    def test_capture_replay_failure_result_restart_and_source_identity(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve(); artifacts=root/'native-source'; job='source-test'
            def command(args,**kwargs):
                return SimpleNamespace(stdout='Id=source-test.timer\nLoadState=loaded\nActiveState=active\nUnitFileState=enabled\nFragmentPath=fixture-unit\nTimersCalendar=hourly\n')
            timer=SystemdTimers({job:'source-test.timer'},run=command,user=True)
            binding={'provider':'systemd','job_id':job,'principals':['source-owner'],
                     'timezone':'UTC','history_complete':False}
            def open_store(migrate=False):
                store=Store(root/'core.db',root/'blobs')
                if migrate:
                    store.conn.executescript((BACKEND/'core/assisthub_core/ui26_schema_routines_guard.sql').read_text())
                service=RoutineService(store,{'systemd':timer},[binding])
                consumer=RoutineConsumer(service,[AUTH])
                hook=SourceTimerHook(consumer,artifacts,[job])
                timer.result_reader=hook.results
                return store,service,hook
            for run,code in [('1'*32,0),('2'*32,7)]:
                with patch.dict(os.environ,{'INVOCATION_ID':run}):
                    self.assertEqual(capture_source_timer(artifacts,job,[sys.executable,'-c',
                        f'print("source result {code}"); raise SystemExit({code})']),code)
                    with self.assertRaises(ValueError):
                        capture_source_timer(artifacts,job,[sys.executable,'-c','raise SystemExit(99)'])
            store,service,hook=open_store(True)
            try:
                hook.tick();hook.tick()
                value=service.call('get',{'provider':'systemd','job_id':job},AUTH)
                self.assertEqual(value['provider'],'systemd')
                self.assertIsNone(value['run_count'])
                self.assertEqual(value['observed_run_count'],2)
                self.assertEqual({r['status'] for r in value['runs']},{'succeeded','failed'})
            finally:store.close()
            store,service,hook=open_store()
            try:
                hook.tick()
                value=service.call('result',{'provider':'systemd','job_id':job,'run_id':'2'*32},AUTH)
                self.assertIn('source result 7',value['result']['text'])
                self.assertEqual(value['routine']['observed_run_count'],2)
            finally:store.close()

    def test_requires_native_invocation_and_preserves_uncertain_reservation(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve()
            with patch.dict(os.environ,{'INVOCATION_ID':''}):
                with self.assertRaises(ValueError):capture_source_timer(root,'source',['ignored'])
            with patch.dict(os.environ,{'INVOCATION_ID':'3'*32}):
                with self.assertRaises(FileNotFoundError):
                    capture_source_timer(root,'source',[str(root/'missing-executable')])
                with self.assertRaises(ValueError):
                    capture_source_timer(root,'source',[sys.executable,'-c','print("must not execute")'])
            self.assertTrue((root/'source'/('3'*32+'.pending')).exists())
            self.assertFalse((root/'source'/('3'*32+'.json')).exists())


if __name__=='__main__':unittest.main()
