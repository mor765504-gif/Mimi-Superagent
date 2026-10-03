"""Trusted host composition; credentials are read only by the request-time reader.

No client, filesystem registry, budget or paid provider transport is synthesized.
M1 has no reader port yet: function-local globals inject its existing PDF code,
without mutating documents.py or process-wide modules. Only pypdf 5/6 are enabled.
"""
import importlib
import json
import os
from pathlib import Path
import re
import stat
from types import FunctionType, SimpleNamespace

from adapters.grounding.mcp_server import env_context
from . import documents
from .providers.bailian import BailianBinding, BailianClient, _validate_binding

_METADATA = frozenset(('region', 'workspace_id', 'allowed_model_ids', 'data_policy',
                       'budget_ref', 'credential_ref'))
_REGION_HOSTS = {'cn-beijing': 'dashscope.aliyuncs.com',
                 'ap-southeast-1': 'dashscope-intl.aliyuncs.com', 'us-east-1': 'dashscope-us.aliyuncs.com'}


def _read_fields(path, allowed):
    """Read a bounded regular host file, rejecting symlinks in every component.

    Select only requested names: no env sourcing, expansion, eval or secret cache.
    """
    path = Path(path)
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('invalid_host_config_path')
    directory = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for component in path.parts[1:-1]:
            child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, 'r', encoding='utf-8') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 65536:
                raise ValueError('invalid_host_config_file')
            fields, size = {}, 0
            for line in stream:
                size += len(line.encode('utf-8'))
                if size > 65536:
                    raise ValueError('host_config_too_large')
                name, sep, value = line.strip().partition('=')
                if sep and name in allowed:
                    if name in fields:
                        raise ValueError('duplicate_host_field')
                    fields[name] = value.strip()
            return fields
    finally:
        os.close(directory)


def load_bailian_binding(path):
    return _binding_from_values(_read_fields(path, _METADATA))


def _binding_from_values(values):
    region = values['region']
    host = _REGION_HOSTS[region]
    arrays = {name: json.loads(values[name]) for name in ('allowed_model_ids', 'data_policy')}
    if any(not isinstance(value, list) for value in arrays.values()):
        raise ValueError('invalid_host_allowlist')
    binding = BailianBinding(provider='bailian', region=region,
                             workspace_id=values.get('workspace_id') or None,
                             openai_base_url='https://' + host + '/compatible-mode/v1',
                             dashscope_base_url='https://' + host,
                             credential_ref=values['credential_ref'], budget_ref=values['budget_ref'],
                             allowed_model_ids=tuple(arrays['allowed_model_ids']),
                             data_policy=tuple(arrays['data_policy']))
    _validate_binding(binding)
    return binding


def controlled_secret_reader(path, binding, reader=None):
    def read(ref):
        if ref != binding.credential_ref:
            raise PermissionError('credential_scope_mismatch')
        if reader is not None:
            return reader(ref)
        # Called by BailianClient only after task/data policy/budget validation.
        try:
            values = _read_fields(path, _METADATA | {'DASHSCOPE_API_KEY'})
            if _binding_from_values(values) != binding:
                raise ValueError('host_binding_changed')
            key = values.get('DASHSCOPE_API_KEY')
        except Exception:
            raise PermissionError('credential_binding_unavailable') from None
        if not key:
            raise PermissionError('credential_unavailable')
        return {'key': key, 'provider': 'bailian', 'region': binding.region,
                'workspace_id': binding.workspace_id}
    return read


def load_pdf_reader():
    try:
        module = importlib.import_module('pypdf')
        version = getattr(module, '__version__', '')
        match = re.fullmatch(r'(5|6)\.\d+\.\d+(?:[a-zA-Z0-9.+-]*)', version) if isinstance(version, str) else None
        if not match or not callable(getattr(module, 'PdfReader', None)):
            return None, 'PDF text layer unavailable: unsupported pypdf version (requires 5.x or 6.x).'
        return module.PdfReader, 'PDF native text layer uses installed pypdf ' + version + '; scanned pages require OCR.'
    except Exception:
        return None, 'PDF text layer unavailable: pypdf 5.x/6.x cannot be loaded.'


def _clone(function, replacements):
    scope = dict(function.__globals__, **replacements)
    cloned = FunctionType(function.__code__, scope, function.__name__, function.__defaults__, function.__closure__)
    cloned.__kwdefaults__ = function.__kwdefaults__
    return cloned


def parse_document(material_ref, options, *, host_ctx):
    """Reuse M1's complete parser/hash checks with a function-local PDF reader."""
    def import_pdf(name):
        reader = host_ctx.get('pdf_reader')
        if name != 'pypdf' or reader is None:
            raise ImportError('pdf_reader_unavailable')
        return SimpleNamespace(PdfReader=reader)
    pdf = _clone(documents._pdf, {'importlib': SimpleNamespace(import_module=import_pdf)})
    extract = _clone(documents._extract, {'_pdf': pdf})
    parse = _clone(documents.parse_document, {'_extract': extract})
    return parse(material_ref, options, host_ctx=host_ctx)


def load_host_context(*, env=None, trusted=None):
    """Env supplies binding names/roots; callbacks only come from trusted host code."""
    env = os.environ if env is None else env
    ctx = env_context(env)
    ctx.update(trusted or {})
    ctx.setdefault('pdf_reader', load_pdf_reader()[0])
    path = env.get('ASSISTHUB_BAILIAN_ENV')
    if path:
        try:
            binding = load_bailian_binding(path)
            reader = controlled_secret_reader(path, binding, ctx.get('secret_reader'))
            ctx.update(binding=binding, bailian_binding=binding, secret_reader=reader)
        except Exception:
            # A malformed host file never falls back to another account or region.
            ctx.update(binding=None, bailian_binding=None, secret_reader=None, client=None)
    binding = ctx.get('binding')
    if binding is not None and ctx.get('client') is None and all(ctx.get(k) is not None for k in
                                                             ('transport', 'secret_reader', 'usage_sink')):
        ctx['client'] = BailianClient(binding, ctx['transport'], ctx['secret_reader'], ctx['usage_sink'])
    return ctx
