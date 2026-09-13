"""Adapt local v2 contracts to the documented Structured Outputs subset.

Reference: https://developers.openai.com/api/docs/guides/structured-outputs#supported-schemas
This narrow adapter is not proof of provider compatibility; no paid API
verification has been performed. Local validate_result remains mandatory:
uniqueItems is enforced locally even though omitted from the wire schema.
"""
from copy import deepcopy
from contracts_v2 import schema_for


def schema_for_transport(role):
    """Copy the role schema; normalize bool/string const and omit uniqueItems.

    All other constraints remain unchanged. Fail closed if future contracts add
    an unsupported const type or conflicting type/enum constraints.
    """
    schema = deepcopy(schema_for(role))

    def adapt(node):
        if isinstance(node, list):
            for child in node:
                adapt(child)
        elif isinstance(node, dict):
            node.pop('uniqueItems', None)
            if 'const' in node:
                value = node.pop('const')
                if type(value) is bool:
                    kind = 'boolean'
                elif type(value) is str:
                    kind = 'string'
                else:
                    raise ValueError('unsupported_transport_const_type')
                if 'type' in node and node['type'] != kind:
                    raise ValueError('conflicting_transport_const_type')
                if 'enum' in node and node['enum'] != [value]:
                    raise ValueError('conflicting_transport_const_enum')
                node['type'] = kind
                node['enum'] = [value]
            for child in node.values():
                adapt(child)
    adapt(schema)
    return schema
