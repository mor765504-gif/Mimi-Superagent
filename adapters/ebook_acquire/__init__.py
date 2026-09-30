"""Local-first ebook acquisition. No default network or model implementation."""


def make_execution_port(**kwargs):
    from adapters.intelligence.ports import make_port
    return make_port('ebook_acquire', **kwargs)
