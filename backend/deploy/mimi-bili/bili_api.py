#!/usr/bin/env python3
"""Thin Bilibili API client for the comment side of the browsing job.

Every call needs the logged-in cookie jar, and the jar only resolves correctly
when VIDEO_ANALYSIS_STATE_DIR points at video-analysis/state -- without it the
store comes back empty and Bilibili answers HTTP 412 "request was banned".
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

APP = "/home/hermes/.local/share/video-analysis/app"
if APP not in sys.path:
    sys.path.insert(0, APP)



UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/156.0.0.0 Safari/537.36")


def client(bv: str | None = None) -> httpx.Client:
    import httpx
    from mcp_server.auth import CookieStore
    from mcp_server.storage import Paths
    rows = CookieStore(Paths()).read("bilibili")
    if not rows:
        raise RuntimeError("bilibili cookie store is empty (check VIDEO_ANALYSIS_STATE_DIR)")
    jar = httpx.Cookies()
    for c in rows:
        jar.set(c["name"], c["value"], domain=".bilibili.com")
    ref = f"https://www.bilibili.com/video/{bv}/" if bv else "https://www.bilibili.com/"
    return httpx.Client(cookies=jar, timeout=30, follow_redirects=True,
                        headers={"User-Agent": UA, "Referer": ref,
                                 "Accept": "application/json, text/plain, */*",
                                 "Accept-Language": "zh-CN,zh;q=0.9"})


def _json(r: httpx.Response) -> dict:
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code} (risk control?) on {r.request.url.path}")
    return r.json()


def aid_of(c: httpx.Client, bv: str) -> int:
    body = _json(c.get("https://api.bilibili.com/x/web-interface/view", params={"bvid": bv}))
    aid = (body.get("data") or {}).get("aid")
    if not aid:
        raise RuntimeError(f"no aid for {bv}: {body.get('code')} {body.get('message')}")
    return int(aid)


def top_comments(c: httpx.Client, bv: str, n: int = 20, sort: int = 1) -> list[dict]:
    """sort=1 is 'by like', which is where the replies worth answering sit."""
    aid = aid_of(c, bv)
    body = _json(c.get("https://api.bilibili.com/x/v2/reply",
                       params={"oid": aid, "type": 1, "sort": sort, "ps": min(n, 20), "pn": 1}))
    out = []
    for it in ((body.get("data") or {}).get("replies") or []):
        m = it.get("member") or {}
        out.append({"rpid": it.get("rpid"), "root": it.get("root") or it.get("rpid"),
                    "mid": m.get("mid"), "uname": m.get("uname"),
                    "text": ((it.get("content") or {}).get("message") or "").strip(),
                    "like": it.get("like", 0)})
    return out


def post(c: httpx.Client, bv: str, text: str, ats: list[tuple[int, str]],
         parent: int | None = None, root: int | None = None) -> int:
    csrf = next((ck.value for ck in c.cookies.jar if ck.name == "bili_jct"), None)
    if not csrf:
        raise RuntimeError("no bili_jct cookie, cannot post")
    data = {"oid": aid_of(c, bv), "type": 1, "message": text, "plat": 1,
            "jsonp": "jsonp", "csrf": csrf}
    if ats:
        data["at_name"] = json.dumps([{"mid": int(m), "name": n} for m, n in ats], ensure_ascii=False)
    if parent:
        data["parent"] = int(parent)
    if root:
        data["root"] = int(root)
    body = _json(c.post("https://api.bilibili.com/x/v2/reply/add", data=data))
    if body.get("code") != 0:
        raise RuntimeError(f"post rejected: {body.get('code')} {body.get('message')}")
    d = body.get("data") or {}
    return int(d.get("rpid_str") or d.get("rpid") or 0)


def legacy_cli():
    bv = sys.argv[1] if len(sys.argv) > 1 else "BV1c3na6mE2c"
    with client(bv) as c:
        aid = aid_of(c, bv)
        print("aid", aid)
        for cm in top_comments(c, bv, 8):
            print(f"  {cm['rpid']} {cm['uname'][:10]:10} ♥{cm['like']:<4} {cm['text'][:60]}")


import json
import re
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

    def resolve_video(self, bvid):
        result = self._request('/x/web-interface/view', {'bvid': bvid})
        data = result.get('data')
        if not isinstance(data, dict) or data.get('bvid') != bvid or not isinstance(data.get('owner'), dict):
            raise BiliAPIError('NATIVE_IDENTITY_INVALID')
        return {'content_id': 'bilibili:' + bvid, 'bvid': bvid,
                'aid': _positive(data.get('aid')), 'mid': _positive(data['owner'].get('mid'))}

    def collect(self, aid, folder_id):
        return self._request('/x/v3/fav/resource/deal',
                             {'rid': _positive(aid), 'type': 2,
                              'add_media_ids': _positive(folder_id)}, write=True)

    def follow(self, mid):
        return self._request('/x/relation/modify', {'fid': _positive(mid), 'act': 1, 're_src': 11}, write=True)


def _positive(value):
    if type(value) is int and value > 0:
        return value
    if isinstance(value, str) and re.fullmatch(r'[1-9][0-9]*', value):
        return int(value)
    raise ValueError('Canonical positive native Bilibili ID required')


if __name__ == "__main__":
    legacy_cli()
