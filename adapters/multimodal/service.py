"""MM-PROCESS/1 trusted host port. No issuer, grant cache, or read fallback."""
from copy import deepcopy
import hashlib
import json

from .production import MaterialAuthorityUnavailable, ProcessingBrokerAuthority


class ProcessingAuthorityUnavailable(MaterialAuthorityUnavailable):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      ensure_ascii=False, allow_nan=False)


def arguments_sha256(arguments):
    return hashlib.sha256(canonical(arguments).encode('utf-8')).hexdigest()


def processing_binding(ctx, material_ref, tool, arguments, attempt_id, store_epoch):
    if tool not in ('transcribe_audio', 'inspect_visual', 'parse_document'):
        raise PermissionError('processing_operation_unsupported')
    principal = {name: ctx.get(key) for name, key in (
        ('owner', 'owner_ref'), ('chat', 'chat_id'), ('profile', 'profile_ref'),
        ('host', 'host_ref'), ('task', 'task_ref'))}
    if not all(isinstance(value, str) and value.strip()
               for value in (*principal.values(), attempt_id, store_epoch)):
        raise PermissionError('trusted_processing_binding_required')
    material_ref.validate()
    return dict(contract='MM-PROCESS/1', principal=principal,
                material_ref=material_ref.to_dict(), operation=tool,
                arguments_sha256=arguments_sha256(arguments),
                attempt_id=attempt_id, store_epoch=store_epoch)


class ProcessingAuthority:
    """One invocation's immutable exact grant; every effect uses a fresh decision."""
    def __init__(self, port, envelope, binding, *, grant_ttl_s=600):
        self._lifetime = ProcessingBrokerAuthority._Lifetime(grant_ttl_s)
        ProcessingBrokerAuthority._binding(binding)
        if not all(callable(getattr(port, name, None)) for name in ('begin', 'check', 'release')):
            raise ProcessingAuthorityUnavailable('processing_authority_unconfigured')
        if not isinstance(envelope, dict) or not envelope:
            raise PermissionError('processing_envelope_required')
        self._port = port
        self._binding_json = canonical(binding)
        grant = self._call('begin', deepcopy(envelope), binding=self.binding)
        if (not isinstance(grant, dict) or set(grant) != {'ticket', 'binding', 'allowed_actions'}
                or not isinstance(grant['ticket'], str) or not grant['ticket'].strip()
                or canonical(grant['binding']) != self._binding_json
                or not isinstance(grant['allowed_actions'], (list, tuple))
                or any(action not in ('dispatch', 'resume', 'release') for action in grant['allowed_actions'])
                or len(set(grant['allowed_actions'])) != len(grant['allowed_actions'])):
            raise PermissionError('processing_grant_mismatch')
        self._ticket = grant['ticket']
        self._actions = frozenset(grant['allowed_actions'])

    @property
    def binding(self):
        return json.loads(self._binding_json)

    def _call(self, method, *args, **kwargs):
        self._lifetime.check()
        try:
            result = getattr(self._port, method)(*args, **kwargs)
        except PermissionError:
            raise
        except Exception:
            raise ProcessingAuthorityUnavailable('current_processing_authority_unavailable') from None
        self._lifetime.check()
        return result

    def require(self, action):
        if action not in self._actions:
            raise PermissionError('processing_action_denied')

    def check(self, action):
        self.require(action)
        decision = self._call('check', ticket=self._ticket, binding=self.binding, action=action)
        if (not isinstance(decision, dict) or set(decision) != {'allowed'}
                or decision['allowed'] is not True):
            raise PermissionError('current_processing_authority_required')

    def release(self):
        self.check('release')
        decision = self._call('release', ticket=self._ticket, binding=self.binding, action='release')
        if (not isinstance(decision, dict) or set(decision) != {'allowed'}
                or decision['allowed'] is not True):
            raise PermissionError('current_processing_authority_required')
