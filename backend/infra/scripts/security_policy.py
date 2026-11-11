"""Security Policy V1 overlay generator and validator for AssistHub.

Enforces proxy destination address isolation and single-service strict egress
contracts as specified in docs/plans/2026-10-09-incremental-security/DESIGN.md.
"""
import copy
import ipaddress
import re
from typing import Any, Dict, List, Optional


REQUIRED_POLICY_KEYS = {
    'version',
    'enabled',
    'protected_inbounds',
    'blocked_cidrs',
    'host_addresses',
    'management_exceptions',
    'strict',
}

REQUIRED_EXCEPTION_KEYS = {
    'inbound',
    'auth_user',
    'destination_ip',
    'port',
    'network',
}

REQUIRED_STRICT_KEYS = {
    'listen_ip',
    'listen_port',
    'inbound_tag',
    'outbound_tag',
}

DEFAULT_SECURITY_POLICY: Dict[str, Any] = {
    'version': 1,
    'enabled': False,
    'protected_inbounds': ['mixed-in', 'ai-mixed-in'],
    'blocked_cidrs': [
        '10.0.0.0/8',
        '172.16.0.0/12',
        '192.168.0.0/16',
        '127.0.0.0/8',
        '169.254.0.0/16',
        'fc00::/7',
        'fe80::/10',
        '::1/128',
    ],
    'host_addresses': [],
    'management_exceptions': [],
    'strict': None,
}



def validate_canonical_cidr(cidr_str: str) -> str:
    """Validate and return canonical representation of an IP network CIDR."""
    if not isinstance(cidr_str, str) or not cidr_str.strip():
        raise ValueError(f"invalid CIDR string: {cidr_str!r}")
    try:
        net = ipaddress.ip_network(cidr_str.strip(), strict=True)
        return str(net)
    except ValueError as exc:
        raise ValueError(f"non-canonical or invalid CIDR {cidr_str!r}: {exc}") from exc


def validate_single_ip(ip_str: str) -> str:
    """Validate and return canonical single IP address string."""
    if not isinstance(ip_str, str) or not ip_str.strip():
        raise ValueError(f"invalid IP address string: {ip_str!r}")
    try:
        addr = ipaddress.ip_address(ip_str.strip())
        return str(addr)
    except ValueError as exc:
        raise ValueError(f"invalid single IP address {ip_str!r}: {exc}") from exc


