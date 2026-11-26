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
    def __init__(self, processes=None, inference=None, capacities=None, oar=None):
        self.processes=dict(processes or {})
        self.oar=dict(oar or {})
        self.inference=dict(inference or {})
        self.capacities=dict(capacities or {})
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


def load(path, workspace):
    path=Path(path)
    if not path.exists() and not path.is_symlink():return ExecutionCatalog()
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077:
        raise ValueError('private_owned_execution_config_required')
    if info.st_size>1048576:raise ValueError('execution_config_too_large')
    value=json.loads(path.read_text())
    if (not isinstance(value,dict) or set(value)-{'version','processes','oar','inference'}
            or value.get('version')!=1):raise ValueError('execution_config_version_invalid')
    from mimi_orchestration.execution_port import OarProfile, ProcessProfile
    processes,oar_profiles,capacities={},{},{}
    resolved_workspace = str(Path(workspace).resolve())
    raw=value.get('processes',{})
    if not isinstance(raw,dict):raise ValueError('execution_processes_invalid')
    allowed_proc_keys = {
        'kind','argv','env','timeout','output_limit','codec','resource_key','capacity',
        'input_mode','resume_args','live_input','seat_workdir_root','mcp_tool_scopes',
    }
    required_proc_keys = {'kind','argv','env','timeout','output_limit','codec','resource_key','capacity'}
    for name,spec in raw.items():
        if (not isinstance(spec,dict) or set(spec)-allowed_proc_keys
                or not required_proc_keys<=set(spec)):
            raise ValueError('explicit_execution_profile_required')
        cap=spec['capacity']; resource=spec['resource_key']
        if type(cap) is not int or not 1<=cap<=64:raise ValueError('execution_capacity_invalid')
        if resource in capacities and capacities[resource]!=cap:raise ValueError('execution_capacity_conflict')
        profile=ProcessProfile(
            name,
            spec['kind'],
            tuple(spec['argv']),
            resolved_workspace,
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
    return ExecutionCatalog(processes,inference,capacities,oar=oar_profiles)


def authority_gate(authority, reference):
    """Revalidate the existing current Core identity for EACH execution operation."""
    def require(binding, executor_ref):
        try:
            identity=authority.require(reference,('execution',executor_ref))
            return binding.get('native_profile_ref')==identity.profile
        except (PermissionError,ValueError,TypeError):
            return False
    return require
