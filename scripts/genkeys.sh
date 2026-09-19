#!/bin/bash
# Generate all credentials for runcaihub and store in a root-only JSON file.
# Secrets are never printed to stdout.
set -euo pipefail

OUT=/root/.runcaihub-cred.json
umask 077

command -v python3 >/dev/null || { echo "ERROR: python3 not found"; exit 1; }
command -v sing-box >/dev/null || { echo "ERROR: sing-box not found"; exit 1; }

RK=$(sing-box generate reality-keypair)
PK=$(printf '%s\n' "$RK" | awk '/Private/{print $NF}')
PUB=$(printf '%s\n' "$RK" | awk '/Public/{print $NF}')
[ -n "$PK" ] && [ -n "$PUB" ] || { echo "ERROR: reality-keypair parse failed"; exit 1; }

SID=$(sing-box generate rand --hex 8)

U1=$(sing-box generate uuid)
U2=$(sing-box generate uuid)
U3=$(sing-box generate uuid)

H1=$(sing-box generate rand --base64 24)
H2=$(sing-box generate rand --base64 24)
H3=$(sing-box generate rand --base64 24)

K1=$(sing-box generate rand --base64 32)
K2=$(sing-box generate rand --base64 32)
K3=$(sing-box generate rand --base64 32)

python3 - "$PK" "$PUB" "$SID" "$U1" "$U2" "$U3" "$H1" "$H2" "$H3" "$K1" "$K2" "$K3" <<'PY' > "$OUT"
import json, sys
pk, pub, sid, u1, u2, u3, h1, h2, h3, k1, k2, k3 = sys.argv[1:13]
d = {
    "reality": {
        "private_key": pk,
        "public_key": pub,
        "short_id": sid,
        "server_name": "www.microsoft.com",
    },
    "users": [
        {"name": "u1", "uuid": u1, "hy2_password": h1, "ss2022_key": k1},
        {"name": "u2", "uuid": u2, "hy2_password": h2, "ss2022_key": k2},
        {"name": "u3", "uuid": u3, "hy2_password": h3, "ss2022_key": k3},
    ],
}
json.dump(d, sys.stdout, indent=2)
PY

chmod 600 "$OUT"

python3 - "$OUT" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
print("OK -> " + sys.argv[1])
print("  reality server_name :", d["reality"]["server_name"])
print("  short_id length     :", len(d["reality"]["short_id"]))
print("  public_key length   :", len(d["reality"]["public_key"]))
print("  users               :", ", ".join(u["name"] for u in d["users"]))
print("  keys per user       :", "uuid/hy2_password/ss2022_key")
PY
