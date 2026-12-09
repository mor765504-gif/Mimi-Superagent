"""The Share Intake daemon: one process, three narrow surfaces.

  HTTP on 127.0.0.1 (Caddy forwards only /share-intake/download/*)
      GET /share-intake/download/<snapshot_id>?exp=<unix>&sig=<hex>
      200 text/markdown attachment | 403 bad signature | 410 expired | 404 no such snapshot
      Anything else -- another path, another method, a directory -- is 404/405.
  Unix socket (SHARE_INTAKE_SOCKET, 0660, group shared with Hermes)
      the Core line protocol framing with ops ping / create (url, channel) / apply / dismiss
  An hourly GC of snapshots older than 24 h, and a health heartbeat every minute.
"""
from __future__ import annotations

import json
import os
import re
import socketserver
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

from assisthub_core import core_protocol

from . import signer
from .cache import ID_RE, SnapshotMissing
from .delivery_recovery import manual_provenance, require_current, snapshot_material

DOWNLOAD_PATH = re.compile(r"^%s(si_[0-9a-f]{16})$" % re.escape(signer.PATH_PREFIX))
OPS = ("ping", "create", "link_create", "apply", "dismiss")
CHANNELS = ("secretary", "link")
GC_INTERVAL_S = 3600
HEALTH_INTERVAL_S = 60  # well inside Core's 180 s staleness window
DOWNLOAD_WRITE_TIMEOUT_S = 30


def download_response(store, secret, path_and_query, now):
    """-> (status, headers, body). Pure: the HTTP handler only writes what this returns."""
    parts = urlsplit(path_and_query)
    match = DOWNLOAD_PATH.match(parts.path)
    if not match:
        return 404, {}, b"not found\n"
    snapshot_id = match.group(1)
    query = parse_qs(parts.query)
    verdict = signer.verify(secret, snapshot_id, (query.get("exp") or [None])[0], (query.get("sig") or [None])[0], now)
    if verdict == "forbidden":
        return 403, {}, b"forbidden\n"
    if verdict == "expired":
        return 410, {}, "这个下载链接已过期。\n".encode("utf-8")
    try:
        data, meta = store.payload(snapshot_id)
    except SnapshotMissing:
        return 404, {}, b"not found\n"
    name = meta.get("display_filename") or "conversation.md"
    binary = meta.get("payload_filename") == "original"
    document = meta.get('representation')=='derived_document' and meta.get('content_type')=='text/plain'
    explicit = meta.get('content_type') if meta.get('content_type') in ('text/markdown','application/json','text/html','application/zip') else None
    return 200, {
        "Content-Type": meta.get("content_type") if binary else 'text/plain' if document else explicit or "text/markdown; charset=utf-8",
        "Content-Disposition": "attachment; filename=\"%s\"; filename*=UTF-8''%s" % ("download" if binary else 'document.txt' if document else "conversation.md", quote(name)),
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
        "Content-Length": str(len(data))}, data


def download_response_guarded(store, secret, path_and_query, now, *, binding, authority):
    """Signed locator AND fresh host authority -> (status, headers, body).

    Neither a signature nor restored metadata is a permission. Missing host
    context fails closed; the query never supplies principal or authority.
    """
    parts = urlsplit(path_and_query)
    match = DOWNLOAD_PATH.match(parts.path)
    if not match:
        return 404, {}, b"not found\n"
    snapshot_id = match.group(1)
    query = parse_qs(parts.query, keep_blank_values=True)
    if any(len(query.get(key, [])) != 1 for key in ('exp', 'sig')):
        return 403, {}, b"forbidden\n"
    verdict = signer.verify(secret, snapshot_id, (query.get("exp") or [None])[0], (query.get("sig") or [None])[0], now)
    if verdict == "forbidden":
        return 403, {}, b"forbidden\n"
    if verdict == "expired":
        return 410, {}, "这个下载链接已过期。\n".encode("utf-8")
    try:
        meta = store.read_json(snapshot_id, 'meta.json')
        if meta.get('snapshot_id') != snapshot_id:
            return 404, {}, b"not found\n"
        if now >= datetime.fromisoformat(meta['expires_at']):
            return 410, {}, b"snapshot expired\n"
        require_current(authority, binding, operation='download', snapshot_id=snapshot_id,
                        content_sha256=meta['content_sha256'], material_ref=snapshot_material(meta))
        data, meta = store.payload(snapshot_id)
        require_current(authority, binding, operation='download', snapshot_id=meta['snapshot_id'],
                        content_sha256=meta['content_sha256'], material_ref=snapshot_material(meta))
    except PermissionError:
        return 403, {}, b"forbidden\n"
    except Exception:
        return 404, {}, b"not found\n"
    name = meta.get("display_filename") or "conversation.md"
    provenance = manual_provenance(meta, binding.material_ref)
    if provenance:
        name = 'manual-selected-' + name
    binary = meta.get("payload_filename") == "original"
    document = meta.get('representation')=='derived_document' and meta.get('content_type')=='text/plain'
    explicit = meta.get('content_type') if meta.get('content_type') in ('text/markdown','application/json','text/html','application/zip') else None
    headers = {
        "Content-Type": meta.get("content_type") if binary else 'text/plain' if document else explicit or "text/markdown; charset=utf-8",
        "Content-Disposition": "attachment; filename=\"%s\"; filename*=UTF-8''%s" % ("download" if binary else 'document.txt' if document else "conversation.md", quote(name)),
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
        "Content-Length": str(len(data))}
    if provenance:
        headers.update({'X-Content-Provenance': 'manual_selected', 'X-Content-Official': 'false'})
    return 200, headers, data


