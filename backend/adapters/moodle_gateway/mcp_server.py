"""Five-tool stdio JSON-RPC boundary; host configuration is never model input.

I0 injects a service_factory(config) to wire the controlled Core, packager and
publisher ports. Without configuration or those production ports, calls report
not_configured and the MCP process remains alive. No dynamic imports from config.
"""
import json
import os
import sys
from datetime import datetime, timezone
from adapters.p34_host.private import load_json
from assisthub_core import contracts
from assisthub_core.tools.moodle_gateway import TOOL_NAMES
from .node_client import NodeGatewayClient
from .service import MoodleGatewayService

_FRESH = {'type': 'string', 'enum': ['cached', 'current', 'force'], 'default': 'cached'}
_SCOPE = {'type': ['object', 'null'], 'properties': {k: {'type': 'string'}
          for k in ('course', 'term', 'campus', 'kind')}, 'additionalProperties': False}
# Optional site/account identity lets callers reuse returned G0 ObjectRefs.
# These are compared to the host binding, never used to select an account.
_REF = {'type': 'object', 'properties': {'site_ref': {'type': 'string'},
    'account_ref': {'type': 'string'}, 'course_id': {'type': ['integer', 'string']},
    'kind': {'type': 'string'}, 'object_id': {'type': ['integer', 'string']}},
    'required': ['course_id', 'kind', 'object_id'], 'additionalProperties': False}
_PROPS = {
    'search_moodle': {'query': {'type': 'string'}, 'scope': _SCOPE, 'freshness': _FRESH},
    'read_moodle': {'object_ref': _REF, 'freshness': _FRESH},
    'get_moodle_assignment_bundle': {'object_ref': _REF, 'query': {'type': 'string'},
        'include_personal': {'type': 'boolean', 'default': False}, 'freshness': _FRESH},
    'get_moodle_changes': {'scope': _SCOPE, 'freshness': _FRESH},
    'export_moodle_materials': {'bundle_ref': {'type': 'string'},
        'format': {'type': 'string', 'enum': ['original_package'], 'default': 'original_package'}},
}
_REQUIRED = {'search_moodle': ['query'], 'read_moodle': ['object_ref'],
             'export_moodle_materials': ['bundle_ref']}
TOOLS = []
for name in TOOL_NAMES:
    schema = {'type': 'object', 'properties': _PROPS[name], 'additionalProperties': False,
              'required': _REQUIRED.get(name, [])}
    if name == 'get_moodle_assignment_bundle':
        schema['oneOf'] = [{'required': ['object_ref'], 'not': {'required': ['query']}},
                           {'required': ['query'], 'not': {'required': ['object_ref']}}]
    TOOLS.append({'name': name, 'inputSchema': schema,
        'description': ('只读已发现的 Moodle 对象。resource 文件模块取得原件并返回 text；PDF 提供 extracted_files.pages（从1开始的物理页码），DOCX 提供 paragraphs（正文段落序号，不伪造页码）；'
            'freshness=current 重新读取，cached 读取已存结果。登录、权限、下载策略和文本提取缺口分别报告，unknown 不等于没有文件。'
            if name == 'read_moodle' else '只读账号内 Moodle 课程资料；缓存、处理中、失败和空结果分别报告。'
            if name != 'export_moodle_materials' else '将原件资料包仅发送到宿主绑定的本人目的地；accepted 不等于 delivered。'),
        'annotations': {'readOnlyHint': name != 'export_moodle_materials',
                        'destructiveHint': False, 'openWorldHint': True}})


def service_from_config(config, *, core_port, publisher, packager,
                        clock=lambda: datetime.now(timezone.utc), respond=contracts.make_tool_response):
    """Build the host-configured client; I0 injects authenticated production ports.

    Use functools.partial(service_from_config, core_port=..., publisher=...,
    packager=...) as load_service/main's service_factory. The adapter neither
    discovers credentials nor chooses a publisher/destination from model JSON.
    """
    fields = ('owner_ref', 'account_ref', 'site_ref', 'chat_ref', 'delivery_binding',
              'staging_dir', 'spool_dir', 'limits')
    host_ctx = {name: config[name] for name in fields}
    limits = host_ctx['limits']
    node = NodeGatewayClient(config['node_argv'], timeout_s=limits.get('gateway_timeout_s', 120),
        max_output_bytes=limits.get('gateway_max_output_bytes', 8*1024*1024), env=config.get('node_env'))
    return MoodleGatewayService(node, core_port, host_ctx=host_ctx, publisher=publisher,
                                packager=packager, clock=clock, respond=respond)


