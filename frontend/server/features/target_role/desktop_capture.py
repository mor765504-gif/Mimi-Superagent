"""Project native desktop tool captures using only the live runtime's receipts.

Message text, tool arguments, URLs and paths never confer file-read authority.
No second artifact store is created here; missing/evicted receipts fail closed.
"""
import base64
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from server.shared.transport import ApiError


MAX_IMAGE_BYTES = 2 * 1024 * 1024
MAX_HISTORY_BYTES = 6 * 1024 * 1024
_ARTIFACT = re.compile(r'guishot:[0-9a-f]{16}\Z')
_TOOLS = {'desktop_gui'}


def _object(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            return None
    return value if isinstance(value, dict) else None


def _capture(content):
    """Accept Hermes JSON text, multimodal envelopes and structured text blocks."""
    # Hermes stores the native multimodal result as a JSON summary plus this
    # literal media marker when it flattens tool messages for history.
    if isinstance(content, str) and content.endswith('\n[screenshot]'):
        content = content.removesuffix('\n[screenshot]')
    obj = _object(content)
    if obj is not None:
        if _ARTIFACT.fullmatch(str(obj.get('artifact_id', ''))):
            return obj
        if obj.get('_multimodal') is True:
            meta = obj.get('meta')
            if isinstance(meta, dict) and _ARTIFACT.fullmatch(str(meta.get('artifact_id', ''))):
                return meta
            summary = _object(obj.get('text_summary'))
            if summary and _ARTIFACT.fullmatch(str(summary.get('artifact_id', ''))):
                return summary
            content = obj.get('content')
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get('type') == 'text':
                item = _object(block.get('text'))
                if item and _ARTIFACT.fullmatch(str(item.get('artifact_id', ''))):
                    return item
    return None


def _has_image(content):
    obj = _object(content)
    if obj is not None:
        return obj.get('_multimodal') is True or bool(obj.get('screenshot_path') or obj.get('png_b64'))
    return isinstance(content, list) and any(isinstance(b, dict) and
        b.get('type') in ('image', 'image_url') for b in content)


def _read_capture(desktop, auth, sid, reference):
    """Caller holds selection lock, including both checks around the bounded read."""
    key, target, route, selected = desktop._current(auth, sid)
    if selected is None or target is None:
        return None
    runtime = desktop.runtime
    reader = getattr(runtime, 'get_screenshot_artifact', None)
    if not callable(reader):
        return None
    receipt = reader(reference['artifact_id'])
    if not isinstance(receipt, dict) or receipt.get('artifact_id') != reference['artifact_id']:
        return None
    env, policy = target
    binding = receipt.get('binding')
    if (not isinstance(binding, dict) or binding.get('session_id') != sid or
            binding.get('environment_id') != env.environment_id or binding.get('node_id') != env.node_id):
        return None
    grant = policy.get('window_grant')
    if grant and any(binding.get(k) != grant.get(k) for k in ('pid', 'window_id')):
        return None
    digest = receipt.get('sha256')
    if (not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest) or
            reference['artifact_id'] != 'guishot:' + digest[:16] or
            reference.get('screenshot_sha256', digest) != digest or
            receipt.get('mime_type') != 'image/png' or
            type(receipt.get('bytes_len')) is not int or
            not 0 < receipt['bytes_len'] <= MAX_IMAGE_BYTES):
        return None
    # Only a path retrieved from the runtime's private receipt table is used.
    path = receipt.get('path')
    if not isinstance(path, str) or not path:
        return None
    path = Path(path)
    base = Path(runtime.screenshot_dir) if runtime.screenshot_dir else Path(env.handoff_dir) / '.mimi-gui-captures'
    if path.parent.resolve() != base.resolve():
        return None
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size != receipt['bytes_len']:
            return None
        raw = stream.read(MAX_IMAGE_BYTES + 1)
    if (len(raw) != receipt['bytes_len'] or not raw.startswith(b'\x89PNG\r\n\x1a\n') or
            hashlib.sha256(raw).hexdigest() != digest):
        return None
    current_key, _, current_route, current = desktop._current(auth, sid)
    if (current_key != key or current != selected or current_route != route or
            desktop.runtime is not runtime):
        return None
    return raw


def project_desktop_captures(app, request, sid, history):
    """Original native session only; preserve message IDs, tool IDs and other content."""
    if not isinstance(history, dict) or not isinstance(history.get('data'), list):
        return history
    result = deepcopy(history)
    desktop = app.services.get('desktop_target') if app is not None else None
    calls = {}
    budget = MAX_HISTORY_BYTES
    for message in result['data']:
        if not isinstance(message, dict):
            continue
        if message.get('role') == 'assistant':
            calls = {}
            for call in message.get('tool_calls') or []:
                if isinstance(call, dict) and isinstance(call.get('function'), dict):
                    call_id = call.get('id')
                    if isinstance(call_id, str):
                        fn = call['function']
                        name = fn.get('name')
                        if name == 'tool_call':
                            args = _object(fn.get('arguments')) or {}
                            inner = args.get('calls')
                            if isinstance(inner, list) and len(inner) == 1 and isinstance(inner[0], dict):
                                name = inner[0].get('name')
                        calls[call_id] = name
            continue
        if message.get('role') != 'tool':
            calls = {}
            continue
        name = calls.pop(message.get('tool_call_id'), None)
        if name not in _TOOLS:
            continue
        reference = _capture(message.get('content'))
        if reference is None and not _has_image(message.get('content')):
            continue
        raw = None
        if (reference is not None and desktop is not None and history.get('session_id') == sid and budget > 0):
            try:
                with desktop.lock:
                    # Validate the requesting login too, not just selection's original login.
                    desktop.credential_check(request)()
                    raw = _read_capture(desktop, request.auth, sid, reference)
                    desktop.credential_check(request)()
                    if app.services.get('desktop_target') is not desktop:
                        raw = None
            except (OSError, ValueError, PermissionError, RuntimeError, ApiError):
                raw = None
        encoded_size = 4 * ((len(raw) + 2) // 3) if raw else 0
        if raw and encoded_size <= budget:
            budget -= encoded_size
            message['content'] = [
                {'type': 'text', 'text': 'Desktop screenshot'},
                {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,' + base64.b64encode(raw).decode('ascii')}},
            ]
        else:
            message['content'] = [{'type': 'text', 'text': 'Desktop screenshot unavailable under current authorization or retention limits.'}]
    return result
