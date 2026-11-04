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
import array
import os
import time
import socket
import uuid

from assisthub_core import contracts

PROTOCOL_VERSION = "1"
MAX_LINE_BYTES = 8 * 1024 * 1024
OPS = ("invocation_authority", "tool_discovery", "p34", "ping", "ingest", "record_usage", "report_health", "tool", "travel", "subscriptions", "research", "resources", "learning", "skills_release", "promotions", "learning_host", "subscription_provider_balance", "materials", "memory", "state_interpretation", "student_admin", "material_authority")
UI26_HOST_OPS = ('ui26_schedule_worker', 'ui26_schedule_reminders', 'ui26_connections', 'ui26_preferences', 'ui26_routines', 'ui26_notifications', 'ui26_notification_lookup', 'ui26_notification_store_identity', 'ui26_notification_delivery', 'ui26_chat_feedback', 'gu_renderer', 'ui26_groups', 'ui26_goals', 'ui26_feed_state', 'ui26_approval', 'ui26_org_actual', 'ui26_attachments', 'ui26_asr', 'gu_actions')
ENTERPRISE_HOST_OPS = ('enterprise_finance', 'enterprise_meetings', 'enterprise_access', 'enterprise_cases')
OPS += UI26_HOST_OPS + ENTERPRISE_HOST_OPS + ('enterprise_watch','asr_archive_commit')
ERROR_CODES = ("BAD_REQUEST", "UNKNOWN_OP", "INTERNAL", "SERVICE_REJECTED", "SERVICE_UNAVAILABLE")


class CoreUnavailable(Exception):
    """Core could not be reached or did not answer; caller must keep its data."""


