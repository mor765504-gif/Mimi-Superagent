"""Evidence-first candidates from user materials and one public Trip.com source."""
import hashlib
import http.client
import ipaddress
import re
import socket
import ssl
from dataclasses import dataclass
from datetime import datetime,timedelta
from html import unescape
from urllib.parse import urlsplit,urljoin
from assisthub_core.travel.contracts import TravelError,require

HOSTS={'www.trip.com','trip.com','m.ly.com','wx.17u.cn','www.google.com'}
@dataclass
class Material:
    material_ref: str
    kind: str
    content: str
@dataclass
class ImportContext:
    now: datetime

def redact(text):
    text=re.sub(r'(?im)\b(cookie|authorization)\s*:[^\r\n]*',r'\1: [redacted]',text)
    text=re.sub(r'(?i)\b(cvv|password|token|secret)\s*[=:]\s*\S+',r'\1=[redacted]',text)
    return re.sub(r'(?<!\d)(?:\d[ -]?){13,19}(?!\d)','[redacted-card]',text)

def validate_url(url,resolve=None):
    try: parts=urlsplit(url);port=parts.port
    except ValueError:raise TravelError('unsafe_url') from None
    require(parts.scheme=='https' and parts.hostname in HOSTS and not parts.username and not parts.password and port in (None,443),'unsafe_url')
    resolver=resolve or (lambda host:sorted({v[4][0] for v in socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)}))
    addresses=resolver(parts.hostname);require(bool(addresses),'dns_unavailable')
    require(all(ipaddress.ip_address(ip).is_global for ip in addresses),'unsafe_address')
    return parts,addresses

class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self,host,address,timeout):super().__init__(host,timeout=timeout);self.address=address
    def connect(self):
        sock=socket.create_connection((self.address,443),self.timeout)
        self.sock=self._context.wrap_socket(sock,server_hostname=self.host)

def fetch_public(url,timeout=15):
    for _ in range(4):
        parts,ips=validate_url(url);conn=PinnedHTTPS(parts.hostname,ips[0],timeout)
        try:
            conn.request('GET',(parts.path or '/')+('?' + parts.query if parts.query else ''),headers={'User-Agent':'Mozilla/5.0','Accept':'text/html'})
            response=conn.getresponse()
            if response.status in (301,302,303,307,308):url=urljoin(url,response.getheader('Location',''));continue
            require(response.status==200,'public_source_http_'+str(response.status))
            data=response.read(2_000_001);require(len(data)<=2_000_000,'material_too_large')
            text=data.decode('utf-8','replace');text=re.sub(r'<(script|style)\b[^>]*>.*?</\1>',' ',text,flags=re.S|re.I)
            return unescape(re.sub('<[^>]+>',' ',text))
        finally:conn.close()
    raise TravelError('too_many_redirects')

def extract_promotion(material,context):
    if material.kind=='image':return dict(status='image_reader_unavailable',kind='unparsed_material',extracted_rules=[],missing_conditions=['image_reader_unavailable','expiry_unknown'],applied=False)
    text=redact(material.content or '')
    if material.kind=='url':
        if text.strip()=='https://www.trip.com/hot/trip.com-promo-code/':
            import asyncio
            fetched=asyncio.run(read_public_source(20))
            require(fetched.get('status')=='success','public_source_unavailable')
            text=redact(fetched['text'])
        else:text=redact(fetch_public(text.strip()))
    missing=['eligibility_unverified','quota_unknown','stack_relation_unknown','market_unverified']
    if re.search('App|APP|仅限客户端',text):missing.append('app_confirmation_required')
    if re.search('new users|first order|新客|首单',text,re.I):missing.append('new_user_unverified')
    expiry=re.search(r'(?:Until|有效期至|截至)\s*(20\d\d-\d\d-\d\d)',text,re.I)
    if not expiry:missing.append('expiry_unknown')
    rules=[]
    # Small deterministic extractors retain literal support; never turn a maximum into a fixed benefit.
    pattern=re.search(r'TRIPFLIGHT26.*?up to\s*USD\s*\$?\s*(\d+)',text,re.I|re.S)
    cn=re.search(r'满\s*(\d+)\s*减\s*(\d+)',text)
    if pattern or cn:
        amount=int(pattern.group(1))*100 if pattern else int(cn.group(2))*100
        rule_id='import-'+hashlib.sha256(text.encode()).hexdigest()[:24]
        rules=[dict(rule_id=rule_id,version=1,provider='trip_com' if pattern else None,campaign_id='TRIPFLIGHT26' if pattern else rule_id,
            title='Imported promotion candidate',benefit_type='instant_fixed',currency='USD' if pattern else 'CNY',
            amount_minor=None if pattern else amount,max_discount_minor=amount,minimum_spend_minor=0 if pattern else int(cn.group(1))*100,
            application_scope='order',eligible_charge_components=['base_fare'],threshold_basis='unknown',eligibility_status='conditional',
            unresolved_conditions=missing,evidence_ref=material.material_ref,evidence_excerpt=(pattern.group(0) if pattern else cn.group(0))[:500],
            observed_at=context.now.isoformat(),expires_at=None,source_expiry_date=expiry.group(1) if expiry else None,
            new_user=True if pattern else None,quota_status='unknown',claimed=False,remaining_uses=None,
            stack_relations=[],apply_before=[],apply_after=[],verification_origin='unverified_material')]
    else:missing.append('rule_structure_incomplete')
    return dict(status='candidate',kind='promotion' if rules else 'unparsed_material',extracted_rules=rules,missing_conditions=missing,applied=False)

def validate_candidate(candidate):
    for rule in candidate.get('extracted_rules',[]):
        require(rule.get('evidence_ref') and rule.get('evidence_excerpt'),'promotion_evidence_required')
        require(rule.get('eligibility_status')!='confirmed','material_cannot_confirm_eligibility')
    return candidate

PUBLIC_SOURCE='https://www.trip.com/hot/trip.com-promo-code/'

async def read_public_source(timeout=20):
    from .providers.base import ProcessProvider,ProviderContext
    provider=ProcessProvider({'provider_id':'trip_promotions'})
    return await provider._run('read',{},ProviderContext(timeout_s=timeout,probe=True))

async def collect_public_promotions(client,lease,timeout=20,fetcher=None):
    import asyncio
    cache=client.travel('public_promotion_cache',{'source_url':PUBLIC_SOURCE})
    if cache.get('valid'):data=cache['data']
    else:
        try:
            result=await asyncio.wait_for((fetcher or read_public_source)(timeout),timeout)
            if result['status']=='success':
                observed=datetime.fromisoformat(result['observed_at'])
                data=extract_promotion(Material('public:trip-promotion','text',result['text']),ImportContext(observed))
                data.update(status='success',observed_at=observed.isoformat(),source_url=PUBLIC_SOURCE,
                            source_excerpt=redact(result['text'])[:12000],cache_until=(observed+timedelta(hours=24)).isoformat())
            else:data={'status':result['status'],'reason':result.get('reason'),'extracted_rules':[],'source_url':PUBLIC_SOURCE}
        except (asyncio.TimeoutError,TimeoutError):data={'status':'timeout','extracted_rules':[],'source_url':PUBLIC_SOURCE}
        except Exception as exc:data={'status':'parse_error','reason':type(exc).__name__,'extracted_rules':[],'source_url':PUBLIC_SOURCE}
    return client.travel('record_public_promotions',dict(lease,public_data=data,content=data.get('source_excerpt','')))
