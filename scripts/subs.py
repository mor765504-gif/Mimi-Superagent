#!/usr/bin/env python3
"""Whitelist-style routing: AI -> Taiwan, blocked -> Hong Kong, everything else direct."""
import base64
import json
import os
import pwd

CRED = "/root/.runcaihub-cred.json"
CFG = "/etc/sing-box/config.json"
DIR = "/srv/runcaihub-subscriptions"
IP = "23.27.96.243"
DOMAIN = "23-27-96-243.sslip.io"
REALITY_SNI = "www.microsoft.com"

TAGS = [
    "bb608ee0f4867225d5c90ef41330107f44bc4cea",
    "0557f37262fd8b8c3a0d0940e16c56a24a6cc6e0",
    "83d1b7ddb3852206cba034b48fbf7757f4887b8a",
]
V6 = {"u1": "2400:8d60:6::a1", "u2": "2400:8d60:6::b2", "u3": "2400:8d60:6::c3"}

GFW_LIST = ("https://raw.githubusercontent.com/ACL4SSR/ACL4SSR/master/Clash/"
            "ProxyGFWlist.list")
CN_LIST = ("https://raw.githubusercontent.com/blackmatrix7/ios_rule_script/master/"
           "rule/Shadowrocket/ChinaMax/ChinaMax.list")

# AI services -> Taiwan (OpenAI blocks Hong Kong IPs, so these must exit elsewhere)
AI_DOMAINS = [
    "openai.com", "chatgpt.com", "oaistatic.com", "oaiusercontent.com", "sora.com",
    "anthropic.com", "claude.ai", "claudeusercontent.com",
    "gemini.google.com", "ai.google.dev", "aistudio.google.com",
    "generativelanguage.googleapis.com", "makersuite.google.com",
    "copilot.microsoft.com", "copilot-proxy.githubusercontent.com",
    "perplexity.ai", "poe.com", "grok.com", "x.ai",
    "character.ai", "huggingface.co", "openrouter.ai", "midjourney.com",
]

cred = json.load(open(CRED))
cfg = json.load(open(CFG))
r = cred["reality"]
tw_pw = next(i for i in cfg["inbounds"] if i["tag"] == "tw-test-in")["password"]
users = cred["users"]
CADDY = pwd.getpwnam("caddy")


def b64(s):
    return base64.b64encode(s.encode()).decode()


def yaml_rules():
    ai = "\n".join(f"  - DOMAIN-SUFFIX,{d},AI" for d in AI_DOMAINS)
    return f"""proxy-groups:
  - name: HK
    type: fallback
    url: http://www.gstatic.com/generate_204
    interval: 300
    proxies: [HK-REALITY-V6, HK-REALITY-V4, HK-HY2, DIRECT]
  - name: AI
    type: select
    proxies: [TW-AI]
rules:
{ai}
  - RULE-SET,private_domain,DIRECT
  - RULE-SET,private_ip,DIRECT,no-resolve
  - RULE-SET,gfw_domain,HK
  - RULE-SET,cn_domain,DIRECT
  - RULE-SET,cn_ip,DIRECT,no-resolve
  - MATCH,DIRECT
rule-providers:
  private_domain:
    type: http
    behavior: domain
    format: mrs
    url: https://raw.githubusercontent.com/MetaCubeX/meta-rules-dat/meta/geo/geosite/private.mrs
    path: ./rules/private_domain.mrs
    interval: 86400
  private_ip:
    type: http
    behavior: ipcidr
    format: mrs
    url: https://raw.githubusercontent.com/MetaCubeX/meta-rules-dat/meta/geo/geoip/private.mrs
    path: ./rules/private_ip.mrs
    interval: 86400
  cn_domain:
    type: http
    behavior: domain
    format: mrs
    url: https://raw.githubusercontent.com/MetaCubeX/meta-rules-dat/meta/geo/geosite/cn.mrs
    path: ./rules/cn_domain.mrs
    interval: 86400
  cn_ip:
    type: http
    behavior: ipcidr
    format: mrs
    url: https://raw.githubusercontent.com/MetaCubeX/meta-rules-dat/meta/geo/geoip/cn.mrs
    path: ./rules/cn_ip.mrs
    interval: 86400
  gfw_domain:
    type: http
    behavior: classical
    format: text
    url: {GFW_LIST}
    path: ./rules/gfw_domain.list
    interval: 86400
"""


DNS_BLOCK = """dns:
  enable: true
  ipv6: true
  enhanced-mode: fake-ip
  nameserver:
    - https://1.1.1.1/dns-query
    - https://8.8.8.8/dns-query
  nameserver-policy:
    'geosite:cn': [223.5.5.5, 114.114.114.114]
"""


