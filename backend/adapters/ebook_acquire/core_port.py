"""Bounded binary bridge to Core resources on the worker socket."""
import base64
from assisthub_core.core_protocol import CoreClient

MAX_INLINE_BYTES = 5 * 1024 * 1024
MAX_ARTIFACT_BYTES = 100 * 1024 * 1024


class CoreResourcePort:
    max_adoption_bytes = MAX_INLINE_BYTES

    def __init__(self, socket_path, *, scope='frugal'):
        self.client = CoreClient(socket_path)
        self.scope = scope

    def call(self, operation, args):
        args = dict(args)
        if operation == 'adopt_artifact':
            content = args.pop('content')
            if not isinstance(content, bytes) or not 0 < len(content) <= self.max_adoption_bytes:
                raise ValueError('inline_resource_limit')
            args['content_b64'] = base64.b64encode(content).decode('ascii')
        return self.client.resources(operation, args, scope=self.scope)

    def artifact_content(self, artifact_id):
        content = bytearray()
        total = None
        while True:
            offset = len(content)
            part = self.call('artifact_content', {'artifact_id': artifact_id,
                             'offset': offset, 'length': MAX_INLINE_BYTES})
            size = part['total_bytes']
            if (type(size) is not int or not 0 < size <= MAX_ARTIFACT_BYTES
                    or part['offset'] != offset or (total is not None and total != size)):
                raise ValueError('invalid_artifact_chunk')
            total = size
            chunk = base64.b64decode(part['content_b64'], validate=True)
            if not chunk or len(chunk) > MAX_INLINE_BYTES or offset + len(chunk) > total:
                raise ValueError('invalid_artifact_chunk')
            content.extend(chunk)
            if part['eof'] is not (len(content) == total):
                raise ValueError('invalid_artifact_chunk')
            if part['eof']:
                return bytes(content)
