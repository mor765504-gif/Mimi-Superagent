"""Normal public browser navigation. No cookies or bypass tokens exported."""
import asyncio
import os

def classify_page(status,url,text,body=None):
    low=(url+' '+text).lower()
    if any(x in low for x in ('login.','passport.','手机验证码','登录','sign in')):return 'login_required'
    if any(x in low for x in ('captcha','are you a person or a robot','bot or not','whaleguard')) or status==432:return 'challenge_required'
    if status==429:return 'rate_limited'
    if status in (401,403) or status>=500:return 'access_unavailable'
    if isinstance(body,dict) and (body.get('ret') is False or body.get('code')==-1):return 'access_unavailable'
    return 'parse_error'

async def browser_capture(url,needle=None,click_text=None,fixed_public_source=False,desktop=False):
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        executable=os.environ.get('FRUGAL_BROWSER_EXECUTABLE')
        browser=await p.chromium.launch(headless=True,**({'executable_path':executable} if executable else {}))
        try:
            context=await browser.new_context(**({'locale':'en-US','viewport':{'width':1366,'height':900}} if desktop else {'locale':'zh-CN','viewport':{'width':390,'height':844},'is_mobile':True,'has_touch':True}))
            try:
                page=await context.new_page();captures=[];tasks=[];ready=asyncio.Event()
                if fixed_public_source:
                    from urllib.parse import urlsplit
                    async def source_route(route):
                        request=route.request
                        try:
                            parsed=urlsplit(request.url);host=parsed.hostname or ''
                            permitted=parsed.scheme=='https' and not parsed.username and not parsed.password and parsed.port in (None,443)
                            if request.is_navigation_request() and request.frame==page.main_frame:
                                permitted=permitted and host=='www.trip.com' and parsed.path=='/hot/trip.com-promo-code/'
                            else:
                                permitted=permitted and any(host==d or host.endswith('.'+d) for d in ('trip.com','tripcdn.com','c-ctrip.com','ctrip.com'))
                            if permitted:await route.continue_()
                            else:await route.abort()
                        except (ValueError,AttributeError):await route.abort()
                    await context.route('**/*',source_route)
                async def capture(response):
                    if needle and needle in response.url:
                        try: captures.append(await response.json());ready.set()
                        except Exception: pass
                page.on('response',lambda r:tasks.append(asyncio.create_task(capture(r))))
                response=await page.goto(url,wait_until='domcontentloaded',timeout=20000)
                if needle:
                    try:await asyncio.wait_for(ready.wait(),12)
                    except asyncio.TimeoutError:pass
                else: await page.wait_for_timeout(1500)
                if click_text:
                    await page.get_by_text(click_text,exact=False).first.click(timeout=5000)
                    await page.wait_for_timeout(1500)
                text=await page.locator('body').inner_text(timeout=5000)
                if tasks:await asyncio.gather(*tasks,return_exceptions=True)
                return {'http_status':response.status if response else 0,'url':page.url.split('?')[0],'text':text[:40000],'captures':captures}
            finally:await context.close()
        finally:await browser.close()
