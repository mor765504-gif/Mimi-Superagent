"""Owned local composition of the existing Core, native kernel and UI."""
import asyncio
import json
import os
from pathlib import Path
import socket
import shutil
import sys
import threading
import tempfile
import uuid


class ProductRuntime:
    def __init__(self, state_root: Path, frontend_root: Path, config_path: Path):
        self.state = Path(state_root).expanduser().resolve()
        self.frontend = Path(frontend_root).expanduser().resolve()
        self.config_path = Path(config_path).expanduser().resolve()
        self.core = self.invocation = self.attached = self.kernel = self.enterprise = None
        self.loop = self.thread = self.ui_cleanup = self.routines = None
        self.alive = False
        self.mcp_started = False
        self.environment = {}
        self.path_before = None

    def _private(self, path):
        st = path.stat()
        if st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError('private_owned_file_required: ' + str(path))
        return path.read_text().rstrip('\r\n')

    def _setenv(self, name, value):
        if name not in self.environment:
            self.environment[name] = os.environ.get(name)
        os.environ[name] = str(value)

    def _write_projection(self, path, value):
        fd, name = tempfile.mkstemp(prefix='.config-', dir=path.parent)
        try:
            with os.fdopen(fd, 'w') as out:
                json.dump(value, out)
                out.flush()
                os.fsync(out.fileno())
            os.replace(name, path)
        finally:
            if os.path.exists(name): os.unlink(name)

    def _async(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(timeout=90)

    def start(self):
        if self.core is not None:
            raise RuntimeError('product_already_started')
        root = self.state
        if root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
            raise ValueError('state_root_must_be_private_and_owned')
        config = json.loads(self._private(self.config_path))
        from .native_prepare import COMMIT
        if config.get('version') != 1 or config.get('kernel_commit') != COMMIT:
            raise ValueError('product_config_version_or_kernel_mismatch')
        for field in ('provider', 'model', 'provider_key_file', 'workspace'):
            if not isinstance(config.get(field), str) or not config[field]:
                raise ValueError('product_config_missing_' + field)
        workspace = Path(config['workspace']).expanduser().resolve(strict=True)
        if not workspace.is_dir(): raise ValueError('workspace_directory_required')
        key = self._private(Path(config['provider_key_file']).expanduser().resolve(strict=True))
        if not key: raise ValueError('provider_key_empty')
        provider_keys = {'openrouter':'OPENROUTER_API_KEY', 'openai':'OPENAI_API_KEY',
                         'anthropic':'ANTHROPIC_API_KEY', 'deepseek':'DEEPSEEK_API_KEY',
                         'google':'GEMINI_API_KEY'}
        if config['provider'] not in provider_keys: raise ValueError('unsupported_provider')
        kernel, tools = (root/'kernel').resolve(), (root/'native-tools').resolve()
        if not (kernel/'run_agent.py').is_file() or not (tools/'native-prepared.json').is_file():
            raise ValueError('prepared_kernel_required')
        auth = root/'authority'
        bearer = self._private(auth/'native-bearer')
        self._private(auth/'issuer.key'); self._private(auth/'local-password')
        installation = auth/'installation-id'
        if not installation.exists():
            try:
                fd = os.open(installation, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(fd, 'w') as out: out.write(str(uuid.uuid4()))
            except FileExistsError: pass
        account = str(uuid.UUID(self._private(installation)))
        home = root/'hermes-home'; home.mkdir(mode=0o700, exist_ok=True)
        # Preserve existing profile settings while projecting the product choices.
        import yaml
        config_file = home/'config.yaml'
        projection = yaml.safe_load(config_file.read_text()) if config_file.exists() else {}
        if not isinstance(projection, dict): raise ValueError('native_config_object_required')
        projection['model'] = {'default': config['model'], 'provider': config['provider']}
        projection.setdefault('terminal', {})['cwd'] = str(workspace)
        orchestration = projection.setdefault('mimi_orchestration', {})
        orchestration['enabled'] = True
        orchestration.setdefault('environments', {}).setdefault('work', {})['cwd'] = str(workspace)
        orchestration.setdefault('execution_profiles', {}).setdefault('inherit', {'source_profile':'default'})
        orchestration.setdefault('resource_capacities', {}).setdefault('cpu', 1)
        plugins = projection.setdefault('plugins', {})
        enabled = plugins.setdefault('enabled', [])
        if not isinstance(enabled, list): raise ValueError('native_plugins_enabled_list_required')
        for plugin in ('mimi_search_strategy', 'mimi_orchestration'):
            plugin_dir = home/'plugins'/plugin
            if not plugin_dir.exists():
                plugin_dir.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                shutil.copytree(Path(__file__).resolve().parents[1]/'hermes/plugins'/plugin, plugin_dir,
                                ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            if plugin not in enabled: enabled.append(plugin)
        self._write_projection(config_file, projection)
        self.path_before = sys.path[:]
        backend = Path(__file__).resolve().parents[2]
        paths = [str(tools), str(kernel), str(backend/'deploy/hermes'), str(backend/'deploy/hermes/plugins'), str(self.frontend)]
        sys.path[:0] = paths
        self._setenv('PYTHONPATH', os.pathsep.join(paths + [str(backend), str(backend/'core'), os.environ.get('PYTHONPATH','')]))
        self._setenv('HERMES_HOME', home)
        self._setenv('TERMINAL_CWD', workspace)
        self._setenv(provider_keys[config['provider']], key)
        try:
            from assisthub_core.server import CoreServer
            from assisthub_core.tools.authority import HostIdentity, CAPABILITIES
            from assisthub_core.tools.registry import IMPLEMENTED_TOOLS
            from .invocation_bootstrap import InvocationHost
            from .native_attach import attach
            from .mimi_kernel import MimiKernel
            grant = dict(owner_ref='owner', scope='shared', read=True, write=True)
            from .mimi_context_features import prepare_profiles
            prepare_profiles(home, backend, root/'host.sock', grant)
            # Later MCP projection must retain the prepared context and memory settings.
            projection = yaml.safe_load(config_file.read_text())
            # Multiplexed native requests resolve credentials in the selected
            # profile's own private dotenv, never from the process environment.
            from dotenv import dotenv_values
            for profile_home in (home, home/'profiles/ai-daily'):
                env_path = profile_home/'.env'
                if env_path.is_symlink(): raise ValueError('profile_env_symlink_forbidden')
                if env_path.exists():
                    prior = self._private(env_path)
                    values = dotenv_values(env_path)
                else:
                    prior, values = '', {}
                required = {'API_SERVER_KEY': bearer, provider_keys[config['provider']]: key}
                if any(name in values and values[name] != value for name, value in required.items()):
                    raise ValueError('profile_env_credential_conflict')
                missing = {name:value for name,value in required.items() if name not in values}
                if missing:
                    fd, temporary = tempfile.mkstemp(prefix='.profile-env-', dir=profile_home)
                    try:
                        with os.fdopen(fd, 'w') as out:
                            out.write(prior + ('\n' if prior else ''))
                            for name, value in missing.items():
                                out.write(name + '=' + json.dumps(value) + '\n')
                            out.flush(); os.fsync(out.fileno())
                        os.replace(temporary, env_path)
                    finally:
                        if os.path.exists(temporary): os.unlink(temporary)
            from .mimi_enterprise import MimiEnterprise
            self.enterprise = MimiEnterprise(root, 'owner', 'default', account)
            self.core = CoreServer(root/'core.db', root/'blobs', root/'core.sock',
                host_socket_path=root/'host.sock', tool_owner_ref='owner', tool_scope='shared',
                memory_bindings={'owner-memory':grant}, material_turn_verifier=self.enterprise.material_turn_verifier)
            from assisthub_core.ui26_owned_socket_recovery import OwnedSocketRecovery
            recovery = OwnedSocketRecovery(self.core, root)
            self.core.services.mimi_socket_recovery = recovery
            self.enterprise.bind_core(self.core)
            self.core.start()
            stage = root/'staging'; stage.mkdir(mode=0o700, exist_ok=True)
            self.core.services.material_staging_dir = str(stage)
            identity = HostIdentity('owner','default',account,'shared',1)
            self.alive = True
            allowed = frozenset(CAPABILITIES[name] for name in IMPLEMENTED_TOOLS if name in CAPABILITIES)
            self.invocation = InvocationHost(self.core, current=lambda: identity if self.alive else None,
                permits=lambda actual, domain, operation: actual == identity and (domain, operation) in allowed,
                raw_pairs={('assisthub-core', name):CAPABILITIES[name] for name in IMPLEMENTED_TOOLS if name in CAPABILITIES})
            # The local MCP server is an owned Core proxy, bound to this exact
            # invocation; its private reference never enters browser input.
            projection.setdefault('mcp_servers', {})['assisthub-core'] = {
                'command': sys.executable, 'args': ['-m', 'assisthub_core.tools.mcp_server'],
                'env': {'PYTHONPATH': os.pathsep.join((str(backend/'core'), str(backend))),
                        'ASSISTHUB_CORE_SOCKET': str(root/'core.sock'),
                        'ASSISTHUB_MCP_BINDING_REF': self.invocation.reference}}
            self._write_projection(config_file, projection)
            binding = auth/'native-binding.json'
            data = {'prepared_root':str(tools), 'contexts':{'owner':self.invocation.native_attachment()},
                    'normal_turns':{'audience':'mimi-ui', 'profile':'default', 'scope':'shared'}}
            fd = os.open(binding, os.O_WRONLY|os.O_CREAT|os.O_TRUNC, 0o600)
            with os.fdopen(fd,'w') as out: json.dump(data,out)
            self.attached = attach(binding, require_prepared=True)
            # The reviewed MCP handler stays loaded from the verified overlay.
            # Other tools must come from the patched kernel: the overlay is
            # generated before the orchestration delegate patches are applied.
            import tools as native_tools
            delegate = sys.modules.get('tools.delegate_tool')
            if delegate is not None and Path(delegate.__file__).resolve() != kernel/'tools/delegate_tool.py':
                raise RuntimeError('native_delegate_loaded_before_kernel_binding')
            native_tools.__path__.insert(0, str(kernel/'tools'))
            from tools.mcp_tool_discovery import discover_mcp_tools
            self.mcp_started = True
            discovered = discover_mcp_tools(['assisthub-core'])
            if not any(name.endswith('get_tasks') for name in discovered):
                raise RuntimeError('owned_core_mcp_discovery_failed')
            self.loop = asyncio.new_event_loop()
            self.thread = threading.Thread(target=self.loop.run_forever, name='mimi-kernel', daemon=True)
            self.thread.start()
            with socket.socket() as probe:
                probe.bind(('127.0.0.1',0)); port = probe.getsockname()[1]
            self.kernel = MimiKernel(host='127.0.0.1', port=port, api_key=bearer, owner='owner',
                core_socket=root/'turn.sock', lineage_socket=root/'lineage.sock', socket_recovery=recovery)
            self._async(self.kernel.start())
            from server.live_factory import build
            origin = 'http://127.0.0.1:'+str(port)
            cfg = dict(principal='owner', core_profile='default', browser_token_file=str(auth/'local-password'),
                issuer_id='mimi-local', issuer_key_file=str(auth/'issuer.key'), config_revision='1',
                bindings={'mimi':'default'}, profiles={name:dict(origin=origin+'/p/'+name, bearer_file=str(auth/'native-bearer')) for name in ('default','ai-daily')},
                core_turn_socket=str(root/'turn.sock'), native_lineage_socket=str(root/'lineage.sock'),
                native_uid=os.getuid(), ai_daily_feed=config.get('ai_daily_feed','network'))
            from server.features.target_role.hermes import HermesClient
            from deploy.mimi_cli.ui26_host import NativeTransport
            from deploy.hermes.ui26_routines import HermesJobs
            from adapters.multimodal.ui26_materials import HermesMessageReader
            client = HermesClient(origin+'/p/default', {'Authorization':'Bearer '+bearer})
            scope=('owner','default')
            app_holder = {}
            def run_identity(run):
                app = app_holder.get('app')
                if app is None: raise PermissionError('approval_host_not_ready')
                facts = app.services['ui26.identity_for']('live-owner')
                if not facts or run.session_id not in facts.get('allowed_sessions', []):
                    raise PermissionError('approval_session_not_owned')
                return facts
            options = dict(legacy_scopes=[scope], tool_bindings={scope:(self.core.tool_authority,self.invocation.reference)},
                memory_grants=[dict(principal='owner',profile='default',selector='owner-memory',**grant)],
                target_role={'native_invocation_audience':'mimi-ui'},
                genui_capability_provider=lambda auth,sid:dict(channel='ui26', supports_ui=True, supports_app=True),
                materials=dict(registry_root=root/'materials', allowed_mimes=['application/pdf','image/png','audio/wav','text/plain'],
                               message_reader=HermesMessageReader(lambda method,path:client.open(method,path))),
                approval=dict(transport=NativeTransport(client), action_bindings={},
                              native_adapter=self.kernel.adapter, identity_for_run=run_identity),
                notification=dict(spool_dir=root/'outbox', hermes_get=lambda path:client.open('GET',path), channels={}))
            from .mimi_routine_features import RoutineFeatures
            self.routines = RoutineFeatures(home=home, request=lambda path,method='GET',body=None:client.open(method,path,body),
                bindings=config.get('routine_bindings', []), producer_selector='mimi-routine-producer')
            if set(options) & set(self.routines.options):
                raise ValueError('duplicate_routine_options')
            options.update(self.routines.options)
            from .mimi_registry_features import build as registry_build, mount_native
            registry_options = registry_build(state_dir=root, scope=scope, bindings=cfg['bindings'], model_id=config['model'])
            options['registry'] = registry_options['registry']
            if set(options['target_role']) & set(registry_options['target_role']):
                raise ValueError('duplicate_registry_target_option')
            options['target_role'].update(registry_options['target_role'])
            extra = self.enterprise.application_options(self.kernel, self.invocation, lambda: identity if self.alive else None)
            services = extra.pop('services')
            if set(options) & set(extra) or set(options.get('services', {})) & set(services):
                raise ValueError('duplicate_enterprise_options')
            options.setdefault('services', {}).update(services)
            options.update(extra)
            from .mimi_personal_features import build as personal_build
            personal_cleanup = None
            def personal_options(current):
                nonlocal personal_cleanup
                personal_path = root/'personal-sources.json'
                sources = json.loads(self._private(personal_path)) if personal_path.exists() else {}
                extra_options, personal_cleanup = personal_build(current, profile={}, sources=sources, kernel_config=config_file)
                return extra_options
            def live_identity(selector):
                if selector != 'live-owner' or not self.alive:
                    return None
                return dict(authenticated=True, principal='owner', profile='default')
            app, self.ui_cleanup = build(self.core.services, self.frontend, root, config=cfg,
                application_options=options, application_options_factory=personal_options, current_identity=live_identity)
            if personal_cleanup is not None:
                prior_cleanup = self.ui_cleanup
                def cleanup_personal():
                    try: personal_cleanup()
                    finally: prior_cleanup()
                self.ui_cleanup = cleanup_personal
            app.services['target_role'].update(mount_native(app=app, kernel=self.kernel, scope=scope, selector='live-owner', model_config=config_file))
            self.enterprise.bind_application(app)
            self._async(self.routines.start(self.kernel.runner, app.services))
            from deploy.mimi_cli.mimi_progress import install_managed_progress
            progress_cleanup = install_managed_progress(
                app, core_host=self.core.services, profile_host=app.services['mimi_profiles'],
                kernel=self.kernel, loop=self.loop, principal='owner', core_profile='default')
            old_cleanup = self.ui_cleanup
            def cleanup_ui():
                try:
                    progress_cleanup()
                finally:
                    if old_cleanup is not None:
                        old_cleanup()
            self.ui_cleanup = cleanup_ui
            app_holder['app'] = app
            from .mimi_collaboration_features import OwnedBrowser
            def authorize_browser(*, principal, profile, session_id):
                current = app.services['ui26.identity_for']('live-owner')
                if not current or current.get('authenticated') is not True or (principal, profile) != (current.get('principal'), current.get('profile')):
                    return False
                try:
                    app.services['mimi_profiles'].call(current, 'resolve', session_id)
                    return True
                except Exception:
                    return False
            chrome = Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
            browser = OwnedBrowser(authorize_browser, executable=str(chrome) if chrome.is_file() else None)
            app.services['browser_runtime'] = browser
            browser_prior_cleanup = self.ui_cleanup
            def cleanup_browser():
                try:
                    browser.close()
                except BaseException as browser_error:
                    try:
                        browser_prior_cleanup()
                    except BaseException as cleanup_error:
                        raise BaseExceptionGroup('browser and UI cleanup failed', [browser_error, cleanup_error])
                    raise
                browser_prior_cleanup()
            self.ui_cleanup = cleanup_browser
            return app
        except BaseException:
            try: self.close()
            except Exception: pass
            raise

    def close(self):
        # Finish accepted jobs before releasing UI, kernel or Core ownership.
        if self.routines is not None:
            self._async(self.routines.close()); self.routines = None
        # Do not close the Store if a bridge or native shutdown reports failure.
        if self.ui_cleanup is not None:
            self.ui_cleanup(); self.ui_cleanup = None
        if self.enterprise is not None:
            self.enterprise.close(); self.enterprise = None
        if self.kernel is not None:
            self._async(self.kernel.close()); self.kernel = None
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self.loop.stop); self.thread.join(); self.loop.close()
            self.loop = self.thread = None
        if self.mcp_started:
            from tools.mcp_tool_lifecycle import shutdown_mcp_servers
            shutdown_mcp_servers(names={'assisthub-core'})
            self.mcp_started = False
        if self.attached is not None:
            self.attached.close(); self.attached = None
        if self.invocation is not None:
            self.invocation.close(); self.invocation = None
        self.alive = False
        if self.core is not None:
            self.core.stop(); self.core = None
        for name, old in self.environment.items():
            if old is None: os.environ.pop(name, None)
            else: os.environ[name] = old
        self.environment.clear()
        if self.path_before is not None:
            sys.path[:] = self.path_before; self.path_before = None
