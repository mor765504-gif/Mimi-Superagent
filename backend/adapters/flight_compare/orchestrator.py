"""One bounded worker for interaction and persisted watches, no DB access."""
import asyncio
import copy
import time
from dataclasses import dataclass
from .providers.base import ProviderContext
from .providers.registry import registry

@dataclass
class WorkerDeps:
    client: object
    providers: dict = None
    provider_timeout: float = 20
    browser_timeout: float = 45
    budget: float = None
    promotion_fetcher: object = None

async def run_comparison(job,deps):
    client=deps.client;cid=job['comparison_id'];lease=client.travel('lease_job',{'comparison_id':cid})
    if not lease:return client.travel('read_comparison',{'comparison_id':cid})
    providers=deps.providers if deps.providers is not None else registry()
    if lease.get('job_operation')=='verify':
        from .mcp_server import FlightTools
        return await FlightTools(client,providers).verify(lease['job_arguments'],lease=lease)
    query=lease['query'];budget=deps.budget or (90 if query['depth']=='standard' else 180);deadline=time.monotonic()+budget
    revision=lease['expected_revision']
    from .promotions import collect_public_promotions
    acquired=client.travel('acquire_resource',dict(lease,resource='browser'))['acquired']
    if acquired:
        try:
            receipt=await collect_public_promotions(client,lease,min(20,budget),deps.promotion_fetcher)
            revision=receipt['revision']
        finally:client.travel('release_resource',dict(lease,resource='browser'))
    # Writes are sequential/versioned; network tasks may run in pairs. Resources are Core leases.
    async def run_source(pid):
        start=time.monotonic();p=providers.get(pid)
        if p is None:return {'provider_id':pid,'status':'access_unavailable','reason':'unknown_provider','offers':[]}
        caps=p.capabilities();browser=caps.get('access_mode')=='public_browser';resources=[]
        try:
            needed=['source:'+caps['source_group']]
            if browser:needed.append('browser')
            else:
                for slot in ('http:0','http:1'):
                    if client.travel('acquire_resource',dict(lease,resource=slot))['acquired']:resources.append(slot);break
                if not resources:return {'provider_id':pid,'status':'budget_exhausted','reason':'http_slots_busy','offers':[]}
            for resource in needed:
                if not client.travel('acquire_resource',dict(lease,resource=resource))['acquired']:
                    return {'provider_id':pid,'status':'budget_exhausted','reason':'resource_busy','offers':[]}
                resources.append(resource)
            offers=[];runs=[];remaining=[]
            combinations=query['combinations']
            for index,combo in enumerate(combinations):
                left=deadline-time.monotonic()
                if left<=0:remaining=combinations[index:];break
                q=copy.deepcopy(query);q['combinations']=[combo]
                q['origin_airports']=[combo['origin']];q['destination_airports']=[combo['destination']];q['outbound_dates']=[combo['outbound']];q['return_dates']=[combo['return_date']] if combo['return_date'] else []
                timeout=min(deps.browser_timeout if browser else deps.provider_timeout,left)
                ctx=ProviderContext(timeout_s=timeout,market=query['market'])
                result=None
                for attempt in range(2):
                    try:result=await asyncio.wait_for(p.search(q,ctx),timeout=timeout)
                    except asyncio.TimeoutError:result={'status':'timeout','offers':[]}
                    except asyncio.CancelledError:raise
                    except Exception as exc:result={'status':'parse_error','reason':type(exc).__name__,'offers':[]}
                    if result['status'] not in ('timeout','rate_limited') or attempt==1:break
                    retry=result.get('retry_after_s',0)
                    if time.monotonic()+retry+timeout>=deadline:break
                    if retry:await asyncio.sleep(retry)
                runs.append(dict(combination=combo,status=result['status'],reason=result.get('reason')))
                offers.extend(result.get('offers',[]))
            states=[r['status'] for r in runs]
            status='success' if offers else ('budget_exhausted' if remaining else (states[0] if states and len(set(states))==1 else 'access_unavailable'))
            return {'provider_id':pid,'status':status,'offers':offers,'source_group':caps['source_group'],'elapsed_ms':int((time.monotonic()-start)*1000),
                    'reason':next((r.get('reason') for r in runs if r.get('reason')),None),'combinations':runs,'unsearched_combinations':remaining,
                    'provider_version':caps.get('dependency') or pid+'-2026-09-27'}
        finally:
            for resource in resources:client.travel('release_resource',dict(lease,resource=resource))
    try:
        # Fixed pairs avoid unbounded task creation; browser sources run separately for global slot.
        recovered=client.travel('read_comparison',{'comparison_id':cid})
        completed={s['provider_id'] for s in recovered['coverage']['sources'] if s['status'] in ('success','no_inventory','filtered_out')}
        scope=[p for p in query['provider_scope'] if p not in completed];index=0
        while index<len(scope):
            pid=scope[index];batch=[pid];index+=1
            first=providers.get(pid); first_browser=first and first.capabilities().get('access_mode')=='public_browser'
            if not first_browser and index<len(scope):
                nxt=providers.get(scope[index])
                if first and nxt and nxt.capabilities().get('access_mode')!='public_browser' and nxt.capabilities()['source_group']!=first.capabilities()['source_group']:
                    batch.append(scope[index]);index+=1
            tasks=[asyncio.create_task(run_source(p)) for p in batch]
            try:
                for future in asyncio.as_completed(tasks):
                    result=await future
                    # Keep per-combination evidence instead of hiding mixed failure under success.
                    response=client.travel('record_provider_result',dict(lease,expected_revision=revision,**result));revision=response['revision']
            finally:
                for task in tasks:
                    if not task.done():task.cancel()
                await asyncio.gather(*tasks,return_exceptions=True)
        client.travel('finish_job',dict(lease,expected_revision=revision))
    except asyncio.CancelledError:
        # Lease expiry permits recovery; all child processes/resources closed in finally above.
        raise
    return client.travel('read_comparison',{'comparison_id':cid})
