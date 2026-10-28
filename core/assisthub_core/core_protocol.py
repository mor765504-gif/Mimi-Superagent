"""Frozen Core socket protocol v1 + minimal client (controller-owned).

Transport: AF_UNIX stream socket at ASSISTHUB_CORE_SOCKET, socket file mode
0660: the Core user plus its service group (Hermes MCP, drain), nobody else. One UTF-8 JSON object per line, both directions;
one response per request, in order; a connection may carry many requests.

Request : {"v": "1", "id": str, "op": str, "args": object}
Response: {"v": "1", "id": same id, "ok": bool, "result": any, "error": null | {"code", "message"}}

Ops:
  ping          args {}                -> {"schema_version", "sqlite_version", "contract_version"}
  ingest        args {"envelope": env} -> receipt (contracts.validate_receipt). A rejected
                                          envelope is ok=true with receipt.status "rejected":
                                          a business result, not a transport error.
  record_usage  args {"usage": usage}  -> {"inserted": bool} (false = attempt_id already recorded)
  report_health args {"observations": [contracts health observation, ...]}
                                       -> {"updated": int}; upsert by component_id, an observation
                                          older than the stored one is ignored (not an error)
  tool          args {"name": str, "args": object}
                                       -> contracts tool response from tools.registry.call_tool.
                                          name not in contracts.NAMED_TOOLS -> BAD_REQUEST;
                                          registered but unimplemented -> ok=true, status
                                          "unavailable", error "not_implemented".

Package worker ops research/resources/learning/promotions use
  {scope: host-configured name, operation: allowlisted name, args: object}.
learning_host, skills_release, state_interpretation, student_admin and
subscription_provider_balance, enterprise_finance, enterprise_meetings and enterprise_access require the
separate 0600 host socket;
no generic MCP tool forwards them. Binary resources use bounded base64 chunks.

Enterprise requests have {selector, operation, args}; selector is resolved by
trusted host configuration, not an identity asserted by the caller. Individual
operations may be unavailable until their producer and host ports are bound.

ok=false only for: SERVICE_REJECTED (domain refusal), SERVICE_UNAVAILABLE
(host scope/dependencies missing), BAD_REQUEST (unparseable/oversized/malformed request), UNKNOWN_OP,
INTERNAL (the op raised; nothing is claimed committed). Clients treat ok=false,
timeouts and connection errors as "not accepted" and keep their data.

stdlib only, Python >= 3.9.
"""
import json
import socket
import uuid

from assisthub_core import contracts

PROTOCOL_VERSION = "1"
MAX_LINE_BYTES = 8 * 1024 * 1024
OPS = ("p34", "ping", "ingest", "record_usage", "report_health", "tool", "travel", "subscriptions", "research", "resources", "learning", "skills_release", "promotions", "learning_host", "subscription_provider_balance", "materials", "memory", "state_interpretation", "student_admin", "material_authority")
UI26_HOST_OPS = ('ui26_connections', 'ui26_preferences', 'ui26_routines', 'ui26_notifications', 'ui26_chat_feedback', 'gu_renderer', 'ui26_groups', 'ui26_goals', 'ui26_feed_state', 'ui26_approval', 'ui26_org_actual', 'ui26_attachments', 'ui26_asr', 'gu_actions')
ENTERPRISE_HOST_OPS = ('enterprise_finance', 'enterprise_meetings', 'enterprise_access')
OPS += UI26_HOST_OPS + ENTERPRISE_HOST_OPS
ERROR_CODES = ("BAD_REQUEST", "UNKNOWN_OP", "INTERNAL", "SERVICE_REJECTED", "SERVICE_UNAVAILABLE")


class CoreUnavailable(Exception):
    """Core could not be reached or did not answer; caller must keep its data."""


class CoreError(Exception):
    def __init__(self, code, message):
        super().__init__("%s: %s" % (code, message))
        self.code = code


def encode(obj):
    line = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    if len(line) > MAX_LINE_BYTES:
        raise ValueError("message exceeds MAX_LINE_BYTES")
    return line


def make_response(req_id, result=None, error_code=None, message=""):
    if error_code is not None:
        assert error_code in ERROR_CODES
        return {"v": PROTOCOL_VERSION, "id": req_id, "ok": False, "result": None,
                "error": {"code": error_code, "message": message}}
    return {"v": PROTOCOL_VERSION, "id": req_id, "ok": True, "result": result, "error": None}


