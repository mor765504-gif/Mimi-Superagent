"""Pure, no-backend tests for the explicit browser consumer harness."""
import importlib.util, os, subprocess, tempfile, unittest
from pathlib import Path
PATH=Path(__file__).parent/'fixtures/d03_browser_host_fixture.py'
spec=importlib.util.spec_from_file_location('d03_browser_host_fixture',PATH)
fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
class BrowserHostFixtureTest(unittest.TestCase):
 def test_absolute_root_and_collision(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);self.assertEqual(fixture.existing_dir(str(root),'root'),root.resolve())
   with self.assertRaises(ValueError):fixture.existing_dir('relative','root')
   directory=root/'existing';directory.mkdir();sentinel=directory/'sentinel';sentinel.write_bytes(b'keep')
   with self.assertRaises(FileExistsError):fixture.new_output(str(directory))
   self.assertEqual(sentinel.read_bytes(),b'keep')
   file=root/'file';file.write_bytes(b'unchanged')
   with self.assertRaises(FileExistsError):fixture.new_output(str(file))
   self.assertEqual(file.read_bytes(),b'unchanged')
   link=root/'link';link.symlink_to(root/'missing')
   with self.assertRaises(FileExistsError):fixture.new_output(str(link))
   self.assertTrue(link.is_symlink())
   with self.assertRaises(ValueError):fixture.new_output('relative')
   output=fixture.new_output(str(root/'new'));self.assertEqual(output.stat().st_mode&0o777,0o700)
 def test_state_rejects_wrong_binding_shape_and_boolean_generation(self):
  s=dict(version='browser-ui/1',handle='h',generation=1,control='self',status='confirmed',viewport=dict(width=800,height=600))
  self.assertTrue(fixture.typed_state(s))
  for bad in [dict(s,generation=True),dict(s,extra=1),dict(s,viewport={'width':2049,'height':1}),dict(s,status='stale'),dict(s,handle='')]:self.assertFalse(fixture.typed_state(bad))
 def test_owned_tree_only_and_identity_validation(self):
  tree={10:1,11:10,12:11,13:1,14:13}; identities={10:(10,1,'driver-start'),11:(11,10,'helper-start'),12:(12,11,'browser-start'),13:(13,1,'external-start'),14:(14,13,'external-child')};reads=[]
  def command(pid):reads.append(pid);return '/Synthetic Chrome --user-data-dir=/owned/profile --flag' if pid in (12,14) else 'helper'
  def executable(pid):return '/Synthetic Chrome' if pid in (12,14) else '/helper'
  self.assertEqual(fixture.find_owned_browser(10,identities[10],'/owned/profile','/Synthetic Chrome',tree,identities.get,command,executable),(12,'browser-start'))
  self.assertNotIn(13,reads);self.assertNotIn(14,reads)
  stale=dict(identities);stale[11]=(11,99,'different');reads.clear()
  with self.assertRaises(RuntimeError):fixture.find_owned_browser(10,identities[10],'/owned/profile','/Synthetic Chrome',tree,stale.get,command,executable)
  self.assertNotIn(12,reads)
  with self.assertRaises(RuntimeError):fixture.find_owned_browser(10,(10,1,'recycled'),'/owned/profile','/Synthetic Chrome',tree,identities.get,command,executable)
 def test_owned_browser_ambiguity_and_reuse_fail_closed(self):
  tree={10:1,11:10,12:10,13:10,20:1};records={10:(10,1,'driver'),11:(11,10,'original'),12:(12,10,'second'),13:(13,10,'wrong-binary'),20:(20,1,'external')};reads=[]
  def command(pid):reads.append(pid);return '/Synthetic Chrome --user-data-dir=/owned/profile' if pid in (11,12,20) else 'unrelated'
  def executable(pid):return '/Synthetic Chrome' if pid in (11,12,20) else '/wrong'
  with self.assertRaises(RuntimeError):fixture.find_owned_browser(10,records[10],'/owned/profile','/Synthetic Chrome',tree,records.get,command,executable)
  self.assertNotIn(13,reads);self.assertNotIn(20,reads)
  def changed(pid):
   value=records.get(pid)
   if pid==11 and pid in reads:return (11,10,'recycled')
   return value
  reads.clear();self.assertEqual(fixture.find_owned_browser(10,records[10],'/owned/profile','/Synthetic Chrome',tree,changed,command,executable),(12,'second'))
  reads.clear()
  with self.assertRaises(RuntimeError):fixture.find_owned_browser(10,records[10],'/wrong/profile','/Synthetic Chrome',tree,records.get,command,executable)
  self.assertNotIn(20,reads)

 def test_owned_startup_transient_tree_and_metadata_resampling(self):
  tree={10:1,11:10,12:11,20:1};ident={10:(10,1,'driver'),11:(11,10,'helper'),12:(12,11,'browser'),20:(20,1,'unrelated')};rounds=[{10:1,20:1},tree,tree,tree];counts={'tree':0,'exe':0};reads=[]
  def next_tree():i=counts['tree'];counts['tree']+=1;return rounds[min(i,len(rounds)-1)]
  def executable(pid):
   if pid==12:
    counts['exe']+=1
    return None if counts['exe']==1 else '/Synthetic Chrome'
   return '/helper'
  def command(pid):reads.append(pid);return '/Synthetic Chrome --user-data-dir=/owned/profile'
  found,diagnostics=fixture.observe_owned_browser(10,ident[10],'/owned/profile','/Synthetic Chrome',next_tree,ident.get,command,executable,lambda:True,attempts=6,interval=0,sleep=lambda _:None)
  self.assertEqual(found,(12,'browser'));self.assertGreaterEqual(counts['tree'],4);self.assertNotIn(20,reads);self.assertTrue(any(x['counts']['exe_unavailable'] for x in diagnostics));self.assertTrue(any(x['counts']['descendants']==0 for x in diagnostics))
 def test_owned_startup_rejects_ambiguity_reuse_and_driver_change(self):
  tree={10:1,11:10,12:10,99:1};ids={10:(10,1,'driver'),11:(11,10,'one'),12:(12,10,'two'),99:(99,1,'unrelated')};reads=[];counter={'tree':0}
  def provider():counter['tree']+=1;return tree
  def command(pid):reads.append(pid);return '/Synthetic Chrome --user-data-dir=/owned/profile'
  with self.assertRaisesRegex(RuntimeError,'ambiguous'):
   fixture.observe_owned_browser(10,ids[10],'/owned/profile','/Synthetic Chrome',provider,ids.get,command,lambda _: '/Synthetic Chrome',lambda:True,attempts=4,interval=0,sleep=lambda _:None)
  self.assertEqual(counter['tree'],1);self.assertNotIn(99,reads)
  counter['tree']=0
  with self.assertRaisesRegex(RuntimeError,'driver'):
   fixture.observe_owned_browser(10,ids[10],'/owned/profile','/Synthetic Chrome',provider,lambda p:(10,1,'reused') if p==10 else ids.get(p),command,lambda _: '/Synthetic Chrome',lambda:True,attempts=4,interval=0,sleep=lambda _:None)
  self.assertEqual(counter['tree'],0)
  counter['tree']=0
  def reused(p):
   if p==11:return (11,10,'changed' if counter['tree']>1 else 'one')
   return ids.get(p)
  with self.assertRaisesRegex(RuntimeError,'reused'):
   fixture.observe_owned_browser(10,ids[10],'/owned/profile','/Synthetic Chrome',lambda:(counter.__setitem__('tree',counter['tree']+1) or {10:1,11:10,99:1}),reused,command,lambda _: '/Synthetic Chrome',lambda:True,attempts=4,interval=0,sleep=lambda _:None)
  self.assertEqual(counter['tree'],2)
 def test_owned_startup_no_wrong_exe_path_or_unrelated_argv(self):
  tree={10:1,11:10,12:10,99:1};ids={10:(10,1,'driver'),11:(11,10,'other'),12:(12,10,'browser'),99:(99,1,'unrelated')};reads=[]
  def command(pid):reads.append(pid);return '/Synthetic Chrome --user-data-dir=/other/profile'
  with self.assertRaisesRegex(RuntimeError,'not uniquely') as error:
   fixture.observe_owned_browser(10,ids[10],'/owned/profile','/Synthetic Chrome',lambda:tree,ids.get,command,lambda p:'/Synthetic Chrome' if p==12 else '/wrong',lambda:True,attempts=3,interval=0,sleep=lambda _:None)
  self.assertNotIn(11,reads);self.assertNotIn(99,reads);self.assertTrue(all(x['counts']['profile_mismatch']==1 for x in error.exception.diagnostics));self.assertNotIn('/other/profile',str(error.exception.diagnostics))

 def test_owned_startup_unknown_descendant_metadata_blocks_early_acceptance(self):
  tree={10:1,11:10,12:10,99:1};ids={10:(10,1,'driver'),11:(11,10,'browser'),12:(12,10,'helper'),99:(99,1,'unrelated')};rounds={'n':0};reads=[]
  def provider():rounds['n']+=1;return tree
  def executable(pid):return '/Synthetic Chrome' if pid==11 else (None if rounds['n']<3 else '/helper')
  def command(pid):reads.append(pid);return '/Synthetic Chrome --user-data-dir=/owned/profile'
  result,samples=fixture.observe_owned_browser(10,ids[10],'/owned/profile','/Synthetic Chrome',provider,ids.get,command,executable,lambda:True,attempts=5,interval=0,sleep=lambda _:None)
  self.assertEqual(result,(11,'browser'));self.assertEqual(rounds['n'],4);self.assertEqual(samples[0]['readiness'],'metadata_incomplete');self.assertNotIn(99,reads);self.assertNotIn(12,reads)
 def test_owned_startup_driver_exit_fails_without_tree_or_argv(self):
  calls=[]
  with self.assertRaisesRegex(RuntimeError,'driver'):
   fixture.observe_owned_browser(10,(10,1,'driver'),'/owned/profile','/Synthetic Chrome',lambda:calls.append('tree'),lambda _: (10,1,'driver'),lambda _:calls.append('argv'),lambda _:None,lambda:False,attempts=4,interval=0,sleep=lambda _:None)
  self.assertEqual(calls,[])

 def test_script_has_no_unscoped_process_command_query(self):
  import ast
  tree=ast.parse(PATH.read_text())
  for node in ast.walk(tree):
   if isinstance(node,(ast.List,ast.Tuple)):
    values=[x.value for x in node.elts if isinstance(x,ast.Constant) and isinstance(x.value,str)]
    if 'ps' in values and any(x in ('-ax','-axo','ax','axo') for x in values):
     self.assertFalse(any('command' in x or 'args' in x for x in values))

 def test_live_identity_and_desktop_viewport_probes(self):
  path=Path(__file__).parent/'fixtures/d03_browser_host_browser.mjs'
  for probe in ('identity','viewport'):
   with self.subTest(probe=probe):
    p=subprocess.run(['node',str(path),'--probe',probe],capture_output=True,text=True,timeout=5)
    self.assertEqual(p.returncode,0,p.stderr)
 def test_live_final_identity_and_cleanup_validation(self):
  identity=dict(pid=123,start_id=dict(kind='linux-proc-start-ticks',value=987),profile_path='/private/tmp/owned/ui-profile',executable='/private/tmp/chrome')
  closed=dict(identity=identity,closeSent=True,exitObserved=True,closeObserved=True,exitCode=0,signal=None,normal=True)
  fixture.validate_ui_evidence(identity,identity,123,closed,'/private/tmp/owned/ui-profile','/private/tmp/chrome')
  for altered in [dict(identity,pid=True),dict(identity,pid=0),dict(identity,start_id=dict(kind='linux-proc-start-ticks',value=-1)),dict(identity,start_id=dict(kind='linux-proc-start-ticks',value='987')),dict(identity,start_id=dict(kind='linux-proc-start-ticks',value=9007199254740992)),dict(identity,start_id=dict(kind='darwin-ps-lstart',value=' ')),dict(identity,profile_path='relative'),dict(identity,profile_path='/private/tmp/../tmp/owned/ui-profile'),dict(identity,executable='/other'),dict(identity,extra=1)]:
   with self.subTest(altered=altered),self.assertRaises(ValueError):fixture.validate_ui_evidence(identity,altered,123,closed,'/private/tmp/owned/ui-profile','/private/tmp/chrome')
  for altered in [dict(closed,exitCode=1),dict(closed,exitCode=True),dict(closed,closeObserved=False),dict(closed,closeObserved=1),dict(closed,signal='SIGTERM'),dict(closed,closeSent=False),dict(closed,normal=False),dict(closed,identity=dict(identity,pid=124)),dict(closed,extra=1)]:
   with self.subTest(altered=altered),self.assertRaises(ValueError):fixture.validate_ui_evidence(identity,identity,123,altered,'/private/tmp/owned/ui-profile','/private/tmp/chrome')
  with self.assertRaises(ValueError):fixture.validate_ui_evidence(identity,identity,124,closed,'/private/tmp/owned/ui-profile','/private/tmp/chrome')
  with self.assertRaises(ValueError):fixture.validate_ui_evidence(None,identity,123,closed,'/private/tmp/owned/ui-profile','/private/tmp/chrome')
  with self.assertRaises(ValueError):fixture.validate_ui_evidence(identity,identity,True,closed,'/private/tmp/owned/ui-profile','/private/tmp/chrome')
  darwin=dict(identity,start_id=dict(kind='darwin-ps-lstart',value='Fri Oct 30 20:00:00 2026'));fixture.validate_ui_evidence(darwin,darwin,123,dict(closed,identity=darwin),'/private/tmp/owned/ui-profile','/private/tmp/chrome')

 def test_owned_pipe_cleanup_probe(self):
  path=Path(__file__).parent/'fixtures/d03_browser_host_browser.mjs'
  p=subprocess.run(['node',str(path),'--probe','pipes'],capture_output=True,text=True,timeout=8)
  self.assertEqual(p.returncode,0,p.stderr)
  self.assertIn('owned pipe close, exit failure and signal cases verified',p.stdout)
 def test_retained_state_records_only_exact_owned_identity(self):
  seen=[]
  def observe(pid):
   seen.append(pid)
   return {10:(10,1,'owner'),11:(11,10,'client'),12:(12,10,'driver'),13:(13,12,'target'),14:(14,11,'ui')} .get(pid)
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);live=dict(pid=14,start_id=dict(kind='darwin-ps-lstart',value='ui'),profile_path='/private/tmp/p',executable='/private/tmp/c')
   record=fixture.write_retained(root,'client did not stop',(10,1,'owner'),(11,10,'client'),(12,10,'driver'),(13,12,'target'),live,observe)
   self.assertEqual(record['status'],'UNRESOLVED_RETAINED');self.assertEqual(record['client']['expected_start'],'client');self.assertEqual(record['target']['observed_start'],'target');self.assertEqual(record['ui_chrome']['start_id'],live['start_id']);self.assertEqual(seen,[10,11,12,13,14]);self.assertTrue((root/'retained.json').is_file())
   with self.assertRaises(FileExistsError):fixture.write_retained(root,'retry',None,None,None,None,None,observe)
  with tempfile.TemporaryDirectory() as d:
   def unavailable(_):raise OSError('cannot observe')
   record=fixture.write_retained(Path(d),'unknown',(10,1,None),None,None,None,None,unavailable)
   self.assertEqual(record['owner']['pid'],10);self.assertEqual(record['owner']['state'],'unknown_start');self.assertEqual(record['ui_chrome']['state'],'unknown')

 def test_normal_shell_entry_probe(self):
  path=Path(__file__).parent/'fixtures/d03_browser_host_browser.mjs'
  p=subprocess.run(['node',str(path),'--probe','entry'],capture_output=True,text=True,timeout=5)
  self.assertEqual(p.returncode,0,p.stderr)

 def test_help_does_not_require_backend_or_create_output(self):
  p=subprocess.run([os.sys.executable,'-B',str(PATH),'--help'],capture_output=True,text=True,timeout=5)
  self.assertEqual(p.returncode,0,p.stderr);self.assertIn('--backend-root',p.stdout)
 def test_result_requires_discovery_and_scoped_negative_evidence(self):
  good=dict(status='SCOPED_CONTROLLED_PASS',syntheticIdentity=True,humanVisualApproval=False,agentDenied='BROWSER_DENIED',staleDisconnect=409,expired=410,anonymous=401,wrongProfile=401,wrongPrincipal=403,discovery=dict(server=['browser_runtime']+[f's{i}' for i in range(29)],client=['browser_runtime']+[f'c{i}' for i in range(27)],failed=[],generic=0),preview=dict(width=800,height=600,capturesAtOpen=1,digest='a'*64),uiViewport=dict(width=1280,height=900,deviceScaleFactor=1),physicalInput=True,noCapturesAfterClose=True)
  fixture.validate_evidence(good)
  for change in [dict(staleDisconnect=200),dict(expired=409),dict(noCapturesAfterClose=False),dict(discovery=dict(server=[],client=['browser_runtime'],failed=[],generic=0)),dict(humanVisualApproval=True),dict(uiViewport=dict(width=756,height=469,deviceScaleFactor=1)),dict(uiViewport=dict(width=True,height=900,deviceScaleFactor=1))]:
   with self.subTest(change=change),self.assertRaises(ValueError):fixture.validate_evidence(dict(good,**change))
if __name__=='__main__':unittest.main()
