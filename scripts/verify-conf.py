#!/usr/bin/env python3
"""Check that every proxy referenced by a [Proxy Group] is defined in [Proxy].

A group naming a node that doesn't exist makes Shadowrocket reject the whole
config, which shows up as "rules silently do nothing". Cheap guard against that.

Subscription IDs are read from the credentials file, never hardcoded.
"""
import json
import os
import re
import sys

CRED = "/root/.runcaihub-cred.json"
DIR = "/srv/runcaihub-subscriptions"
BUILTIN = {"DIRECT", "REJECT", "PROXY"}

try:
    cred = json.load(open(CRED))
except FileNotFoundError:
    sys.exit(f"{CRED} 不存在——这个校验要在服务器上跑")

bad_total = 0


def section(text, name):
    m = re.search(r"\[" + name + r"\](.*?)(?=\n\[|\Z)", text, re.S)
    return m.group(1) if m else ""


for u in cred["users"]:
    tag = u.get("sub_tag")
    if not tag:
        print(f"  {u['name']}: 凭据表里没有 sub_tag，跳过")
        continue

    for variant in ("conf", "conf-safe"):
        path = os.path.join(DIR, f"{tag}.{variant}")
        if not os.path.exists(path):
            print(f"  {u['name']:<4} {variant:<10} 文件不存在")
            continue

        text = open(path).read()
        defined = {l.split("=")[0].strip()
                   for l in section(text, "Proxy").strip().splitlines() if "=" in l}
        bad = []
        for line in section(text, "Proxy Group").strip().splitlines():
            if "=" not in line:
                continue
            gname = line.split("=")[0].strip()
            members = [x.strip() for x in line.split("=", 1)[1].split(",")][1:]
            for m in members:
                if m not in BUILTIN and m not in defined:
                    bad.append(f"{gname} -> {m}")

        bad_total += len(bad)
        status = "无 ✓" if not bad else " / ".join(bad)
        print(f"  {u['name']:<4} {variant:<10} 节点={sorted(defined)}  引用问题: {status}")

sys.exit(1 if bad_total else 0)
