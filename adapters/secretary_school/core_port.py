"""Worker-only learning IPC. Identity is selected by Core's configured scope."""
from assisthub_core.core_protocol import CoreClient


class LearningCorePort:
    def __init__(self, socket_path):
        if not socket_path:
            raise ValueError('school_worker_socket_unconfigured')
        self.client = CoreClient(socket_path)

    def call(self, operation, args):
        return self.client.learning(operation, args, scope='secretary-school')


class MoodleCorePort:
    """Core-process-only P0 dispatch. No socket, selectable owner or write port."""
    def __init__(self, core, *, owner):
        if not owner or core.moodle_gateway_owner_ref != owner:
            raise ValueError('school_moodle_owner_mismatch')
        self.core, self.owner = core, owner

    def call(self, name, args):
        from .mcp_server import MOODLE_TOOLS, TOOLS, _validate
        from assisthub_core import contracts, store
        from assisthub_core.tools import registry
        if name not in MOODLE_TOOLS:
            raise ValueError('unknown_school_moodle_tool')
        _validate(TOOLS[name], args)
        ctx = registry.ToolContext(reader=lambda: store.open_reader(self.core.store.db_path),
            env={}, owner_ref=self.owner, scope=self.core.tool_scope,
            moodle_gateway=self.core.moodle_gateway)
        response = registry.call_tool(name, args, ctx)
        contracts.validate_tool_response(response)
        return response
