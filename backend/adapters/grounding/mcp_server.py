"""Small stdio JSON-RPC surface and shared capability boundary helpers."""
from copy import deepcopy
from collections.abc import Mapping
import importlib
import json
import os
import sys

from adapters.capability_contracts import CapabilityResult, HOST_BINDING_FIELDS, MaterialRef, to_core_semantics
from . import time_tools

# MaterialRef.blob_ref is an opaque contract identifier, not a filesystem path.
FORBIDDEN = HOST_BINDING_FIELDS | frozenset((
    'host_ctx', 'path', 'paths', 'blob_path', 'blob_root', 'allowed_blob_roots', 'output_root',
    'pack_dir', 'provider', 'region', 'workspace_id', 'binding', 'bailian_binding',
    'allowed_model_ids', 'data_policy', 'budget_ref', 'credential', 'credential_refs',
    'secret_reader', 'api_key', 'DASHSCOPE_API_KEY', 'headers', 'endpoint', 'base_url',
    'openai_base_url', 'dashscope_base_url', 'model', 'model_id', 'attempt_id'))


def reject_bindings(value, *, _locators=False):
    if isinstance(value, dict):
        forbidden = FORBIDDEN
        # Only canonical MaterialRef.locators can contain a dom_path.path.
        if _locators and set(value) == {'kind', 'path'} and value.get('kind') == 'dom_path':
            forbidden = forbidden - {'path'}
        if set(value) & forbidden:
            raise ValueError('model_supplied_host_binding')
        material = set(value) == set(MaterialRef.__dataclass_fields__)
        for key, child in value.items():
            reject_bindings(child, _locators=material and key == 'locators')
    elif isinstance(value, (list, tuple)):
        for child in value:
            reject_bindings(child, _locators=_locators)


def validate_arguments(arguments, schema, host_ctx=None):
    if not isinstance(arguments, dict):
        raise ValueError('arguments_must_be_object')
    args = dict(arguments)
    if 'task_ref' in args and 'task_ref' in schema['properties']:
        task = args.pop('task_ref')
        if not isinstance(task, str) or not task.strip() or task != (host_ctx or {}).get('task_ref'):
            raise ValueError('task_selector_mismatch')
    reject_bindings(args)
    if set(arguments) - set(schema['properties']) or set(schema.get('required', ())) - set(arguments):
        raise ValueError('invalid_tool_arguments')
    for name, value in args.items():
        spec = schema['properties'][name]
        types = spec.get('type')
        allowed = types if isinstance(types, list) else [types]
        actual = ('null' if value is None else 'string' if isinstance(value, str) else
                  'object' if isinstance(value, dict) else 'array' if isinstance(value, list) else
                  'boolean' if isinstance(value, bool) else 'number')
        if types and actual not in allowed:
            raise ValueError('invalid_argument_type')
        if 'enum' in spec and value not in spec['enum']:
            raise ValueError('invalid_argument_value')
        if actual == 'array':
            item = spec.get('items', {})
            if item.get('type') == 'string' and any(not isinstance(v, str) or not v.strip() for v in value):
                raise ValueError('invalid_reference_array')
    return args


def unavailable(gap='host_capability_unconfigured'):
    return CapabilityResult('unavailable', None, (), (gap,), (), None)


def project(result):
    return to_core_semantics(result)


def env_context(env=None):
    env = os.environ if env is None else env
    names = {'owner_ref': 'ASSISTHUB_OWNER_REF', 'chat_id': 'ASSISTHUB_CHAT_ID',
             'task_ref': 'ASSISTHUB_TASK_REF', 'blob_root': 'ASSISTHUB_BLOB_ROOT',
             'output_root': 'ASSISTHUB_OUTPUT_ROOT'}
    ctx = {key: env[name] for key, name in names.items() if env.get(name)}
    # This optional factory is deployment-owned code, never a tool argument.
    # It supplies current authenticated grants, resolvers, transports and budgets.
    factory = env.get('ASSISTHUB_CAPABILITY_HOST_FACTORY')
    if factory:
        try:
            module, attr = factory.split(':')
            configured = getattr(importlib.import_module(module), attr)()
            if not isinstance(configured, Mapping):
                raise ValueError('invalid_host_factory')
            ctx.update(configured)
        except Exception:
            return {}  # An explicitly requested broken binding fails closed.
    return ctx


def bound(ctx):
    return all(isinstance(ctx.get(k), str) and ctx[k].strip() for k in ('owner_ref', 'task_ref'))


def tool(name, description, properties, required=()):
    return {'name': name, 'description': description, 'inputSchema': {
        'type': 'object', 'properties': properties, 'required': list(required), 'additionalProperties': False}}


def _reply(mid, result=None, error=None):
    msg = {'jsonrpc': '2.0', 'id': mid}
    msg['error' if error else 'result'] = error or result
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + '\n')
    sys.stdout.flush()


def serve(name, tools_list, call_tool):
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            req = json.loads(line)
            if not isinstance(req, dict):
                raise ValueError()
        except (ValueError, TypeError):
            _reply(None, error={'code': -32700, 'message': 'invalid_json'})
            continue
        mid, method = req.get('id'), req.get('method')
        if mid is None:
            continue
        params = req.get('params', {})
        if not isinstance(params, dict):
            _reply(mid, error={'code': -32602, 'message': 'invalid_params'})
            continue
        if method == 'initialize':
            _reply(mid, {'protocolVersion': params.get('protocolVersion', '2025-06-18'),
                         'capabilities': {'tools': {}}, 'serverInfo': {'name': name, 'version': '0.1'}})
        elif method == 'tools/list':
            _reply(mid, {'tools': tools_list()})
        elif method == 'tools/call':
            try:
                result = call_tool(params.get('name'), params.get('arguments', {}))
            except ValueError:
                _reply(mid, error={'code': -32602, 'message': 'invalid_tool_arguments'})
                continue
            except Exception:
                result = project(unavailable('host_capability_failed'))
            _reply(mid, {'content': [{'type': 'text', 'text': json.dumps(result, ensure_ascii=False)}],
                         'isError': result.get('status') == 'unavailable'})
        elif method == 'ping':
            _reply(mid, {})
        else:
            _reply(mid, error={'code': -32601, 'message': 'method_not_found'})


def tools_list():
    schemas = deepcopy(time_tools.TOOL_SCHEMAS)
    for schema, name, rename in zip(schemas, ('time_now', 'weekday', 'convert_time'),
                                    ({}, {'date_str': 'date'}, {'datetime_str': 'datetime'})):
        schema['name'] = name
        props = schema['inputSchema']['properties']
        for old, new in rename.items():
            props[new] = props.pop(old)
        schema['inputSchema']['required'] = [rename.get(k, k) for k in schema['inputSchema']['required']]
    return schemas


def call_tool(name, arguments, *, host_ctx=None):
    specs = {t['name']: t for t in tools_list()}
    if name not in specs:
        raise ValueError('unknown_tool')
    args = validate_arguments(arguments, specs[name]['inputSchema'])
    try:
        if name == 'time_now':
            result = time_tools.now(args['tz'], clock=(host_ctx or {}).get('clock'))
        elif name == 'weekday':
            result = time_tools.weekday(args['date'])
        else:
            result = time_tools.convert(args['datetime'], args['from_tz'], args['to_tz'])
    except ValueError:
        raise ValueError('invalid_time_argument') from None
    except Exception:
        result = unavailable('clock_unavailable')
    return project(result)


def main():
    serve('grounding', tools_list, call_tool)


if __name__ == '__main__':
    main()
