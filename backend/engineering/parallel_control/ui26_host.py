"""Compose U17 hold and U21 flag IPC on the existing P5 authority/store.

No new controller, queue, state machine, runner or real worker is started here.
The root supplies native Supervisor/redo/evidence ports separately. U17 remains
owner of the browser workshop adapter and its named operation routing.
"""
from .ui26_workshop_hold import WorkshopStore, WorkshopControlService
from .ui26_workshop_flags import WorkshopFlagsControlService, install_schema


class UI26ControlService(WorkshopFlagsControlService, WorkshopControlService):
    """U21 threaded native handler -> U17 hold handler -> native P5 handler."""
    def __init__(self, store, socket_path, authority, *, redo=None, convergence=None):
        if not isinstance(store, WorkshopStore) or store.authority is not authority:
            raise ValueError('ui26_requires_same_workshop_store_and_authority')
        install_schema(store)
        super().__init__(store, socket_path, authority, redo=redo, convergence=convergence)
