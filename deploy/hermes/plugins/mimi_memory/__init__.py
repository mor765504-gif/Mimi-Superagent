def register(ctx):
    from .provider import MimiMemoryProvider
    ctx.register_memory_provider(MimiMemoryProvider())
