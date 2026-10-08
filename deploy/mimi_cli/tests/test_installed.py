"""Local installed consumer probes. No constructor/provider/factory/validator patching."""
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import unittest

REPO = Path(__file__).resolve().parents[3]
ARTIFACTS = Path('/tmp/assisthub-qle-20261007/E').resolve()
HERMES = Path(os.environ.get('MIMI_TEST_HERMES_SOURCE', '/Users/run176504/.hermes/hermes-agent'))
PYTHON = Path(os.environ.get('MIMI_TEST_HERMES_PYTHON', str(HERMES/'venv/bin/python')))
HERMES_PIN = 'c07501ec411b5364e5b12b7258c25a6a4c758545'


def runtime_head():
    """Read the declared runtime's HEAD identity; no Git command or mutation."""
    metadata = HERMES/'.git'
    if metadata.is_file():
        metadata = (HERMES/metadata.read_text().strip().split('gitdir: ', 1)[1]).resolve()
    head = (metadata/'HEAD').read_text().strip()
    if not head.startswith('ref: '):
        return head
    ref = head[5:]
    common = metadata
    if (metadata/'commondir').is_file():
        common = (metadata/(metadata/'commondir').read_text().strip()).resolve()
    if (common/ref).is_file():
        return (common/ref).read_text().strip()
    for line in (common/'packed-refs').read_text().splitlines():
        if not line.startswith(('#', '^')) and line.split()[-1] == ref:
            return line.split()[0]
    raise ValueError('runtime_pin_unresolved')

