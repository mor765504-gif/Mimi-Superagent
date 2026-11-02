def register(ctx):
    from .core_port import socket_port_factory
    from .provider import MimiMemoryProvider
    ctx.register_memory_provider(MimiMemoryProvider(socket_port_factory))
