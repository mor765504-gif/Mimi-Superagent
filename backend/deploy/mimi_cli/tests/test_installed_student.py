"""Finite installed Student package, synthetic host inputs and real IPC effects.

Node22/npm and lower offline transport inputs are explicit test/host prerequisites.
Production activation, native OS identity and Hermes discovery remain separate gates.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from adapters.secretary_school.tests.trusted_probe_fixture import system_probe_command

REPO = Path(__file__).resolve().parents[3]


class InstalledStudentTests(unittest.TestCase):
    def setUp(self):
        temporary = os.environ.get('MIMI_TEST_TMP')
        self.temp = tempfile.TemporaryDirectory(prefix='stu-', dir=temporary)
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.base.chmod(0o700)
        self.root = self.base/'r'
        self.home = self.base/'home'
        self.home.mkdir(mode=0o700)
        artifacts = os.environ.get('MIMI_TEST_ARTIFACTS')
        self.logs = (Path(artifacts)/self.base.name if artifacts else self.base/'logs')
        self.logs.mkdir(parents=True)
        self.env = dict(PATH='/usr/bin:/bin', HOME=str(self.home), HERMES_HOME=str(self.home),
            TMPDIR=str(self.base), LANG='en_US.UTF-8', PYTHONDONTWRITEBYTECODE='1',
            PYTHONNOUSERSITE='1', HERMES_ENABLE_PROJECT_PLUGINS='0', PYTHONPATH=str(REPO))
        self.config = self.base/'desired.json'
        self.config.write_text(json.dumps(dict(version=1, profile='synthetic', timezone='UTC',
            model=dict(provider='synthetic', model='synthetic',
                credential_ref=dict(file=str(self.base/'absent'), key='api_key')),
            lark=dict(enabled=False), google_accounts=[], memory=dict(owner_ref='owner',
                owner_user_id='user', bindings={'writer':dict(scope='work:synthetic', read=True, write=True)}),
            search_backend='disabled', packs=[])))
        self.sequence = 0

    def run_process(self, argv, *, installed=False, env=None, timeout=30):
        selected = dict(self.env, **(env or {}))
        if installed:
            selected['PYTHONPATH'] = os.pathsep.join((str(self.root/'app'), str(self.root/'app/core')))
        result = subprocess.run(argv, cwd=self.home, env=selected, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=timeout)
        self.sequence += 1
        (self.logs/(str(self.sequence)+'.log')).write_text(
            'command='+json.dumps(argv)+'\n'+result.stdout+result.stderr+
            '\nactual_exit_code='+str(result.returncode)+'\n')
        return result

    def install(self):
        result = self.run_process([sys.executable, '-B', '-m', 'deploy.mimi_cli', 'install',
            '--root', str(self.root), '--config', str(self.config)])
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.receipt = Path(json.loads(result.stdout)['ownership_inventory'])
        return json.loads(self.receipt.read_text())

    def installed_script(self, script, *args, env=None, timeout=30):
        result = self.run_process([sys.executable, '-B', '-c', script, *map(str,args)],
            installed=True, env=env, timeout=timeout)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        return result

    def test_finite_distribution_inventory_preflight_installed_uninstall_retains_unowned(self):
        inventory = self.install()
        entry = self.root/'app/adapters/secretary_school/core_runtime.py'
        self.assertTrue(entry.is_file(), 'accepted canonical Student entry missing from actual installation')
        from deploy.mimi_cli.payload import STUDENT_FILES
        self.assertEqual(len(STUDENT_FILES), 178)
        self.assertEqual(len(set(STUDENT_FILES)), 178)
        self.assertIn('adapters/secretary_school/ics_provider.py', STUDENT_FILES)
        self.assertIn('adapters/secretary_school/manual_provider.py', STUDENT_FILES)
        for name in STUDENT_FILES:
            path = self.root/'app'/name
            self.assertEqual(path.read_bytes(), (REPO/name).read_bytes())
            self.assertEqual(inventory['files']['app/'+name]['revision'], hashlib.sha256(path.read_bytes()).hexdigest())
        receipt_before = self.receipt.read_bytes()
        self.installed_script('''
import importlib,json,sys
from pathlib import Path
from deploy.mimi_cli.uninstall import _inventory,_prepare,_verify_install_projections
r=Path(sys.argv[1]);i,receipt_path,stamp=_inventory(r,Path(sys.argv[2]));_verify_install_projections(r,i)
actions=_prepare(r,i)
names=('deploy.mimi_cli.payload','deploy.mimi_cli.uninstall','adapters.secretary_school.core_runtime',
       'adapters.secretary_school.service','adapters.moodle_gateway.runtime','assisthub_core.server','assisthub_core.backup')
origins={n:importlib.import_module(n).__file__ for n in names}
assert all(Path(p).resolve().is_relative_to(r/'app') for p in origins.values())
assert r/'app/adapters/secretary_school/core_runtime.py' in actions
print('INSTALLED_ORIGINS '+json.dumps(origins))
''', self.root, self.receipt)
        self.assertEqual(self.receipt.read_bytes(), receipt_before)
        self.installed_script('''
import importlib, json, tempfile, sys
from pathlib import Path
from assisthub_core import core_protocol, manual_authority, material_authority, server
from adapters.capability_contracts import EvidenceItem, MaterialRef
from adapters.secretary_school import turn_auth
app = Path(sys.argv[1])/'app'
modules = (core_protocol, manual_authority, material_authority, server, turn_auth,
           importlib.import_module('adapters.capability_contracts.models'))
origins = {m.__name__: m.__file__ for m in modules}
assert Path(manual_authority.__file__) == app/'core/assisthub_core/manual_authority.py'
assert all(Path(p).is_relative_to(app) for p in origins.values())
# Exercise the enabled installed authority and its real protocol consumer.
# No checkout test fixture, Share adapter, provider or operating-system service.
key = b'i' * 32
clock = lambda: 1800000000.0
signer = turn_auth.TurnSigner(key, owner='owner', chat='chat', clock=clock)
def signed(payload, purpose, event_id, text):
    event = dict(sender='owner', chat='chat', profile='secretary-school',
                 event_id=event_id, text=text)
    return dict(payload=payload, credential=signer.issue(event, purpose, payload))
with tempfile.TemporaryDirectory(prefix='im-', dir=Path('/tmp').resolve()) as tmp:
    root = Path(tmp)
    host = server.CoreServer(root/'db', root/'blobs', root/'p.sock',
        host_socket_path=root/'h.sock', material_turn_verifier=turn_auth.TurnVerifier(
            key, owner='owner', chat='chat', clock=clock))
    host.start()
    try:
        assert isinstance(host.services.material_authority, material_authority.MaterialAuthority)
        assert isinstance(host.services.material_authority.manual, manual_authority.ManualAuthority)
        with core_protocol.CoreSession(root/'h.sock') as source:
            challenge = source.material_authority('challenge', {})
            ref = MaterialRef({'surface': 'school-lark', 'event_id': 'original'},
                'original', 'a'*64, 'application/pdf', 'fixture.pdf', 'blob:'+'a'*64,
                '2026-10-19T00:00:00Z', ({'kind': 'page', 'page': 2},), 'original')
            evidence = EvidenceItem('installed-evidence', ref, {'kind': 'page', 'page': 2},
                'Synthetic installed excerpt.', 'derived', 'en', 'selected-page', None, None,
                ref.fetched_at, ('synthetic-installed-job', ref.blob_ref))
            payload = dict(challenge=challenge, materials=[ref.to_dict()], actions=['read'])
            binding = source.material_authority('issue',
                signed(payload, 'material_issue', 'original', 'Read synthetic original'))
            selection = {k: binding[k] for k in ('owner', 'task', 'selector', 'epoch')}
            selection.update(selection_revision='selection:1', operation='select_manual',
                material_ref=ref.to_dict(), evidence_items=[evidence.to_dict()], evidence_status='ok')
            payload = dict(challenge=challenge, binding=binding, selection=selection)
            grant = source.material_authority('manual_issue',
                signed(payload, 'manual_issue', 'consent', 'Select this exact synthetic evidence'))
            assert set(grant) == {'ticket', 'expires_at'}
            args = dict(ticket=grant['ticket'], selection=selection)
            client = core_protocol.CoreClient(root/'h.sock')
            for _ in range(2):
                assert client.material_authority('manual_check', args) == {'allowed': True}
            assert client.material_authority('manual_release', args) == {'allowed': True}
            assert client.material_authority('manual_check', args) == {'allowed': False}
            assert client.material_authority('manual_release', args) == {'allowed': False}
    finally:
        host.stop()
from deploy.mimi_cli.payload import payload as compile_payload
unexpected = app/'core/assisthub_core/unrecognized_manual_sibling.py'
unexpected.write_text('# synthetic unrecognized source')
try:
    try:
        compile_payload(Path(sys.argv[1]), 'synthetic')
    except ValueError as error:
        assert str(error) == 'payload_core_source_unrecognized'
    else:
        raise AssertionError('unrecognized Core source must still refuse')
finally:
    unexpected.unlink()
print('INSTALLED_MANUAL_ORIGINS '+json.dumps(origins, sort_keys=True))
print('INSTALLED_MANUAL_WIRE issue/check/check/release/deny/deny PASS')
''', self.root)
        retained = {'app/attendance/moodle/node_modules/parse5/unowned':b'host dependency',
            'data/business':b'opaque business', 'data/blobs/user':b'blob', 'receipts/unknown':b'unknown',
            'spool/pending':b'pending', 'app/adapters/secretary_school/local.py':b'unowned extension'}
        for name, value in retained.items():
            path = self.root/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(value)
        result = self.run_process([sys.executable, '-B', '-m', 'deploy.mimi_cli', 'uninstall',
            '--root', str(self.root), '--inventory', str(self.receipt)], installed=True)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        for name, value in retained.items():
            self.assertEqual((self.root/name).read_bytes(), value)
        self.assertFalse(entry.exists())
        self.assertFalse((self.root/'app/attendance/moodle/gateway/wire_cli.mjs').exists())
        self.assertEqual(self.receipt.read_bytes(), receipt_before)

    def test_installed_gateway_notification_dependencies(self):
        self.install()
        self.installed_script('''
import importlib
from pathlib import Path
import sys
from adapters.moodle_gateway.runtime import publisher_status, runtime_factory
from adapters.notify.factory import get_notifier, is_wecom
app = Path(sys.argv[1])/'app'
for name in ('adapters.notify.factory', 'adapters.notify.lark',
             'adapters.notify.outbox', 'adapters.notify.receipts',
             'adapters.notify.webhook', 'deploy.hermes.wecom_cards'):
    assert Path(importlib.import_module(name).__file__).is_relative_to(app)
assert publisher_status(environ={}) == 'unavailable'
lark = dict(FEISHU_DOMAIN='lark', FEISHU_APP_ID='synthetic', FEISHU_APP_SECRET='synthetic')
wecom = dict(ASSISTHUB_NOTIFY_BACKEND='wecom', ASSISTHUB_WECOM_OUTBOX='outbox')
config = dict(core_socket='public.sock', core_host_socket='host.sock')
for env in ({}, lark, wecom):
    assert callable(runtime_factory(config, environ=env))
assert publisher_status(environ=lark) == publisher_status(environ=wecom) == 'configured'
assert get_notifier(environ={}, client=object(), chat_id='chat').backend == 'lark'
assert is_wecom(get_notifier(environ=wecom))
''', self.root)

    def runtime_inputs(self):
        self.install()
        self.runtime = self.base/'runtime'
        self.runtime.mkdir(mode=0o700)
        for name, content in (('turn.key', b'x'*32), ('provider.env', b'# no external provider credentials\n')):
            path = self.runtime/name
            path.write_bytes(content)
            path.chmod(0o600)
        (self.runtime/'release').mkdir(mode=0o700)
        self.memory = self.runtime/'memory.json'
        self.memory.write_text(json.dumps({'memory_bindings':{
            'writer':dict(owner_ref='legacy', scope='work:school', read=True, write=True),
            'reader':dict(owner_ref='legacy', scope='work:school', read=True, write=False),
            'write-only':dict(owner_ref='legacy', scope='work:school', read=False, write=True)}}))
        self.memory.chmod(0o600)
        self.mail = self.runtime/'mail.json'
        grant = dict(owner_ref='legacy', scope='shared', account_ref='person@example.test', read=True, write=False)
        self.mail.write_text(json.dumps({'mail-reader':grant, 'foreign-mail':dict(grant, account_ref='other@example.test')}))
        self.mail.chmod(0o600)
        self.runtime_config = dict(source_root=str(self.root/'app'), school_user='synthetic-lower-uid-fixture',
            core_turn_key_file=str(self.runtime/'turn.key'), owner='legacy', chat='chat',
            provider_env_file=str(self.runtime/'provider.env'),
            release=dict(root=str(self.runtime/'release'), targets={}, hermes_python='unavailable',
                hermes_source='unavailable', tools=[], scenario_command=system_probe_command('false')),
            core=dict(db=str(self.root/'data/core.sqlite3'), blobs=str(self.root/'data/blobs'),
                socket=str(self.runtime/'c.sock'), host_socket=str(self.runtime/'h.sock')),
            broker_socket=str(self.runtime/'b.sock'), usage_spool=str(self.runtime/'usage'),
            student_pack=dict(checkpoint_dir=str(self.runtime/'checkpoints'), school_grants={}, deadline_bindings=[],
                admin_grants={'admin':dict(owner_ref='legacy', scope='shared', mail_account_ref='person@example.test',
                    operations=['read_admin_case','create_admin_case'])}))
        self.runtime_path = self.runtime/'config.json'
        self.save_runtime()
        self.runtime_env = dict(ASSISTHUB_CORE_MEMORY_CONFIG=str(self.memory), ASSISTHUB_MAIL_BINDINGS_FILE=str(self.mail))

    def save_runtime(self):
        self.runtime_path.write_text(json.dumps(self.runtime_config))
        self.runtime_path.chmod(0o600)

    def start_runtime(self, native=None, node=None):
        import time
        # Existing U main helper adapted to installed origins. UID lookup and
        # socket peer identity are explicit synthetic lower OS primitives only.
        # Native adaptation selects the lower offline transport, leaving runtime
        # factory, provider, verifier, Core/Store/dispatch and receipts unchanged.
        script = r'''
import importlib,json,os,sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from contextlib import ExitStack
from adapters.secretary_school import core_runtime,broker
app=Path(sys.argv[1]);native=sys.argv[3];node=sys.argv[4]
names=('adapters.secretary_school.core_runtime','adapters.secretary_school.runtime',
       'adapters.secretary_school.broker','adapters.secretary_school.service',
       'adapters.secretary_school.provider','adapters.moodle_gateway.runtime',
       'adapters.moodle_gateway.node_client','adapters.moodle_gateway.service',
       'assisthub_core.server','assisthub_core.store','assisthub_core.interpretation',
       'assisthub_core.tools.authority','deploy.mimi_cli.invocation_bootstrap')
origins={n:importlib.import_module(n).__file__ for n in names}
assert all(Path(p).resolve().is_relative_to(app) for p in origins.values())
print('INSTALLED_RUNTIME_ORIGINS '+json.dumps(origins),flush=True)
with ExitStack() as stack:
    stack.enter_context(patch.object(core_runtime.pwd,'getpwnam',return_value=SimpleNamespace(pw_uid=os.geteuid()+10000)))
    def peer(connection):
        return os.geteuid() if Path(sys.argv[2]).parent.joinpath('deny-peer').exists() else os.geteuid()+10000
    stack.enter_context(patch.object(broker,'peer_uid',side_effect=peer))
    if native:
        from adapters.moodle_gateway import runtime as gateway
        original=gateway.RuntimeNodeClient
        class LowerNative(original):
            def __init__(self,argv,**kwargs):
                assert argv==['node',str(app/'attendance/moodle/gateway/wire_cli.mjs')],argv
                assert 'NODE_OPTIONS' not in kwargs.get('env',{})
                import shutil
                assert Path(shutil.which('node',path=kwargs['env']['PATH'])).resolve()==Path(node).resolve()
                import subprocess
                def observed(argv,**options):
                    completed=subprocess.run(argv,**options)
                    with (Path(sys.argv[5])/'native-process.jsonl').open('a') as log:
                        log.write(json.dumps(dict(command=argv,request=json.loads(options['input']),
                            stdout=completed.stdout,stderr=completed.stderr,actual_exit_code=completed.returncode))+'\n')
                    return completed
                super().__init__([node,native],runner=observed,**kwargs)
        stack.enter_context(patch.object(gateway,'RuntimeNodeClient',LowerNative))
    def trusted_invocation_setup(core):
        from assisthub_core.tools.authority import AuthorityDenied,HostAuthority,HostIdentity
        from adapters.secretary_school.core_port import MoodleCorePort
        from deploy.mimi_cli.invocation_bootstrap import InvocationHost
        assert type(core.tool_authority) is HostAuthority
        # Explicit synthetic host startup, independent of request/model claims.
        # Retain the unbound product default and prove it refuses before native.
        try:
            MoodleCorePort(core,owner='legacy').call('read_moodle',
                dict(object_ref=dict(course_id=41,kind='course_module',object_id=71),freshness='current'))
        except AuthorityDenied:
            pass
        else:
            raise AssertionError('unbound installed Moodle port accepted')
        identity=HostIdentity('legacy','secretary-school','synthetic-account','shared',1)
        capabilities={('school','read_moodle'),('assistant','reschedule_task')}
        invocation=InvocationHost(core,current=lambda:identity,
            permits=lambda candidate,domain,operation: candidate==identity and (domain,operation) in capabilities,
            raw_pairs={})
        # Private fixture transport for the later real IPC task write. This is
        # a host-issued bearer reference, never an environment identity/grant.
        binding=Path(sys.argv[2]).parent/'trusted-invocation.json'
        binding.touch(mode=0o600)
        binding.write_text(json.dumps(dict(reference=invocation.reference)))
        return invocation
    if native:
        raise SystemExit(core_runtime.main(['--config',sys.argv[2]],
            trusted_invocation_setup=trusted_invocation_setup))
    raise SystemExit(core_runtime.main(['--config',sys.argv[2]]))
'''
        env = dict(self.env, **self.runtime_env)
        env['PYTHONPATH'] = os.pathsep.join((str(self.root/'app'), str(self.root/'app/core')))
        command = [sys.executable, '-B', '-c', script, str(self.root/'app'), str(self.runtime_path), str(native or ''), str(node or ''), str(self.logs)]
        process = subprocess.Popen(command, cwd=self.home, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.process = process
        stopped = False
        def stop():
            nonlocal stopped
            if stopped:
                return
            if process.poll() is None:
                process.terminate()
            try:
                stdout, stderr = process.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                stdout, stderr = process.communicate(timeout=5)
                self.fail('owned runtime did not stop: '+stderr)
            (self.logs/'runtime-main.log').write_text('command='+json.dumps(command)+'\n'+stdout+stderr+
                '\nactual_exit_code='+str(process.returncode)+'\n')
            stopped = True
            self.assertEqual(process.returncode, 0, stdout+stderr)
            self.assertIn('INSTALLED_RUNTIME_ORIGINS ', stdout)
        self.stop_runtime = stop
        self.addCleanup(stop)
        deadline = time.monotonic()+10
        while time.monotonic()<deadline:
            if process.poll() is not None:
                stdout, stderr = process.communicate(timeout=2)
                (self.logs/'runtime-startup-failure.log').write_text(stdout+stderr+'\nactual_exit_code='+str(process.returncode)+'\n')
                self.fail('actual installed Student main failed: '+stdout+stderr)
            if Path(self.runtime_config['broker_socket']).exists():
                self.installed_script("from assisthub_core.core_protocol import CoreClient;import sys;assert CoreClient(sys.argv[1]).call('ping',{})", self.runtime_config['core']['host_socket'])
                return
            time.sleep(.02)
        self.fail('actual installed Student main socket timeout')

    def test_actual_installed_main_broker_replay_memory_mail_and_denials(self):
        self.runtime_inputs()
        receipt_before = self.receipt.read_bytes()
        self.start_runtime()
        result = self.installed_script(r'''
import copy,errno,hashlib,json,socket,sys,time
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch
from assisthub_core.core_protocol import CoreClient,CoreError
from assisthub_core import contracts as c
from adapters.secretary_school.broker import BrokerClient
from adapters.secretary_school.turn_auth import TurnSigner
root=Path(sys.argv[1]);config=json.loads((root/'config.json').read_text())
host=CoreClient(config['core']['host_socket']);public=CoreClient(config['core']['socket'])
broker=BrokerClient(config['broker_socket']);signer=TurnSigner(b'x'*32,owner='legacy',chat='chat')
args=dict(admin_selector='admin',kind='admin',subject='Synthetic application')
event=dict(sender='legacy',chat='chat',profile='secretary-school',event_id='create-original',
           text='/student case create admin '+json.dumps(dict(kind='admin',subject='Synthetic application')))
first=broker.call_sync('create_admin_case',args,signer.issue(event,'create_admin_case',args))
assert first['applied'],first
assert broker.call_sync('create_admin_case',args,signer.issue(event,'create_admin_case',args))==first
peer_transport_errors=[]
def denied_broker_call(mode, call):
    try:return call()
    except ValueError:return {'applied':False}
    except OSError as error:
        if mode != 'peer' or error.errno not in (errno.EPIPE, errno.ECONNRESET):
            raise
        peer_transport_errors.append(error.errno)
        return {'applied':False}
def fixture_error(code):
    raise OSError(code, 'synthetic socket error')
for code in (errno.EPIPE, errno.ECONNRESET):
    assert denied_broker_call('peer',lambda:fixture_error(code)) == {'applied':False}
    for other_mode in ('text','tamper','expired','selector'):
        try:denied_broker_call(other_mode,lambda:fixture_error(code))
        except OSError as error:assert error.errno == code
        else:raise AssertionError(('other mode masked socket error',other_mode,code))
try:denied_broker_call('peer',lambda:fixture_error(errno.EACCES))
except OSError as error:assert error.errno == errno.EACCES
else:raise AssertionError('unrelated peer socket error masked')
peer_transport_errors.clear()
original_connect=socket.socket.connect
def delayed_peer_connect(connection,*arguments,**kwargs):
    result=original_connect(connection,*arguments,**kwargs)
    assert (root/'deny-peer').exists()
    time.sleep(.05)  # exercise a real early close before the request write
    return result
for mode in ('text','tamper','expired','peer','selector'):
    e=dict(event,event_id='deny-'+mode)
    a=dict(args)
    if mode=='text':e['text']='quoted request with no actual command'
    if mode=='selector':a['admin_selector']='missing'
    s=TurnSigner(b'x'*32,owner='legacy',chat='chat',clock=(lambda:1)) if mode=='expired' else signer
    credential=s.issue(e,'create_admin_case',a)
    if mode=='tamper':credential['claims']['event']['event_id']='forged'
    if mode=='peer':(root/'deny-peer').touch()
    try:
        context=patch.object(socket.socket,'connect',delayed_peer_connect) if mode=='peer' else nullcontext()
        with context:
            value=denied_broker_call(mode,lambda:broker.call_sync('create_admin_case',a,credential))
    finally:(root/'deny-peer').unlink(missing_ok=True)
    assert not value.get('applied',False),(mode,value)
    if mode=='peer':print('DENIED_PEER_TRANSPORT '+json.dumps(peer_transport_errors))
def denied(function):
    try:function()
    except CoreError:return
    raise AssertionError('IPC authority denial accepted')
credential=signer.issue(dict(event,event_id='public'), 'create_admin_case',args)
denied(lambda:public.service('student_admin','create_admin_case',dict(kind='admin',subject='Public',credential=credential),scope='admin'))
host.memory('upsert_context',dict(subject_key='installed-topic',summary='Installed remembered fact',request_key='remember'),selector='writer')
snapshot=host.memory('get_memory_snapshot',selector='reader');assert 'Installed remembered fact' in json.dumps(snapshot)
for client,op,a,selector in ((host,'upsert_context',dict(subject_key='deny',summary='Denied',request_key='denied'),'reader'),
        (host,'get_context',{},'write-only'),(host,'get_context',{},'unknown'),
        (public,'get_context',{},'reader'),(host,'get_context',{'owner_ref':'foreign'},'reader')):
    denied(lambda:client.memory(op,a,selector=selector))
assert host.memory('get_memory_snapshot',selector='reader')==snapshot
source='account:'+hashlib.sha256(b'person@example.test').hexdigest()+':semantic:synthetic'
receipt=public.ingest(c.make_envelope('gmail',source,'email_semantic',{'text':'Synthetic semantic mail fixture'},'2026-10-09T00:00:00Z'))
basis=host.service('state_interpretation','basis',{'receipt_id':receipt['receipt_id']},scope='mail-reader')
assert basis['observation_ref']['content_hash']==receipt['content_hash']
for client,op,a,scope in ((public,'basis',{'receipt_id':receipt['receipt_id']},'mail-reader'),
        (host,'basis',{'receipt_id':receipt['receipt_id']},'unknown'),
        (host,'basis',{'receipt_id':receipt['receipt_id']},'foreign-mail'),
        (host,'apply',{'receipt_id':receipt['receipt_id'],'expected_versions':[],'effects':[]},'mail-reader')):
    denied(lambda:client.service('state_interpretation',op,a,scope=scope))
print('INSTALLED_MAIN_CONFIRMED '+json.dumps(dict(create=first,mail_basis=basis,memory=snapshot)))
''', self.runtime)
        self.assertIn('INSTALLED_MAIN_CONFIRMED ', result.stdout)
        import sqlite3
        with sqlite3.connect('file:'+str(self.root/'data/core.sqlite3')+'?mode=ro', uri=True) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM cases').fetchone()[0], 1)
            self.assertEqual(conn.execute('SELECT count(*) FROM interpretation_receipts').fetchone()[0], 0)
        self.assertEqual(self.receipt.read_bytes(), receipt_before)

    def test_installed_main_invalid_memory_mail_student_refuse_before_store(self):
        self.runtime_inputs()
        import copy
        original = copy.deepcopy(self.runtime_config)
        # Missing provider/key paths make any accidental progression fail; the
        # real main still performs its existing configured-input preflight first.
        self.runtime_config['provider_env_file'] = str(self.runtime/'absent-provider')
        self.runtime_config['core_turn_key_file'] = str(self.runtime/'absent-key')
        self.save_runtime()
        broken = self.runtime/'broken.json'
        broken.write_text('{broken')
        broken.chmod(0o600)
        command = [sys.executable, '-B', '-m', 'adapters.secretary_school.core_runtime',
            '--config', str(self.runtime_path)]
        for kind in ('memory', 'mail', 'student'):
            env = dict(self.runtime_env)
            if kind == 'memory':
                env['ASSISTHUB_CORE_MEMORY_CONFIG'] = str(broken)
            elif kind == 'mail':
                env['ASSISTHUB_MAIL_BINDINGS_FILE'] = str(broken)
            else:
                self.runtime_config['student_pack']['unexpected'] = True
                self.save_runtime()
            with self.subTest(kind=kind):
                result = self.run_process(command, installed=True, env=env)
                self.assertEqual(result.returncode, 78, result.stdout+result.stderr)
                self.assertFalse(Path(original['core']['db']).exists())
                self.assertFalse(Path(original['broker_socket']).exists())
                self.assertFalse(Path(original['core']['host_socket']).exists())
        self.assertNotIn('absent-provider', result.stderr)
        self.assertNotIn('absent-key', result.stderr)

    def native_inputs(self, mode='complete'):
        """Existing U native transport fixture, now importing only installed code."""
        node = os.environ.get('MIMI_TEST_NODE22')
        self.assertTrue(node and Path(node).is_absolute(), 'explicit verified MIMI_TEST_NODE22 required')
        self.node = Path(node).resolve()
        version = self.run_process([str(self.node), '--version'])
        self.assertEqual(version.returncode, 0, version.stderr)
        self.assertEqual(version.stdout.strip(), 'v22.23.3')
        self.runtime_inputs()
        receipt_before = self.receipt.read_bytes()
        package = self.root/'app/attendance/moodle'
        lock_before = (package/'package-lock.json').read_bytes()
        npm_env = dict(self.env, PATH=str(self.node.parent)+':/usr/bin:/bin',
            npm_config_cache=str(Path(os.environ.get('MIMI_TEST_NPM_CACHE', self.base/'npm-cache')).resolve()),
            npm_config_update_notifier='false', PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD='1')
        if os.environ.get('MIMI_TEST_SKIP_NPM') != '1':
            command = [str(self.node.parent/'npm'), 'ci', '--ignore-scripts', '--no-audit', '--no-fund']
            npm = subprocess.run(command, cwd=package, env=npm_env, stdin=subprocess.DEVNULL,
                capture_output=True, text=True, timeout=90)
            (self.logs/'npm-ci.log').write_text('command='+json.dumps(command)+'\ncwd='+str(package)+'\n'+
                npm.stdout+npm.stderr+'\nactual_exit_code='+str(npm.returncode)+'\n')
            self.assertEqual(npm.returncode, 0, npm.stdout+npm.stderr)
        else:
            (self.logs/'npm-ci.log').write_text('explicit RED control: MIMI_TEST_SKIP_NPM=1; locked dependency provisioning not performed\n')
        self.assertEqual((package/'package-lock.json').read_bytes(), lock_before)
        self.assertEqual(self.receipt.read_bytes(), receipt_before)
        inventory = json.loads(receipt_before)
        self.assertFalse(any('node_modules' in Path(name).parts for name in inventory['files']))
        # Import the real installed entry in a fresh Node process. This traverses
        # cli -> sync_bridge and its relative imports before any fixture runs.
        imported = self.run_process([str(self.node), '--input-type=module', '-e', '''
import assert from 'node:assert/strict';
const entry = await import(process.argv[1]);
assert.equal(typeof entry.handleWireRequest, 'function');
''', (package/'gateway/wire_cli.mjs').as_uri()])
        self.assertEqual(imported.returncode, 0, imported.stdout+imported.stderr)
        seeded = self.installed_script('''
import json,sys
from pathlib import Path
from assisthub_core.store import Store
r=Path(sys.argv[1]);s=Store(r/'data/core.sqlite3',r/'data/blobs')
try:task=s.command('record_task',dict(title='Installed exact CMID deadline',due='2026-10-10',request_key='native:task'))['task']
finally:s.close()
print(json.dumps(task))
''', self.root)
        self.task = json.loads(seeded.stdout)
        self.school_ref = dict(site_ref='synthetic-site', account_ref='synthetic-account', term_ref='T2',
            course_ref=41, kind='course_module', object_id=71, cohort_ref='B')
        self.runtime_config['student_pack']['school_grants'] = {'school':dict(owner_ref='legacy', scope='shared',
            site_ref='synthetic-site', account_ref='synthetic-account', operations=['submit_student_deadline'])}
        self.runtime_config['student_pack']['deadline_bindings'] = [dict(school_selector='school',
            school_ref=self.school_ref, task_id=self.task['task_id'], deadline_authority='lms', authority_task_version=1)]
        self.runtime_config['moodle_gateway'] = dict(owner_ref='legacy', chat_ref='chat',
            site_ref='synthetic-site', account_ref='synthetic-account', delivery_binding=None,
            spool_dir=str(self.runtime/'spool'), limits=dict(max_file_bytes=1048576,
                max_bundle_bytes=8388608, gateway_timeout_s=10))
        (self.runtime/'staging').mkdir(mode=0o700)
        auth = self.runtime/'unused-auth.json'
        auth.write_text('{}');auth.chmod(0o600)
        self.runtime_env.update(PATH=str(self.node.parent)+':/usr/bin:/bin',
            ASSISTHUB_MATERIAL_STAGING_DIR=str(self.runtime/'staging'),
            MOODLE_GATEWAY_AUTH_STATE_REF=str(auth), MOODLE_GATEWAY_BASE_URL='https://moodle.example.test/learning/')
        self.save_runtime()
        self.native_mode = self.runtime/'native-mode'
        self.native_mode.write_text(mode)
        self.native_log = self.logs/'native.jsonl'
        # Only test fixture imports are redirected. Production .mjs sources are
        # installed verbatim; no checkout production modules or resolution hook.
        helper = self.runtime/'fixture-helpers.mjs'
        helper.write_bytes((REPO/'attendance/moodle/gateway/tests/fixtures/transport/helpers.mjs').read_bytes())
        fixture = self.runtime/'fixture-synthetic.mjs'
        fixture.write_text((REPO/'attendance/moodle/gateway/tests/fixtures/cli/synthetic.mjs').read_text()
            .replace("'../../../contracts.mjs'", json.dumps((package/'gateway/contracts.mjs').as_uri()))
            .replace("'../transport/helpers.mjs'", json.dumps(helper.as_uri())))
        entry = self.runtime/'native.mjs'
        entry.write_text(r'''
import {createInterface} from 'node:readline';
import {pathToFileURL} from 'node:url';
import {appendFileSync,readFileSync} from 'node:fs';
globalThis.fetch=async()=>{throw Error('external fetch forbidden');};
const root=ROOT;
const {handleWireRequest}=await import(pathToFileURL(root+'/attendance/moodle/gateway/wire_cli.mjs').href);
const {synthetic}=await import(FIXTURE);
const lines=createInterface({input:process.stdin,crlfDelay:Infinity});let input;
for await(const line of lines){input=JSON.parse(line);break;}lines.close();
const mode=readFileSync(MODE,'utf8');
const local=synthetic({blocked:mode==='partial'});
local.object.html='<div id="region-main"><div class="activity-dates"><strong>Due:</strong> <time datetime="2026-10-15T04:00:00Z">15 October 2026</time></div><p>Verbatim synthetic assignment requirements.</p></div>';
if(mode==='unknown')local.object.html='<div id="region-main"><div class="activity-dates"><strong>Due:</strong> Date not announced</div></div>';
if(mode==='wrong')local.host.account_ref='foreign-account';
local.object.fetched_at=new Date().toISOString();
local.host.exportDir=process.env.MOODLE_GATEWAY_EXPORT_DIR;
const response=await handleWireRequest(input,local.host);
appendFileSync(LOG,JSON.stringify({request:input,response,node_version:process.version,node_arch:process.arch,
    native_entry:root+'/attendance/moodle/gateway/wire_cli.mjs',native_assignment:root+'/attendance/moodle/gateway/assignment.mjs',
    native_content:root+'/attendance/moodle/gateway/content.mjs',calls:local.calls})+'\n',{mode:0o600});
process.stdout.write(JSON.stringify(response)+'\n');
'''.replace('ROOT',json.dumps(str(self.root/'app'))).replace('FIXTURE',json.dumps(fixture.as_uri()))
            .replace('MODE',json.dumps(str(self.native_mode))).replace('LOG',json.dumps(str(self.native_log))))
        self.native_entry = entry
        # This fixture seeds an original DB before the installed host starts.
        self.runtime_env['ASSISTHUB_MEMORY_ADOPT_CURRENT'] = '1'
        self.start_runtime(native=entry, node=self.node)

    def deadline(self, event_id='native-original'):
        result = self.installed_script('''
import json,sys
from pathlib import Path
from adapters.secretary_school.broker import BrokerClient
from adapters.secretary_school.turn_auth import TurnSigner
r=Path(sys.argv[1]);task=sys.argv[2];event_id=sys.argv[3]
a=dict(school_selector='school',task_id=task)
e=dict(sender='legacy',chat='chat',profile='secretary-school',event_id=event_id,text='/student deadline school '+task)
s=TurnSigner(b'x'*32,owner='legacy',chat='chat')
print(json.dumps(BrokerClient(r/'b.sock').call_sync('submit_student_deadline',a,s.issue(e,'submit_student_deadline',a))))
''', self.runtime, self.task['task_id'], event_id)
        return json.loads(result.stdout)

    def read_rows(self, sql, parameters=()):
        import sqlite3
        with sqlite3.connect('file:'+str(self.root/'data/core.sqlite3')+'?mode=ro', uri=True) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(sql, parameters)]

    def native_records(self):
        return [json.loads(line) for line in self.native_log.read_text().splitlines()] if self.native_log.exists() else []

    def test_actual_installed_native_bytes_dates_apply_original_replay_and_unowned_deps(self):
        self.native_inputs()
        result = self.deadline()
        self.assertIs(result['applied'], True, result)
        records = self.native_records()
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record['node_version'], 'v22.23.3')
        expected_arch = os.environ.get('MIMI_TEST_EXPECTED_NODE_ARCH', 'arm64')
        self.assertIn(expected_arch, ('arm64', 'x64'), 'unsupported expected Node architecture')
        self.assertEqual(record['node_arch'], expected_arch)
        for name in ('native_entry','native_assignment','native_content'):
            self.assertTrue(Path(record[name]).is_relative_to(self.root/'app'))
        reference = dict(site_ref='synthetic-site', account_ref='synthetic-account', course_id=41, kind='course_module', object_id=71)
        self.assertEqual(record['request']['params'], dict(object_ref=reference, freshness='current'))
        bundle = record['response']['data']['content']
        self.assertEqual(bundle['assignment_ref'], dict(reference, kind='assignment', object_id=101))
        date = next(part for part in bundle['components'] if part['name']=='dates')['evidence_refs'][0]
        event = self.read_rows("SELECT * FROM source_events WHERE kind='school_observation'")[0]
        observation = json.loads(event['payload_json'])['school_observation']
        self.assertEqual(observation['ref'], self.school_ref)
        self.assertEqual(observation['source_ref'], reference)
        material = observation['material_refs'][0]
        self.assertEqual(material['sha256'], date['sha256'])
        self.assertEqual(material['blob_ref'], 'blob:'+date['sha256'])
        durable = (self.root/'data/blobs'/date['sha256']).read_bytes()
        self.assertEqual(hashlib.sha256(durable).hexdigest(), date['sha256'])
        self.assertIn(b'2026-10-15T04:00:00Z', durable)
        self.assertEqual(self.read_rows('SELECT due_at,version FROM tasks WHERE task_id=?',(self.task['task_id'],)),
            [dict(due_at='2026-10-15T04:00:00+00:00', version=2)])
        self.assertEqual(self.read_rows('SELECT count(*) AS n FROM interpretation_receipts'),[dict(n=1)])
        checkpoint = next((self.runtime/'checkpoints').glob('*.json'))
        original_checkpoint = checkpoint.read_bytes()
        before = self.receipt.read_bytes()
        # A later real IPC task write must survive original successful replay.
        updated = self.installed_script('''
import json,sys
from pathlib import Path
from assisthub_core.core_protocol import CoreClient,CoreError
args=dict(task_id=sys.argv[2],due='2026-10-20',expected_version=2)
try:CoreClient(sys.argv[1]).tool('reschedule_task',args)
except CoreError:pass
else:raise AssertionError('unbound installed task write accepted')
binding=json.loads((Path(sys.argv[1]).parent/'trusted-invocation.json').read_text())
r=CoreClient(sys.argv[1],binding_ref=binding['reference']).tool('reschedule_task',args)
assert r['status']=='ok',r
print(json.dumps(r))
''', self.runtime_config['core']['host_socket'], self.task['task_id'])
        replay = self.deadline()
        self.assertEqual(replay, result)
        self.assertEqual(checkpoint.read_bytes(), original_checkpoint)
        self.assertEqual(len(self.native_records()), 1)
        self.assertEqual(self.read_rows('SELECT due_at,version FROM tasks WHERE task_id=?',(self.task['task_id'],)),
            [dict(due_at='2026-10-20', version=3)])
        self.assertEqual(self.read_rows('SELECT count(*) AS n FROM interpretation_receipts'),[dict(n=1)])
        self.stop_runtime()
        self.assertEqual(self.receipt.read_bytes(), before)
        proof = dict(original=result, replay=replay, native=record, material=material, later_write=json.loads(updated.stdout),
            source_event=event, durable_sha256=hashlib.sha256(durable).hexdigest())
        (self.logs/'confirmed-native.json').write_text(json.dumps(proof,indent=2)+'\n')
        dependency = self.root/'app/attendance/moodle/node_modules/parse5/package.json'
        dependency_bytes = dependency.read_bytes()
        database_bytes = (self.root/'data/core.sqlite3').read_bytes()
        removed = self.run_process([sys.executable, '-B', '-m', 'deploy.mimi_cli', 'uninstall',
            '--root', str(self.root), '--inventory', str(self.receipt)], installed=True)
        self.assertEqual(removed.returncode, 0, removed.stdout+removed.stderr)
        self.assertEqual(dependency.read_bytes(), dependency_bytes)
        self.assertEqual((self.root/'data/core.sqlite3').read_bytes(), database_bytes)
        self.assertEqual((self.root/'data/blobs'/date['sha256']).read_bytes(), durable)
        self.assertEqual(self.receipt.read_bytes(), before)

    def test_actual_installed_native_wrong_identity_and_partial_unknown_coverage_refuse(self):
        self.native_inputs('wrong')
        for mode in ('wrong','partial','unknown'):
            self.native_mode.write_text(mode)
            with self.subTest(mode=mode):
                result = self.deadline(event_id='denied-'+mode)
                self.assertFalse(result.get('applied',False), result)
                self.assertEqual(self.read_rows('SELECT due_at,version FROM tasks WHERE task_id=?',(self.task['task_id'],)),
                    [dict(due_at='2026-10-10',version=1)])
                self.assertEqual(self.read_rows('SELECT count(*) AS n FROM interpretation_receipts'), [dict(n=0)])
                self.assertEqual(self.read_rows("SELECT count(*) AS n FROM source_events WHERE kind='school_observation'"), [dict(n=0)])
                self.assertEqual(list((self.runtime/'checkpoints').glob('*.json')), [])
        self.assertEqual(len(self.native_records()), 3)
        self.assertTrue(all(r['node_version']=='v22.23.3' for r in self.native_records()))
