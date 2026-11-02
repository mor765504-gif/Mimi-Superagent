"""JSON-compatible domain contracts; money is always integer minor units."""
import copy
import json
from pathlib import Path
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from itertools import product
from zoneinfo import ZoneInfo
from ..contracts import ContractError

class TravelError(ContractError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)

def require(condition, code):
    if not condition: raise TravelError(code)

def instant(value):
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        require(dt.tzinfo is not None and dt.utcoffset() is not None, 'timezone_required')
        return dt
    except (ValueError, AttributeError, TypeError): raise TravelError('invalid_time') from None

def integer(value, name, minimum=0):
    require(type(value) is int and value >= minimum, 'invalid_' + name)
    return value

CURRENCY_DIGITS = {'CNY':2,'HKD':2,'USD':2,'EUR':2,'GBP':2,'SGD':2,'AUD':2,'MYR':2,'THB':2,'JPY':0,'KRW':0,'TWD':2,'VND':0,'IDR':2,'INR':2}
def minor_units(value, currency):
    require(currency in CURRENCY_DIGITS, 'unsupported_currency')
    require(isinstance(value, (str, int, Decimal)) and not isinstance(value, bool), 'money_float_forbidden')
    try:
        d=Decimal(value) * (10 ** CURRENCY_DIGITS[currency])
        require(d.is_finite() and d >= 0 and d == d.to_integral_value(), 'invalid_money_precision')
        return int(d)
    except InvalidOperation: raise TravelError('invalid_money') from None

@dataclass(frozen=True)
class QueryContext:
    received_at: datetime
    user_timezone: str = 'Asia/Shanghai'

# Explicit small catalog; unlisted city names ask for IATA instead of guessing.
CITIES={'深圳':['SZX'],'香港':['HKG'],'首尔':['ICN','GMP'],'北京':['PEK','PKX'],'上海':['PVG','SHA']}
AIRPORT_ZONES={'SZX':'Asia/Shanghai','HKG':'Asia/Hong_Kong','ICN':'Asia/Seoul','GMP':'Asia/Seoul',
               'PEK':'Asia/Shanghai','PKX':'Asia/Shanghai','PVG':'Asia/Shanghai','SHA':'Asia/Shanghai',
               'LHR':'Europe/London','JFK':'America/New_York','LAX':'America/Los_Angeles','SIN':'Asia/Singapore'}

# IATA -> IANA extracted from airportsdata==20260905, MIT; see AIRPORT_DATA_LICENSE.txt.
AIRPORT_ZONES.update(json.loads((Path(__file__).with_name('airport_timezones.json')).read_text()))

