"""Newline JSON-RPC serving for host-assembled P3/P4 handlers.

The ingress callback is privileged host code. It must resolve an authenticated
request context independently of model JSON (the callback receives no message).
Without it the server remains read-only: mutating tools fail closed.
"""
import asyncio
import json
import sys


async def serve(handler, *, input_stream=None, output_stream=None, trusted_ingress=None):
    source = sys.stdin if input_stream is None else input_stream
    target = sys.stdout if output_stream is None else output_stream
    for line in source:
        try:
            message = json.loads(line)
            if not isinstance(message, dict):
                raise ValueError('object_required')
        except (ValueError, TypeError):
            reply = {'jsonrpc': '2.0', 'id': None,
                     'error': {'code': -32700, 'message': 'Invalid JSON-RPC object'}}
        else:
            key = trusted_ingress() if trusted_ingress is not None else None
            reply = await handler.handle(message, request_key=key)
        if reply is not None:
            target.write(json.dumps(reply, ensure_ascii=False) + '\n')
            target.flush()


def run(handler, **kwargs):
    asyncio.run(serve(handler, **kwargs))