def load_service(service_factory=None, *, environ=None):
    env = os.environ if environ is None else environ
    path = env.get('MOODLE_GATEWAY_CONFIG')
    if not path:
        return None
    try:
        config = load_json(path)
        required = {'node_argv', 'spool_dir', 'staging_dir', 'core_socket',
                    'owner_ref', 'account_ref', 'site_ref', 'chat_ref', 'delivery_binding', 'limits'}
        if not isinstance(config, dict) or not required <= config.keys():
            return None
        argv = config['node_argv']
        if not isinstance(argv, list) or not argv or any(not isinstance(a, str) or not a for a in argv):
            return None
        if not isinstance(config['limits'], dict):
            return None
        for key in ('spool_dir', 'staging_dir', 'core_socket'):
            if not isinstance(config[key], str) or not os.path.isabs(config[key]):
                return None
        return service_factory(config) if service_factory is not None else None
    except (ValueError, OSError, TypeError, KeyError):
        return None


def _failure(tool, code):
    at = datetime.now(timezone.utc).isoformat()
    error = {'code': code, 'message': 'Moodle gateway unavailable: '+code}
    if tool in contracts.NAMED_TOOLS:
        return contracts.make_tool_response(tool, 'unavailable', at, error=error)
    # I0 has not registered the five names yet. Preserve the frozen wire fields
    # for an unconfigured adapter without mutating NAMED_TOOLS or crashing stdio.
    return {'tool': tool, 'contract_version': contracts.CONTRACT_VERSION,
            'status': 'unavailable', 'as_of': at, 'freshness_s': None,
            'coverage_gaps': [], 'pending_count': 0, 'data': None, 'evidence': [], 'error': error}


def handle(request, service=None):
    mid = request.get('id')
    reply = {'jsonrpc': '2.0', 'id': mid}
    method = request.get('method')
    if method == 'initialize':
        reply['result'] = {'protocolVersion': request.get('params', {}).get('protocolVersion', '2025-06-18'),
            'capabilities': {'tools': {}}, 'serverInfo': {'name': 'moodle-gateway', 'version': '1.0'}}
    elif method == 'tools/list':
        reply['result'] = {'tools': TOOLS}
    elif method == 'ping':
        reply['result'] = {}
    elif method == 'tools/call':
        params = request.get('params', {})
        name = params.get('name') if isinstance(params, dict) else None
        if name not in TOOL_NAMES:
            reply['error'] = {'code': -32602, 'message': 'Unknown Moodle tool'}
            return reply
        args = params.get('arguments', {})
        if service is None:
            value = _failure(name, 'not_configured')
        elif not isinstance(args, dict):
            value = _failure(name, 'invalid_arguments')
        else:
            try:
                value = getattr(service, name)(**args)
            except Exception:
                value = _failure(name, 'gateway_unavailable')
        reply['result'] = {'content': [{'type': 'text', 'text': json.dumps(value, ensure_ascii=False)}],
                           'isError': value['status'] == 'unavailable'}
    else:
        reply['error'] = {'code': -32601, 'message': 'Method not found'}
    return reply


def main(service=None, *, service_factory=None, stdin=None, stdout=None):
    stdin = sys.stdin if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    if service is None:
        service = load_service(service_factory)
    for line in stdin:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
            if not isinstance(request, dict):
                raise ValueError('Request must be an object')
            if request.get('id') is None:
                continue
            response = handle(request, service)
        except (ValueError, TypeError, AttributeError):
            response = {'jsonrpc': '2.0', 'id': None,
                        'error': {'code': -32700, 'message': 'Invalid JSON-RPC request'}}
        stdout.write(json.dumps(response, ensure_ascii=False)+'\n')
        stdout.flush()


if __name__ == '__main__':
    main()
