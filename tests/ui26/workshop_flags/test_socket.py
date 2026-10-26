"""Native ControlClient/ControlService extension on private AF_UNIX socket."""
import sys
import time
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'core/tests'))
import test_ui26_workshop_flags as fixture
from engineering.parallel_control.service import ControlClient
from engineering.parallel_control.ui26_workshop_flags import WorkshopFlagsControlService, WorkshopFlagsClient


class SocketTests(fixture.IsolatedFlagsCase):
    def test_actual_socket_client_mutations_and_auth(self):
        service = WorkshopFlagsControlService(self.store, self.store.root / 'flags.sock', self.authority, redo=self.redo).start()
        self.addCleanup(service.close)
        native = ControlClient(service.socket_path, self.authority.bind_channel('c0'))
        flags = WorkshopFlagsClient(native, 'c0')
        identity = {'authenticated':True, 'principal':'c0'}
        incident = flags.call('read_ui_incidents', {}, identity)['incidents'][0]
        self.assertEqual(incident['incident_id'], 'incident-1')
        result = flags.call('record_ui_decision', {'request_key':'socket', 'incident_id':'incident-1', 'expected_version':0,'action':'ok'}, identity)
        self.assertEqual(result['current']['decision_ref'], flags.call('read_ui_decisions', {'incident_id':'incident-1'}, identity)['current']['decision_ref'])
        self.assertError('DENIED', lambda: flags.call('read_ui_incidents', {}, {'authenticated':True,'principal':'spoof'}))
        # Reentrant native reads must complete while redo is handled, instead of
        # deadlocking the service's single request thread or the Store lock.
        class ReentrantRedo:
            def submit(inner, payload, ctx):
                native.snapshot('r')
                return {'status':'accepted','new_attempt_id':'explicit-socket-fixture'}
            def lookup(inner, key, ctx):
                return {'status':'unknown'}
        service.flags.redo = ReentrantRedo()
        result = flags.call('record_ui_decision', {'request_key':'reentrant', 'incident_id':'incident-2', 'expected_version':0,'action':'redo'}, identity)
        ref = result['decision']['decision_ref']
        deadline = time.monotonic() + 5
        while result['effects'][ref]['status'] != 'accepted' and time.monotonic() < deadline:
            time.sleep(.01)
            result = flags.call('read_ui_decisions', {'incident_id':'incident-2'}, identity)
        self.assertEqual(result['effects'][ref]['status'], 'accepted')

if __name__ == '__main__':
    unittest.main()
