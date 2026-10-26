"""Narrow Bilibili HTTP client for the U08 consumers.

Credentials are host injected. Construction performs no network request. Tests
replace the HTTP boundary; external effects are only reported from API receipts.
The independent legacy bili branch is absent from the fixed main snapshot.
"""
import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class BiliAPIError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__('Bilibili operation failed: ' + str(code))


class BiliAPI:
    def __init__(self, *, cookie='', csrf='', opener=urlopen):
        self._cookie, self._csrf, self._open = cookie, csrf, opener

    def _request(self, path, data, *, write=False):
        headers = {'Accept': 'application/json', 'User-Agent': 'Mozilla/5.0',
                   'Referer': 'https://www.bilibili.com/'}
        if self._cookie:
            headers['Cookie'] = self._cookie
        body = None
        if write:
            if not self._cookie or not self._csrf:
                raise BiliAPIError('SOURCE_AUTH_REQUIRED')
            body = urlencode({**data, 'csrf': self._csrf}).encode()
            headers['Content-Type'] = 'application/x-www-form-urlencoded'
        else:
            path += '?' + urlencode(data)
        request = Request('https://api.bilibili.com' + path, data=body, headers=headers,
                          method='POST' if write else 'GET')
        with self._open(request, timeout=30) as response:
            result = json.load(response)
        if not isinstance(result, dict) or result.get('code') != 0:
            raise BiliAPIError(result.get('code', 'MALFORMED_RESPONSE') if isinstance(result, dict) else 'MALFORMED_RESPONSE')
        return {'code': 0, 'data': result.get('data')}

    def search(self, keyword):
        if not isinstance(keyword, str) or not keyword.strip():
            raise ValueError('A configured search keyword is required')
        return self._request('/x/web-interface/search/type', {'search_type': 'video', 'keyword': keyword})

    def collect(self, aid, folder_id):
        return self._request('/x/v3/fav/resource/deal',
                             {'rid': _positive(aid), 'type': 2,
                              'add_media_ids': _positive(folder_id)}, write=True)

    def follow(self, mid):
        return self._request('/x/relation/modify', {'fid': _positive(mid), 'act': 1, 're_src': 11}, write=True)


def _positive(value):
    if isinstance(value, bool) or not str(value).isdigit() or int(value) <= 0:
        raise ValueError('Positive native Bilibili ID required')
    return int(value)
