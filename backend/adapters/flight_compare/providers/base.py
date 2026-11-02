"""Provider processes do I/O only; contracts contain no SDK/session objects."""
import asyncio
import json
import os
import signal
import sys
from dataclasses import dataclass

@dataclass
class ProviderContext:
    timeout_s: float = 20
    market: str = 'CN'
    session_ref: str = None
    cancelled: object = None
    probe: bool = False

class FlightProvider:
    def __init__(self,capabilities): self._capabilities=capabilities
    def capabilities(self): return dict(self._capabilities)
    async def search(self,query,ctx): return {'status':'access_unavailable','reason':'adapter_not_implemented','offers':[]}
    async def quote(self,offer,ctx): return {'status':'unsupported','required_user_action':'seller_quote_not_supported'}
    async def checkout_observe(self,offer,context): return {'status':'unsupported','required_user_action':'checkout_not_supported_no_order_created'}

class ProcessProvider(FlightProvider):
    async def _run(self,action,value,ctx):
        if not ctx.probe and self._capabilities['provider_id'] not in os.environ.get('FRUGAL_ENABLED_PROVIDERS','').split(','):
            return {'status':'access_unavailable','reason':'provider_not_enabled','offers':[]}
        env={k:os.environ[k] for k in ('PATH','HOME','LANG','PYTHONPATH','PYTHONDONTWRITEBYTECODE','FRUGAL_BROWSER_EXECUTABLE') if k in os.environ}
        env['PYTHONUNBUFFERED']='1'
        command=[(os.environ.get('FRUGAL_PROVIDER_PYTHON') or sys.executable),'-m','adapters.flight_compare.providers.runtime',self._capabilities['provider_id'],action]
        process=await asyncio.create_subprocess_exec(*command,stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,env=env,start_new_session=True)
        try:
            stdout,_=await asyncio.wait_for(process.communicate(json.dumps(value).encode()),timeout=ctx.timeout_s)
            if process.returncode: return {'status':'access_unavailable','reason':'provider_process_failed','offers':[]}
            try: return json.loads(stdout)
            except ValueError: return {'status':'parse_error','reason':'provider_output_invalid','offers':[]}
        finally:
            # Includes Chromium grandchildren after cancellation/crash, before releasing Core resource.
            try: os.killpg(process.pid,signal.SIGTERM)
            except ProcessLookupError: pass
            try: await asyncio.wait_for(process.wait(),2)
            except asyncio.TimeoutError:
                try: os.killpg(process.pid,signal.SIGKILL)
                except ProcessLookupError: pass
                await process.wait()
    async def search(self,query,ctx): return await self._run('search',query,ctx)
    async def quote(self,offer,ctx): return await self._run('quote',offer,ctx)
