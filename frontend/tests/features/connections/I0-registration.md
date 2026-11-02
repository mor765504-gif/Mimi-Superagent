# Exact shared integration request (I0-owned, not applied)

1. Register pending `core/assisthub_core/ui26_schema_connections.sql` via the existing
   MIGRATIONS + SCHEMA_VERSION mechanism at the then-current version; no version
   number is reserved here. Test setup explicitly applies this fragment only to a
   fresh temporary real Core Store.
2. Compose `connections_service = deploy.mimi_cli.ui26_connections.compose(store,
   sources=host_sources,grants=host_grants)` inside the existing Core host. The same
   `store` object/lock must be used. Maps are keyed `(principal,profile)`. Each scope
   selects host-provisioned source objects, never JSON-provided credentials/paths.
3. Instantiate `ConnectionHost(connections_service, identities)` with opaque selector
   -> current trusted mount-v1 identity mappings. Current source grants live in Core;
   use no default profile/owner or browser-specified selector.
4. Add `ui26_connections` to `core_protocol.OPS`, `service_host.SERVICE_OPS` and
   `service_host.HOST_ONLY_OPS`. In CoreServiceHost initialization add an explicit
   optional `ui26_connections_host` injection (default None), then before generic
   service routing forward exactly:

   ```python
   if domain == 'ui26_connections':
       if self.ui26_connections_host is None:
           raise ServiceUnavailable('connections_host_unconfigured')
       return self.ui26_connections_host.call(request, privileged=privileged)
   ```

   Preserve the existing HOST_ONLY_OPS privileged-socket check. ConnectionHost
   preserves domain errors in `connection_error` inside the normal IPC result;
   CoreConnections turns that envelope into ApiError. No generic model tool is added.
5. Inject the lab service:

   ```python
   app.services['connections'] = CoreConnections(
       CoreClient(owner_only_host_socket, timeout=180),
       {(principal, profile): opaque_selector})
   app.services['connections_auth'] = verified_host_session_provider
   ```

   Use existing CoreClient import; do not add paths/credentials from requests. Long
   timeout accommodates bounded sequential provider checks. Host identity/session
   verification is I0's existing middleware responsibility, not a new U07 login DB.
6. Concrete source construction is already implemented. Gmail/Calendar take the
   actual existing GoogleApi/CalendarClient instances and expected account_ref;
   Zotero takes the actual selected library path/id; Bilibili takes the existing
   host cookie reader, expected mid, and source-dedicated SystemdUnit. Shared
   google-sources.timer or shared multiplex gateway units must not be stopped.
7. WeComSource requires the actual existing native adapter AND its running runtime
   loop, selected by runner._authorization_adapter(Platform.WECOM, profile). It
   cannot run on that same loop thread. If Core and Hermes are separate processes,
   an owner-only runtime bridge on the Hermes side is still required; none exists
   in the supplied API snapshot. I0 must place/inject that real producer bridge or
   assign the exact cross-process wiring; do not pass a fake is_connected object,
   restart the multiplex gateway, or advertise a nonexistent HTTP endpoint. The
   native-adapter bridge itself is implemented and fixture-tested here.
8. U03/U06/U08 and other actual consumers must call read_binding with their current
   host identity and operation permission/session. Existing autonomous Google readers
   do not yet consume this new binding; Core binding disable does not claim to stop
   those old readers. Joint acceptance must observe their actual gated behavior.
9. Generate the browser registry and discover register(app) normally. U07 has no
   root/package/lock/CI/shared auth edits. Add this line's tests to existing required
   checks through I0 ownership only if that integration requires it.

NOT_RUN: new Core IPC domain in a real running service, actual host-session
verifier, cross-process Hermes runtime bridge, real consumer wiring, authorized
five-provider live accounts, Luna independent acceptance. These are integration /
acceptance nodes, not a claim that fixtures are live.
