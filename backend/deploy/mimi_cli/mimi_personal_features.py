"""Trusted personal U08/U07 composition for the existing application factory.

build(current_identity, *, profile, sources, kernel_config=None, timezone=None)
returns (application_options, cleanup). Merge the options into the existing
options passed to create_application/live_factory.build; do not also supply
source_bindings or source_objects. current_identity(selector) must resolve the
current host session each time. profile and sources are private host inputs,
never browser input. Construct Google clients and Bilibili cookie readers using
the installation's existing credential machinery; this module reads no OAuth
credentials. A connect is an explicit existing U07 action, not a startup effect.

Source schema (all fields are host-only constructor arguments):
  zotero: {path: PATH, library_id: INTEGER}
  gmail: {api: EXISTING_API_OBJECT, account_ref: ACCOUNT}
  calendar: {client: EXISTING_CALENDAR_CLIENT, account_ref: ACCOUNT}
  wecom: {path: SOCKET_PATH, selector: SELECTOR, profile: PROFILE,
          bot_id: BOT_ID, trusted_server_uids: UID_LIST, socket_group_gid: GID}
  bilibili: {cookie_reader: CALLABLE, account_id: ACCOUNT, api: EXISTING_API,
             api_account_id: ACCOUNT, lifecycle: EXISTING_LIFECYCLE}
Each source entry is {config: mapping above, grants: list of operations};
optional lifecycle is supported by zotero/gmail/calendar. Unconfigured sources
remain visible and read-only, reporting their normal setup-required state.
No file format is prescribed for the caller's private config.
"""
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

OWNER, PROFILE, SELECTOR = 'owner', 'default', 'live-owner'
SCOPE = (OWNER, PROFILE)
_IDS = ('wecom', 'zotero', 'bilibili', 'gmail', 'calendar')
_ALLOWED = {'read', 'connect', 'disconnect', 'receive', 'browse', 'collect', 'follow'}


def _zone(name):
    if not isinstance(name, str) or not name:
        raise ValueError('trusted_timezone_required')
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError('trusted_timezone_invalid') from exc
    return name


def _os_zone():
    try:
        resolved = str(Path('/etc/localtime').resolve(strict=True))
        marker = '/zoneinfo/'
        if marker in resolved:
            return _zone(resolved.split(marker, 1)[1])
        path = Path('/etc/timezone')
        if path.is_file():
            return _zone(path.read_text().strip())
    except (OSError, ValueError):
        pass
    return 'UTC'


class _CurrentProfiles(dict):
    def __init__(self, current, binding):
        super().__init__({SELECTOR: binding})
        self.current = current

    def get(self, selector, default=None):
        if selector != SELECTOR:
            return default
        facts = self.current(selector)
        if not isinstance(facts, dict) or facts.get('authenticated') is not True or (facts.get('principal'), facts.get('profile')) != SCOPE:
            return default
        return super().get(selector, default)

    def __contains__(self, selector):
        return self.get(selector) is not None

    def __getitem__(self, selector):
        value = self.get(selector)
        if value is None:
            raise KeyError(selector)
        return value


def build(current_identity, *, profile, sources=None, kernel_config=None, timezone=None):
    if not callable(current_identity) or not isinstance(profile, dict):
        raise ValueError('trusted_identity_and_profile_required')
    facts = current_identity(SELECTOR)
    if not isinstance(facts, dict) or facts.get('authenticated') is not True or (facts.get('principal'), facts.get('profile')) != SCOPE:
        raise ValueError('current_owner_identity_required')
    trusted = dict(profile)
    if trusted.get('profile_id', PROFILE) != PROFILE:
        raise ValueError('trusted_profile_mismatch')
    trusted['profile_id'] = PROFILE
    kernel = {}
    if kernel_config is not None:
        import yaml
        path = Path(kernel_config)
        kernel = yaml.safe_load(path.read_text()) or {}
        if not isinstance(kernel, dict):
            raise ValueError('kernel_config_object_required')
    selected_zone = timezone or trusted.get('timezone') or kernel.get('timezone') or _os_zone()
    trusted['timezone'] = _zone(selected_zone)
    configs = {} if sources is None else sources
    if not isinstance(configs, dict) or set(configs) - set(_IDS):
        raise ValueError('unknown_source_configuration')
    from deploy.mimi_cli.ui26_host import bind_connection_sources
    from adapters.ui26_connections import ZoteroSource, GmailSource, CalendarSource
    objects = {}
    grants = {name: {'read'} for name in _IDS}
    constructors = {'zotero': ZoteroSource, 'gmail': GmailSource, 'calendar': CalendarSource}
    bridge = {}
    for name, entry in configs.items():
        if not isinstance(entry, dict) or set(entry) != {'config', 'grants'} or not isinstance(entry['config'], dict):
            raise ValueError('source_config_and_grants_required')
        permissions = entry['grants']
        if not isinstance(permissions, (list, tuple, set, frozenset)) or not set(permissions) <= _ALLOWED or 'read' not in permissions:
            raise ValueError('source_grants_invalid')
        grants[name] = set(permissions)
        if name in constructors:
            objects[name] = constructors[name](**entry['config'])
        else:
            bridge[name] = entry['config']
    if bridge:
        objects.update(bind_connection_sources({SCOPE: bridge})[SCOPE])
    options = {'preference_profiles': _CurrentProfiles(current_identity, {'principal': OWNER, 'profile': trusted}),
               'source_objects': {SCOPE: objects}, 'source_grants': {SCOPE: grants}}
    return options, lambda: None
