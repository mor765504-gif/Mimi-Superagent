# Exact U22 integration delta (not applied to shared files)

1. Assign a Core migration version at integration, applying
   `core/assisthub_core/ui26_schema_routines_guard.sql`. Add it once to Store's
   MIGRATIONS and update SCHEMA_VERSION. Do not edit previous schema files.
2. Construct RoutineService with the existing Store, trusted source bindings and
   adapters from deploy.hermes.ui26_routines. Hermes request is the real host JSON
   transport bound to Hermes' existing API; result_reader resolves only the native
   run's real result_ref. Timer map must use the actual dedicated source unit.
3. For an out-of-process lab, add `ui26_routines` to core_protocol.OPS,
   service_host.SERVICE_OPS **and HOST_ONLY_OPS**. Inject routine_service and
   routine_identities in CoreServiceHost, checking routine_service.store is the
   existing self.store. Add this branch after the privileged check:

   ```python
   if domain == 'ui26_routines':
       from .ui26_routines import dispatch_host
       if self.routine_service is None:
           raise ServiceUnavailable('routines_unconfigured')
       return dispatch_host(self.routine_service, self.routine_identities,
                            request, privileged=privileged)
   ```

   `routine_identities` maps selector to verified mount-v1 identity. It is
   privileged configuration, never JSON/browser-selected owner identity. Keep
   U07 identity/permissions revocation in sync, and retain service-group/model
   socket rejection. No public tool registry exposure is required.
4. Lab injects the implemented CoreRoutines:

   ```python
   from server.features.routines_guard.core_client import CoreRoutines
   app.services['routines_guard'] = CoreRoutines(existing_owner_socket_client, {
       principal: {'selector': selector, 'profile': trusted_auth['profile'],
                   'allowed_sessions': trusted_auth['allowed_sessions'],
                   'allowed_seats': trusted_auth['allowed_seats']}
   })
   ```

   It validates the full current host scope before sending the selector. Refresh
   both trusted maps when U07 grants change. A same-process trusted application
   may inject the real RoutineService directly; do not open another Core writer.
5. Mount-v1 discovery imports the committed feature.js / register(app); I0 alone
   regenerates the root browser registry. Normal shell event hook is implemented,
   no shared shell modifications are required. Source owner seat/session IDs must
   match the actual registry/session; no g1 -> session guess is made.
6. Wire RoutineConsumer.terminal to verified cron/timer terminal events with native
   IDs and host tick to RoutineConsumer.tick using the configured principal.
   Replay complete source history before declaring history_complete=true. Bind
   native result reader and bound usage attempt IDs. These host call sites were
   not provided in the fixed Hermes API snapshot and are not claimed deployed.
7. Configure I0 Transport monitor upstream to existing GET /api/status. Compare
   the monitor's actual fixed quota_item fields with the explicit U22 projection
   in CONTRACT.md (not present in supplied source snapshots). Missing fields show
   unknown, never manufactured freshness. Quota access requires an allowed bound
   routine scope; usage remains scoped to host-bound attempt IDs.
8. Coordinate U07 source identity/unit lifecycle and any U11 approval required by
   the actual provider before enabling that binding. This branch does not grant
   credentials, approval permission or a generic schedule-write capability.
9. Independent acceptance is assigned to gpt-6-luna high by C0. Run the commands
   in DELIVERY.md and the isolated browser harness; production/live, actual Linux
   systemd operation and final U07/U11 composition remain separate checks.

Rollback: scoped normal revert of U22 code and host registration; preserve Core
routine/run/request rows and actual provider configuration. Do not drop data,
force-enable timers or reverse unrelated provider changes.
