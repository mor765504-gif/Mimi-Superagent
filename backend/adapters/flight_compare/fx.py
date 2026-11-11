"""Bank of China published FX rates (外汇牌价) for showing foreign fares in CNY.

Display only: the original amount stays the canonical fact, and a conversion carries the rate
kind and publish time. Spot selling (现汇卖出价) is what a CNY payer is charged for foreign
currency; cash selling is the fallback where spot is not quoted. No rate means no conversion."""
import html
import re
import time
import urllib.request
from datetime import datetime,timedelta,timezone
from decimal import Decimal,ROUND_HALF_UP,InvalidOperation

BOC_URL='https://www.boc.cn/sourcedb/whpj/'
CST=timezone(timedelta(hours=8))
BOC_NAMES={'阿联酋迪拉姆':'AED','澳大利亚元':'AUD','文莱元':'BND','巴西雷亚尔':'BRL','加拿大元':'CAD','瑞士法郎':'CHF',
    '捷克克朗':'CZK','丹麦克朗':'DKK','欧元':'EUR','英镑':'GBP','港币':'HKD','匈牙利福林':'HUF','印尼卢比':'IDR',
    '以色列谢克尔':'ILS','印度卢比':'INR','日元':'JPY','柬埔寨瑞尔':'KHR','韩国元':'KRW','科威特第纳尔':'KWD',
    '哈萨克斯坦坚戈':'KZT','蒙古图格里克':'MNT','澳门元':'MOP','毛里求斯卢比':'MUR','墨西哥比索':'MXN','林吉特':'MYR',
    '挪威克朗':'NOK','尼泊尔卢比':'NPR','新西兰元':'NZD','菲律宾比索':'PHP','巴基斯坦卢比':'PKR','波兰兹罗提':'PLN',
    '卡塔尔里亚尔':'QAR','罗马尼亚列伊':'RON','塞尔维亚第纳尔':'RSD','卢布':'RUB','沙特里亚尔':'SAR','瑞典克朗':'SEK',
    '新加坡元':'SGD','泰国铢':'THB','土耳其里拉':'TRY','新台币':'TWD','美元':'USD','越南盾':'VND','南非兰特':'ZAR',
    '赞比亚克瓦查':'ZMW'}
KIND_WORDS={'spot_selling':'现汇卖出价','cash_selling':'现钞卖出价'}

def _dec(text):
    try:return Decimal(text) if text else None
    except InvalidOperation:return None

def parse_boc(page):
    """{ISO: {'per_unit': Decimal CNY, 'kind': ..., 'published_at': ISO+08:00}} from the BOC table."""
    rates={}
    for row in re.findall(r'<tr[^>]*>(.*?)</tr>',page,re.S):
        cells=[html.unescape(re.sub(r'<[^>]+>','',c)).strip() for c in re.findall(r'<td[^>]*>(.*?)</td>',row,re.S)]
        if len(cells)<7 or cells[0] not in BOC_NAMES:continue
        spot,cash=_dec(cells[3]),_dec(cells[4])
        per100,kind=(spot,'spot_selling') if spot else (cash,'cash_selling')
        if not per100:continue
        try:published=datetime.strptime(cells[6],'%Y/%m/%d %H:%M:%S').replace(tzinfo=CST).isoformat()
        except ValueError:continue
        rates[BOC_NAMES[cells[0]]]={'per_unit':per100/100,'kind':kind,'published_at':published}
    return rates

def to_cny_minor(amount_minor,minor_unit,rate):
    return int((Decimal(amount_minor)/(Decimal(10)**minor_unit)*rate['per_unit']*100).quantize(Decimal(1),ROUND_HALF_UP))

def describe(currency,rate):
    """One line per currency for the model: 'HKD 1 = CNY 0.8569（中行现汇卖出价 2026-10-02 11:21）'."""
    return '%s 1 = CNY %s（中行%s %s）'%(currency,rate['per_unit'].normalize(),KIND_WORDS[rate['kind']],rate['published_at'][:16].replace('T',' '))

class BocRates:
    """In-process cache; a failed fetch returns {} so callers keep original currencies."""
    def __init__(self,ttl_s=1800,timeout_s=10,fetch=None):
        self.ttl_s=ttl_s;self.timeout_s=timeout_s;self._fetch=fetch or self._http;self._cached=None;self._at=0.0
    def _http(self):
        req=urllib.request.Request(BOC_URL,headers={'User-Agent':'Mozilla/5.0'})
        with urllib.request.urlopen(req,timeout=self.timeout_s) as r:return r.read().decode('utf-8','replace')
    def rates(self,currencies):
        wanted={c for c in currencies if c and c!='CNY'}
        if not wanted:return {}
        if not self._cached or time.monotonic()-self._at>=self.ttl_s:
            try:parsed=parse_boc(self._fetch())
            except Exception:parsed={}
            self._cached = parsed
            if parsed:self._at=time.monotonic()
        return {c:r for c,r in (self._cached or {}).items() if c in wanted}
