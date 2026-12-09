import json
import unittest
from unittest.mock import Mock
from server.shared.profile_transport import RoutedHermesClient
from deploy.mimi_cli.ui26_profile_transport import NativeTransportError
from server.shared.transport import ApiError

class InvocationBinding(unittest.TestCase):
    def test_routed_binding_preserves_admission_and_private_context(self):
        identity = {'authenticated': True, 'principal': 'p', 'profile': 'q'}
        host = Mock()
        host.scope.return_value = ('p', 'q')
        host.ports = {('p', 'q'): object()}
        host.call.side_effect = lambda ident, op, *args: ({'route_id':'r','hermes_profile':'default','authorization_generation':1} if op == 'resolve' else {'claims': {}})
        admitted = Mock(return_value={'accepted': True})
        host.transport.with_invocation.return_value = admitted
        client = RoutedHermesClient(host, identity).with_invocation('private-ref', 'aud').for_session('s')
        self.assertEqual(client.open('POST', '/api/sessions/s/chat', {'message':'hello'}), {'accepted':True})
        host.transport.with_invocation.assert_called_once_with('private-ref','aud')
        self.assertEqual(json.loads(admitted.call_args.kwargs['body']), {'message':'hello'})
        admitted.side_effect = NativeTransportError(503, 'NATIVE_OUTCOME_UNKNOWN')
        with self.assertRaises(ApiError) as caught:
            client.open('POST', '/api/sessions/s/chat', {'message':'hello'})
        self.assertEqual((caught.exception.status, caught.exception.code), (503, 'NATIVE_OUTCOME_UNKNOWN'))

if __name__ == '__main__': unittest.main()
