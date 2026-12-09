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
    def __init__(self, processes=None, inference=None, capacities=None):
        self.processes=dict(processes or {})
        self.inference=dict(inference or {})
        self.capacities=dict(capacities or {})
        if set(self.processes)&set(self.inference):raise ValueError('duplicate_executor_name')
        self.capabilities=frozenset(('execution',name) for name in (*self.processes,*self.inference))

    @property
    def raw_pairs(self):
        return {('mimi-execution',name):('execution',name) for _,name in self.capabilities}

    def project(self, projection):
        orchestration=projection.setdefault('mimi_orchestration',{})
        profiles=orchestration.setdefault('execution_profiles',{})
        resources=orchestration.setdefault('resource_capacities',{})
        for name,profile in self.processes.items():
            rule={'source_profile':'default','executor_ref':name}
            key='exec:'+name
            if key in profiles and profiles[key]!=rule:raise ValueError('execution_profile_conflict')
            profiles[key]=rule
            capacity=self.capacities[profile.resource_key]
            if profile.resource_key in resources and resources[profile.resource_key]!=capacity:
                raise ValueError('execution_capacity_conflict')
            resources[profile.resource_key]=capacity

    def inference_ports(self, authorize):
        from mimi_orchestration.inference_port import AgyInferencePort
        return {name:AgyInferencePort(name,spec['socket'],spec['model'],spec['owner_uid'],authorize,
                                     timeout=spec['timeout']) for name,spec in self.inference.items()}


def load(path, workspace):
    path=Path(path)
    if not path.exists() and not path.is_symlink():return ExecutionCatalog()
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077:
        raise ValueError('private_owned_execution_config_required')
    if info.st_size>1048576:raise ValueError('execution_config_too_large')
    value=json.loads(path.read_text())
    if (not isinstance(value,dict) or set(value)-{'version','processes','inference'}
            or value.get('version')!=1):raise ValueError('execution_config_version_invalid')
    from mimi_orchestration.execution_port import ProcessProfile
    processes,capacities={},{}
    raw=value.get('processes',{})
    if not isinstance(raw,dict):raise ValueError('execution_processes_invalid')
    for name,spec in raw.items():
        if (not isinstance(spec,dict) or set(spec)-{'kind','argv','env','timeout','output_limit','codec','resource_key','capacity','input_mode'}
                or not {'kind','argv','env','timeout','output_limit','codec','resource_key','capacity'}<=set(spec)):
            raise ValueError('explicit_execution_profile_required')
        cap=spec['capacity']; resource=spec['resource_key']
        if type(cap) is not int or not 1<=cap<=64:raise ValueError('execution_capacity_invalid')
        if resource in capacities and capacities[resource]!=cap:raise ValueError('execution_capacity_conflict')
        profile=ProcessProfile(name,spec['kind'],tuple(spec['argv']),str(Path(workspace).resolve()),
            spec['env'],spec['timeout'],spec['output_limit'],spec['codec'],resource,spec.get('input_mode','goal'))
        processes[name]=profile;capacities[resource]=cap
    inference=value.get('inference',{})
    if not isinstance(inference,dict):raise ValueError('execution_inference_invalid')
    for name,spec in inference.items():
        if (not isinstance(name,str) or not name or not isinstance(spec,dict)
                or set(spec)!={'socket','model','owner_uid','timeout'}):
            raise ValueError('explicit_inference_profile_required')
        from mimi_orchestration.inference_port import AgyInferencePort
        AgyInferencePort(name,spec['socket'],spec['model'],spec['owner_uid'],lambda *a:False,timeout=spec['timeout'])
    return ExecutionCatalog(processes,inference,capacities)


def authority_gate(authority, reference):
    """Revalidate the existing current Core identity for EACH execution operation."""
    def require(binding, executor_ref):
        try:
            identity=authority.require(reference,('execution',executor_ref))
            return binding.get('native_profile_ref')==identity.profile
        except (PermissionError,ValueError,TypeError):
            return False
    return require
