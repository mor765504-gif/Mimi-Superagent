"""Pinned Hermes handler patch and host-only raw-pair composition.

Apply only to a marked disposable test copy or explicitly reviewed installation.
Never extracts identities from generated mcp__ names, kwargs, or tool arguments.
"""
import hashlib
import json
import secrets
import hmac
from pathlib import Path
from assisthub_core.tools.authority import AuthorityDenied, CAPABILITIES

_PIN = 'd1b4463309a2de351aaf6c7cd8f7a2a1e83f5e26dbe058371c9eeb9d0c567903'
import asyncio
import contextvars
from contextlib import contextmanager
import threading

_gates = {}
_lock = threading.RLock()
_current = contextvars.ContextVar('native_host_context', default=None)
_disabled_servers = set()
_disabled_tools = set()


def set_disabled_capabilities(*, servers=(), tools=()):
    """Configure disabled MCP servers/tools that MUST reject before transport."""
    with _lock:
        _disabled_servers.clear()
        _disabled_servers.update(s for s in servers if isinstance(s, str) and s)
        _disabled_tools.clear()
        _disabled_tools.update(tuple(t) for t in tools if isinstance(t, (tuple, list)) and len(t) == 2)


def is_capability_disabled(server, tool):
    with _lock:
        return server in _disabled_servers or (server, tool) in _disabled_tools


def install(authority, current_reference, raw_pairs):
    pairs=dict(raw_pairs)
    if not callable(current_reference) or any(type(k) is not tuple or len(k)!=2 or
            type(v) is not tuple or len(v)!=2 for k,v in pairs.items()):
        raise ValueError('invalid_native_authority_mapping')
    handle=secrets.token_urlsafe(24)
    with _lock: _gates[handle]=(authority,current_reference,pairs)
    # Explicit trusted install activates only this execution Context, not other
    # threads/tasks/hosts. Native attach callers use activate at held-turn entry.
    _current.set(handle)
    return handle


@contextmanager
def activate(handle):
    with _lock:
        if handle not in _gates: raise AuthorityDenied('native_host_context_retired')
    token=_current.set(handle)
    try: yield
    finally: _current.reset(token)


def uninstall(handle):
    with _lock: _gates.pop(handle,None)


def _resolve_gate():
    with _lock: result=_gates.get(_current.get())
    if result is None: raise AuthorityDenied('native_host_authority_unbound')
    return result


def require(server, tool, expected=None):
    if is_capability_disabled(server, tool):
        raise AuthorityDenied('capability_disabled')
    authority, reference, pairs= _resolve_gate()
    capability=pairs.get((server,tool))
    if capability is None: raise AuthorityDenied('native_tool_unmapped')
    if is_capability_disabled(capability[0], capability[1]):
        raise AuthorityDenied('capability_disabled')
    ref=reference()
    if expected is not None and ref!=expected: raise AuthorityDenied('native_host_binding_changed')
    authority.require(ref,capability)
    if CAPABILITIES.get(capability[1])==capability: authority.require_tool(ref,capability[1])
    return ref


async def require_async(server, tool, expected=None):
    # to_thread copies caller ContextVars; only IPC/local gate work runs there.
    result=await asyncio.to_thread(require,server,tool,expected)
    if _resolve_gate()[1]()!=result: raise AuthorityDenied('native_host_binding_changed')
    return result


class BoundSession:
    """SDK transport seam for existing stdio/HTTP/SSE sessions without extensions.

    Trusted connection owner supplies its ACTUAL current owner reference port,
    bound to this acquired session/generation; never requested launch config.
    All public SDK operations retain the original session/transport.
    """
    def __init__(self, session, authority, actual_connection):
        self.session,self.authority,self.actual_connection=session,authority,actual_connection
        self.acquired=actual_connection()
        if (type(self.acquired) is not tuple or len(self.acquired)!=3 or
                self.acquired[0] is not session or not self.acquired[2]):
            raise AuthorityDenied('actual_sdk_connection_owner_required')
    def __getattr__(self,name): return getattr(self.session,name)
    def validate_current(self):
        snapshot=self.actual_connection()
        if snapshot!=self.acquired or snapshot[0] is not self.session:
            raise AuthorityDenied('connection_owner_changed')
        return snapshot
    async def binding_proof(self,nonce):
        snapshot=self.validate_current()
        reference=snapshot[1]
        proof=await asyncio.to_thread(self.authority.proof,reference,nonce)
        if self.actual_connection()!=snapshot: raise AuthorityDenied('connection_owner_changed')
        return proof


