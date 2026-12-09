"""Test only the owned Core child/control lifecycle; explicit backend required."""
import concurrent.futures,importlib.util,json,os,socket,tempfile,threading,unittest
from pathlib import Path
import sys
ui=Path(__file__).resolve().parents[2];backend=os.environ.get('D03_BACKEND_ROOT')
if not backend:raise RuntimeError('D03_BACKEND_ROOT must specify the frozen backend')
sys.path[:0]=[str(ui),str(Path(backend).resolve()),str(Path(backend).resolve()/'core')]
spec=importlib.util.spec_from_file_location('process103',ui/'tests/integration/fixtures/d03_native_watch_process_fixture.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
from assisthub_core.core_protocol import EnterpriseWatchClient,CoreUnavailable

class ProcessLifecycle(unittest.TestCase):
 def with_child(self):
  temp=tempfile.TemporaryDirectory(prefix='p103-life-',dir='/tmp');self.addCleanup(temp.cleanup);root=Path(temp.name);log=(root/'child.log').open('w');self.addCleanup(log.close)
  control=module.launch_child(root,log);self.addCleanup(lambda:module.stop_child(control) if control.process.poll() is None else control.close());return root,control
 def test_concurrent_controls_replay_and_graceful_shutdown(self):
  root,control=self.with_child();info=control.call('info');self.assertNotEqual(info['pid'],os.getpid());self.assertEqual(info['pid'],control.process.pid)
  with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
   values=list(pool.map(lambda _:control.call('status'),range(20)))
  self.assertTrue(all(v=={'tasks':0} for v in values))
  with self.assertRaisesRegex(RuntimeError,'invalid_control_request'):control.call('unknown')
  last=control.seq;control.sock.sendall((json.dumps({'id':last,'op':'status','args':{}})+'\n').encode());data=control.sock.recv(4096);response=json.loads(data);self.assertFalse(response['ok']);self.assertEqual(response['id'],last)
  self.assertEqual(control.call('status'),{'tasks':0});self.assertEqual(module.stop_child(control),0)
 def test_control_eof_reaps_child_and_invalidates_actual_watch(self):
  root,control=self.with_child();info=control.call('info');watch=EnterpriseWatchClient(root/'host.sock',info['initial']['selector'],timeout=5)
  try:
   frame=watch.next_frame();self.assertEqual((frame['type'],frame['sequence'],frame['context']['generation']),('snapshot',0,1))
   control.close();event=watch.next_frame();self.assertEqual((event['type'],event['sequence']),('invalidate',1));self.assertIn(event['reason'],('source_eof','server_closing'))
   self.assertEqual(control.process.wait(timeout=8),0);self.assertFalse((root/'host.sock').exists());self.assertFalse((root/'public.sock').exists());print('ACTUAL_CONTROL_EOF_TERMINAL',event['reason'],'CORE_PID',info['pid'],'SOCKETS_REMOVED',flush=True)
  finally:watch.close()
 def test_oversized_control_request_ends_child(self):
  root,control=self.with_child();control.call('info');control.sock.sendall(b'x'*65537)
  self.assertEqual(control.process.wait(timeout=8),0);self.assertEqual(control.sock.recv(1),b'');control.close()
 def test_malformed_and_duplicate_control_fields_fail_without_effect(self):
  root,control=self.with_child();control.call('info')
  for wire in (b'{"id":2,"id":2,"op":"status","args":{}}\n', b'{"id":2,"op":"status","args":{},"scope":"forged"}\n', b'{"id":2,"op":"status","args":{"value":NaN}}\n'):
   control.sock.sendall(wire);data=b''
   while b'\n' not in data:data+=control.sock.recv(4096)
   self.assertFalse(json.loads(data)['ok'])
  self.assertEqual(control.call('status'),{'tasks':0});self.assertEqual(module.stop_child(control),0)
 def test_existing_evidence_path_rejected_before_core(self):
  import subprocess
  with tempfile.TemporaryDirectory(prefix='p103-output-',dir='/tmp') as temp:
   existing=Path(temp)/'existing';existing.mkdir();sentinel=existing/'sentinel';sentinel.write_bytes(b'unchanged')
   env=dict(os.environ,D03_UI_ROOT=str(ui),D03_NATIVE_WATCH_OUT=str(existing))
   run=subprocess.run([sys.executable,'-B',str(ui/'tests/integration/fixtures/d03_native_watch_process_fixture.py')],env=env,capture_output=True,text=True,timeout=10)
   self.assertEqual(run.returncode,1);self.assertIn('already exists',run.stderr);self.assertNotIn('ACTUAL_PIDS',run.stdout);self.assertEqual(sentinel.read_bytes(),b'unchanged');self.assertEqual([p.name for p in existing.iterdir()],['sentinel'])
 def test_control_timeout_and_response_length(self):
  parent,peer=socket.socketpair();client=module.Control(parent,None);client.sock.settimeout(.05)
  try:
   with self.assertRaises(TimeoutError):client.call('status')
  finally:client.close();peer.close()
  parent,peer=socket.socketpair();client=module.Control(parent,None)
  def serve():
   peer.recv(4096)
   try:peer.sendall(b'x'*65537)
   except OSError:pass
   peer.close()
  thread=threading.Thread(target=serve);thread.start()
  try:
   with self.assertRaisesRegex(ValueError,'too large'):client.call('status')
  finally:client.close();thread.join(timeout=3)
  self.assertFalse(thread.is_alive())
if __name__=='__main__':unittest.main()
