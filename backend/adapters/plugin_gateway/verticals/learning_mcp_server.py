#!/usr/bin/env python3
"""Real Runnable Stdio JSON-RPC 2.0 MCP Server for Learning P0 (V17P-W11 / Gate P17).

Registers MCP tools:
- `learning_create_outline`
- `learning_edit_outline`
- `learning_build_lesson`
- `learning_ask_question`
- `learning_submit_answer`
- `learning_get_progress`

Supports pluggable `tutor_backend`:
- Live HTTP OpenAI-compatible MGRS/model endpoint (`--tutor-endpoint` + `--tutor-model`)
- Honest local deterministic source-grounded fixture evaluator when no endpoint is supplied

Stores durable progress strictly under `PluginStoreLayout.domain_dir_for("mimi.vertical.learning")`.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any

# Ensure repository root is importable even under W05 scrubbed child environment.
REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from adapters.plugin_gateway.contracts import PluginContractError  # noqa: E402
from adapters.plugin_gateway.verticals.learning_workflow import (  # noqa: E402
    LEARNING_PLUGIN_ID,
    LEARNING_VERSION,
    LearningEngine,
    LocalFixtureTutorBackend,
    OpenAICompatibleTutorBackend,
    TutorBackend,
    learning_tool_definitions,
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


def _dispatch_tool(engine: LearningEngine, name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "learning_create_outline":
        return engine.create_outline(
            session_id=args["session_id"],
            source_paths=args["source_paths"],
            title=args.get("title"),
            turn_context=args.get("turn_context"),
        )
    if name == "learning_edit_outline":
        return engine.edit_outline(
            session_id=args["session_id"],
            sections=args.get("sections"),
            rename=args.get("rename"),
            reorder=args.get("reorder"),
            add_section=args.get("add_section"),
            remove_section_id=args.get("remove_section_id"),
        )
    if name == "learning_build_lesson":
        return engine.build_lesson(
            session_id=args["session_id"],
            section_id=args.get("section_id"),
            mark_read=bool(args.get("mark_read", False)),
            read_confirmed=bool(args.get("read_confirmed", False)),
            read_evidence=args.get("read_evidence"),
            turn_context=args.get("turn_context"),
        )
    if name == "learning_ask_question":
        return engine.ask_question(
            session_id=args["session_id"],
            section_id=args.get("section_id"),
            concept_id=args.get("concept_id"),
            check_kind=args.get("check_kind"),
            user_message=args.get("user_message"),
            mode=args.get("mode"),
            turn_context=args.get("turn_context"),
        )
    if name == "learning_submit_answer":
        return engine.submit_answer(
            session_id=args["session_id"],
            question_id=args["question_id"],
            answer=args["answer"],
            independent_check=args.get("independent_check"),
            mode=args.get("mode"),
            turn_context=args.get("turn_context"),
        )
    if name == "learning_get_progress":
        return engine.get_progress(session_id=args["session_id"])
    raise PluginContractError("E_UNSUPPORTED", f"Unknown Learning MCP tool: {name!r}")


def serve_stdio(engine: LearningEngine) -> int:
    tools = learning_tool_definitions()
    while True:
        msg, framing = _read_frame()
        if msg is None:
            return 0
        method = msg.get("method")
        rid = msg.get("id")
        params = msg.get("params") or {}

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
                                "name": LEARNING_PLUGIN_ID,
                                "version": LEARNING_VERSION,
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
                session_ids = engine.store.list_json_keys("sessions")
                resources = [
                    {
                        "uri": f"learning://sessions/{sid}",
                        "name": f"Learning session {sid}",
                        "mimeType": "application/json",
                    }
                    for sid in session_ids
                ]
                _send_frame({"jsonrpc": "2.0", "id": rid, "result": {"resources": resources}}, framing)
            elif method == "resources/read":
                uri = str(params.get("uri") or "")
                prefix = "learning://sessions/"
                if not uri.startswith(prefix):
                    raise PluginContractError("E_BAD_MANIFEST", f"Unsupported resource URI {uri!r}")
                sid = uri[len(prefix):]
                progress = engine.get_progress(session_id=sid)
                _send_frame(
                    {
                        "jsonrpc": "2.0",
                        "id": rid,
                        "result": {
                            "contents": [
                                {
                                    "uri": uri,
                                    "mimeType": "application/json",
                                    "text": json.dumps(progress, sort_keys=True),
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
    parser = argparse.ArgumentParser(description="Mimi Learning P0 Stdio MCP Server")
    parser.add_argument("--state-root", required=True, help="Absolute Mimi state_root directory")
    parser.add_argument(
        "--allowed-root",
        action="append",
        default=[],
        help="Authorized local root directory for source text files (repeatable)",
    )
    parser.add_argument("--tutor-endpoint", default=None, help="Optional OpenAI-compatible MGRS HTTP endpoint URL")
    parser.add_argument("--tutor-model", default=None, help="Model ID for live tutor endpoint")
    args = parser.parse_args(argv)

    tutor: TutorBackend
    if args.tutor_endpoint and args.tutor_model:
        api_key = os.environ.pop("LEARNING_TUTOR_API_KEY", None)
        tutor = OpenAICompatibleTutorBackend(
            endpoint_url=args.tutor_endpoint,
            model=args.tutor_model,
            api_key=api_key,
        )
    else:
        tutor = LocalFixtureTutorBackend()

    engine = LearningEngine(args.state_root, allowed_roots=args.allowed_root, tutor_backend=tutor)
    return serve_stdio(engine)


if __name__ == "__main__":
    raise SystemExit(main())
