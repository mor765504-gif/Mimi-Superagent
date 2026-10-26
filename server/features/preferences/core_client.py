"""Use Core's existing owner-only IPC; never open a Core DB in the lab process."""
from assisthub_core.core_protocol import CoreUnavailable, CoreError
from assisthub_core.preferences import PreferencesClient
from server.shared.transport import ApiError


class CorePreferences(PreferencesClient):
    def _call(self, principal, operation, args):
        try:
            return super()._call(principal, operation, args)
        except (CoreUnavailable, CoreError) as exc:
            raise ApiError(503, 'PREFERENCES_UPSTREAM_UNAVAILABLE', 'Core preferences operation unavailable') from exc
