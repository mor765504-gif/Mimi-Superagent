"""Bounded deterministic subset search. Unknown rules remain conditional.

No optimiser invents eligibility, rounding, stacking or application order.
"""
from decimal import Decimal,ROUND_FLOOR,ROUND_HALF_UP,ROUND_CEILING
from itertools import combinations
from datetime import datetime,timezone
from .contracts import validate_offer,instant,require,integer

ROUNDINGS={'floor':ROUND_FLOOR,'half_up':ROUND_HALF_UP,'ceil':ROUND_CEILING}

def _relations(a,b):
    relations=[x for r,other in ((a,b),(b,a)) for x in r.get('stack_relations',[]) if x['other_rule_id']==other['rule_id']]
    if any(x['relation']=='deny' for x in relations): return 'deny'
    if any(x['relation']=='allow' and x.get('evidence_ref') for x in relations) and not any(x['relation']=='unknown' for x in relations): return 'allow'
    return 'unknown'

def _ordered(rules):
    """Accept ambiguous topological orders only for proven commuting fixed rules."""
    edges={r['rule_id']:set() for r in rules}; byid={r['rule_id']:r for r in rules}
    for r in rules:
        for other in r.get('apply_before',[]):
            if other in edges: edges[other].add(r['rule_id'])
        for other in r.get('apply_after',[]):
            if other in edges: edges[r['rule_id']].add(other)
    result=[]
    while edges:
        ready=sorted(k for k,v in edges.items() if not v)
        if not ready: return None,'order_cycle'
        for a,b in combinations(ready,2):
            x,y=byid[a],byid[b]
            disjoint=set(x['eligible_charge_components']).isdisjoint(y['eligible_charge_components'])
            fixed=all(r['benefit_type'] in ('instant_fixed','cashback') and r.get('threshold_basis','').endswith('before_discounts') for r in (x,y))
            # Disjoint writes still conflict with reads of the whole discounted order.
            reads_order=any(r.get('threshold_basis')=='order_total_after_discounts' and r.get('minimum_spend_minor',0)>0 for r in (x,y))
            if reads_order or (not disjoint and not fixed): return None,'application_order_unknown'
        k=ready[0];result.append(byid[k]);del edges[k]
        for deps in edges.values(): deps.discard(k)
    return result,None

def _evaluate(o,rules):
    original={k.removesuffix('_minor'):v for k,v in o['charges'].items()}
    components=dict(original); uses={}; instant_discount=0; cashback=0; incremental=0
    for r in rules:
        eligible=r['eligible_charge_components']; base=sum(components.get(k,0) or 0 for k in eligible)
        threshold=r.get('threshold_basis','base_fare_before_discounts')
        basis=original if threshold.endswith('before_discounts') else components
        if threshold.startswith('base_fare'): spend=basis.get('base_fare')
        elif threshold.startswith('eligible_components'): spend=sum(basis.get(k,0) or 0 for k in eligible)
        elif threshold.startswith('order_total'): spend=sum(v or 0 for v in basis.values())
        else: return None,'threshold_basis_unknown'
        if spend is None: return None,'threshold_amount_unknown'
        if spend<r.get('minimum_spend_minor',0): return None,'threshold_not_met'
        scope=r.get('application_scope','order'); count=1
        if scope=='traveler': count=min(o['traveler_count'],r.get('remaining_uses',0),r.get('eligible_travelers',0))
        elif scope=='segment': count=min(len(o['segments']),r.get('remaining_uses',0),r.get('eligible_segments',0))
        elif scope!='order': return None,'scope_unknown'
        if count<=0: return None,'eligibility_scope_unknown'
        if r['benefit_type']=='instant_percent':
            percent=Decimal(r['percent']);require(percent.is_finite() and 0<=percent<=100,'invalid_percent')
            value=int((Decimal(base)*percent/100).quantize(Decimal('1'),rounding=ROUNDINGS[r['rounding']]))
        else: value=r.get('amount_minor',0)*count
        if r.get('max_discount_minor') is not None: value=min(value,r['max_discount_minor']*count)
        value=min(value,base)
        uses[r['rule_id']]=count
        incremental+=r.get('incremental_cost_minor',0)
        if r['benefit_type']=='cashback': cashback+=value;continue
        if r['benefit_type'] not in ('instant_fixed','instant_percent'): continue
        instant_discount+=value; remaining=value
        # Multi-component allocation needs explicit evidence; single component is exact.
        for k in eligible:
            take=min(components.get(k,0) or 0,remaining); components[k]-=take;remaining-=take
    known=o['known_total_minor']-instant_discount
    cash=known if o['amount_completeness']=='complete' else None
    return dict(cash_due_now_estimate=cash,known_total_minor=known,instant_discount_total=instant_discount,
                post_purchase_benefit_estimate=cashback,incremental_eligibility_cost=incremental,
                effective_cost_estimate=cash-cashback+incremental if cash is not None else None,
                selected_rule_versions=[{'rule_id':r['rule_id'],'version':r['version']} for r in rules],uses=uses),None