def validate_security_policy(policy: Dict[str, Any]) -> None:
    """Validate a SecurityPolicyV1 dictionary against the contract specification."""
    if not isinstance(policy, dict):
        raise ValueError("security policy must be a dictionary")

    extra_keys = set(policy.keys()) - REQUIRED_POLICY_KEYS
    if extra_keys:
        raise ValueError(f"unrecognized security policy keys: {sorted(extra_keys)}")

    missing_keys = REQUIRED_POLICY_KEYS - set(policy.keys())
    if missing_keys:
        raise ValueError(f"missing required security policy keys: {sorted(missing_keys)}")

    if policy['version'] != 1:
        raise ValueError(f"unsupported security policy version: {policy['version']!r} (expected 1)")

    if not isinstance(policy['enabled'], bool):
        raise ValueError(f"security policy enabled must be a boolean, got {type(policy['enabled']).__name__}")

    # Validate protected_inbounds
    inbounds = policy['protected_inbounds']
    if not isinstance(inbounds, list) or not all(isinstance(i, str) and i.strip() for i in inbounds):
        raise ValueError("protected_inbounds must be a list of non-empty strings")
    if len(set(inbounds)) != len(inbounds):
        raise ValueError("duplicate entries in protected_inbounds")

    # Validate blocked_cidrs
    cidrs = policy['blocked_cidrs']
    if not isinstance(cidrs, list):
        raise ValueError("blocked_cidrs must be a list of canonical CIDRs")
    canonical_cidrs = []
    for c in cidrs:
        canonical_cidrs.append(validate_canonical_cidr(c))
    if len(set(canonical_cidrs)) != len(canonical_cidrs):
        raise ValueError("duplicate entries in blocked_cidrs")

    # Validate host_addresses
    hosts = policy['host_addresses']
    if not isinstance(hosts, list):
        raise ValueError("host_addresses must be a list of single IP addresses")
    canonical_hosts = []
    for h in hosts:
        canonical_hosts.append(validate_single_ip(h))
    if len(set(canonical_hosts)) != len(canonical_hosts):
        raise ValueError("duplicate entries in host_addresses")

    # Validate management_exceptions
    exceptions = policy['management_exceptions']
    if not isinstance(exceptions, list):
        raise ValueError("management_exceptions must be a list")
    seen_exceptions = set()
    for idx, exc in enumerate(exceptions):
        if not isinstance(exc, dict):
            raise ValueError(f"management exception #{idx} must be a dictionary")
        exc_extra = set(exc.keys()) - REQUIRED_EXCEPTION_KEYS
        if exc_extra:
            raise ValueError(f"management exception #{idx} has unrecognized keys: {sorted(exc_extra)}")
        exc_missing = REQUIRED_EXCEPTION_KEYS - set(exc.keys())
        if exc_missing:
            raise ValueError(f"management exception #{idx} is missing keys: {sorted(exc_missing)}")

        if not isinstance(exc['inbound'], str) or not exc['inbound'].strip():
            raise ValueError(f"management exception #{idx} inbound must be non-empty string")
        if not isinstance(exc['auth_user'], str) or not exc['auth_user'].strip() or '*' in exc['auth_user']:
            raise ValueError(f"management exception #{idx} auth_user must be non-wildcard string")
        validate_single_ip(exc['destination_ip'])
        port = exc['port']
        if not isinstance(port, int) or port < 1 or port > 65535:
            raise ValueError(f"management exception #{idx} port must be int between 1 and 65535")
        if exc['network'] != 'tcp':
            raise ValueError(f"management exception #{idx} network must be 'tcp'")

        key = (exc['inbound'], exc['auth_user'], exc['destination_ip'], exc['port'], exc['network'])
        if key in seen_exceptions:
            raise ValueError(f"duplicate management exception #{idx}: {key}")
        seen_exceptions.add(key)

    # Validate strict
    strict = policy['strict']
    if strict is not None:
        if not isinstance(strict, dict):
            raise ValueError("strict must be null or a dictionary")
        strict_extra = set(strict.keys()) - REQUIRED_STRICT_KEYS
        if strict_extra:
            raise ValueError(f"strict has unrecognized keys: {sorted(strict_extra)}")
        strict_missing = REQUIRED_STRICT_KEYS - set(strict.keys())
        if strict_missing:
            raise ValueError(f"strict is missing keys: {sorted(strict_missing)}")

        listen_ip = strict['listen_ip']
        if listen_ip not in ('127.0.0.1', '::1'):
            raise ValueError(f"strict listen_ip must be loopback (127.0.0.1 or ::1), got {listen_ip!r}")
        lport = strict['listen_port']
        if not isinstance(lport, int) or lport < 1 or lport > 65535:
            raise ValueError(f"strict listen_port must be int between 1 and 65535")
        if not isinstance(strict['inbound_tag'], str) or not strict['inbound_tag'].strip():
            raise ValueError("strict inbound_tag must be non-empty string")
        if not isinstance(strict['outbound_tag'], str) or not strict['outbound_tag'].strip():
            raise ValueError("strict outbound_tag must be non-empty string")


def _require_owned_overlay(current: Dict[str, Any], strict: Optional[Dict[str, Any]]) -> None:
    """Reject stripped/legacy ownership ambiguity before replacing an overlay.

    Ordinary rules can have the same JSON as generated rules. Only the existing
    _security_policy_v1 marker authorizes removal. A published stripped config
    must be rebuilt from its original baseline or metadata-bearing candidate.
    """
    rules = current['route']['rules']
    plain = [rule for rule in rules if not rule.get('_security_policy_v1')]
    for rule in plain:
        keys = set(rule)
        destination_block = keys == {'inbound', 'ip_cidr', 'action'} and rule['action'] == 'reject'
        exception = keys == {'inbound', 'auth_user', 'ip_cidr', 'port', 'network', 'action', 'outbound'}
        strict_pair = (keys == {'inbound', 'action', 'outbound'} and any(
            other == {'inbound': rule['inbound'], 'action': 'reject'} for other in plain))
        if destination_block or exception or strict_pair:
            raise ValueError("overlay ownership unavailable for unmarked policy-shaped rules; "
                             "rebuild from original baseline or metadata-bearing candidate")

    owned_tags = {i['tag'] for i in current['inbounds'] if i.get('_security_policy_v1')}
    pinned_tags = {tag for rule in rules if rule.get('_security_policy_v1')
                   and set(rule) == {'_security_policy_v1', 'inbound', 'action', 'outbound'}
                   for tag in rule['inbound']}
    for inbound in current['inbounds']:
        tag = inbound.get('tag')
        if tag in pinned_tags - owned_tags and (strict is None or tag != strict['inbound_tag']):
            raise ValueError("strict inbound ownership unavailable; rebuild from original baseline "
                             "or metadata-bearing candidate before replacing strict policy")
        if tag in owned_tags:
            for rule in plain:
                refs = rule.get('inbound', [])
                if tag == refs or (isinstance(refs, list) and tag in refs):
                    raise ValueError("owned strict inbound is referenced by user rules; explicit baseline decision required")


