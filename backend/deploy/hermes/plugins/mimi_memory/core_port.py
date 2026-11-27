"""Host-configured concrete CoreClient ports; models select only granted scopes."""
from __future__ import annotations

import json
import hashlib
from pathlib import Path
from typing import Protocol


class CoreContextPort(Protocol):
    def get_context(self, include_historical: bool = False) -> list[dict]: ...

    def get_memory_snapshot(self) -> dict:
        """owner_ref/scope envelope, scope_revision, facts and metadata-only tombstones."""
        ...

    def replay_status(self, idempotency_key: str, payload_digest: str) -> dict:
        """Read-only owner/scope-bound lookup: recorded, conflict, or unknown."""
        ...

    def upsert_context(self, subject_key: str, summary: str, domain: str | None = None,
                       lifecycle: str = 'active', importance: str = 'medium',
                       valid_until: str | None = None, request_key: str | None = None,
                       expected_version: int | None = None, source: str = 'hermes',
                       source_ref: str | None = None,
                       expected_scope_revision: str | None = None) -> dict: ...

    def close_context(self, subject_key: str, request_key: str | None = None,
                      *, expected_version: int | None = None) -> dict: ...

    def withdraw_context(self, subject_key: str, *, expected_version: int,
                         request_key: str | None = None,
                         expected_scope_revision: str | None = None) -> dict: ...


def memory_payload_digest(operation: str, payload: dict, *, owner_ref: str, scope: str) -> str:
    """Core replay commitment for the provider's fixed write vocabulary.

    Sorted compact ASCII JSON / UTF-8 / lowercase SHA-256.
    Both the original row CAS and scope CAS are part of replay identity.
    The provider restores the original row CAS from its request metadata.
    """
    fields = {'subject_key': payload['subject_key']}
    if operation == 'upsert_context':
        fields.update(summary=payload['summary'],
                      domain=payload.get('domain') or None,
                      lifecycle=payload.get('lifecycle') or 'active',
                      importance=payload.get('importance') or 'medium',
                      valid_until=payload.get('valid_until') or None,
                      source=payload.get('source') or 'hermes:mimi_memory',
                      source_ref=payload.get('source_ref') or None)
    revision = payload.get('expected_scope_revision')
    normalized = dict(operation=operation, payload=fields,
                      expected_version=payload.get('expected_version'),
                      expected_scope_revision=revision, owner_ref=owner_ref, scope=scope)
    return hashlib.sha256(json.dumps(normalized, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=True).encode('utf-8')).hexdigest()


def validate_scope(scope: str, profile: str) -> None:
    if not isinstance(scope, str) or scope != scope.strip():
        raise ValueError('binding_invalid_scope')
    if scope in ('shared', 'work:' + profile):
        return
    if scope.startswith('shared:') and scope[7:].strip() and not any(c.isspace() for c in scope):
        return
    raise ValueError('binding_invalid_scope')


def read_binding(home: str | Path) -> dict:
    """Read only the host-owned non-secret binding; never scan legacy memories."""
    home = Path(home)
    if not home.is_absolute() or home.is_symlink() or not home.is_dir():
        raise ValueError('binding_invalid_home')
    resolved = home.resolve()
    path = resolved / 'mimi_memory.json'
    if path.is_symlink():
        raise ValueError('binding_symlink')
    try:
        binding = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError as exc:
        raise ValueError('binding_missing') from exc
    except (OSError, ValueError) as exc:
        raise ValueError('binding_invalid') from exc
    if not isinstance(binding, dict):
        raise ValueError('binding_invalid')
    for key in ('owner_ref', 'owner_user_id', 'profile', 'home'):
        value = binding.get(key)
        if not isinstance(value, str) or not value.strip() or value != value.strip():
            raise ValueError('binding_invalid_' + key)
    if any(c.isspace() for c in binding['profile']) or ':' in binding['profile']:
        raise ValueError('binding_invalid_profile')
    # Hermes multiplexes named profiles under <default-home>/profiles/<name>.
    # Only this exact native layout may cross a configured parent home.
    native_parent = (resolved.parent.name == 'profiles'
                     and resolved.name == binding['profile']
                     and binding['profile'] != 'default'
                     and not resolved.parent.is_symlink())
    for ancestor in resolved.parents:
        if (ancestor / 'mimi_memory.json').is_file() or (ancestor / 'config.yaml').is_file():
            if not (native_parent and ancestor == resolved.parent.parent):
                raise ValueError('binding_nested_home')
    declared = Path(binding['home'])
    if not declared.is_absolute() or declared.is_symlink() or declared.resolve() != resolved:
        raise ValueError('binding_home_mismatch')
    for key in ('read_scopes', 'write_scopes'):
        scopes = binding.get(key)
        if not isinstance(scopes, list) or (key == 'read_scopes' and not scopes):
            raise ValueError('binding_invalid_' + key)
        for scope in scopes:
            validate_scope(scope, binding['profile'])
        if len(set(scopes)) != len(scopes):
            raise ValueError('binding_duplicate_scope')
    # Drop every extra host field before handing the binding to a port factory.
    return {key: binding[key] for key in ('owner_ref', 'owner_user_id', 'profile',
                                         'home', 'read_scopes', 'write_scopes')}