class CoreClient:
    def __init__(self, socket_path, timeout=10.0):
        self.socket_path = str(socket_path)
        self.timeout = timeout

    def call(self, op, args=None):
        req_id = uuid.uuid4().hex
        payload = encode({"v": PROTOCOL_VERSION, "id": req_id, "op": op, "args": {} if args is None else args})
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(self.timeout)
                s.connect(self.socket_path)
                s.sendall(payload)
                buf = b""
                while not buf.endswith(b"\n"):
                    chunk = s.recv(65536)
                    if not chunk:
                        raise CoreUnavailable("connection closed before response")
                    buf += chunk
                    if len(buf) > MAX_LINE_BYTES:
                        raise CoreUnavailable("oversized response")
        except (OSError, socket.timeout) as exc:
            raise CoreUnavailable(str(exc)) from exc
        resp = json.loads(buf)
        if resp.get("id") != req_id:
            raise CoreUnavailable("response id mismatch")
        if not resp["ok"]:
            raise CoreError(resp["error"]["code"], resp["error"]["message"])
        return resp["result"]

    def service(self, domain, operation, args=None, *, scope=None):
        """Trusted worker IPC. Scope selects an identity configured by Core."""
        request = {"operation": operation, "args": {} if args is None else args}
        if scope is not None:
            request["scope"] = scope
        return self.call(domain, request)

    def material_authority(self, operation, args=None):
        return self.service('material_authority', operation, args)

    def research(self, operation, args=None, *, scope="secretary"):
        return self.service("research", operation, args, scope=scope)

    def memory(self, operation, args=None, *, selector):
        """Host-only IPC. Opaque selector resolves server-owned identity and grants."""
        return self.call('memory', {'selector': selector, 'operation': operation,
                                    'args': {} if args is None else args})

    def enterprise_meetings(self, selector, operation, args=None):
        """Call a meeting operation through the privileged host socket."""
        return self.call('enterprise_meetings', {'selector': selector, 'operation': operation,
                         'args': {} if args is None else args})

    def enterprise_access(self, selector):
        """Read current enterprise context through the privileged host socket."""
        return self.call('enterprise_access', {'selector': selector,
                         'operation': 'read_context', 'args': {}})

    def resources(self, operation, args=None, *, scope="frugal"):
        return self.service("resources", operation, args, scope=scope)

    def learning(self, operation, args=None, *, scope="secretary-school"):
        return self.service("learning", operation, args, scope=scope)

    def learning_host(self, operation, args=None, *, scope="secretary-school"):
        """Only connect this client to the owner-only host socket."""
        return self.service("learning_host", operation, args, scope=scope)

    def skills_release(self, operation, args=None):
        return self.service("skills_release", operation, args)

    def promotions(self, operation, args=None, *, scope="frugal"):
        return self.service("promotions", operation, args, scope=scope)

    def subscriptions(self, operation, args=None):
        """Internal reminder worker operations on the trusted local Core socket."""
        return self.call("subscriptions", {"operation": operation, "args": args or {}})

    def travel(self, operation, args=None):
        return self.call("travel", {"operation": operation, "args": args or {}})

    def ping(self):
        return self.call("ping")

    def ingest(self, envelope):
        """Usable directly as a spool drain `submit` callable."""
        return contracts.validate_receipt(self.call("ingest", {"envelope": envelope}))

    def report_health(self, observations):
        obs = [contracts.validate_health_observation(o) for o in observations]
        return self.call("report_health", {"observations": obs})["updated"]

    def tool(self, name, args=None):
        return contracts.validate_tool_response(self.call("tool", {"name": name, "args": args or {}}))

    def record_usage(self, usage):
        return self.call("record_usage", {"usage": contracts.validate_usage(usage)})["inserted"]


class CoreSession(CoreClient):
    """Held host connection; its EOF invalidates source-owned material tasks."""
    def connect(self):
        self.connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.connection.settimeout(self.timeout)
        try:
            self.connection.connect(self.socket_path)
            self.incoming = self.connection.makefile('rb')
        except BaseException:
            self.connection.close(); raise
        return self

    def call(self, op, args=None):
        req_id = uuid.uuid4().hex
        try:
            self.connection.sendall(encode(dict(v=PROTOCOL_VERSION,id=req_id,op=op,args=args or {})))
            raw = self.incoming.readline(MAX_LINE_BYTES+1)
            if not raw.endswith(b'\n') or len(raw)>MAX_LINE_BYTES: raise CoreUnavailable('host_connection_lost')
            response = json.loads(raw)
            if response.get('id') != req_id: raise CoreUnavailable('host_response_mismatch')
            if not response['ok']: raise CoreError(response['error']['code'],response['error']['message'])
            return response['result']
        except (OSError,ValueError,KeyError) as exc:
            raise CoreUnavailable('host_connection_unavailable') from exc

    def close(self):
        if getattr(self,'connection',None) is not None:
            try: self.connection.shutdown(socket.SHUT_RDWR)
            except OSError: pass
            self.incoming.close(); self.connection.close(); self.connection=None

    def __enter__(self): return self.connect()
    def __exit__(self,*_): self.close()
