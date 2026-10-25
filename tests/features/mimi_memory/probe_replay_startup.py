"""Keep original replay assertions/deadline; expose child output on readiness failure."""
from pathlib import Path
import sys
import unittest
ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT/'.local/backend'),str(ROOT/'.local/backend/core'),str(ROOT/'.local/backend/core/tests')]
from test_memory_transport import MemoryReplayProcessTests
from core.tests.test_memory_startup import StartupCase
original = StartupCase.ready

def diagnostic_ready(self, process, **kwargs):
    try:
        return original(self, process, **kwargs)
    except AssertionError:
        self.close_process(process)
        stdout,stderr = process.communicate()
        print('READINESS_CHILD_STDOUT:',stdout.decode(errors='replace'),flush=True)
        print('READINESS_CHILD_STDERR:',stderr.decode(errors='replace'),flush=True)
        raise

StartupCase.ready = diagnostic_ready
suite = unittest.TestSuite([MemoryReplayProcessTests('test_replay_after_process_restart_later_correction_and_withdrawal')])
sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
