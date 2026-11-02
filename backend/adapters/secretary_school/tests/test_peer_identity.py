import os
import socket
import unittest
from adapters.secretary_school import broker


class PeerIdentityTests(unittest.TestCase):
    def test_real_socketpair_peer_uid(self):
        self.assertTrue(hasattr(broker,'peer_uid'),'portable peer uid missing')
        first,second=socket.socketpair()
        try:self.assertEqual(broker.peer_uid(first),os.geteuid())
        finally:first.close();second.close()
