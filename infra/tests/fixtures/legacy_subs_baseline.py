#!/usr/bin/env python3
"""Whitelist routing: AI -> Taiwan, blocked -> Hong Kong, everything else direct.

Subscription IDs and IPv6 entries are keyed by user NAME, so adding or removing
a user in the credentials file is enough - no edits needed here.
"""
import base64
import json
import os
import pwd
import argparse
from pathlib import Path
import shutil
import sys
import tempfile
import routing_policy
from urllib.parse import quote
from infra_io import locked, staged_file, exchange_directories, regular_directory, sync_directory
from infra_validation import credentials, require, token, validate_output, EXTENSIONS

CRED = "/root/.runcaihub-cred.json"
CFG = "/etc/sing-box/config.json"
DIR = "/srv/runcaihub-subscriptions"
IP = "23.27.96.243"
DOMAIN = "23-27-96-243.sslip.io"
REALITY_SNI = "www.microsoft.com"

# NOTE: 订阅 ID 和 IPv6 入口地址不在这里硬编码 —— 它们存在
# /root/.runcaihub-cred.json 的每个用户记录里（sub_tag / v6 字段）。
# 那是服务器本地文件，不进 git；否则订阅 URL（=钥匙）会进仓库。

# Source layout: scripts/ beside data/. Installed layout: all modules and
# data/rules/ under the same fixed library directory. Never fetch at runtime.
POLICY_DIR = Path(routing_policy.__file__).resolve().parent
GFW_SNAPSHOT = (routing_policy.GFW_PATH if POLICY_DIR.name == 'scripts'
                else POLICY_DIR / 'data' / 'rules' / 'gfw.list')

AI_DOMAINS = [
    "openai.com", "chatgpt.com", "oaistatic.com", "oaiusercontent.com", "sora.com",
    "anthropic.com", "claude.ai", "claudeusercontent.com",
    "gemini.google.com", "ai.google.dev", "aistudio.google.com",
    "generativelanguage.googleapis.com", "makersuite.google.com",
    "copilot.microsoft.com", "copilot-proxy.githubusercontent.com",
    "perplexity.ai", "poe.com", "grok.com", "x.ai",
    "character.ai", "huggingface.co", "openrouter.ai", "midjourney.com",
]


def b64(s):
    return base64.b64encode(s.encode()).decode()


def yaml_document(u, r, tw_pw, rules):
    def reality(name, server):
        return {'name': name, 'type': 'vless', 'server': server, 'port': 8445,
                'uuid': u['uuid'], 'network': 'tcp', 'tls': True, 'udp': True,
                'flow': 'xtls-rprx-vision', 'servername': REALITY_SNI,
                'client-fingerprint': 'chrome',
                'reality-opts': {'public-key': r['public_key'], 'short-id': r['short_id']}}
    return {
        'mixed-port': 7890, 'mode': 'rule', 'log-level': 'info', 'ipv6': True,
        'dns': dict(routing_policy.mihomo_dns(), **{'enhanced-mode': 'fake-ip', 'ipv6': False}),
        'proxies': [reality('HK-REALITY-V6', u['v6']), reality('HK-REALITY-V4', IP),
                    {'name': 'HK-HY2', 'type': 'hysteria2', 'server': DOMAIN, 'port': 443,
                     'password': u['hy2_password'], 'sni': DOMAIN, 'skip-cert-verify': False},
                    {'name': 'TW-AI', 'type': 'ss', 'server': IP, 'port': 8444,
                     'cipher': '2022-blake3-aes-256-gcm', 'password': tw_pw, 'udp': False}],
        'proxy-groups': [{'name': 'HK', 'type': 'fallback',
                          'url': 'https://www.gstatic.com/generate_204', 'interval': 300,
                          'proxies': ['HK-REALITY-V4', 'HK-REALITY-V6', 'HK-HY2']},
                         {'name': 'AI', 'type': 'select', 'proxies': ['TW-AI']}],
        'rules': rules,
    }


def uri(server, nm, uuid, r):
    host = f"[{server}]" if ":" in server else server
    return (f"vless://{uuid}@{host}:8445?encryption=none&security=reality"
            f"&sni={REALITY_SNI}&fp=chrome&pbk={r['public_key']}"
            f"&sid={r['short_id']}&type=tcp&flow=xtls-rprx-vision#{nm}")


