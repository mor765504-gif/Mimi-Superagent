#!/usr/bin/env python3
"""Verify each user can authenticate through their OWN IPv6 entry address."""
import json
import signal
import subprocess
import time

cred = json.load(open("/root/.runcaihub-cred.json"))
r = cred["reality"]
ENTRIES = {
    "u1": "2400:8d60:6::a1",
    "u2": "2400:8d60:6::b2",
    "u3": "2400:8d60:6::c3",
}

for u in cred["users"]:
    srv = ENTRIES[u["name"]]
    port = 11100 + int(u["name"][-1])
    cfg = {
        "log": {"level": "error"},
        "inbounds": [{"type": "socks", "tag": "in", "listen": "127.0.0.1",
                      "listen_port": port}],
        "outbounds": [{
            "type": "vless", "tag": "out", "server": srv, "server_port": 8445,
            "uuid": u["uuid"], "flow": "xtls-rprx-vision",
            "tls": {"enabled": True, "server_name": r["server_name"],
                    "utls": {"enabled": True, "fingerprint": "chrome"},
                    "reality": {"enabled": True, "public_key": r["public_key"],
                                "short_id": r["short_id"]}},
        }],
    }
    p = subprocess.Popen(["sing-box", "run", "-c", "/dev/stdin"],
                         stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, text=True)
    p.stdin.write(json.dumps(cfg))
    p.stdin.close()
    time.sleep(3)
    try:
        o = subprocess.run(
            ["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}", "--max-time", "20",
             "-x", f"socks5h://127.0.0.1:{port}", "https://www.google.com/"],
            capture_output=True, text=True, timeout=28)
        print(f"  {u['name']}  via [{srv}]:8445  ->  {o.stdout.strip() or o.stderr.strip()[:90]}")
    except Exception as e:
        print(f"  {u['name']}  via [{srv}]:8445  ->  ERROR {e}")
    finally:
        p.send_signal(signal.SIGTERM)
        try:
            p.wait(timeout=5)
        except Exception:
            p.kill()
