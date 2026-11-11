#!/usr/bin/env python3
"""Isolated network namespace test harness for AssistHub egress guard.

Tests nftables egress rules within an isolated Linux network namespace without
touching host routing, UFW, or production network interfaces.
Dry-run renders on every platform. Kernel checks require Linux.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Check nftables load, UID-rule presence, unload and namespace cleanup in an isolated Linux namespace."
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

    if args.timeout <= 0 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", args.netns_name):
        print("ERROR: timeout must be positive and namespace must be a safe name", file=sys.stderr)
        return 1

    try:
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
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.dry_run:
        print(ruleset)
        print(render_unload_guard())
        return 0

    if sys.platform != "linux":
        print(f"NOT_RUN: Host platform is {sys.platform!r}; Linux kernel required.")
        return 0
    if not args.allow_test_run:
        print("ERROR: Refusing execution without --allow-test-run", file=sys.stderr)
        return 1
    for tool in ("ip", "nft"):
        if not shutil.which(tool):
            print(f"NOT_RUN: Missing required tool {tool!r} on PATH.", file=sys.stderr)
            return 2
    if os.geteuid() != 0:
        print("NOT_RUN: Root/CAP_NET_ADMIN privileges required.", file=sys.stderr)
        return 2

    netns = args.netns_name
    owned = False
    cleanup_ok = True
    try:
        subprocess.run(["ip", "netns", "add", netns], check=True, timeout=args.timeout)
        owned = True
        subprocess.run(["ip", "-n", netns, "link", "set", "lo", "up"], check=True, timeout=args.timeout)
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
        print("Kernel readback: table inet assisthub_security contains the expected skuid rule.")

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
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"FAILED: namespace check: {exc}", file=sys.stderr)
        return 1
    finally:
        if owned:
            print(f"Cleaning up test namespace {netns}...")
            try:
                subprocess.run(["ip", "netns", "del", netns], capture_output=True,
                               check=True, timeout=args.timeout)
            except (OSError, subprocess.SubprocessError) as exc:
                cleanup_ok = False
                print(f"FAILED: namespace cleanup: {exc}", file=sys.stderr)

    if not cleanup_ok:
        return 1
    print("PASS: Isolated namespace nft load, skuid-rule readback, unload and namespace cleanup completed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
