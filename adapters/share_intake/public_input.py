"""Host-only narrow XHS public-share input exception; frozen DTO policy stays strict."""
import re
from urllib.parse import parse_qsl,urlsplit,unquote
from adapters.link_intake.contracts import safe_url,ContractError

XHS_SOURCE_HOSTS=frozenset(('xiaohongshu.com','www.xiaohongshu.com'))
SHARE_KEYS=frozenset(('xsec_token','xsec_source'))
# Known source tracking parameters do not grant any other credential exception.
TRACKING_KEYS=frozenset(('source','app_platform','app_version','share_from_user_hidden',
    'share_source','share_from_user_id','share_from_user_name','timestamp'))

def validate_link_input(url):
    parsed=safe_url(url,ephemeral=True)
    if parsed.hostname not in XHS_SOURCE_HOSTS:return safe_url(url)
    if not parsed.query:return safe_url(url)
    if (parsed.scheme!='https' or parsed.port not in (None,443)
            or not re.fullmatch(r'/(?:explore|discovery/item)/[0-9a-f]{24}/?',parsed.path)):
        raise ContractError('unsafe_url')
    try:pairs=parse_qsl(parsed.query,keep_blank_values=True,max_num_fields=32)
    except ValueError:raise ContractError('unsafe_url') from None
    keys=[k for k,v in pairs]
    if len(set(keys))!=len(keys):raise ContractError('unsafe_url')
    if not set(keys)<=SHARE_KEYS|TRACKING_KEYS:raise ContractError('unsupported_query')
    for key,value in pairs:
        if not value or len(value)>2048 or any(ord(c)<32 or ord(c)==127 for c in value):
            raise ContractError('unsafe_url')
        if key in SHARE_KEYS and not re.fullmatch(r'[A-Za-z0-9._~+/=-]+',value):
            raise ContractError('unsafe_url')
    # The leaf also requires literal source keys; encoded key aliases never gain
    # an exception. All remaining query fields still pass the generic policy.
    raw_fields=parsed.query.split('&')
    if any(unquote(field.split('=',1)[0])!=field.split('=',1)[0] for field in raw_fields):
        raise ContractError('unsafe_url')
    clean='&'.join(field for field in raw_fields if field.split('=',1)[0] not in SHARE_KEYS)
    safe_url(parsed._replace(query=clean).geturl())
    return parsed