def render(cred, cfg):
    users = credentials(cred)
    r = cred['reality']
    relay = [i for i in cfg['inbounds'] if i.get('tag') == 'tw-test-in']
    require(len(relay) == 1 and relay[0].get('type') == 'shadowsocks', 'unsupported TW-AI inbound')
    tw_pw = relay[0]['password']
    require(token(tw_pw), 'invalid TW-AI password')
    # Load and verify once before any user is rendered or published.
    gfw = routing_policy.load_gfw_snapshot(GFW_SNAPSHOT)
    mihomo_rules = routing_policy.build_mihomo_rules(gfw, AI_DOMAINS, subscription_host=DOMAIN)
    shadowrocket_rules = '\n'.join(routing_policy.build_shadowrocket_rules(
        gfw, AI_DOMAINS, subscription_host=DOMAIN))
    outputs = {}
    for u in users:
        tag = u['sub_tag']
        v6 = u['v6']
        yaml = json.dumps(yaml_document(u, r, tw_pw, mihomo_rules), indent=2) + '\n'
        uri_list = '\n'.join([
            uri(v6, 'HK-REALITY-V6', u['uuid'], r),
            uri(IP, 'HK-REALITY-V4', u['uuid'], r),
            f"hysteria2://{quote(u['hy2_password'], safe='')}@{DOMAIN}:443/?sni={DOMAIN}#HK-HY2",
            f"ss://{b64('2022-blake3-aes-256-gcm:' + tw_pw)}@{IP}:8444#TW-AI",
        ])
        head = f"""#!name=RuncaiHub {u['name']}
#!desc=AI via Taiwan; blocked sites via Hong Kong; everything else direct.

[General]
bypass-system = true
skip-proxy = 127.0.0.1, localhost, *.local, 169.254.0.0/16, 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16
ipv6 = true
dns-server = https://1.1.1.1/dns-query, https://8.8.8.8/dns-query

[Proxy]
"""
        reality_v6 = (f"HK-REALITY-V6 = vless, {v6}, 8445, password={u['uuid']}, obfs=none, "
                      f"tls=true, peer={REALITY_SNI}, public-key={r['public_key']}, "
                      f"short-id={r['short_id']}, flow=xtls-rprx-vision, udp-relay=true\n")
        reality_v4 = (f"HK-REALITY-V4 = vless, {IP}, 8445, password={u['uuid']}, obfs=none, "
                      f"tls=true, peer={REALITY_SNI}, public-key={r['public_key']}, "
                      f"short-id={r['short_id']}, flow=xtls-rprx-vision, udp-relay=true\n")
        hy2 = (f"HK-HY2 = hysteria2, {DOMAIN}, 443, password={u['hy2_password']}, "
               f"sni={DOMAIN}, skip-cert-verify=false\n")
        twai = (f"TW-AI = ss, {IP}, 8444, encrypt-method=2022-blake3-aes-256-gcm, "
                f"password={tw_pw}, udp-relay=false\n")
        def tail(hk_members):
            return f"""
[Proxy Group]
HK = select, {hk_members}
AI = select, TW-AI

[Rule]
{shadowrocket_rules}
"""
        # 常规版：HK 走 REALITY（语法未实测）
        conf = (head + reality_v6 + reality_v4 + hy2 + twai
                + tail("HK-REALITY-V4, HK-REALITY-V6, HK-HY2"))
        # 保险版：去掉 REALITY 行，HK 只走 Hysteria2（语法取自原可用配置）
        #         组的成员必须与 [Proxy] 里实际定义的节点一致，否则火箭会拒绝整个配置
        conf_safe = head + hy2 + twai + tail("HK-HY2")

        for ext, body in (('yaml', yaml), ('txt', b64(uri_list)),
                          ('conf', conf), ('conf-safe', conf_safe)):
            outputs[f'{tag}.{ext}'] = body
    return outputs


def publish(cred_path, config_path, directory, owner):
    directory = Path(directory).absolute()
    with locked(str(cred_path) + '.lock'):
        regular_directory(directory)
        with open(cred_path) as source:
            cred = json.load(source)
        with open(config_path) as source:
            cfg = json.load(source)
        outputs = render(cred, cfg)
        # Staging parent is 0700 outside the served directory. After the swap,
        # the retired generation is protected here until cleanup completes.
        temp = tempfile.mkdtemp(prefix='.runcaihub-sub-', dir=directory.parent)
        committed = False
        try:
            candidate = Path(temp) / 'generation'
            candidate.mkdir(mode=0o755)
            for old in directory.iterdir():
                require(old.is_file() and not old.is_symlink(), 'unexpected subscription directory entry')
                if old.suffix[1:] not in EXTENSIONS:
                    shutil.copy2(old, candidate / old.name)
                    os.chown(candidate / old.name, old.stat().st_uid, old.stat().st_gid)
            for name, body in outputs.items():
                dest = candidate / name
                with staged_file(dest, body, mode=0o640, owner=owner) as temp_file:
                    # Validate what was actually written, not only the in-memory string.
                    validate_output(name.rsplit('.', 1)[1], temp_file.read_text())
                    os.replace(temp_file, dest)
            os.chmod(candidate, directory.stat().st_mode & 0o777)
            os.chown(candidate, directory.stat().st_uid, directory.stat().st_gid)
            sync_directory(candidate)
            exchange_directories(candidate, directory)
            committed = True
            # Publication has committed. Do not misreport it as "not published"
            # if a later durability sync or retired-generation cleanup fails.
            try:
                sync_directory(directory.parent)
                sync_directory(Path(temp))
            except OSError:
                print('WARNING: subscriptions published; directory durability sync failed', file=sys.stderr)
        finally:
            try:
                shutil.rmtree(temp)
            except OSError:
                if committed:
                    print('WARNING: subscriptions published; private retired generation cleanup incomplete', file=sys.stderr)
                else:
                    print('WARNING: private staging cleanup incomplete; production directory unchanged', file=sys.stderr)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--credentials', default=CRED)
    parser.add_argument('--config', default=CFG)
    parser.add_argument('--directory', default=DIR)
    parser.add_argument('--owner', type=int, help='numeric owner; defaults to caddy')
    parser.add_argument('--group', type=int, help='numeric group; defaults to caddy')
    args = parser.parse_args()
    try:
        require((args.owner is None) == (args.group is None), 'provide both owner and group')
        if args.owner is None:
            caddy = pwd.getpwnam('caddy')
            owner = (caddy.pw_uid, caddy.pw_gid)
        else:
            owner = (args.owner, args.group)
        publish(args.credentials, args.config, args.directory, owner)
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        print('ERROR: subscriptions not published; check inputs, validation and atomic exchange support locally', file=sys.stderr)
        return 1
    print('OK: all users and formats validated; subscription directory atomically published')
    return 0


if __name__ == '__main__':
    sys.exit(main())