class EnterpriseWatchClient:
    """One owner-only snapshot followed by one terminal invalidation."""
    def __init__(self, socket_path, selector, timeout=310):
        if type(selector) is not str or not selector or selector != selector.strip():
            raise ValueError('enterprise_selector_required')
        self._id = uuid.uuid4().hex
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._socket.settimeout(timeout)
        self._buffer = b''
        self._epoch = None
        self._sequence = 0
        self._closed = False
        self._frame_timeout = timeout
        try:
            self._socket.connect(str(socket_path))
            self._socket.sendall(encode({'v':PROTOCOL_VERSION, 'id':self._id, 'op':'enterprise_watch',
                'args':{'selector':selector, 'operation':'subscribe', 'args':{}}}))
            self._socket.settimeout(min(timeout,.2))
        except BaseException:
            self.close()
            raise

    def close(self):
        if not self._closed:
            self._closed = True
            try: self._socket.shutdown(socket.SHUT_RDWR)
            except OSError: pass
            self._socket.close()

    def next_frame(self):
        if self._closed:
            raise CoreUnavailable('enterprise_watch_closed')
        try:
            deadline=time.monotonic()+self._frame_timeout
            while b'\n' not in self._buffer:
                if self._closed:raise CoreUnavailable('enterprise_watch_closed')
                remaining=deadline-time.monotonic()
                if remaining<=0:raise CoreUnavailable('enterprise_watch_timeout')
                self._socket.settimeout(min(.2,remaining))
                try:data = self._socket.recv(65536)
                except socket.timeout:
                    if time.monotonic()>=deadline:raise CoreUnavailable('enterprise_watch_timeout')
                    continue
                if time.monotonic()>=deadline:raise CoreUnavailable('enterprise_watch_timeout')
                if not data:
                    raise CoreUnavailable('enterprise_watch_eof')
                self._buffer += data
                if len(self._buffer) > MAX_LINE_BYTES:
                    raise CoreUnavailable('enterprise_watch_oversized')
            if time.monotonic()>=deadline:raise CoreUnavailable('enterprise_watch_timeout')
            raw, self._buffer = self._buffer.split(b'\n', 1)
            def unique(pairs):
                value = {}
                for key, item in pairs:
                    if key in value: raise ValueError('duplicate_json_key')
                    value[key] = item
                return value
            def invalid_constant(_):
                raise ValueError('invalid_json_constant')
            response = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid_constant)
            if (type(response) is not dict or set(response) != {'v','id','ok','result','error'} or
                    response['v'] != PROTOCOL_VERSION or response['id'] != self._id or
                    response['ok'] is not True or response['error'] is not None):
                raise CoreUnavailable('enterprise_watch_response_invalid')
            frame = response['result']
            if (type(frame) is not dict or frame.get('version') != 'enterprise-watch/1' or
                    type(frame.get('stream_epoch')) is not str or not frame['stream_epoch'] or
                    frame['stream_epoch'] != frame['stream_epoch'].strip() or len(frame['stream_epoch']) > 256 or
                    type(frame.get('sequence')) is not int or frame['sequence'] != self._sequence):
                raise CoreUnavailable('enterprise_watch_frame_invalid')
            if self._sequence == 0:
                if set(frame) != {'version','type','stream_epoch','sequence','context'} or frame['type'] != 'snapshot':
                    raise CoreUnavailable('enterprise_watch_snapshot_invalid')
                context = frame['context']
                if (type(context) is not dict or set(context) - {'permissions'} != {'version','session_id','customer_id','principal_id','generation','capabilities','operations'} or
                        context['version'] != 'enterprise-context/1' or
                        any(type(context[k]) is not str or not context[k].strip() or context[k] != context[k].strip() for k in ('session_id','customer_id','principal_id')) or
                        type(context['generation']) is not int or not 1 <= context['generation'] <= 9007199254740991 or
                        type(context['capabilities']) is not dict or
                        set(context['capabilities']) != {'finance','meetings','browser'} or
                        type(context['operations']) is not dict or
                        not {'list_materials','get_revision','revise','revise_cell',
                            'answer','export','load_transcript','save_transcript','get_minutes',
                            'confirm_action','receipt','receipt_by_key'} <= set(context['operations']) or
                        set(context['operations']) - {'list_materials','get_revision','revise','revise_cell',
                            'answer','export','load_transcript','save_transcript','get_minutes',
                            'confirm_action','receipt','receipt_by_key','original_open','original_read','original_release','revision_status','revision_resume'} or
                        any(type(value) is not str or value not in ('available','unconfigured','failed','paused','retired')
                            for value in (*context['capabilities'].values(), *context['operations'].values()))):
                    raise CoreUnavailable('enterprise_watch_context_invalid')
                if 'permissions' in context:
                    permissions = context['permissions']
                    allowed_operations = {
                        'finance': {'download','list_materials','get_revision','revise','answer','export',
                            'original_open','original_read','original_release','revision_status','revision_resume',
                            'import_prepare','import_action_scope','import_approve_read','import_approve_processing','import_status','import_commit'},
                        'meetings': {'load_transcript','save_transcript','get_minutes','confirm_action','receipt','receipt_by_key','asr_archive_commit'},
                    }
                    if (type(permissions) is not dict or set(permissions)-set(allowed_operations) or
                            any(type(values) is not dict or set(values)-allowed_operations[domain] or
                                any(type(k) is not str or not k or type(v) is not bool for k,v in values.items())
                                for domain,values in permissions.items())):
                        raise CoreUnavailable('enterprise_watch_permissions_invalid')
                self._epoch = frame['stream_epoch']
                self._sequence = 1
            else:
                if (set(frame) != {'version','type','stream_epoch','sequence','reason'} or
                        frame['type'] != 'invalidate' or frame['stream_epoch'] != self._epoch or
                        frame['reason'] not in ('binding_changed','authority_changed','revoked','expired','source_eof','stopped','server_closing','overflow')):
                    raise CoreUnavailable('enterprise_watch_invalidation_invalid')
                self.close()
            return frame
        except (OSError, ValueError, KeyError, TypeError, CoreUnavailable) as exc:
            self.close()
            if isinstance(exc, CoreUnavailable): raise
            raise CoreUnavailable('enterprise_watch_unavailable') from exc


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
    def __init__(self, socket_path, timeout=10.0, *, binding_ref=None):
        self.binding_ref = binding_ref if binding_ref is not None else os.environ.get("ASSISTHUB_MCP_BINDING_REF")
        self.socket_path = str(socket_path)
        self.timeout = timeout

    def call(self, op, args=None):
        if op == 'tool' and isinstance(args, dict) and 'binding_ref' not in args:
            args = dict(args, binding_ref=self.binding_ref)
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

    def notification_lookup(self, outbox_id):
        result=self.call('ui26_notification_lookup',{'outbox_id':outbox_id})
        if not isinstance(result,dict) or set(result)!={'protected'} or type(result['protected']) is not bool:
            raise CoreUnavailable('invalid_notification_lookup_response')
        return result['protected']

    def notification_store_identity(self):
        result = self.call('ui26_notification_store_identity', {})
        if (not isinstance(result, dict) or set(result) != {'path','db_dev','db_ino','fence_dev','fence_ino'} or
                not isinstance(result['path'], str) or not os.path.isabs(result['path']) or
                any(type(result[k]) is not int or result[k] < 0 for k in ('db_dev','db_ino','fence_dev','fence_ino'))):
            raise CoreUnavailable('invalid_notification_store_identity')
        return result

    def notification_delivery_ready(self):
        return self.call('ui26_notification_delivery',{'operation':'status','args':{}})=={'ready':True}

    def notification_acquire(self, mid, message):
        req_id=uuid.uuid4().hex
        payload=encode({'v':PROTOCOL_VERSION,'id':req_id,'op':'ui26_notification_delivery',
                        'args':{'operation':'acquire','args':{'outbox_id':mid,'message':message}}})
        sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);fd=None
        try:
            sock.settimeout(self.timeout);sock.connect(self.socket_path);sock.sendall(payload)
            data,ancillary,flags,_=sock.recvmsg(MAX_LINE_BYTES,socket.CMSG_SPACE(array.array('i').itemsize))
            for level,kind,value in ancillary:
                if level==socket.SOL_SOCKET and kind==socket.SCM_RIGHTS:
                    fds=array.array('i');fds.frombytes(value[:len(value)-len(value)%fds.itemsize])
                    if len(fds)!=1 or fd is not None:
                        for item in fds:os.close(item)
                        raise CoreUnavailable('invalid_notification_lease')
                    fd=fds[0];os.set_inheritable(fd,False)
            if flags & (socket.MSG_CTRUNC|socket.MSG_TRUNC):raise CoreUnavailable('notification_lease_truncated')
            while not data.endswith(b'\n') and len(data)<=MAX_LINE_BYTES:
                chunk=sock.recv(65536)
                if not chunk:raise CoreUnavailable('notification_lease_closed')
                data+=chunk
            response=json.loads(data)
            if response.get('id')!=req_id:raise CoreUnavailable('notification_lease_id_mismatch')
            if not response.get('ok'):raise CoreError(response['error']['code'],response['error']['message'])
            if fd is None or not isinstance(response.get('result'),dict):raise CoreUnavailable('notification_lease_missing_fd')
            return sock,fd,response['result']
        except BaseException:
            if fd is not None:os.close(fd)
            sock.close();raise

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
        return contracts.validate_tool_response(self.call("tool", {"name": name, "args": args or {}, "binding_ref": self.binding_ref}))

    def tool_discovery(self):
        return self.call("tool_discovery", {"binding_ref": self.binding_ref})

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
