import socket
import unittest
from unittest.mock import patch
from assisthub_core.core_protocol import EnterpriseWatchClient,CoreUnavailable

class WatchDeadlineTests(unittest.TestCase):
 def client(self,fragments):
  clock=[0.0]
  class Transport:
   closed=False
   def settimeout(self,value):self.timeout=value
   def recv(self,_):
    delay,data=fragments.pop(0);clock[0]+=delay;return data
   def shutdown(self,*_):pass
   def close(self):self.closed=True
  client=object.__new__(EnterpriseWatchClient)
  client._closed=False;client._socket=Transport();client._buffer=b'';client._frame_timeout=.5
  return client,clock
 def test_continuous_fragments_exceed_absolute_deadline(self):
  client,clock=self.client([(.1,b'{')]*10)
  with patch('assisthub_core.core_protocol.time.monotonic',side_effect=lambda:clock[0]):
   with self.assertRaisesRegex(CoreUnavailable,'timeout'):client.next_frame()
  self.assertLessEqual(clock[0],.6)
  self.assertLessEqual(client._socket.timeout,.2)
 def test_final_newline_after_deadline_never_delivered(self):
  client,clock=self.client([(.1,b'{'),(.41,b'}\n')])
  with patch('assisthub_core.core_protocol.time.monotonic',side_effect=lambda:clock[0]):
   with self.assertRaisesRegex(CoreUnavailable,'timeout'):client.next_frame()
if __name__=='__main__':unittest.main()
