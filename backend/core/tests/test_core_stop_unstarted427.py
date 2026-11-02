"""Actual CoreServer lifecycle; only the composition failure is synthetic."""
import json, os, sqlite3, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from assisthub_core.server import CoreServer

def child(mode,root):
 root=Path(root);server=CoreServer(root/'db',root/'blobs',root/'w',host_socket_path=None if mode=='nohost' else root/'h')
 original=None
 try:
  try:
   if mode in ('unstarted','nohost'):
    # Stand-in for create_application failing while opening an absent static resource.
    (root/'missing-static.json').read_text()
   elif mode=='partial':
    import threading
    actual=threading.Thread.start
    def start(t):
     if getattr(t,'_target',None)==server._sock_server.serve_forever:
      from assisthub_core.core_protocol import CoreClient
      assert CoreClient(root/'h').call('ping',{})['schema_version']>0
      raise RuntimeError('synthetic_public_thread_start_failure')
     return actual(t)
    with patch.object(threading.Thread,'start',start):server.start()
   elif mode=='started':
    server.start()
    from assisthub_core.core_protocol import CoreClient
    assert CoreClient(root/'w').call('ping',{})['schema_version']>0
    assert CoreClient(root/'h').call('ping',{})['schema_version']>0
  finally:server.stop()
 except (FileNotFoundError,RuntimeError) as e:original=(type(e).__name__,str(e))
 try:
  assert server.services.material_authority.closed
  assert server._sock_server.socket.fileno()==-1
  assert server._host_sock_server is None or server._host_sock_server.socket.fileno()==-1
  assert not (root/'w').exists() and not (root/'h').exists()
  assert server.store._lock_fd==-1
  pinned=server.store._database_fd
  try:os.fstat(pinned);pinned_closed=False
  except OSError:pinned_closed=True
  try:server.store.conn.execute('SELECT 1')
  except sqlite3.ProgrammingError:pass
  else:raise AssertionError('store_connection_not_closed')
  from assisthub_core.store import Store
  successor=Store(root/'db',root/'blobs');successor.close()
  print(json.dumps(dict(pid=os.getpid(),mode=mode,original=original,server_stopped=True,pinned_db_fd_closed=pinned_closed)),flush=True)
 finally:pass

class CoreStop(unittest.TestCase):
 def exercise(self,mode):
  with tempfile.TemporaryDirectory(prefix='stop427-') as d:
   proc=subprocess.Popen([sys.executable,'-B',__file__,'child',mode,d],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
   try:stdout,stderr=proc.communicate(timeout=6)
   except subprocess.TimeoutExpired:
    proc.kill();stdout,stderr=proc.communicate()
    self.fail('owned child %s did not exit during stop: %s' % (proc.pid,stderr))
   self.assertEqual(proc.returncode,0,stdout+stderr)
   record=json.loads(stdout.strip().splitlines()[-1]);self.assertEqual(record['pid'],proc.pid)
   self.assertTrue(record['server_stopped']);self.assertEqual(record['mode'],mode)
   if mode in ('unstarted','nohost'):self.assertEqual(record['original'][0],'FileNotFoundError');self.assertIn('missing-static.json',record['original'][1])
   if mode=='partial':self.assertEqual(record['original'],['RuntimeError','synthetic_public_thread_start_failure'])
   if mode=='started':self.assertIsNone(record['original'])
 def test_stop_after_composition_failure(self):self.exercise('unstarted')
 def test_stop_when_host_started_public_thread_failed(self):self.exercise('partial')
 def test_normal_started_stop(self):self.exercise('started')
 def test_unstarted_without_host_listener(self):self.exercise('nohost')
if __name__=='__main__':
 if len(sys.argv)>1 and sys.argv[1]=='child':child(sys.argv[2],sys.argv[3])
 else:unittest.main(verbosity=2)
