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
                fare_basis=[s.get('fareBasisCode') for s in raw],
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

SELLER='Agoda International (Hong Kong) Limited'
SETUP='/api/booking-bff/booking/setup'

def flight_binding(o):
    return [(s['origin'],s['destination'],s['departure_at'],s['arrival_at'],s.get('marketing_flight_id')) for s in o['segments']]

def matching_quote_rows(rows,q,old):
    matches=[]
    for index,row in enumerate(rows):
        single={'data':{'response':{'content':{'items':[row]}}}}
        offers=normalize_response(single,q,datetime.now(timezone.utc).isoformat())['offers']
        if offers and flight_binding(offers[0])==flight_binding(old) and offers[0]['fare_basis']==old.get('fare_basis') and offers[0]['currency']==old['currency']:matches.append(index)
    return matches

def normalize_quote(body,old,observed_at,page_text):
    """Only the selected candidate's complete supplier response can enrich a quote."""
    import copy
    try:
        if body['serverStatus']['status']!=1:return {'status':'parse_error','required_user_action':'supplier_response_not_ready','order_created':False}
        flights=body['products']['flights']
        if len(flights)!=1:raise ValueError('product_count')
        f=flights[0];i=f['itinerary']
        if f['isComplete'] is not True or f['passengers']!=[{'number':1,'passengerType':1}]:raise ValueError('passengers_or_pending')
        if old.get('passengers')!={'adults':1,'children_ages':[],'infants':0}:raise ValueError('original_passengers_mismatch')
        if old['traveler_count']!=1 or old['trip_type']!='one_way' or len(old['segments'])!=1 or len(i['slices'])!=1:raise ValueError('scope')
        sl=i['slices'][0];segments=sl['segments']
        binding=[(s['origin']['code'],s['destination']['code'],local_time(s['departureTime'],s['origin']['code']),local_time(s['arrivalTime'],s['destination']['code']),s['airline']['code']+s['flightNumber']) for s in segments]
        if binding!=flight_binding(old) or any(s['cabinName']!='Economy Class' for s in segments):raise ValueError('itinerary_mismatch')
        bases=old.get('fare_basis') or []
        if len(bases)!=len(segments) or any(not basis or s['bkgClass']!=basis[0] for s,basis in zip(segments,bases)):raise ValueError('fare_binding_unknown')
        if SELLER not in page_text:raise ValueError('seller_unverified')
        currency=old['currency']
        def money(v):
            if v['currency']['code'].upper()!=currency:raise ValueError('currency_mismatch')
            return minor_units(str(v['value']),currency)
        p=i['pricing'];base=money(p['baseFare']);tax=money(p['totalTaxes']);gross=money(p['totalFarePerPassenger']);net=money(p['totalFare'])
        discount=money(p['totalDiscount']['amount']) if p.get('totalDiscount') else 0
        if base+tax!=gross or net+discount!=gross or money(body['pricing']['totalPriceDisplay']['value']['amount'])!=net:raise ValueError('price_inconsistent')
        brands=[b for group in i['brandedFares'] for b in group['options'] if b.get('isSelected') is True]
        if len(brands)!=1 or brands[0]['total']['currency']!=currency or minor_units(str(brands[0]['total']['amount']),currency)!=net:raise ValueError('selected_brand_unverified')
        brand=' / '.join(brands[0]['brandedNames']);baggage={'included':True,'applies_to':'all_segments'}
        for bag in sl['aggregatedFreeBags']:
            if bag['passengerType']!=1:continue
            prefix={1:'cabin',2:'checked'}.get(bag['type'])
            if prefix:
                weights=[r['value'] for r in bag['restrictions'] if r['type']==1 and r['unit']==1]
                if len(weights)==1:
                    baggage[prefix+'_weight_kg_per_adult']=int(weights[0])*bag['quantity']
                    baggage[prefix+'_pieces_per_adult']=bag['quantity']
        rules={}
        for field,name in [('cancellationPolicies','refund'),('exchangePolicies','change')]:
            rules[name]=[dict(allowed=r['allowed'],penalty_minor=minor_units(str(r['penalty']['value']),r['penalty']['currency']['code'].upper()),currency=r['penalty']['currency']['code'].upper(),passenger_type='adult',valid_from_hours_before=r['validFromHoursBeforeBoarding'],valid_until_hours_before=r['validUntilHoursBeforeBoarding'],supplier_terms_subject_to_change=True) for r in sl[field]] or 'unknown'
        rules['additional_fees']='Agoda service fees and fare difference may apply; final refund/change amount unconfirmed'
        if old.get('seller') not in (None,'unknown',SELLER) or old.get('fare_brand') not in (None,'unknown',brand):raise ValueError('product_mismatch')
        if any(baggage.get(k)!=v for k,v in old.get('baggage',{}).items()):raise ValueError('baggage_mismatch')
        o=copy.deepcopy(old)
        for k in ('pricing','freshness','expires_at','checkout_binding'):o.pop(k,None)
        o.update(seller=SELLER,fare_brand=brand,baggage=baggage,fare_rules=rules,
                 charges={'base_fare_minor':base,'tax_minor':tax,'baggage_minor':0 if 'checked_weight_kg_per_adult' in baggage else None,'mandatory_payment_fee_minor':None},
                 observed_at=observed_at,observation_stage='supplier_quote',eligibility='unknown',display_price=net,
                 booking_url=None,booking_link_verified=False,checkout_observed_total=None,
                 required_user_action='confirm_sales_market_payment_discount_and_fees_on_platform; passenger_details_required_before_payment')
        # The display reduction is never imported as a confirmed promotion rule.
        o['evidence_ref']='observation:'+hashlib.sha256(json.dumps([binding,base,tax,net,brand,baggage,rules,observed_at],sort_keys=True).encode()).hexdigest()
        return {'status':'success','offer':validate_offer(o),'observation_stage':'supplier_quote','required_user_action':o['required_user_action'],'order_created':False}
    except (KeyError,TypeError,ValueError,TravelError):
        return {'status':'parse_error','required_user_action':'supplier_quote_binding_or_terms_unverified','order_created':False}

