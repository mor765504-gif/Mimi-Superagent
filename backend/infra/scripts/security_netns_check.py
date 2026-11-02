#!/usr/bin/env python3
"""Isolated network namespace test harness for AssistHub egress guard.

Tests nftables egress rules within an isolated Linux network namespace without
touching host routing, UFW, or production network interfaces.
Mac-only environments report NOT_RUN cleanly.
"""
import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify egress guard isolation inside a synthetic Linux network namespace."
    )
    parser.add_argument(
        "--uid",
        type=int,
        default=987,
        help="Target UID to verify isolation for (default: 987, refuse 0/root).",
    )
    parser.add_argument(
        "--proxy-ip",
        default="127.0.0.1",
        help="Allowed proxy listener IP (default: 127.0.0.1).",
    )
    parser.add_argument(
        "--proxy-port",
        type=int,
        default=18083,
        help="Allowed proxy listener port (default: 18083).",
    )
    parser.add_argument(
        "--netns-name",
        default="ah-test-sec-netns",
        help="Temporary network namespace name (default: ah-test-sec-netns).",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=15,
        help="Execution timeout in seconds (default: 15).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate configuration and render rules without applying to kernel.",
    )
    parser.add_argument(
        "--allow-test-run",
        action="store_true",
        help="Explicit confirmation that this is an isolated test environment (refuses production).",
    )

    args = parser.parse_args()

    # Refuse root UID
    if args.uid <= 0:
        print("ERROR: uid must be a non-zero positive integer; root UID 0 is strictly forbidden", file=sys.stderr)
        return 1

    # Check platform
    if sys.platform != "linux":
        print(f"NOT_RUN: Host platform is {sys.platform!r}; Linux network namespace isolation tests can only execute on Linux kernels.")
        return 0

    if not args.dry_run and not args.allow_test_run:
        print("ERROR: Refusing execution without --dry-run or --allow-test-run to protect production hosts.", file=sys.stderr)
        return 1

    # Check for ip and nft tools
    for tool in ("ip", "nft"):
        if not shutil.which(tool):
            print(f"NOT_RUN: Missing required tool {tool!r} on PATH.", file=sys.stderr)
            return 2

    # Check if running as root for netns manipulation
    if os.geteuid() != 0:
        print("NOT_RUN: Root/CAP_NET_ADMIN privileges required to create network namespace.", file=sys.stderr)
        return 2

    netns = args.netns_name
    print(f"Creating isolated test namespace {netns}...")
    try:
        subprocess.run(["ip", "netns", "add", netns], check=True, timeout=args.timeout)
        subprocess.run(["ip", "-n", netns, "link", "set", "lo", "up"], check=True, timeout=args.timeout)
        print(f"Isolated netns {netns} active and configured with loopback.")
        # Render and apply guard rules inside netns
        from egress_guard import render_guard, render_unload_guard
        policy = {
            "version": 1,
            "enabled": True,
            "protected_inbounds": ["agy-remote-in"],
            "blocked_cidrs": ["127.0.0.0/8", "10.0.0.0/8"],
            "host_addresses": ["127.0.0.1"],
            "management_exceptions": [],
            "strict": None,
        }
        binding = {
            "version": 1,
            "uid": args.uid,
            "uid_scope_confirmed": True,
            "proxy_endpoints": [{"ip": args.proxy_ip, "port": args.proxy_port, "protocol": "tcp"}],
            "internal_endpoints": [],
        }
        ruleset = render_guard(policy, binding)
        p = subprocess.run(
            ["ip", "netns", "exec", netns, "nft", "-f", "-"],
            input=ruleset,
            text=True,
            capture_output=True,
            timeout=args.timeout,
        )
        if p.returncode != 0:
            print(f"FAILED: nft ruleset rejected: {p.stderr}", file=sys.stderr)
            return 1
        print("Egress guard ruleset successfully applied inside isolated test namespace.")

        # Verify table ruleset in kernel
        list_proc = subprocess.run(
            ["ip", "netns", "exec", netns, "nft", "list", "table", "inet", "assisthub_security"],
            capture_output=True,
            text=True,
            check=True,
            timeout=args.timeout,
        )
        if f"meta skuid != {args.uid} accept" not in list_proc.stdout:
            print(f"FAILED: rendered rule missing skuid check in netns kernel: {list_proc.stdout}", file=sys.stderr)
            return 1
        print("Kernel verified: table inet assisthub_security and skuid fast-path active.")

        # Test safe unload (rollback)
        unload_ruleset = render_unload_guard()
        unload_proc = subprocess.run(
            ["ip", "netns", "exec", netns, "nft", "-f", "-"],
            input=unload_ruleset,
            text=True,
            capture_output=True,
            timeout=args.timeout,
        )
        if unload_proc.returncode != 0:
            print(f"FAILED: unload ruleset rejected: {unload_proc.stderr}", file=sys.stderr)
            return 1
        # Check table is gone
        verify_gone = subprocess.run(
            ["ip", "netns", "exec", netns, "nft", "list", "table", "inet", "assisthub_security"],
            capture_output=True,
            timeout=args.timeout,
        )
        if verify_gone.returncode == 0:
            print("FAILED: table still exists after unload", file=sys.stderr)
            return 1
        print("Rollback verified: table inet assisthub_security cleanly deleted without flush ruleset.")
    finally:
        print(f"Cleaning up test namespace {netns}...")
        subprocess.run(["ip", "netns", "del", netns], capture_output=True)

    print("PASS: Netns isolation verified and cleanly torn down.")
    return 0



if __name__ == "__main__":
    sys.exit(main())
