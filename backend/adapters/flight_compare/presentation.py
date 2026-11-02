"""Bounded MCP views. Complete snapshots remain in Core; no filesystem spill contract.

Hermes spills an MCP result over 50k chars to a file the frugal profile cannot read, and caps a
turn at 200k, so every view stays under MAX_CHARS and offers travel as one compact row each.
Core ranks by cash due now; while that is unknown for every offer the tier order is just
offer_id, so rows are ordered by display price within a tier and labelled as such. Foreign
fares are shown and ordered in CNY at the Bank of China selling rate when one was fetched; the
original amount stays on the row, and without a rate the fare stays in its own currency."""
import json
from .fx import describe,to_cny_minor

MAX_CHARS=15000
SUMMARY_ROWS=10
DEFAULT_LIMIT=15
TIER_ORDER=('eligible','conditional','alternatives')
DROP_KEYS=('raw_payload','evidence_ref','evidence','source_excerpt','booking_token')
PRICE_NOTE=('fare = display price on the source page; taxes, baggage, seller and payment fees are not confirmed unless cash_due_now is set. '
            'Foreign fares are converted to CNY at the Bank of China rate listed in fx (fare_original keeps the source amount); '
            'that is an estimate, not what the card issuer will charge.')

def bounded(value,depth=0):
    if isinstance(value,str):return value if len(value)<=240 else value[:240]+'…'
    if depth>=4 and isinstance(value,(dict,list)):return 'details_omitted'
    if isinstance(value,dict):return {k:bounded(v,depth+1) for k,v in list(value.items())[:30] if k not in DROP_KEYS}
    if isinstance(value,list):return [bounded(v,depth+1) for v in value[:10]]
    return value

def select(data,keys):return {k:bounded(data[k]) for k in keys if k in data}

def fmt(currency,minor,unit=2):return '%s %s'%(currency,f"{minor/10**unit:g}")

def cny_minor(o,field,fx):
    """Amount in CNY minor units, or None when unknown or no rate for its currency."""
    amount,cur,unit=o.get(field),o.get('currency'),o.get('currency_minor_unit',2)
    if amount is None:return None
    if cur=='CNY':return round(amount*100/10**unit)
    rate=(fx or {}).get(cur)
    return to_cny_minor(amount,unit,rate) if rate else None

def money(o,field,fx):
    amount=o.get(field)
    if amount is None:return None,None
    cny=cny_minor(o,field,fx);original=fmt(o.get('currency'),amount,o.get('currency_minor_unit',2))
    if o.get('currency')=='CNY':return original,None
    return (fmt('CNY',cny),original) if cny is not None else (original,None)

def offer_row(o,tier,rank,fx=None):
    segs=o.get('segments') or []
    row={'rank':rank,'offer_id':o.get('offer_id'),'tier':tier,'provider':o.get('provider_id'),
         'flights':'+'.join(s.get('marketing_flight_id') or '?' for s in segs),
         'route':'-'.join([segs[0].get('origin')]+[s.get('destination') for s in segs]) if segs else None,
         'depart':(segs[0].get('departure_at') or '')[5:16].replace('T',' ') if segs else None,
         'arrive':(segs[-1].get('arrival_at') or '')[5:16].replace('T',' ') if segs else None,
         'stops':o.get('stops'),'completeness':o.get('amount_completeness'),'unverified':o.get('required_user_action')}
    row['fare'],original=money(o,'display_price',fx)
    if original:row['fare_original']=original
    row['cash_due_now'],due_original=money(o,'cash_due_now_estimate',fx)
    if due_original:row['cash_due_now_original']=due_original
    for k in ('constraint_failures','missing_constraints'):
        if o.get(k):row[k]=o[k]
    if (o.get('freshness') or {}).get('status') not in (None,'fresh'):row['freshness']=o['freshness']['status']
    return row

def ordered_offers(data,fx=None):
    """(tier, offer) in reading order, compared in CNY. Falls back to raw offers when Core sent no tiers."""
    ranked=data.get('ranked') or {}
    def key(o):
        due,fare=cny_minor(o,'cash_due_now_estimate',fx),cny_minor(o,'display_price',fx)
        comparable=o.get('currency')=='CNY' or o.get('currency') in (fx or {})
        return (not comparable,due is None,due or 0,fare is None,fare or 0,o.get('currency') or '',o.get('display_price') or 0,o.get('offer_id',''))
    out=[];seen=set()
    for tier in TIER_ORDER:
        for o in sorted((x for x in ranked.get(tier) or [] if isinstance(x,dict)),key=key):
            out.append((tier,o));seen.add(o.get('offer_id'))
    for o in sorted((x for x in data.get('offers',[]) if x.get('offer_id') not in seen),key=key):
        out.append(('unranked',o))
    return out