def reality_node(name, server):
    return f"""  - name: {name}
    type: vless
    server: {server}
    port: 8445
    uuid: {u['uuid']}
    network: tcp
    tls: true
    udp: true
    flow: xtls-rprx-vision
    servername: {REALITY_SNI}
    client-fingerprint: chrome
    reality-opts:
      public-key: {r['public_key']}
      short-id: {r['short_id']}
"""


def uri(server, name):
    host = f"[{server}]" if ":" in server else server
    return (f"vless://{u['uuid']}@{host}:8445?encryption=none&security=reality"
            f"&sni={REALITY_SNI}&fp=chrome&pbk={r['public_key']}"
            f"&sid={r['short_id']}&type=tcp&flow=xtls-rprx-vision#{name}")


for u, tag in zip(users, TAGS):
    v6 = V6[u["name"]]

    yaml = (f"mixed-port: 7890\nmode: rule\nlog-level: info\nipv6: true\n"
            f"{DNS_BLOCK}proxies:\n"
            + reality_node("HK-REALITY-V6", v6)
            + reality_node("HK-REALITY-V4", IP)
            + f"""  - name: HK-HY2
    type: hysteria2
    server: {DOMAIN}
    port: 443
    password: {u['hy2_password']}
    sni: {DOMAIN}
    skip-cert-verify: false
  - name: TW-AI
    type: ss
    server: {IP}
    port: 8444
    cipher: 2022-blake3-aes-256-gcm
    password: {tw_pw}
    udp: false
{yaml_rules()}""")

    uri_list = "\n".join([
        uri(v6, "HK-REALITY-V6"),
        uri(IP, "HK-REALITY-V4"),
        f"hysteria2://{u['hy2_password']}@{DOMAIN}:443/?sni={DOMAIN}#HK-HY2",
        f"ss://{b64('2022-blake3-aes-256-gcm:' + tw_pw)}@{IP}:8444#TW-AI",
    ])

    ai_conf = "\n".join(f"DOMAIN-SUFFIX,{d},AI" for d in AI_DOMAINS)
    conf = f"""#!name=RuncaiHub {u['name']}
#!desc=AI via Taiwan; blocked sites via Hong Kong; everything else direct.

[General]
bypass-system = true
skip-proxy = 127.0.0.1, localhost, *.local, 169.254.0.0/16, 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16
ipv6 = true
dns-server = https://1.1.1.1/dns-query, https://8.8.8.8/dns-query

[Proxy]
HK-REALITY-V6 = vless, {v6}, 8445, password={u['uuid']}, obfs=none, tls=true, peer={REALITY_SNI}, public-key={r['public_key']}, short-id={r['short_id']}, flow=xtls-rprx-vision, udp-relay=true
HK-REALITY-V4 = vless, {IP}, 8445, password={u['uuid']}, obfs=none, tls=true, peer={REALITY_SNI}, public-key={r['public_key']}, short-id={r['short_id']}, flow=xtls-rprx-vision, udp-relay=true
HK-HY2 = hysteria2, {DOMAIN}, 443, password={u['hy2_password']}, sni={DOMAIN}, skip-cert-verify=false
TW-AI = ss, {IP}, 8444, encrypt-method=2022-blake3-aes-256-gcm, password={tw_pw}, udp-relay=false

[Proxy Group]
HK = select, HK-REALITY-V6, HK-REALITY-V4, HK-HY2, DIRECT
AI = select, TW-AI

[Rule]
{ai_conf}
IP-CIDR,127.0.0.0/8,DIRECT,no-resolve
IP-CIDR,10.0.0.0/8,DIRECT,no-resolve
IP-CIDR,100.64.0.0/10,DIRECT,no-resolve
IP-CIDR,169.254.0.0/16,DIRECT,no-resolve
IP-CIDR,172.16.0.0/12,DIRECT,no-resolve
IP-CIDR,192.168.0.0/16,DIRECT,no-resolve
RULE-SET,{GFW_LIST},HK
RULE-SET,{CN_LIST},DIRECT
GEOIP,CN,DIRECT
FINAL,DIRECT
"""

    for ext, body in (("yaml", yaml),
                      ("txt", base64.b64encode(uri_list.encode()).decode()),
                      ("conf", conf)):
        path = os.path.join(DIR, f"{tag}.{ext}")
        with open(path, "w") as f:
            f.write(body)
        os.chmod(path, 0o640)
        os.chown(path, CADDY.pw_uid, CADDY.pw_gid)

print("routing rewritten: AI->TW, gfw->HK, rest->DIRECT")
print(f"  AI 规则   {len(AI_DOMAINS)} 条（内联，无外部依赖）")
print(f"  gfw 规则  {GFW_LIST.split('/')[-1]} (~7000 条)")
print(f"  cn  规则  {CN_LIST.split('/')[-1]}")
for u, tag in zip(users, TAGS):
    print(f"  {u['name']:<4} https://{DOMAIN}/{tag}.yaml")
