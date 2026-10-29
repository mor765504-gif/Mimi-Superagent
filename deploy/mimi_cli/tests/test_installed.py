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
from assisthub_core.core_protocol import ENTERPRISE_HOST_OPS, OPS
from assisthub_core.service_host import HOST_ONLY_OPS, SERVICE_OPS
assert ENTERPRISE_HOST_OPS == ('enterprise_finance', 'enterprise_meetings', 'enterprise_access')
assert set(ENTERPRISE_HOST_OPS) <= set(OPS) & set(HOST_ONLY_OPS) & set(SERVICE_OPS)
for domain in ENTERPRISE_HOST_OPS:
    for client, expected in ((public, 'SERVICE_REJECTED'), (host, 'SERVICE_UNAVAILABLE')):
        try:
            client.call(domain, {})
        except CoreError as exc:
            assert exc.code == expected, (domain, exc.code, expected)
        else:
            raise AssertionError('unconfigured enterprise domain unexpectedly available: '+domain)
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
        # Literal payload members: additions/removals must be reviewed explicitly.
        # Student closure: 171 existing members + B07 ICS + B11 manual preset.
        app_members=(
            # STUDENT_FILES (173)
            'adapters/__init__.py',
            'adapters/capability_contracts/__init__.py',
            'adapters/capability_contracts/mapping.py',
            'adapters/capability_contracts/models.py',
            'adapters/ebook_acquire/__init__.py',
            'adapters/ebook_acquire/contracts.py',
            'adapters/flight_compare/__init__.py',
            'adapters/flight_compare/intelligence.py',
            'adapters/flight_compare/promotions.py',
            'adapters/flight_compare/providers/__init__.py',
            'adapters/flight_compare/providers/base.py',
            'adapters/google_sources/__init__.py',
            'adapters/google_sources/mail_processing.py',
            'adapters/intelligence/__init__.py',
            'adapters/intelligence/agy_client.py',
            'adapters/intelligence/azure_client.py',
            'adapters/intelligence/client.py',
            'adapters/intelligence/codex_client.py',
            'adapters/intelligence/contracts.py',
            'adapters/intelligence/evidence.py',
            'adapters/intelligence/openrouter_client.py',
            'adapters/intelligence/policy.py',
            'adapters/intelligence/ports.py',
            'adapters/intelligence/runner.py',
            'adapters/intelligence/usage.py',
            'adapters/moodle_gateway/__init__.py',
            'adapters/moodle_gateway/contract.py',
            'adapters/moodle_gateway/lark_transport.py',
            'adapters/moodle_gateway/limits.py',
            'adapters/moodle_gateway/mcp_server.py',
            'adapters/moodle_gateway/node_client.py',
            'adapters/moodle_gateway/packager.py',
            'adapters/moodle_gateway/ports.py',
            'adapters/moodle_gateway/runtime.py',
            'adapters/moodle_gateway/service.py',
            'adapters/p34_host/__init__.py',
            'adapters/p34_host/documents.py',
            'adapters/p34_host/http.py',
            'adapters/p34_host/private.py',
            'adapters/public_research/__init__.py',
            'adapters/public_research/contracts.py',
            'adapters/public_research/evidence.py',
            'adapters/public_research/intelligence.py',
            'adapters/public_research/web.py',
            'adapters/resources/__init__.py',
            'adapters/resources/download.py',
            'adapters/resources/epub_verify.py',
            'adapters/resources/pdf_verify.py',
            'adapters/resources/safe_paths.py',
            'adapters/secretary_school/__init__.py',
            'adapters/secretary_school/admin_cases.py',
            'adapters/secretary_school/broker.py',
            'adapters/secretary_school/core_port.py',
            'adapters/secretary_school/core_runtime.py',
            'adapters/secretary_school/deadline_mapping.py',
            'adapters/secretary_school/discovery.py',
            'adapters/secretary_school/identity.py',
            'adapters/secretary_school/ics_provider.py',  # B07 ICS payload entry.
            'adapters/secretary_school/manual_provider.py',  # B11 manual-provider preset.
            'adapters/secretary_school/mcp_server.py',
            'adapters/secretary_school/notes.py',
            'adapters/secretary_school/preflight.py',
            'adapters/secretary_school/provider.py',
            'adapters/secretary_school/publisher.py',
            'adapters/secretary_school/reader.py',
            'adapters/secretary_school/runtime.py',
            'adapters/secretary_school/school_commands.py',
            'adapters/secretary_school/service.py',
            'adapters/secretary_school/skills.py',
            'adapters/secretary_school/turn_auth.py',
            'adapters/spool/__init__.py',
            'adapters/spool/spool.py',
            'attendance/moodle/gateway/assignment.mjs',
            'attendance/moodle/gateway/catalog.mjs',
            'attendance/moodle/gateway/changes.mjs',
            'attendance/moodle/gateway/cli.mjs',
            'attendance/moodle/gateway/content.mjs',
            'attendance/moodle/gateway/contracts.mjs',
            'attendance/moodle/gateway/cookie_jar.mjs',
            'attendance/moodle/gateway/files.mjs',
            'attendance/moodle/gateway/transport.mjs',
            'attendance/moodle/gateway/wire_cli.mjs',
            'core/assisthub_core/__init__.py',
            'core/assisthub_core/actions.py',
            'core/assisthub_core/admin_cases.py',
            'core/assisthub_core/brief_revision.py',
            'core/assisthub_core/case_persistence.py',
            'core/assisthub_core/cases.py',
            'core/assisthub_core/context.py',
            'core/assisthub_core/contracts.py',
            'core/assisthub_core/core_protocol.py',
            'core/assisthub_core/day_plans.py',
            'core/assisthub_core/events.py',
            'core/assisthub_core/interpretation.py',
            'core/assisthub_core/jobs.py',
            'core/assisthub_core/learning/__init__.py',
            'core/assisthub_core/learning/contracts.py',
            'core/assisthub_core/learning/repository.py',
            'core/assisthub_core/learning/service.py',
            'core/assisthub_core/memory_service.py',
            'core/assisthub_core/material_authority.py',
            'core/assisthub_core/p34.py',
            'core/assisthub_core/plan_patch.py',
            'core/assisthub_core/planner_state.py',
            'core/assisthub_core/projections.py',
            'core/assisthub_core/reconcile.py',
            'core/assisthub_core/research/__init__.py',
            'core/assisthub_core/research/repository.py',
            'core/assisthub_core/research/service.py',
            'core/assisthub_core/resources/__init__.py',
            'core/assisthub_core/resources/repository.py',
            'core/assisthub_core/resources/service.py',
            'core/assisthub_core/scheduling.py',
            'core/assisthub_core/server.py',
            'core/assisthub_core/service_host.py',
            'core/assisthub_core/skills_release/__init__.py',
            'core/assisthub_core/skills_release/runtime.py',
            'core/assisthub_core/skills_release/service.py',
            'core/assisthub_core/store.py',
            'core/assisthub_core/subscriptions/__init__.py',
            'core/assisthub_core/subscriptions/contracts.py',
            'core/assisthub_core/subscriptions/host.py',
            'core/assisthub_core/subscriptions/reminders.py',
            'core/assisthub_core/subscriptions/repository.py',
            'core/assisthub_core/subscriptions/service.py',
            'core/assisthub_core/subscriptions/tools.py',
            'core/assisthub_core/subscriptions/worker.py',
            'core/assisthub_core/tasks.py',
            'core/assisthub_core/tools/__init__.py',
            'core/assisthub_core/tools/attendance.py',
            'core/assisthub_core/tools/brief.py',
            'core/assisthub_core/tools/email_thread.py',
            'core/assisthub_core/tools/moodle_assignments.py',
            'core/assisthub_core/tools/moodle_gateway.py',
            'core/assisthub_core/tools/registry.py',
            'core/assisthub_core/tools/source_health.py',
            'core/assisthub_core/tools/system_overview.py',
            'core/assisthub_core/travel/__init__.py',
            'core/assisthub_core/travel/contracts.py',
            'core/assisthub_core/travel/pricing.py',
            'core/assisthub_core/travel/promotion_service.py',
            'core/assisthub_core/travel/ranking.py',
            'core/assisthub_core/travel/repository.py',
            'core/assisthub_core/travel/service.py',
            'core/assisthub_core/usage/__init__.py',
            'core/assisthub_core/usage/ledger.py',
            'core/assisthub_core/usage/pricing.py',
            'core/assisthub_core/usage/query.py',
            'core/assisthub_core/waiting.py',
            'core/assisthub_core/schema_v1.sql',
            'core/assisthub_core/schema_v2.sql',
            'core/assisthub_core/schema_v3.sql',
            'core/assisthub_core/schema_v4.sql',
            'core/assisthub_core/schema_v5.sql',
            'core/assisthub_core/schema_v6.sql',
            'core/assisthub_core/schema_v7.sql',
            'core/assisthub_core/schema_v8.sql',
            'core/assisthub_core/schema_v9.sql',
            'core/assisthub_core/schema_v10.sql',
            'core/assisthub_core/schema_v11.sql',
            'core/assisthub_core/schema_v12.sql',
            'core/assisthub_core/schema_v13.sql',
            'core/assisthub_core/schema_v14.sql',
            'core/assisthub_core/schema_v15.sql',
            'core/assisthub_core/schema_v16.sql',
            'core/assisthub_core/schema_v17.sql',
            'core/assisthub_core/schema_v18.sql',
            'core/assisthub_core/schema_v19.sql',
            'core/assisthub_core/travel/airport_timezones.json',
            'core/assisthub_core/travel/AIRPORT_DATA_LICENSE.txt',
            'attendance/moodle/package.json',
            'attendance/moodle/package-lock.json',
            'adapters/secretary_school/requirements.txt',
            # FOUNDATION_CORE_FILES (10)
            'core/assisthub_core/manual_authority.py',
            'core/assisthub_core/backup.py',
            'core/assisthub_core/reconcile_assess.py',
            'core/assisthub_core/reconcile_replay.py',
            'core/assisthub_core/subscriptions/extraction.py',
            'core/assisthub_core/tools/feishu.py',
            'core/assisthub_core/tools/mcp_server.py',
            'core/assisthub_core/usage/deepseek_adapter.py',
            'core/assisthub_core/usage/hooks.py',
            'core/assisthub_core/usage/normalize.py',
            # LARK_STATUS_FILES (9)
            'adapters/lark_status/__init__.py',
            'adapters/lark_status/__main__.py',
            'adapters/lark_status/cli.py',
            'adapters/lark_status/state.py',
            'adapters/lark_status/lark.py',
            'adapters/lark_status/brief.py',
            'adapters/lark_status/card.py',
            'adapters/lark_status/views.py',
            'adapters/lark_status/wecom_markdown.py',
            # Shared notification closure merged from main (7).
            'adapters/notify/__init__.py',
            'adapters/notify/factory.py',
            'adapters/notify/lark.py',
            'adapters/notify/outbox.py',
            'adapters/notify/receipts.py',
            'adapters/notify/webhook.py',
            'deploy/hermes/wecom_cards.py',
            # DISTRIBUTION_FILES B15 Hermes entries (5)
            'deploy/hermes/plugins/school_ingress/__init__.py',
            'deploy/hermes/plugins/school_ingress/plugin.yaml',
            'deploy/hermes/patch_hermes_student_identity.py',
            'deploy/hermes/patch_hermes_school_stop.py',
            'deploy/hermes/patch_hermes_material_authority.py',
            # School input closure (24); manual_provider is already in STUDENT_FILES.
            'adapters/share_intake/__init__.py',
            'adapters/share_intake/manual_selection.py',
            'adapters/share_intake/core_manual_consumer.py',
            'adapters/secretary_school/native_authority.py',
            'core/assisthub_core/processing_authority.py',
            'core/assisthub_core/material_derivations.py',
            'adapters/secretary_school/manual_consumer.py',
            'adapters/secretary_school/manual_port.py',
            'adapters/secretary_school/document_consumer.py',
            'adapters/secretary_school/document_port.py',
            'adapters/multimodal/__init__.py',
            'adapters/multimodal/intake.py',
            'adapters/multimodal/documents.py',
            'adapters/multimodal/production.py',
            'adapters/multimodal/providers/__init__.py',
            'adapters/multimodal/providers/bailian.py',
            'adapters/multimodal/service.py',
            'adapters/link_intake/__init__.py',
            'adapters/link_intake/contracts.py',
            'adapters/link_intake/errors.py',
            'adapters/link_intake/fetch.py',
            'adapters/link_intake/host.py',
            'adapters/link_intake/locators.py',
            'adapters/link_intake/retention.py',
            'adapters/link_intake/service.py',
            # Current registered Core lifecycle dependencies (Student pins unchanged).
            'core/assisthub_core/ui26_task_restore.py',
            'core/assisthub_core/schema_v20.sql',
            'core/assisthub_core/schema_v21.sql',
            'core/assisthub_core/schema_v22.sql',
            'core/assisthub_core/schema_v23.sql',
            'core/assisthub_core/schema_v24.sql',
            'core/assisthub_core/schema_v25.sql',
            'core/assisthub_core/schema_v26.sql',
            'core/assisthub_core/schema_v27.sql',
            'core/assisthub_core/schema_v28.sql',
            'core/assisthub_core/schema_v29.sql',
            'core/assisthub_core/schema_v30.sql',
            'core/assisthub_core/schema_v31.sql',
            'core/assisthub_core/schema_v32.sql',
            'core/assisthub_core/schema_v33.sql',
            'core/assisthub_core/schema_v34.sql',
            'core/assisthub_core/schema_v35.sql',
            'core/assisthub_core/schema_v36.sql',
            'core/assisthub_core/schema_v37.sql',
            # CLI_FILES (11)
            'deploy/mimi_cli/__init__.py',
            'deploy/mimi_cli/__main__.py',
            'deploy/mimi_cli/config.py',
            'deploy/mimi_cli/doctor.py',
            'deploy/mimi_cli/install.py',
            'deploy/mimi_cli/status.py',
            'deploy/mimi_cli/payload.py',
            'deploy/mimi_cli/uninstall.py',
            'deploy/mimi_cli/update.py',
            'deploy/mimi_cli/recovery.py',
            'deploy/mimi_cli/capabilities.py',
            # PLUGIN_FILES memory source copies (4)
            'deploy/hermes/plugins/mimi_memory/__init__.py',
            'deploy/hermes/plugins/mimi_memory/core_port.py',
            'deploy/hermes/plugins/mimi_memory/provider.py',
            'deploy/hermes/plugins/mimi_memory/plugin.yaml',
        )
        expected={self.root/'app'/name:REPO/name for name in app_members}
        profile_members=(
            ('mimi_memory','__init__.py'),
            ('mimi_memory','core_port.py'),
            ('mimi_memory','provider.py'),
            ('mimi_memory','plugin.yaml'),
            # payload() copies the B07 school_ingress distribution plugin to the profile.
            ('school_ingress','__init__.py'),
            ('school_ingress','plugin.yaml'),
        )
        for plugin,name in profile_members:
            expected[self.root/'profiles/synthetic/plugins'/plugin/name]=REPO/'deploy/hermes/plugins'/plugin/name
        for target,source in expected.items():
            self.assertTrue(target.is_file(),str(target))
            self.assertEqual(target.read_bytes(),source.read_bytes(),str(target))
        actual={p for base in (self.root/'app',self.root/'profiles/synthetic/plugins')
                for p in base.rglob('*') if p.is_file() and not p.name.startswith('.')}
        self.assertEqual(actual,set(expected))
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
