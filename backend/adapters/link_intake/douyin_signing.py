"""Host-private signing adapter over the fixed pure Apache DTK algorithms.

Cookie values and the returned signed query/headers are invocation-local, never
public metadata, log detail, fixture material, or subprocess parameters.
"""
from .vendor.douyin.abogus import ABogus, browser_info_from_screen
from .vendor.douyin.websign import sign as web_sign
from urllib.parse import urlencode

USER_AGENT='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36'
DETAIL_URL='https://www.douyin.com/aweme/v1/web/aweme/detail/'

class SigningError(ValueError):
    pass


def sign_detail(source_id,guest_values,*,timestamp=None):
    """Real UIFID is required; absent msToken/verifyFp/fp remain absent."""
    import re
    if type(source_id) is not str or re.fullmatch(r'[0-9]{1,32}',source_id) is None:
        raise SigningError('source_id_invalid')
    uifid=guest_values.get('UIFID_TEMP')
    if type(uifid) is not str or not uifid:
        raise SigningError('guest_context_missing')
    # Query defaults mirror fixed DTK platforms/douyin/params.py. Both layers
    # use one stable normal UA/profile; no browser/identity/random token factory.
    params={'device_platform':'webapp','aid':'6383','channel':'channel_pc_web',
        'pc_client_type':'1','version_code':'290100','version_name':'29.1.0','cookie_enabled':'true',
        'screen_width':'1920','screen_height':'1080','browser_language':'zh-CN','browser_platform':'Win32',
        'browser_name':'Chrome','browser_version':'130.0.0.0','browser_online':'true','engine_name':'Blink',
        'engine_version':'130.0.0.0','os_name':'Windows','os_version':'10','cpu_core_num':'12','device_memory':'8',
        'platform':'PC','downlink':'10','effective_type':'4g','round_trip_time':'0','update_version_code':'170400',
        'aweme_id':source_id}
    query=urlencode(params)
    bogus=ABogus(USER_AGENT,browser_info=browser_info_from_screen(1920,1080,'Win32')).get_value(query)
    pairs=list(params.items())+[('a_bogus',bogus)]
    verify=guest_values.get('s_v_web_id')
    if isinstance(verify,str) and verify:
        pairs.extend([('verifyFp',verify),('fp',verify)])
    return web_sign(pairs,uifid,timestamp=timestamp)[::2]
