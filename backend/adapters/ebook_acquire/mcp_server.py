"""MCP worker-socket handler and public named tool dispatcher.

The host supplies trusted request keys; they are absent from model tool schemas.
Only the public projection crosses this boundary. Internal handles are tool state,
not instructions asking the user to supply owner IDs or filesystem paths.
"""
from adapters.resources.pdf_verify import require_pdf_dependency

TOOLS = {
    'find_ebooks': ('query',),
    'get_ebook_request': ('request_id','view'),
    'acquire_ebook': ('request_id','candidate_id','expected_candidate_version'),
    'deliver_ebook': ('artifact_id','target'),
}
PRIVATE_FIELDS = frozenset(('request_key','owner','profile','target_chat','sha256','source_record_id','filename','download_url','source_refs','query'))


def public_result(value):
    if isinstance(value,dict):
        return {k:public_result(v) for k,v in value.items() if k not in PRIVATE_FIELDS}
    if isinstance(value,list):
        return [public_result(v) for v in value]
    return value


def dispatch(service, name, arguments, *, trusted_request_key):
    if name not in TOOLS or not isinstance(arguments,dict) or set(arguments)-set(TOOLS[name]):
        raise ValueError('invalid_tool_arguments')
    args=dict(arguments)
    if name!='get_ebook_request':
        if not isinstance(trusted_request_key, str) or not trusted_request_key.strip():
            raise ValueError('trusted_ingress_required')
        args['request_key']=trusted_request_key
    return public_result(getattr(service,name)(**args))


STRING = {'type': 'string', 'minLength': 1}
TOOL_SPECS = [
    {'name': 'find_ebooks', 'description': 'Find edition candidates and source coverage. Include title or isbn. Users may specify an Internet Archive item ID in query.archive_item to select that item; metadata identity, rights and access checks still apply.',
     'inputSchema': {'type': 'object', 'properties': {'query': {
         'type': 'object', 'additionalProperties': True,
         'description': 'Existing title, author, isbn and other query fields remain supported. Include title or isbn even with archive_item.',
         'properties': {'archive_item': {'type': 'string', 'minLength': 1, 'maxLength': 100,
             'pattern': '^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$',
             'description': 'Optional exact Internet Archive item identifier, not a URL or candidate ID. Does not authorize download.'}}}},
                     'required': ['query'], 'additionalProperties': False}},
    {'name': 'get_ebook_request', 'description': 'Read a saved ebook request.',
     'inputSchema': {'type': 'object', 'properties': {'request_id': STRING,
                     'view': {'enum': ['summary', 'candidates', 'sources', 'history']}},
                     'required': ['request_id'], 'additionalProperties': False}},
    {'name': 'acquire_ebook', 'description': 'Acquire and verify the selected edition.',
     'inputSchema': {'type': 'object', 'properties': {'request_id': STRING, 'candidate_id': STRING,
                     'expected_candidate_version': {'type': 'integer', 'minimum': 1}},
                     'required': ['request_id', 'candidate_id', 'expected_candidate_version'],
                     'additionalProperties': False}},
    {'name': 'deliver_ebook', 'description': 'Deliver a verified artifact to the current chat.',
     'inputSchema': {'type': 'object', 'properties': {'artifact_id': STRING,
                     'target': {'enum': ['current_chat']}},
                     'required': ['artifact_id'], 'additionalProperties': False}},
]


class EbookMCPServer:
    def __init__(self, service):
        require_pdf_dependency()
        self.service = service

    @classmethod
    def from_core(cls, socket_path, *, sources, scope='frugal', transport=None,
                  resolver=None, temp_dir=None, documents=None):
        require_pdf_dependency()
        from .core_port import CoreResourcePort
        from .service import EbookService
        return cls(EbookService(CoreResourcePort(socket_path, scope=scope), sources,
                               transport=transport, resolver=resolver,
                               temp_dir=temp_dir, documents=documents))

    async def handle(self, message, *, request_key=None):
        import json
        from assisthub_core.core_protocol import CoreError, CoreUnavailable
        if not isinstance(message, dict):
            return {'jsonrpc': '2.0', 'id': None, 'error': {
                'code': -32600, 'message': 'Invalid request'}}
        mid = message.get('id')
        if 'id' not in message:
            return None
        method = message.get('method')
        if not isinstance(method, str):
            return {'jsonrpc': '2.0', 'id': mid, 'error': {
                'code': -32600, 'message': 'Invalid request'}}
        params = message.get('params', {})
        if not isinstance(params, dict):
            return {'jsonrpc': '2.0', 'id': mid, 'error': {
                'code': -32602, 'message': 'Invalid params'}}
        try:
            if method == 'initialize':
                result = {'protocolVersion': '2024-11-05', 'capabilities': {'tools': {}},
                          'serverInfo': {'name': 'assisthub-ebook-acquire', 'version': '0.1.0'}}
            elif method == 'ping':
                result = {}
            elif method == 'tools/list':
                result = {'tools': TOOL_SPECS}
            elif method == 'tools/call':
                data = dispatch(self.service, params['name'], params.get('arguments', {}),
                                trusted_request_key=request_key)
                result = {'content': [{'type': 'text', 'text': json.dumps(data, ensure_ascii=False)}],
                          'isError': False}
            else:
                return {'jsonrpc': '2.0', 'id': mid, 'error': {'code': -32601, 'message': 'Method not found'}}
            return {'jsonrpc': '2.0', 'id': mid, 'result': result}
        except (CoreError, CoreUnavailable) as error:
            return {'jsonrpc': '2.0', 'id': mid, 'error': {
                'code': -32000, 'message': 'Core request unavailable or rejected',
                'data': {'code': error.code if isinstance(error, CoreError) else 'CORE_UNAVAILABLE'}}}
        except (ValueError, LookupError, TypeError):
            return {'jsonrpc': '2.0', 'id': mid, 'error': {
                'code': -32602, 'message': 'Invalid or unavailable ebook request'}}


if __name__ == '__main__':
    from adapters.resources.mcp_bootstrap import main
    from adapters.ebook_acquire.mcp_server import EbookMCPServer as Handler
    raise SystemExit(main(Handler, scopes=('default', 'frugal'), dependency_check=require_pdf_dependency))
