"""Core-owned package services; never wrap a service call in Store.command.

The socket is trusted service-group IPC, not a model/gateway authentication API.
Scope names select host-configured identities; they never carry an owner ID.
Learning registration/authorization remain in-process host-only methods.
Release dependencies must be injected by the privileged host, never from JSON.
"""
import base64
import binascii
import inspect
import os
from datetime import datetime, timezone

from .contracts import ContractError
from .research.service import ResearchService
from .resources.service import ResourceService
from .learning.service import LearningService
from .travel.contracts import TravelError
from .memory_service import MemoryService, validate_memory_bindings
from .interpretation import MailInterpretationService, StudentDeadlineService, validate_mail_bindings

SERVICE_OPS = ('research', 'resources', 'learning', 'skills_release', 'promotions', 'learning_host', 'materials', 'memory', 'state_interpretation', 'student_admin', 'material_authority')
HOST_ONLY_OPS = ('asr_archive_commit', 'learning_host', 'skills_release', 'materials', 'memory', 'state_interpretation', 'student_admin', 'material_authority')
from .core_protocol import UI26_HOST_OPS, ENTERPRISE_HOST_OPS
SERVICE_OPS += UI26_HOST_OPS + ENTERPRISE_HOST_OPS + ('asr_archive_commit',)
HOST_ONLY_OPS += UI26_HOST_OPS + ENTERPRISE_HOST_OPS
RESEARCH_OPERATIONS = frozenset(('create_research_request', 'begin_attempt',
    'cancel_research_request', 'attempt_active', 'record_research_result',
    'record_usage_refs', 'read_research_result'))
RELEASE_OPERATIONS = frozenset(('save', 'stage', 'approve', 'execute', 'recover',
                              'revoke_source', 'discovery_status'))
# Leave room for JSON/base64 and the protocol's 8 MiB line cap. Larger artifacts
# use chunked artifact_content reads; adoption above this limit is host-local only.
MAX_INLINE_BYTES = 5 * 1024 * 1024


class ServiceUnavailable(Exception):
    pass


class ServiceRejected(Exception):
    pass


def environment_scopes():
    """No implicit cross-profile identity fallback."""
    scopes = {}
    for scope, prefix in (('frugal', 'FRUGAL'), ('secretary', 'SECRETARY'),
                          ('secretary-school', 'SCHOOL'), ('default','DEFAULT')):
        owner, chat = os.environ.get(prefix+'_OWNER_ID'), os.environ.get(prefix+'_CHAT_ID')
        if owner and (scope!='default' or chat):
            scopes[scope] = {'owner': owner, 'profile': scope, 'chat': chat}
    return scopes


def _invoke(service, operation, args):
    method = getattr(service, operation)
    try:
        inspect.signature(method).bind(**args)
    except TypeError as exc:
        raise ContractError('invalid_operation_arguments') from exc
    return method(**args)


