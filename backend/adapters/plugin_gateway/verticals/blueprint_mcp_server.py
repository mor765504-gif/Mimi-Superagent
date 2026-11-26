#!/usr/bin/env python3
"""Real Runnable Stdio JSON-RPC 2.0 MCP Server for Blueprint P0 (V17P-W11 / Gate P16).

Registers MCP tools:
- `blueprint_inspect_repos`
- `blueprint_diff_inventory`
- `blueprint_generate_spec`
- `blueprint_resume_job`

Stores durable checkpoints strictly under `PluginStoreLayout.domain_dir_for("mimi.vertical.blueprint")`.
Zero shadow SQLite DBs; zero second global schedulers.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

# Ensure repository root is importable even under W05 scrubbed child environment.
REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from adapters.plugin_gateway.contracts import PluginContractError  # noqa: E402
from adapters.plugin_gateway.verticals.blueprint_workflow import (  # noqa: E402
    BLUEPRINT_PLUGIN_ID,
    BLUEPRINT_VERSION,
    BlueprintEngine,
    blueprint_tool_definitions,
)

SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")


def _send_frame(payload: dict[str, Any], framing: str) -> None:
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if framing == "content_length":
        frame = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body
    else:
        frame = body + b"\n"
    sys.stdout.buffer.write(frame)
    sys.stdout.buffer.flush()


def _read_frame() -> tuple[dict[str, Any] | None, str]:
    stdin = sys.stdin.buffer
    while True:
        raw_line = stdin.readline()
        if not raw_line:
            return (None, "newline")
        stripped = raw_line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith(b"content-length:"):
            length = int(stripped.split(b":", 1)[1].strip())
            while True:
                hdr = stdin.readline()
                if not hdr or hdr in (b"\r\n", b"\n"):
                    break
            body = stdin.read(length)
            if not body:
                return (None, "content_length")
            return (json.loads(body.decode("utf-8")), "content_length")
        return (json.loads(stripped.decode("utf-8")), "newline")


def _dispatch_tool(engine: BlueprintEngine, name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "blueprint_inspect_repos":
        return engine.inspect_repos(
            job_id=args["job_id"],
            source_repo=args["source_repo"],
            source_ref=args["source_ref"],
            target_repo=args["target_repo"],
            target_ref=args["target_ref"],
        )
    if name == "blueprint_diff_inventory":
        return engine.diff_inventory(job_id=args["job_id"])
    if name == "blueprint_generate_spec":
        return engine.generate_spec(job_id=args["job_id"])
    if name == "blueprint_resume_job":
        return engine.resume_job(
            job_id=args["job_id"],
            source_repo=args.get("source_repo"),
            source_ref=args.get("source_ref"),
            target_repo=args.get("target_repo"),
            target_ref=args.get("target_ref"),
            stop_after_stage=args.get("stop_after_stage"),
        )
    raise PluginContractError("E_UNSUPPORTED", f"Unknown Blueprint MCP tool: {name!r}")


def serve_stdio(engine: BlueprintEngine) -> int:
    tools = blueprint_tool_definitions()
    while True:
        msg, framing = _read_frame()
        if msg is None:
            return 0
        method = msg.get("method")
        rid = msg.get("id")
        params = msg.get("params") or {}

        # Notifications have no id
        if rid is None:
            continue

        try:
            if method == "initialize":
                req_proto = params.get("protocolVersion")
                proto = req_proto if req_proto in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
                _send_frame(
                    {
                        "jsonrpc": "2.0",
                        "id": rid,
                        "result": {
                            "protocolVersion": proto,
                            "capabilities": {
                                "tools": {"listChanged": False},
                                "resources": {"listChanged": False},
                            },
                            "serverInfo": {
                                "name": BLUEPRINT_PLUGIN_ID,
                                "version": BLUEPRINT_VERSION,
                            },
                        },
                    },
                    framing,
                )
            elif method == "ping":
                _send_frame({"jsonrpc": "2.0", "id": rid, "result": {}}, framing)
            elif method == "tools/list":
                _send_frame({"jsonrpc": "2.0", "id": rid, "result": {"tools": tools}}, framing)
            elif method == "resources/list":
                job_ids = engine.store.list_json_keys("jobs")
                resources = [
                    {
                        "uri": f"blueprint://jobs/{jid}",
                        "name": f"Blueprint job {jid}",
                        "mimeType": "application/json",
                    }
                    for jid in job_ids
                ]
                _send_frame({"jsonrpc": "2.0", "id": rid, "result": {"resources": resources}}, framing)
            elif method == "resources/read":
                uri = str(params.get("uri") or "")
                prefix = "blueprint://jobs/"
                if not uri.startswith(prefix):
                    raise PluginContractError("E_BAD_MANIFEST", f"Unsupported resource URI {uri!r}")
                jid = uri[len(prefix):]
                job = engine.load_job(jid)
                if job is None:
                    raise PluginContractError("E_NOT_INSTALLED", f"Blueprint job {jid!r} not found")
                _send_frame(
                    {
                        "jsonrpc": "2.0",
                        "id": rid,
                        "result": {
                            "contents": [
                                {
                                    "uri": uri,
                                    "mimeType": "application/json",
                                    "text": json.dumps(job, sort_keys=True),
                                }
                            ]
                        },
                    },
                    framing,
                )
            elif method == "tools/call":
                tname = str(params.get("name") or "")
                targs = params.get("arguments")
                if not isinstance(targs, dict):
                    raise PluginContractError("E_BAD_MANIFEST", "tools/call arguments must be a JSON object")
                payload = _dispatch_tool(engine, tname, targs)
                _send_frame(
                    {
                        "jsonrpc": "2.0",
                        "id": rid,
                        "result": {
                            "content": [{"type": "text", "text": json.dumps(payload, sort_keys=True)}],
                            "structuredContent": payload,
                            "isError": False,
                        },
                    },
                    framing,
                )
            else:
                _send_frame(
                    {
                        "jsonrpc": "2.0",
                        "id": rid,
                        "error": {"code": -32601, "message": f"Method not found: {method}"},
                    },
                    framing,
                )
        except PluginContractError as exc:
            _send_frame({"jsonrpc": "2.0", "id": rid, "error": exc.to_rpc_error()}, framing)
        except KeyError as exc:
            err = PluginContractError("E_BAD_MANIFEST", f"Missing required parameter: {exc}")
            _send_frame({"jsonrpc": "2.0", "id": rid, "error": err.to_rpc_error()}, framing)
        except Exception as exc:
            err = PluginContractError("E_TRANSPORT_FAILURE", str(exc))
            _send_frame({"jsonrpc": "2.0", "id": rid, "error": err.to_rpc_error()}, framing)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mimi Blueprint P0 Stdio MCP Server")
    parser.add_argument("--state-root", required=True, help="Absolute Mimi state_root directory")
    parser.add_argument(
        "--allowed-root",
        action="append",
        default=[],
        help="Authorized local root directory for Git repository inspection (repeatable)",
    )
    args = parser.parse_args(argv)
    engine = BlueprintEngine(args.state_root, allowed_roots=args.allowed_root)
    return serve_stdio(engine)


if __name__ == "__main__":
    raise SystemExit(main())
