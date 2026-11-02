#!/usr/bin/env python3
"""Offline planning only. Does not call models or enforce billing limits."""
import argparse,json
from decimal import Decimal
from pathlib import Path
POLICY=json.loads(Path(__file__).with_name('compute_policy.proposed.json').read_text())
D=lambda x: Decimal(str(x))

def cost(model,input_tokens,output_tokens,cached_input_tokens=0,cache_write_tokens=0):
    if min(input_tokens,output_tokens,cached_input_tokens,cache_write_tokens)<0 or cached_input_tokens+cache_write_tokens>input_tokens:
        raise ValueError('Invalid token counts')
    if input_tokens>272000: raise ValueError('Long-context pricing is outside this calculator')
    r=POLICY['rates_per_million_tokens'][model]
    return ((D(input_tokens)-D(cached_input_tokens)-D(cache_write_tokens))*D(r['input'])+D(cache_write_tokens)*D(r['input'])*D('1.25')+D(cached_input_tokens)*D(r['cached_input'])+D(output_tokens)*D(r['output']))/D(1000000)

def scenario(windows,astra_per_day,days=30,terra_fraction=.30,sol_fraction=.03):
    luna_calls=D(windows)*D(days)
    terra_calls=luna_calls*D(terra_fraction)
    sol_calls=terra_calls*D(sol_fraction)
    astra_calls=D(astra_per_day)*D(days)
    rows=[]
    for model,calls,inp,out in [
       ('gpt-5.6-luna',luna_calls,3000,500),('gpt-5.6-terra',terra_calls,3000,500),
       ('gpt-5.6-sol',sol_calls,3000,500),('gpt-6-astra',astra_calls,8000,2000)]:
        rows.append({'model':model,'expected_calls':float(calls),'input_tokens_per_call':inp,
          'billable_output_tokens_per_call':out,'usd':float(calls*cost(model,inp,out)), 'all_input_cache_write_usd':float(calls*cost(model,inp,out,cache_write_tokens=inp))})
    return {'windows_per_day':windows,'astra_per_day':astra_per_day,'days':days,'models':rows,
      'estimated_usd':float(sum(D(x['usd']) for x in rows)),
      'estimated_all_input_cache_write_usd':float(sum(D(x['all_input_cache_write_usd']) for x in rows)),
      'assumptions':['Standard API rates; base assumes no cache hits/writes; separate upper scenario charges all input as cache writes',
       'Output includes billable reasoning tokens, not only visible answer tokens',
       '30% Terra escalation is a scenario assumption, not observed accuracy or routing',
       '3% Sol fallback is a planning reserve, not an observed failure rate',
       'Excludes tax, tools, VPS, database, subscriptions and relay markups',
       'No API call, automatic payment or budget enforcement occurs']}

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--windows-per-day',type=int,default=300)
    p.add_argument('--astra-per-day',type=int,default=3)
    p.add_argument('--days',type=int,default=30)
    a=p.parse_args()
    if min(a.windows_per_day,a.astra_per_day,a.days)<0:p.error('Counts must be nonnegative')
    print(json.dumps(scenario(a.windows_per_day,a.astra_per_day,a.days),ensure_ascii=False,indent=2))
