"""Anonymous Agoda search facts; display discounts are never confirmed payments."""
import hashlib
import json
import re
from datetime import datetime,timezone
from urllib.parse import urlencode
from assisthub_core.travel.contracts import CURRENCY_DIGITS,TravelError,minor_units,validate_offer
from .google_flights import local_time
from .browser_common import browser_capture,classify_page

VERSION='agoda-public-2026-09-27'
NEEDLE='/api/flights-bff/search/v1/flights'

def supported(q):
    return q['adults']==1 and not q['children_ages'] and not q['infants'] and not q['return_dates'] and q['cabin']=='economy' and q['sales_channel']=='web'

def url_for(q):
    c=q['combinations'][0]
    # Parameters observed after normal form submission, not a private API request.
    return 'https://www.agoda.com/flights/results?'+urlencode(dict(departureFrom=c['origin'],departureFromType=1,arrivalTo=c['destination'],arrivalToType=1,departDate=c['outbound'],searchType=1,cabinType='Economy',adults=1,sort=8))

def normalize_response(body,q,observed_at):
    if not supported(q):return {'status':'access_unavailable','reason':'unsupported_single_adult_one_way_economy_only','offers':[]}
    if not isinstance(body,dict):return {'status':'parse_error','reason':'response_shape_unknown','offers':[]}
    if body.get('error'):return {'status':'access_unavailable','reason':'upstream_search_error','offers':[]}
    try:
        data=body['data'];rows=data['response']['content']['items']
        if not isinstance(rows,list):raise ValueError('rows')
    except (KeyError,TypeError,ValueError):return {'status':'parse_error','reason':'response_shape_unknown','offers':[]}
    offers=[];rejected=0;filtered=0
    for row in rows:
        try:
            raw=row['slice']['segments']
            if not raw:raise ValueError('segments')
            if raw[0]['departure']['airport']['code'] not in q['origin_airports'] or raw[-1]['arrival']['airport']['code'] not in q['destination_airports']:
                filtered+=1;continue
            if raw[0]['departure']['rawDate'][:10] not in q['outbound_dates'] or len(raw)-1>q['max_stops'] or any(s.get('cabinClass')!='Economy' for s in raw):
                filtered+=1;continue
            segments=[]
            for s in raw:
                dep,arr=s['departure'],s['arrival'];origin,destination=dep['airport']['code'],arr['airport']['code']
                segments.append(dict(origin=origin,destination=destination,departure_at=local_time(dep['rawDate'],origin),arrival_at=local_time(arr['rawDate'],destination),
                    marketing_flight_id=s['airline']['code']+s['flightNumber'],operating_carrier=None,operating_flight_id=None,leg='outbound'))
            if any(a['destination']!=b['origin'] for a,b in zip(segments,segments[1:])):raise ValueError('disconnected_segments')
            price=row['totalPrice']['priceAfterDiscount'];currency=price['currencySymbol'];amount=price['amount']
            if currency not in CURRENCY_DIGITS or not isinstance(amount,str) or not re.fullmatch(r'\d+(?:,\d{3})*(?:\.\d+)?',amount):raise ValueError('unknown_money_format')
            display=minor_units(amount.replace(',',''),currency)
            facts=json.dumps([segments,currency,display],sort_keys=True);oid=hashlib.sha256(facts.encode()).hexdigest()[:32]
            o=dict(offer_id=oid,provider_id='agoda',source_group='agoda',seller='unknown',provider_version=VERSION,
                evidence_ref='observation:'+hashlib.sha256((facts+observed_at).encode()).hexdigest(),observed_at=observed_at,
                source_url=url_for(q),booking_url=None,market='unknown',channel='web',currency=currency,price_scope='order_total',
                traveler_count=1,passengers={'adults':1,'children_ages':[],'infants':0},trip_type='one_way',segments=segments,cabin='economy',
                baggage={},fare_rules={},fare_brand='unknown',charges={},display_price=display,observation_stage='search',eligibility='unknown',
                stops=len(segments)-1,required_user_action='payment_discount_eligibility_market_tax_breakdown_baggage_and_seller_unverified')
            offers.append(validate_offer(o))
        except (KeyError,TypeError,ValueError,TravelError):rejected+=1
    reasons=['display_price_may_include_unverified_payment_discount']
    if data.get('pagination',{}).get('lastPage') is not True:reasons.append('first_page_only_more_results_unqueried')
    if data.get('polling',{}).get('completed') is not True:reasons.append('polling_incomplete')
    if rejected:reasons.append('unparsed_offers:'+str(rejected))
    status='success' if offers else ('filtered_out' if rows and filtered==len(rows) else 'parse_error')
    if not rows:reasons.append('empty_response_not_proven_no_inventory')
    return dict(status=status,reason=';'.join(reasons),offers=offers,source_group='agoda',provider_version=VERSION)

async def search(q):
    if not supported(q):return {'status':'access_unavailable','reason':'unsupported_single_adult_one_way_economy_only','offers':[]}
    page=await browser_capture(url_for(q),NEEDLE,desktop=True)
    if page['captures']:return normalize_response(page['captures'][-1],q,datetime.now(timezone.utc).isoformat())
    # A normal navbar's "Sign in" is not proof that anonymous search needs login.
    status=classify_page(page['http_status'],page['url'],'')
    if any(s in page['text'].lower() for s in ('captcha','are you a person or a robot','bot or not','whaleguard')):status='challenge_required'
    return {'status':status,'reason':'no_valid_search_response','offers':[]}
