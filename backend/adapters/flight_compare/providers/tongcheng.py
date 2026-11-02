"""Read the normal mobile page's flight response; never submit an order."""
import hashlib
from datetime import datetime,timezone
from urllib.parse import urlencode
from assisthub_core.travel.contracts import minor_units,validate_offer
from .google_flights import local_time
from .browser_common import browser_capture,classify_page
VERSION='tongcheng-mobile-2026-09-27'
CITY={'SZX':'深圳','PEK':'北京','PKX':'北京','SHA':'上海','PVG':'上海','CAN':'广州'}

def url_for(q):
    c=q['combinations'][0]
    params=dict(date=c['outbound'],childticket='0,0',an=1,cn=0,baby=0,fromCity=CITY.get(c['origin'],c['origin']),toCity=CITY.get(c['destination'],c['destination']),fromcitycode=c['origin'],fromCode=c['origin'],tocitycode=c['destination'],toCode=c['destination'],acn=CITY.get(c['destination'],c['destination']),dcn=CITY.get(c['origin'],c['origin']),cabin=0,platcode=518,direct=0)
    return 'https://m.ly.com/ft/touch/book1?'+urlencode(params)

def normalize_response(body,q,observed_at):
    if body.get('success') is not True or body.get('data',{}).get('ec')!=0:return {'status':'access_unavailable','reason':'upstream_error','offers':[]}
    rows=body['data'].get('fl')
    if not isinstance(rows,list):return {'status':'parse_error','reason':'flight_list_missing','offers':[]}
    offers=[]
    try:
        for row in rows:
            if row['dac'] not in q['origin_airports'] or row['aac'] not in q['destination_airports']:continue
            for n,fare in enumerate(row.get('lps',[])):
                # ccid=1 economy observed; do not relabel premium cabins.
                if fare.get('ccid')!=1:continue
                identity=str([row['dac'],row['aac'],row['fn'],row['dt'],n,fare.get('atp')])
                segments=[dict(origin=row['dac'],destination=row['aac'],departure_at=local_time(row['dt'],row['dac']),arrival_at=local_time(row['at'],row['aac']),
                               operating_carrier=None if row.get('icsf') else row.get('ac'),operating_flight_id=None if row.get('icsf') else row['fn'],marketing_flight_id=row['fn'])]
                o=dict(offer_id=hashlib.sha256(identity.encode()).hexdigest()[:32],provider_id='tongcheng',source_group='tongcheng',seller='unknown',provider_version=VERSION,
                    evidence_ref='observation:'+hashlib.sha256((identity+observed_at).encode()).hexdigest(),observed_at=observed_at,source_url='https://m.ly.com/ft/touch/book1',booking_url=None,
                    market=q['market'],channel='web',currency='CNY',price_scope='order_total',traveler_count=1,passengers={'adults':1,'children_ages':[],'infants':0},
                    trip_type='one_way',segments=segments,cabin='economy',baggage={},fare_rules={},fare_brand='unknown',charges={},display_price=minor_units(str(fare['atp']),'CNY'),
                    observation_stage='search',eligibility='unknown',stops=int(row.get('nos') or 0),self_transfer=False,search_flight_number=row['fn'],
                    required_user_action='login_required_for_seller_quote_tax_baggage_rules')
                offers.append(validate_offer(o))
        return {'status':'success' if offers else ('filtered_out' if rows else 'no_inventory'),'offers':offers,'source_group':'tongcheng','provider_version':VERSION}
    except (ValueError,KeyError,TypeError):return {'status':'parse_error','reason':'flight_shape_changed','offers':[]}

def supported(q):return q['adults']==1 and not q['children_ages'] and not q['infants'] and not q['return_dates'] and q['cabin']=='economy' and q['market']=='CN' and q['preferred_currency']=='CNY' and all(a in CITY for a in q['origin_airports']+q['destination_airports'])
async def search(q):
    if not supported(q):return {'status':'access_unavailable','reason':'unsupported_query_only_domestic_single_adult_one_way','offers':[]}
    page=await browser_capture(url_for(q),'flightbffv2/book1/flights')
    if page['captures']: return normalize_response(page['captures'][-1],q,datetime.now(timezone.utc).isoformat())
    return {'status':classify_page(page['http_status'],page['url'],page['text']),'reason':'no_valid_flight_response','offers':[]}

async def quote(o):
    s=o['segments'][0]
    q={'combinations':[dict(origin=s['origin'],destination=s['destination'],outbound=s['departure_at'][:10])]}
    page=await browser_capture(url_for(q),'flightbffv2/book1/flights',o['search_flight_number'])
    status=classify_page(page['http_status'],page['url'],page['text'])
    return {'status':status,'required_user_action':'complete_normal_login_for_fare_details' if status=='login_required' else 'seller_detail_parser_unavailable','observation_stage':'search','order_created':False}