NATIVE_FLOW = r'''
import json, inspect, os
from pathlib import Path
from hermes_cli.config import load_config_readonly
from plugins.memory import find_provider_dir, load_memory_provider
from agent.memory_provider import MemoryProvider
from assisthub_core.core_protocol import CoreClient, CoreError
from adapters.capability_contracts import MemoryProjection
root = Path(os.environ['INSTALL_ROOT'])
home = Path(os.environ['HERMES_HOME'])
assert Path(inspect.getfile(CoreClient)).resolve().is_relative_to(root/'app/core')
assert Path(inspect.getfile(MemoryProvider)).resolve().is_relative_to(Path(os.environ['NATIVE_HERMES_SOURCE']))
assert Path(inspect.getfile(MemoryProjection)).resolve().is_relative_to(root/'app/adapters/capability_contracts')
config = load_config_readonly()
assert config['memory']['provider'] == 'mimi_memory', config.get('memory')
assert config['model']['default'] == 'synthetic-model'
provider_dir = find_provider_dir(config['memory']['provider'])
assert provider_dir.resolve() == (home/'plugins/mimi_memory').resolve(), provider_dir
provider = load_memory_provider(config['memory']['provider'])
assert isinstance(provider, MemoryProvider)
assert Path(inspect.getfile(type(provider))).resolve().is_relative_to(home/'plugins/mimi_memory')
assert provider.is_available(), provider.unavailable_reason()
binding = json.loads((home/'mimi_memory.json').read_text())
transport = json.loads((home/'mimi_memory_transport.json').read_text())
provider.initialize('synthetic-installed', hermes_home=str(home),
                    user_id=binding['owner_user_id'], agent_identity=binding['profile'], agent_context='primary')
work = 'work:'+binding['profile']
readonly = 'shared:reference'
host = CoreClient(root/'run/host.sock', timeout=2)
public = CoreClient(root/'run/core.sock', timeout=2)
selector = transport['selectors'][work]['selector']
read_selector = transport['selectors'][readonly]['selector']

def tool(action, **args):
    return json.loads(provider.handle_tool_call('mimi_memory_'+action, dict(scope=work, **args)))

def denied(client, operation, args, selector, code):
    try:
        client.memory(operation, args, selector=selector)
    except CoreError as exc:
        assert exc.code == code, (exc.code, code)
    else:
        raise AssertionError('memory call unexpectedly permitted')

first = tool('remember', subject_key='style', summary='short replies', owner_ref='foreign', selector='foreign')
assert first['applied'], first
provider.on_turn_start(2, 'next')
assert 'short replies' in provider.system_prompt_block()
assert host.memory('get_memory_snapshot', selector=selector)['owner_ref'] == binding['owner_ref']
assert host.memory('get_memory_snapshot', selector=read_selector)['facts'] == []
assert json.loads(provider.handle_tool_call('mimi_memory_recall', dict(scope=readonly)))['facts'] == []
ro = json.loads(provider.handle_tool_call('mimi_memory_remember', dict(scope=readonly, subject_key='s', summary='blocked')))
assert ro['reason'] == 'scope_denied', ro
foreign = json.loads(provider.handle_tool_call('mimi_memory_recall', dict(scope='shared:foreign')))
assert foreign['reason'] == 'scope_denied', foreign
args = dict(subject_key='s', summary='blocked')
denied(host, 'upsert_context', args, read_selector, 'SERVICE_REJECTED')
denied(public, 'get_memory_snapshot', {}, selector, 'SERVICE_REJECTED')
denied(host, 'get_memory_snapshot', dict(owner_ref='foreign', scope='shared:foreign'), selector, 'BAD_REQUEST')
denied(host, 'get_memory_snapshot', {}, 'unconfigured-foreign', 'SERVICE_UNAVAILABLE')
corrected = tool('remember', subject_key='style', summary='detailed replies', expected_revision=first['revision'])
assert corrected['applied'], corrected
provider.on_turn_start(3, 'next')
assert 'detailed replies' in provider.system_prompt_block()
assert 'short replies' not in provider.system_prompt_block()
stale = tool('remember', subject_key='style', summary='stale', expected_revision=first['revision'])
assert not stale['applied'] and stale['reason'] == 'version_conflict', stale
forgotten = tool('forget', subject_key='style', expected_revision=corrected['revision'])
assert forgotten['applied'], forgotten
provider.on_turn_start(4, 'next')
assert 'detailed replies' not in provider.system_prompt_block()
recall = tool('recall')
assert recall['facts'] == [] and recall['validity'] == 'withdrawn', recall
# Actual provider lifecycle boundary, using a second native instance, no factory injection.
secondary = load_memory_provider(config['memory']['provider'])
secondary.initialize('synthetic-readonly', hermes_home=str(home), user_id=binding['owner_user_id'],
                     agent_identity=binding['profile'], agent_context='subagent')
reply = json.loads(secondary.handle_tool_call('mimi_memory_remember', dict(scope=work, subject_key='s', summary='blocked')))
assert reply['reason'] == 'read_only', reply
print(json.dumps({'native': 'remember/correct/forget/prompt-refresh', 'boundary': 'readonly/public/cross-scope/CAS',
                  'provider_path': str(provider_dir), 'core_client_path': inspect.getfile(CoreClient)}))
'''

NATIVE_INVALID = r'''
import json, os
from pathlib import Path
from hermes_cli.config import load_config_readonly
from plugins.memory import load_memory_provider
home=Path(os.environ['HERMES_HOME'])
provider=load_memory_provider(load_config_readonly()['memory']['provider'])
assert provider is not None
assert not provider.is_available(), 'bad profile mapping unexpectedly available'
binding=json.loads((home/'mimi_memory.json').read_text())
provider.initialize('synthetic-invalid',hermes_home=str(home),user_id=binding['owner_user_id'],agent_identity=binding['profile'])
assert provider.system_prompt_block() == ''
print(json.dumps({'state':'refused','reason':provider.unavailable_reason()}))
'''


class InstalledConsumerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        observed = runtime_head()
        if observed != HERMES_PIN:
            raise AssertionError('native runtime HEAD differs from required pin: '+observed)

    def setUp(self):
        ARTIFACTS.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(prefix='i-', dir=ARTIFACTS)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base/'r'
        self.home = self.base/'h'
        self.home.mkdir()
        self.logs = ARTIFACTS/'installed-traces'/self.base.name/self._testMethodName
        self.logs.mkdir(parents=True)
        self.config = self.base/'desired.json'
        self.config.write_text(json.dumps({
            'version': 1, 'profile': 'synthetic', 'timezone': 'Asia/Kuala_Lumpur',
            'model': {'provider':'synthetic', 'model':'synthetic-model',
                      'credential_ref':{'file':str(self.base/'absent-key'),'key':'api_key'}},
            'lark': {'enabled':False}, 'google_accounts': [],
            'memory': {'owner_ref':'synthetic-owner','owner_user_id':'synthetic-user','bindings':{
                'installed-work':{'scope':'work:synthetic','read':True,'write':True},
                'installed-reference':{'scope':'shared:reference','read':True,'write':False}}},
            'search_backend':'disabled', 'packs':[]}))
        self.assertTrue(PYTHON.is_file(), 'declared actual Hermes interpreter unavailable')
        self.env = {'PATH':'/usr/bin:/bin:/usr/sbin:/sbin', 'LANG':'en_US.UTF-8',
                    'HOME':str(self.home),'HERMES_HOME':str(self.home),
                    'PYTHONDONTWRITEBYTECODE':'1','PYTHONNOUSERSITE':'1',
                    'HERMES_ENABLE_PROJECT_PLUGINS':'0','TMPDIR':str(self.base)}
        result = self.run_logged('install', [str(PYTHON),'-m','deploy.mimi_cli','install',
                                 '--root',str(self.root),'--config',str(self.config)],
                                 env=dict(self.env, PYTHONPATH=str(REPO)), cwd=REPO)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)

    def run_logged(self, label, command, *, env, cwd):
        result = subprocess.run(command, env=env, cwd=cwd, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=20)
        (self.logs/(label+'.log')).write_text('command='+json.dumps(command)+'\n'+result.stdout+result.stderr+
                                            '\nactual_exit_code='+str(result.returncode)+'\n')
        return result

    def core_env(self):
        return dict(self.env, PYTHONPATH=os.pathsep.join((str(self.root/'app/core'),str(self.root/'app'))),
                    ASSISTHUB_DB_PATH=str(self.root/'data/core.sqlite3'),
                    ASSISTHUB_BLOB_DIR=str(self.root/'data/blobs'),
                    ASSISTHUB_CORE_SOCKET=str(self.root/'run/core.sock'),
                    ASSISTHUB_CORE_HOST_SOCKET=str(self.root/'run/host.sock'),
                    ASSISTHUB_CORE_MEMORY_CONFIG=str(self.root/'config/core-memory.json'))

    def start_core(self):
        log_path=self.logs/'core-main.log'
        log=log_path.open('w')
        process=subprocess.Popen([str(PYTHON),'-m','assisthub_core.server'], env=self.core_env(), cwd=self.home,
                                 stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        def stop():
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            log.write('\nactual_exit_code='+str(process.returncode)+'\n')
            log.close()
        self.addCleanup(stop)
        deadline=time.monotonic()+8
        while time.monotonic()<deadline:
            if process.poll() is not None:
                log.flush()
                self.fail('actual installed Core main exit='+str(process.returncode)+' '+log_path.read_text())
            try:
                with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
                    client.settimeout(0.2)
                    client.connect(str(self.root/'run/host.sock'))
                    client.sendall(b'{"v":"1","id":"ready","op":"ping","args":{}}\n')
                    reply=json.loads(client.recv(4096))
                    if reply.get('ok'):
                        return
            except (OSError, ValueError):
                time.sleep(0.03)
        self.fail('installed Core startup timeout')

    def native_env(self):
        return dict(self.env, HERMES_HOME=str(self.root/'profiles/synthetic'), INSTALL_ROOT=str(self.root),
                    NATIVE_HERMES_SOURCE=str(HERMES),
                    PYTHONPATH=os.pathsep.join((str(HERMES),str(self.root/'app/core'),str(self.root/'app'))))

    def test_installed_native_to_actual_core_main_and_boundaries(self):
        self.start_core()
        result=self.run_logged('native-consumer',[str(PYTHON),'-c',NATIVE_FLOW],env=self.native_env(),cwd=self.home)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_installed_missing_invalid_startup_refuses_before_store(self):
        path=self.root/'config/core-memory.json'
        variants=[None, '{}', '{"memory_bindings":{}}',
                  '{"memory_bindings":{"s":{"owner_ref":"o","scope":"work:synthetic","read":1,"write":false}}}',
                  '{"memory_bindings":{},"memory_bindings":{}}']
        before={str(p.relative_to(self.root/'data')) for p in (self.root/'data').rglob('*')}
        for index,value in enumerate(variants):
            if value is None:
                path.unlink()
            else:
                path.write_text(value)
            result=self.run_logged('startup-refusal-'+str(index),[str(PYTHON),'-m','assisthub_core.server'],
                                   env=self.core_env(),cwd=self.home)
            self.assertEqual(result.returncode,2,result.stdout+result.stderr)
            self.assertFalse((self.root/'data/core.sqlite3').exists())
            self.assertEqual(before,{str(p.relative_to(self.root/'data')) for p in (self.root/'data').rglob('*')})
            self.assertEqual(list((self.root/'run').iterdir()),[])

    def test_installed_native_missing_invalid_transport_refuses(self):
        path=self.root/'profiles/synthetic/mimi_memory_transport.json'
        for index,value in enumerate((None, {'socket_path':str(self.root/'run/host.sock'),'selectors':{}})):
            if value is None:
                path.unlink()
            else:
                path.write_text(json.dumps(value))
            result=self.run_logged('native-refusal-'+str(index),[str(PYTHON),'-c',NATIVE_INVALID],
                                   env=self.native_env(),cwd=self.home)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertFalse((self.root/'data/core.sqlite3').exists())

    def test_payload_exact_unpatched_allowlist_and_installed_cli_rerun(self):
        expected={}
        for source in (REPO/'core/assisthub_core').rglob('*'):
            if source.is_file() and source.suffix in ('.py','.sql'):
                expected[self.root/'app/core/assisthub_core'/source.relative_to(REPO/'core/assisthub_core')]=source
        for name in ('__init__.py','core_port.py','provider.py','plugin.yaml'):
            # plugin has three Python files and one native manifest.
            source=REPO/'deploy/hermes/plugins/mimi_memory'/name
            expected[self.root/'app/deploy/hermes/plugins/mimi_memory'/name]=source
            expected[self.root/'profiles/synthetic/plugins/mimi_memory'/name]=source
        for name in ('travel/airport_timezones.json','travel/AIRPORT_DATA_LICENSE.txt'):
            expected[self.root/'app/core/assisthub_core'/name]=REPO/'core/assisthub_core'/name
        for name in ('__init__.py','models.py','mapping.py'):
            expected[self.root/'app/adapters/capability_contracts'/name]=REPO/'adapters/capability_contracts'/name
        for target,source in expected.items():
            self.assertTrue(target.is_file(),str(target))
            self.assertEqual(target.read_bytes(),source.read_bytes(),str(target))
        actual={p for p in (self.root/'app').rglob('*') if p.is_file() and not p.name.startswith('.')}
        extras=actual-set(expected)
        self.assertTrue(all(p.is_relative_to(self.root/'app/deploy/mimi_cli') for p in extras),extras)
        self.assertFalse(list((self.root/'app').rglob('__pycache__')))
        result=self.run_logged('installed-cli-rerun',[str(PYTHON),'-m','deploy.mimi_cli','install',
                               '--root',str(self.root),'--config',str(self.config)],
                               env=dict(self.env,PYTHONPATH=os.pathsep.join((str(self.root/'app'),str(self.root/'app/core')))),cwd=self.home)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(json.loads(result.stdout)['changed_paths'],[])
        doctor=self.run_logged('installed-doctor',[str(PYTHON),'-m','deploy.mimi_cli','doctor','--root',str(self.root)],
                              env=dict(self.env,PYTHONPATH=os.pathsep.join((str(self.root/'app'),str(self.root/'app/core')))),cwd=self.home)
        self.assertEqual(doctor.returncode,1,doctor.stdout+doctor.stderr)
        self.assertEqual(json.loads(doctor.stdout)['checks']['provider']['state'],'missing')


if __name__=='__main__':
    unittest.main()
