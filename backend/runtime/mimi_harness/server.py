"""Frontend-Compatible Local HTTP/SSE Host & AF_UNIX Lineage Socket Server.

Implements all 8 endpoints consumed by frontend/server/features/target_role/hermes.py:
  1. GET/POST /api/sessions
  2. GET      /api/sessions/{sid}/messages
  3. POST     /api/sessions/{sid}/chat
  4. POST     /api/sessions/{sid}/chat/stream  (supports X-Mimi-Run-Control: detach)
  5. GET      /v1/runs/{run_id}
  6. POST     /v1/runs/{run_id}/stop
  7. POST     /v1/runs/{run_id}/steer
  8. GET      /v1/runs/{run_id}/events          (supports ?after_seq=N)

Plus pure-Python AF_UNIX `LineageSocketServer` (`lineage.sock`) speaking the exact
JSON-newline protocol expected by `NativeTurnClient` / `LineageVerifierPort` so
`live_factory.py` boots and `blocks.js` unlocks interactive GenUI buttons (`native_identity: verified`).

Zero Hermes imports. Listens strictly on 127.0.0.1 and private 0o600 AF_UNIX socket.
"""
from __future__ import annotations

import ctypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import secrets
import socket
import sqlite3
import stat
import struct
import sys
import threading
import time
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, unquote, urlsplit

from .context_tracker import ContextTracker
from .contracts import AuthorityContext, RendererCapabilities, RunEvent
from .loop import TurnOutcome, UnifiedAgentLoop
from .providers import ProviderRoute


_LINEAGE_FRAME_LIMIT = 2 * 1024 * 1024


def _peer_uid(sock: socket.socket) -> int:
    if sys.platform.startswith("linux"):
        return struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
    if sys.platform == "darwin":
        uid, gid = ctypes.c_uint(), ctypes.c_uint()
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.getpeereid(sock.fileno(), ctypes.byref(uid), ctypes.byref(gid)) != 0:
            raise PermissionError("peer_uid_unavailable")
        return int(uid.value)
    raise PermissionError("peer_uid_platform_unsupported")


