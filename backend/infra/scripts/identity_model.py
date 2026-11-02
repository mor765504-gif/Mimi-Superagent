"""Pure, deterministic expansion of pre-provisioned transport identities.

Never creates secrets, mutates caller data, or includes supplied values in errors.
"""
import re
import uuid as uuidlib


def _effective_uuid(value):
    """sing-box 1.14.0 VLESS authentication key, without rewriting its source.

    Pinned behavior: sing-vmess 3aed155119a1/vless/service.go UpdateUsers;
    gofrs/uuid v5.5.1/codec.go parseBytes. Unlike Python's permissive parser,
    only the exact Go forms parse; every other string uses UUIDv5(nil, text).
    The caller's safe-token check excludes braced forms at the input boundary.
    """
    plain = value
    if len(value) in (34, 38) and value.startswith('{') and value.endswith('}'):
        plain = value[1:-1]
    elif len(value) in (41, 45) and value.startswith('urn:uuid:'):
        plain = value[9:]
    if re.fullmatch(r'(?:[0-9a-fA-F]{32}|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-'
                    r'[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})', plain):
        return uuidlib.UUID(plain).bytes
    return uuidlib.uuid5(uuidlib.UUID(int=0), value).bytes


def expand_identities(users):
    def require(condition, message):
        if not condition:
            raise ValueError(message)

    require(isinstance(users, list) and bool(users), 'expected nonempty users list')
    identities = []
    names, uuids, passwords = set(), set(), set()

    def add(name, purpose, record):
        require(isinstance(name, str) and bool(re.fullmatch(r'[A-Za-z0-9_-]+', name)),
                'unsafe identity name')
        require(all(isinstance(record.get(key), str)
                    and bool(re.fullmatch(r'[A-Za-z0-9_+:/=.-]+', record[key]))
                    for key in ('uuid', 'hy2_password')), 'missing or unsafe identity credential')
        # Compare wire identities, preserving the original credential strings.
        uuid, password = record['uuid'], record['hy2_password']
        require(name not in names, 'duplicate authentication name')
        effective_uuid = _effective_uuid(uuid)
        require(effective_uuid not in uuids, 'duplicate identity UUID')
        require(password not in passwords, 'duplicate HY2 credential')
        names.add(name)
        uuids.add(effective_uuid)
        passwords.add(password)
        identities.append({'name': name, 'purpose': purpose,
                           'uuid': uuid, 'hy2_password': password})

    for user in users:
        require(isinstance(user, dict), 'expected user object')
        add(user.get('name'), 'hk', user)
        if 'roles' not in user:
            continue
        roles = user['roles']
        require(isinstance(roles, dict) and set(roles) == {'ai'}, 'unsupported roles structure')
        ai = roles['ai']
        require(isinstance(ai, dict) and set(ai) == {'uuid', 'hy2_password'},
                'incomplete or unsupported AI identity')
        add(user['name'] + '-ai', 'ai', ai)
    return identities
