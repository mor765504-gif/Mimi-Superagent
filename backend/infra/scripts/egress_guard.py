"""Egress guard ruleset renderer for AssistHub.

Generates scoped nftables rules restricting single-service UID outbound traffic
strictly to designated proxy endpoints, preventing unauthorized loopback or direct WAN bypass.
Contracts: EgressBindingV1, SecurityPolicyV1.
"""
import ipaddress
from typing import Any, Dict, List

REQUIRED_BINDING_KEYS = {
    'version',
    'uid',
    'uid_scope_confirmed',
    'proxy_endpoints',
    'internal_endpoints',
}

REQUIRED_ENDPOINT_KEYS = {
    'ip',
    'port',
    'protocol',
}


def validate_endpoint(endpoint: Dict[str, Any], idx: int, name: str) -> Dict[str, Any]:
    """Validate a single endpoint dictionary."""
    if not isinstance(endpoint, dict):
        raise ValueError(f"{name} endpoint #{idx} must be a dictionary")
    extra = set(endpoint.keys()) - REQUIRED_ENDPOINT_KEYS
    if extra:
        raise ValueError(f"{name} endpoint #{idx} has unrecognized keys: {sorted(extra)}")
    missing = REQUIRED_ENDPOINT_KEYS - set(endpoint.keys())
    if missing:
        raise ValueError(f"{name} endpoint #{idx} is missing keys: {sorted(missing)}")

    ip_str = endpoint['ip']
    if not isinstance(ip_str, str) or not ip_str.strip():
        raise ValueError(f"{name} endpoint #{idx} ip must be a non-empty string")
    try:
        addr = ipaddress.ip_address(ip_str.strip())
    except ValueError as exc:
        raise ValueError(f"{name} endpoint #{idx} ip {ip_str!r} is not a valid single IP: {exc}") from exc

    port = endpoint['port']
    if not isinstance(port, int) or port < 1 or port > 65535:
        raise ValueError(f"{name} endpoint #{idx} port must be int between 1 and 65535")

    proto = endpoint['protocol']
    if proto not in ('tcp', 'udp'):
        raise ValueError(f"{name} endpoint #{idx} protocol must be 'tcp' or 'udp', got {proto!r}")

    return {
        'ip': str(addr),
        'port': port,
        'protocol': proto,
        'is_ipv6': addr.version == 6,
    }


def validate_egress_binding(binding: Dict[str, Any]) -> None:
    """Validate an EgressBindingV1 dictionary against the contract specification."""
    if not isinstance(binding, dict):
        raise ValueError("egress binding must be a dictionary")

    extra = set(binding.keys()) - REQUIRED_BINDING_KEYS
    if extra:
        raise ValueError(f"unrecognized egress binding keys: {sorted(extra)}")

    missing = REQUIRED_BINDING_KEYS - set(binding.keys())
    if missing:
        raise ValueError(f"missing required egress binding keys: {sorted(missing)}")

    if binding['version'] != 1:
        raise ValueError(f"unsupported egress binding version: {binding['version']!r} (expected 1)")

    uid = binding['uid']
    if not isinstance(uid, int) or uid <= 0:
        raise ValueError(f"binding uid must be a positive non-zero integer, got {uid!r} (refuse root UID 0)")

    if binding['uid_scope_confirmed'] is not True:
        raise ValueError("binding uid_scope_confirmed must be explicitly True")

    proxies = binding['proxy_endpoints']
    if not isinstance(proxies, list) or not proxies:
        raise ValueError("proxy_endpoints must be a non-empty list of endpoints")
    for idx, ep in enumerate(proxies):
        validate_endpoint(ep, idx, "proxy")

    internals = binding['internal_endpoints']
    if not isinstance(internals, list):
        raise ValueError("internal_endpoints must be a list of endpoints")
    for idx, ep in enumerate(internals):
        validate_endpoint(ep, idx, "internal")


def render_guard(policy: Dict[str, Any], binding: Dict[str, Any]) -> str:
    """Render nftables ruleset string for table inet assisthub_security.

    Pure function. Does not execute or write to disk.
    Refuses flush ruleset, refuses touching other tables or interfaces.
    """
    from security_policy import validate_security_policy
    validate_security_policy(policy)
    validate_egress_binding(binding)

    uid = binding['uid']
    lines = [
        "#!/usr/sbin/nft -f",
        "# Auto-generated scoped egress guard for AssistHub.",
        "# Applies strictly to table inet assisthub_security.",
        "",
        "table inet assisthub_security {",
        "    chain output {",
        "        type filter hook output priority 0; policy accept;",
        "",
        f"        # Fast-path for non-target traffic: only filter UID {uid}",
        f"        meta skuid != {uid} accept",
        "",
        "        # Allow established and related connections for target UID",
        "        ct state established,related accept",
        "",
        "        # Allow explicit proxy endpoints",
    ]

    for ep in binding['proxy_endpoints']:
        proto = ep['protocol']
        port = ep['port']
        addr = ep['ip']
        ip_family = "ip6" if ':' in addr else "ip"
        lines.append(f"        meta l4proto {proto} {ip_family} daddr {addr} {proto} dport {port} accept")

    if binding['internal_endpoints']:
        lines.append("")
        lines.append("        # Allow explicit internal endpoints")
        for ep in binding['internal_endpoints']:
            proto = ep['protocol']
            port = ep['port']
            addr = ep['ip']
            ip_family = "ip6" if ':' in addr else "ip"
            lines.append(f"        meta l4proto {proto} {ip_family} daddr {addr} {proto} dport {port} accept")

    lines.extend([
        "",
        f"        # Drop all remaining outbound traffic from UID {uid} (no 18081 bypass, no DNS bypass, no direct WAN)",
        f"        log prefix \"[assisthub-egress-blocked] \" group 0",
        "        drop",
        "    }",
        "}",
        "",
    ])

    return "\n".join(lines)


def render_unload_guard() -> str:
    """Render nftables commands to remove only table inet assisthub_security."""
    return "\n".join([
        "#!/usr/sbin/nft -f",
        "# Scoped cleanup: removes only table inet assisthub_security without touching other tables.",
        "table inet assisthub_security {",
        "}",
        "delete table inet assisthub_security",
        "",
    ])
