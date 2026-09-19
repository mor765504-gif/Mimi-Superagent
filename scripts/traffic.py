#!/usr/bin/env python3
"""RuncaiHub traffic accounting.

Polls sing-box's Clash API and accumulates bytes per client public IP, so you
can see who is consuming the monthly allowance. Attribution is by source IP
(each user's own network), since the Clash API does not expose the proxy user.

  runcaihub-traffic serve     # foreground; run under systemd
  runcaihub-traffic report    # print the running totals
  runcaihub-traffic reset     # zero the counters
"""
import json
import os
import sys
import time
import urllib.request

API = "http://127.0.0.1:9090/connections"
STATE = "/var/lib/runcaihub-traffic/state.json"
NAMES = "/etc/runcaihub-traffic-names.json"
INTERVAL = 5

GB = 1024 ** 3


def load():
    try:
        with open(STATE) as f:
            return json.load(f)
    except Exception:
        return {"by_ip": {}, "grand": 0, "samples": 0, "started": time.time()}


def save(st):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f, indent=2)
    os.replace(tmp, STATE)


def names():
    try:
        with open(NAMES) as f:
            return json.load(f)
    except Exception:
        return {}


def serve():
    st = load()
    seen = {}
    print("runcaihub-traffic: polling", API, "every", INTERVAL, "s", flush=True)
    while True:
        try:
            with urllib.request.urlopen(API, timeout=5) as r:
                d = json.loads(r.read())
        except Exception as e:
            print("poll failed:", e, file=sys.stderr, flush=True)
            time.sleep(INTERVAL)
            continue

        cur = {}
        for c in d.get("connections") or []:
            cid = c.get("id")
            if not cid:
                continue
            meta = c.get("metadata") or {}
            src = meta.get("sourceIP") or "unknown"
            cur[cid] = (src, (c.get("upload") or 0) + (c.get("download") or 0))

        for cid, (src, b) in cur.items():
            prev = seen.get(cid, (src, 0))[1]
            if b > prev:
                st["by_ip"][src] = st["by_ip"].get(src, 0) + (b - prev)
        seen = cur

        st["grand"] = (d.get("downloadTotal") or 0) + (d.get("uploadTotal") or 0)
        st["samples"] = st.get("samples", 0) + 1
        st["updated"] = time.time()
        save(st)
        time.sleep(INTERVAL)


def report():
    st = load()
    nm = names()
    total = st.get("grand", 0)
    by_ip = st.get("by_ip", {})
    attributed = sum(by_ip.values())

    print(f"总计(自 sing-box 启动): {total / GB:.2f} GB")
    print(f"按用户归属(轮询捕获):   {attributed / GB:.2f} GB")
    print(f"统计起点: {time.strftime('%Y-%m-%d %H:%M', time.localtime(st.get('started', 0)))}"
          f"   采样次数: {st.get('samples', 0)}")
    print()
    if not by_ip:
        print("  (还没有捕获到归属流量)")
        return
    print(f"  {'客户端 IP':<24} {'用量':>10}  占比")
    for ip, b in sorted(by_ip.items(), key=lambda kv: -kv[1]):
        pct = (b / attributed * 100) if attributed else 0
        label = nm.get(ip, "")
        print(f"  {ip:<24} {b / GB:>8.2f} GB  {pct:>5.1f}%   {label}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "report"
    if cmd == "serve":
        serve()
    elif cmd == "report":
        report()
    elif cmd == "reset":
        if os.path.exists(STATE):
            os.remove(STATE)
        print("counters reset")
    else:
        print(__doc__)
        sys.exit(1)