def apply_security_overlay(
    current: Dict[str, Any],
    policy: Dict[str, Any],
    strip_metadata: bool = False,
) -> Dict[str, Any]:
    """Pure function applying SecurityPolicyV1 overlay to sing-box configuration.

    Returns a new candidate dictionary. Does not modify disk or current in-place.
    When strip_metadata=True, removes internal metadata tags for sing-box JSON compatibility.
    """
    validate_security_policy(policy)

    if not isinstance(current, dict):
        raise ValueError("current configuration must be a dictionary")
    if 'inbounds' not in current or not isinstance(current['inbounds'], list):
        raise ValueError("current configuration missing valid 'inbounds' list")
    if 'outbounds' not in current or not isinstance(current['outbounds'], list):
        raise ValueError("current configuration missing valid 'outbounds' list")
    if 'route' not in current or not isinstance(current['route'], dict):
        raise ValueError("current configuration missing valid 'route' dict")
    if 'rules' not in current['route'] or not isinstance(current['route']['rules'], list):
        raise ValueError("current configuration missing valid 'route.rules' list")

    result = copy.deepcopy(current)

    if not policy['enabled']:
        return result

    _require_owned_overlay(result, policy['strict'])
    result['inbounds'] = [i for i in result['inbounds'] if not i.get('_security_policy_v1')]

    # Check protected inbounds exist in config
    existing_inbound_tags = {i.get('tag') for i in result['inbounds'] if isinstance(i, dict) and 'tag' in i}
    for pinb in policy['protected_inbounds']:
        if pinb not in existing_inbound_tags:
            raise ValueError(f"protected inbound {pinb!r} not found in existing inbounds: {sorted(existing_inbound_tags)}")

    existing_outbound_tags = {o.get('tag') for o in result['outbounds'] if isinstance(o, dict) and 'tag' in o}

    strict = policy['strict']
    if strict is not None:
        if strict['outbound_tag'] not in existing_outbound_tags:
            raise ValueError(f"strict outbound_tag {strict['outbound_tag']!r} not found in outbounds: {sorted(existing_outbound_tags)}")

        # Check inbound tag collision
        matching_inb = [i for i in result['inbounds'] if i.get('tag') == strict['inbound_tag']]
        if matching_inb:
            inb = matching_inb[0]
            if (inb.get('type') != 'mixed' or inb.get('listen') != strict['listen_ip']
                    or inb.get('listen_port') != strict['listen_port']):
                raise ValueError(f"strict inbound tag {strict['inbound_tag']!r} conflicts with existing inbound")
        else:
            # Check port collision
            ports_in_use = {i.get('listen_port') for i in result['inbounds'] if isinstance(i, dict) and 'listen_port' in i}
            if strict['listen_port'] in ports_in_use:
                raise ValueError(f"strict listen_port {strict['listen_port']} already in use by existing inbound")
            result['inbounds'].append({
                '_security_policy_v1': True,
                'type': 'mixed',
                'tag': strict['inbound_tag'],
                'listen': strict['listen_ip'],
                'listen_port': strict['listen_port'],
            })

    # Prepare injected rules
    # 1. Management exceptions
    new_rules: List[Dict[str, Any]] = []
    for exc in policy['management_exceptions']:
        dest_cidr = f"{exc['destination_ip']}/128" if ':' in exc['destination_ip'] else f"{exc['destination_ip']}/32"
        new_rules.append({
            '_security_policy_v1': True,
            'inbound': [exc['inbound']],
            'auth_user': [exc['auth_user']],
            'ip_cidr': [dest_cidr],
            'port': [exc['port']],
            'network': exc['network'],
            'action': 'route',
            'outbound': 'direct',
        })

    # 2. Block destination CIDRs and host addresses for protected inbounds
    blocked_ips = list(policy['blocked_cidrs'])
    for h in policy['host_addresses']:
        blocked_ips.append(f"{h}/128" if ':' in h else f"{h}/32")

    if blocked_ips and policy['protected_inbounds']:
        new_rules.append({
            '_security_policy_v1': True,
            'inbound': list(policy['protected_inbounds']),
            'ip_cidr': blocked_ips,
            'action': 'reject',
        })

    # 3. Strict inbound route pinning: only allowed outbound is strict['outbound_tag']
    if strict is not None:
        new_rules.append({
            '_security_policy_v1': True,
            'inbound': [strict['inbound_tag']],
            'action': 'route',
            'outbound': strict['outbound_tag'],
        })
        new_rules.append({
            '_security_policy_v1': True,
            'inbound': [strict['inbound_tag']],
            'action': 'reject',
        })

    # Remove any existing security policy rules to ensure idempotency
    existing_rules = [r for r in result['route']['rules'] if not r.get('_security_policy_v1')]

    # Insert new rules at the top of the route rules
    all_rules = new_rules + existing_rules
    if strip_metadata:
        for inbound in result['inbounds']:
            inbound.pop('_security_policy_v1', None)
        cleaned_rules = []
        for r in all_rules:
            rc = dict(r)
            rc.pop('_security_policy_v1', None)
            cleaned_rules.append(rc)
        result['route']['rules'] = cleaned_rules
    else:
        result['route']['rules'] = all_rules
    return result

