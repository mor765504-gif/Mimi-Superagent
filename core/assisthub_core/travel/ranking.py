"""Hard constraints before price. Unknown facts are a separate review tier."""
from datetime import datetime,timezone
from zoneinfo import ZoneInfo
from .contracts import freshness,instant
from .pricing import price_offer

def itinerary_key(o):
    return tuple((s.get('operating_carrier'),s.get('operating_flight_id') or ('unverified:'+o.get('offer_id','')),s['origin'],s['destination'],s['departure_at']) for s in o['segments'])

def constraint_failures(o,q):
    failed=[];unknown=[];segments=o['segments'];out=[s for s in segments if s.get('leg','outbound')=='outbound'];ret=[s for s in segments if s.get('leg')=='return']
    trip='round_trip' if q.get('return_dates') else 'one_way'
    if not o.get('market') or o['market']=='unknown': unknown.append('sales_market')
    elif o['market']!=q.get('market'): failed.append('sales_market')
    if o.get('channel') not in ('web','app'): unknown.append('sales_channel')
    elif o['channel']!=q.get('sales_channel','web'): failed.append('sales_channel')
    if o.get('trip_type')!=trip: failed.append('trip_type')
    if out[0]['origin'] not in q['origin_airports'] or out[-1]['destination'] not in q['destination_airports']: failed.append('airports')
    if out[0]['departure_at'][:10] not in q['outbound_dates']: failed.append('outbound_dates')
    if trip=='round_trip' and (not ret or ret[0]['departure_at'][:10] not in q['return_dates']): failed.append('return_dates')
    expected={'adults':q.get('adults',1),'children_ages':q.get('children_ages',[]),'infants':q.get('infants',0)}
    if not o.get('passengers'): unknown.append('passengers')
    elif any(o['passengers'].get(k)!=v for k,v in expected.items()): failed.append('passengers')
    if o.get('cabin') is None: unknown.append('cabin')
    elif o['cabin']!=q.get('cabin','economy'): failed.append('cabin')
    if o.get('stops',max(len(out)-1,len(ret)-1,0))>q.get('max_stops',2): failed.append('max_stops')
    if o.get('self_transfer') and not q.get('allow_self_transfer',False): failed.append('self_transfer')
    if o.get('hidden_city'): failed.append('hidden_city')
    for k,v in q.get('baggage_required',{}).items():
        if k=='applies_to': continue
        actual=o.get('baggage',{}).get(k)
        if actual is None: unknown.append('baggage')
        elif actual<v: failed.append('baggage')
        if o.get('baggage',{}).get('applies_to')!='all_segments': unknown.append('baggage_segments')
    for name,field in (('departure_windows','departure_at'),('arrival_windows','arrival_at')):
        for w in q.get(name,[]):
            for s in segments:
                if w.get('airport') and w['airport']!=s['origin' if field=='departure_at' else 'destination']: continue
                local=instant(s[field]).astimezone(ZoneInfo(w['timezone'])).strftime('%H:%M')
                valid=w['start']<=local<=w['end'] if w['start']<=w['end'] else local>=w['start'] or local<=w['end']
                if not valid: failed.append(name)
    return sorted(set(failed)),sorted(set(unknown))

def rank_offers(offers,query,policy):
    now=policy.get('now') or datetime.now(timezone.utc)
    result={'eligible':[],'conditional':[],'alternatives':[],'historical':[],'currencies':[]}
    for raw in offers:
        o=dict(raw); failed,unknown=constraint_failures(o,query)
        o['constraint_failures']=failed;o['missing_constraints']=unknown
        if failed: result['alternatives'].append(o);continue
        o['freshness']=freshness(o,now)
        if o['freshness']['status']!='fresh':result['historical'].append(o);continue
        pricing=price_offer(o,policy.get('promotions',[]),policy.get('entitlements',{}),policy)
        plan='effective_best' if query.get('sort_mode')=='effective_cost' else 'cash_best'
        pricing=dict(pricing,**pricing[plan])
        o['pricing']=pricing;o['cash_due_now_estimate']=pricing['cash_due_now_estimate'];o['effective_cost_estimate']=pricing['effective_cost_estimate']
        tier='conditional' if unknown or pricing['cash_due_now_estimate'] is None or o.get('eligibility')!='confirmed' else 'eligible'
        if query.get('budget') is not None and o['currency']==query.get('preferred_currency','CNY') and pricing['cash_due_now_estimate'] is not None and pricing['cash_due_now_estimate']>query['budget']:
            tier='alternatives';o['constraint_failures'].append('budget')
        result[tier].append(o)
    result['currencies']=sorted({o['currency'] for o in offers})
    field='effective_cost_estimate' if query.get('sort_mode')=='effective_cost' else 'cash_due_now_estimate'
    for tier in ('eligible','conditional'):
        result[tier].sort(key=lambda o:(o['currency'],o.get('stops',len(o['segments'])-1) if query.get('sort_mode')=='convenience' else 0,o.get(field) if o.get(field) is not None else float('inf'),o.get('offer_id','')))
    return result
