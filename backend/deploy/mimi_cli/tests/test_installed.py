"""Local installed consumer probes. No constructor/provider/factory/validator patching."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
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
assert ENTERPRISE_HOST_OPS == ('enterprise_finance', 'enterprise_meetings', 'enterprise_access', 'enterprise_cases')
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
        # Student closure includes the native gateway's five relative dependencies.
        app_members=(
            # STUDENT_FILES (178)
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
            'attendance/moodle/assignment_titles.mjs',
            'attendance/moodle/attendance_helpers.mjs',
            'attendance/moodle/calendar.mjs',
            'attendance/moodle/gateway/assignment.mjs',
            'attendance/moodle/gateway/catalog.mjs',
            'attendance/moodle/gateway/changes.mjs',
            'attendance/moodle/gateway/cli.mjs',
            'attendance/moodle/gateway/content.mjs',
            'attendance/moodle/gateway/contracts.mjs',
            'attendance/moodle/gateway/cookie_jar.mjs',
            'attendance/moodle/gateway/files.mjs',
            'attendance/moodle/gateway/sync_bridge.mjs',
            'attendance/moodle/gateway/transport.mjs',
            'attendance/moodle/gateway/wire_cli.mjs',
            'attendance/moodle/lean_mapping.mjs',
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
            'core/assisthub_core/tools/authority.py',
            'deploy/mimi_cli/invocation_authority.py',
            'deploy/mimi_cli/native_mcp_authority.py',
            'deploy/mimi_cli/invocation_bootstrap.py',
            'deploy/mimi_cli/bound_mcp.py',
            'deploy/mimi_cli/native_attach.py',
            'deploy/mimi_cli/native_turn_entry.py',
            'deploy/mimi_cli/native_prepare.py',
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
            'core/assisthub_core/schedule_reminders.py',
            'core/assisthub_core/schedule_admission.py',
            'core/assisthub_core/schedule_notification.py',
            'core/assisthub_core/schedule_worker.py',
            'adapters/grounding/__init__.py',
            'adapters/grounding/calendar_port.py',
            'adapters/grounding/mcp_server.py',
            'adapters/grounding/time_tools.py',
            'adapters/multimodal/asr.py',
            'adapters/multimodal/asr_coverage.py',
            'adapters/multimodal/asr_filetrans_coverage.py',
            'adapters/multimodal/delegated_sender.py',
            'adapters/multimodal/guard_port.py',
            'adapters/multimodal/host.py',
            'adapters/multimodal/job_store.py',
            'adapters/multimodal/jobs.py',
            'adapters/multimodal/mcp_server.py',
            'adapters/multimodal/media.py',
            'adapters/multimodal/pdf_ocr.py',
            'adapters/multimodal/vision.py',
            'adapters/secretary_school/delegated_completion.py',
            'adapters/secretary_school/native_selection.py',
            'core/assisthub_core/asr_completion.py',
            'core/assisthub_core/enterprise_meetings/asr_bridge.py',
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
            'core/assisthub_core/schema_v38.sql',
            'core/assisthub_core/schema_v39.sql',
            'core/assisthub_core/schema_v40.sql',
            'core/assisthub_core/schema_v41.sql',
            'core/assisthub_core/schema_v42.sql',
            'core/assisthub_core/ui26_profiles.py',
            'deploy/mimi_cli/enterprise_service.py',
            'deploy/mimi_cli/case_host.py',
            'core/assisthub_core/chat_feedback.py',
            'core/assisthub_core/feed_state.py',
            'core/assisthub_core/goals.py',
            'core/assisthub_core/groups.py',
            'core/assisthub_core/preferences.py',
            'core/assisthub_core/ui26_routines.py',
            'core/assisthub_core/enterprise_finance/parsing.py',
            'deploy/mimi_cli/ui26_host.py',
            'deploy/mimi_cli/ui26_connections.py',
            'deploy/mimi_cli/ui26_native_material.py',
            'deploy/mimi_cli/mimi_enterprise.py',
            'deploy/mimi_cli/mimi_enterprise_source.py',
            'deploy/mimi_cli/mimi_enterprise_ownership.py',
            'deploy/mimi_cli/mimi_enterprise_finance.py',
            'deploy/mimi_cli/finance_first_import.py',
            'deploy/mimi_cli/finance_import_factory.py',
            'deploy/mimi_cli/native_import_approval.py',
            'deploy/mimi_cli/ui26_finance_approval.py',
            'deploy/mimi_cli/ui26_finance_action_journal.py',
            'deploy/hermes/ui26_actions.py',
            'deploy/hermes/ui26_blocks.py',
            'adapters/enterprise_finance/pdf_parser.py',
            'adapters/multimodal/ui26_materials.py',
            'core/assisthub_core/enterprise_finance/answers.py',
            'core/assisthub_core/enterprise_finance/exports.py',
            'core/assisthub_core/enterprise_finance/jobs.py',
            'core/assisthub_core/enterprise_finance/repository.py',
            'core/assisthub_core/enterprise_finance/revisions.py',
            'core/assisthub_core/enterprise_meetings/transcript.py',
            'core/assisthub_core/enterprise_meetings/transcript_repository.py',
            'core/assisthub_core/notification_delivery.py',
            'core/assisthub_core/enterprise_auth/grants.py',
            'core/assisthub_core/enterprise_auth/policy.py',
            'deploy/mimi_cli/enterprise_binding.py',
            'deploy/mimi_cli/enterprise_native_context.py',
            'adapters/notify/ui26_notifications.py',
            'adapters/ui26_connections.py',
            'deploy/hermes/plugins/wecom_outbox/ui26_read_model.py',
            'deploy/hermes/plugins/wecom_outbox/__init__.py',
            'deploy/hermes/plugins/wecom_outbox/consumer.py',
            'adapters/share_intake/cache.py',
            'adapters/share_intake/delivery_recovery.py',
            'adapters/share_intake/release_authority.py',
            'adapters/share_intake/signer.py',
            # Existing UI26/native closure and Mimi-owned runtime.
            'adapters/ai_daily/__init__.py',
            'adapters/ai_daily/feed.py',
            'adapters/ai_daily/mcp_server.py',
            'adapters/ai_daily/ui26_feed.py',
            'core/assisthub_core/ui26_native_turn_transport.py',
            'deploy/hermes/patch_hermes_approval.py',
            'deploy/hermes/patch_hermes_memory_prompt.py',
            'deploy/hermes/patch_hermes_orchestration_input.py',
            'deploy/hermes/patch_hermes_orchestration_native.py',
            'deploy/hermes/patch_hermes_ui26_native_turn.py',
            'deploy/hermes/plugins/mimi_orchestration/__init__.py',
            'deploy/hermes/plugins/mimi_orchestration/contracts.py',
            'deploy/hermes/plugins/mimi_orchestration/gateway.py',
            'deploy/hermes/plugins/mimi_orchestration/input_adapter.py',
            'deploy/hermes/plugins/mimi_orchestration/approval_runtime.py',
            'deploy/hermes/plugins/mimi_orchestration/native_bridge.py',
            'deploy/hermes/plugins/mimi_orchestration/native_executor.py',
            'deploy/hermes/plugins/mimi_orchestration/execution_port.py',
            'deploy/hermes/plugins/mimi_orchestration/executor_router.py',
            'deploy/hermes/plugins/mimi_orchestration/process_bridge.py',
            'deploy/hermes/plugins/mimi_orchestration/inference_port.py',
            'deploy/hermes/plugins/mimi_orchestration/oar_adapter.py',
            'deploy/mimi_cli/mimi_execution.py',
            'deploy/hermes/plugins/mimi_orchestration/plugin.yaml',
            'deploy/hermes/plugins/mimi_orchestration/runtime.py',
            'deploy/hermes/plugins/mimi_orchestration/schema.py',
            'deploy/hermes/plugins/mimi_orchestration/store.py',
            'deploy/hermes/plugins/mimi_search_strategy/__init__.py',
            'deploy/hermes/plugins/mimi_search_strategy/plugin.yaml',
            'deploy/hermes/plugins/mimi_search_strategy/policy.md',
            'deploy/hermes/plugins/mimi_search_strategy/source_guides.json',
            'deploy/hermes/ui26_connections_bridge.py',
            'deploy/hermes/ui26_message_identity.py',
            'deploy/hermes/ui26_native_turn.py',
            'deploy/hermes/ui26_routines.py',
            'deploy/hermes/ui26_routines_hook.py',
            'deploy/mimi_cli/mimi_harness.py',
            'deploy/mimi_cli/mimi_kernel.py',
            'deploy/mimi_cli/mimi_onboarding.py',
            'deploy/mimi_cli/mimi_product_runtime.py',
            'deploy/mimi_cli/mimi_setup_web.py',
            'deploy/mimi_cli/mimi_progress.py',
            'deploy/mimi_cli/mimi_registry_features.py',
            'adapters/share_intake/article_runtime.py',
            'adapters/share_intake/av_content.py',
            'adapters/share_intake/content_export.py',
            'adapters/share_intake/douyin_host.py',
            'adapters/share_intake/extractor.py',
            'adapters/share_intake/original_adopter.py',
            'adapters/share_intake/public_input.py',
            'deploy/mimi_cli/mimi_inbox_features.py',
            'deploy/mimi_cli/mimi_inbox_tasks.py',
            'deploy/mimi_cli/mimi_inbox_sources.py',
            'deploy/mimi_cli/mimi_asr_features.py',
            'deploy/mimi_cli/mimi_link_features.py',
            'deploy/mimi_cli/mimi_org_actual_features.py',
            'deploy/mimi_cli/mimi_org_native_observations.py',
            'deploy/mimi_cli/mimi_media_features.py',
            'deploy/mimi_cli/ui26_asr_authority.py',
            'adapters/multimodal/ui26_asr.py',
            'core/assisthub_core/ui26_material_authority.py',
            'deploy/mimi_cli/mimi_monitor_features.py',
            'deploy/mimi_cli/mimi_workshop.py',
            'deploy/mimi_cli/mimi_workshop_acceptance.py',
            'deploy/mimi_cli/mimi_workshop_delivery.py',
            'deploy/mimi_cli/mimi_workshop_flags.py',
            'deploy/mimi_cli/native_browser_bridge.py',
            'engineering/parallel_control/__init__.py',
            'engineering/parallel_control/authority.py',
            'engineering/parallel_control/capacity.py',
            'engineering/parallel_control/context.py',
            'engineering/parallel_control/contracts.py',
            'engineering/parallel_control/effects.py',
            'engineering/parallel_control/evaluator.py',
            'engineering/parallel_control/evidence.py',
            'engineering/parallel_control/integration.py',
            'engineering/parallel_control/metrics.py',
            'engineering/parallel_control/monitor.py',
            'engineering/parallel_control/probe.py',
            'engineering/parallel_control/scheduler.py',
            'engineering/parallel_control/service.py',
            'engineering/parallel_control/store.py',
            'engineering/parallel_control/succession.py',
            'engineering/parallel_control/supervisor.py',
            'engineering/parallel_control/target_guard.py',
            'engineering/parallel_control/ui26_org_actual.py',
            'engineering/parallel_control/ui26_workshop_deliver.py',
            'engineering/parallel_control/schema.sql',
            'deploy/mimi_cli/mimi_context_features.py',
            'deploy/mimi_cli/mimi_routine_features.py',
            'deploy/hermes/persona/build.py',
            'deploy/org_sync/templates/card.json',
            'deploy/org_sync/templates/profiles.json',
            'deploy/org_sync/templates/runtime.yaml',
            'deploy/hermes/plugins/mimi_tavern/planner.py',
            'deploy/hermes/plugins/mimi_tavern/compiler.py',
            'deploy/hermes/plugins/mimi_tavern/__init__.py',
            'deploy/hermes/plugins/mimi_tavern/runtime.py',
            'deploy/hermes/plugins/mimi_tavern/card.py',
            'deploy/hermes/plugins/mimi_tavern/engine.py',
            'deploy/hermes/plugins/mimi_tavern/state.py',
            'deploy/hermes/plugins/mimi_tavern/lorebook.py',
            'deploy/hermes/plugins/mimi_tavern/expression.py',
            'deploy/hermes/plugins/mimi_tavern/interaction.py',
            'deploy/hermes/plugins/mimi_tavern/memory_port.py',
            'deploy/hermes/privacy_gateway/__init__.py',
            'deploy/hermes/privacy_gateway/adapters.py',
            'deploy/hermes/privacy_gateway/gateway.py',
            'deploy/hermes/privacy_gateway/seam01.py',
            'deploy/hermes/plugins/mimi_capabilities/plugin.yaml',
            'deploy/hermes/plugins/mimi_capabilities/policy.py',
            'deploy/hermes/plugins/mimi_capabilities/__init__.py',
            'deploy/hermes/plugins/mimi_capabilities/README.md',
            'deploy/hermes/plugins/mimi_search_strategy/README.md',
            'deploy/hermes/plugins/mimi_orchestration/README.md',
            'deploy/mimi_cli/mimi_maintenance.py',
            'deploy/mimi_cli/mimi_personal_features.py',
            'deploy/mimi_cli/mimi_connection_config.py',
            'deploy/mimi_cli/mimi_calendar_features.py',
            'adapters/gcal_projection/auth.py',
            'adapters/gcal_projection/cli.py',
            'deploy/mimi_cli/mimi_collaboration_features.py',
            'core/assisthub_core/enterprise_meetings/actions.py',
            'core/assisthub_core/enterprise_meetings/action_repository.py',
            'core/assisthub_core/enterprise_meetings/minutes.py',
            'core/assisthub_core/enterprise_meetings/minutes_repository.py',
            'deploy/mimi_cli/mimi_meeting_runtime.py',
            'deploy/mimi_cli/mimi_finance_language.py',
            'core/assisthub_core/ui26_owned_socket_recovery.py',
            'core/assisthub_core/enterprise_contracts.py',
            'adapters/browser_runtime/engine.py',
            'adapters/browser_runtime/host.py',
            'adapters/browser_runtime/takeover.py',
            'deploy/mimi_cli/ui26_profile_transport.py',
            'deploy/hermes/ui26_gu_injection.py',
            'adapters/capability_contracts/ui26_dispatch.py',
            'adapters/gcal_projection/__init__.py',
            'adapters/gcal_projection/google.py',
            'adapters/gcal_projection/projection.py',
            # Reviewed final link, material and rating payload members.
            'adapters/link_intake/README.md',
            'adapters/link_intake/auxiliary_capture.py',
            'adapters/link_intake/bilibili_auxiliary.py',
            'adapters/link_intake/bilibili_opus.py',
            'adapters/link_intake/completeness.py',
            'adapters/link_intake/douyin_backend.py',
            'adapters/link_intake/douyin_signing.py',
            'adapters/link_intake/instagram_content.py',
            'adapters/link_intake/media_backend.py',
            'adapters/link_intake/media_validate.py',
            'adapters/link_intake/ports.py',
            'adapters/link_intake/providers/__init__.py',
            'adapters/link_intake/providers/bilibili.py',
            'adapters/link_intake/providers/chatgpt.py',
            'adapters/link_intake/providers/claude.py',
            'adapters/link_intake/providers/claude_artifact.py',
            'adapters/link_intake/providers/douyin.py',
            'adapters/link_intake/providers/gemini.py',
            'adapters/link_intake/providers/generic_html.py',
            'adapters/link_intake/providers/instagram.py',
            'adapters/link_intake/providers/reddit.py',
            'adapters/link_intake/providers/tiktok.py',
            'adapters/link_intake/providers/wechat.py',
            'adapters/link_intake/providers/x.py',
            'adapters/link_intake/providers/xiaohongshu.py',
            'adapters/link_intake/providers/youtube.py',
            'adapters/link_intake/reddit_content.py',
            'adapters/link_intake/requirements-content.txt',
            'adapters/link_intake/requirements-douyin.txt',
            'adapters/link_intake/requirements-media.txt',
            'adapters/link_intake/tiktok_media.py',
            'adapters/link_intake/vendor/bilibili_opus/LICENSE',
            'adapters/link_intake/vendor/bilibili_opus/NOTICE',
            'adapters/link_intake/vendor/bilibili_opus/OpusFetcher.Paragraph.cs',
            'adapters/link_intake/vendor/bilibili_opus/OpusFetcher.Parse.cs',
            'adapters/link_intake/vendor/bilibili_opus/OpusMarkdownRenderer.cs',
            'adapters/link_intake/vendor/douyin/LICENSE',
            'adapters/link_intake/vendor/douyin/NOTICE',
            'adapters/link_intake/vendor/douyin/__init__.py',
            'adapters/link_intake/vendor/douyin/abogus.py',
            'adapters/link_intake/vendor/douyin/sm3.py',
            'adapters/link_intake/vendor/douyin/websign.py',
            'adapters/link_intake/vendor/reddit/LICENSE',
            'adapters/link_intake/vendor/reddit/NOTICE.md',
            'adapters/link_intake/vendor/reddit/driver.py',
            'adapters/link_intake/vendor/reddit/gallery.py',
            'adapters/link_intake/vendor/wechat/NOTICE.md',
            'adapters/link_intake/vendor/wechat/html2text/AUTHORS.rst',
            'adapters/link_intake/vendor/wechat/html2text/COPYING',
            'adapters/link_intake/vendor/wechat/html2text/__init__.py',
            'adapters/link_intake/vendor/wechat/html2text/_typing.py',
            'adapters/link_intake/vendor/wechat/html2text/_version.py',
            'adapters/link_intake/vendor/wechat/html2text/config.py',
            'adapters/link_intake/vendor/wechat/html2text/elements.py',
            'adapters/link_intake/vendor/wechat/html2text/utils.py',
            'adapters/link_intake/vendor/x/LICENSE.md',
            'adapters/link_intake/vendor/x/NOTICE.md',
            'adapters/link_intake/vendor/x/article.mjs',
            'adapters/link_intake/vendor/x/article.ts',
            'adapters/link_intake/vendor/x/build_renderer.mjs',
            'adapters/link_intake/vendor/x/constants.mjs',
            'adapters/link_intake/vendor/x/driver.mjs',
            'adapters/link_intake/vendor/x/utils.mjs',
            'adapters/link_intake/vendor/x/utils.ts',
            'adapters/link_intake/vendor/xhs/LICENSE',
            'adapters/link_intake/vendor/xhs/NOTICE.md',
            'adapters/link_intake/vendor/xhs/image.py',
            'adapters/link_intake/vendor/xhs/namespace.py',
            'adapters/link_intake/vendor/xhs/url.py',
            'adapters/link_intake/vendor/xhs/video.py',
            'adapters/link_intake/wechat_content.py',
            'adapters/link_intake/x_content.py',
            'adapters/link_intake/xhs_backend.py',
            'adapters/link_intake/youtube_auxiliary.py',
            'adapters/share_intake/cards.py',
            'adapters/share_intake/document_deriver.py',
            'adapters/share_intake/link_host.py',
            'deploy/hermes/ui26_rating.py',
            # Context and approved skill runtime additions.
            'deploy/mimi_cli/mimi_skill_features.py',
            'deploy/hermes/plugins/mimi_skills/__init__.py',
            'deploy/hermes/plugins/mimi_skills/plugin.yaml',
            'deploy/hermes/plugins/mimi_skills/README.md',
            # CLI_FILES (15)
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
            'deploy/mimi_cli/backend_ops.py',
            'deploy/mimi_cli/console.py',
            'deploy/mimi_cli/chat_cli.py',
            'deploy/mimi_cli/hosted_metering.py',
            # PLUGIN_FILES memory source copies (5)
            'deploy/hermes/plugins/mimi_memory/projection.py',
            'deploy/hermes/plugins/mimi_memory/__init__.py',
            'deploy/hermes/plugins/mimi_memory/core_port.py',
            'deploy/hermes/plugins/mimi_memory/provider.py',
            'deploy/hermes/plugins/mimi_memory/plugin.yaml',
        )
        self.assertEqual(len(app_members), 578)
        self.assertEqual(len(set(app_members)), len(app_members))
        expected={self.root/'app'/name:REPO/name for name in app_members}
        profile_members=(
            ('mimi_memory','__init__.py'),
            ('mimi_memory','core_port.py'),
            ('mimi_memory','provider.py'),
            ('mimi_memory','plugin.yaml'),
            ('mimi_memory','projection.py'),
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


class InstalledNotificationPayloadTests(unittest.TestCase):
    def test_installed_native_reservation_with_real_policy_and_separate_processes(self):
        from deploy.mimi_cli.payload import payload
        from assisthub_core.core_protocol import CoreClient
        with tempfile.TemporaryDirectory(prefix='d03-native-package-') as tmp:
            root=Path(tmp).resolve()
            for path,data in payload(root,'synthetic').items():
                path.parent.mkdir(parents=True,exist_ok=True); path.write_bytes(data)
            env={'PATH':os.defpath,'PYTHONDONTWRITEBYTECODE':'1',
                 'PYTHONPATH':os.pathsep.join((str(root/'app/core'),str(root/'app'))),
                 'ASSISTHUB_CORE_HOST_SOCKET':str(root/'host.sock')}
            host = r'''import inspect,json,sys
from pathlib import Path
from datetime import datetime,timedelta,timezone
from assisthub_core.server import CoreServer
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,FencedAuthorityPort,Grant
from assisthub_core.enterprise_auth.policy import Policy
from assisthub_core.notification_delivery import NativeNotificationPort
from deploy.mimi_cli.enterprise_native_context import NativeEnterpriseIdentityBindings
from adapters.secretary_school.turn_auth import TurnVerifier
from adapters.ui26_connections import ConnectionService
from adapters.notify.ui26_notifications import NotificationHost,NotificationService,NotificationSources,ReservedOutbox,TrustedChannels
r=Path(sys.argv[1]); app=r/'app'
for item in (CoreServer,Policy,NativeNotificationPort,NativeEnterpriseIdentityBindings,NotificationHost,NotificationService,NotificationSources,ReservedOutbox,TrustedChannels,ConnectionService): assert Path(inspect.getfile(item)).resolve().is_relative_to(app)
class Source:
 def observe(self): return {'configured':True,'authorized':True,'healthy':True,'target':'bot','permissions':['receive'],'lifecycle_enabled':True}
s=CoreServer(r/'db',r/'blobs',r/'core.sock',host_socket_path=r/'host.sock',service_scopes={},material_turn_verifier=TurnVerifier(b'x'*32,owner='owner',chat='chat'))
b=NativeEnterpriseIdentityBindings(s.services.material_authority,fence=s.notification_fence,store=s.store); s.services.install_native_enterprise_bindings(b)
assert s.store.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ui26_notification_native_bindings'").fetchone()
s.store.conn.execute('INSERT INTO ui26_source_bindings VALUES (?,?,?,?,?,?)',('owner','secretary-school','wecom','bot',1,1)); s.store.conn.commit()
i={'authenticated':True,'principal':'owner','profile':'secretary-school','allowed_sessions':['session']}
c=ConnectionService(s.store,{('owner','secretary-school'):{'wecom':Source()}},{('owner','secretary-school'):{'wecom':{'receive'}}})
n=NotificationService(s.store,ReservedOutbox(r/'spool',source='ui26'),NotificationSources(lambda path:{'session_id':'session','data':[{'id':'m','session_id':'session','content':'hello'}]},None),TrustedChannels(c,{('owner','secretary-school'):{'channel':{'label':'c','to':'chat:test','binding_target':'bot'}}}))
s.configure_native_notification(b,n,lambda binding,row:i); s.services.bind_ui26('ui26_notifications',NotificationHost(n,lambda selector:i,native_bindings=b).call)
a=FencedAuthorityPort(AuthoritySnapshot('owner',True,()),s.notification_fence); s.start(); print(json.dumps('ready'),flush=True)
try:
 native=json.loads(sys.stdin.readline()); b.register(native,customer='customer',principal='owner',session='session',generation=1,role='owner',authority=a); print(json.dumps('registered'),flush=True)
 mid=json.loads(sys.stdin.readline()); g=Grant('customer','owner','owner','notification',mid,'notification.send',datetime.now(timezone.utc)+timedelta(hours=1),False); a.replace(AuthoritySnapshot('owner',True,(g,))); print(json.dumps('granted'),flush=True)
 sys.stdin.readline()
finally: s.stop()
'''
            holder = r'''import hashlib,inspect,json,sys
from pathlib import Path
from assisthub_core.core_protocol import CoreSession
from adapters.secretary_school.turn_auth import TurnSigner
r=Path(sys.argv[1]); assert Path(inspect.getfile(CoreSession)).resolve().is_relative_to(r/'app'); assert Path(inspect.getfile(TurnSigner)).resolve().is_relative_to(r/'app')
event={'sender':'owner','chat':'chat','profile':'secretary-school','event_id':'request-1','text':'Read this attached image locally'}
ref={'source_ref':{'surface':'school-lark','event_id':'request-1'},'revision':'request-1','sha256':hashlib.sha256(b'synthetic').hexdigest(),'mime':'image/png','original_name':None,'blob_ref':'blob:school-media/'+('a'*64),'fetched_at':'2026-10-09T00:00:00Z','locators':[],'kind':'original'}
with CoreSession(r/'host.sock') as source:
 challenge=source.material_authority('challenge',{}); payload={'challenge':challenge,'materials':[ref],'actions':['read']}
 binding=source.material_authority('issue',{'payload':payload,'credential':TurnSigner(b'x'*32,owner='owner',chat='chat').issue(event,'material_issue',payload)})
 print(json.dumps(binding),flush=True); sys.stdin.readline()
'''
            gateway = r'''import asyncio,inspect,json,sys
from pathlib import Path
from types import SimpleNamespace
import deploy.hermes.plugins.wecom_outbox.consumer as c
from assisthub_core.enterprise_auth.policy import Policy
r=Path(sys.argv[1]); assert Path(inspect.getfile(c)).resolve().is_relative_to(r/'app'); assert Path(inspect.getfile(Policy)).resolve().is_relative_to(r/'app')
class A:
 def __init__(self): self.is_connected=True; self._ws=SimpleNamespace(closed=False); self.calls=0
 async def _send_proactive_markdown(self,chat,content): self.calls+=1; return {'errcode':0,'headers':{'req_id':'fake-ack'}}
a=A(); asyncio.run(c.OutboxConsumer(r/'spool',lambda:a).process_once()); print(json.dumps(a.calls))
'''
            import select
            def read_json(proc):
                ready,_,_=select.select([proc.stdout],[],[],10)
                self.assertTrue(ready,'installed process timed out')
                return json.loads(proc.stdout.readline())
            core=subprocess.Popen([sys.executable,'-u','-c',host,str(root)],cwd=root,env=env,text=True,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            source=None
            try:
                self.assertEqual(read_json(core),'ready')
                source=subprocess.Popen([sys.executable,'-u','-c',holder,str(root)],cwd=root,env=env,text=True,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
                native=read_json(source); core.stdin.write(json.dumps(native)+'\n'); core.stdin.flush()
                self.assertEqual(read_json(core),'registered')
                request={'selector':native['selector'],'operation':'submit','payload':{'reference':{'session_id':'session','message_id':'m'},'channel_id':'channel','dedupe_key':'one','action':'notify'}}
                mid=CoreClient(root/'host.sock').call('ui26_notifications',request)['item']['outbox_id']
                core.stdin.write(json.dumps(mid)+'\n'); core.stdin.flush(); self.assertEqual(read_json(core),'granted')
                result=subprocess.run([sys.executable,'-c',gateway,str(root)],cwd=root,env=env,text=True,capture_output=True,timeout=10,check=True)
                self.assertEqual(json.loads(result.stdout),1)
                self.assertEqual(json.loads((root/'spool'/'sent'/(mid+'.receipt.json')).read_text())['status'],'sent')
            finally:
                if source is not None:
                    if source.poll() is None: source.stdin.write('\n'); source.stdin.flush()
                    source.wait(timeout=10); source.stdin.close(); source.stdout.close(); source.stderr.close()
                if core.poll() is None: core.stdin.write('\n'); core.stdin.flush()
                core.wait(timeout=10); core.stdin.close(); core.stdout.close(); core.stderr.close()

    def test_finite_payload_core_and_gateway_from_installed_paths(self):
        from deploy.mimi_cli.payload import payload
        from assisthub_core.core_protocol import CoreClient, CoreError
        with tempfile.TemporaryDirectory(prefix='d03-payload-') as tmp:
            root = Path(tmp).resolve()
            for path, data in payload(root, 'synthetic').items():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            app = root/'app'
            env = {'PATH': os.defpath, 'PYTHONDONTWRITEBYTECODE': '1',
                   'PYTHONPATH': os.pathsep.join((str(app/'core'), str(app))),
                   'ASSISTHUB_DB_PATH': str(root/'db'), 'ASSISTHUB_BLOB_DIR': str(root/'blobs'),
                   'ASSISTHUB_CORE_SOCKET': str(root/'core.sock'),
                   'ASSISTHUB_CORE_HOST_SOCKET': str(root/'host.sock'),
                   'ASSISTHUB_WECOM_OUTBOX': str(root/'spool')}
            def await_core(proc):
                deadline = time.monotonic()+10
                while time.monotonic()<deadline and proc.poll() is None:
                    try:
                        CoreClient(root/'host.sock', timeout=.2).call('ping')
                        return
                    except Exception:
                        time.sleep(.05)
                self.fail('installed Core did not start')
            # Exercise the real installed module entrypoint without any authority.
            core = subprocess.Popen([sys.executable, '-m', 'assisthub_core.server'], cwd=root, env=env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                await_core(core)
                with self.assertRaises(CoreError) as missing:
                    CoreClient(root/'host.sock').call('ui26_notification_delivery', {'operation':'status','args':{}})
                self.assertEqual(missing.exception.code, 'SERVICE_UNAVAILABLE')
            finally:
                core.terminate(); core.wait(timeout=10)
            # Explicit synthetic trusted port isolates the effect transport test;
            # it is not an installed customer identity or a production authority.
            # The second Core uses db2; the gateway must name that same Store.
            env['ASSISTHUB_DB_PATH'] = str(root/'db2')
            host = r'''import inspect,signal,sys
from pathlib import Path
from contextlib import contextmanager
import assisthub_core.server as server
import assisthub_core.notification_delivery as delivery
import assisthub_core.enterprise_auth.grants as grants
import assisthub_core.enterprise_auth.policy as policy
import deploy.mimi_cli.enterprise_native_context as native
import deploy.mimi_cli.enterprise_binding as binding
import adapters.notify.ui26_notifications as notifications
from adapters.notify.outbox import WecomOutboxNotifier
r=Path(sys.argv[1]); app=r/'app'
assert Path(inspect.getfile(server)).resolve().is_relative_to(app/'core')
assert Path(inspect.getfile(delivery)).resolve().is_relative_to(app/'core')
for module in (grants,policy,native,binding,notifications):
 assert Path(inspect.getfile(module)).resolve().is_relative_to(app)
assert callable(delivery.NativeNotificationPort)
@contextmanager
def port(row,message):
 import deploy.hermes.plugins.wecom_outbox.consumer as c
 assert Path(inspect.getfile(c)).resolve().is_relative_to(app)
 assert row['principal']=='alice' and message['body']=={'content':'hello'}
 req={'version':'c-a/1.0','customer':{'id':'fixture'},'principal':{'id':'alice'},'object':{'kind':'notification','id':row['outbox_id']},'action':'notification.send'}
 yield req,{'version':'c-a/1.0','request':req,'outcome':'allow','reason':None}
s=server.CoreServer(r/'db2',r/'blobs2',r/'core.sock',host_socket_path=r/'host.sock',service_scopes={},notification_delivery_port=port)
mid=WecomOutboxNotifier(r/'spool',source='ui26').send_markdown('hello',to='chat:test',dedupe_key='key',sensitive=True)
s.store.conn.execute('INSERT INTO ui26_notifications VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',('nid','alice','profile','key','{}','{}','channel','chat:test',mid,'key','ui26','title','now','published'))
s.store.conn.commit(); (r/'mid').write_text(mid); s.start()
signal.signal(signal.SIGTERM,lambda *_: (_ for _ in ()).throw(SystemExit(0)))
try:
 while True: signal.pause()
finally: s.stop()
'''
            gateway = r'''import asyncio,inspect,json,sys
from pathlib import Path
from types import SimpleNamespace
import deploy.hermes.plugins.wecom_outbox.consumer as consumer
import deploy.hermes.plugins.wecom_outbox as plugin
import adapters.notify.outbox as outbox
import adapters.share_intake.delivery_recovery as recovery
import adapters.share_intake.release_authority as release
import adapters.share_intake.cache as cache
import adapters.share_intake.signer as signer
r=Path(sys.argv[1]); app=r/'app'
assert Path(inspect.getfile(consumer)).resolve().is_relative_to(app)
assert Path(inspect.getfile(plugin)).resolve().is_relative_to(app)
assert Path(inspect.getfile(outbox)).resolve().is_relative_to(app)
for module in (recovery,release,cache,signer):
 assert Path(inspect.getfile(module)).resolve().is_relative_to(app)
class FakeAdapter:
 def __init__(self): self.is_connected=True; self._ws=SimpleNamespace(closed=False); self.calls=0
 async def _send_proactive_markdown(self,chat,content):
  self.calls+=1
  return {'errcode':0,'headers':{'req_id':'fake-ack'}}
a=FakeAdapter(); plugin.live_gateway=lambda:(None,a)
async def run():
 done=asyncio.Event(); observed={}; original=consumer.OutboxConsumer.process_once
 async def traced(c):
  try: await original(c)
  finally: observed.update(c.status()); done.set()
 consumer.OutboxConsumer.process_once=traced
 service=plugin.GatewayService(SimpleNamespace()); task=asyncio.create_task(service._run())
 try: await asyncio.wait_for(done.wait(),8)
 finally:
  service.stop(); task.cancel()
  try: await task
  except asyncio.CancelledError: pass
 return observed
status=asyncio.run(run())
print(json.dumps({'calls':a.calls,'reason':status['blocked_reason']}))
'''
            core = subprocess.Popen([sys.executable, '-c', host, str(root)], cwd=root, env=env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            try:
                await_core(core)
                result = subprocess.run([sys.executable, '-c', gateway, str(root)], cwd=root, env=env,
                                        text=True, capture_output=True, timeout=10, check=True)
                self.assertEqual(json.loads(result.stdout), {'calls':1, 'reason':None})
                mid = (root/'mid').read_text()
                receipt = json.loads((root/'spool'/'sent'/(mid+'.receipt.json')).read_text())
                self.assertEqual(receipt['status'], 'sent')
                self.assertEqual(receipt['remote_receipt_id'], 'fake-ack')
            finally:
                core.terminate(); core.wait(timeout=10)
                core.stderr.close()
            env['ASSISTHUB_DB_PATH'] = str(root/'db')
            seed = r'''import inspect,sys
from pathlib import Path
from assisthub_core.server import CoreServer
from adapters.notify.outbox import WecomOutboxNotifier
r=Path(sys.argv[1]); assert Path(inspect.getfile(CoreServer)).resolve().is_relative_to(r/'app/core')
s=CoreServer(r/'db',r/'blobs',r/'seed.sock',service_scopes={}); s.start()
try:
 mid=WecomOutboxNotifier(r/'spool',source='ui26').send_markdown('hello',to='chat:test',dedupe_key='closed',sensitive=True)
 s.store.conn.execute('INSERT INTO ui26_notifications VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',('nid','alice','profile','closed','{}','{}','channel','chat:test',mid,'closed','ui26','title','now','published'))
 s.store.conn.commit(); (r/'closed-mid').write_text(mid)
finally: s.stop()
'''
            subprocess.run([sys.executable, '-c', seed, str(root)], cwd=root, env=env,
                           text=True, capture_output=True, timeout=10, check=True)
            core = subprocess.Popen([sys.executable, '-m', 'assisthub_core.server'], cwd=root, env=env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                await_core(core)
                closed = subprocess.run([sys.executable, '-c', gateway, str(root)], cwd=root, env=env,
                                        text=True, capture_output=True, timeout=10, check=True)
                self.assertEqual(json.loads(closed.stdout), {'calls':0, 'reason':'notification_fence_unavailable'})
                self.assertTrue((root/'spool'/'new'/((root/'closed-mid').read_text()+'.json')).exists())
            finally:
                core.terminate(); core.wait(timeout=10)
