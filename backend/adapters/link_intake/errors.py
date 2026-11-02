"""Finite provider payload failures, distinct from observed HTTP failures."""
_REASONS=frozenset(('private','deleted','rate_limited','unavailable','unsupported'))
_DISPLAY='provider_resolution_failed'

class ProviderResolutionError(ValueError):
    """Construct only from an explicit finite payload classification.

    Display is constant; no payload, URL, HTTP status or arbitrary metadata API.
    The reason is immutable. Leaves raise this exact class, not custom subclasses
    or duck-typed ValueErrors. Consumers revalidate before selecting a receipt.
    """
    __slots__=('_reason','_declared_reason')

    def __init__(self,reason):
        if type(reason) is not str or reason not in _REASONS:
            raise ValueError('invalid_provider_resolution_reason')
        object.__setattr__(self,'_reason',reason)
        object.__setattr__(self,'_declared_reason',reason)
        super().__init__(_DISPLAY)

    @property
    def reason(self): return self._reason

    def __setattr__(self,name,value):
        if name not in ('args','__cause__','__context__','__traceback__','__suppress_context__','__notes__'):
            raise AttributeError('provider_resolution_error_immutable')
        super().__setattr__(name,value)

    def __delattr__(self,name):
        if name in ('reason','_reason','_declared_reason'):
            raise AttributeError('provider_resolution_error_immutable')
        super().__delattr__(name)

    def __str__(self): return _DISPLAY
    def __repr__(self): return "ProviderResolutionError('provider_resolution_failed')"


def _validated_reason(error):
    """No subclass hooks/coercion; malformed or altered intent is unknown."""
    if type(error) is not ProviderResolutionError: return None
    try:
        reason=object.__getattribute__(error,'_reason')
        declared=object.__getattribute__(error,'_declared_reason')
    except Exception: return None
    if (type(reason) is str and type(declared) is str and reason in _REASONS
            and declared in _REASONS and reason==declared):
        return reason
    return None