class SessionLineageStore:
    """Thread-safe session, message, and compression lineage store with optional SQLite persistence."""

    def __init__(self, profile: str = "default", *, db_path: Optional[str | Path] = None) -> None:
        self.profile = profile
        self.db_path = Path(db_path).expanduser().resolve() if db_path else None
        self._lock = threading.RLock()
        self._sessions: dict[str, dict[str, Any]] = {}
        self._messages: dict[str, list[dict[str, Any]]] = {}
        self._chains: dict[str, list[str]] = {}
        self._trackers: dict[str, ContextTracker] = {}
        self._msg_seq = 0
        self._conn: Optional[sqlite3.Connection] = None
        if self.db_path is not None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._init_db()
            self._load_from_db()

    def _init_db(self) -> None:
        assert self._conn is not None
        with self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS harness_sessions (
                    session_id TEXT PRIMARY KEY,
                    profile TEXT NOT NULL,
                    parent_session_id TEXT,
                    created_at REAL NOT NULL,
                    chain_json TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS harness_messages (
                    id INTEGER PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    profile TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    identity_json TEXT
                )
                """
            )

    def _load_from_db(self) -> None:
        assert self._conn is not None
        rows = self._conn.execute(
            "SELECT * FROM harness_sessions WHERE profile = ? ORDER BY created_at ASC",
            (self.profile,),
        ).fetchall()
        for r in rows:
            sid = r["session_id"]
            self._sessions[sid] = {
                "id": sid,
                "session_id": sid,
                "profile": r["profile"],
                "parent_session_id": r["parent_session_id"],
                "created_at": float(r["created_at"]),
            }
            self._messages[sid] = []
            self._trackers[sid] = ContextTracker()
            self._chains[sid] = json.loads(r["chain_json"])
        msg_rows = self._conn.execute(
            "SELECT * FROM harness_messages WHERE profile = ? ORDER BY id ASC",
            (self.profile,),
        ).fetchall()
        max_id = 0
        for mr in msg_rows:
            mid = int(mr["id"])
            max_id = max(max_id, mid)
            sid = mr["session_id"]
            if sid not in self._messages:
                self._messages[sid] = []
            row_dict: dict[str, Any] = {
                "id": mid,
                "session_id": sid,
                "role": mr["role"],
                "content": mr["content"],
                "created_at": float(mr["created_at"]),
            }
            if mr["identity_json"]:
                row_dict["native_message_identity"] = json.loads(mr["identity_json"])
            self._messages[sid].append(row_dict)
        max_global = self._conn.execute("SELECT COALESCE(MAX(id), 0) FROM harness_messages").fetchone()[0]
        self._msg_seq = max(max_id, int(max_global or 0))

    def _persist_session(self, sid: str) -> None:
        if self._conn is None:
            return
        sess = self._sessions[sid]
        chain = self._chains.get(sid, [sid])
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO harness_sessions(session_id, profile, parent_session_id, created_at, chain_json)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET chain_json=excluded.chain_json
                """,
                (
                    sess["session_id"],
                    sess["profile"],
                    sess.get("parent_session_id"),
                    float(sess["created_at"]),
                    json.dumps(chain, ensure_ascii=False),
                ),
            )

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def ensure_session(self, sid: Optional[str] = None, *, parent_sid: Optional[str] = None) -> dict[str, Any]:
        with self._lock:
            session_id = sid or ("sess_" + secrets.token_hex(6))
            if session_id not in self._sessions:
                self._sessions[session_id] = {
                    "id": session_id,
                    "session_id": session_id,
                    "profile": self.profile,
                    "parent_session_id": parent_sid,
                    "created_at": time.time(),
                }
                self._messages[session_id] = []
                self._trackers[session_id] = ContextTracker()
                if parent_sid and parent_sid in self._chains:
                    chain = list(self._chains[parent_sid])
                    if session_id not in chain:
                        chain.append(session_id)
                    self._chains[session_id] = chain
                    # Update root chain as well so lookup by reserved_sid returns full chain
                    root = chain[0]
                    self._chains[root] = chain
                    self._persist_session(root)
                else:
                    self._chains[session_id] = [session_id]
                self._persist_session(session_id)
            return dict(self._sessions[session_id])

    def rotate_session(self, parent_sid: str, new_sid: Optional[str] = None) -> str:
        with self._lock:
            self.ensure_session(parent_sid)
            child = new_sid or ("sess_" + secrets.token_hex(6))
            self.ensure_session(child, parent_sid=parent_sid)
            return child

    def list_sessions(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(v) for v in self._sessions.values()]

    def has_session(self, sid: str) -> bool:
        with self._lock:
            return sid in self._sessions

    def get_chain(self, reserved_sid: str) -> list[str]:
        with self._lock:
            return list(self._chains.get(reserved_sid, []))

    def get_tracker(self, sid: str) -> ContextTracker:
        with self._lock:
            self.ensure_session(sid)
            return self._trackers[sid]

    def append_message(
        self,
        sid: str,
        *,
        role: str,
        content: str,
        native_message_identity: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        with self._lock:
            self.ensure_session(sid)
            self._msg_seq += 1
            msg_id = self._msg_seq
            row: dict[str, Any] = {
                "id": msg_id,
                "session_id": sid,
                "role": role,
                "content": content,
                "created_at": time.time(),
            }
            if native_message_identity is not None:
                link = dict(native_message_identity)
                link["message_id"] = msg_id
                row["native_message_identity"] = link
            self._messages[sid].append(row)
            if self._conn is not None:
                with self._conn:
                    self._conn.execute(
                        """
                        INSERT INTO harness_messages(id, session_id, profile, role, content, created_at, identity_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            msg_id,
                            sid,
                            self.profile,
                            role,
                            content,
                            float(row["created_at"]),
                            json.dumps(row["native_message_identity"], ensure_ascii=False)
                            if "native_message_identity" in row
                            else None,
                        ),
                    )
            return dict(row)

    def get_messages(self, sid: str) -> list[dict[str, Any]]:
        with self._lock:
            self.ensure_session(sid)
            return [dict(m) for m in self._messages[sid]]


class LineageSocketServer:
    """Pure-Python AF_UNIX lineage server compatible with NativeTurnClient / LineageVerifierPort."""

    def __init__(
        self,
        socket_file: str | Path,
        stores_by_profile: dict[str, SessionLineageStore],
        *,
        allowed_uid: Optional[int] = None,
    ) -> None:
        self.socket_path = Path(socket_file).expanduser().resolve()
        self.stores = dict(stores_by_profile)
        self.allowed_uid = os.getuid() if allowed_uid is None else allowed_uid
        self._sock: Optional[socket.socket] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> "LineageSocketServer":
        parent = self.socket_path.parent
        parent.mkdir(parents=True, exist_ok=True)
        os.chmod(parent, 0o700)
        if self.socket_path.exists() or self.socket_path.is_symlink():
            st = self.socket_path.lstat()
            if stat.S_ISSOCK(st.st_mode):
                self.socket_path.unlink()
            else:
                raise ValueError(f"lineage_socket_path_not_socket:{self.socket_path}")
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(str(self.socket_path))
        os.chmod(self.socket_path, 0o600)
        sock.listen(16)
        sock.settimeout(0.25)
        self._sock = sock
        self._stop.clear()
        self._thread = threading.Thread(target=self._serve_loop, name="mimi-lineage-sock", daemon=True)
        self._thread.start()
        return self

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        try:
            if self.socket_path.exists():
                self.socket_path.unlink()
        except OSError:
            pass

    def _serve_loop(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_conn, args=(conn,), daemon=True).start()

    def _dispatch(self, req: Any) -> dict[str, Any]:
        if (
            not isinstance(req, dict)
            or set(req) != {"scope", "operation", "args"}
            or req["scope"] != ["native", "lineage"]
            or req["operation"] != "read_lineage"
            or not isinstance(req["args"], dict)
            or set(req["args"]) != {"profile", "reserved_sid", "parent_sid", "new_sid"}
        ):
            return {"error": {"status": 400, "code": "INVALID_LINEAGE_READ"}}
        args = req["args"]
        profile = args["profile"]
        if any(not isinstance(v, str) or not v or len(v) > 256 for v in args.values()) or profile not in self.stores:
            return {"error": {"status": 403, "code": "LINEAGE_PROFILE_DENIED"}}
        store = self.stores[profile]
        if any(not store.has_session(args[k]) for k in ("reserved_sid", "parent_sid", "new_sid")):
            return {"error": {"status": 403, "code": "LINEAGE_SESSION_MISSING"}}
        chain = store.get_chain(args["reserved_sid"])
        return {"result": {"profile": profile, "chain": chain}}

    def _handle_conn(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(5.0)
            if _peer_uid(conn) != self.allowed_uid:
                reply = {"error": {"status": 403, "code": "NATIVE_PEER_DENIED"}}
            else:
                buf = bytearray()
                while not buf.endswith(b"\n") and len(buf) <= _LINEAGE_FRAME_LIMIT:
                    part = conn.recv(65536)
                    if not part:
                        break
                    buf.extend(part)
                if not buf.endswith(b"\n") or len(buf) > _LINEAGE_FRAME_LIMIT:
                    reply = {"error": {"status": 400, "code": "NATIVE_FRAME_LIMIT"}}
                else:
                    reply = self._dispatch(json.loads(buf.decode("utf-8")))
            raw = json.dumps(reply, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii") + b"\n"
            conn.sendall(raw)
        except Exception:
            try:
                err = json.dumps({"error": {"status": 503, "code": "NATIVE_TURN_UNAVAILABLE"}}).encode("ascii") + b"\n"
                conn.sendall(err)
            except OSError:
                pass
        finally:
            try:
                conn.close()
            except OSError:
                pass


class _ManagedServerRun:
    """In-process background run hub supporting X-Mimi-Run-Control: detach, stop, steer, and after_seq replay."""

    def __init__(self, run_id: str, session_id: str, stream_message_id: str) -> None:
        self.run_id = run_id
        self.session_id = session_id
        self.stream_message_id = stream_message_id
        self.status = "running"
        self.content = ""
        self.error: Optional[str] = None
        self.native_message_identity: Optional[dict[str, Any]] = None
        self.cancel_event = threading.Event()
        self.steer_queue: list[str] = []
        self.finished = threading.Event()
        self._lock = threading.RLock()
        self._frames: list[tuple[int, str, dict[str, Any]]] = []
        self._subscribers: list[queue.Queue[Optional[tuple[int, str, dict[str, Any]]]]] = []
        self._seq = 0

    def publish(self, event_name: str, payload: dict[str, Any]) -> None:
        with self._lock:
            self._seq += 1
            frame_payload = dict(payload)
            frame_payload["seq"] = self._seq
            item = (self._seq, event_name, frame_payload)
            self._frames.append(item)
            for sub in list(self._subscribers):
                sub.put(item)

    def finish(self, status: str, *, content: str = "", error: Optional[str] = None, link: Optional[dict[str, Any]] = None) -> None:
        with self._lock:
            self.status = status
            self.content = content
            self.error = error
            if link is not None:
                self.native_message_identity = link
            self.finished.set()
            for sub in list(self._subscribers):
                sub.put(None)

    def subscribe(self, after_seq: int = 0) -> queue.Queue[Optional[tuple[int, str, dict[str, Any]]]]:
        q: queue.Queue[Optional[tuple[int, str, dict[str, Any]]]] = queue.Queue()
        with self._lock:
            for item in self._frames:
                if item[0] > after_seq:
                    q.put(item)
            if self.finished.is_set():
                q.put(None)
            else:
                self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[Optional[tuple[int, str, dict[str, Any]]]]) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "run_id": self.run_id,
                "session_id": self.session_id,
                "status": self.status,
                "output": self.content,
                "error": self.error,
                "native_message_identity": self.native_message_identity,
            }


def _format_sse(event_name: str, payload: dict[str, Any]) -> bytes:
    return f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")


class MimiHarnessServer:
    """Local 127.0.0.1 HTTP/SSE server implementing the 8 frontend endpoints + lineage.sock."""

    def __init__(
        self,
        *,
        loop: UnifiedAgentLoop,
        default_route: ProviderRoute,
        bearer_token: Optional[str] = None,
        profile: str = "default",
        principal: str = "local-owner",
        host: str = "127.0.0.1",
        port: int = 0,
        lineage_socket_path: Optional[str | Path] = None,
        route_resolver: Optional[Callable[[dict[str, Any]], ProviderRoute]] = None,
        db_path: Optional[str | Path] = None,
    ) -> None:
        self.loop = loop
        self.default_route = default_route
        self.bearer_token = bearer_token or secrets.token_hex(24)
        self.profile = profile
        self.principal = principal
        self.host = host
        self.port = port
        self.route_resolver = route_resolver
        self.sessions = SessionLineageStore(profile=profile, db_path=db_path)
        self._runs: dict[str, _ManagedServerRun] = {}
        self._runs_lock = threading.RLock()
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._http_thread: Optional[threading.Thread] = None
        self.lineage_server: Optional[LineageSocketServer] = (
            LineageSocketServer(lineage_socket_path, {profile: self.sessions})
            if lineage_socket_path is not None
            else None
        )

    @property
    def base_url(self) -> str:
        assert self._httpd is not None
        actual_host, actual_port = self._httpd.server_address[:2]
        return f"http://{actual_host}:{actual_port}"

    def start(self) -> "MimiHarnessServer":
        if self.lineage_server is not None:
            self.lineage_server.start()
        parent = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                return

            def _check_auth(self) -> bool:
                hdr = self.headers.get("Authorization", "")
                if not hdr.startswith("Bearer "):
                    self._send_json(401, {"error": {"code": "UNAUTHORIZED", "message": "Bearer token required"}})
                    return False
                provided = hdr[7:].strip()
                if not secrets.compare_digest(provided.encode("utf-8"), parent.bearer_token.encode("utf-8")):
                    self._send_json(401, {"error": {"code": "UNAUTHORIZED", "message": "Invalid bearer token"}})
                    return False
                return True

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length", "0") or "0")
                if length <= 0:
                    return {}
                raw = self.rfile.read(min(length, 8 * 1024 * 1024))
                data = json.loads(raw.decode("utf-8"))
                return data if isinstance(data, dict) else {}

            def _send_json(self, status: int, body: dict[str, Any]) -> None:
                raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("X-Mimi-Harness-Backend", "unified")
                self.send_header("X-Mimi-Privacy-Boundary", "harness")
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                if not self._check_auth():
                    return
                parsed = urlsplit(self.path)
                path = parsed.path
                query = parse_qs(parsed.query)

                if path == "/api/sessions":
                    self._send_json(200, {"data": parent.sessions.list_sessions()})
                    return

                if path.startswith("/api/sessions/") and path.endswith("/messages"):
                    sid = unquote(path[len("/api/sessions/") : -len("/messages")])
                    parent.sessions.ensure_session(sid)
                    self._send_json(200, {"session_id": sid, "data": parent.sessions.get_messages(sid)})
                    return

                if path.startswith("/api/sessions/"):
                    sid = unquote(path[len("/api/sessions/") :])
                    sess = parent.sessions.ensure_session(sid)
                    self._send_json(200, {"session": sess})
                    return

                if path.startswith("/v1/runs/") and path.endswith("/events"):
                    rid = unquote(path[len("/v1/runs/") : -len("/events")])
                    after_seq = int((query.get("after_seq") or ["0"])[0])
                    run_obj = parent._get_run(rid)
                    if run_obj is None:
                        self._send_json(404, {"error": {"code": "RUN_NOT_FOUND", "message": "Run not found"}})
                        return
                    self._stream_run_sse(run_obj, after_seq=after_seq)
                    return

                if path.startswith("/v1/runs/"):
                    rid = unquote(path[len("/v1/runs/") :])
                    run_obj = parent._get_run(rid)
                    if run_obj is None:
                        self._send_json(404, {"error": {"code": "RUN_NOT_FOUND", "message": "Run not found"}})
                        return
                    self._send_json(200, run_obj.snapshot())
                    return

                self._send_json(404, {"error": {"code": "NOT_FOUND", "message": f"Unknown path: {path}"}})

            def do_POST(self) -> None:
                if not self._check_auth():
                    return
                parsed = urlsplit(self.path)
                path = parsed.path
                body = self._read_json()

                if path == "/api/sessions":
                    sess = parent.sessions.ensure_session(body.get("session_id"), parent_sid=body.get("parent_session_id"))
                    self._send_json(200, {**sess, "session": sess})
                    return

                if path.startswith("/api/sessions/") and path.endswith("/chat"):
                    sid = unquote(path[len("/api/sessions/") : -len("/chat")])
                    res = parent._execute_sync_chat(sid, body)
                    if res.get("error_code") in ("PRIVACY_REFUSED", "PRIVACY_COVERAGE_INCOMPLETE"):
                        self._send_json(422, {"error": {"code": res["error_code"], "message": res.get("error") or "Blocked by local privacy gateway"}})
                        return
                    self._send_json(200, res)
                    return

                if path.startswith("/api/sessions/") and path.endswith("/chat/stream"):
                    sid = unquote(path[len("/api/sessions/") : -len("/chat/stream")])
                    detach = self.headers.get("X-Mimi-Run-Control", "").strip().lower() == "detach"
                    run_obj = parent._start_async_chat(sid, body)
                    self._stream_run_sse(run_obj, after_seq=0, cancel_on_disconnect=not detach)
                    return

                if path.startswith("/v1/runs/") and path.endswith("/stop"):
                    rid = unquote(path[len("/v1/runs/") : -len("/stop")])
                    run_obj = parent._get_run(rid)
                    if run_obj is None:
                        self._send_json(404, {"error": {"code": "RUN_NOT_FOUND", "message": "Run not found"}})
                        return
                    run_obj.cancel_event.set()
                    self._send_json(200, {"run_id": rid, "status": "stopping" if not run_obj.finished.is_set() else run_obj.status, "ok": True})
                    return

                if path.startswith("/v1/runs/") and path.endswith("/steer"):
                    rid = unquote(path[len("/v1/runs/") : -len("/steer")])
                    run_obj = parent._get_run(rid)
                    if run_obj is None:
                        self._send_json(404, {"error": {"code": "RUN_NOT_FOUND", "message": "Run not found"}})
                        return
                    if run_obj.finished.is_set():
                        self._send_json(409, {"error": {"code": "RUN_ALREADY_TERMINAL", "message": "Cannot steer terminal run"}})
                        return
                    text = body.get("text") or body.get("message") or body.get("input") or ""
                    if not isinstance(text, str) or not text.strip():
                        self._send_json(400, {"error": {"code": "INVALID_STEER", "message": "Non-empty steer text required"}})
                        return
                    run_obj.steer_queue.append(text.strip())
                    self._send_json(200, {"run_id": rid, "accepted": True, "status": run_obj.status})
                    return

                self._send_json(404, {"error": {"code": "NOT_FOUND", "message": f"Unknown path: {path}"}})

            def _stream_run_sse(self, run_obj: _ManagedServerRun, *, after_seq: int = 0, cancel_on_disconnect: bool = False) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.send_header("X-Mimi-Harness-Backend", "unified")
                self.send_header("X-Mimi-Privacy-Boundary", "harness")
                self.end_headers()
                sub = run_obj.subscribe(after_seq=after_seq)
                try:
                    while True:
                        item = sub.get()
                        if item is None:
                            break
                        _, ev_name, payload = item
                        self.wfile.write(_format_sse(ev_name, payload))
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    if cancel_on_disconnect:
                        run_obj.cancel_event.set()
                finally:
                    run_obj.unsubscribe(sub)
                    self.close_connection = True

        self._httpd = ThreadingHTTPServer((self.host, self.port), Handler)
        self._httpd.daemon_threads = True
        self._http_thread = threading.Thread(target=self._httpd.serve_forever, name="mimi-harness-http", daemon=True)
        self._http_thread.start()
        return self

    def close(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._http_thread is not None:
            self._http_thread.join(timeout=3.0)
            self._http_thread = None
        if self.lineage_server is not None:
            self.lineage_server.close()
        self.sessions.close()

    def _get_run(self, rid: str) -> Optional[_ManagedServerRun]:
        with self._runs_lock:
            return self._runs.get(rid)

    def _resolve_route(self, body: dict[str, Any]) -> ProviderRoute:
        if self.route_resolver is not None:
            return self.route_resolver(body)
        model_override = body.get("model")
        opts = body.get("model_options") or {}
        effort = None
        if isinstance(opts, dict):
            reasoning = opts.get("reasoning")
            if isinstance(reasoning, dict) and reasoning.get("effort"):
                effort = str(reasoning["effort"])
            elif opts.get("reasoning_effort"):
                effort = str(opts["reasoning_effort"])
        return ProviderRoute(
            provider_id=str(body.get("provider") or self.default_route.provider_id),
            protocol=self.default_route.protocol,
            base_url=self.default_route.base_url,
            model_id=str(model_override or self.default_route.model_id),
            api_key=self.default_route.api_key,
            reasoning_effort=effort if effort is not None else self.default_route.reasoning_effort,
            extra_headers=self.default_route.extra_headers,
        )

    def _build_authority(self, sid: str) -> AuthorityContext:
        return AuthorityContext(
            principal=self.principal,
            profile=self.profile,
            account="local",
            session_id=sid,
            scope=f"session:{sid}",
            authority_generation=1,
            grants=frozenset({"read", "chat"}),
        )

    def _extract_effort(self, body: dict[str, Any]) -> Optional[str]:
        opts = body.get("model_options")
        if isinstance(opts, dict):
            reasoning = opts.get("reasoning")
            if isinstance(reasoning, dict) and reasoning.get("effort"):
                return str(reasoning["effort"])
            if opts.get("reasoning_effort"):
                return str(opts["reasoning_effort"])
        return body.get("reasoning_effort")

    def _execute_sync_chat(self, sid: str, body: dict[str, Any]) -> dict[str, Any]:
        self.sessions.ensure_session(sid)
        message = str(body.get("message") or body.get("input") or "")
        history = [
            {"role": m["role"], "content": m["content"]}
            for m in self.sessions.get_messages(sid)
            if m.get("role") in ("user", "assistant")
        ]
        self.sessions.append_message(sid, role="user", content=message)
        run_id = "run_" + secrets.token_hex(8)
        stream_msg_id = "smsg_" + secrets.token_hex(6)
        outcome = self.loop.run_turn(
            user_message=message,
            authority=self._build_authority(sid),
            route=self._resolve_route(body),
            renderer=RendererCapabilities(),
            history=history,
            tracker=self.sessions.get_tracker(sid),
            caller_reasoning_effort=self._extract_effort(body),
            run_id=run_id,
        )
        run_status = outcome.status if outcome.status in ("completed", "failed", "cancelled") else "failed"
        proto_link = {
            "native_identity": "verified",
            "role": "assistant",
            "run_status": run_status,
            "origin_session_id": sid,
            "session_id": sid,
            "run_id": run_id,
            "stream_message_id": stream_msg_id,
        }
        row = self.sessions.append_message(
            sid,
            role="assistant",
            content=outcome.content,
            native_message_identity=proto_link,
        )
        verified_link = row["native_message_identity"]
        managed = _ManagedServerRun(run_id, sid, stream_msg_id)
        managed.finish(run_status, content=outcome.content, error=outcome.error, link=verified_link)
        with self._runs_lock:
            self._runs[run_id] = managed
        return {
            "session_id": sid,
            "run_id": run_id,
            "status": run_status,
            "error": outcome.error,
            "error_code": getattr(outcome, "error_code", None),
            "message": row,
            "native_message_identity": verified_link,
            "committed-row": row,
        }

    def _start_async_chat(self, sid: str, body: dict[str, Any]) -> _ManagedServerRun:
        self.sessions.ensure_session(sid)
        message = str(body.get("message") or body.get("input") or "")
        history = [
            {"role": m["role"], "content": m["content"]}
            for m in self.sessions.get_messages(sid)
            if m.get("role") in ("user", "assistant")
        ]
        self.sessions.append_message(sid, role="user", content=message)
        run_id = "run_" + secrets.token_hex(8)
        stream_msg_id = "smsg_" + secrets.token_hex(6)
        managed = _ManagedServerRun(run_id, sid, stream_msg_id)
        with self._runs_lock:
            self._runs[run_id] = managed

        def _worker() -> None:
            def _on_event(ev: RunEvent) -> None:
                if ev.event_type == "run.started":
                    managed.publish("run.started", {"session_id": sid, "run_id": run_id, "status": "running", "message_id": stream_msg_id})
                elif ev.event_type == "text_delta":
                    managed.publish("assistant.delta", {"session_id": sid, "run_id": run_id, "message_id": stream_msg_id, "delta": ev.payload["delta"]})
                elif ev.event_type == "tool_call":
                    managed.publish("tool.call", {"session_id": sid, "run_id": run_id, **dict(ev.payload)})
                elif ev.event_type == "tool_result":
                    managed.publish("tool.result", {"session_id": sid, "run_id": run_id, **dict(ev.payload)})
                elif ev.event_type == "approval_required":
                    managed.publish("approval_required", {"session_id": sid, "run_id": run_id, **dict(ev.payload)})
                elif ev.event_type == "steered":
                    managed.publish("run.steered", {"session_id": sid, "run_id": run_id, **dict(ev.payload)})

            try:
                outcome: TurnOutcome = self.loop.run_turn(
                    user_message=message,
                    authority=self._build_authority(sid),
                    route=self._resolve_route(body),
                    renderer=RendererCapabilities(),
                    history=history,
                    tracker=self.sessions.get_tracker(sid),
                    caller_reasoning_effort=self._extract_effort(body),
                    run_id=run_id,
                    cancel_event=managed.cancel_event,
                    steer_queue=managed.steer_queue,
                    on_event=_on_event,
                )
                run_status = outcome.status if outcome.status in ("completed", "failed", "cancelled") else "failed"
                proto_link = {
                    "native_identity": "verified",
                    "role": "assistant",
                    "run_status": run_status,
                    "origin_session_id": sid,
                    "session_id": sid,
                    "run_id": run_id,
                    "stream_message_id": stream_msg_id,
                }
                row = self.sessions.append_message(
                    sid,
                    role="assistant",
                    content=outcome.content,
                    native_message_identity=proto_link,
                )
                verified_link = row["native_message_identity"]
                managed.publish(
                    "assistant.completed",
                    {
                        "session_id": sid,
                        "run_id": run_id,
                        "message_id": stream_msg_id,
                        "content": outcome.content,
                        "native_message_identity": verified_link,
                    },
                )
                managed.publish(
                    f"run.{run_status}",
                    {
                        "session_id": sid,
                        "run_id": run_id,
                        "message_id": stream_msg_id,
                        "status": run_status,
                        "content": outcome.content,
                        "error": outcome.error,
                        **({"code": outcome.error_code} if getattr(outcome, "error_code", None) else {}),
                        "native_message_identity": verified_link,
                    },
                )
                managed.publish("done", {"session_id": sid, "run_id": run_id, "status": run_status})
                managed.finish(run_status, content=outcome.content, error=outcome.error, link=verified_link)
            except Exception as exc:
                managed.publish("run.failed", {"session_id": sid, "run_id": run_id, "status": "failed", "error": str(exc)})
                managed.publish("done", {"session_id": sid, "run_id": run_id, "status": "failed"})
                managed.finish("failed", error=str(exc))

        threading.Thread(target=_worker, name=f"mimi-run-{run_id}", daemon=True).start()
        return managed


def main() -> None:
    import argparse
    import signal

    from .effects import ToolExecutor, ToolRegistry
    from .policy import PolicyConfig
    from .privacy.detectors import ExplicitAssetAndRegexDetector
    from .privacy.gateway import PrivacyGateway
    from .providers import UnifiedProviderClient, load_codex_oauth_route

    parser = argparse.ArgumentParser(description="Standalone Zero-Hermes Mimi Harness Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18790)
    parser.add_argument("--db", default=None, help="Optional SQLite persistence path")
    parser.add_argument("--lineage-sock", default=None, help="Optional AF_UNIX lineage.sock path")
    parser.add_argument("--token", default=None, help="Bearer token (generated if omitted)")
    parser.add_argument("--model", default="gpt-6.2-sol")
    parser.add_argument("--live-codex", action="store_true", help="Load local Codex OAuth credentials in-memory")
    args = parser.parse_args()

    route = (
        load_codex_oauth_route(model_id=args.model)
        if args.live_codex
        else None
    ) or ProviderRoute(
        provider_id="openai-codex",
        protocol="codex_responses",
        base_url="https://chatgpt.com/backend-api/codex/responses",
        model_id=args.model,
    )
    privacy = PrivacyGateway(detectors=[ExplicitAssetAndRegexDetector()])
    loop = UnifiedAgentLoop(
        provider_client=UnifiedProviderClient(),
        tool_executor=ToolExecutor(ToolRegistry(), privacy_gateway=privacy),
        privacy_gateway=privacy,
        policy=PolicyConfig(),
    )
    srv = MimiHarnessServer(
        loop=loop,
        default_route=route,
        bearer_token=args.token,
        host=args.host,
        port=args.port,
        lineage_socket_path=args.lineage_sock,
        db_path=args.db,
    ).start()
    print(json.dumps({"status": "listening", "base_url": srv.base_url, "db": args.db}, ensure_ascii=False), flush=True)
    stop_ev = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop_ev.set())
    signal.signal(signal.SIGINT, lambda *_: stop_ev.set())
    try:
        while not stop_ev.is_set():
            stop_ev.wait(0.5)
    finally:
        srv.close()


if __name__ == "__main__":
    main()
