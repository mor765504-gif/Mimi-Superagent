"""Private, explicit U07 source configuration to existing host objects.

No probes or OAuth requests occur during preparation. Browser data must never be
passed here. See the mount contract for the host-only schema and lifecycle.
"""
import json
from pathlib import Path

_ALLOWED = {'read', 'connect', 'disconnect', 'receive', 'browse', 'collect', 'follow'}


def _object_file(path, *, missing_ok):
    try:
        with open(path, encoding='utf-8') as stream:
            value = json.load(stream)
    except FileNotFoundError:
        if missing_ok:
            return None
        raise ValueError('connection_file_missing') from None
    except (OSError, UnicodeError, ValueError):
        raise ValueError('connection_file_invalid') from None
    if not isinstance(value, dict):
        raise ValueError('connection_object_required')
    return value


def load(path):
    """Load private JSON; an absent file is the ordinary empty configuration."""
    value = _object_file(path, missing_ok=True)
    return {} if value is None else value


def _string(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('connection_field_invalid')
    return value


def _path(value):
    value = _string(value)
    if not Path(value).is_absolute():
        raise ValueError('connection_absolute_path_required')
    return value


def _fields(config, expected):
    if not isinstance(config, dict) or set(config) != set(expected):
        raise ValueError('connection_config_fields_invalid')


def prepare(config, *, http=None):
    """Return (personal.build sources, idempotent cleanup); no network I/O."""
    if not isinstance(config, dict) or set(config) - {'zotero', 'gmail', 'calendar', 'wecom'}:
        raise ValueError('connection_source_invalid')
    if http is not None and not callable(http):
        raise ValueError('connection_http_invalid')
    sources = {}
    for name, entry in config.items():
        if not isinstance(entry, dict) or set(entry) != {'config', 'grants'}:
            raise ValueError('connection_entry_invalid')
        grants = entry['grants']
        if (not isinstance(grants, list) or any(not isinstance(x, str) for x in grants)
                or len(set(grants)) != len(grants) or not set(grants) <= _ALLOWED or 'read' not in grants):
            raise ValueError('connection_grants_invalid')
        args = entry['config']
        if name in ('gmail', 'calendar'):
            fields = ['credentials_path', 'account_ref'] + (['calendar_id'] if name == 'calendar' else [])
            _fields(args, fields)
            path = _path(args['credentials_path'])
            account = _string(args['account_ref'])
            if name == 'calendar':
                target = _string(args['calendar_id'])
            credentials = _object_file(path, missing_ok=True)
            if credentials is None:
                continue
            if (credentials.get('type') != 'authorized_user' or any(
                    not isinstance(credentials.get(k), str) or not credentials[k].strip()
                    for k in ('client_id', 'client_secret', 'refresh_token'))):
                raise ValueError('connection_credentials_invalid')
            from adapters.gcal_projection.google import GoogleApi, CalendarClient
            options = {} if http is None else {'http': http}
            if name == 'gmail':
                prepared = {'api': GoogleApi(credentials, **options), 'account_ref': account}
            else:
                prepared = {'client': CalendarClient(credentials, target, **options), 'account_ref': account}
        elif name == 'zotero':
            _fields(args, ('path', 'library_id'))
            path = _path(args['path'])
            if type(args['library_id']) is not int or args['library_id'] < 1:
                raise ValueError('connection_field_invalid')
            prepared = {'path': path, 'library_id': args['library_id']}
        else:
            _fields(args, ('path', 'selector', 'profile', 'bot_id', 'trusted_server_uids', 'socket_group_gid'))
            _path(args['path'])
            for key in ('selector', 'profile', 'bot_id'):
                _string(args[key])
            if (args['profile'] != 'default' or not isinstance(args['trusted_server_uids'], list)
                    or not args['trusted_server_uids'] or any(type(x) is not int or x < 0 for x in args['trusted_server_uids'])
                    or type(args['socket_group_gid']) is not int or args['socket_group_gid'] < 0):
                raise ValueError('connection_field_invalid')
            prepared = dict(args)
        sources[name] = {'config': prepared, 'grants': list(grants)}
    return sources, lambda: None
