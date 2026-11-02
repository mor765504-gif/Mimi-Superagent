"""Local, injectable public research capability; no implicit network client."""


def make_execution_port(**kwargs):
    from .intelligence import make_execution_port as factory
    return factory(**kwargs)
