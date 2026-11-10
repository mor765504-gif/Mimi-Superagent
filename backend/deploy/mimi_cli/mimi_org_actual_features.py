"""Explicit host binding for the original U16 service; no implicit sources or grants."""
from pathlib import Path

from engineering.parallel_control.ui26_org_actual import DomainError, FileObservations, OrgActual


class _Port:
    def __init__(self, core_host, profiles, scope, config, clock):
        self.core, self.profiles, self.scope = core_host, profiles, scope
        self.config, self.clock = config, clock
        self.kind = config.get('source_kind', 'registry') if config else 'registry'
        self.service = None
        if config and config.get('write_enabled') is True:
            source = FileObservations(config['observations_path'], source_id=config['observation_source_id'],
                                      coverage_path=config.get('coverage_path'), source_kind=self.kind)
            self.service = OrgActual.from_store(core_host.store, config['registry_path'], source,
                readers=(), writers=(scope[0],), source_id=config['registry_source_id'],
                source_kind=self.kind, clock=clock)

    def call(self, operation, payload, identity):
        if self.profiles.services.get(self.scope) is None or self.profiles.services[self.scope].store is not self.core.store:
            raise DomainError(503, 'ORG_CORE_STORE_MISMATCH', 'C1 and organization must use the same Core store')
        if self.profiles.scope(identity) != self.scope:
            raise DomainError(403, 'ORG_ACCESS_DENIED', 'Organization scope is not authorized')
        if self.config is None:
            raise DomainError(503, 'ORG_ACTUAL_NOT_CONFIGURED', 'Trusted organization sources are not configured')
        if self.service is None:
            raise DomainError(503, 'ORG_ACTUAL_READONLY', 'Original snapshot requires a configured registry writer and Core journal')
        return self.service.call(operation, payload, identity)


def build(*, core_host, profile_host, scope, config=None, clock=None):
    """Return App services. Trusted host selects exact source paths and scope.

    Constructing the port does not read, create, migrate or write source files.
    The host must configure a scoped append-only source and explicit writer target;
    it remains responsible for their provenance, C1 lifecycle and Core schema.
    """
    if (not isinstance(scope, tuple) or len(scope) != 2 or
            any(not isinstance(x, str) or not x for x in scope)):
        raise ValueError('trusted_scope_required')
    if profile_host.services.get(scope) is None or profile_host.services[scope].store is not core_host.store:
        raise ValueError('org_core_store_mismatch')
    if config is not None:
        required = {'registry_path', 'registry_source_id', 'observations_path', 'observation_source_id', 'write_enabled'}
        optional = {'coverage_path', 'source_kind'}
        if not isinstance(config, dict) or not required <= set(config) or set(config) - required - optional:
            raise ValueError('invalid_org_source_config')
        config = dict(config)
        if type(config['write_enabled']) is not bool or config.get('source_kind', 'registry') not in ('registry', 'fixture'):
            raise ValueError('invalid_org_source_config')
        for key in ('registry_source_id', 'observation_source_id'):
            if not isinstance(config[key], str) or not config[key].strip():
                raise ValueError('explicit_source_id_required')
        for key in ('registry_path', 'observations_path', 'coverage_path'):
            if config.get(key) is None and key == 'coverage_path':
                continue
            path = Path(config[key]).expanduser()
            if not path.is_absolute() or path.is_symlink() or not path.is_file():
                raise ValueError('existing_absolute_source_file_required')
            config[key] = path
        if config['registry_path'].name.startswith('c1-registry-'):
            raise ValueError('c1_generated_registry_not_writable')
    if clock is not None and not callable(clock):
        raise ValueError('clock_must_be_callable')
    return {'services': {'org_actual': _Port(core_host, profile_host, scope, config, clock)}}