def _conditional_scenarios(o,candidates,policy):
    """Bounded hypothesis estimates, never inputs to the confirmed optimiser."""
    allowed={'eligibility_unknown','eligibility_unverified','quota_unknown','claim_required','uses_unknown',
             'membership_unverified','student_status_unverified','new_user_unverified','payment_method_unverified',
             'app_confirmation_required','channel_confirmation_required','same_price_on_required_channel',
             'stack_relation_unknown','market_unverified'}
    usable=[]
    if o['amount_completeness']!='complete': return [],0,False
    for r,unknown in candidates:
        if set(unknown)-allowed or not r.get('evidence_ref') or not r.get('expires_at'):continue
        scope=r.get('application_scope','order')
        # No provider supplies per-unit charge allocation yet. Do not infer it
        # even for a fixed coupon whose unit benefit could exceed that unit's fare.
        if scope!='order':continue
        if type(r.get('minimum_spend_minor',0)) is not int or type(r.get('incremental_cost_minor',0)) is not int:continue
        if r.get('threshold_basis') not in ('base_fare_before_discounts','base_fare_after_discounts','eligible_components_before_discounts','eligible_components_after_discounts','order_total_before_discounts','order_total_after_discounts'):continue
        if r.get('benefit_type')=='instant_percent':
            try: percent=Decimal(r.get('percent','NaN'))
            except Exception:continue
            if not percent.is_finite() or not 0<=percent<=100 or r.get('rounding') not in ROUNDINGS:continue
        elif r.get('benefit_type') not in ('instant_fixed','cashback') or type(r.get('amount_minor')) is not int:continue
        if not r.get('eligible_charge_components') or any(o['charges'].get(k+'_minor') is None for k in r['eligible_charge_components']):continue
        usable.append((r,unknown))
    if not any(unknown for _,unknown in usable):return [],0,False
    limit=max(0,min(policy.get('max_conditional_combinations',256),1024));checked=0;truncated=False;scenarios=[]
    for size in range(1,len(usable)+1):
        for subset in combinations(usable,size):
            if checked>=limit:truncated=True;break
            checked+=1
            if not any(unknown for _,unknown in subset):continue
            rules=[r for r,_ in subset]
            if len({r.get('payment_method') for r in rules if r.get('payment_method')})>1:continue
            if size>1 and (any('stack_relation_unknown' in u for _,u in subset) or any(_relations(a,b)!='allow' for a,b in combinations(rules,2))):continue
            ordered,error=_ordered(rules)
            if error:continue
            result,error=_evaluate(o,ordered)
            if error:continue
            assumptions=[dict(rule_id=r['rule_id'],version=r['version'],condition=u,required_channel=r.get('channel')) for r,unknown in subset for u in sorted(set(unknown))]
            if size==1 and 'stack_relation_unknown' in subset[0][1]:
                assumptions.append(dict(rule_id=rules[0]['rule_id'],version=rules[0]['version'],condition='standalone_no_other_promotions'))
            scenarios.append(dict(result,assumptions=assumptions,label='待确认条件估算',notification_kind='conditional_opportunity',confirmed=False))
        if truncated:break
    scenarios.sort(key=lambda p:(p['cash_due_now_estimate'],p['effective_cost_estimate'],str(p['selected_rule_versions'])))
    return scenarios[:12],checked,truncated or len(scenarios)>12

