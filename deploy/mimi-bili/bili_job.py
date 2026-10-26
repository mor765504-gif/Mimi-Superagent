#!/usr/bin/env python3
"""One scheduled browsing job: rotate keywords, watch, digest, annotate.

Runs under a systemd timer. Each run takes the next slice of the interest list,
watches three videos, and now and then leaves ONE comment -- on a different
video each time, written against the actual subtitles, with the mention done
through at_name so it really notifies.

History: the first version picked from five fixed sentences and filled the
second count with int(time.time()) %% 40 + 10, and prefixed the nine-odd
characters of the title. That produced "第 18 秒..." and "第 24 秒..." from the
same sentence, and "@蓦然见地" only existed in two of the five, so two thirds of
the comments had no mention at all. Replaced on 10-24.
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HOME = Path("/home/hermes")
BASE = HOME / ".local/share/video-analysis"
STATE = BASE / "state"
DIGEST = BASE / "data/digests"
REPORT = BASE / "data/reports.md"
VENV = str(BASE / "venv/bin/python")
ROUND = None  # Host supplies the installed sibling bili_round.py explicitly.
INTERESTS = HOME / ".hermes/interests.yaml"
CURSOR = STATE / "keyword-cursor.json"
COMMENT_LOG = STATE / "comments.jsonl"
SELF_MID = 3461581950158878          # 念雨骤的
MORAN_MID, MORAN_NAME = "82138191", "蓦然见地"

# Legacy comment_gen lives beside the installed job.
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))




def load_keywords():
    import yaml
    d = yaml.safe_load(INTERESTS.read_text(encoding="utf-8"))
    return d.get("core") or []


def next_slice(kws, n):
    idx = 0
    if CURSOR.exists():
        idx = json.loads(CURSOR.read_text()).get("i", 0)
    out = [kws[(idx + i) % len(kws)] for i in range(n)]
    CURSOR.parent.mkdir(parents=True, exist_ok=True)
    CURSOR.write_text(json.dumps({"i": (idx + n) % len(kws)}))
    return out


def sections(digest_text):
    out = []
    for chunk in re.split(r"^## ", digest_text, flags=re.M)[1:]:
        title = chunk.splitlines()[0].strip()
        author = (re.search(r"- 作者：(.+)", chunk) or [None, ""])[1].strip()
        url = (re.search(r"- 链接：(\S+)", chunk) or [None, ""])[1]
        if not url:
            continue
        out.append({"title": title, "author": author, "url": url})
    return out


def quote_from(digest_text, i, words=140):
    chunk = re.split(r"^## ", digest_text, flags=re.M)[1:][i]
    parts = re.split(r"字幕段：\d+\n\n", chunk)
    text = parts[1] if len(parts) > 1 else chunk
    toks = text.split()
    if len(toks) <= words:
        return text
    import random
    start = random.randrange(0, max(1, len(toks) - words))
    return " ".join(toks[start:start + words])


def log(rec):
    COMMENT_LOG.parent.mkdir(parents=True, exist_ok=True)
    with COMMENT_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def main(*, preferences, identity_provider, authorized, round_path, runner=None) -> int:
    """Existing timer entry. Host supplies current trusted identity and round path.

    No keyword/cursor/file/external work is performed until both guards allow.
    A denied invocation is a reported skip, never an empty successful round.
    """
    def gate():
        identity = identity_provider()
        if (not isinstance(identity, dict) or identity.get('authenticated') is not True
                or not isinstance(identity.get('principal'), str) or not identity['principal'].strip()):
            raise PermissionError('Current trusted scheduled identity required')
        principal, profile = identity['principal'], identity.get('profile')
        decision = preferences.browse_decision(principal, profile)
        if authorized(principal, 'browse') is not True:
            decision = {**decision, 'allowed': False, 'reason': 'source_not_authorized'}
        return identity, {'principal': principal, **decision}

    identity, decision = gate()
    if not decision['allowed']:
        print('ui26_browse=' + json.dumps(decision, sort_keys=True), flush=True)
        return 0
    path = Path(round_path)
    if not path.is_absolute() or not path.is_file():
        raise ValueError('Host must supply the installed absolute bili_round.py path')
    keywords = load_keywords()
    current, decision = gate()
    if current['principal'] != identity['principal'] or current.get('profile') != identity.get('profile'):
        raise PermissionError('Scheduled source identity changed before round')
    print('ui26_browse=' + json.dumps(decision, sort_keys=True), flush=True)
    if not decision['allowed']:
        return 0
    kws = next_slice(keywords, 4)
    print("keywords:", kws, flush=True)
    r = (runner or subprocess.run)([VENV, str(path), json.dumps(kws, ensure_ascii=False), "3", "3"],
                       capture_output=True, text=True, timeout=900,
                       env={**os.environ, "PLAYWRIGHT_BROWSERS_PATH": "/home/hermes/.cache/ms-playwright"})
    print(r.stdout[-1200:], flush=True)
    print(r.stderr[-400:], flush=True)

    if r.returncode != 0:
        raise RuntimeError('Bilibili round failed: exit ' + str(r.returncode))

    found = re.search(r"digest=(\S+)", r.stdout or "")
    digest = Path(found.group(1)) if found else None
    if not digest or not digest.exists():
        REPORT.open("a").write(f"\n## {time.strftime('%F %T')} 空轮\n关键词: {kws}\n")
        return 0

    body = digest.read_text(encoding="utf-8")
    vids = sections(body)
    if not vids:
        REPORT.open("a").write(f"\n## {time.strftime('%F %T')}\n{digest}\n(未解析到视频)\n")
        return 0

    count_file = STATE / "job-runs.txt"
    runs = int(count_file.read_text().strip() or "0") if count_file.exists() else 0
    runs += 1
    count_file.write_text(str(runs))

    comment_line = "(本轮不评论)"
    commented_bv = vids[0]["url"].rstrip("/").split("/")[-1]

    if runs % 3 == 1:
        import bili_api
        import comment_gen

        idx = (runs // 3) % len(vids)
        v = vids[idx]
        bv = v["url"].rstrip("/").split("/")[-1]
        commented_bv = bv
        mode = "top" if (runs // 3) % 2 == 0 else "reply"
        quote = quote_from(body, idx)

        try:
            with bili_api.client(bv) as c:
                target = None
                if mode == "reply":
                    cands = [x for x in bili_api.top_comments(c, bv, 20)
                             if x["mid"] and int(x["mid"]) != SELF_MID
                             and 8 <= len(x["text"]) <= 120 and x["like"] >= 2]
                    if cands:
                        target = cands[(runs // 3) % len(cands)]
                    else:
                        mode = "top"

                text = comment_gen.generate(v["title"], v["author"], quote, target=target)
                if target:
                    rpid = bili_api.post(c, bv, text, [(target["mid"], target["uname"])],
                                         parent=target["rpid"], root=target["root"])
                else:
                    rpid = bili_api.post(c, bv, text, [(MORAN_MID, MORAN_NAME)])
            comment_line = f"{text}  [`{mode}` rpid {rpid}]"
            log({"ts": int(time.time()), "bv": bv, "mode": mode, "text": text,
                 "rpid": rpid, "ok": True, "persona": comment_gen.persona_revision(),
                 "target": (target["uname"] if target else None)})
        except Exception as e:  # noqa: BLE001 - the report is the only observer
            comment_line = f"失败：{type(e).__name__}: {e}"
            log({"ts": int(time.time()), "bv": bv, "mode": mode, "ok": False, "error": str(e)[:300]})

    lines = [f"\n## {time.strftime('%F %T')} 刷完一轮", "",
             f"- 关键词：{', '.join(kws)}",
             f"- 看过：{len(vids)} 条，摘要：`{digest}`",
             f"- 评论：`{commented_bv}` → {comment_line}", ""]
    for v in vids:
        lines.append(f"  - {v['title']}")
    with REPORT.open("a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("report appended:", REPORT, flush=True)
    return 0


def run_automatic(preferences, api, *, principal, profile, keyword,
                  authorized, threshold=None, folder_id=None, author_threshold=None):
    from ui26_preferences import BiliPreferencesConsumer
    return BiliPreferencesConsumer(preferences, api, threshold=threshold,
        author_threshold=author_threshold, folder_id=folder_id, authorized=authorized).browse(principal, profile, keyword)


def rated_video(preferences, api, *, principal, profile, video, score, rating_id,
                authorized, threshold=None, folder_id=None, author_score=None, author_threshold=None):
    from ui26_preferences import BiliPreferencesConsumer
    return BiliPreferencesConsumer(preferences, api, threshold=threshold,
        author_threshold=author_threshold, folder_id=folder_id, authorized=authorized).rated(
            principal, profile, video, score, rating_id, author_score=author_score)


def cli():
    # Only trusted host Python composition may construct these capabilities.
    # No credentials, identity or paths are accepted from a browser/model payload.
    import argparse
    import importlib
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host-factory', required=True, help='installed host module:function returning main keyword arguments')
    args = parser.parse_args()
    module, symbol = args.host_factory.split(':', 1)
    return main(**getattr(importlib.import_module(module), symbol)())


if __name__ == "__main__":
    raise SystemExit(cli())
