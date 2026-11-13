import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).parent))
from fixture_support import chrome_binary,fixture_roots,output_directory,wait_devtools
class PortableFixtures(unittest.TestCase):
 def test_explicit_chrome_and_missing_binary_fail(self):
  with patch.dict(os.environ,{'CHROME_BIN':sys.executable}):self.assertEqual(chrome_binary(),str(Path(sys.executable).resolve()))
  with patch.dict(os.environ,{'CHROME_BIN':'missing-mcp-chrome'}),patch('fixture_support.shutil.which',return_value=None):
   with self.assertRaisesRegex(RuntimeError,'Chrome is required'):chrome_binary()
 def test_phase_baseline_root_and_candidate_cannot_select_sibling(self):
  with patch.dict(os.environ,{},clear=True):
   with self.assertRaisesRegex(ValueError,'explicit MCP_BACKEND_ROOT'):fixture_roots(__file__,baseline=True)
  with patch.dict(os.environ,{'MCP_PHASE':'baseline'},clear=True):
   with self.assertRaisesRegex(ValueError,'requires MCP_PHASE'):fixture_roots(__file__)
  with patch.dict(os.environ,{'MCP_PHASE':'candidate','MCP_BACKEND_ROOT':'/not-candidate'},clear=True):
   with self.assertRaisesRegex(ValueError,'repository backend'):fixture_roots(__file__)
  with patch.dict(os.environ,{},clear=True):self.assertEqual(fixture_roots(__file__)[3],'candidate')
 def test_output_must_be_new_absolute_directory(self):
  with tempfile.TemporaryDirectory() as tmp:
   with patch.dict(os.environ,{'MCP_OUT':str(Path(tmp)/'new')}):
    self.assertTrue(output_directory().is_dir())
    with self.assertRaises(FileExistsError):output_directory()
   with patch.dict(os.environ,{'MCP_OUT':'relative'}):
    with self.assertRaisesRegex(ValueError,'absolute'):output_directory()

 def test_devtools_existing_valid_port_and_exited_chrome(self):
  from types import SimpleNamespace
  with tempfile.TemporaryDirectory() as tmp:
   path=Path(tmp)/'port';path.write_text('12345\n/devtools/browser/test\n')
   self.assertEqual(wait_devtools(SimpleNamespace(poll=lambda:None),path),'12345')
   path.unlink()
   with self.assertRaisesRegex(RuntimeError,'Chrome exited'):wait_devtools(SimpleNamespace(poll=lambda:1),path)

 def test_candidate_source_and_export_layouts_require_real_core(self):
  for canonical in (True, False):
   with self.subTest(canonical=canonical), tempfile.TemporaryDirectory() as tmp:
    repo=Path(tmp).resolve(); ui=repo/'frontend'; backend=repo if canonical else repo/'backend'
    for path in (ui/'index.html',ui/'server/app.py',backend/'core/assisthub_core/server.py'):
     path.parent.mkdir(parents=True,exist_ok=True);path.touch()
    script=ui/'tests/features/mcp_lifecycle/probe.py'
    with patch.dict(os.environ,{},clear=True):
     self.assertEqual(fixture_roots(script)[2],backend)
    with patch.dict(os.environ,{'MCP_BACKEND_ROOT':str(backend)},clear=True):
     self.assertEqual(fixture_roots(script)[2],backend)
    (backend/'core/assisthub_core/server.py').unlink()
    with patch.dict(os.environ,{'MCP_BACKEND_ROOT':str(backend)},clear=True):
     with self.assertRaises(ValueError):fixture_roots(script)


