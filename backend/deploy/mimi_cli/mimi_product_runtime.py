"""Owned local composition of the existing Core, native kernel and UI."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import shutil
import sys
import threading
import tempfile
import time
import uuid
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class _NoMerchantRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class MerchantOrderReadbackVerifier:
    """Read a structured order result from a host-configured merchant API.

    payment_handoff_readback maps merchant origins to {endpoint, token_env}.
    The HTTPS endpoint is queried with order_id and returns merchant_origin,
    order_id, verified, merchant_status and (for payments) amount_minor/currency.
    """

    def __init__(self, merchants):
        self._merchants = dict(merchants) if isinstance(merchants, dict) else {}

    def __call__(self, session):
        from deploy.mimi_cli.payment_handoff import MerchantReadbackError, normalize_origin

        def unverified():
            return MerchantReadbackError('Merchant order status could not be verified', code='UNVERIFIED')

        try:
            merchant = self._merchants[session.merchant_origin]
            endpoint = merchant['endpoint']
            parts = urlsplit(endpoint)
            if (parts.scheme != 'https' or parts.username or parts.password or parts.query or parts.fragment
                    or normalize_origin(endpoint, allow_loopback_http=False) != session.merchant_origin):
                raise unverified()
            headers = {'Accept': 'application/json'}
            token_env = merchant.get('token_env')
            if token_env is not None:
                token = os.environ.get(token_env)
                if not token:
                    raise unverified()
                headers['Authorization'] = f'Bearer {token}'
            query = urlencode({'order_id': session.order_id})
            request = Request(f'{endpoint}?{query}', headers=headers, method='GET')
            with build_opener(_NoMerchantRedirect()).open(request, timeout=5) as response:
                if response.status != 200 or response.headers.get_content_type() != 'application/json':
                    raise unverified()
                raw = response.read(32769)
            if len(raw) > 32768:
                raise unverified()
            result = json.loads(raw)
            if (not isinstance(result, dict) or result.get('verified') is not True
                    or result.get('order_id') != session.order_id
                    or result.get('merchant_origin') != session.merchant_origin):
                raise unverified()
            status = result.get('merchant_status')
            if session.handoff_kind == 'payment':
                if (status not in ('PAID', 'CONFIRMED', 'SUCCEEDED', 'FAILED', 'DECLINED', 'CANCELLED')
                        or type(result.get('amount_minor')) is not int
                        or result['amount_minor'] != session.amount_minor
                        or result.get('currency') != session.currency):
                    raise unverified()
            elif session.handoff_kind != 'auth' or status not in ('AUTH_VERIFIED', 'AUTH_FAILED'):
                raise unverified()
        except MerchantReadbackError:
            raise
        except Exception:
            # Downstream errors can contain a private endpoint, token or order ID.
            raise unverified() from None
        receipt = dict(verified=True, merchant_status=status, merchant_origin=session.merchant_origin,
                       order_id=session.order_id)
        if session.handoff_kind == 'payment':
            receipt.update(amount_minor=session.amount_minor, currency=session.currency)
        return receipt


def _register_payment_handoff_cancel(app):
    # The shared PAY03 feature on this branch has no cancellation HTTP route.
    from server.features.payment_handoff.feature import (
        _map_handoff_error, _require_json_object, _resolve_handoff_id, _sanitize_outgoing_payload,
    )
    from server.shared.transport import ApiError

    def cancel(request):
        auth = request.auth
        principal = auth.get('principal') if isinstance(auth, dict) else None
        if not isinstance(principal, str) or not principal.strip() or auth.get('authenticated') is not True:
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity is required')
        body = _require_json_object(request, ApiError)
        if set(body) - {'actor', 'handoff_id'} or body.get('actor', 'user') != 'user':
            raise ApiError(403, 'MGRS_E3_G12_USER_TAKEOVER_REQUIRED', 'User takeover is required')
        handoff_id = _resolve_handoff_id(request, body, ApiError)
        service = app.services.get('payment_handoff')
        if service is None:
            raise ApiError(404, 'HANDOFF_NOT_FOUND', 'Handoff session not found')
        try:
            row = service.cancel_handoff(handoff_id, principal=principal.strip())
            return _sanitize_outgoing_payload(row, ApiError)
        except Exception as exc:
            raise _map_handoff_error(exc, ApiError) from exc

    for feature in ('payment_handoff', 'auth_handoff'):
        for suffix in ('cancel', 'sessions/<handoff_id>/cancel'):
            path = f'/api/features/{feature}/{suffix}'
            if not any(method == 'POST' and route == path for method, route, _, _ in app.routes):
                app.route('POST', path)(cancel)


def genui_flags(config):
    flags = config.get('genui_flags', {})
    if not isinstance(flags, dict):
        raise ValueError('genui_flags_must_be_object')
    return {key: flags.get(key) is True for key in
            ('incremental_rendering', 'local_streaming_interaction', 'motion')}


def project_orchestration_config(projection, workspace, config=None):
    """Project mimi_orchestration runtime defaults and api_server toolset idempotently."""
    if not isinstance(projection, dict):
        raise ValueError('native_config_object_required')
    projection.setdefault('terminal', {})['cwd'] = str(workspace)
    orchestration = projection.setdefault('mimi_orchestration', {})
    if not isinstance(orchestration, dict):
        raise ValueError('native_orchestration_object_required')
    orchestration['enabled'] = True
    orchestration.setdefault('environments', {}).setdefault('work', {})['cwd'] = str(workspace)
    orchestration.setdefault('execution_profiles', {}).setdefault('inherit', {'source_profile': 'default'})
    orchestration.setdefault('resource_capacities', {}).setdefault('cpu', 1)
    if isinstance(config, dict) and 'quiet_hours' in config:
        orchestration['quiet_hours'] = config['quiet_hours']
    platform_toolsets = projection.get('platform_toolsets')
    if platform_toolsets is None:
        platform_toolsets = {}
        projection['platform_toolsets'] = platform_toolsets
    if not isinstance(platform_toolsets, dict):
        raise ValueError('native_platform_toolsets_object_required')
    api_server = platform_toolsets.get('api_server')
    if api_server is None:
        api_server = []
        platform_toolsets['api_server'] = api_server
    if not isinstance(api_server, list):
        raise ValueError('native_api_server_toolsets_list_required')
    if 'mimi_orchestration' not in api_server:
        api_server.append('mimi_orchestration')
    return projection


def project_continuous_learning_config(projection, config=None):
    """Project explicit MGRS 0.2 local_continuous_learning toggle to native Hermes config keys.

    Maps directly onto pinned Hermes native keys (no parallel learning engine):
      - auxiliary.background_review.enabled
      - auxiliary.background_review.defer (default "auto")
      - curator.enabled
      - skills.creation_nudge_interval

    Keeps Hermes native `skills` toolset (`skills_list` / `skill_view` / `skill_manage`,
    constrained by `guard_skill_write` for P6 immutability) enabled on `api_server`
    without widening top-level `toolsets` or granting any new permissions.
    """
    if not isinstance(projection, dict):
        raise ValueError('native_config_object_required')
    from .mimi_onboarding import normalize_local_continuous_learning_config
    raw = config.get('local_continuous_learning') if isinstance(config, dict) else None
    policy = normalize_local_continuous_learning_config(raw)

    auxiliary = projection.get('auxiliary')
    if auxiliary is None:
        auxiliary = {}
        projection['auxiliary'] = auxiliary
    if not isinstance(auxiliary, dict):
        raise ValueError('native_auxiliary_object_required')
    bg_review = auxiliary.get('background_review')
    if bg_review is None:
        bg_review = {}
        auxiliary['background_review'] = bg_review
    if not isinstance(bg_review, dict):
        raise ValueError('native_background_review_object_required')
    bg_review['enabled'] = bool(policy['enabled'])
    bg_review['defer'] = policy['defer']

    curator = projection.get('curator')
    if curator is None:
        curator = {}
        projection['curator'] = curator
    if not isinstance(curator, dict):
        raise ValueError('native_curator_object_required')
    curator['enabled'] = bool(policy['curator_enabled'])

    skills = projection.get('skills')
    if skills is None:
        skills = {}
        projection['skills'] = skills
    if not isinstance(skills, dict):
        raise ValueError('native_skills_object_required')
    skills['creation_nudge_interval'] = int(policy['creation_nudge_interval'])

    platform_toolsets = projection.get('platform_toolsets')
    if platform_toolsets is not None:
        if not isinstance(platform_toolsets, dict):
            raise ValueError('native_platform_toolsets_object_required')
        api_server = platform_toolsets.get('api_server')
        if api_server is not None:
            if not isinstance(api_server, list):
                raise ValueError('native_api_server_toolsets_list_required')
            if 'skills' not in api_server:
                api_server.append('skills')
    return projection


def seed_codex_oauth_default_role(
    v18_state_root: Path,
    *,
    codex_auth_path: Path | None = None,
    preferred_model: str | None = None,
):
    """Seed Codex OAuth onto coordinator when ready and unconfigured."""
    from server.features.providers_env.catalog import CodexAuthInspector
    from server.features.providers_env.providers_store import ProvidersStore

    inspector = CodexAuthInspector(auth_path=codex_auth_path)
    codex_state = inspector.inspect(probe_cli=False)
    if not codex_state.get('ready'):
        return None
    target_model = (preferred_model or '').strip() or 'gpt-6.2-sol'
    target_effort = 'high' if target_model == 'gpt-6.2-sol' else 'medium'
    store = ProvidersStore(Path(v18_state_root), codex_inspector=inspector)
    try:
        catalog = store.list_catalog_and_state(probe_codex_cli=False)
        roles_state = store.get_model_roles()
        coord = roles_state.get('roles', {}).get('coordinator', {})
        if (
            not catalog.get('connected_providers')
            and roles_state.get('version', 0) == 0
            and coord.get('provider_id') == 'openai-codex'
        ):
            return store.reuse_codex_auth(model_id=target_model, reasoning_effort=target_effort)
        return None
    finally:
        store.close()


class ProductRuntime:
    def __init__(self, state_root: Path, frontend_root: Path, config_path: Path):
        self.state = Path(state_root).expanduser().resolve()
        self.frontend = Path(frontend_root).expanduser().resolve()
        self.config_path = Path(config_path).expanduser().resolve()
        self.core = self.invocation = self.attached = self.kernel = self.enterprise = None
        self.skills = None
        self.loop = self.thread = self.ui_cleanup = self.routines = self.meeting_cleanup = self.connection_cleanup = self.workshop_cleanup = self.native_browser_bridge = self.native_gui_runtime = self.inbox_cleanup = self.asr_ordinary = self.asr_meeting = self.ingress_drain = self.link_mount = self.org_cleanup = None
        self.materials_mount = None
        self.monitor_cleanup = None
        self.plugin_gateway = None
        self.plugin_chat_tools = None
        self.personal_migration = None
        self.routine_close_result = None
        self.genui_repository = None
        self.privacy_hook = None
        self.privacy_settings = None
        self.privacy_controller = None
        self.privacy_egress_uninstall = None
        self.continuous_learning_policy = None
        self.alive = False
        self.mcp_started = False
        self.environment = {}
        self.path_before = None
        self._browser_sources_lease = None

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
        if self.core is not None or self._browser_sources_lease is not None:
            raise RuntimeError('product_already_started')
        try:
            return self._start_owned()
        except BaseException:
            # Early validation/projection failures have no running services to
            # drain. Release only our lease; do not stop unrelated daemons.
            if self.path_before is None:
                if self._browser_sources_lease is not None:
                    self._browser_sources_lease.__exit__(None, None, None)
                    self._browser_sources_lease = None
            else:
                try: self.close()
                except Exception: pass
            raise

    def _start_owned(self):
        if self.core is not None:
            raise RuntimeError('product_already_started')
        root = self.state
        if root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
            raise ValueError('state_root_must_be_private_and_owned')
        config = json.loads(self._private(self.config_path))
        from .native_prepare import COMMIT
        if config.get('version') != 1 or config.get('kernel_commit') != COMMIT:
            raise ValueError('product_config_version_or_kernel_mismatch')
        from .mimi_onboarding import Onboarding, PROVIDER_KEYS, OAUTH_PROVIDERS, SUPPORTED_PROVIDERS, inspect_codex_oauth_session
        for field in ('provider', 'model', 'workspace'):
            if not isinstance(config.get(field), str) or not config[field]:
                raise ValueError('product_config_missing_' + field)
        if config['provider'] not in SUPPORTED_PROVIDERS: raise ValueError('unsupported_provider')
        workspace = Path(config['workspace']).expanduser().resolve(strict=True)
        if not workspace.is_dir(): raise ValueError('workspace_directory_required')
        is_oauth = config['provider'] in OAUTH_PROVIDERS
        if is_oauth:
            if config.get('auth_mode') != 'oauth':
                raise ValueError('product_config_oauth_auth_mode_required')
            if str(config.get('provider_key_file') or '').strip():
                raise ValueError('product_config_oauth_forbids_api_key_file')
            key = ''
        else:
            if not isinstance(config.get('provider_key_file'), str) or not config['provider_key_file']:
                raise ValueError('product_config_missing_provider_key_file')
            key = self._private(Path(config['provider_key_file']).expanduser().resolve(strict=True))
            if not key: raise ValueError('provider_key_empty')
        kernel, tools = (root/'kernel').resolve(), (root/'native-tools').resolve()
        if not (kernel/'run_agent.py').is_file() or not (tools/'native-prepared.json').is_file():
            raise ValueError('prepared_kernel_required')
        # Upgrade the setup-owned source copy before any native imports or
        # operator configuration projection. Retain the read fence for lazy imports.
        from .mimi_kernel import owned_web_turn_browser_sources
        lease = owned_web_turn_browser_sources(root)
        lease.__enter__()
        self._browser_sources_lease = lease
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
        Onboarding(root, self.config_path).project_provider(config, key, bearer)
        # Preserve existing profile settings while projecting the product choices.
        import yaml
        config_file = home/'config.yaml'
        projection = yaml.safe_load(config_file.read_text()) if config_file.exists() else {}
        project_orchestration_config(projection, workspace, config)
        project_continuous_learning_config(projection, config)
        from .mimi_onboarding import normalize_local_continuous_learning_config
        self.continuous_learning_policy = normalize_local_continuous_learning_config(
            config.get('local_continuous_learning')
        )
        plugins = projection.setdefault('plugins', {})
        enabled = plugins.setdefault('enabled', [])
        if not isinstance(enabled, list): raise ValueError('native_plugins_enabled_list_required')
        for plugin in ('mimi_search_strategy', 'mimi_media_evidence', 'mimi_orchestration', 'mimi_desktop_gui'):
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
        from .cua_driver_bundle import CUA_DRIVER_CMD_ENV, CUA_TELEMETRY_ENV, resolve_cua_driver
        cua_resolved = resolve_cua_driver(mimi_root=root.parent, include_system_fallbacks=False)
        if cua_resolved.get('found') and cua_resolved.get('binary'):
            self._setenv(CUA_DRIVER_CMD_ENV, cua_resolved['binary'])
        self._setenv(CUA_TELEMETRY_ENV, '0')
        if config['provider'] in PROVIDER_KEYS:
            self._setenv(PROVIDER_KEYS[config['provider']], key)
            if config.get('provider_route', {}).get('kind') == 'official':
                from .mimi_onboarding import OFFICIAL_ENDPOINT
                self._setenv('DEEPSEEK_BASE_URL', OFFICIAL_ENDPOINT)
                self._setenv('HERMES_INFERENCE_PROVIDER', 'deepseek')
        elif config['provider'] in OAUTH_PROVIDERS:
            self._setenv('HERMES_INFERENCE_PROVIDER', config['provider'])
            if config['provider'] == 'openai-codex':
                oauth_state = inspect_codex_oauth_session(state_root=root)
                from hermes_cli.auth import get_codex_auth_status, _import_codex_cli_tokens, _save_codex_tokens
                codex_status = get_codex_auth_status()
                if not codex_status.get('logged_in'):
                    if oauth_state.get('state') == 'expired':
                        raise RuntimeError('codex_oauth_session_expired')
                    if oauth_state.get('state') == 'invalid':
                        raise RuntimeError('codex_oauth_session_invalid')
                    imported = _import_codex_cli_tokens()
                    if not imported:
                        raise RuntimeError('codex_oauth_login_required')
                    _save_codex_tokens(imported, set_active=True)
        try:
            from assisthub_core.server import CoreServer
            from assisthub_core.tools.authority import HostIdentity, CAPABILITIES
            from assisthub_core.tools.registry import IMPLEMENTED_TOOLS
            from .invocation_bootstrap import InvocationHost
            from .native_attach import attach
            from .mimi_kernel import MimiKernel
            from .mimi_execution import load as load_execution, authority_gate
            execution_catalog = load_execution(root/'execution-gateway.json', workspace)
            grant = dict(owner_ref='owner', scope='shared', read=True, write=True)
            from .mimi_context_features import prepare_profiles
            from .mimi_skill_features import SkillRuntime
            self.skills = SkillRuntime.load(root, home, kernel)
            prepare_profiles(home, backend, root/'host.sock', grant, skill_views=self.skills.views)
            # Later MCP projection must retain the prepared context, memory and continuous learning settings.
            projection = yaml.safe_load(config_file.read_text())
            project_continuous_learning_config(projection, config)
            ai_daily_cfg_file = home/'profiles/ai-daily/config.yaml'
            if ai_daily_cfg_file.is_file() and not ai_daily_cfg_file.is_symlink():
                ai_daily_proj = yaml.safe_load(ai_daily_cfg_file.read_text()) or {}
                if isinstance(ai_daily_proj, dict):
                    project_continuous_learning_config(ai_daily_proj, config)
                    self._write_projection(ai_daily_cfg_file, ai_daily_proj)
            execution_catalog.project(projection)
            from .mimi_enterprise import MimiEnterprise
            self.enterprise = MimiEnterprise(root, 'owner', 'default', account)
            asr_path = root/'asr-config.json'
            asr_model = None
            if asr_path.exists():
                asr_config = json.loads(self._private(asr_path))
                if not isinstance(asr_config, dict) or set(asr_config) != {'version','model_path'} or asr_config['version'] != 1 or not isinstance(asr_config['model_path'], str) or not Path(asr_config['model_path']).is_absolute():
                    raise ValueError('asr_config_requires_version_and_absolute_model_path')
                candidate = Path(asr_config['model_path']).expanduser()
                if candidate.is_dir() and all((candidate/name).is_file() for name in ('model.bin','config.json','tokenizer.json','vocabulary.txt')):
                    import importlib.util
                    if all(importlib.util.find_spec(name) is not None for name in ('faster_whisper','av','lxml')):
                        asr_model = candidate.resolve()
            asr_app = {}
            owner_ref = json.dumps(['owner','default'], ensure_ascii=False, sort_keys=True, separators=(',', ':'))
            managed_mm = None
            asr_verifiers = {}
            asr_verifier_lock = threading.Lock()
            router = None
            if asr_model is not None:
                from .mimi_media_features import MimiMediaVerifier
                from adapters.secretary_school.turn_auth import TurnVerifier
                clock = self.enterprise.material_turn_verifier.clock
                def current_asr(selector):
                    if selector != 'live-owner' or asr_app.get('app') is None or self.enterprise.ownership is None:
                        return None
                    # ASR completion revalidates inside the Core transaction.
                    # Use the same live host identity and C1 owner, whose read
                    # does not open a nested Core transaction.
                    try:
                        facts = self.enterprise._identity()
                        return dict(facts, allowed_sessions=self.enterprise.ownership.sessions(facts))
                    except (PermissionError, ValueError):
                        return None
                def verifier_for(owner, chat, profile):
                    current = current_asr('live-owner')
                    if owner != owner_ref or profile != 'default' or not current or chat not in current.get('allowed_sessions', []): return None
                    with asr_verifier_lock:
                        if chat not in asr_verifiers:
                            asr_verifiers[chat] = TurnVerifier(self.enterprise.material_turn_verifier.key, owner=owner_ref, chat=chat, profile='default', clock=clock)
                        return asr_verifiers[chat]
                def is_asr_material(binding):
                    with self.core.services.material_authority.lock:
                        source = self.core.services.material_authority.grants.get(binding['selector'])
                        if source is None: raise ValueError('source_missing')
                        return 'ui26_asr' in source
                router = MimiMediaVerifier(self.enterprise.material_turn_verifier, identity_for=current_asr,
                    verifier_for=verifier_for, clock=clock, is_asr_material=is_asr_material)
            self.core = CoreServer(root/'core.db', root/'blobs', root/'core.sock',
                host_socket_path=root/'host.sock', tool_owner_ref='owner', tool_scope='shared',
                memory_bindings={'owner-memory':grant}, material_turn_verifier=router or self.enterprise.material_turn_verifier,
                release_factory=self.skills.release_factory(self.enterprise.material_turn_verifier))
            from assisthub_core.ui26_owned_socket_recovery import OwnedSocketRecovery
            recovery = OwnedSocketRecovery(self.core, root)
            self.core.services.mimi_socket_recovery = recovery
            self.enterprise.bind_core(self.core, media_verifier=router) if router is not None else self.enterprise.bind_core(self.core)
            self.skills.bind(self.core)
            if asr_model is not None:
                from adapters.multimodal.production import MMJobStore
                materials_root = root/'materials'; materials_root.mkdir(mode=0o700, exist_ok=True)
                owner_root = materials_root/hashlib.sha256(owner_ref.encode()).hexdigest(); owner_root.mkdir(mode=0o700, exist_ok=True)
                media = owner_root/'media'; media.mkdir(mode=0o700, exist_ok=True)
                control = root/'mm-asr-control'; control.mkdir(mode=0o700, exist_ok=True)
                mm = MMJobStore(media, control_root=control)
                if not mm.guard.control.path.exists(): mm.guard.initialize_live()
                if mm.guard.status().get('state') != 'READY': raise ValueError('asr_mm_recovery_required')
                managed_mm = mm
                self.core.configure_asr_completion(broker_socket=root/'asr-broker.sock', mm_root=media, mm_control_root=control)
            elif (root/'mm-asr-control'/'mm-control.json').exists():
                # A previously established MM authority remains authoritative
                # even when the offline model has been removed or disabled.
                from adapters.multimodal.production import MMJobStore
                media = root/'materials'/hashlib.sha256(owner_ref.encode()).hexdigest()/'media'
                if media.is_dir(): managed_mm = MMJobStore(media, control_root=root/'mm-asr-control')
                else: managed_mm = False
            if getattr(self.core, 'schedule_worker', None) is None and getattr(self.core, '_host_sock_server', None) is not None:
                from adapters.notify.ui26_notifications import NotificationService, NotificationSources, ReservedOutbox, TrustedChannels
                from .ui26_host import ScopedFeed
                from deploy.mimi_cli.ui26_connections import compose as _compose_conns
                _sched_identity = lambda selector: {'authenticated': True, 'principal': 'owner', 'profile': 'default'} if selector == 'live-owner' else None
                _sched_conns = _compose_conns(self.core.store, sources={}, grants={})
                _sched_notif = NotificationService(
                    self.core.store,
                    ReservedOutbox(root / 'outbox', source='ui26'),
                    NotificationSources(lambda _path: {}, ScopedFeed(_sched_conns, {})),
                    TrustedChannels(_sched_conns, {}),
                )
                self.core.configure_native_schedule_runtime(
                    _sched_notif,
                    identity_for=_sched_identity,
                    notification_identity_for=lambda _b, _r: _sched_identity('live-owner'),
                    can_read=lambda ident, _eid: bool(ident and ident.get('authenticated') is True and ident.get('principal') == 'owner'),
                    channel_for=lambda _b, _p: None,
                    quiet_for=lambda _sel: None,
                )
                self.core.enable_schedule_tick(float(config.get('schedule_tick_seconds', 1.0)))
            self.core.start()
            stage = root/'staging'; stage.mkdir(mode=0o700, exist_ok=True)
            self.core.services.material_staging_dir = str(stage)
            identity = HostIdentity('owner','default',account,'shared',1)
            self.alive = True
            allowed = frozenset(CAPABILITIES[name] for name in IMPLEMENTED_TOOLS if name in CAPABILITIES) | execution_catalog.capabilities
            self.invocation = InvocationHost(self.core, current=lambda: identity if self.alive else None,
                permits=lambda actual, domain, operation: actual == identity and (domain, operation) in allowed,
                raw_pairs={**{('assisthub-core', name):CAPABILITIES[name] for name in IMPLEMENTED_TOOLS if name in CAPABILITIES},
                           **execution_catalog.raw_pairs})
            # The local MCP server is an owned Core proxy, bound to this exact
            # invocation; its private reference never enters browser input.
            projection.setdefault('mcp_servers', {})['assisthub-core'] = {
                'command': sys.executable, 'args': ['-m', 'assisthub_core.tools.mcp_server'],
                # The owned proxy does not need the user workspace. On macOS,
                # resolving a Documents cwd can block Python before MCP starts.
                'cwd': str(root),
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
            # Match the owned GatewayRunner's multiplex mode before discovery;
            # an unscoped connection will not be callable inside routed turns.
            from agent.secret_scope import is_multiplex_active, set_multiplex_active
            previous_multiplex_mode = is_multiplex_active()
            self._previous_multiplex_mode = previous_multiplex_mode
            set_multiplex_active(True)
            self.mcp_started = True
            discovered = discover_mcp_tools(['assisthub-core'])
            from tools.registry import registry
            from toolsets import TOOLSETS
            owned_get_tasks = [name for name in discovered
                if name.endswith('__get_tasks')
                and registry.get_toolset_for_tool(name) == 'mcp-assisthub-core']
            if len(owned_get_tasks) != 1:
                raise RuntimeError('owned_core_mcp_discovery_failed')
            # The API-server list is explicit. Expose only the owned read-only
            # task-list tool, not the full set of Core/third-party operations.
            # Its registered handler still enforces the same invocation binding.
            task_reader = 'mimi_core_task_reader'
            TOOLSETS[task_reader] = {'description': 'Read Mimi tasks', 'tools': owned_get_tasks, 'includes': []}
            api_tools = projection['platform_toolsets']['api_server']
            if task_reader not in api_tools:
                api_tools.append(task_reader)
                self._write_projection(config_file, projection)
            from deploy.hermes.privacy_gateway.egress import (
                ProductPrivacyController,
                build_product_privacy_hook,
                install_outbound_provider_privacy_guard,
            )
            from server.features.preferences.feature import PrivacyGatewaySettingsStore
            pg_cfg = config.get('privacy_gateway') if isinstance(config.get('privacy_gateway'), dict) else {}
            env_pg = str(os.environ.get('MIMI_PRIVACY_GATEWAY', '')).strip().lower()
            privacy_required = bool(
                pg_cfg.get('mode') == 'required'
                or pg_cfg.get('required') is True
                or env_pg in ('1', 'true', 'yes', 'required')
            )
            if privacy_required:
                privacy_default_enabled = True
            elif pg_cfg.get('enabled') is False or env_pg in ('0', 'false', 'no', 'off'):
                privacy_default_enabled = False
            else:
                # Default-safe: actual product entry protects outbound T0/auxiliary requests unless explicitly opted out.
                privacy_default_enabled = True
            self.privacy_hook = build_product_privacy_hook(vault_dir=root / 'privacy-vault')
            self.privacy_settings = PrivacyGatewaySettingsStore(
                hook=self.privacy_hook,
                default_enabled=privacy_default_enabled,
                required=privacy_required,
                state_path=root / 'privacy-settings.json',
            )
            def _default_privacy_scope():
                st = self.privacy_settings.get('owner', 'default')
                if not st.get('enabled'):
                    return None
                return {
                    'principal': 'owner',
                    'profile': 'default',
                    'account': account,
                    'lineage': 'product-runtime',
                    'auth_generation': str(st.get('generation', 1)),
                }
            self.privacy_controller = ProductPrivacyController(
                hook=self.privacy_hook,
                settings_store=self.privacy_settings,
                required=privacy_required,
                default_scope_provider=_default_privacy_scope,
            )
            self.privacy_egress_uninstall = install_outbound_provider_privacy_guard(self.privacy_controller)
            self.loop = asyncio.new_event_loop()
            self.thread = threading.Thread(target=self.loop.run_forever, name='mimi-kernel', daemon=True)
            self.thread.start()
            with socket.socket() as probe:
                probe.bind(('127.0.0.1',0)); port = probe.getsockname()[1]
            self.kernel = MimiKernel(host='127.0.0.1', port=port, api_key=bearer, owner='owner',
                core_socket=root/'turn.sock', lineage_socket=root/'lineage.sock', socket_recovery=recovery,
                execution_catalog=execution_catalog,
                execution_authorize=authority_gate(self.core.tool_authority, self.invocation.reference),
                restore_heartbeat=True,
                privacy_controller=self.privacy_controller)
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
            options = dict(services={'genui_flags': genui_flags(config)}, legacy_scopes=[scope], tool_bindings={scope:(self.core.tool_authority,self.invocation.reference)},
                memory_grants=[dict(principal='owner',profile='default',selector='owner-memory',**grant)],
                target_role={'native_invocation_audience':'mimi-ui'},
                genui_capability_provider=lambda auth,sid:dict(channel='ui26', supports_ui=True, supports_app=True),
                materials=dict(registry_root=root/'materials', allowed_mimes=['application/pdf','image/png','audio/wav','audio/webm','text/plain','text/html'],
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
            from .mimi_connection_config import load as load_connections, prepare as prepare_connections
            personal_cleanup = None
            def personal_options(current):
                nonlocal personal_cleanup
                personal_path = root/'personal-sources.json'
                if personal_path.exists(): self._private(personal_path)
                sources, self.connection_cleanup = prepare_connections(load_connections(personal_path))
                extra_options, personal_cleanup = personal_build(current, profile={}, sources=sources, kernel_config=config_file)
                return extra_options
            def live_identity(selector):
                if selector != 'live-owner' or not self.alive:
                    return None
                return dict(authenticated=True, principal='owner', profile='default')
            from .mimi_calendar_features import build as calendar_build
            calendar_services = calendar_build(live_identity, selector='live-owner', scope=scope,
                authority=self.core.tool_authority, binding_ref=self.invocation.reference,
                config_path=root/'calendar-projection.json')
            if set(options['services']) & set(calendar_services):
                raise ValueError('duplicate_calendar_service')
            options['services'].update(calendar_services)
            from adapters.personal_migration import PersonalMigrationManager
            from adapters.plugin_gateway.chat_tools import PluginChatToolBridge
            from adapters.plugin_gateway.gateway import UnifiedPluginGateway
            if 'plugin_gateway' in options['services']:
                raise ValueError('duplicate_plugin_gateway_service')
            if 'plugin_chat_tools' in options['services']:
                raise ValueError('duplicate_plugin_chat_tools_service')
            if 'personal_migration' in options['services']:
                raise ValueError('duplicate_personal_migration_service')
            self.plugin_gateway = UnifiedPluginGateway(
                state_root=root,
                core_authority=self.core.tool_authority,
            )
            self.plugin_chat_tools = PluginChatToolBridge(self.plugin_gateway)
            self.personal_migration = PersonalMigrationManager(gateway=self.plugin_gateway)
            if getattr(self.kernel, 'runner', None) is not None:
                self.kernel.runner._mimi_plugin_chat_tool_bridge = self.plugin_chat_tools
            v18_state_root = root / 'v18-state'
            v18_state_root.mkdir(mode=0o700, exist_ok=True)
            try:
                os.chmod(v18_state_root, 0o700)
            except OSError:
                pass
            def _workspace_root_for_session(auth_info, session_id):
                if not isinstance(auth_info, dict) or auth_info.get('authenticated') is not True:
                    return None
                if (auth_info.get('principal'), auth_info.get('profile')) != scope:
                    return None
                allowed = auth_info.get('allowed_sessions') or []
                if isinstance(allowed, list) and session_id not in allowed:
                    return None
                return workspace
            from deploy.mimi_cli.maps_routing import MapsRoutingService
            from deploy.mimi_cli.payment_sandbox import PaymentSandboxService
            self.maps_router = MapsRoutingService(state_db_path=v18_state_root / 'maps_state.sqlite3')
            self.payment_sandbox = PaymentSandboxService(
                state_db_path=v18_state_root / 'payment_sandbox.sqlite3',
                signing_key_path=v18_state_root / 'payment_sandbox_hmac.key',
            )
            if (self.frontend / 'server' / 'features' / 'providers_env').is_dir():
                seed_codex_oauth_default_role(
                    v18_state_root,
                    preferred_model=config['model'] if config['provider'] == 'openai-codex' else None,
                )
            options['services']['v18_state_root'] = v18_state_root
            options['services']['workspace_roots'] = _workspace_root_for_session
            options['services']['plugin_gateway'] = self.plugin_gateway
            options['services']['plugin_chat_tools'] = self.plugin_chat_tools
            options['services']['personal_migration'] = self.personal_migration
            options['services']['privacy_gateway'] = self.privacy_hook
            options['services']['privacy_gateway_settings'] = self.privacy_settings
            options['services']['privacy_controller'] = self.privacy_controller
            options['services']['local_continuous_learning'] = dict(self.continuous_learning_policy or {})
            options['services']['maps_router'] = self.maps_router
            options['services']['payment_sandbox'] = self.payment_sandbox
            options['services']['payment_handoff_readback_verifier'] = MerchantOrderReadbackVerifier(
                config.get('payment_handoff_readback'))
            app, self.ui_cleanup = build(self.core.services, self.frontend, root, config=cfg,
                application_options=options, application_options_factory=personal_options, current_identity=live_identity)
            if getattr(self.kernel, 'runner', None) is not None:
                def native_plugin_chat_identity(native_scope):
                    # Signed native validation already proves the turn/session. Resolve
                    # plugin subject from the same live host source as the browser routes.
                    if not self.alive or native_scope != scope:
                        return None
                    resolver = app.services.get('ui26.identity_for')
                    return resolver('live-owner') if callable(resolver) else None
                self.kernel.runner._mimi_plugin_chat_identity_for = native_plugin_chat_identity
            if self.ui_cleanup is not None:
                _v18_prior_cleanup = self.ui_cleanup
                def _cleanup_v18_stores():
                    for _svc_name in (
                        'providers_store', 'environments_store', 'account_auth', 'ota_client', 'maps_router',
                        'payment_sandbox', 'mimi_life', 'payment_handoff', 'apple_services', 'affiliate', 'early_access',
                    ):
                        _svc_obj = app.services.get(_svc_name)
                        _closer = getattr(_svc_obj, 'close', None)
                        if callable(_closer):
                            try:
                                _closer()
                            except Exception:
                                pass
                    _v18_prior_cleanup()
                self.ui_cleanup = _cleanup_v18_stores
            _register_payment_handoff_cancel(app)
            if app.services.get('approval') is not None and getattr(self.plugin_gateway, 'revocation_fence', None) is not None:
                app.services['approval'].revocation_fence = self.plugin_gateway.revocation_fence
            self.genui_repository = app.services['gu_renderer']
            if self.genui_repository is not None and self.payment_sandbox is not None:
                def _commerce_verifier(identity):
                    auth_principal = str((identity or {}).get('principal') or '').strip()
                    orders = {}
                    if auth_principal:
                        with self.payment_sandbox._lock:
                            oids = [
                                oid for oid, order in self.payment_sandbox._orders.items()
                                if order.principal == auth_principal
                            ]
                        for oid in oids:
                            try:
                                orders[oid] = self.payment_sandbox.get_order_readback(oid, principal=auth_principal)
                            except Exception:
                                pass
                    return {
                        'secret_key': self.payment_sandbox.signing_key,
                        'host_orders': orders,
                        'trusted_handoff': True,
                    }
                self.genui_repository.commerce_verifier = _commerce_verifier
            if personal_cleanup is not None:
                prior_cleanup = self.ui_cleanup
                def cleanup_personal():
                    try: personal_cleanup()
                    finally: prior_cleanup()
                self.ui_cleanup = cleanup_personal
            app.services['target_role'].update(mount_native(app=app, kernel=self.kernel, scope=scope, selector='live-owner', model_config=config_file))
            orchestration_gw = getattr(getattr(self.kernel, 'runner', None), '_mimi_orchestration', None)
            if orchestration_gw is not None:
                app.services['target_role']['orchestration_gateway'] = orchestration_gw
                app.services['mimi_orchestration_gateway'] = orchestration_gw
            target_role_adapter = app.services.get('target_role_adapter')
            if target_role_adapter is not None and callable(getattr(self.kernel, 'set_collab_event_sink', None)):
                self.kernel.set_collab_event_sink(target_role_adapter.publish_collab_event)
            self.enterprise.bind_application(app)
            asr_app['app'] = app
            if managed_mm is not None:
                from adapters.multimodal.ui26_asr import recovery_registry_factory
                if managed_mm is False or managed_mm.guard.status().get('state') != 'READY':
                    def unavailable_media_registry(*_args): raise ValueError('asr_mm_recovery_required')
                    app.services['attachments']._registry_type = unavailable_media_registry
                else:
                    def store_for_root(path):
                        if path != managed_mm.guard.root: raise ValueError('asr_mm_root_mismatch')
                        return managed_mm
                    app.services['attachments']._registry_type = recovery_registry_factory(store_for_root)
            raw_materials = app.services['attachments']
            from adapters.multimodal.ui26_materials import mount_c1_materials
            self.materials_mount = mount_c1_materials(app, ownership=self.enterprise.ownership, materials=raw_materials)
            if asr_model is not None:
                from .mimi_asr_features import C1ASRActionJournal, C1LocalASRMount, LocalWhisperEngine, mount_meeting_asr
                from .ui26_asr_authority import NativeASRAuthority
                from adapters.multimodal.production import ProcessingHostContext
                from adapters.secretary_school.turn_auth import TurnSigner
                materials = raw_materials
                journal = C1ASRActionJournal(self.enterprise.ownership)
                journal.install(app.services['ui26.identity_for']('live-owner'))
                def native_context(identity, row):
                    if (identity.get('principal'),identity.get('profile')) != ('owner','default'): raise PermissionError('asr_scope_denied')
                    return dict(ProcessingHostContext(owner_ref,row['session_id'],'default','mimi-asr',row['task_ref'],row['attempt_id']).to_dict(),
                        blob_root=mm.guard.root, job_store=mm, artifact_sink=mm.artifact_sink)
                def signer_for_scope(owner, chat, profile):
                    verifier = verifier_for(owner,chat,profile)
                    return TurnSigner(verifier.key,owner=owner,chat=chat,profile=profile,clock=clock) if verifier is not None else None
                authority = NativeASRAuthority(self.core.services, materials, selector_for=lambda _:'live-owner',
                    identity_for=current_asr, native_context=native_context, material_broker=root/'asr-broker.sock',
                    signer_for_scope=signer_for_scope, action_journal=journal, c1_asr_host_socket=root/'host.sock')
                self.asr_ordinary = C1LocalASRMount(app, self.core.store, materials, authority, journal, LocalWhisperEngine(asr_model))
                self.asr_meeting = mount_meeting_asr(app, self.enterprise, self.asr_ordinary)
            from .mimi_link_features import mount_local_links
            link_path = root/'link-config.json'
            link_config = json.loads(self._private(link_path)) if link_path.exists() else {}
            if not isinstance(link_config,dict) or set(link_config)-{'version','fake_ip_range'} or (link_config and link_config.get('version') != 1):
                raise ValueError('link_config_invalid')
            self.link_mount = mount_local_links(app, ownership=self.enterprise.ownership, materials=raw_materials,
                stage_root=root/'link-stage', retention_root=root/'link-retention', fake_ip_range=link_config.get('fake_ip_range'))
            from .mimi_inbox_features import mount_c1 as mount_inbox
            self.inbox_cleanup = mount_inbox(app, ownership=self.enterprise.ownership, selector='live-owner')
            from .mimi_workshop import build as build_workshop
            from server.shared.workshop_control import WorkshopError
            workshop_path = root/'workshop-config.json'
            workshop_config = json.loads(self._private(workshop_path)) if workshop_path.exists() else {}
            if (not isinstance(workshop_config, dict) or set(workshop_config) - {'version','repo_id','acceptance','delivery'}
                    or (workshop_config and workshop_config.get('version') != 1)):
                raise ValueError('workshop_configuration_invalid')
            repo_id = workshop_config.get('repo_id', 'mimi-workspace')
            native_gateway = self.kernel.runner._mimi_orchestration
            monitor_path = root/'monitor-config.json'
            monitor_github = None
            if monitor_path.exists():
                from .mimi_monitor_features import MonitorConfig, bind as bind_monitor
                monitor_config = MonitorConfig.from_mapping(json.loads(self._private(monitor_path)))
                if monitor_config.scope != tuple(scope):
                    raise ValueError('monitor_scope_must_match_current_c1')
                # Both project identifiers are trusted host configuration, never UI input.
                if workshop_config.get('repo_id') != monitor_config.repo:
                    raise ValueError('monitor_repo_must_match_workshop_repo_id')
                monitor_github, self.monitor_cleanup = bind_monitor(app,
                    profiles=app.services['mimi_profiles'], native_gateway=native_gateway,
                    config=monitor_config)
            workshop_args = dict(core_host=self.core.services, profile_host=app.services['mimi_profiles'],
                native=native_gateway.runtime, scope=scope, workspace=workspace, repo_id=repo_id,
                state_dir=root, execution_profiles=native_gateway.policy.config.get('execution_profiles', {}),
                delivery_github=monitor_github)
            try:
                # Install a baseline without authorizing any acceptance or target.
                workshop_options, workshop_cleanup = build_workshop(**workshop_args)
            except (FileNotFoundError, TimeoutError, subprocess.TimeoutExpired) as error:
                workshop_options = None
                workshop_reason = 'WORKSHOP_GIT_UNAVAILABLE'
            except ValueError as error:
                if str(error) not in ('configure_workspace_git_root', 'configure_existing_workspace'):
                    raise
                workshop_options = None
                workshop_reason = 'WORKSHOP_WORKSPACE_UNCONFIGURED'
            if workshop_options is None:
                class UnconfiguredWorkshop:
                    def call(self, operation, payload, identity):
                        if not isinstance(identity, dict) or identity.get('authenticated') is not True:
                            raise WorkshopError(401, 'AUTH_REQUIRED', 'Current host identity required.')
                        if (identity.get('principal'), identity.get('profile')) != scope:
                            raise WorkshopError(403, 'WORKSHOP_FORBIDDEN', 'Current host scope required.')
                        raise WorkshopError(503, workshop_reason, 'Configure an existing Git workspace to use workshop.')
                if 'workshop_control' in app.services:
                    raise ValueError('duplicate_workshop_service')
                app.services['workshop_control'] = UnconfiguredWorkshop()
                for service_name in ('workshop_redo_repo_id','workshop_flags_repo_id','workshop_deliver_repo_id'):
                    app.services[service_name] = repo_id
                app.services['workshop_setup'] = {'configured': False, 'reason': workshop_reason}
            else:
                optional_error = None
                if workshop_config.get('acceptance') is not None or workshop_config.get('delivery') is not None:
                    try:
                        selected, selected_cleanup = build_workshop(**workshop_args,
                            acceptance=workshop_config.get('acceptance'), delivery=workshop_config.get('delivery'))
                    except (ValueError, OSError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
                        optional_error = 'WORKSHOP_OPTIONAL_CONFIGURATION_INVALID'
                    else:
                        workshop_cleanup(); workshop_options, workshop_cleanup = selected, selected_cleanup
                if set(workshop_options['services']) & set(app.services):
                    workshop_cleanup()
                    raise ValueError('duplicate_workshop_service')
                previous_registry = app.services.get('org_formal')
                if not isinstance(previous_registry, dict):
                    workshop_cleanup(); raise ValueError('c1_registry_required_for_workshop')
                c1_raw = self._private(Path(previous_registry['registry_path']))
                profiles_raw = self._private(Path(workshop_options['registry']['registry_path']))
                c1_rows, profile_rows = json.loads(c1_raw)['seats'], json.loads(profiles_raw)['seats']
                ids = [row['id'] for row in c1_rows + profile_rows]
                if len(set(ids)) != len(ids):
                    workshop_cleanup(); raise ValueError('duplicate_combined_registry_seat')
                registry_bytes = json.dumps({'metadata': {'source': 'C1 bindings and native execution profiles',
                    'source_sha256': [hashlib.sha256(c1_raw.encode()).hexdigest(), hashlib.sha256(profiles_raw.encode()).hexdigest()]},
                    'seats': c1_rows + profile_rows}, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
                combined_path = root/('combined-registry-' + hashlib.sha256(registry_bytes).hexdigest() + '.json')
                try:
                    fd = os.open(combined_path, os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0), 0o600)
                except FileExistsError:
                    if combined_path.is_symlink() or self._private(combined_path).encode() != registry_bytes:
                        workshop_cleanup(); raise ValueError('combined_registry_content_mismatch')
                else:
                    with os.fdopen(fd, 'wb') as out: out.write(registry_bytes)
                combined_registry = dict(registry_path=combined_path, source_kind='registry',
                    source_id='C1 bindings and native execution profiles', registry_readers=[scope[0]])
                previous_target_registry = app.services['target_role'].get('registry')
                from server.features.org_formal.registry import RegistryReader
                def current_combined_registry():
                    return RegistryReader(combined_path, source_kind='registry', source_id=combined_registry['source_id']).read()
                native_workshop = workshop_options['services']['workshop_control']
                class CheckedWorkshop:
                    def __getattr__(self, name): return getattr(native_workshop, name)
                    def call(self, operation, payload, identity):
                        try:
                            return native_workshop.call(operation, payload, identity)
                        except AttributeError as error:
                            if error.name in ('set_hold', 'recheck_current_result') and not hasattr(native_gateway.runtime, error.name):
                                raise WorkshopError(503, 'NATIVE_WORKSHOP_CAPABILITY_UNAVAILABLE', 'Required native workshop capability is unavailable.') from error
                            raise
                workshop_options['services']['workshop_control'] = CheckedWorkshop()
                app.services.update(workshop_options['services'])
                app.services['org_formal'] = combined_registry
                app.services['target_role']['registry'] = current_combined_registry
                app.services['workshop_setup'] = {'configured': True, 'repo_id': repo_id,
                    'acceptance_configured': 'workshop_accept_repo_id' in workshop_options['services'],
                    'delivery_configured': workshop_config.get('delivery') is not None and optional_error is None,
                    'native_hold_available': callable(getattr(native_gateway.runtime, 'set_hold', None)),
                    'native_recheck_available': callable(getattr(native_gateway.runtime, 'recheck_current_result', None)),
                    'reason': optional_error}
                def cleanup_workshop():
                    try: workshop_cleanup()
                    finally:
                        if app.services['target_role'].get('registry') is current_combined_registry:
                            app.services['target_role']['registry'] = previous_target_registry
                        if app.services.get('org_formal') is combined_registry:
                            if previous_registry is None: app.services.pop('org_formal', None)
                            else: app.services['org_formal'] = previous_registry
                        for name, value in workshop_options['services'].items():
                            if app.services.get(name) is value: app.services.pop(name, None)
                self.workshop_cleanup = cleanup_workshop
            from .mimi_org_native_observations import install as install_org
            # The mutable host target is the very file read by U15 and U01.
            # Initialize from real C1/native declarations only, never synthetic observations.
            source_registry = app.services['org_formal']
            source_doc = json.loads(self._private(Path(source_registry['registry_path'])))
            declared = native_gateway.policy.config.get('execution_profiles', {})
            rows = list(source_doc['seats'])
            known = {row['id'] for row in rows}
            primary_seat = 'mimi' if 'mimi' in known else (next(iter(cfg['bindings'])) if cfg.get('bindings') else None)
            inherit_seat_id = 'profile-' + hashlib.sha256(b'inherit').hexdigest()[:24]
            for profile_name in sorted(declared):
                # 'inherit' is an internal default-profile alias, not a user-facing organization seat.
                if profile_name == 'inherit' and primary_seat:
                    continue
                seat = 'profile-' + hashlib.sha256(profile_name.encode()).hexdigest()[:24]
                if seat not in known:
                    rows.append(dict(id=seat, name=profile_name, layer='core', parent=None, status='active',
                        entry='declared native execution profile', profile_ref=profile_name,
                        declaration_source='mimi_orchestration.execution_profiles'))
                    known.add(seat)
            target = root/'org-seats.v1.json'
            if not target.exists():
                data = json.dumps({'metadata':{'source':'C1 bindings and native execution profiles'},'seats':rows},ensure_ascii=False,sort_keys=True).encode()
                try:
                    fd = os.open(target, os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0), 0o600)
                except FileExistsError: pass
                else:
                    with os.fdopen(fd,'wb') as stream: stream.write(data); stream.flush(); os.fsync(stream.fileno())
            if target.is_symlink(): raise ValueError('organization_target_symlink')
            target_doc = json.loads(self._private(target))
            configured = root/'organization-config.json'
            org_cfg = json.loads(self._private(configured)) if configured.exists() else {}
            if not isinstance(org_cfg,dict) or set(org_cfg)-{'version','profile_seats'} or (org_cfg and org_cfg.get('version') != 1):
                raise ValueError('organization_config_invalid')
            explicit_targets = set((org_cfg.get('profile_seats') or {}).values()) if isinstance(org_cfg, dict) else set()
            if (primary_seat and inherit_seat_id not in explicit_targets and
                    isinstance(target_doc, dict) and
                    (target_doc.get('metadata') or {}).get('source') == 'C1 bindings and native execution profiles' and
                    isinstance(target_doc.get('seats'), list)):
                cleaned_seats = [
                    r for r in target_doc['seats']
                    if not (isinstance(r, dict) and r.get('id') == inherit_seat_id and r.get('name') == 'inherit'
                            and r.get('declaration_source') == 'mimi_orchestration.execution_profiles')
                ]
                if len(cleaned_seats) != len(target_doc['seats']):
                    target_doc = {**target_doc, 'seats': cleaned_seats}
                    tmp_target = root / f'.org-seats.v1.json.{os.getpid()}.tmp'
                    fd = os.open(tmp_target, os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0), 0o600)
                    try:
                        with os.fdopen(fd,'wb') as stream:
                            stream.write(json.dumps(target_doc, ensure_ascii=False, sort_keys=True).encode())
                            stream.flush(); os.fsync(stream.fileno())
                        os.replace(tmp_target, target)
                    finally:
                        if tmp_target.exists():
                            try: tmp_target.unlink()
                            except OSError: pass
            default_mapping = {
                name: (primary_seat if name == 'inherit' and primary_seat else 'profile-' + hashlib.sha256(name.encode()).hexdigest()[:24])
                for name in declared
            }
            mapping = org_cfg.get('profile_seats', default_mapping)
            target_ids = {row['id'] for row in target_doc['seats']}
            if not set(cfg['bindings']).issubset(target_ids):
                raise ValueError('organization_target_missing_current_c1_seat')
            if not isinstance(mapping,dict) or set(mapping)-set(declared) or any(v not in target_ids for v in mapping.values()):
                raise ValueError('organization_profile_mapping_invalid')
            self.org_cleanup = install_org(app=app, native=native_gateway.runtime, profile_host=app.services['mimi_profiles'],
                core_host=self.core.services, scope=scope, config=dict(registry_path=str(target),
                registry_source_id='mimi-owned-organization', observation_source_id='native-task-events',
                write_enabled=True, source_kind='registry', profile_seats=mapping))
            old_formal, old_target = app.services['org_formal'], app.services['target_role']['registry']
            actual_formal = dict(registry_path=target, source_kind='registry', source_id='mimi-owned-organization', registry_readers=[scope[0]])
            from server.features.org_formal.registry import RegistryReader
            def actual_registry(): return RegistryReader(target, source_kind='registry', source_id='mimi-owned-organization').read()
            app.services['org_formal'] = actual_formal
            app.services['target_role']['registry'] = actual_registry
            org_stop = self.org_cleanup
            def cleanup_org():
                try: org_stop()
                finally:
                    if app.services.get('org_formal') is actual_formal: app.services['org_formal'] = old_formal
                    if app.services['target_role'].get('registry') is actual_registry: app.services['target_role']['registry'] = old_target
            self.org_cleanup = cleanup_org
            from .mimi_meeting_runtime import mount as mount_meetings
            self.meeting_cleanup = mount_meetings(app, self.enterprise, self.kernel)
            from .mimi_finance_language import FinanceLanguage, HermesSelectionModel, LanguageCoordinator, NeedsInput, format_answer
            enterprise_service = app.services['enterprise']
            # The C1 document registry adds current attachment fencing, while
            # the existing original viewer accepts the exact base registry type.
            # Forward every read/resolve to the fenced object; never widen it.
            from adapters.multimodal.ui26_materials import AttachmentDocumentRegistry, DocumentRegistry
            original_register = enterprise_service.register_original
            def register_c1_original(selector, **kwargs):
                registry = kwargs.get('registry')
                if type(registry) is AttachmentDocumentRegistry:
                    view = DocumentRegistry(registry.root, registry.owner)
                    view.row, view.resolve, view._lookup_row = registry.row, registry.resolve, registry._lookup_row
                    kwargs['registry'] = view
                return original_register(selector, **kwargs)
            enterprise_service.register_original = register_c1_original
            language = FinanceLanguage(store=self.core.store, session_context=self.enterprise.bindings.session_context,
                finance_key=enterprise_service.finance_key, revision_authorized=enterprise_service._revision_authorized,
                model=HermesSelectionModel(privacy_controller=self.privacy_controller))
            coordinator = LanguageCoordinator(language)
            lexical_selector, lexical_answerer = enterprise_service.finance_selector, enterprise_service.finance_answerer
            def finance_selector(customer, principal, question, revision):
                if coordinator._prepared is not None:
                    return coordinator.selector(customer, principal, question, revision)
                return lexical_selector(customer, principal, question, revision)
            def finance_answerer(question, evidence):
                if coordinator._prepared is not None:
                    return format_answer(question, evidence)
                return lexical_answerer(question, evidence)
            enterprise_service.finance_selector = finance_selector
            enterprise_service.finance_answerer = finance_answerer
            original_finance = app.services['enterprise_finance']
            owner = self.enterprise
            from server.features.enterprise_finance.feature import HostFinance
            class FinanceRouting(HostFinance):
                def __init__(self):
                    super().__init__(original_finance.host_call, original_finance.selector_for_auth, approval_actions=original_finance.approval_actions)
                def __getattr__(self, name): return getattr(original_finance, name)
                def call(self, operation, args, auth):
                    if operation != 'answer': return original_finance.call(operation, args, auth)
                    selector = owner._select(auth)
                    revision, question = args.get('revision'), args.get('question')
                    if not isinstance(revision, str) or not isinstance(question, str):
                        raise ValueError('invalid_finance_question')
                    if question.strip().casefold() in ('show sourced facts', '显示来源数据'):
                        with coordinator._gate: return original_finance.call(operation, args, auth)
                    with owner.core.store._lock:
                        documents = {doc for sel, doc, rev in enterprise_service._revision_sources if sel == selector and rev == revision}
                    if len(documents) != 1: raise ValueError('finance_document_ambiguous')
                    from gateway.run import _profile_runtime_scope
                    try:
                        with _profile_runtime_scope(home):
                            with coordinator.request(selector, next(iter(documents)), revision, question):
                                return original_finance.call(operation, args, auth)
                    except NeedsInput:
                        # Existing lexical selection remains a deterministic fallback.
                        try:
                            with coordinator._gate: return original_finance.call(operation, args, auth)
                        except Exception as error:
                            if isinstance(error, (ValueError, KeyError)) or getattr(error, 'code', None) == 'BAD_REQUEST':
                                from server.shared.transport import ApiError
                                raise ApiError(422, 'FINANCE_NEEDS_INPUT', '请明确指定资料中的单一事实 / Specify one fact from the document.') from None
                            raise
            app.services['enterprise_finance'] = FinanceRouting()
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
            browser = OwnedBrowser(authorize_browser,
                instance_name=os.environ.get('MIMI_WPE_LIMA_INSTANCE', 'mimi-v18-guest'),
                state_dir=root/'browser-runtime')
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
            from .native_browser_bridge import mount as mount_native_browser
            receipt_log = []
            app.services.setdefault('browser_action_receipts', receipt_log)
            def _emit_browser_ui(event):
                receipt_log.append(event)
                if len(receipt_log) > 256:
                    del receipt_log[:-256]
            app.services.setdefault('mimi_ui.emit', _emit_browser_ui)
            browser.service.payment_handoff_event_sink = app.services['mimi_ui.emit']
            native_browser = mount_native_browser(app, self.kernel, selector='live-owner')
            self.native_browser_bridge = native_browser
            browser_cleanup = self.ui_cleanup
            def cleanup_native_browser():
                try:
                    native_browser.close(); self.native_browser_bridge = None
                except BaseException as bridge_error:
                    try: browser_cleanup()
                    except BaseException as browser_error:
                        raise BaseExceptionGroup('native browser bridge and browser cleanup failed', [bridge_error, browser_error])
                    raise
                browser_cleanup()
            self.ui_cleanup = cleanup_native_browser
            from .native_gui_runtime import mount as mount_native_gui
            native_gui = mount_native_gui(app, self.kernel, private_bin_dirs=(root/'bin',))
            self.native_gui_runtime = native_gui
            from server.features.desktop_target.feature import DesktopTargets, register as register_desktop_targets
            from .desktop_window_grant import DesktopWindowGrant
            window_grant = DesktopWindowGrant(config.get('desktop_window_grant_file'),
                scope=scope, workspace=workspace, readiness=lambda env: native_gui.doctor(environment=env))
            app.services['desktop_window_grant'] = window_grant
            # Install the missing host resolver without replacing an existing authority.
            app.services.setdefault('mimi_environment', window_grant)
            # Host configuration grants desktop scope independently of remote login.
            app.services.setdefault('desktop_target.policy', dict(config.get('desktop_target') or {}))
            def current_desktop_policy(facts, sid):
                if (facts.get('principal'), facts.get('profile')) != scope:
                    return {}
                policy = app.services.get('desktop_target.policy', {})
                return policy(facts, sid) if callable(policy) else dict(policy)
            desktop_targets = DesktopTargets(app, native_gui, selector='live-owner', policy=current_desktop_policy)
            app.services['desktop_target'] = desktop_targets
            register_desktop_targets(app)  # explicit product route registration, outside legacy feature index
            self.kernel.runner._mimi_desktop_targets = desktop_targets
            gui_cleanup = self.ui_cleanup
            def cleanup_native_gui():
                try:
                    if getattr(self.kernel.runner, '_mimi_desktop_targets', None) is desktop_targets:
                        del self.kernel.runner._mimi_desktop_targets
                    app.services.pop('desktop_target', None)
                    app.services.pop('desktop_window_grant', None)
                    if app.services.get('mimi_environment') is window_grant:
                        app.services.pop('mimi_environment', None)
                    native_gui.close(); self.native_gui_runtime = None
                except BaseException as gui_error:
                    try: gui_cleanup()
                    except BaseException as browser_error:
                        raise BaseExceptionGroup('native gui runtime and browser cleanup failed', [gui_error, browser_error])
                    raise
                gui_cleanup()
            self.ui_cleanup = cleanup_native_gui
            # Stop new API work and drain synchronous handlers before teardown.
            ingress = threading.Condition()
            ingress_state = {'closing':False, 'active':0}
            handle = app.handle
            def guarded_handle(request):
                from server.shared.transport import ApiError
                from server.app import Response
                with ingress:
                    if ingress_state['closing']: raise ApiError(503, 'HOST_STOPPING', 'Runtime is stopping')
                    ingress_state['active'] += 1
                released = [False]
                def release():
                    with ingress:
                        if not released[0]:
                            released[0] = True
                            ingress_state['active'] -= 1
                            ingress.notify_all()
                class TrackedBody:
                    def __init__(self, source): self.source = source
                    def __iter__(self):
                        try: yield from self.source
                        finally: self.close()
                    def close(self):
                        try:
                            close = getattr(self.source, 'close', None)
                            if close is not None and not released[0]: close()
                        finally: release()
                    def __del__(self):
                        try: self.close()
                        except Exception: release()
                deferred = False
                try:
                    status, result = handle(request)
                    if isinstance(result, Response) and not isinstance(result.body, (bytes, str)):
                        result.body = TrackedBody(result.body)
                        deferred = True
                    return status, result
                finally:
                    if not deferred: release()
            def drain_ingress():
                with ingress:
                    ingress_state['closing'] = True
                    while ingress_state['active']: ingress.wait()
            app.handle = guarded_handle
            self.ingress_drain = drain_ingress
            return app
        except BaseException:
            try: self.close()
            except Exception: pass
            raise

    def record_subcontroller_experience_for_review(
        self,
        receipt,
        *,
        executor_kind=None,
        redactor=None,
        privacy_scope=None,
        result_rule=None,
        result_verifier=None,
        cwd=None,
        existing_messages=None,
    ):
        """Bridge verified Codex/AGY sub-controller receipts into native Hermes background_review input."""
        from .mimi_skill_features import record_subcontroller_experience_for_review as _record
        use_hook = self.privacy_hook if (self.privacy_hook is not None and privacy_scope is not None) else None
        return _record(
            receipt,
            executor_kind=executor_kind,
            redactor=redactor,
            privacy_hook=use_hook,
            privacy_scope=privacy_scope,
            result_rule=result_rule,
            result_verifier=result_verifier,
            cwd=cwd,
            existing_messages=existing_messages,
        )

    def close(self):
        # Wake joined UI readers before the existing native/HTTP drain. Node work
        # already running may finish, but cannot publish into a closed repository.
        if self.genui_repository is not None:
            self.genui_repository.close(); self.genui_repository = None
        if self.ingress_drain is not None:
            self.ingress_drain(); self.ingress_drain = None
        # Finish accepted jobs before releasing meeting, UI, kernel or Core ownership.
        if self.routines is not None:
            self.routine_close_result = self._async(self.routines.close()); self.routines = None
        if self.asr_meeting is not None:
            self.asr_meeting.close(); self.asr_meeting = None
        if self.asr_ordinary is not None:
            self.asr_ordinary.close(); self.asr_ordinary = None
        if self.link_mount is not None:
            self.link_mount.close(); self.link_mount = None
        if self.materials_mount is not None:
            self.materials_mount.close(); self.materials_mount = None
        if self.inbox_cleanup is not None:
            self.inbox_cleanup(); self.inbox_cleanup = None
        if self.org_cleanup is not None:
            self.org_cleanup(); self.org_cleanup = None
        if self.workshop_cleanup is not None:
            self.workshop_cleanup(); self.workshop_cleanup = None
        if self.monitor_cleanup is not None:
            self.monitor_cleanup(); self.monitor_cleanup = None
        if getattr(self.kernel, 'runner', None) is not None:
            self.kernel.runner._mimi_plugin_chat_tool_bridge = None
            self.kernel.runner._mimi_plugin_chat_identity_for = None
        self.personal_migration = None
        self.plugin_chat_tools = None
        if self.plugin_gateway is not None:
            self.plugin_gateway.shutdown(); self.plugin_gateway = None
        if self.meeting_cleanup is not None:
            self.meeting_cleanup(); self.meeting_cleanup = None
        # Do not close the Store if a bridge or native shutdown reports failure.
        if self.ui_cleanup is not None:
            try:
                self.ui_cleanup()
            except BaseException as ui_error:
                if self.connection_cleanup is not None:
                    try:
                        self.connection_cleanup(); self.connection_cleanup = None
                    except BaseException as connection_error:
                        raise BaseExceptionGroup('UI and connection cleanup failed', [ui_error, connection_error])
                raise
            self.ui_cleanup = None
        if self.connection_cleanup is not None:
            self.connection_cleanup(); self.connection_cleanup = None
        if self.enterprise is not None:
            self.enterprise.close(); self.enterprise = None
        if self.kernel is not None:
            self._async(self.kernel.close()); self.kernel = None
        if self.privacy_egress_uninstall is not None:
            try:
                self.privacy_egress_uninstall()
            finally:
                self.privacy_egress_uninstall = None
        self.privacy_controller = None
        self.privacy_settings = None
        self.privacy_hook = None
        self.continuous_learning_policy = None
        if self.skills is not None:
            self.skills.close(); self.skills = None
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self.loop.stop); self.thread.join(); self.loop.close()
            self.loop = self.thread = None
        if self.mcp_started:
            from tools.mcp_tool_lifecycle import shutdown_mcp_servers
            shutdown_mcp_servers(names={'assisthub-core'})
            self.mcp_started = False
        previous_multiplex_mode = getattr(self, '_previous_multiplex_mode', None)
        if previous_multiplex_mode is not None:
            from agent.secret_scope import set_multiplex_active
            set_multiplex_active(previous_multiplex_mode)
            self._previous_multiplex_mode = None
        if self.attached is not None:
            self.attached.close(); self.attached = None
        if self.invocation is not None:
            self.invocation.close(); self.invocation = None
        self.alive = False
        if self.core is not None:
            self.core.stop(); self.core = None
        if self.state is not None:
            try:
                from .cua_driver_bundle import stop_managed_daemons
                stop_managed_daemons(self.state.parent/'runtime')
            except Exception:
                pass
        for name, old in self.environment.items():
            if old is None: os.environ.pop(name, None)
            else: os.environ[name] = old
        self.environment.clear()
        if self.path_before is not None:
            sys.path[:] = self.path_before; self.path_before = None
        if self._browser_sources_lease is not None:
            self._browser_sources_lease.__exit__(None, None, None)
            self._browser_sources_lease = None
