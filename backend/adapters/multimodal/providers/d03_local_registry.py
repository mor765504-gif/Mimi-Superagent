"""Explicit, host-owned registration of D03 segment adapters.

This is a candidate segment-provider registry, not the Bailian JobRunner
client interface. The host owns audio selection, durable jobs and integration.
Nothing is loaded, downloaded or registered at import time.
"""
from .qwen_local import QwenLocalAdapter
from .moss_local import MossLocalAdapter
from .firered_local import FireRedLocalAdapter


class CallableDriver:
    """Bind four host-provided callables to the local adapter driver port."""
    def __init__(self, *, submit, query, result, capabilities):
        if not all(callable(fn) for fn in (submit, query, result, capabilities)):
            raise TypeError('driver_callables_required')
        self.submit = submit
        self.query = query
        self.result = result
        self.capabilities = capabilities


def bind_local_asr_driver(*, submit, query, result, capabilities):
    return CallableDriver(submit=submit, query=query, result=result,
                          capabilities=capabilities)


def register_local_asr(registry, *, qwen_driver=None, moss_driver=None,
                       firered_driver=None):
    """Register all named adapters into a host-supplied mutable dict.

    Missing drivers remain explicitly unavailable. Duplicate names fail before
    any mutation; no implicit selection or fallback is performed.
    """
    if type(registry) is not dict:
        raise TypeError('registry_dict_required')
    entries = {'qwen_local': QwenLocalAdapter(qwen_driver),
               'moss_local': MossLocalAdapter(moss_driver),
               'firered_local': FireRedLocalAdapter(firered_driver)}
    if registry.keys() & entries.keys():
        raise ValueError('provider_already_registered')
    for driver in (qwen_driver, moss_driver, firered_driver):
        if driver is not None and not all(callable(getattr(driver, name, None))
                                         for name in ('submit', 'query', 'result', 'capabilities')):
            raise TypeError('invalid_local_asr_driver')
    registry.update(entries)
    return registry


def get_local_asr(registry, name):
    """Resolve an exact provider name; unknown names raise KeyError."""
    if name not in ('qwen_local', 'moss_local', 'firered_local'):
        raise KeyError(name)
    return registry[name]
