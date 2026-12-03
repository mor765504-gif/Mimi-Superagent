"""Private opt-in execution configuration and existing Core authority binding.

Nothing here starts a provider or authorizes a browser-supplied command. The
product owns loading this configuration, projecting profile refs and registering
capabilities in its existing InvocationHost. Missing configuration is native-only.
"""
import json
import os
from pathlib import Path
import stat


class ExecutionCatalog:
    def __init__(self, processes=None, inference=None, capacities=None, oar=None, scoped_agy=None):
        self.processes=dict(processes or {})
        self.oar=dict(oar or {})
        self.inference=dict(inference or {})
        self.capacities=dict(capacities or {})
        self.scoped_agy=frozenset(scoped_agy or ())
        names = list(self.processes) + list(self.oar) + list(self.inference)
        if len(names) != len(set(names)):
            raise ValueError('duplicate_executor_name')
        self.capabilities=frozenset(('execution',name) for name in names)

    @property
    def raw_pairs(self):
        return {('mimi-execution',name):('execution',name) for _,name in self.capabilities}

    def project(self, projection):
        orchestration=projection.setdefault('mimi_orchestration',{})
        profiles=orchestration.setdefault('execution_profiles',{})
        resources=orchestration.setdefault('resource_capacities',{})
        for name,profile in (*self.processes.items(), *self.oar.items()):
            rule={'source_profile':'default','executor_ref':name}
            key='exec:'+name
            if key in profiles and profiles[key]!=rule:raise ValueError('execution_profile_conflict')
            profiles[key]=rule
            capacity=self.capacities[profile.resource_key]
            if profile.resource_key in resources and resources[profile.resource_key]!=capacity:
                raise ValueError('execution_capacity_conflict')
            resources[profile.resource_key]=capacity

    def executor_capabilities(self):
        """Return honest per-executor capability profiles without leaking private paths or env."""
        out = {}
        for name, profile in self.processes.items():
            if name in self.scoped_agy or getattr(profile, 'scoped_worktree_only', False):
                out[name] = dict(
                    profile.capabilities(),
                    classification='scoped_subcontroller',
                    is_full_agent=False,
                    scoped_worktree_only=True,
                    sandbox_enforced=True,
                    session_only_permissions=True,
                    global_inference_only_preserved=True,
                )
            else:
                out[name] = dict(profile.capabilities(), classification='full_agent' if profile.kind == 'agent_task' else 'tool_exec')
        for name, profile in self.oar.items():
            out[name] = dict(profile.capabilities(), classification='full_agent')
        for name, spec in self.inference.items():
            out[name] = {
                'kind': 'inference',
                'backend_kind': 'inference',
                'classification': 'inference_only',
                'is_full_agent': False,
                'live_input': False,
                'resume': False,
                'native_session_id': False,
                'mcp_support': False,
                'project_instructions_support': False,
                'model': spec.get('model'),
            }
        return out

    def inference_ports(self, authorize):
        from mimi_orchestration.inference_port import AgyInferencePort
        return {name:AgyInferencePort(name,spec['socket'],spec['model'],spec['owner_uid'],authorize,
                                     timeout=spec['timeout']) for name,spec in self.inference.items()}


def discover_agents(**kwargs):
    """Run truthful host CLI discovery via mimi_orchestration.agent_discovery."""
    from mimi_orchestration.agent_discovery import discover_host_agents
    return discover_host_agents(**kwargs)


def _resolve_scoped_subpath(root_dir: Path, subpath: str, *, require_existing_dir: bool = True) -> Path:
    if not isinstance(subpath, str) or not subpath.strip() or '\0' in subpath:
        raise ValueError('worktree_subpath_invalid')
    rel = Path(subpath)
    if rel.is_absolute() or '..' in rel.parts:
        raise ValueError('agy_scoped_worktree_escape_forbidden')
    resolved_root = root_dir.resolve(strict=True)
    candidate = resolved_root / rel
    if candidate.is_symlink():
        raise ValueError('agy_scoped_worktree_escape_forbidden')
    resolved_candidate = candidate.resolve(strict=require_existing_dir)
    try:
        resolved_candidate.relative_to(resolved_root)
    except ValueError as exc:
        raise ValueError('agy_scoped_worktree_escape_forbidden') from exc
    if require_existing_dir and not resolved_candidate.is_dir():
        raise ValueError('worktree_subpath_invalid')
    return resolved_candidate