def price_offer(offer,promotions,entitlements,policy):
    o=validate_offer(offer);now=policy.get('now') or datetime.now(timezone.utc)
    rules=[];conditional=[];excluded=[];seen=set();scenario_candidates=[]
    for raw in sorted(promotions,key=lambda r:(r['rule_id'],r['version'])):
        r=dict(raw);rid=r['rule_id'];reason=None
        require((rid,r['version']) not in seen,'duplicate_rule_version');seen.add((rid,r['version']))
        for k in ('amount_minor','max_discount_minor','minimum_spend_minor','remaining_uses','incremental_cost_minor'):
            if r.get(k) is not None: integer(r[k],k)
        if r.get('currency')!=o['currency']: reason='currency_mismatch'
        for k in ('market','seller'):
            if r.get(k) and r[k]!=o.get(k): reason=k+'_mismatch'
        if r.get('provider') and r['provider']!=o['provider_id']: reason='provider_mismatch'
        if r.get('fare_brands') and o.get('fare_brand') not in r['fare_brands']: reason='fare_brand_mismatch'
        if r.get('airlines') and not all(s.get('operating_carrier') in r['airlines'] for s in o['segments']): reason='airline_mismatch'
        if r.get('routes') and [o['segments'][0]['origin'],o['segments'][-1]['destination']] not in r['routes']: reason='route_mismatch'
        window=r.get('travel_window') or {}
        if window and not all(window['start']<=s['departure_at'][:10]<=window['end'] for s in o['segments']): reason='travel_window_mismatch'
        window=r.get('booking_window') or {}
        if window and not instant(window['start'])<=now<=instant(window['end']): reason='booking_window_mismatch'
        if r.get('expires_at') and instant(r['expires_at'])<=now: reason='expired'
        if rid in o.get('already_applied_rule_ids',[]): reason='already_applied'
        if r.get('eligibility_status')=='ineligible': reason='ineligible'
        if reason: excluded.append({'rule_id':rid,'reason':reason});continue
        unknown=list(r.get('unresolved_conditions',[]))
        if r.get('channel') and r['channel']!=o.get('channel'):unknown.extend(['channel_confirmation_required','same_price_on_required_channel'])
        if not r.get('evidence_ref'): unknown.append('evidence_missing')
        if not r.get('expires_at'): unknown.append('expiry_unknown')
        if r.get('eligibility_status')!='confirmed': unknown.append('eligibility_unknown')
        if r.get('quota_status')!='available': unknown.append('quota_unknown')
        if not r.get('claimed',False) or r.get('enrollment_required'): unknown.append('claim_required')
        if (r.get('remaining_uses') or 0)<1: unknown.append('uses_unknown')
        for k in ('membership','student_status','new_user'):
            if r.get(k) and entitlements.get(k)!=r[k]: unknown.append(k+'_unverified')
        if r.get('payment_method') and entitlements.get('payment_method')!=r['payment_method']: unknown.append('payment_method_unverified')
        if r.get('application_scope','order') in ('traveler','segment'):
            count_key='eligible_travelers' if r['application_scope']=='traveler' else 'eligible_segments'
            if type(r.get(count_key)) is not int or r[count_key]<1: unknown.append('eligibility_scope_unknown')
            # Aggregate order amounts cannot establish each eligible unit's spend,
            # percent basis or cap. Current providers do not supply unit allocations.
            if r['benefit_type']=='instant_percent' or r.get('minimum_spend_minor',0)>0 or r.get('max_discount_minor') is not None:
                unknown.append('scope_charge_allocation_unknown')
        if r['benefit_type']=='instant_percent' and r.get('rounding') not in ROUNDINGS: unknown.append('rounding_unknown')
        if len(r.get('eligible_charge_components',[]))!=1 and not r.get('allocation_order_evidence'): unknown.append('component_allocation_unknown')
        if any(o['charges'].get(k+'_minor') is None for k in r.get('eligible_charge_components',[])): unknown.append('charge_basis_unknown')
        if r['benefit_type'] in ('points','benefit'): unknown.append('non_cash_benefit_unvalued')
        scenario_candidates.append((r,sorted(set(unknown))))
        if unknown: conditional.append({'rule_ids':[rid],'conditions':sorted(set(unknown))});continue
        rules.append(r)
    baseline,_=_evaluate(o,[]);results=[baseline];checked=0;truncated=False
    limit=policy.get('max_combinations',1<<18); exact_threshold=policy.get('exact_rule_limit',18)
    for size in range(1,len(rules)+1):
        for subset in combinations(rules,size):
            if checked>=limit: truncated=True;break
            checked+=1;reason=None
            methods={r.get('payment_method') for r in subset if r.get('payment_method')}
            if len(methods)>1: continue
            for a,b in combinations(subset,2):
                rel=_relations(a,b)
                if rel=='deny': reason='incompatible';break
                if rel=='unknown': reason='stack_relation_unknown'
            if reason=='incompatible': continue
            ordered,order_reason=_ordered(subset)
            if reason or order_reason:
                if len(conditional)<100: conditional.append({'rule_ids':[r['rule_id'] for r in subset],'conditions':[reason or order_reason]})
                continue
            result,error=_evaluate(o,ordered)
            if result: results.append(result)
            elif error!='threshold_not_met': conditional.append({'rule_ids':[r['rule_id'] for r in subset],'conditions':[error]})
        if truncated: break
    def key(r,field): return (r[field] if r[field] is not None else float('inf'),r['incremental_eligibility_cost'],r['effective_cost_estimate'] if r['effective_cost_estimate'] is not None else float('inf'),len(r['uses']),str(r['selected_rule_versions']))
    cash=min(results,key=lambda r:key(r,'cash_due_now_estimate'))
    effective=min(results,key=lambda r:key(r,'effective_cost_estimate'))
    # Both optima are returned; required new purchases must never disappear.
    selected=cash
    scenarios,scenario_checked,scenario_truncated=_conditional_scenarios(o,scenario_candidates,policy)
    return dict(selected,cash_best=cash,effective_best=effective,baseline=baseline,conditional=conditional,excluded=excluded,conditional_scenarios=scenarios,
                conditional_checked_combinations=scenario_checked,conditional_search_truncated=scenario_truncated,
                optimality='not_proven' if truncated or len(rules)>exact_threshold else 'proven_within_known_rules',
                checked_combinations=checked,eligible_rule_count=len(rules),scope='confirmed_rules_with_evidenced_application_semantics')
