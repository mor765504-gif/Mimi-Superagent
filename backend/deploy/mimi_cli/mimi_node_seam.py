"""Minimal remote/local node registration, heartbeat, capability, lease, and artifact seam (VNext17 Seam-5).

Scope and honesty boundary:
- P0: Local host + VM/sandbox environment identity parity, fenced leasing, per-desktop/per-VM
  resource conflict serialization, and SHA-256 content-addressed artifact exchange without
  introducing a second SQLite database or modifying AssistHub Core schema.
- P1: Explicit remote node registration/heartbeat/capability/lease/artifact contract ready to
  bind to a real authorized remote transport (e.g., MacBook -> Mini or Linux worker). When no
  remote executor/transport is configured, dispatch fails explicitly (`remote_transport_unconfigured`)
  and NEVER silently falls back to `node:local` or `host`, and NEVER claims a full cluster.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import time
import urllib.parse
import uuid

NODE_SEAM_CONTRACT = 'mimi-node-seam/1'
VALID_OS = frozenset({'darwin', 'linux', 'windows'})
VALID_ARCH = frozenset({'arm64', 'x86_64'})
VALID_TRANSPORTS = frozenset({'local', 'unix_socket', 'https_mtls', 'ssh_tunnel', 'unconfigured'})
VALID_CAPABILITIES = frozenset({'shell', 'files', 'browser', 'gui', 'vm', 'sandbox'})
VALID_ENV_KINDS = frozenset({'host', 'vm', 'sandbox'})
VALID_LIFECYCLE_STATES = frozenset({
    'creating',
    'ready',
    'running',
    'stopping',
    'stopped',
    'destroyed',
    'error',
})
READY_LIFECYCLE_STATES = frozenset({'ready', 'running'})
VALID_TASK_KINDS = frozenset({'shell', 'files', 'browser', 'gui'})
PROHIBITED_SECRET_KEYS = frozenset({
    'api_key',
    'password',
    'passwd',
    'pwd',
    'token',
    'access_token',
    'refresh_token',
    'id_token',
    'cookie',
    'cookies',
    'set_cookie',
    'secret',
    'credential',
    'credentials',
    'authorization',
    'auth_header',
    'private_key',
})

_NODE_ID_RE = re.compile(r'^node:[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')
_ENV_ID_RE = re.compile(r'^env:(host|vm|sandbox):[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')
_SAFE_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$')
_SAFE_FILENAME_RE = re.compile(r'^[A-Za-z0-9._-]{1,128}$')


class NodeSeamError(ValueError):
    """Finite machine-readable error for node/lease/artifact seam operations."""

    def __init__(self, code: str, message: str | None = None, *, status: int = 400):
        super().__init__(message or code)
        self.code = code
        self.status = status


def canonical_json(obj) -> str:
    """Match assisthub_core.contracts.canonical_json and adapters/spool-node/spool.mjs."""
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def content_hash(obj) -> str:
    digest = hashlib.sha256(canonical_json(obj).encode('utf-8')).hexdigest()
    return f'sha256:{digest}'


def bytes_sha256(data: bytes) -> str:
    return 'sha256:' + hashlib.sha256(data).hexdigest()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(65536), b''):
            digest.update(chunk)
    return 'sha256:' + digest.hexdigest()


def _reject_secret_keys(value, *, depth: int = 0) -> None:
    if depth > 12:
        raise NodeSeamError('payload_nesting_exceeded', status=400)
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str):
                raise NodeSeamError('invalid_payload_key', status=400)
            if k.lower() in PROHIBITED_SECRET_KEYS:
                raise NodeSeamError('secret_field_forbidden', f'Prohibited secret field: {k}', status=400)
            _reject_secret_keys(v, depth=depth + 1)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_secret_keys(item, depth=depth + 1)


def validate_node_id(node_id: str) -> str:
    if not isinstance(node_id, str) or not _NODE_ID_RE.fullmatch(node_id):
        raise NodeSeamError('invalid_node_id', 'node_id must match node:<stable-id>', status=400)
    return node_id


def validate_environment_id(environment_id: str) -> tuple[str, str]:
    if not isinstance(environment_id, str):
        raise NodeSeamError('invalid_environment_id', 'environment_id must be a string', status=400)
    match = _ENV_ID_RE.fullmatch(environment_id)
    if not match:
        raise NodeSeamError(
            'invalid_environment_id',
            'environment_id must match env:<host|vm|sandbox>:<stable-id>',
            status=400,
        )
    return environment_id, match.group(1)


def _validate_safe_id(value: str, code: str) -> str:
    if not isinstance(value, str) or not _SAFE_ID_RE.fullmatch(value):
        raise NodeSeamError(code, status=400)
    return value


def _validate_filename(filename: str) -> str:
    if (
        not isinstance(filename, str)
        or not _SAFE_FILENAME_RE.fullmatch(filename)
        or filename in ('.', '..')
        or '..' in filename
    ):
        raise NodeSeamError('invalid_artifact_filename', status=400)
    return filename


def _validate_capabilities(capabilities) -> list[str]:
    if not isinstance(capabilities, (list, tuple, set, frozenset)):
        raise NodeSeamError('invalid_capabilities', status=400)
    out = []
    for cap in capabilities:
        if not isinstance(cap, str) or cap not in VALID_CAPABILITIES:
            raise NodeSeamError('unsupported_capability', f'Unsupported capability: {cap!r}', status=400)
        if cap not in out:
            out.append(cap)
    return sorted(out)


def _validate_endpoint(endpoint: str | None, transport: str) -> str | None:
    if endpoint is None or endpoint == '':
        return None
    if not isinstance(endpoint, str) or len(endpoint) > 256:
        raise NodeSeamError('invalid_endpoint', status=400)
    if transport == 'unix_socket':
        p = Path(endpoint)
        if not p.is_absolute() or '..' in p.parts:
            raise NodeSeamError('invalid_unix_socket_endpoint', status=400)
        return str(p)
    parsed = urllib.parse.urlsplit(endpoint)
    if (
        parsed.scheme not in ('http', 'https', 'ssh')
        or not parsed.netloc
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise NodeSeamError('invalid_endpoint_url', status=400)
    return endpoint.rstrip('/')


def validate_environment_descriptor(env: dict, *, expected_node_id: str | None = None) -> dict:
    """Validate and normalize a Seam-4 unified environment identity descriptor."""
    if not isinstance(env, dict):
        raise NodeSeamError('invalid_environment_descriptor', status=400)
    _reject_secret_keys(env)
    env_id, prefix_kind = validate_environment_id(env.get('environment_id'))
    node_id = validate_node_id(env.get('node_id') or expected_node_id or '')
    if expected_node_id is not None and node_id != expected_node_id:
        raise NodeSeamError('environment_node_mismatch', status=400)
    kind = env.get('kind', prefix_kind)
    if kind not in VALID_ENV_KINDS or kind != prefix_kind:
        raise NodeSeamError('environment_kind_mismatch', status=400)
    provider = env.get('provider')
    if not isinstance(provider, str) or not provider.strip() or len(provider) > 64:
        raise NodeSeamError('invalid_environment_provider', status=400)
    provider = provider.strip()
    os_name = env.get('os')
    arch = env.get('arch')
    if os_name not in VALID_OS or arch not in VALID_ARCH:
        raise NodeSeamError('invalid_environment_platform', status=400)
    capabilities = _validate_capabilities(env.get('capabilities', ()))
    # Seam-4 honesty rule: historical MTS-1 is an offline terminal sandbox, never a VM/GUI/browser host.
    if provider == 'mts1':
        if kind != 'sandbox' or any(c in ('gui', 'browser', 'vm') for c in capabilities):
            raise NodeSeamError('mts1_sandbox_boundary_violation', status=400)
    lifecycle_state = env.get('lifecycle_state', 'ready')
    if lifecycle_state not in VALID_LIFECYCLE_STATES:
        raise NodeSeamError('invalid_lifecycle_state', status=400)
    workspace_root = env.get('workspace_root', '')
    handoff_dir = env.get('handoff_dir', '')
    for field_name, path_val in (('workspace_root', workspace_root), ('handoff_dir', handoff_dir)):
        if path_val != '' and (not isinstance(path_val, str) or not Path(path_val).is_absolute() or '..' in Path(path_val).parts):
            raise NodeSeamError(f'invalid_{field_name}', status=400)
    return {
        'environment_id': env_id,
        'node_id': node_id,
        'kind': kind,
        'provider': provider,
        'os': os_name,
        'arch': arch,
        'capabilities': capabilities,
        'lifecycle_state': lifecycle_state,
        'workspace_root': workspace_root,
        'handoff_dir': handoff_dir,
    }


def _ensure_private_dir(path: Path) -> Path:
    resolved = path.expanduser().resolve()
    resolved.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = resolved.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or (info.st_mode & 0o077):
        raise NodeSeamError('private_state_dir_required', status=403)
    return resolved


def _write_private_bytes(path: Path, raw: bytes) -> None:
    fd, tmp = tempfile.mkstemp(prefix='.node-seam-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as out:
            os.fchmod(out.fileno(), 0o600)
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _infer_resource_key(capabilities: list[str], explicit: str | None) -> str:
    if explicit is not None:
        if not isinstance(explicit, str) or not _SAFE_ID_RE.fullmatch(explicit):
            raise NodeSeamError('invalid_resource_key', status=400)
        return explicit
    if 'gui' in capabilities:
        return 'gui_desktop'
    if 'browser' in capabilities:
        return 'browser'
    return 'shell'


def _default_capacities() -> dict[str, int]:
    return {'gui_desktop': 1, 'browser': 4, 'shell': 4, 'files': 4}


def _validate_capacities(raw: dict | None) -> dict[str, int]:
    caps = _default_capacities()
    if raw is None:
        return caps
    if not isinstance(raw, dict):
        raise NodeSeamError('invalid_resource_capacities', status=400)
    for k, v in raw.items():
        if not isinstance(k, str) or not _SAFE_ID_RE.fullmatch(k) or type(v) is not int or not 1 <= v <= 64:
            raise NodeSeamError('invalid_resource_capacity_entry', status=400)
        caps[k] = v
    return caps


class NodeSeamRegistry:
    """Minimal node registration, heartbeat, capability, lease, and artifact exchange coordinator."""

    def __init__(
        self,
        state_root: Path | str | None = None,
        *,
        clock=None,
        heartbeat_ttl: float = 30.0,
        offline_ttl: float = 90.0,
    ):
        if heartbeat_ttl <= 0 or offline_ttl < heartbeat_ttl:
            raise NodeSeamError('invalid_heartbeat_ttl', status=400)
        self._clock = clock or time.time
        self.heartbeat_ttl = float(heartbeat_ttl)
        self.offline_ttl = float(offline_ttl)
        self._lock = threading.RLock()
        self.state_root = Path(state_root).expanduser() if state_root is not None else None
        self._seam_dir: Path | None = None
        self._state_path: Path | None = None
        self._artifacts_dir: Path | None = None
        self._memory_artifacts: dict[str, bytes] = {}
        self._state = {
            'contract': NODE_SEAM_CONTRACT,
            'nodes': {},
            'leases': {},
            'lease_requests': {},
            'fence_counters': {},
            'artifacts': {},
        }
        if self.state_root is not None:
            root = _ensure_private_dir(self.state_root)
            self._seam_dir = _ensure_private_dir(root / 'node-seam')
            self._artifacts_dir = _ensure_private_dir(self._seam_dir / 'artifacts')
            self._state_path = self._seam_dir / 'state.json'
            if self._state_path.exists() or self._state_path.is_symlink():
                self._load()

    def _load(self) -> None:
        assert self._state_path is not None
        info = self._state_path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or (info.st_mode & 0o077):
            raise NodeSeamError('private_state_file_required', status=403)
        data = json.loads(self._state_path.read_text(encoding='utf-8'))
        if not isinstance(data, dict) or data.get('contract') != NODE_SEAM_CONTRACT:
            raise NodeSeamError('invalid_node_seam_state', status=500)
        for key in ('nodes', 'leases', 'lease_requests', 'fence_counters', 'artifacts'):
            if not isinstance(data.get(key), dict):
                raise NodeSeamError('invalid_node_seam_state', status=500)
        self._state = data

    def _save(self) -> None:
        if self._state_path is None:
            return
        raw = (json.dumps(self._state, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode('utf-8')
        _write_private_bytes(self._state_path, raw)

    def _now(self) -> float:
        return float(self._clock())

    def _node_status_unlocked(self, node: dict, now: float) -> str:
        age = now - float(node['last_heartbeat_at'])
        if age <= self.heartbeat_ttl:
            return 'online'
        if age <= self.offline_ttl:
            return 'stale'
        return 'offline'

    def register_node(
        self,
        *,
        node_id: str,
        display_name: str,
        os_name: str,
        arch: str,
        transport: str = 'local',
        endpoint: str | None = None,
        capabilities=(),
        environments=(),
        resource_capacities: dict | None = None,
        metadata: dict | None = None,
    ) -> dict:
        validate_node_id(node_id)
        if not isinstance(display_name, str) or not display_name.strip() or len(display_name) > 128:
            raise NodeSeamError('invalid_display_name', status=400)
        if os_name not in VALID_OS or arch not in VALID_ARCH:
            raise NodeSeamError('invalid_platform', status=400)
        if transport not in VALID_TRANSPORTS:
            raise NodeSeamError('invalid_transport', status=400)
        clean_endpoint = _validate_endpoint(endpoint, transport)
        clean_caps = _validate_capabilities(capabilities)
        clean_capacities = _validate_capacities(resource_capacities)
        clean_meta = dict(metadata or {})
        _reject_secret_keys(clean_meta)

        env_map: dict[str, dict] = {}
        for raw_env in environments:
            norm = validate_environment_descriptor(raw_env, expected_node_id=node_id)
            if norm['environment_id'] in env_map:
                raise NodeSeamError('duplicate_environment_id', status=400)
            env_map[norm['environment_id']] = norm

        with self._lock:
            now = self._now()
            existing = self._state['nodes'].get(node_id)
            reg_rev = (int(existing['registration_revision']) + 1) if existing else 1
            cap_rev = (int(existing['capability_revision']) + 1) if existing else 1
            hb_seq = int(existing['heartbeat_seq']) if existing else 0
            node = {
                'node_id': node_id,
                'display_name': display_name.strip(),
                'os': os_name,
                'arch': arch,
                'transport': transport,
                'endpoint': clean_endpoint,
                'capabilities': clean_caps,
                'environments': env_map,
                'resource_capacities': clean_capacities,
                'metadata': clean_meta,
                'registration_revision': reg_rev,
                'capability_revision': cap_rev,
                'heartbeat_seq': hb_seq,
                'registered_at': existing['registered_at'] if existing else now,
                'last_heartbeat_at': now,
                'active_leases': list(existing.get('active_leases', [])) if existing else [],
                'load_metrics': None,
            }
            self._state['nodes'][node_id] = node
            self._save()
            out = deepcopy(node)
            out['status'] = self._node_status_unlocked(node, now)
            return out

    def record_heartbeat(
        self,
        node_id: str,
        *,
        heartbeat_seq: int,
        active_leases: list[str] | None = None,
        load_metrics: dict | None = None,
        environment_states: dict[str, str] | None = None,
    ) -> dict:
        validate_node_id(node_id)
        if type(heartbeat_seq) is not int or heartbeat_seq < 1:
            raise NodeSeamError('invalid_heartbeat_seq', status=400)
        if load_metrics is not None:
            if not isinstance(load_metrics, dict):
                raise NodeSeamError('invalid_load_metrics', status=400)
            _reject_secret_keys(load_metrics)
        if active_leases is not None:
            if not isinstance(active_leases, list) or any(not isinstance(x, str) for x in active_leases):
                raise NodeSeamError('invalid_active_leases', status=400)

        with self._lock:
            node = self._state['nodes'].get(node_id)
            if node is None:
                raise NodeSeamError('node_not_found', status=404)
            if heartbeat_seq <= int(node['heartbeat_seq']):
                raise NodeSeamError('stale_heartbeat_seq', status=409)
            if environment_states is not None:
                if not isinstance(environment_states, dict):
                    raise NodeSeamError('invalid_environment_states', status=400)
                for env_id, lc_state in environment_states.items():
                    if env_id not in node['environments']:
                        raise NodeSeamError('environment_not_found', status=404)
                    if lc_state not in VALID_LIFECYCLE_STATES:
                        raise NodeSeamError('invalid_lifecycle_state', status=400)
                for env_id, lc_state in environment_states.items():
                    node['environments'][env_id]['lifecycle_state'] = lc_state
            now = self._now()
            node['heartbeat_seq'] = heartbeat_seq
            node['last_heartbeat_at'] = now
            if active_leases is not None:
                node['active_leases'] = list(active_leases)
            # Keep unknown/missing metrics as None, never coerce to 0.
            node['load_metrics'] = deepcopy(load_metrics) if load_metrics is not None else None
            self._save()
            return {
                'contract': NODE_SEAM_CONTRACT,
                'node_id': node_id,
                'heartbeat_seq': heartbeat_seq,
                'status': self._node_status_unlocked(node, now),
                'observed_at': now,
                'active_leases': list(node['active_leases']),
                'load_metrics': deepcopy(node['load_metrics']),
            }

    def advertise_capabilities(
        self,
        node_id: str,
        *,
        capabilities=None,
        environments=None,
        resource_capacities: dict | None = None,
    ) -> dict:
        validate_node_id(node_id)
        with self._lock:
            node = self._state['nodes'].get(node_id)
            if node is None:
                raise NodeSeamError('node_not_found', status=404)
            if capabilities is not None:
                node['capabilities'] = _validate_capabilities(capabilities)
            if resource_capacities is not None:
                node['resource_capacities'] = _validate_capacities(resource_capacities)
            if environments is not None:
                env_map: dict[str, dict] = {}
                for raw_env in environments:
                    norm = validate_environment_descriptor(raw_env, expected_node_id=node_id)
                    if norm['environment_id'] in env_map:
                        raise NodeSeamError('duplicate_environment_id', status=400)
                    env_map[norm['environment_id']] = norm
                node['environments'] = env_map
            node['capability_revision'] = int(node['capability_revision']) + 1
            self._save()
            now = self._now()
            out = deepcopy(node)
            out['status'] = self._node_status_unlocked(node, now)
            return out

    def node_status(self, node_id: str) -> str:
        validate_node_id(node_id)
        with self._lock:
            node = self._state['nodes'].get(node_id)
            if node is None:
                raise NodeSeamError('node_not_found', status=404)
            return self._node_status_unlocked(node, self._now())

    def discover_environments(
        self,
        *,
        required_capabilities=None,
        kind: str | None = None,
        node_id: str | None = None,
        only_ready: bool = True,
    ) -> list[dict]:
        req_caps = set(_validate_capabilities(required_capabilities)) if required_capabilities is not None else set()
        if kind is not None and kind not in VALID_ENV_KINDS:
            raise NodeSeamError('invalid_environment_kind', status=400)
        if node_id is not None:
            validate_node_id(node_id)
        with self._lock:
            now = self._now()
            matches = []
            for nid in sorted(self._state['nodes']):
                if node_id is not None and nid != node_id:
                    continue
                node = self._state['nodes'][nid]
                n_status = self._node_status_unlocked(node, now)
                if only_ready and n_status != 'online':
                    continue
                for env_id in sorted(node['environments']):
                    env = node['environments'][env_id]
                    if kind is not None and env['kind'] != kind:
                        continue
                    if only_ready and env['lifecycle_state'] not in READY_LIFECYCLE_STATES:
                        continue
                    if req_caps and not req_caps.issubset(set(env['capabilities'])):
                        continue
                    entry = deepcopy(env)
                    entry['node_status'] = n_status
                    entry['transport'] = node['transport']
                    entry['registration_revision'] = node['registration_revision']
                    matches.append(entry)
            return matches

    def _find_environment_unlocked(self, environment_id: str, node_id: str | None = None) -> tuple[dict, dict]:
        validate_environment_id(environment_id)
        if node_id is not None:
            validate_node_id(node_id)
            node = self._state['nodes'].get(node_id)
            if node is None:
                raise NodeSeamError('node_not_found', status=404)
            env = node['environments'].get(environment_id)
            if env is None:
                raise NodeSeamError('environment_not_found', status=404)
            return node, env
        found = []
        for node in self._state['nodes'].values():
            if environment_id in node['environments']:
                found.append((node, node['environments'][environment_id]))
        if not found:
            raise NodeSeamError('environment_not_found', status=404)
        if len(found) > 1:
            raise NodeSeamError('ambiguous_environment_id_specify_node', status=409)
        return found[0]

    def _reconcile_expired_unlocked(self, now: float) -> list[dict]:
        changed = []
        for lease in self._state['leases'].values():
            if lease['state'] != 'active':
                continue
            node = self._state['nodes'].get(lease['node_id'])
            n_status = self._node_status_unlocked(node, now) if node is not None else 'offline'
            if now >= float(lease['expires_at']):
                lease['state'] = 'expired'
                lease['expired_at'] = now
                lease['outcome'] = 'unknown'
                lease['expiry_reason'] = 'lease_ttl_elapsed'
                changed.append(deepcopy(lease))
            elif n_status == 'offline':
                lease['state'] = 'expired'
                lease['expired_at'] = now
                lease['outcome'] = 'unknown'
                lease['expiry_reason'] = 'node_offline'
                changed.append(deepcopy(lease))
        return changed

    def reconcile_expired_leases(self) -> list[dict]:
        with self._lock:
            changed = self._reconcile_expired_unlocked(self._now())
            if changed:
                self._save()
            return changed

    def acquire_lease(
        self,
        *,
        environment_id: str,
        session_id: str,
        run_id: str,
        owner_client: str,
        request_key: str,
        resource_key: str | None = None,
        capabilities=(),
        ttl_seconds: float = 60.0,
        node_id: str | None = None,
    ) -> dict:
        validate_environment_id(environment_id)
        _validate_safe_id(session_id, 'invalid_session_id')
        _validate_safe_id(run_id, 'invalid_run_id')
        _validate_safe_id(owner_client, 'invalid_owner_client')
        _validate_safe_id(request_key, 'invalid_request_key')
        req_caps = _validate_capabilities(capabilities)
        res_key = _infer_resource_key(req_caps, resource_key)
        if type(ttl_seconds) not in (int, float) or not 1.0 <= float(ttl_seconds) <= 3600.0:
            raise NodeSeamError('invalid_lease_ttl', status=400)

        with self._lock:
            now = self._now()
            self._reconcile_expired_unlocked(now)
            existing_id = self._state['lease_requests'].get(request_key)
            if existing_id is not None:
                existing = self._state['leases'][existing_id]
                same = (
                    existing['environment_id'] == environment_id
                    and existing['session_id'] == session_id
                    and existing['run_id'] == run_id
                    and existing['owner_client'] == owner_client
                    and existing['resource_key'] == res_key
                    and existing['capabilities'] == req_caps
                    and (node_id is None or existing['node_id'] == node_id)
                )
                if not same:
                    raise NodeSeamError('lease_request_key_conflict', status=409)
                return deepcopy(existing)

            node, env = self._find_environment_unlocked(environment_id, node_id=node_id)
            n_status = self._node_status_unlocked(node, now)
            if n_status != 'online':
                raise NodeSeamError('node_not_online', f"Node {node['node_id']} is {n_status}", status=503)
            if env['lifecycle_state'] not in READY_LIFECYCLE_STATES:
                raise NodeSeamError(
                    'environment_not_ready',
                    f"Environment {environment_id} is {env['lifecycle_state']}",
                    status=503,
                )
            env_caps = set(env['capabilities'])
            node_caps = set(node['capabilities'])
            for cap in req_caps:
                if cap not in env_caps or (node_caps and cap not in node_caps):
                    raise NodeSeamError(
                        'environment_capability_unsupported',
                        f"Environment {environment_id} does not support {cap}",
                        status=400,
                    )

            # Shared host desktop serializes by (node_id, resource_key); isolated VM/sandbox
            # serializes per (node_id, environment_id, resource_key) so two VMs run concurrently.
            capacity = int(node['resource_capacities'].get(res_key, 1))
            active_count = 0
            for lease in self._state['leases'].values():
                if lease['state'] != 'active' or lease['node_id'] != node['node_id'] or lease['resource_key'] != res_key:
                    continue
                if env['kind'] == 'host':
                    if lease['environment_kind'] == 'host':
                        active_count += 1
                elif lease['environment_id'] == environment_id:
                    active_count += 1
            if active_count >= capacity:
                raise NodeSeamError(
                    'resource_busy',
                    f"Resource {res_key} at capacity ({capacity}) on {environment_id}",
                    status=409,
                )

            fence_key = f"{node['node_id']}|{environment_id}"
            fence_token = int(self._state['fence_counters'].get(fence_key, 0)) + 1
            self._state['fence_counters'][fence_key] = fence_token
            lease_id = f'lease-{uuid.uuid4().hex[:12]}'
            lease = {
                'contract': NODE_SEAM_CONTRACT,
                'lease_id': lease_id,
                'fence_token': fence_token,
                'node_id': node['node_id'],
                'environment_id': environment_id,
                'environment_kind': env['kind'],
                'session_id': session_id,
                'run_id': run_id,
                'owner_client': owner_client,
                'request_key': request_key,
                'resource_key': res_key,
                'capabilities': req_caps,
                'state': 'active',
                'acquired_at': now,
                'expires_at': now + float(ttl_seconds),
                'renew_count': 0,
            }
            self._state['leases'][lease_id] = lease
            self._state['lease_requests'][request_key] = lease_id
            self._save()
            return deepcopy(lease)

    def _require_active_lease_unlocked(self, lease_id: str, fence_token: int, now: float) -> tuple[dict, dict, dict]:
        self._reconcile_expired_unlocked(now)
        lease = self._state['leases'].get(lease_id)
        if lease is None:
            raise NodeSeamError('lease_not_found', status=404)
        if type(fence_token) is not int or lease['fence_token'] != fence_token:
            raise NodeSeamError('stale_fence_token', status=409)
        if lease['state'] != 'active':
            raise NodeSeamError('lease_not_active', f"Lease {lease_id} is {lease['state']}", status=409)
        node = self._state['nodes'].get(lease['node_id'])
        if node is None or self._node_status_unlocked(node, now) != 'online':
            raise NodeSeamError('node_not_online', status=503)
        env = node['environments'].get(lease['environment_id'])
        if env is None or env['lifecycle_state'] not in READY_LIFECYCLE_STATES:
            raise NodeSeamError('environment_not_ready', status=503)
        return lease, node, env

    def renew_lease(self, lease_id: str, *, fence_token: int, ttl_seconds: float = 60.0) -> dict:
        if type(ttl_seconds) not in (int, float) or not 1.0 <= float(ttl_seconds) <= 3600.0:
            raise NodeSeamError('invalid_lease_ttl', status=400)
        with self._lock:
            now = self._now()
            lease, _, _ = self._require_active_lease_unlocked(lease_id, fence_token, now)
            lease['expires_at'] = now + float(ttl_seconds)
            lease['renew_count'] = int(lease['renew_count']) + 1
            self._save()
            return deepcopy(lease)

    def release_lease(self, lease_id: str, *, fence_token: int, reason: str = 'released') -> dict:
        with self._lock:
            now = self._now()
            lease = self._state['leases'].get(lease_id)
            if lease is None:
                raise NodeSeamError('lease_not_found', status=404)
            if type(fence_token) is not int or lease['fence_token'] != fence_token:
                raise NodeSeamError('stale_fence_token', status=409)
            if lease['state'] == 'released':
                return deepcopy(lease)
            if lease['state'] != 'active':
                raise NodeSeamError('lease_not_active', f"Lease {lease_id} is {lease['state']}", status=409)
            lease['state'] = 'released'
            lease['released_at'] = now
            lease['release_reason'] = str(reason or 'released')[:64]
            self._save()
            return deepcopy(lease)

    def stage_artifact(
        self,
        *,
        lease_id: str,
        fence_token: int,
        session_id: str,
        filename: str,
        source_path: Path | str | None = None,
        content_bytes: bytes | None = None,
        media_type: str = 'application/octet-stream',
        target_environment_id: str | None = None,
    ) -> dict:
        _validate_filename(filename)
        if (source_path is None) == (content_bytes is None):
            raise NodeSeamError('provide_source_path_or_content_bytes', status=400)
        if target_environment_id is not None:
            validate_environment_id(target_environment_id)

        with self._lock:
            now = self._now()
            lease, node, env = self._require_active_lease_unlocked(lease_id, fence_token, now)
            if lease['session_id'] != session_id:
                raise NodeSeamError('artifact_session_mismatch', status=403)

            if source_path is not None:
                src = Path(source_path)
                if not src.is_absolute() or '..' in src.parts:
                    raise NodeSeamError('invalid_artifact_source_path', status=400)
                if not src.exists() or src.is_symlink() or not src.is_file():
                    raise NodeSeamError('artifact_source_missing', status=404)
                if env['handoff_dir']:
                    handoff_root = Path(env['handoff_dir']).resolve()
                    resolved_src = src.resolve()
                    if handoff_root not in resolved_src.parents and resolved_src != handoff_root:
                        raise NodeSeamError('artifact_outside_handoff_dir', status=403)
                raw = src.read_bytes()
            else:
                if not isinstance(content_bytes, (bytes, bytearray)):
                    raise NodeSeamError('invalid_artifact_bytes', status=400)
                raw = bytes(content_bytes)

            digest = bytes_sha256(raw)
            artifact_id = f'art-{uuid.uuid4().hex[:12]}'
            storage_path = None
            if self._artifacts_dir is not None:
                hex_part = digest.split(':', 1)[1]
                blob = self._artifacts_dir / f'{artifact_id}-{hex_part[:16]}.bin'
                _write_private_bytes(blob, raw)
                storage_path = str(blob)
            else:
                self._memory_artifacts[artifact_id] = raw

            manifest = {
                'contract': NODE_SEAM_CONTRACT,
                'artifact_id': artifact_id,
                'filename': filename,
                'media_type': str(media_type or 'application/octet-stream')[:128],
                'sha256': digest,
                'size_bytes': len(raw),
                'source_node_id': node['node_id'],
                'source_environment_id': env['environment_id'],
                'target_environment_id': target_environment_id,
                'session_id': session_id,
                'run_id': lease['run_id'],
                'lease_id': lease_id,
                'fence_token': fence_token,
                'storage_path': storage_path,
                'created_at': now,
                'status': 'committed',
            }
            self._state['artifacts'][artifact_id] = manifest
            self._save()
            return deepcopy(manifest)

    def fetch_artifact(
        self,
        artifact_id: str,
        *,
        session_id: str,
        dest_dir: Path | str | None = None,
    ) -> dict:
        with self._lock:
            manifest = self._state['artifacts'].get(artifact_id)
            if manifest is None:
                raise NodeSeamError('artifact_not_found', status=404)
            if manifest['session_id'] != session_id:
                raise NodeSeamError('artifact_session_forbidden', status=403)
            if manifest['storage_path'] is not None:
                blob = Path(manifest['storage_path'])
                if not blob.is_file() or blob.is_symlink():
                    raise NodeSeamError('artifact_missing', status=404)
                raw = blob.read_bytes()
            else:
                raw = self._memory_artifacts.get(artifact_id)
                if raw is None:
                    raise NodeSeamError('artifact_missing', status=404)

            actual_hash = bytes_sha256(raw)
            if actual_hash != manifest['sha256'] or len(raw) != manifest['size_bytes']:
                raise NodeSeamError('artifact_hash_mismatch', status=500)

            written_path = None
            if dest_dir is not None:
                dest_root = Path(dest_dir).expanduser().resolve()
                if not dest_root.is_dir():
                    raise NodeSeamError('artifact_dest_dir_missing', status=400)
                target = (dest_root / manifest['filename']).resolve()
                if dest_root not in target.parents:
                    raise NodeSeamError('artifact_dest_escape_forbidden', status=403)
                _write_private_bytes(target, raw)
                written_path = str(target)

            return {
                'contract': NODE_SEAM_CONTRACT,
                'verified': True,
                'sha256': actual_hash,
                'size_bytes': len(raw),
                'manifest': deepcopy(manifest),
                'written_path': written_path,
                'content_bytes': raw if dest_dir is None else None,
            }

    def dispatch_task(
        self,
        *,
        lease_id: str,
        fence_token: int,
        task_kind: str,
        action: str,
        args: dict | None = None,
        executor_registry: dict | None = None,
    ) -> dict:
        """Dispatch a leased task to its exact (node_id, environment_id) executor with zero silent fallback."""
        if task_kind not in VALID_TASK_KINDS:
            raise NodeSeamError('invalid_task_kind', status=400)
        if not isinstance(action, str) or not action.strip() or len(action) > 128:
            raise NodeSeamError('invalid_task_action', status=400)
        clean_args = dict(args or {})
        _reject_secret_keys(clean_args)

        with self._lock:
            now = self._now()
            lease, node, env = self._require_active_lease_unlocked(lease_id, fence_token, now)
            if task_kind not in env['capabilities']:
                raise NodeSeamError(
                    'environment_capability_unsupported',
                    f"Environment {env['environment_id']} lacks capability {task_kind}",
                    status=400,
                )
            if lease['capabilities'] and task_kind not in lease['capabilities']:
                raise NodeSeamError(
                    'lease_capability_mismatch',
                    f"Lease {lease_id} does not cover {task_kind}",
                    status=403,
                )
            binding = {
                'node_id': node['node_id'],
                'environment_id': env['environment_id'],
                'environment_kind': env['kind'],
                'provider': env['provider'],
                'session_id': lease['session_id'],
                'run_id': lease['run_id'],
                'lease_id': lease_id,
                'fence_token': fence_token,
                'task_kind': task_kind,
                'action': action.strip(),
                'args': clean_args,
                'workspace_root': env['workspace_root'],
                'handoff_dir': env['handoff_dir'],
            }
            registry = executor_registry or {}
            # Strict exact-environment lookup: NEVER silently fall back from VM to host or remote to local.
            executor = registry.get((node['node_id'], env['environment_id'])) or registry.get(env['environment_id'])
            if executor is None:
                if env['kind'] == 'vm':
                    raise NodeSeamError(
                        'vm_executor_unavailable_no_host_fallback',
                        f"No executor bound for VM environment {env['environment_id']}; silent host fallback forbidden",
                        status=503,
                    )
                if node['node_id'] != 'node:local' or node['transport'] != 'local':
                    raise NodeSeamError(
                        'remote_transport_unconfigured',
                        f"No live remote executor bound for {node['node_id']}/{env['environment_id']}",
                        status=503,
                    )
                raise NodeSeamError(
                    'local_executor_unavailable',
                    f"No executor bound for {env['environment_id']}",
                    status=503,
                )

        result = executor(binding)
        if not isinstance(result, dict):
            raise NodeSeamError('invalid_executor_result', status=502)
        return {
            'contract': NODE_SEAM_CONTRACT,
            'status': str(result.get('status') or 'ok'),
            'node_id': binding['node_id'],
            'environment_id': binding['environment_id'],
            'environment_kind': binding['environment_kind'],
            'session_id': binding['session_id'],
            'run_id': binding['run_id'],
            'lease_id': lease_id,
            'fence_token': fence_token,
            'task_kind': task_kind,
            'action': binding['action'],
            'result': result,
        }

    def snapshot(self) -> dict:
        with self._lock:
            now = self._now()
            changed = self._reconcile_expired_unlocked(now)
            if changed:
                self._save()
            nodes = {}
            for nid, node in self._state['nodes'].items():
                copy = deepcopy(node)
                copy['status'] = self._node_status_unlocked(node, now)
                nodes[nid] = copy
            return {
                'contract': NODE_SEAM_CONTRACT,
                'observed_at': now,
                'nodes': nodes,
                'leases': deepcopy(self._state['leases']),
                'artifacts': deepcopy(self._state['artifacts']),
            }


def audit_remote_paths(repo_root: Path | str) -> dict:
    """Read-only factual audit of existing remote/node/spool hooks in the repository."""
    root = Path(repo_root).expanduser().resolve()
    checks = [
        (
            'deploy/gha/agy-remote-control-install.sh',
            'operator_workbench_only',
            False,
            'VPS systemd user unit for agy remote-control behind loopback proxy 18083; isolated from Core, not a Mimi worker node plane.',
        ),
        (
            'deploy/gha/agy-remote-inbound.sh',
            'operator_workbench_only',
            False,
            'Sing-box loopback inbound 127.0.0.1:18083 -> KR_TEST routing for agy remote-control only.',
        ),
        (
            'deploy/gha/agy-remote-control-verify.sh',
            'operator_workbench_only',
            False,
            'Read-only verification of agy remote-control daemon, loopback binding, and Core directory denial.',
        ),
        (
            'deploy/gha/mimi-ui-inspect-remote.py',
            'readonly_inventory_probe',
            False,
            'Read-only S0 host inventory probe (/health and SQLite metadata); no task execution or leasing.',
        ),
        (
            'adapters/spool-node/spool.mjs',
            'local_ingress_spool_only',
            False,
            'Append-only local Node spool writer (POSIX flock + SHA-256 canonical JSON) drained locally by Core; not a remote execution transport.',
        ),
        (
            'deploy/mimi_cli/mimi_execution.py',
            'local_process_and_uds_catalog',
            False,
            'Host-owned local ProcessProfile and UDS AgyInferencePort catalog; no remote node registration or heartbeat.',
        ),
        (
            'deploy/hermes/plugins/mimi_orchestration/executor_router.py',
            'local_attempt_router',
            False,
            'Routes existing task attempts to local hermes/process/oar ExecutionPort adapters; no remote node transport bound.',
        ),
    ]
    entries = []
    for rel, role, supports_remote, notes in checks:
        p = root / rel
        entries.append({
            'path': rel,
            'exists': p.is_file(),
            'role': role,
            'supports_remote_node_execution': supports_remote,
            'notes': notes,
        })
    return {
        'contract': NODE_SEAM_CONTRACT,
        'repo_root': str(root),
        'p0_local_vm_parity': 'implemented_via_mimi_node_seam',
        'p1_remote_physical_node_path': 'not_configured_in_checkout',
        'entries': entries,
    }
