"""Oneshot worker. No active watches => no network/model calls."""
import argparse
import asyncio
import json
import os
from datetime import datetime,timezone
from assisthub_core.core_protocol import CoreClient
from assisthub_core.travel.contracts import normalize_query,QueryContext
from .orchestrator import run_comparison,WorkerDeps
from .providers.registry import registry
from .providers.base import ProviderContext
from .delivery import deliver, reconcile_outbox

def lark_from_env():
    if os.environ.get('FRUGAL_NOTIFY_DELIVERY_ENABLED',os.environ.get('FRUGAL_LARK_DELIVERY_ENABLED'))!='true':return None
    from adapters.notify.factory import get_notifier
    return get_notifier(source='flight_compare')

async def run_due(max_jobs=1,client=None,providers=None,lark=None):
    client=client or CoreClient(os.environ['ASSISTHUB_CORE_SOCKET'])
    if lark:
        from adapters.notify.factory import as_notifier
        lark=as_notifier(lark)
        reconcile_outbox(client,lark)
    comparisons=client.travel('due_watches',{'max_jobs':max_jobs})
    # Also recover a queued/expired job left by an earlier invocation.
    recover=client.travel('pending_comparisons',{'max_jobs':max_jobs})
    byid={c['comparison_id']:c for c in comparisons+recover};out=[]
    for comparison in list(byid.values())[:max_jobs]:
        if comparison.get('job_operation')=='verify':
            from .mcp_server import FlightTools
            result=await FlightTools(client,providers).verify(comparison['job_arguments'])
            out.append(result);continue
        result=await run_comparison(comparison,WorkerDeps(client,providers));out.append(result)
        if result.get('watch_id') and lark and result['status'] not in ('queued','running'):
            for offer in result.get('offers',[]):
                candidate=client.travel('watch_candidate',{'watch_id':result['watch_id'],'watch_version':result['watch_version'],'offer':offer,'comparison_id':result['comparison_id']})
                if candidate.get('notify'):
                    result['delivery']=deliver(client,lark,result,candidate);break
    return out

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--due',action='store_true');parser.add_argument('--max-jobs',type=int,default=1)
    parser.add_argument('--live-probe',choices=list(registry()));parser.add_argument('--query-json');parser.add_argument('--comparison-id')
    args=parser.parse_args()
    if args.live_probe:
        if not args.query_json:parser.error('--query-json required')
        raw=json.loads(args.query_json);query=normalize_query(raw,QueryContext(datetime.now(timezone.utc)));p=registry()[args.live_probe]
        # Explicit diagnostic opt-in, does not change catalog lifecycle or write Core.
        result=asyncio.run(p.search(query,ProviderContext(timeout_s=45,probe=True)))
        print(json.dumps({'provider':args.live_probe,'query':query,'observed_at':datetime.now(timezone.utc).isoformat(),'result':result},ensure_ascii=False));return
    client=CoreClient(os.environ['ASSISTHUB_CORE_SOCKET'])
    if args.due:result=asyncio.run(run_due(args.max_jobs,client,lark=lark_from_env()))
    elif args.comparison_id:result=asyncio.run(run_comparison({'comparison_id':args.comparison_id},WorkerDeps(client)))
    else:parser.error('choose --due, --comparison-id, or --live-probe')
    print(json.dumps(result,ensure_ascii=False))
if __name__=='__main__':main()
