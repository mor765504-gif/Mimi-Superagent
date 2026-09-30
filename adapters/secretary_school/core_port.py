"""Worker-only learning IPC. Identity is selected by Core's configured scope."""
from assisthub_core.core_protocol import CoreClient


class LearningCorePort:
    def __init__(self, socket_path):
        if not socket_path:
            raise ValueError('school_worker_socket_unconfigured')
        self.client = CoreClient(socket_path)

    def call(self, operation, args):
        return self.client.learning(operation, args, scope='secretary-school')
