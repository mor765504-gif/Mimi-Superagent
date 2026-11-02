"""Fli flights==0.10.0 boundary. Search discoveries, never seller quotes."""
import hashlib
from datetime import datetime,timezone
from zoneinfo import ZoneInfo
from decimal import Decimal
from assisthub_core.travel.contracts import AIRPORT_ZONES,TravelError,minor_units,require,validate_offer

VERSION='flights-0.10.0@881aee5ff4321e81ea2157cb44be94ce6a21dc1b'

def local_time(text,airport):
    require(airport in AIRPORT_ZONES,'airport_timezone_unavailable')
    dt=datetime.fromisoformat(text)
    if dt.tzinfo is None:
        zone=ZoneInfo(AIRPORT_ZONES[airport]);first=dt.replace(tzinfo=zone,fold=0);second=dt.replace(tzinfo=zone,fold=1)
        require(first.utcoffset()==second.utcoffset(),'ambiguous_airport_time')
        require(first.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None)==dt,'nonexistent_airport_time')
        dt=first
    return dt.isoformat()

def normalize_bundle(bundle,q,observed_at):
    prices=[minor_units(Decimal(str(r['price'])),r.get('currency') or q['preferred_currency']) if r.get('price') is not None else None for r in bundle]
    currencies={r.get('currency') or q['preferred_currency'] for r in bundle};require(len(currencies)==1,'bundle_currency_conflict')
    segments=[]
    for n,row in enumerate(bundle):
        for s in row['legs']:
            segments.append(dict(origin=s['origin'],destination=s['destination'],departure_at=local_time(s['departure'],s['origin']),arrival_at=local_time(s['arrival'],s['destination']),
                operating_carrier=s.get('operating_airline') or s['airline'],operating_flight_id=(s.get('operating_airline') or s['airline'])+(s.get('operating_flight') or s['flight']),
                marketing_flight_id=s['airline']+s['flight'],leg='outbound' if n==0 else 'return'))
    same=len(set(prices))==1 and None not in prices
    o=dict(offer_id=hashlib.sha256(str(segments).encode()).hexdigest()[:32],provider_id='google_flights',source_group='google_flights',seller='unknown',
           provider_version=VERSION,evidence_ref='observation:'+hashlib.sha256((str(segments)+observed_at+str(prices)).encode()).hexdigest(),
           observed_at=observed_at,source_url='https://www.google.com/travel/flights',booking_url=None,market=q['market'],channel='web',currency=next(iter(currencies)),
           price_scope='order_total',traveler_count=q['adults']+len(q['children_ages'])+q['infants'],passengers={k:q[k] for k in ('adults','children_ages','infants')},
           trip_type='round_trip' if len(bundle)>1 else 'one_way',segments=segments,cabin=q['cabin'],baggage={},fare_rules={},
           observation_stage='search',eligibility='unknown',charges={},display_price=prices[0] if same else None,
           source_bundle_prices_minor=prices,bundle_amount_status='display_total_only' if same else 'inconsistent_bundle_total',
           self_transfer=any(r.get('self_transfer') for r in bundle),stops=max(len(r['legs'])-1 for r in bundle),
           required_user_action='seller_and_mandatory_charges_unverified')
    return validate_offer(o)

def search(q):
    if q['children_ages'] or q['infants']: return {'status':'access_unavailable','reason':'unsupported_child_infant_result_completeness','offers':[]}
    try:
        from importlib.metadata import version
        require(version('flights')=='0.10.0','fli_version_mismatch')
        from fli.models import Airport,FlightSearchFilters,FlightSegment,PassengerInfo,SeatType,MaxStops,SortBy,TripType
        from fli.search import SearchFlights
        combo=q['combinations'][0]
        segments=[FlightSegment(departure_airport=[[Airport[combo['origin']],0]],arrival_airport=[[Airport[combo['destination']],0]],travel_date=combo['outbound'])]
        if combo['return_date']:segments.append(FlightSegment(departure_airport=[[Airport[combo['destination']],0]],arrival_airport=[[Airport[combo['origin']],0]],travel_date=combo['return_date']))
        seats={'economy':SeatType.ECONOMY,'premium_economy':SeatType.PREMIUM_ECONOMY,'business':SeatType.BUSINESS,'first':SeatType.FIRST}
        filters=FlightSearchFilters(trip_type=TripType.ROUND_TRIP if combo['return_date'] else TripType.ONE_WAY,passenger_info=PassengerInfo(adults=q['adults']),flight_segments=segments,seat_type=seats[q['cabin']],stops=MaxStops.NON_STOP if q['max_stops']==0 else MaxStops.ANY,sort_by=SortBy.CHEAPEST)
        found=SearchFlights().search(filters,top_n=1,currency=q['preferred_currency'],language=q['language'],country=q['market']) or []
        now=datetime.now(timezone.utc).isoformat();offers=[];rejected=[]
        for result in found:
            bundle=[]
            for r in (result if isinstance(result,tuple) else (result,)):
                legs=[]
                for leg in r.legs:
                    enum_name=lambda x: x.name.lstrip('_') if hasattr(x,'name') else str(x)
                    legs.append(dict(origin=leg.departure_airport.name,destination=leg.arrival_airport.name,
                      departure=leg.departure_datetime.isoformat(),arrival=leg.arrival_datetime.isoformat(),airline=enum_name(leg.airline),flight=str(leg.flight_number),
                      operating_airline=enum_name(leg.operating_airline) if leg.operating_airline else None,operating_flight=str(leg.operating_flight_number) if leg.operating_flight_number else None))
                bundle.append(dict(legs=legs,price=str(r.price) if r.price is not None else None,currency=r.currency,self_transfer=r.self_transfer))
            try:offers.append(normalize_bundle(bundle,q,now))
            except TravelError as exc:rejected.append({'reason':exc.code,'itinerary_index':len(offers)+len(rejected)})
        return {'status':'success' if offers else 'access_unavailable','reason':None if offers else 'empty_unverified_google_page','offers':offers,'provider_version':VERSION,'source_group':'google_flights','limitations':['round_trip_top_n_1','seller_tax_baggage_unknown'],'rejected_offers':rejected}
    except ImportError: return {'status':'access_unavailable','reason':'flights_0_10_0_dependency_missing','offers':[]}
    except TravelError as exc:return {'status':'parse_error','reason':exc.code,'offers':[]}
    except Exception as exc:return {'status':'parse_error','reason':type(exc).__name__,'offers':[]}