def _build_agy_scoped_settings_json(resolved_wt: Path, allow_write_subpaths=None) -> str:
    """Compile session-only, worktree-scoped file-tool permissions for AGY (zero shell/global bypass)."""
    if allow_write_subpaths is None:
        roots = [resolved_wt]
    else:
        if not isinstance(allow_write_subpaths, list) or not allow_write_subpaths:
            raise ValueError('agy_scoped_allow_write_subpaths_invalid')
        roots = [
            _resolve_scoped_subpath(resolved_wt, item, require_existing_dir=True)
            for item in allow_write_subpaths
        ]
    allow_rules: list[str] = []
    for root in roots:
        root_s = str(root)
        allow_rules.extend([
            f'write_file({root_s}/**)',
            f'edit_file({root_s}/**)',
            f'replace_file_content({root_s}/**)',
            f'multi_replace_file_content({root_s}/**)',
            f'read_file({root_s}/**)',
            f'view_file({root_s}/**)',
            f'list_dir({root_s}/**)',
            f'list_dir({root_s})',
        ])
    return json.dumps(
        {'permissions': {'allow': allow_rules}},
        separators=(',', ':'),
        ensure_ascii=False,
    )


def load(path, workspace):
    path=Path(path)
    if not path.exists() and not path.is_symlink():return ExecutionCatalog()
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077:
        raise ValueError('private_owned_execution_config_required')
    if info.st_size>1048576:raise ValueError('execution_config_too_large')
    value=json.loads(path.read_text())
    if (not isinstance(value,dict) or set(value)-{'version','processes','oar','inference','agy_scoped'}
            or value.get('version')!=1):raise ValueError('execution_config_version_invalid')
    from mimi_orchestration.execution_port import OarProfile, ProcessProfile
    processes,oar_profiles,capacities={},{},{}
    scoped_agy_names=set()
    resolved_workspace_path = Path(workspace).resolve(strict=True)
    resolved_workspace = str(resolved_workspace_path)
    raw=value.get('processes',{})
    if not isinstance(raw,dict):raise ValueError('execution_processes_invalid')
    allowed_proc_keys = {
        'kind','argv','env','timeout','output_limit','codec','resource_key','capacity',
        'input_mode','resume_args','live_input','seat_workdir_root','mcp_tool_scopes',
        'worktree_subpath',
    }
    required_proc_keys = {'kind','argv','env','timeout','output_limit','codec','resource_key','capacity'}
    for name,spec in raw.items():
        if (not isinstance(spec,dict) or set(spec)-allowed_proc_keys
                or not required_proc_keys<=set(spec)):
            raise ValueError('explicit_execution_profile_required')
        cap=spec['capacity']; resource=spec['resource_key']
        if type(cap) is not int or not 1<=cap<=64:raise ValueError('execution_capacity_invalid')
        if resource in capacities and capacities[resource]!=cap:raise ValueError('execution_capacity_conflict')
        proc_cwd = resolved_workspace
        if 'worktree_subpath' in spec and spec['worktree_subpath'] is not None:
            proc_cwd = str(_resolve_scoped_subpath(resolved_workspace_path, spec['worktree_subpath'], require_existing_dir=True))
        profile=ProcessProfile(
            name,
            spec['kind'],
            tuple(spec['argv']),
            proc_cwd,
            spec['env'],
            spec['timeout'],
            spec['output_limit'],
            spec['codec'],
            resource,
            spec.get('input_mode','goal'),
            resume_args=tuple(spec.get('resume_args') or ()),
            live_input=spec.get('live_input', False),
            seat_workdir_root=spec.get('seat_workdir_root'),
            mcp_tool_scopes=tuple(spec.get('mcp_tool_scopes') or ()),
        )
        processes[name]=profile;capacities[resource]=cap
    raw_agy_scoped=value.get('agy_scoped',{})
    if not isinstance(raw_agy_scoped,dict):raise ValueError('execution_agy_scoped_invalid')
    allowed_agy_keys = {
        'binary_path','authorized_worktree_root','env','timeout','output_limit',
        'resource_key','capacity','allow_write_subpaths','worktree_subpath',
        'seat_workdir_root','mcp_tool_scopes',
    }
    required_agy_keys = {
        'binary_path','authorized_worktree_root','env','timeout','output_limit',
        'resource_key','capacity',
    }
    user_home = Path.home().resolve()
    gemini_dir = (user_home / '.gemini').resolve() if (user_home / '.gemini').exists() else (user_home / '.gemini')
    for name,spec in raw_agy_scoped.items():
        if name in processes:
            raise ValueError('duplicate_executor_name')
        if (not isinstance(spec,dict) or set(spec)-allowed_agy_keys
                or not required_agy_keys<=set(spec)):
            raise ValueError('explicit_agy_scoped_profile_required')
        cap=spec['capacity']; resource=spec['resource_key']
        if type(cap) is not int or not 1<=cap<=64:raise ValueError('execution_capacity_invalid')
        if resource in capacities and capacities[resource]!=cap:raise ValueError('execution_capacity_conflict')
        bin_path = spec['binary_path']
        if not isinstance(bin_path, str) or not bin_path or '\0' in bin_path or not Path(bin_path).is_absolute():
            raise ValueError('fixed_absolute_argv_required')
        raw_wt = spec['authorized_worktree_root']
        if not isinstance(raw_wt, str) or not raw_wt or '\0' in raw_wt or not Path(raw_wt).is_absolute():
            raise ValueError('authorized_worktree_root_invalid')
        wt_path = Path(raw_wt)
        if not wt_path.is_dir():
            raise ValueError('authorized_worktree_root_invalid')
        resolved_wt = wt_path.resolve(strict=True)
        if resolved_wt == resolved_wt.parent or resolved_wt == user_home:
            raise ValueError('authorized_worktree_root_too_broad')
        try:
            resolved_wt.relative_to(gemini_dir)
            raise ValueError('authorized_worktree_root_forbidden')
        except ValueError as exc:
            if str(exc) == 'authorized_worktree_root_forbidden':
                raise
        agy_cwd = resolved_wt
        if 'worktree_subpath' in spec and spec['worktree_subpath'] is not None:
            agy_cwd = _resolve_scoped_subpath(resolved_wt, spec['worktree_subpath'], require_existing_dir=True)
        timeout_val = spec['timeout']
        if type(timeout_val) not in (int, float) or not 0 < timeout_val <= 86400:
            raise ValueError('bounded_timeout_required')
        settings_json = _build_agy_scoped_settings_json(
            resolved_wt,
            spec.get('allow_write_subpaths'),
        )
        pinned_argv = (
            bin_path,
            '--sandbox',
            '--settings', settings_json,
            '--input-format', 'stream-json',
            '--output-format', 'stream-json',
            '--print-timeout', f'{int(max(1, round(timeout_val)))}s',
            '--print', '',
        )
        profile = ProcessProfile(
            name,
            'agent_task',
            pinned_argv,
            str(agy_cwd),
            spec['env'],
            timeout_val,
            spec['output_limit'],
            'agy_stream_json',
            resource,
            'agy_stream_json',
            live_input=False,
            seat_workdir_root=spec.get('seat_workdir_root'),
            mcp_tool_scopes=tuple(spec.get('mcp_tool_scopes') or ()),
            accepts_amended_inputs=True,
            authorized_worktree_root=str(resolved_wt),
            scoped_worktree_only=True,
        )
        processes[name]=profile;capacities[resource]=cap;scoped_agy_names.add(name)
    raw_oar=value.get('oar',{})
    if not isinstance(raw_oar,dict):raise ValueError('execution_oar_invalid')
    allowed_oar_keys = {
        'runtime','timeout','resource_key','capacity','live_input',
        'seat_workdir_root','mcp_tool_scopes','oar_bin','enforce_pin','check_npx',
    }
    required_oar_keys = {'runtime','timeout','resource_key','capacity'}
    for name,spec in raw_oar.items():
        if (not isinstance(spec,dict) or set(spec)-allowed_oar_keys
                or not required_oar_keys<=set(spec)):
            raise ValueError('explicit_oar_profile_required')
        cap=spec['capacity']; resource=spec['resource_key']
        if type(cap) is not int or not 1<=cap<=64:raise ValueError('execution_capacity_invalid')
        if resource in capacities and capacities[resource]!=cap:raise ValueError('execution_capacity_conflict')
        oar_profile=OarProfile(
            name=name,
            runtime=spec['runtime'],
            cwd=resolved_workspace,
            timeout=spec['timeout'],
            resource_key=resource,
            live_input=spec.get('live_input', True),
            seat_workdir_root=spec.get('seat_workdir_root'),
            mcp_tool_scopes=tuple(spec.get('mcp_tool_scopes') or ()),
            oar_bin=spec.get('oar_bin'),
            enforce_pin=spec.get('enforce_pin', True),
            check_npx=spec.get('check_npx', False),
        )
        oar_profiles[name]=oar_profile;capacities[resource]=cap
    inference=value.get('inference',{})
    if not isinstance(inference,dict):raise ValueError('execution_inference_invalid')
    for name,spec in inference.items():
        if (not isinstance(name,str) or not name or not isinstance(spec,dict)
                or set(spec)!={'socket','model','owner_uid','timeout'}):
            raise ValueError('explicit_inference_profile_required')
        from mimi_orchestration.inference_port import AgyInferencePort
        AgyInferencePort(name,spec['socket'],spec['model'],spec['owner_uid'],lambda *a:False,timeout=spec['timeout'])
    return ExecutionCatalog(processes,inference,capacities,oar=oar_profiles,scoped_agy=scoped_agy_names)


def authority_gate(authority, reference):
    """Revalidate the existing current Core identity for EACH execution operation."""
    def require(binding, executor_ref):
        try:
            identity=authority.require(reference,('execution',executor_ref))
            return binding.get('native_profile_ref')==identity.profile
        except (PermissionError,ValueError,TypeError):
            return False
    return require
