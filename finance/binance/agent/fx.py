"""USD/CNY rate for the DCA plan: Yahoo USDCNY=X first, Bank of China 现汇卖出价 as fallback,
then the last good value (marked stale). Never invents a rate. USDT/USDC count as 1 USD.
"""
import html
import json
import os
import re
import time
import urllib.request

YAHOO = 'https://query1.finance.yahoo.com/v8/finance/chart/USDCNY=X?range=1d&interval=1d'
BOC = 'https://www.boc.cn/sourcedb/whpj/'
UA = {'User-Agent': 'Mozilla/5.0'}
SANE = (5.0, 10.0)  # a USD/CNY outside this range is a parse error, not a rate


class FxUnavailable(Exception):
    pass


def http_get(url, timeout=10):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as resp:
        return resp.read().decode('utf-8', errors='replace')


def parse_yahoo(body):
    meta = json.loads(body)['chart']['result'][0]['meta']
    return float(meta['regularMarketPrice']), int(meta['regularMarketTime'])


def parse_boc(body):
    """USD row of the 中行外汇牌价 table -> (现汇卖出价 per 1 USD, 'YYYY/MM/DD HH:MM:SS')."""
    for row in re.findall(r'<tr[^>]*>(.*?)</tr>', body, re.S):
        cells = [html.unescape(re.sub(r'<[^>]+>', '', c)).strip() for c in re.findall(r'<td[^>]*>(.*?)</td>', row, re.S)]
        if cells and cells[0] == '美元' and len(cells) >= 7:
            return float(cells[3]) / 100, cells[6]
    raise ValueError('USD row not found')


class FxRate:
    def __init__(self, cache_path, get=http_get, clock=time.time):
        self.cache_path, self._get, self._clock = cache_path, get, clock

    def usd_cny(self):
        errors = []
        for name, fetch in (('Yahoo USDCNY=X', self._yahoo), ('中行牌价 现汇卖出价', self._boc)):
            try:
                rate, as_of = fetch()
                if not SANE[0] < rate < SANE[1]:
                    raise ValueError('rate %s out of range' % rate)
                result = {'rate': round(rate, 4), 'source': name, 'as_of': as_of, 'stale': False}
                self._save(result)
                return result
            except Exception as exc:  # noqa: BLE001 -- any failure moves on to the next source
                errors.append('%s: %s' % (name, type(exc).__name__))
        cached = self._load()
        if cached:
            return dict(cached, stale=True, errors=errors)
        raise FxUnavailable('no USD/CNY rate available (%s)' % '; '.join(errors))

    def _yahoo(self):
        rate, ts = parse_yahoo(self._get(YAHOO))
        return rate, time.strftime('%Y-%m-%d %H:%M', time.gmtime(ts + 8 * 3600)) + ' +08'

    def _boc(self):
        rate, stamp = parse_boc(self._get(BOC))
        return rate, stamp + ' +08'

    def _save(self, result):
        tmp = self.cache_path + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(result, f)
        os.replace(tmp, self.cache_path)

    def _load(self):
        try:
            with open(self.cache_path) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None