def offer_view(o):
    result=select(o,('offer_id','version','provider_id','seller','market','channel','currency','trip_type','cabin','fare_brand','fare_basis','passengers','traveler_count','segments','baggage','fare_rules','charges','display_price','quoted_total','checkout_observed_total','cash_due_now_estimate','effective_cost_estimate','amount_completeness','required_user_action','observation_stage','observed_at','freshness','eligibility','constraint_failures','missing_constraints','source_url','booking_url'))
    p=o.get('pricing',{})
    result['pricing']=select(p,('cash_best','effective_best','conditional_scenarios','unresolved_conditions','missing_conditions'))
    return result

def promotion_row(p):
    return select(p,('campaign_id','benefit_type','currency','amount_minor','max_discount_minor','minimum_spend_minor','eligibility_status','claimed','expires_at','application_scope'))

def compact_comparison(data,args,fx=None):
    view=args.get('view','summary');offset=args.get('offset',0)
    if args.get('expected_revision') is not None and args['expected_revision']!=data.get('revision'):raise ValueError('comparison_revision_changed')
    rows=ordered_offers(data,fx)
    out=select(data,('comparison_id','revision','status','parsed_query','updated_at','expires_at','watch_id','watch_version','card_delivery','warnings','missing_inputs','comparison_status'))
    out.update(view=view,total_offers=len(rows),price_note=PRICE_NOTE,
               tier_counts={t:sum(1 for x,_ in rows if x==t) for t in TIER_ORDER+('unranked',) if any(x==t for x,_ in rows)},
               currencies=(data.get('ranked') or {}).get('currencies') or sorted({o.get('currency') for _,o in rows}))
    foreign=sorted({o.get('currency') for _,o in rows if o.get('currency') not in (None,'CNY')})
    if foreign:
        out['fx']=[describe(c,fx[c]) for c in foreign if c in (fx or {})]
        missing=[c for c in foreign if c not in (fx or {})]
        if missing:out['fx_missing']={'currencies':missing,'note':'no Bank of China rate fetched; these fares stay in their own currency and sort after CNY-comparable ones'}
    coverage=data.get('coverage',{});out['coverage']={k:v for k,v in coverage.items() if k!='sources'}
    out['coverage']['sources']=[select(s,('provider_id','status','reason','searched_at','elapsed_ms','source_group')) for s in coverage.get('sources',[])]
    out['scope_note']='coverage.sources is this comparison only; catalog probes are historical, not current query results.'
    if 'promotion_coverage' in data:out['promotion_coverage']=bounded(data['promotion_coverage'])
    field,items,formatter,limit='offers',[],None,args.get('limit',DEFAULT_LIMIT)
    if view in ('summary','offers'):
        items=list(enumerate(rows));formatter=lambda x:offer_row(x[1][1],x[1][0],x[0]+1,fx)
        if view=='summary':limit,offset=SUMMARY_ROWS,0
        out['promotions']=[promotion_row(p) for p in data.get('promotions',[])[:5]]
    elif view=='offer':
        match=[o for _,o in rows if o.get('offer_id')==args.get('offer_id')]
        if not match:raise ValueError('offer_not_found')
        out['offer']=offer_view(match[0])
    elif view=='history':field='history';items=data.get('history',[]);formatter=bounded
    elif view=='promotions':field='promotions';items=data.get('promotions',[]);formatter=promotion_row
    elif view=='sources':
        # Full catalog, not a claim all entries were queried. Historic facts stay separate.
        field='sources';items=data.get('sources',[]);formatter=lambda x:x
    if formatter:
        out[field]=[formatter(x) for x in items[offset:offset+limit]]
        def page():
            count=len(out[field]);nxt=offset+count if offset+count<len(items) else None
            out['page']={'offset':offset,'returned':count,'total':len(items),'next_offset':nxt,'limit':limit}
            nxt_args=dict(comparison_id=data.get('comparison_id'),view='offers' if view=='summary' else view,offset=nxt,limit=DEFAULT_LIMIT if view=='summary' else limit,expected_revision=data.get('revision'))
            out['next_page']={k:v for k,v in nxt_args.items() if v is not None} if nxt is not None else None
        page()
        while len(json.dumps(out,ensure_ascii=False))>MAX_CHARS and len(out[field])>1:
            out[field].pop();page()
    if len(json.dumps(out,ensure_ascii=False))>MAX_CHARS:
        # Explicit failure is preferable to an unreadable external artifact or partial JSON.
        raise ValueError('presentation_budget_exceeded')
    return out