def normalize_query(raw, context):
    require(isinstance(raw,dict),'invalid_query')
    q=copy.deepcopy(raw)
    q.setdefault('user_timezone',context.user_timezone)
    try: zone=ZoneInfo(q['user_timezone'])
    except (KeyError,ValueError): raise TravelError('invalid_timezone') from None
    today=context.received_at.astimezone(zone).date()
    for key in ('origin_airports','destination_airports'):
        values=q.get(key)
        require(isinstance(values,list) and 0<len(values)<=20,'missing_'+key)
        expanded=[]
        for value in values:
            require(isinstance(value,str),'invalid_airport')
            for airport in CITIES.get(value,[value.upper()]):
                require(re.fullmatch('[A-Z]{3}',airport) is not None,'unknown_airport_or_city')
                if airport not in expanded: expanded.append(airport)
        q[key]=expanded
    q['input_locations']={k:raw[k] for k in ('origin_airports','destination_airports')}
    q['airport_expansion_source']='local_explicit_catalog_v1'
    for key in ('outbound_dates','return_dates'):
        values=q.get(key,[])
        if isinstance(values,dict):
            try: start=date.fromisoformat(values['start']); end=date.fromisoformat(values['end'])
            except (ValueError,KeyError,TypeError): raise TravelError('invalid_date_range') from None
            require(0 <= (end-start).days < 366,'invalid_date_range')
            values=[(start+timedelta(days=n)).isoformat() for n in range((end-start).days+1)]
        require(isinstance(values,list) and len(values)<=366,'invalid_dates')
        result=[]
        for value in values:
            if value in ('tomorrow','明天'): value=(today+timedelta(days=1)).isoformat()
            elif value in ('next Friday','下周五'): value=(today+timedelta(days=11-today.weekday())).isoformat()
            try: day=date.fromisoformat(value)
            except (ValueError,TypeError): raise TravelError('absolute_date_required') from None
            require(day>=today,'past_date')
            if value not in result: result.append(value)
        q[key]=sorted(result)
    require(q['outbound_dates'],'missing_outbound_dates')
    q.setdefault('adults',1); integer(q['adults'],'adults',1); require(q['adults']<=9,'too_many_passengers')
    q.setdefault('children_ages',[]); require(isinstance(q['children_ages'],list),'invalid_children')
    for age in q['children_ages']: require(type(age) is int and 2<=age<=17,'invalid_child_age')
    q.setdefault('infants',0); integer(q['infants'],'infants'); require(q['infants']<=q['adults'],'invalid_infants')
    q.setdefault('infant_seating','lap'); require(q['infant_seating'] in ('lap','seat'),'invalid_infant_seating')
    q.setdefault('cabin','economy'); require(q['cabin'] in ('economy','premium_economy','business','first'),'invalid_cabin')
    q.setdefault('max_stops',2); integer(q['max_stops'],'max_stops'); require(q['max_stops']<=5,'invalid_max_stops')
    for key in ('departure_windows','arrival_windows'): q.setdefault(key,[])
    for key in ('departure_windows','arrival_windows'):
        require(isinstance(q[key],list),'invalid_windows')
        for w in q[key]:
            require(set(w)<= {'airport','start','end','timezone'} and all(k in w for k in ('start','end','timezone')),'invalid_window')
            try: ZoneInfo(w['timezone'])
            except (KeyError,ValueError): raise TravelError('invalid_timezone') from None
            require(all(re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',w[k]) for k in ('start','end')),'invalid_window_time')
    q.setdefault('baggage_required',{})
    for k,v in q['baggage_required'].items():
        if k != 'applies_to': integer(v,'baggage')
    defaults={'allow_self_transfer':False,'preferred_currency':'CNY','market':'CN','language':'zh-CN','sales_channel':'web',
              'budget':None,'sort_mode':'cash_now','provider_scope':[],'depth':'standard'}
    for k,v in defaults.items(): q.setdefault(k,v)
    require(type(q['allow_self_transfer']) is bool,'invalid_self_transfer')
    require(q['preferred_currency'] in CURRENCY_DIGITS,'unsupported_currency')
    require(q['sort_mode'] in ('cash_now','effective_cost','convenience'),'invalid_sort_mode')
    require(q['depth'] in ('standard','deep'),'invalid_depth')
    require(q['sales_channel'] in ('web','app'),'invalid_channel')
    if q['budget'] is not None: integer(q['budget'],'budget')
    require(isinstance(q['provider_scope'],list) and all(isinstance(p,str) for p in q['provider_scope']),'invalid_provider_scope')
    q['trip_type']='round_trip' if q['return_dates'] else 'one_way'
    require(len(q['origin_airports'])*len(q['destination_airports'])*len(q['outbound_dates'])*max(1,len(q['return_dates']))<=5000,'query_expansion_too_large')
    combinations=[dict(origin=o,destination=d,outbound=out,return_date=ret)
        for o,d,out,ret in product(q['origin_airports'],q['destination_airports'],q['outbound_dates'],q['return_dates'] or [None])
        if o!=d and (ret is None or ret>=out)]
    require(combinations,'invalid_route_or_return_dates')
    limit=24 if q['depth']=='standard' else 60
    q['combinations']=combinations[:limit]; q['unsearched_combinations']=combinations[limit:]
    return q

PROVIDER_STATUSES=('not_requested','queued','success','no_inventory','filtered_out','login_required','challenge_required',
                   'rate_limited','timeout','parse_error','access_unavailable','budget_exhausted','cancelled')

def validate_offer(raw):
    require(isinstance(raw,dict),'invalid_offer')
    allowed=set('offer_id version provider_id source_group seller fare_brand fare_basis account_scope_ref market channel currency currency_minor_unit price_scope traveler_count trip_type segments baggage fare_rules charges already_applied_rule_ids display_price quoted_total mandatory_addons_total checkout_observed_total observation_stage eligibility observed_at expires_at evidence_ref source_url booking_url provider_version cabin passengers synthetic checkout_binding payment_method applied_rule_versions self_transfer stops hidden_city search_flight_number required_user_action source_bundle_prices_minor bundle_amount_status booking_link_verified'.split())
    o={k:copy.deepcopy(v) for k,v in raw.items() if k in allowed}
    for key in ('provider_id','seller','currency','market','channel','provider_version','evidence_ref','observed_at'):
        require(isinstance(o.get(key),str) and bool(o[key]),'missing_'+key)
    require(o['currency'] in CURRENCY_DIGITS,'unsupported_currency')
    o['currency_minor_unit']=CURRENCY_DIGITS[o['currency']]
    require(o.get('price_scope')=='order_total','order_total_required')
    integer(o.get('traveler_count'),'traveler_count',1)
    passengers=o.get('passengers')
    if passengers:
        require(passengers['adults']+len(passengers.get('children_ages',[]))+passengers.get('infants',0)==o['traveler_count'],'passenger_mismatch')
    require(o.get('trip_type') in ('one_way','round_trip'),'invalid_trip_type')
    segments=o.get('segments'); require(isinstance(segments,list) and bool(segments),'missing_segments')
    for s in segments:
        for k in ('origin','destination'): require(re.fullmatch('[A-Z]{3}',s.get(k,'')) is not None,'invalid_airport')
        dep,arr=instant(s.get('departure_at')),instant(s.get('arrival_at'))
        require(arr>dep,'invalid_segment_time')
        for field,airport in (('departure_at',s['origin']),('arrival_at',s['destination'])):
            if airport in AIRPORT_ZONES:
                dt=instant(s[field]); require(dt.utcoffset()==dt.astimezone(ZoneInfo(AIRPORT_ZONES[airport])).utcoffset(),'airport_timezone_mismatch')
    if o['trip_type']=='round_trip':
        require(len(segments)>=2 and segments[-1]['destination']==segments[0]['origin'],'incomplete_round_trip')
        require(any(s.get('leg')=='return' for s in segments),'return_leg_required')
    charges=o.get('charges',{})
    require(isinstance(charges,dict) and set(charges)<= {'base_fare_minor','tax_minor','baggage_minor','mandatory_payment_fee_minor'},'unknown_charge_component')
    for key in ('base_fare_minor','tax_minor','baggage_minor','mandatory_payment_fee_minor'):
        charges.setdefault(key,None)
        if charges[key] is not None: integer(charges[key],key)
    for k,v in o.items():
        if k in ('display_price','quoted_total','checkout_observed_total','mandatory_addons_total') and v is not None: integer(v,k)
    o['charges']=charges
    o['known_total_minor']=sum(v for v in charges.values() if type(v) is int)
    complete=all(charges[k] is not None for k in ('base_fare_minor','tax_minor','baggage_minor','mandatory_payment_fee_minor'))
    o['quoted_total']=charges['base_fare_minor']+charges['tax_minor'] if charges['base_fare_minor'] is not None and charges['tax_minor'] is not None else None
    o['mandatory_addons_total']=charges['baggage_minor']
    o['cash_due_now_estimate']=o['known_total_minor'] if complete else None
    o['amount_completeness']='complete' if complete else 'partial'
    stage=o.get('observation_stage','search'); require(stage in ('search','supplier_quote','checkout','booking_receipt'),'invalid_stage')
    instant(o['observed_at'])
    if o.get('expires_at'): instant(o['expires_at'])
    if stage=='checkout':
        binding=o.get('checkout_binding',{})
        fields=('seller','passengers','market','currency','baggage','payment_method','applied_rule_versions')
        valid=complete and o.get('checkout_observed_total') is not None and all(k in binding and binding[k] is not None for k in fields)
        valid=valid and all(binding[k]==o.get(k) for k in ('seller','passengers','market','currency','baggage'))
        valid=valid and o.get('eligibility')=='confirmed'
        if not valid: stage='supplier_quote'; o['checkout_observed_total']=None; o['required_user_action']='checkout_conditions_unverified'
    if stage=='search': o['checkout_observed_total']=None
    o['observation_stage']=stage
    return o

def freshness(offer, now):
    observed=instant(offer['observed_at'])
    valid=observed+timedelta(seconds={'search':600,'supplier_quote':300,'checkout':120,'booking_receipt':120}[offer['observation_stage']])
    if offer.get('expires_at'): valid=min(valid,instant(offer['expires_at']))
    return {'status':'fresh' if observed<=now<valid else 'historical','valid_until':valid.isoformat()}

FlightQuery=dict
OfferSnapshot=dict
PromotionRule=dict