class CoreServiceHost:
    def __init__(self, store, scopes=None, release_factory=None, clock=None, p34_key=None, memory_bindings=None, mail_bindings=None, student_pack=None, student_turn_verifier=None, moodle_identity=None, material_turn_verifier=None, memory_guard=None, ui26_hosts=None):
        memory_bindings = validate_memory_bindings(memory_bindings)
        mail_bindings = validate_mail_bindings(mail_bindings)
        self.store = store
        self.ui26_hosts = dict(ui26_hosts or {})
        self.enterprise_hosts = {}
        self.asr_completion = None
        if set(self.ui26_hosts) - set(UI26_HOST_OPS):
            raise ValueError("unknown_ui26_host_domain")
        from .material_authority import MaterialAuthority
        self.material_authority = MaterialAuthority(material_turn_verifier)
        self.native_enterprise_bindings = None
        from .material_derivations import MaterialDerivations
        self.material_authority.derivations = MaterialDerivations(self.material_authority, store)
        self.material_staging_dir = os.environ.get('ASSISTHUB_MATERIAL_STAGING_DIR')
        self.material_max_bytes = 100*1024*1024
        if self.material_staging_dir is not None:
            from .store import material_staging_stat
            material_staging_stat(self.material_staging_dir)
            try:
                self.material_max_bytes = int(os.environ.get('ASSISTHUB_MATERIAL_MAX_BYTES', self.material_max_bytes))
            except ValueError as exc:
                raise ValueError('material_size_limit_config') from exc
            if self.material_max_bytes <= 0:
                raise ValueError('material_size_limit_config')

        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.memory = MemoryService(store, memory_bindings, self.clock, recovery_guard=memory_guard)
        self.mail_interpretation = MailInterpretationService(store, mail_bindings, self.clock)
        from .admin_cases import StudentAdminService
        self.student_deadline = StudentDeadlineService(store, student_pack, moodle_identity, self.clock)
        self.student_admin = StudentAdminService(store, student_pack, student_turn_verifier, self.clock, memory_guard=memory_guard)
        self.scopes = environment_scopes() if scopes is None else scopes
        self.research, self.resources, self.learning, self.promotions = {}, {}, {}, {}
        for key, identity in self.scopes.items():
            owner, profile, chat = identity['owner'], identity['profile'], identity.get('chat')
            self.research[key] = ResearchService(store, owner, profile)
            if chat:
                self.resources[key] = ResourceService(store, owner, profile, chat, self.clock)
            if profile == 'secretary-school':
                self.learning[key] = LearningService(store, owner, profile, self.clock)
            if profile == 'frugal' and chat:
                from .travel.promotion_service import PromotionCandidateService
                self.promotions[key] = PromotionCandidateService(store, owner, chat)
        self.p34=None
        if p34_key is None and os.environ.get('DEFAULT_P34_KEY_FILE'):
            from .p34 import load_service_key
            p34_key=load_service_key(os.environ['DEFAULT_P34_KEY_FILE'])
        if p34_key is not None:
            from .p34 import P34Service
            self.p34=P34Service(self,p34_key)
        self.release = release_factory(store) if release_factory else None
        if self.release is not None and self.release.store is not store:
            raise ValueError('release_must_use_core_store')

    def _scoped(self, services, scope):
        if not isinstance(scope, str) or scope not in services:
            raise ServiceUnavailable('service_scope_unconfigured')
        return services[scope]

    def register_learning_artifact(self, scope, **args):
        """Host-only: verified P4/upload reader, not a wire operation."""
        return self._scoped(self.learning, scope).register_artifact(**args)

    def authorize_learning(self, scope, **args):
        """Host-only: authenticated gateway event, never model-provided identity."""
        return self._scoped(self.learning, scope).trusted_enrollment(**args)

    def bind_ui26(self, domain, handler):
        """Privileged root composition only; never a socket/tool operation."""
        if domain not in UI26_HOST_OPS or domain in self.ui26_hosts or not callable(handler):
            raise ValueError('invalid_or_duplicate_ui26_host_binding')
        self.ui26_hosts[domain] = handler

    def bind_enterprise(self, domain, handler):
        """Install a trusted host handler; never exposed as a wire operation."""
        if domain not in ENTERPRISE_HOST_OPS or domain in self.enterprise_hosts or not callable(handler):
            raise ValueError('invalid_or_duplicate_enterprise_host_binding')
        self.enterprise_hosts[domain] = handler

    def install_native_enterprise_bindings(self, bindings):
        from deploy.mimi_cli.enterprise_native_context import NativeEnterpriseIdentityBindings
        if (type(bindings) is not NativeEnterpriseIdentityBindings or
                bindings.material_authority is not self.material_authority or self.native_enterprise_bindings is not None):
            raise ValueError('invalid_native_enterprise_bindings')
        self.native_enterprise_bindings=bindings

    def call(self, domain, request, *, privileged=False, p34_authenticated=False, connection=None):
        if domain in HOST_ONLY_OPS and not privileged:
            raise ServiceRejected("host_channel_required")
        if domain == 'asr_archive_commit':
            if self.asr_completion is None: raise ServiceUnavailable('asr_completion_unconfigured')
            return self.asr_completion.call(request)
        if domain in ENTERPRISE_HOST_OPS:
            handler = self.enterprise_hosts.get(domain)
            if handler is None:
                raise ServiceUnavailable('enterprise_host_unconfigured:' + domain)
            return handler(request)
        if domain in UI26_HOST_OPS:
            handler = self.ui26_hosts.get(domain)
            if handler is None:
                raise ServiceUnavailable('ui26_host_unconfigured:' + domain)
            return handler(request)
        if domain == 'material_authority':
            if connection is None:
                raise ServiceRejected('held_material_host_connection_required')
            if (not isinstance(request,dict) or set(request) != {'operation','args'} or
                    not isinstance(request['args'],dict)):
                raise ContractError('invalid_material_authority_request')
            if request['operation']=='enterprise_projection':
                args=request['args']
                if (set(args)!={'selector'} or type(args['selector']) is not str or
                        not args['selector'] or args['selector']!=args['selector'].strip()):
                    raise ContractError('invalid_enterprise_projection_request')
                authority=self.material_authority
                with authority._fence(),authority.lock:
                    row=authority.grants.get(args['selector'])
                    if row is None or row['connection'] is not connection:raise ServiceRejected('current_native_source_required')
                    try:authority._grant(row['binding'])
                    except PermissionError:raise ServiceRejected('current_native_source_required') from None
                    if self.native_enterprise_bindings is None:raise ServiceUnavailable('enterprise_native_projection_unconfigured')
                    projection=self.native_enterprise_bindings.read(row)
                    if projection is None:raise ServiceUnavailable('enterprise_native_projection_unconfigured')
                    return projection
            from .material_authority import AuthorityUnavailable
            try:
                return self.material_authority.call(request['operation'],request['args'],connection)
            except AuthorityUnavailable as exc:
                raise ServiceUnavailable(str(exc)) from exc
            except PermissionError as exc:
                raise ServiceRejected(str(exc)) from exc
        if domain == 'student_admin':
            if (not isinstance(request, dict) or set(request) != {'scope','operation','args'}
                    or not isinstance(request['operation'],str) or not isinstance(request['args'],dict)):
                raise ContractError('invalid_student_admin_request')
            return self.student_admin.call(request['operation'],request['args'],request['scope'])
        if domain == 'state_interpretation':
            if (not isinstance(request, dict) or set(request) != {'scope', 'operation', 'args'}
                    or not isinstance(request['operation'], str) or not isinstance(request['args'], dict)):
                raise ContractError('invalid_mail_producer_request')
            if request['operation'] == 'submit_student_deadline':
                return self.student_deadline.call(request['args'], request['scope'], privileged=privileged)
            return self.mail_interpretation.call(request['operation'], request['args'], request['scope'],
                                                 privileged=privileged)
        if domain == 'memory':
            if (not isinstance(request, dict) or set(request) != {'selector', 'operation', 'args'}
                    or not isinstance(request['operation'], str) or not isinstance(request['args'], dict)):
                raise ContractError('invalid_memory_request')
            if getattr(self.memory.recovery_guard, 'recovery_quarantined', False):
                raise ServiceUnavailable('memory_recovery_quarantined')
            try:
                return self.memory.call(request['operation'], request['args'], request['selector'])
            except ContractError:
                raise
            except (ValueError, LookupError, PermissionError, TypeError) as exc:
                raise ServiceRejected(str(exc)) from exc
        if not isinstance(request, dict) or set(request) - {'scope', 'operation', 'args'}:
            raise ContractError('invalid_service_request')
        operation, args = request.get('operation'), request.get('args', {})
        if not isinstance(operation, str) or not isinstance(args, dict):
            raise ContractError('operation_and_args_required')
        if request.get('scope')=='default' and not p34_authenticated:
            raise ServiceRejected('trusted_ingress_required')
        try:
            if domain == 'materials':
                if request.get('scope') is not None:
                    raise ContractError('material_scope_is_host_configured')
                if operation != 'adopt_original':
                    raise ContractError('unknown_material_operation')
                if self.material_staging_dir is None:
                    raise ServiceUnavailable('material_staging_unconfigured')
                if set(args) != {'staged_name', 'declared_mime', 'original_name', 'source_ref'}:
                    raise ContractError('invalid_material_arguments')
                return self.store.adopt_original(self.material_staging_dir, **args,
                                                 max_bytes=self.material_max_bytes)
            if domain == 'learning_host':
                service = self._scoped(self.learning, request.get('scope'))
                if operation not in ('register_artifact','trusted_enrollment'):
                    raise ContractError('unknown_learning_host_operation')
                return _invoke(service, operation, args)
            if domain == 'skills_release':
                if request.get('scope') is not None:
                    raise ContractError('release_scope_is_host_configured')
                if operation not in RELEASE_OPERATIONS:
                    raise ContractError('unknown_release_operation')
                if self.release is None:
                    raise ServiceUnavailable('skill_release_dependencies_unconfigured')
                if 'now' in args:
                    raise ContractError('untrusted_clock')
                values = dict(args)
                if operation in ('stage','approve','execute','recover','revoke_source'):
                    values['now'] = self.clock()
                return _invoke(self.release, operation, values)
            if domain not in SERVICE_OPS:
                raise ContractError('unknown_service')
            service = self._scoped(getattr(self, domain), request.get('scope'))
            if domain == 'research':
                if operation not in RESEARCH_OPERATIONS:
                    raise ContractError('unknown_research_operation')
                return _invoke(service, operation, args)
            if domain == 'resources':
                return self._resource(service, operation, args)
            return service.call(operation, args)
        except TravelError as exc:
            raise ServiceRejected(str(exc)) from exc
        except ContractError:
            raise
        except (ValueError, LookupError, PermissionError, TypeError) as exc:
            # Validation/authorization/stale-attempt refusals are not INTERNAL.
            # Preserve the package's domain reason; clients must not assume retry.
            raise ServiceRejected(str(exc)) from exc

    def _resource(self, service, operation, args):
        if operation == 'artifact_content':
            if set(args) - {'artifact_id','offset','length'} or 'artifact_id' not in args:
                raise ContractError('invalid_content_arguments')
            offset, length = args.get('offset', 0), args.get('length', MAX_INLINE_BYTES)
            if type(offset) is not int or offset < 0 or type(length) is not int or not 1 <= length <= MAX_INLINE_BYTES:
                raise ContractError('invalid_content_range')
            content = service.artifact_content(args['artifact_id'])
            return {'content_b64':base64.b64encode(content[offset:offset+length]).decode('ascii'),
                    'offset':offset, 'total_bytes':len(content), 'eof':offset+length >= len(content)}
        if operation == 'adopt_artifact':
            if 'content' in args or not isinstance(args.get('content_b64'), str):
                raise ContractError('content_b64_required')
            a = dict(args)
            encoded = a.pop('content_b64')
            if len(encoded) > 4*((MAX_INLINE_BYTES+2)//3):
                raise ContractError('inline_resource_limit')
            try:
                content = base64.b64decode(encoded, validate=True)
            except (ValueError, binascii.Error) as exc:
                raise ContractError('invalid_content_base64') from exc
            if not 0 < len(content) <= MAX_INLINE_BYTES:
                raise ContractError('inline_resource_limit')
            a['content'] = content
            return service.call(operation, a)
        return service.call(operation, args)
