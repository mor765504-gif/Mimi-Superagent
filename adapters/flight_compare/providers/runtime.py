"""Private short-lived provider subprocess; stdout is normalized JSON only."""
import asyncio,json,sys

def classify_exception(exc):
    return 'timeout' if type(exc).__name__=='TimeoutError' else 'parse_error'

def main():
    provider,action=sys.argv[1:3];data=json.load(sys.stdin)
    try:
        if provider=='trip_promotions':
            from .browser_common import browser_capture
            from datetime import datetime,timezone
            page=asyncio.run(browser_capture('https://www.trip.com/hot/trip.com-promo-code/',fixed_public_source=True))
            result={'status':'success' if page['http_status']==200 and 'TRIPFLIGHT26' in page['text'] else 'parse_error',
                    'text':page['text'],'observed_at':datetime.now(timezone.utc).isoformat()}
        elif provider=='google_flights':
            from .google_flights import search
            result=search(data) if action=='search' else {'status':'unsupported','required_user_action':'google_booking_options_unavailable'}
        elif provider=='agoda':
            from .agoda import search
            result=asyncio.run(search(data)) if action=='search' else {'status':'unsupported','required_user_action':'agoda_seller_quote_not_implemented'}
        elif provider=='tongcheng':
            from .tongcheng import search,quote
            result=asyncio.run(search(data) if action=='search' else quote(data))
        else:result={'status':'access_unavailable','reason':'adapter_not_implemented','offers':[]}
    except ImportError:result={'status':'access_unavailable','reason':'provider_dependency_missing','offers':[]}
    except Exception as exc:result={'status':classify_exception(exc),'reason':type(exc).__name__,'offers':[]}
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))
if __name__=='__main__':main()
