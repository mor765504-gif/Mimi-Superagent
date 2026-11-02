"""Pure mapping functions: collector row shape -> ingest envelope.

Each function is pure (no I/O) and returns ``contracts.make_envelope(...)``,
so the result is already contract-valid. Field assumptions are documented in
each module next to the collector INSERT they were derived from.
"""
from .whatsapp import map_whatsapp_message
from .moodle import map_moodle_assignment
from .attendance import map_attendance_code

__all__ = ["map_whatsapp_message", "map_moodle_assignment", "map_attendance_code"]