class ChromeStartupDiagnostics(unittest.TestCase):
 def setUp(self):
  import io
  from types import SimpleNamespace
  self.tmp = tempfile.TemporaryDirectory()
  self.addCleanup(self.tmp.cleanup)
  self.root = Path(self.tmp.name)
  self.port = self.root/'chrome'/'DevToolsActivePort'
  self.port.parent.mkdir()
  self.process = SimpleNamespace(pid=123, args=['chrome', '--user-data-dir='+str(self.port.parent)], poll=lambda:None)
  self.console = io.StringIO()

 def wait(self, timeout=10):
  import contextlib
  with patch.dict(os.environ, {'MCP_OUT':str(self.root), 'MCP_CHROME_PHASE_PROBE':'0'}), contextlib.redirect_stderr(self.console):
   return wait_devtools(self.process, self.port, timeout)

 def diagnostic(self):
  import json
  lines = self.console.getvalue().splitlines()
  self.assertEqual(len(lines), 1)
  return json.loads(lines[0].removeprefix('MCP_CHROME_DIAGNOSTIC '))

 def clock(self, on_sleep=lambda:None):
  from contextlib import ExitStack
  now = [0.]
  def sleep(seconds):
   now[0] += seconds
   on_sleep()
  stack = ExitStack()
  stack.enter_context(patch('time.monotonic', side_effect=lambda:now[0]))
  stack.enter_context(patch('time.sleep', side_effect=sleep))
  return stack, now

 def test_default_timeout_stays_ten_seconds_live_pid_and_safe_stderr(self):
  (self.root/'chrome.log').write_bytes(b'SECRET_TOKEN=https://private.example/a\n'*1000 + b'FATAL: SECRET\n')
  clock, now = self.clock()
  with clock, self.assertRaisesRegex(RuntimeError, 'startup timed out'):
   self.wait()
  data = self.diagnostic()
  self.assertEqual(now[0], 10)
  self.assertEqual((data['code'], data['pid'], data['returncode'], data['phase'], data['timeout_ms']),
                   ('CHROME_STARTUP_TIMEOUT', 123, None, 'wait_devtools', 10000))
  self.assertEqual(data['stderr']['sampled_bytes'],8192)
  self.assertEqual(data['stderr']['markers'],['crash'])
  self.assertNotIn('SECRET',self.console.getvalue())
  self.assertNotIn('private.example',self.console.getvalue())

 def test_empty_file_becomes_ready_within_original_bound(self):
  self.port.touch()
  clock, now = self.clock(lambda:self.port.write_text('12345\n/devtools/browser/PRIVATE\n'))
  with clock:self.assertEqual(self.wait(),'12345')
  self.assertEqual(now[0],.05)
  self.assertEqual(self.console.getvalue(),'')

 def test_empty_file_timeout_and_invalid_port_are_distinct(self):
  self.port.touch()
  clock, _ = self.clock()
  with clock, self.assertRaisesRegex(RuntimeError,'startup timed out'):self.wait()
  self.assertEqual(self.diagnostic()['port_state'],'empty')
  for value in ('bad','0','65536','9'*100):
   with self.subTest(value=value):
    self.console.seek(0);self.console.truncate()
    self.port.write_text(value+'\nPRIVATE')
    with self.assertRaisesRegex(RuntimeError,'invalid DevTools port'):self.wait()
    self.assertEqual(self.diagnostic()['code'],'CHROME_PORT_INVALID')

 def test_exit_at_deadline_and_exited_process_with_port_never_pass(self):
  clock, now = self.clock()
  self.process.poll=lambda:7 if now[0]>=10 else None
  with clock,self.assertRaisesRegex(RuntimeError,'Chrome exited'):self.wait()
  data=self.diagnostic()
  self.assertEqual((data['code'],data['returncode']),('CHROME_EXITED',7))
  self.port.write_text('12345\n')
  with self.assertRaisesRegex(RuntimeError,'Chrome exited'):self.wait()

 def test_unowned_or_symlink_log_is_not_read(self):
  private=self.root/'private';private.write_text('FATAL: SECRET')
  (self.root/'chrome.log').symlink_to(private)
  self.process.poll=lambda:1
  with self.assertRaises(RuntimeError):self.wait()
  self.assertEqual(self.diagnostic()['stderr']['state'],'unavailable')
  (self.root/'chrome.log').unlink();(self.root/'chrome.log').write_text('FATAL: SECRET')
  self.process.args=['chrome','--user-data-dir=/unowned']
  self.console.seek(0);self.console.truncate()
  with self.assertRaises(RuntimeError):self.wait()
  self.assertEqual(self.diagnostic()['stderr']['state'],'unavailable')

 def test_isolated_child_stderr_exit_and_live_timeout_without_browser(self):
  import subprocess
  for code,timeout,expected in [("import sys;sys.stderr.write('FATAL: SECRET_URL\\n');sys.exit(7)",2,'CHROME_EXITED'),
                                 ('import time;time.sleep(30)',.15,'CHROME_STARTUP_TIMEOUT')]:
   with self.subTest(expected=expected):
    self.console.seek(0);self.console.truncate()
    with (self.root/'chrome.log').open('wb') as log:
     child=subprocess.Popen([sys.executable,'-B','-c',code,'--user-data-dir='+str(self.port.parent)],stdout=log,stderr=subprocess.STDOUT)
     self.process=child
     try:
      with self.assertRaises(RuntimeError):self.wait(timeout)
      data=self.diagnostic()
      self.assertEqual(data['code'],expected)
      self.assertEqual(data['pid'],child.pid)
      self.assertEqual(data['returncode'],7 if expected=='CHROME_EXITED' else None)
      self.assertNotIn('SECRET_URL',self.console.getvalue())
      if expected=='CHROME_EXITED':self.assertEqual(data['stderr']['markers'],['crash'])
     finally:
      if child.poll() is None:child.terminate()
      child.wait(timeout=2)


