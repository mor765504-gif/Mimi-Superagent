"""Fail-closed JSON-schema subset and explicit host-approved read tool registry.

Only object/array/scalar types, properties, required, additionalProperties=false,
items, enum and description are supported. Unsupported keywords are rejected,
not silently ignored. Tools receive host context separately from model arguments.
"""
from dataclasses import dataclass
import inspect
import json
import math
import re
import sys
from typing import Callable

# Preserve the existing finite-number envelope without converting model ints to floats.
MAX_FINITE_INTEGER = int(sys.float_info.max)

AUTHORITY_KEYS = frozenset(('owner', 'owner_id', 'chat', 'chat_id', 'profile',
                            'task_scope', 'file_path', 'path', 'local_path', 'cancel_token',
                            'allowed_tools', 'permissions'))


def reject_authority(value):
    if isinstance(value, dict):
        if AUTHORITY_KEYS.intersection(value):
            raise ValueError('model arguments contain authority fields')
        for child in value.values():
            reject_authority(child)
    elif isinstance(value, list):
        for child in value:
            reject_authority(child)


def check_schema(schema):
    if not isinstance(schema, dict):
        raise ValueError('schema must be an object')
    allowed = {'type', 'properties', 'required', 'additionalProperties', 'items', 'enum', 'description'}
    if set(schema) - allowed:
        raise ValueError('unsupported schema keyword')
    kind = schema.get('type')
    if isinstance(kind, list):
        if (len(kind) != 2 or kind[1] != 'null'
                or kind[0] not in ('object', 'array', 'string', 'integer', 'number', 'boolean')):
            raise ValueError('unsupported nullable schema type')
        kind = kind[0]
    if kind not in ('object', 'array', 'string', 'integer', 'number', 'boolean', 'null'):
        raise ValueError('unsupported schema type')
    if kind != 'object' and set(schema) & {'properties', 'required', 'additionalProperties'}:
        raise ValueError('object keywords on non-object schema')
    if kind != 'array' and 'items' in schema:
        raise ValueError('items on non-array schema')
    if kind == 'object':
        props = schema.get('properties', {})
        required = schema.get('required', [])
        if (not isinstance(props, dict) or schema.get('additionalProperties') is not False
                or not isinstance(required, list) or not all(isinstance(k, str) for k in required)
                or set(required) != set(props) or len(required) != len(set(required))):
            raise ValueError('closed object schema required')
        for child in props.values():
            check_schema(child)
    if kind == 'array':
        check_schema(schema.get('items'))
    if 'enum' in schema and (not isinstance(schema['enum'], list) or not schema['enum']):
        raise ValueError('invalid enum')


def validate(value, schema):
    check_schema(schema)
    kind = schema['type']
    if isinstance(kind, list):
        kind = 'null' if value is None else kind[0]
    if kind in ('integer', 'number'):
        matches = type(value) is int and -MAX_FINITE_INTEGER <= value <= MAX_FINITE_INTEGER
        if kind == 'number' and type(value) is float:
            matches = math.isfinite(value)
    else:
        matches = {'object': isinstance(value, dict), 'array': isinstance(value, list),
                   'string': isinstance(value, str), 'boolean': type(value) is bool,
                   'null': value is None}[kind]
    if not matches or ('enum' in schema and value not in schema['enum']):
        raise ValueError('schema value mismatch')
    if kind == 'object':
        props = schema.get('properties', {})
        if set(value) - set(props) or not set(schema.get('required', [])) <= set(value):
            raise ValueError('schema object keys mismatch')
        for key, child in value.items():
            validate(child, props[key])
    elif kind == 'array':
        for child in value:
            validate(child, schema['items'])


def parse_json(text):
    def constant(_):
        raise ValueError('non-finite JSON')
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('duplicate JSON key')
            result[key] = value
        return result
    return json.loads(text, parse_constant=constant, object_pairs_hook=pairs)


@dataclass(frozen=True)
class ReadTool:
    name: str
    description: str
    parameters: dict
    handler: Callable
    read_only: bool = True


class ReadToolRegistry:
    def __init__(self, tools=()):
        self._tools = {}
        for tool in tools:
            if (tool.read_only is not True or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,63}', tool.name)
                    or tool.name in self._tools or not callable(tool.handler)):
                raise ValueError('invalid read tool')
            check_schema(tool.parameters)
            if tool.parameters['type'] != 'object':
                raise ValueError('tool parameters must be an object')
            self._tools[tool.name] = tool

    def definitions(self, context):
        return [{'type': 'function', 'function': {'name': t.name, 'description': t.description,
                 'parameters': t.parameters, 'strict': True}}
                for t in self._tools.values() if t.name in context.allowed_tools]

    def prepare(self, name, arguments, context):
        if name not in self._tools or name not in context.allowed_tools:
            raise ValueError('unknown or unauthorized tool')
        tool = self._tools[name]
        args = parse_json(arguments)
        reject_authority(args)
        validate(args, tool.parameters)
        return tool, args

    async def invoke(self, tool, args, context):
        # Host must register genuinely read-only handlers; this is not an OS sandbox.
        result = tool.handler(args, context)
        if inspect.isawaitable(result):
            result = await result
        return json.dumps(result, ensure_ascii=False, allow_nan=False)