def validate_socket_binding(binding: dict) -> dict:
    """Read trusted transport configuration, validating all grants without connecting."""
    path = Path(binding['home']) / 'mimi_memory_transport.json'
    if path.is_symlink():
        raise ValueError('memory_transport_symlink')
    try:
        config = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError as exc:
        raise ValueError('memory_transport_missing') from exc
    except (OSError, ValueError) as exc:
        raise ValueError('memory_transport_invalid') from exc
    if not isinstance(config, dict) or set(config) != {'socket_path', 'selectors'}:
        raise ValueError('memory_transport_invalid')
    socket_path, selectors = config['socket_path'], config['selectors']
    if (not isinstance(socket_path, str) or socket_path != socket_path.strip()
            or not Path(socket_path).is_absolute() or not isinstance(selectors, dict)):
        raise ValueError('memory_transport_invalid')
    allowed = set(binding['read_scopes'] + binding['write_scopes'])
    if set(selectors) != allowed:
        raise ValueError('memory_transport_mapping_missing')
    for scope, grant in selectors.items():
        validate_scope(scope, binding['profile'])
        if (not isinstance(grant, dict) or set(grant) != {'selector', 'read', 'write'}
                or not isinstance(grant['selector'], str) or not grant['selector'].strip()
                or grant['selector'] != grant['selector'].strip() or len(grant['selector']) > 256
                or type(grant['read']) is not bool or type(grant['write']) is not bool
                or not (grant['read'] or grant['write'])
                or (scope in binding['read_scopes'] and not grant['read'])
                or (scope in binding['write_scopes'] and not grant['write'])):
            raise ValueError('memory_transport_grant_invalid')
    return config


class SocketCoreContextPort:
    """No DB handle or caller-supplied identity; all calls cross Core's host socket."""
    def __init__(self, socket_path: str, selector: str, *, read: bool, write: bool):
        from assisthub_core.core_protocol import CoreClient
        self._client = CoreClient(socket_path)
        self._selector = selector
        self._read, self._write = read, write

    @property
    def can_read(self) -> bool:
        return self._read

    @property
    def can_write(self) -> bool:
        return self._write

    def _call(self, operation, args, *, write=False):
        if not (self._write if write else self._read):
            raise ValueError('memory_transport_grant_denied')
        return self._client.memory(operation, args, selector=self._selector)

    def get_context(self, include_historical=False):
        return self._call('get_context', {'include_historical': include_historical})

    def get_memory_snapshot(self):
        return self._call('get_memory_snapshot', {})

    def replay_status(self, idempotency_key, payload_digest):
        return self._call('replay_status', dict(idempotency_key=idempotency_key, payload_digest=payload_digest))

    def upsert_context(self, subject_key, summary, domain=None, lifecycle='active',
                       importance='medium', valid_until=None, request_key=None,
                       expected_version=None, source='hermes', source_ref=None, expected_scope_revision=None):
        return self._call('upsert_context', dict(subject_key=subject_key, summary=summary,
            domain=domain, lifecycle=lifecycle, importance=importance, valid_until=valid_until,
            request_key=request_key, expected_version=expected_version, source=source,
            source_ref=source_ref, expected_scope_revision=expected_scope_revision), write=True)

    def close_context(self, subject_key, request_key=None, *, expected_version=None):
        return self._call('close_context', dict(subject_key=subject_key, request_key=request_key,
                                               expected_version=expected_version), write=True)

    def withdraw_context(self, subject_key, *, expected_version, request_key=None, expected_scope_revision=None):
        return self._call('withdraw_context', dict(subject_key=subject_key,
            expected_version=expected_version, request_key=request_key,
            expected_scope_revision=expected_scope_revision), write=True)


def socket_port_factory(binding: dict, scope: str) -> CoreContextPort:
    config = validate_socket_binding(binding)
    if scope not in binding['read_scopes'] + binding['write_scopes']:
        raise ValueError('scope_denied')
    grant = config['selectors'][scope]
    return SocketCoreContextPort(config['socket_path'], grant['selector'],
                               read=grant['read'] and scope in binding['read_scopes'],
                               write=grant['write'] and scope in binding['write_scopes'])