class ChromePhaseProbe(unittest.TestCase):
 def setUp(self):
  import importlib.util
  from types import SimpleNamespace
  from chrome_startup_probe import StartupProbe
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.root=Path(self.tmp.name);self.proc=self.root/'proc'
  self.port=self.root/'profile'/'DevToolsActivePort';self.port.parent.mkdir()
  self.process=SimpleNamespace(pid=123)
  self.probe=StartupProbe(self.process,self.port,proc=self.proc)
  script=Path(__file__).resolve().parents[4]/'tools/check_mcp_lifecycle.py'
  spec=importlib.util.spec_from_file_location('phase_runner',script)
  self.runner=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.runner)

 def fake(self,pid,*,role='browser',start=10,children=b'',wait=b'futex_wait_PRIVATE'):
  path=self.proc/str(pid);path.mkdir(parents=True,exist_ok=True)
  fields=[b'0']*22
  for i,v in {0:b'S',11:b'7',12:b'3',17:b'4',19:str(start).encode(),21:b'100'}.items():fields[i]=v
  (path/'stat').write_bytes(str(pid).encode()+b' (PRIVATE with ) spaces) '+b' '.join(fields))
  (path/'cmdline').write_bytes(b'chrome\0SECRET_TOKEN\0--headless=new\0--remote-debugging-port=0\0'+(b'--type='+role.encode() if role!='browser' else b''))
  (path/'exe').symlink_to('/PRIVATE/chrome') if not (path/'exe').is_symlink() else None
  (path/'wchan').write_bytes(wait)
  task=path/'task'/str(pid);task.mkdir(parents=True,exist_ok=True);(task/'children').write_bytes(children)

 def finish(self,outcome='timeout'):
  import contextlib,io,json
  console=io.StringIO()
  with contextlib.redirect_stderr(console):self.probe.finish(10,outcome)
  text=console.getvalue();path=self.root/'stage.log';path.write_text(text)
  self.assertNotIn('PRIVATE',text);self.assertNotIn('SECRET_TOKEN',text)
  result=self.runner.chrome_phases(path)
  self.assertIsNotNone(result)
  return json.loads(result)

 def test_owned_phase_progression_and_fixed_flags_no_content(self):
  self.fake(123,children=b'124');self.fake(124,role='zygote')
  self.probe.observe(0)
  (self.port.parent/'Local State').write_text('PRIVATE')
  self.probe.observe(1)
  self.probe.observe(5)
  data=self.finish()
  self.assertEqual(len(data['samples']),4)
  first=data['samples'][0]
  self.assertEqual(first['main']['role'],'browser')
  self.assertEqual(first['main']['cpu_ticks'],10)
  self.assertEqual(first['main']['flags'],17)
  self.assertEqual(first['children'][0]['role'],'zygote')
  self.assertEqual(data['samples'][1]['profile_bits'],1)
  self.assertEqual(first['main']['wait'],'futex')

 def test_missing_proc_is_unavailable_and_pid_reuse_is_fenced(self):
  self.probe.observe(0)
  self.fake(123);self.probe.observe(1)
  self.fake(123,start=20);self.probe.observe(5)
  data=self.finish()
  self.assertEqual(data['samples'][0]['observation'],'unavailable')
  self.assertEqual(data['samples'][2]['observation'],'identity_changed')
  self.assertIsNone(data['samples'][2]['main'])

 def test_children_and_sample_frequency_are_bounded(self):
  self.fake(123,children=b' '.join(str(x).encode() for x in range(124,140)))
  for pid in range(124,140):self.fake(pid,role='utility')
  for i in range(1001):self.probe.observe(i/100)
  data=self.finish()
  self.assertEqual(len(data['samples']),4)
  self.assertTrue(data['samples'][0]['children_truncated'])
  self.assertEqual(len(data['samples'][0]['children']),8)

 def test_forwarder_rejects_unknown_content_and_unbounded_shapes(self):
  import copy,json
  self.fake(123);data=self.finish()
  path=self.root/'invalid.log'
  for change in ('role','children','samples','extra'):
   d=copy.deepcopy(data)
   if change=='role':d['samples'][0]['main']['role']='PRIVATE'
   if change=='children':d['samples'][0]['children']=[{}]*9
   if change=='samples':d['samples']*=5
   if change=='extra':d['extra']='SECRET_TOKEN'
   path.write_text('MCP_CHROME_PHASES '+json.dumps(d))
   self.assertIsNone(self.runner.chrome_phases(path))

 def test_opt_in_probe_does_not_extend_wait_or_turn_timeout_into_pass(self):
  import contextlib,io,json
  from types import SimpleNamespace
  now=[0.]
  process=SimpleNamespace(pid=123,poll=lambda:None,args=['--user-data-dir='+str(self.port.parent)])
  console=io.StringIO()
  def sleep(t):now[0]+=t
  with patch('chrome_startup_probe._process',side_effect=FileNotFoundError),patch.dict(os.environ,{'MCP_CHROME_PHASE_PROBE':'1'}),patch('time.monotonic',side_effect=lambda:now[0]),patch('time.sleep',side_effect=sleep),contextlib.redirect_stderr(console):
   with self.assertRaisesRegex(RuntimeError,'startup timed out'):wait_devtools(process,self.port)
  self.assertEqual(now[0],10)
  lines=console.getvalue().splitlines()
  self.assertEqual(len(lines),2)
  phases=json.loads(lines[0].removeprefix('MCP_CHROME_PHASES '))
  self.assertEqual(phases['outcome'],'timeout')
  self.assertEqual(len(phases['samples']),4)

 def test_actual_stage_forwarding_includes_success_comparison_and_keeps_failure(self):
  import contextlib,io,json
  self.fake(123);data=self.finish('ready')
  for exit_code in (0,7):
   with self.subTest(exit_code=exit_code):
    console=io.StringIO()
    script='print('+repr('MCP_CHROME_PHASES '+json.dumps(data))+'); raise SystemExit('+str(exit_code)+')'
    with contextlib.redirect_stdout(console):
     code=self.runner.run_stage('phase'+str(exit_code),[sys.executable,'-B','-c',script],5,
                              root=self.root,env=dict(os.environ),output=self.root)
    self.assertEqual(code,exit_code)
    self.assertIn('Chrome phases: ',console.getvalue())
    self.assertIn('PASS MCP' if exit_code==0 else 'FAIL MCP',console.getvalue())
    self.assertNotIn('PRIVATE',console.getvalue())