async def attest(connection, reference):
    authority, current, _ = _resolve_gate()
    session=connection.session; nonce=secrets.token_hex(24)
    if isinstance(session,BoundSession):
        proof=await session.binding_proof(nonce)
    else:
        result=await session.call_tool('__host_binding_proof',{'nonce':nonce})
        blocks=result.content if hasattr(result,'content') else result['content']
        block=blocks[0]; text=block.text if hasattr(block,'text') else block['text']
        proof=json.loads(text)['proof']
    expected=await asyncio.to_thread(authority.proof,reference,nonce)
    if current()!=reference or not hmac.compare_digest(proof,expected) or connection.session is not session:
        raise AuthorityDenied('actual_mcp_connection_binding_mismatch')
    return session


def check_connection(connection, session):
    if connection.session is not session: raise AuthorityDenied('mcp_connection_generation_changed')
    if isinstance(session,BoundSession): session.validate_current()


def patch_disposable(root):
    root = Path(root)
    if not (root / '.mcp-authority-disposable').is_file():
        raise ValueError('marked_disposable_copy_required')
    path = root / 'tools/mcp_tool_handlers.py'
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != _PIN:
        raise ValueError('pinned_hermes_handler_mismatch')
    source = data.decode()
    start = source.index('def _make_tool_handler(')
    end = source.index('\ndef _make_utility_handler(', start)
    block = source[start:end]
    def replace(old, new):
        nonlocal block
        if block.count(old) != 1:
            raise ValueError('handler_patch_anchor_mismatch')
        block = block.replace(old, new)
    replace('        # Security boundary:',
            '        from deploy.mimi_cli.native_mcp_authority import require as _require_authority, require_async as _require_async, attest as _attest_authority, check_connection as _check_connection\n'
            '        _authority_ref = _require_authority(server_name, tool_name)\n'
            '        # Security boundary:')
    replace('                    result = await _call_tool_racing_stdio_death(',
            '                    await _require_async(server_name, tool_name, _authority_ref)\n'
            '                    _authority_session = await _attest_authority(server, _authority_ref)\n'
            '                    await _require_async(server_name, tool_name, _authority_ref)\n'
            '                    _check_connection(server, _authority_session)\n'
            '                    result = await _call_tool_racing_stdio_death(')
    replace('            return _render_call_tool_result(result, server_name)',
            '            _check_connection(server, _authority_session)\n'
            '            await _require_async(server_name, tool_name, _authority_ref)\n'
            '            _check_connection(server, _authority_session)\n'
            '            return _render_call_tool_result(result, server_name)')
    # Retry dispatch invokes the same _call closure, repeating the gate.
    source=source[:start]+block+source[end:]
    # Utility factories are a distinct model-callable protocol boundary.
    start=source.index('def _make_utility_handler(')
    end=source.index('\ndef _pick(',start)
    utility=source[start:end]
    utility=utility.replace('            from tools import mcp_tool_discovery',
        '            from deploy.mimi_cli.native_mcp_authority import require, require_async, attest, check_connection\n'
        '            reference = require(server_name, op)\n'
        '            from tools import mcp_tool_discovery',1)
    utility=utility.replace('                    result = await rpc(',
        '                    await require_async(server_name, op, reference)\n'
        '                    held_session = await attest(server, reference)\n'
        '                    await require_async(server_name, op, reference)\n'
        '                    check_connection(server, held_session)\n'
        '                    result = await rpc(',1)
    utility=utility.replace('                return json.dumps(render(result, server_name), ensure_ascii=False)',
        '                check_connection(server, held_session)\n'
        '                await require_async(server_name, op, reference)\n'
        '                check_connection(server, held_session)\n'
        '                return json.dumps(render(result, server_name), ensure_ascii=False)',1)
    source=source[:start]+utility+source[end:]
    path.write_text(source)
    return path

REVIEWED_PATCH_SHA = '226d6b8d928b3fc45bc1d4df34a10f3b64761a18fdc773c40893c16ac7766367'
