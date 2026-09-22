#!/usr/bin/env python3
"""Verify every user's REALITY credential actually authenticates."""
import json
import signal
import subprocess
import time

cred = json.load(open("/root/.runcaihub-cred.json"))
r = cred["reality"]

for u in cred["users"]:
    port = 11080 + int(u["name"][-1])
    cfg = {
        "log": {"level": "error"},
        "inbounds": [
            {"type": "socks", "tag": "in", "listen": "127.0.0.1", "listen_port": port}
        ],
        "outbounds": [
            {
                "type": "vless", "tag": "out",
                "server": "127.0.0.1", "server_port": 8445,
                "uuid": u["uuid"], "flow": "xtls-rprx-vision",
                "tls": {
                    "enabled": True,
                    "server_name": r["server_name"],
                    "utls": {"enabled": True, "fingerprint": "chrome"},
                    "reality": {
                        "enabled": True,
                        "public_key": r["public_key"],
                        "short_id": r["short_id"],
                    },
                },
            }
        ],
    }
    p = subprocess.Popen(["sing-box", "run", "-c", "/dev/stdin"],
                         stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, text=True)
    p.stdin.write(json.dumps(cfg))
    p.stdin.close()
    time.sleep(3)
    try:
        o = subprocess.run(
            ["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}", "--max-time", "18",
             "-x", f"socks5h://127.0.0.1:{port}", "https://www.google.com/"],
            capture_output=True, text=True, timeout=25)
        print(f"  {u['name']}  ->  {o.stdout.strip() or o.stderr.strip()[:100]}")
    except Exception as e:
        print(f"  {u['name']}  ->  ERROR {e}")
    finally:
        p.send_signal(signal.SIGTERM)
        try:
            p.wait(timeout=5)
        except Exception:
            p.kill()
