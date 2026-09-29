"""Bounded MCP views. Complete snapshots remain in Core; no filesystem spill contract."""
import json

MAX_CHARS=14000

def bounded(value,depth=0):
    if isinstance(value,str):return value if len(value)<=240 else value[:240]+'…'
    if depth>=4 and isinstance(value,(dict,list)):return 'details_omitted'
    if isinstance(value,dict):return {k:bounded(v,depth+1) for k,v in list(value.items())[:30] if k not in ('raw_payload','evidence_ref','evidence','source_excerpt','booking_token')}
    if isinstance(value,list):return [bounded(v,depth+1) for v in value[:10]]
    return value

def select(data,keys):return {k:bounded(data[k]) for k in keys if k in data}

def offer_view(o):
    result=select(o,('offer_id','version','provider_id','seller','market','channel','currency','trip_type','cabin','fare_brand','fare_basis','passengers','traveler_count','segments','baggage','fare_rules','charges','display_price','quoted_total','checkout_observed_total','cash_due_now_estimate','effective_cost_estimate','amount_completeness','observation_stage','observed_at','freshness','eligibility','constraint_failures','missing_constraints','source_url','booking_url'))
    p=o.get('pricing',{})
    result['pricing']=select(p,('cash_best','effective_best','conditional_scenarios','unresolved_conditions','missing_conditions'))
    return result

def compact_comparison(data,args):
    view=args.get('view','summary');offset=args.get('offset',0);limit=args.get('limit',5 if view!='summary' else 3)
    if args.get('expected_revision') is not None and args['expected_revision']!=data.get('revision'):raise ValueError('comparison_revision_changed')
    offers=sorted(data.get('offers',[]),key=lambda o:o.get('offer_id',''))
    out=select(data,('comparison_id','revision','status','parsed_query','promotion_coverage','updated_at','expires_at','watch_id','watch_version','card_delivery','warnings','missing_inputs','comparison_status'))
    out.update(view=view,total_offers=len(offers),ranking_counts={k:len(v) for k,v in data.get('ranked',{}).items() if isinstance(v,list) and k!='currencies'})
    coverage=data.get('coverage',{});out['coverage']={k:v for k,v in coverage.items() if k!='sources'}
    out['coverage']['sources']=[select(s,('provider_id','status','reason','searched_at','elapsed_ms','source_group')) for s in coverage.get('sources',[])]
    out['scope_note']='coverage.sources is this comparison only; catalog probes are historical, not current query results.'
    field='offers';items=offers;formatter=offer_view
    if view=='history':field='history';items=data.get('history',[]);formatter=bounded
    elif view=='promotions':field='promotions';items=data.get('promotions',[]);formatter=bounded
    elif view=='sources':
        field='sources';items=data.get('sources',[]);formatter=bounded
    elif view=='coverage':items=[]
    if view=='summary':limit=min(limit,3)
    out[field]=[formatter(o) for o in items[offset:offset+limit]]
    def page():
        count=len(out[field]);out['page']={'offset':offset,'returned':count,'total':len(items),'next_offset':offset+count if offset+count<len(items) else None,'limit':limit}
        out['next_page']=dict(comparison_id=data.get('comparison_id'),view='offers' if view=='summary' else view,offset=offset+count,limit=limit,expected_revision=data.get('revision')) if out['page']['next_offset'] is not None else None
        if out['next_page'] is not None and data.get('revision') is None:
            out['next_page'].pop('expected_revision')
    page()
    while len(json.dumps(out,ensure_ascii=False))>MAX_CHARS and len(out[field])>1:
        out[field].pop();page()
    if len(json.dumps(out,ensure_ascii=False))>MAX_CHARS:
        # Explicit failure is preferable to an unreadable external artifact or partial JSON.
        raise ValueError('presentation_budget_exceeded')
    return out
