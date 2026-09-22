#!/usr/bin/env python3
"""RuncaiHub traffic estimates by source IP, not per-user billing.

  runcaihub-traffic serve     # foreground sampler; activation separately gated
  runcaihub-traffic report    # read last stored sample without contacting the API
  runcaihub-traffic reset     # remove local counters (does not reset API counters)
"""
import json
import math
import os
import sys
import time
import urllib.request

API = "http://127.0.0.1:9090/connections"
STATE = "/var/lib/runcaihub-traffic/state.json"
NAMES = "/etc/runcaihub-traffic-names.json"
INTERVAL = 5
GB = 1024 ** 3


def byte_count(value):
    return type(value) is int and value >= 0


def load():
    try:
        with open(STATE) as f:
            st = json.load(f)
        if (not isinstance(st, dict) or not byte_count(st.get("grand"))
                or not byte_count(st.get("samples")) or not isinstance(st.get("by_ip"), dict)
                or not all(byte_count(b) for b in st["by_ip"].values())):
            raise ValueError("invalid state")
        return st
    except (OSError, ValueError):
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
            value = json.load(f)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def sample(d):
    """Validate the whole payload before allowing it to refresh stored evidence."""
    if (not isinstance(d, dict) or not isinstance(d.get("connections"), list)
            or not byte_count(d.get("downloadTotal")) or not byte_count(d.get("uploadTotal"))):
        raise ValueError("invalid sample")
    cur = {}
    for c in d["connections"]:
        if (not isinstance(c, dict) or not isinstance(c.get("id"), str) or not c["id"]
                or c["id"] in cur or not isinstance(c.get("metadata"), dict)
                or not isinstance(c["metadata"].get("sourceIP"), str)
                or not c["metadata"]["sourceIP"]
                or not byte_count(c.get("upload")) or not byte_count(c.get("download"))):
            raise ValueError("invalid connection")
        cur[c["id"]] = (c["metadata"]["sourceIP"], c["upload"] + c["download"])
    return cur, d["downloadTotal"] + d["uploadTotal"]


def serve():
    st = load()
    seen = {}
    print("runcaihub-traffic: polling configured source every", INTERVAL, "s", flush=True)
    while True:
        try:
            with urllib.request.urlopen(API, timeout=5) as r:
                cur, grand = sample(json.loads(r.read()))
        except Exception:
            # Never log API bodies, URLs, source IPs or exception text.
            st["last_poll_ok"] = False
            save(st)
            print("poll failed: source unavailable or invalid sample (details redacted)",
                  file=sys.stderr, flush=True)
            time.sleep(INTERVAL)
            continue

        for cid, (src, b) in cur.items():
            prev = seen.get(cid, (src, 0))[1]
            if b > prev:
                st["by_ip"][src] = st["by_ip"].get(src, 0) + (b - prev)
        seen = cur
        st["grand"] = grand
        st["samples"] += 1
        st["updated"] = time.time()
        st["last_poll_ok"] = True
        save(st)
        time.sleep(INTERVAL)


def health(st, now):
    if not st.get("samples"):
        return "UNKNOWN"
    updated = st.get("updated")
    if (type(updated) not in (int, float) or not math.isfinite(updated)
            or updated <= 0 or not math.isfinite(now) or now < updated):
        return "UNKNOWN"
    if now - updated > 60:
        return "STALE"
    return "HEALTHY" if st.get("last_poll_ok") is True else "UNKNOWN"


def report():
    st = load()
    state = health(st, time.time())
    print(f"Traffic: {state}")
    print("按 source IP 估计；动态 IP / CGNAT / 轮询遗漏与进程重启均影响归属，不是精确逐用户计费。")
    if not st["samples"]:
        print("无成功样本（数据源未配置、不可访问或状态不可用）；流量未知。")
        return
    label = "fresh sample" if state == "HEALTHY" else "historical / last known"
    total, by_ip = st["grand"], st["by_ip"]
    attributed = sum(by_ip.values())
    print(f"总计(API counter, {label}): {total / GB:.2f} GB ({total} bytes)")
    print(f"按 source IP 估计累计(轮询捕获, {label}): {attributed / GB:.2f} GB")
    print(f"成功采样次数: {st['samples']}")
    if state == "HEALTHY" and total == 0:
        print("current valid zero (fresh API counter; not a measured traffic rate)")
    if not by_ip:
        print("  (尚无可归属的历史记录；不代表所有用户当前零流量)")
        return
    nm = names()
    print(f"  {'客户端 IP':<24} {'用量':>10}  占比 ({label})")
    for ip, b in sorted(by_ip.items(), key=lambda kv: -kv[1]):
        pct = (b / attributed * 100) if attributed else 0
        print(f"  {ip:<24} {b / GB:>8.2f} GB  {pct:>5.1f}%   {nm.get(ip, '')}")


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
