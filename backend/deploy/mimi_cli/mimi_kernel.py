"""Mimi-owned lifecycle wrapper for the pinned native agent and scheduler.

The caller establishes isolated HERMES_HOME and PYTHONPATH before importing
native modules. This object owns only the runtime it starts, never a gateway
installation or a Core Store.
"""
import os
import asyncio


class MimiKernel:
    def __init__(self, *, host, port, api_key, owner, core_socket, lineage_socket, socket_recovery=None,
                 execution_catalog=None, execution_authorize=None):
        if host != '127.0.0.1' or type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('kernel_loopback_listener_required')
        if not isinstance(api_key, str) or len(api_key) < 32 or not owner:
            raise ValueError('kernel_owned_identity_required')
        self.host, self.port, self.api_key, self.owner = host, port, api_key, owner
        self.core_socket, self.lineage_socket = core_socket, lineage_socket
        self.runner = self.adapter = self.lineage = None
        self.socket_recovery = socket_recovery
        if execution_catalog is not None and not callable(execution_authorize):
            raise ValueError('execution_catalog_requires_current_authorizer')
        self.execution_catalog, self.execution_authorize = execution_catalog, execution_authorize

    async def start(self):
        from gateway.config import GatewayConfig, PlatformConfig
        from gateway.run import GatewayRunner
        from gateway.platforms.api_server import APIServerAdapter
        from mimi_orchestration.schema import migrate
        from mimi_orchestration.gateway import start_gateway
        from deploy.hermes.ui26_native_turn import configure, NativeLineageServer
        from assisthub_core.ui26_native_turn_transport import NativeTurnClient
        try:
            self.runner = GatewayRunner(GatewayConfig(multiplex_profiles=True))
            self.runner._primary_profile_name = 'default'
            self.runner._mimi_execution_catalog = self.execution_catalog
            self.runner._mimi_execution_authorize = self.execution_authorize
            if self.runner._session_db is None:
                raise RuntimeError('kernel_session_database_unavailable')
            from .mimi_context_features import session_dbs
            databases = session_dbs(self.runner)
            db = databases['default']
            with db._lock:
                migrate(db._conn)
                db._conn.commit()
            await start_gateway(self.runner)
            if self.runner._mimi_orchestration is None:
                raise RuntimeError('kernel_scheduler_unavailable')
            self.adapter = APIServerAdapter(PlatformConfig(extra={
                'host': self.host, 'port': self.port, 'key': self.api_key}))
            self.adapter.gateway_runner = self.runner
            configure(self.adapter, client=NativeTurnClient(path=self.core_socket,
                core_uid=os.getuid()), owner=self.owner)
            self.lineage = await NativeLineageServer(session_dbs=databases,
                path=self.lineage_socket, core_uid=os.getuid(), socket_recovery=self.socket_recovery).start()
            if not await self.adapter.connect():
                raise RuntimeError('kernel_api_start_failed')
            return self
        except BaseException:
            try:
                await self.close()
            except Exception:
                pass  # Original startup error remains authoritative; resources stay owned.
            raise

    async def close(self):
        # Try all owned shutdown steps even if one fails; surface the first error.
        errors = []
        if self.adapter is not None:
            try:
                await self.adapter.disconnect()
                # The pinned adapter leaves its periodic orphan sweeper alive.
                # Cancel only that owned maintenance task after listener close.
                sweepers = [task for task in tuple(self.adapter._background_tasks)
                            if getattr(task.get_coro(), '__name__', '') == '_sweep_orphaned_runs']
                for task in sweepers:
                    task.cancel()
                if sweepers:
                    await asyncio.gather(*sweepers, return_exceptions=True)
            except Exception as error:
                errors.append(error)
            else:
                self.adapter = None
        if self.lineage is not None:
            try:
                await self.lineage.close()
            except Exception as error:
                errors.append(error)
            else:
                self.lineage = None
        if self.runner is not None and self.lineage is None and self.adapter is None:
            from mimi_orchestration.gateway import stop_gateway
            try:
                process_bridge = getattr(self.runner, '_mimi_process_bridge', None)
                if process_bridge is not None:
                    await process_bridge.close()
                await stop_gateway(self.runner)
                from .mimi_context_features import close_profile_handles
                close_profile_handles(self.runner)
            except Exception as error:
                errors.append(error)
            else:
                self.runner = None
        if errors:
            raise errors[0]
