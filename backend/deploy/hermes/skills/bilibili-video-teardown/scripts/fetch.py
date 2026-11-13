#!/usr/bin/env python3
"""抓 B 站视频：URL → bvid → 元数据 → 播放流（DASH 合并 / durl 直下）+ 字幕 + 弹幕 + 评论。

用法:
  python fetch.py "<BV号|av号|b23.tv短链|视频页URL>" --out ./片子 \
      [--p 1] [--qn 80] [--cookie "SESSDATA=..."] [--no-danmaku] [--comments 20]

产出（都在 --out 目录）:
  video.mp4     原片（音视频已合并）
  meta.json     扁平元数据（report.py 读它）
  detail.json   view 接口原文
  subtitle.txt  字幕纯文本（有 CC 才有；多数需要登录）
  danmaku.txt   弹幕 <时间秒>\t<内容>，按时间排序（拆解时的观众反应证据）
  comments.txt  热门评论（含 UP 主自己的回复）
  page.png      封面（缩略图，用来确认抓对了没）

不需要浏览器：B 站接口是开放的，走 API 比驱动 Chrome 稳且快（见 references/bilibili-quirks.md）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zlib

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
API = "https://api.bilibili.com"

# qn → 名字，只用于日志
QN_NAME = {
    127: "8K", 126: "杜比视界", 125: "HDR", 120: "4K", 116: "1080P60",
    112: "1080P+", 80: "1080P", 74: "720P60", 64: "720P", 32: "480P", 16: "360P",
}


def log(msg: str) -> None:
    print(msg, flush=True)


def http(url: str, cookie: str = "", referer: str = "https://www.bilibili.com/",
         binary: bool = False, timeout: int = 30, raw: bool = False):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Referer": referer,
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9",
        **({"Cookie": cookie} if cookie else {}),
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
    if binary or raw:
        return data
    return json.loads(data.decode("utf-8", "replace"))


def api(path: str, cookie: str = "") -> dict:
    return http(API + path, cookie=cookie)


# ---- wbi 签名（字幕接口 wbi/v2 必须带，否则 subtitle_url 返回空）----
MIXIN_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40, 61,
    26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36,
    20, 34, 44, 52,
]
_WBI_CACHE: dict[str, tuple[str, str, float]] = {}


def wbi_keys(cookie: str) -> tuple[str, str]:
    """nav 接口里的 img_url/sub_url 文件名拼起来就是 mixin 原料，缓存 10 分钟。"""
    hit = _WBI_CACHE.get(cookie)
    if hit and time.time() - hit[2] < 600:
        return hit[0], hit[1]
    d = api("/x/web-interface/nav", cookie)
    wbi = ((d.get("data") or {}).get("wbi_img") or {})
    img = (wbi.get("img_url") or "").rsplit("/", 1)[-1].split(".")[0]
    sub = (wbi.get("sub_url") or "").rsplit("/", 1)[-1].split(".")[0]
    if img and sub:
        _WBI_CACHE[cookie] = (img, sub, time.time())
    return img, sub


def wbi_query(params: dict, cookie: str) -> str:
    from urllib.parse import urlencode

    img, sub = wbi_keys(cookie)
    if not img or not sub:
        return urlencode(params)
    orig = img + sub
    mixin = "".join(orig[i] for i in MIXIN_TAB if i < len(orig))[:32]
    p = {**params, "wts": int(time.time())}
    clean = [(k, "".join(ch for ch in str(v) if ch not in "!'()*")) for k, v in sorted(p.items())]
    q = urlencode(clean)
    return q + "&w_rid=" + hashlib.md5((q + mixin).encode()).hexdigest()


def api_wbi(path: str, params: dict, cookie: str = "") -> dict:
    return http(f"{API}{path}?{wbi_query(params, cookie)}", cookie=cookie)


def normalize(url: str, cookie: str = "") -> tuple[str, int]:
    """任意形式 → (bvid, 分P号)。b23.tv 短链跟一次 302。"""
    url = url.strip()
    if url.isdigit():
        url = f"https://www.bilibili.com/video/av{url}"
    if re.fullmatch(r"av\d+", url, re.I):
        url = f"https://www.bilibili.com/video/{url}"
    if re.fullmatch(r"BV[0-9A-Za-z]{10}", url):
        return url, 1

    if "b23.tv" in url or "bili2233" in url:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=20) as r:
                url = r.geturl()
            log(f"[*] 短链 → {url}")
        except Exception as e:
            log(f"[!] 短链解析失败：{e}")

    p = 1
    m = re.search(r"[?&]p=(\d+)", url)
    if m:
        p = max(1, int(m.group(1)))

    m = re.search(r"(BV[0-9A-Za-z]{10})", url)
    if m:
        return m.group(1), p
    m = re.search(r"/av(\d+)", url, re.I)
    if m:
        d = api(f"/x/web-interface/view?aid={m.group(1)}", cookie)
        if d.get("code") == 0:
            return d["data"]["bvid"], p
    raise SystemExit(f"[x] 认不出这个链接里的 BV/av 号：{url}")


def pick_video(dash_v: list[dict]) -> dict | None:
    """优先 AVC（兼容性最好），同编码内取最高分辨率。"""
    if not dash_v:
        return None
    def key(s):
        codec = s.get("codecs", "")
        pref = 2 if codec.startswith("avc") else (1 if codec.startswith("hev") or codec.startswith("hvc") else 0)
        return (s.get("height") or 0, pref, s.get("bandwidth") or 0)
    return max(dash_v, key=key)


def pick_audio(dash_a: list[dict]) -> dict | None:
    if not dash_a:
        return None
    # 30280=192k / 30232=132k / 30216=64k，直接按带宽取最大
    return max(dash_a, key=lambda s: s.get("bandwidth") or 0)


def download(url: str, path: str, cookie: str = "", referer: str = "https://www.bilibili.com/") -> int:
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Referer": referer, "Origin": "https://www.bilibili.com",
        **({"Cookie": cookie} if cookie else {}),
    })
    total = 0
    with urllib.request.urlopen(req, timeout=60) as r, open(path, "wb") as f:
        while True:
            chunk = r.read(1 << 18)
            if not chunk:
                break
            f.write(chunk)
            total += len(chunk)
    return total


def ffmpeg() -> str | None:
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        out = subprocess.run([sys.executable, os.path.join(here, "ffbin.py")],
                             capture_output=True, text=True, timeout=20)
        if out.returncode == 0:
            return out.stdout.strip()
    except Exception:
        pass
    return None


def mux(v: str, a: str, out: str) -> bool:
    exe = ffmpeg()
    if not exe:
        log("[!] 没有 ffmpeg，无法合并音视频（装 imageio-ffmpeg 或 brew install ffmpeg）")
        return False
    cmd = [exe, "-hide_banner", "-loglevel", "error", "-y", "-i", v, "-i", a,
           "-c", "copy", "-movflags", "+faststart", out]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        log(f"[!] 合并失败：{r.stderr.strip()[:300]}")
        return False
    return True


def is_mp4(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            return b"ftyp" in f.read(12)
    except OSError:
        return False


def get_streams(bvid: str, cid: str, cookie: str, qn: int) -> tuple[dict, dict]:
    """返回 (播放信息, 用的参数)。先试 DASH（可挑清晰度），退到 durl（单文件 mp4）。"""
    dash = api(f"/x/player/playurl?bvid={bvid}&cid={cid}&qn={qn}&fnval=4048&fnver=0&fourk=1", cookie)
    d = dash.get("data") or {}
    if dash.get("code") == 0 and (d.get("dash") or {}).get("video"):
        return dash, {"mode": "dash"}
    log(f"[!] DASH 不可用（{dash.get('code')} {dash.get('message')}），退到 durl 单文件")
    for plat in ("html5", "pc"):
        r = api(f"/x/player/playurl?bvid={bvid}&cid={cid}&qn={qn}&fnval=1&fnver=0"
                f"&fourk=1&platform={plat}&high_quality=1", cookie)
        if r.get("code") == 0 and (r.get("data") or {}).get("durl"):
            return r, {"mode": "durl", "platform": plat}
    return dash, {"mode": "none"}


def save_subtitle(aid, cid, cookie, out, dur_s: int = 0) -> None:
    """字幕接口有两道坑：① 必须走 wbi 签名，否则 subtitle_url 是空串；
    ② 不校验就会拿到"别的视频"的字幕（实测拿到过一条完全无关的贵阳美食 AI 字幕）。
    所以这里三道关：URL 里必须含 {aid}{cid}、条数非零、末条时间码与片长对得上。"""
    r = api_wbi("/x/player/wbi/v2", {"aid": aid, "cid": cid}, cookie)
    subs = ((r.get("data") or {}).get("subtitle") or {}).get("subtitles") or []
    if not subs:
        log("[!] 没有字幕轨（B 站 CC/AI 字幕要登录才下发，未登录恒为空）")
        return
    pick = next((s for s in subs if str(s.get("lan", "")).startswith("zh")), subs[0])
    u = pick.get("subtitle_url") or ""
    if u.startswith("//"):
        u = "https:" + u
    if not u:
        log("[!] subtitle_url 为空（wbi 签名没生效？）")
        return

    tag = f"{aid}{cid}"
    if tag not in u:
        log(f"[!] 字幕 URL 与当前视频不匹配（找不到 {tag}），拒绝落盘——这是 B 站字幕接口的老坑")
        return

    try:
        body = http(u, cookie, referer="https://www.bilibili.com/")
        items = body.get("body") or []
    except Exception as e:
        log(f"[!] 字幕下载失败：{e}")
        return
    lines = [(float(i.get("from", 0)), str(i.get("content", "")).strip()) for i in items]
    lines = [x for x in lines if x[1]]
    if not lines:
        return

    last = lines[-1][0]
    if dur_s and last > dur_s + 15:
        log(f"[!] 字幕末条 {last:.0f}s 超出片长 {dur_s}s，判定为错文件，不落盘")
        return
    if dur_s and last < dur_s * 0.5:
        log(f"[!] 字幕只覆盖到 {last:.0f}s / 片长 {dur_s}s，可能不全（仍落盘，自行判断）")

    with open(os.path.join(out, "subtitle.txt"), "w", encoding="utf-8") as f:
        for t, s in lines:
            f.write(f"[{int(t)//60:02d}:{int(t)%60:02d}] {s}\n")
    with open(os.path.join(out, "subtitle.srt"), "w", encoding="utf-8") as f:
        for i, (t, s) in enumerate(lines, 1):
            f.write(f"{i}\n{ts(t)} --> {ts(t + 2.5)}\n{s}\n\n")
    log(f"[✓] subtitle.txt  {len(lines)} 条（{pick.get('lan_doc')}，覆盖到 {last:.0f}s）")


def ts(sec: float) -> str:
    h, rem = divmod(int(sec), 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d},000"


def save_danmaku(cid, out) -> None:
    """弹幕是 B 站独有的第二层证据：哪一段观众炸了、哪句被集体吐槽。"""
    try:
        raw = http(f"https://comment.bilibili.com/{cid}.xml", binary=True, raw=True,
                   referer="https://www.bilibili.com/")
        try:
            xml = zlib.decompress(raw).decode("utf-8", "replace")
        except zlib.error:
            try:
                xml = zlib.decompress(raw, -15).decode("utf-8", "replace")
            except zlib.error:
                xml = raw.decode("utf-8", "replace")
    except Exception as e:
        log(f"[!] 弹幕取不到：{e}")
        return
    items = []
    for m in re.finditer(r'<d p="([^"]*)">([^<]*)</d>', xml):
        p = m.group(1).split(",")
        try:
            items.append((float(p[0]), m.group(2)))
        except (ValueError, IndexError):
            continue
    items.sort(key=lambda x: x[0])
    if not items:
        log("[!] 弹幕为空")
        return
    with open(os.path.join(out, "danmaku.txt"), "w", encoding="utf-8") as f:
        for t, s in items:
            f.write(f"{t:.1f}\t{s}\n")
    log(f"[✓] danmaku.txt  {len(items)} 条")


def save_comments(aid, out, want: int, cookie: str) -> None:
    if want <= 0:
        return
    got, page = [], 1
    while len(got) < want and page <= 5:
        r = api(f"/x/v2/reply?type=1&oid={aid}&sort=2&ps=20&pn={page}", cookie)
        if r.get("code") != 0:
            log(f"[!] 评论接口 {r.get('code')} {r.get('message')}")
            break
        reps = (r.get("data") or {}).get("replies") or []
        if not reps:
            break
        for x in reps:
            c = (x.get("content") or {}).get("message", "").replace("\n", " ")
            got.append(f"[赞{x.get('like')}] {(x.get('member') or {}).get('uname')}: {c}")
            for sub in (x.get("replies") or [])[:3]:
                sc = (sub.get("content") or {}).get("message", "").replace("\n", " ")
                got.append(f"   └ {(sub.get('member') or {}).get('uname')}: {sc}")
        page += 1
        time.sleep(0.3)
    if got:
        with open(os.path.join(out, "comments.txt"), "w", encoding="utf-8") as f:
            f.write("\n----\n".join(got[:want * 2]))
        log(f"[✓] comments.txt  {min(len(got), want*2)} 条")


def read_cookie_file(path: str) -> str:
    """一行 'SESSDATA=xxx; bili_jct=xxx' 即可；# 开头是注释，忽略空行。"""
    try:
        with open(os.path.expanduser(path), encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    return line
    except OSError:
        pass
    return ""


COOKIE_FILES = [
    "~/.config/bili-video-teardown/cookie",
    "~/.dsh/.bili-cookie",
]


def resolve_cookie(cli: str, cli_file: str) -> tuple[str, str]:
    """优先级：--cookie > --cookie-file > BILI_COOKIE > 默认路径。返回 (cookie, 来源)。"""
    if cli:
        return cli, "--cookie"
    if cli_file:
        c = read_cookie_file(cli_file)
        return (c, cli_file) if c else ("", "")
    env = os.environ.get("BILI_COOKIE", "")
    if env:
        return env, "BILI_COOKIE"
    for p in COOKIE_FILES:
        c = read_cookie_file(p)
        if c:
            return c, p
    return "", ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--out", default="./video")
    ap.add_argument("--p", type=int, default=0, help="分P号（默认按链接里的 ?p=，否则 1）")
    ap.add_argument("--qn", type=int, default=120, help="想要的清晰度（未登录会被压到 480P）")
    ap.add_argument("--cookie", default="", help="登录态 cookie，如 'SESSDATA=xxx'")
    ap.add_argument("--cookie-file", default="",
                    help="从文件读 cookie；默认会自动找 ~/.config/bili-video-teardown/cookie")
    ap.add_argument("--comments", type=int, default=0, help="抓多少条热门评论（0=不抓）")
    ap.add_argument("--no-danmaku", action="store_true")
    ap.add_argument("--no-subtitle", action="store_true")
    a = ap.parse_args()

    a.cookie, ck_src = resolve_cookie(a.cookie, a.cookie_file)
    if a.cookie:
        log(f"[*] 用登录态：{ck_src}（可拿 1080P + CC 字幕）")
    else:
        log("[*] 无登录态：清晰度封顶 480P，CC 字幕为空（弹幕/评论不受影响）")

    os.makedirs(a.out, exist_ok=True)
    bvid, p = normalize(a.url, a.cookie)
    if a.p:
        p = a.p
    log(f"[*] {bvid}  P{p}")

    v = api(f"/x/web-interface/view?bvid={bvid}", a.cookie)
    if v.get("code") != 0:
        log(f"[x] view 接口失败：{v.get('code')} {v.get('message')}")
        return 1
    data = v["data"]
    pages = data.get("pages") or [{}]
    if p > len(pages):
        log(f"[!] 只有 {len(pages)} P，回落到 P1")
        p = 1
    pg = pages[p - 1]
    cid = str(pg.get("cid") or data.get("cid"))
    aid = data.get("aid")

    with open(os.path.join(a.out, "detail.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    st = data.get("stat") or {}
    log(f"[*] {data.get('title')}")
    log(f"[*] UP：{(data.get('owner') or {}).get('name')}  时长 {pg.get('duration') or data.get('duration')}s  "
        f"cid={cid}")

    # 封面
    try:
        pic = data.get("pic") or ""
        if pic.startswith("//"):
            pic = "https:" + pic
        if pic:
            open(os.path.join(a.out, "page.jpg"), "wb").write(
                http(pic, binary=True, referer="https://www.bilibili.com/"))
    except Exception:
        pass

    play, how = get_streams(bvid, cid, a.cookie, a.qn)
    pd = play.get("data") or {}
    q = pd.get("quality")
    log(f"[*] 清晰度 {q}（{QN_NAME.get(q, '?')}）  方式 {how.get('mode')}")

    video_path = os.path.join(a.out, "video.mp4")
    ok = False
    resolution = ""
    if how["mode"] == "dash":
        dash = pd["dash"]
        vs, au = pick_video(dash.get("video") or []), pick_audio(dash.get("audio") or [])
        if not vs or not au:
            log("[x] DASH 里没有可用的视频/音频轨")
            return 2
        log(f"[*] 视频轨 {vs.get('width')}x{vs.get('height')} {vs.get('codecs')} "
            f"{(vs.get('bandwidth') or 0)//1000}kbps")
        resolution = f"{vs.get('width')}x{vs.get('height')}"
        log(f"[*] 音频轨 {au.get('codecs')} {(au.get('bandwidth') or 0)//1000}kbps")
        tv = os.path.join(a.out, ".v.m4s")
        ta = os.path.join(a.out, ".a.m4s")
        video_downloaded = False
        try:
            n1 = download(vs["baseUrl"], tv, a.cookie)
            video_downloaded = True
            n2 = download(au["baseUrl"], ta, a.cookie)
            log(f"[*] 下载 {n1/1e6:.1f}MB + {n2/1e6:.1f}MB，合并中…")
            ok = mux(tv, ta, video_path)
            ok = bool(ok and os.path.exists(video_path) and is_mp4(video_path))
        finally:
            # Move the completed video before temporary-track cleanup. Keep the
            # failed mux outcome; a silent track is only an extraction fallback.
            if not ok and video_downloaded and is_mp4(tv):
                fallback = os.path.join(a.out, "video_noaudio.mp4")
                os.replace(tv, fallback)
                log(f"[!] 合并失败，保留视频轨（无音频）：{fallback}")
                log(f"抽帧：bash scripts/frames.sh {shlex.quote(fallback)} {shlex.quote(a.out)} auto")
            for t in (tv, ta):
                if os.path.exists(t):
                    os.remove(t)
    elif how["mode"] == "durl":
        urls = [d.get("url") for d in pd["durl"] if d.get("url")]
        parts = []
        for i, u in enumerate(urls, 1):
            tmp = os.path.join(a.out, f".part{i}.mp4")
            n = download(u, tmp, a.cookie)
            log(f"[*] 分段 {i}/{len(urls)}  {n/1e6:.1f}MB")
            parts.append(tmp)
        if len(parts) == 1:
            os.replace(parts[0], video_path)
            ok = True
        elif parts:
            exe = ffmpeg()
            lst = os.path.join(a.out, ".concat.txt")
            with open(lst, "w") as f:
                for t in parts:
                    f.write(f"file '{os.path.abspath(t)}'\n")
            r = subprocess.run([exe, "-hide_banner", "-loglevel", "error", "-y", "-f", "concat",
                                "-safe", "0", "-i", lst, "-c", "copy", video_path],
                               capture_output=True, text=True) if exe else None
            ok = bool(r and r.returncode == 0)
            for t in parts + [lst]:
                if os.path.exists(t):
                    os.remove(t)
    else:
        log("[x] 拿不到播放地址（可能需要大会员/付费/地区限制）")
        return 3

    if not ok or not os.path.exists(video_path) or not is_mp4(video_path):
        log("[x] 落盘的 video.mp4 不是标准 MP4")
        return 4

    size_mb = os.path.getsize(video_path) / 1e6
    log(f"[✓] video.mp4  {size_mb:.1f} MB")

    meta = {
        "bvid": bvid, "aid": aid, "cid": cid, "p": p, "page_title": pg.get("part"),
        "title": data.get("title"), "desc": data.get("desc"),
        "owner": (data.get("owner") or {}).get("name"),
        "owner_mid": (data.get("owner") or {}).get("mid"),
        "pubdate": data.get("pubdate"),
        "duration_s": pg.get("duration") or data.get("duration"),
        "view": st.get("view"), "like": st.get("like"), "coin": st.get("coin"),
        "favorite": st.get("favorite"), "reply": st.get("reply"),
        "danmaku": st.get("danmaku"), "share": st.get("share"),
        "tname": data.get("tname"),
        "quality": q, "quality_name": QN_NAME.get(q, "?"), "resolution": resolution,
        "url": f"https://www.bilibili.com/video/{bvid}" + (f"?p={p}" if p > 1 else ""),
        "fetched_at": int(time.time()),
    }
    with open(os.path.join(a.out, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    if not a.no_subtitle:
        save_subtitle(aid, cid, a.cookie, a.out, int(pg.get("duration") or data.get("duration") or 0))
    if not a.no_danmaku:
        save_danmaku(cid, a.out)
    save_comments(aid, a.out, a.comments, a.cookie)

    log(f"\n下一步：bash scripts/frames.sh {shlex.quote(video_path)} {shlex.quote(a.out)} auto")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