async def quote(old):
    """Re-find the bound fare in normal UI; stop at the empty passenger form."""
    import asyncio,os
    from playwright.async_api import async_playwright
    if old.get('trip_type')!='one_way' or old.get('traveler_count')!=1 or len(old.get('segments',[]))!=1 or old.get('cabin')!='economy':
        return {'status':'unsupported','required_user_action':'agoda_quote_single_adult_direct_economy_only','order_created':False}
    if old.get('passengers')!={'adults':1,'children_ages':[],'infants':0}:
        return {'status':'unsupported','required_user_action':'agoda_quote_single_adult_direct_economy_only','order_created':False}
    bases=old.get('fare_basis')
    if not bases or not all(isinstance(x,str) and x for x in bases):return {'status':'parse_error','required_user_action':'refresh_search_for_fare_binding','order_created':False}
    s=old['segments'][0]
    q=dict(adults=1,children_ages=[],infants=0,return_dates=[],cabin='economy',sales_channel='web',max_stops=0,
        origin_airports=[s['origin']],destination_airports=[s['destination']],outbound_dates=[s['departure_at'][:10]],
        combinations=[dict(origin=s['origin'],destination=s['destination'],outbound=s['departure_at'][:10])])
    async with async_playwright() as p:
        executable=os.environ.get('FRUGAL_BROWSER_EXECUTABLE')
        browser=await p.chromium.launch(headless=True,**({'executable_path':executable} if executable else {}))
        tasks=[]
        try:
            context=await browser.new_context(locale='en-US',viewport={'width':1366,'height':900})
            search_bodies=[];setups=[];search_ready=asyncio.Event();quote_ready=asyncio.Event()
            async def capture(response):
                try:
                    if NEEDLE in response.url:
                        search_bodies.append(await response.json());search_ready.set()
                    elif SETUP in response.url:
                        body=await response.json();setups.append(body)
                        if body.get('serverStatus',{}).get('status')==1 and all(f.get('isComplete') for f in body.get('products',{}).get('flights',[])):quote_ready.set()
                except (ValueError,TypeError):pass
            context.on('page',lambda tab:tab.on('response',lambda r:tasks.append(asyncio.create_task(capture(r)))))
            page=await context.new_page()
            await page.goto(url_for(q),wait_until='domcontentloaded',timeout=20000)
            await asyncio.wait_for(search_ready.wait(),10)
            rows=search_bodies[-1]['data']['response']['content']['items'];matches=matching_quote_rows(rows,q,old)
            if len(matches)!=1:return {'status':'parse_error','required_user_action':'bound_fare_not_uniquely_available_refresh_search','order_created':False}
            card=page.get_by_test_id('web-refresh-flights-card').nth(matches[0])
            await card.click(timeout=5000)
            await card.get_by_text(re.compile(re.escape(s['marketing_flight_id'][:2])+r'\s*'+re.escape(s['marketing_flight_id'][2:]))).first.wait_for(timeout=5000)
            detail=await card.inner_text(timeout=5000)
            if s['marketing_flight_id'] not in re.sub(r'\s+','',detail):return {'status':'parse_error','required_user_action':'selected_card_flight_mismatch','order_created':False}
            await card.get_by_role('button',name='Select',exact=True).click(timeout=5000)
            await asyncio.wait_for(quote_ready.wait(),15)
            page=context.pages[-1]
            from urllib.parse import urlsplit
            u=urlsplit(page.url)
            if u.hostname!='www.agoda.com' or u.path!='/packages/book':return {'status':'parse_error','required_user_action':'supplier_page_unverified','order_created':False}
            text=await page.locator('body').inner_text(timeout=5000)
            return normalize_quote(setups[-1],old,datetime.now(timezone.utc).isoformat(),text)
        finally:
            for task in tasks:
                if not task.done():task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            await browser.close()