def make_http_handler(store, secret, now=lambda: datetime.now(timezone.utc), *, download_context=None):
    # Trusted host callback(handler) -> (binding, authority), authenticated per
    # request. Never derive authority from a signed URL or a restored snapshot.
    # Hold through write: slow clients retain response bytes until completion.
    # One bounded 100MiB payload stays within the existing 256MiB service cap.
    downloads = threading.BoundedSemaphore(1)
    class Handler(BaseHTTPRequestHandler):
        server_version = "share-intake"
        sys_version = ""

        def do_GET(self):
            if not downloads.acquire(blocking=False):
                self.send_response(503)
                self.send_header('Retry-After', '1')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            try:
                # socket.sendall bounds the whole response-body write, including
                # a peer that keeps the connection open without reading.
                self.connection.settimeout(DOWNLOAD_WRITE_TIMEOUT_S)
                self._download()
            except (TimeoutError, ConnectionError):
                self.close_connection = True
            finally:
                downloads.release()

        def _download(self):
            if download_context is None:
                # Transitional baseline path, removed after B08 migrates callers.
                status, headers, body = download_response(store, secret, self.path, now())
            else:
                binding = authority = None
                at = now()
                # Expose only a signature-verified locator to the trusted host
                # callback. The guarded response still checks it independently.
                self.snapshot_id = None
                self.snapshot_exp = None
                try:
                    parts = urlsplit(self.path)
                    match = DOWNLOAD_PATH.match(parts.path)
                    query = parse_qs(parts.query, keep_blank_values=True)
                    if (match and all(len(query.get(key, [])) == 1 for key in ('exp', 'sig'))
                            and signer.verify(secret, match.group(1), query['exp'][0],
                                              query['sig'][0], at) == 'ok'):
                        self.snapshot_id = match.group(1)
                        self.snapshot_exp = int(query['exp'][0])
                        binding, authority = download_context(self)
                except Exception:
                    pass  # configured context failures never fall back to legacy
                finally:
                    del self.snapshot_id
                    del self.snapshot_exp
                status, headers, body = download_response_guarded(store, secret, self.path, now(),
                                                                 binding=binding, authority=authority)
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            if "Content-Length" not in headers:
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _refuse(self):
            self.send_response(405)
            self.send_header("Allow", "GET")
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _refuse

        def log_message(self, fmt, *args):  # no query strings (signatures) in the journal
            pass
    return Handler


def handle_op(service, op, args):
    if op == "ping":
        return {"ok": True}
    if op in ("create", "link_create"):
        channel = args.get("channel") or "secretary"
        if channel not in CHANNELS:
            raise ValueError("unknown channel")
        if op == 'link_create':
            return service.create(str(args.get('text') or ''),channel,requested_outputs=args.get('requested_outputs'))
        return service.create(str(args.get('url') or ''),channel)
    if op == "apply":
        return service.apply(str(args.get("snapshot_id") or ""), str(args.get("proposal_set_hash") or ""),
                             args.get("proposal_ids"))
    if op == "dismiss":
        return service.dismiss(str(args.get("snapshot_id") or ""), str(args.get("proposal_set_hash") or ""))
    raise AssertionError(op)


def make_socket_handler(service):
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            line = self.rfile.readline(core_protocol.MAX_LINE_BYTES + 1)
            if not line:
                return
            try:
                req = json.loads(line)
                req_id, op, args = req["id"], req["op"], req.get("args") or {}
                assert isinstance(args, dict)
            except (ValueError, KeyError, TypeError, AssertionError):
                resp = core_protocol.make_response(None, error_code="BAD_REQUEST", message="malformed request")
            else:
                if op not in OPS:
                    resp = core_protocol.make_response(req_id, error_code="UNKNOWN_OP", message=str(op))
                else:
                    try:
                        resp = core_protocol.make_response(req_id, result=handle_op(service, op, args))
                    except Exception as exc:  # noqa: BLE001 - one failed request must not kill the daemon
                        resp = core_protocol.make_response(req_id, error_code="INTERNAL", message=type(exc).__name__)
            self.wfile.write(core_protocol.encode(resp))
    return Handler


class _UnixServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


def upkeep_loop(service, stop, monotonic=time.monotonic):
    """GC on start and hourly after; in between, a heartbeat keeps the health row fresh."""
    last_gc = None
    while not stop.is_set():
        if last_gc is None or monotonic() - last_gc >= GC_INTERVAL_S:
            service.gc()
            last_gc = monotonic()
        else:
            service.heartbeat()
        stop.wait(HEALTH_INTERVAL_S)


def serve(service, socket_path, http_port, stop=None, *, download_context=None):
    stop = stop or threading.Event()
    if os.path.exists(socket_path):
        os.unlink(socket_path)
    unix = _UnixServer(socket_path, make_socket_handler(service))
    os.chmod(socket_path, 0o660)
    http = ThreadingHTTPServer(("127.0.0.1", http_port), make_http_handler(
        service.store, service.secret, download_context=download_context))
    http.daemon_threads = True
    threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in (unix, http)]
    for t in threads:
        t.start()
    try:
        upkeep_loop(service, stop)
    finally:
        unix.shutdown()
        http.shutdown()
        unix.server_close()
        http.server_close()


__all__ = ["download_response", "handle_op", "serve", "upkeep_loop", "ID_RE"]
