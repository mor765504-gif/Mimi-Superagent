#!/usr/bin/env python3
"""Second pass: drop the SS2022 inbound, give Hysteria2 a masquerade.

Keeps REALITY (primary) and the TW-AI relay. Everything else is preserved
from the credentials file and the existing config.
"""
import json
import os

CRED = "/root/.runcaihub-cred.json"
CFG = "/etc/sing-box/config.json"
CERTDIR = ("/var/lib/caddy/.local/share/caddy/certificates/"
           "acme-v02.api.letsencrypt.org-directory/23-27-96-243.sslip.io")
DOMAIN = "23-27-96-243.sslip.io"

cred = json.load(open(CRED))
cur = json.load(open(CFG))

r = cred["reality"]
users = cred["users"]

tw_in = next(i for i in cur["inbounds"] if i.get("tag") == "tw-test-in")
tw_out = next(o for o in cur["outbounds"] if o.get("tag") == "TW_TEST")

new = {
    "log": {"level": "info", "timestamp": True},
    "inbounds": [
        {
            "type": "hysteria2",
            "tag": "hy2-in",
            "listen": "::",
            "listen_port": 443,
            "users": [{"name": u["name"], "password": u["hy2_password"]}
                      for u in users],
            "masquerade": "https://www.microsoft.com",
            "tls": {
                "enabled": True,
                "server_name": DOMAIN,
                "certificate_path": f"{CERTDIR}/{DOMAIN}.crt",
                "key_path": f"{CERTDIR}/{DOMAIN}.key",
            },
        },
        {
            "type": "vless",
            "tag": "reality-in",
            "listen": "::",
            "listen_port": 8445,
            "users": [
                {"name": u["name"], "uuid": u["uuid"], "flow": "xtls-rprx-vision"}
                for u in users
            ],
            "tls": {
                "enabled": True,
                "server_name": r["server_name"],
                "reality": {
                    "enabled": True,
                    "handshake": {"server": r["server_name"], "server_port": 443},
                    "private_key": r["private_key"],
                    "short_id": [r["short_id"]],
                },
            },
        },
        tw_in,
    ],
    "outbounds": [{"type": "direct", "tag": "direct"}, tw_out],
    "route": {"rules": [{"inbound": ["tw-test-in"], "outbound": "TW_TEST"}]},
}

with open(CFG, "w") as f:
    json.dump(new, f, indent=2)
os.chmod(CFG, 0o600)

print("config written")
for i in new["inbounds"]:
    n = len(i.get("users", [])) or 1
    print(f"  {i['tag']:<12} port={i['listen_port']:<5} users={n}")
