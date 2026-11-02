#!/usr/bin/env python3
"""Whitelist routing: AI -> Korea, blocked -> Hong Kong, everything else direct.

Subscription IDs and IPv6 entries are keyed by user NAME, so adding or removing
a user in the credentials file is enough - no edits needed here.
"""
import base64
import json
import hashlib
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
from infra_validation import (credentials, require, validate_output, validate_subscription,
                              subscription_mode, subscription_identities, kr_password, hy2_obfs_password,
                              EXTENSIONS,
                              RULES_GROUP_OPTIONS, RULES_FILTERS)
from buildconfig import baseline_hashes

CRED = "/root/.runcaihub-cred.json"
CFG = "/etc/sing-box/config.json"
DIR = "/srv/runcaihub-subscriptions"
IP = "103.69.128.18"
DOMAIN = "103-69-128-18.sslip.io"
# A Hong Kong site that mainland users reach (TLS 1.3 + h2, <1 ms from the VPS) and that is not
# a common REALITY target. www.microsoft.com was dropped on 2026-09-27 as the most-used target.
REALITY_SNI = "www.cathaypacific.com"
# V2 HY2: Salamander obfuscation (password in the private credentials file) and UDP port
# hopping; the server redirects this range to 443 (runcaihub-hy2-hop). Mihomo only: the
# share-link and Shadowrocket formats keep the single port until hopping is verified there.
HY2_HOP_PORTS = "20000-40000"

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
    "anthropic.com", "claude.ai", "claude.com", "claudeusercontent.com",
    "gemini.google.com", "ai.google.dev", "aistudio.google.com",
    "generativelanguage.googleapis.com", "makersuite.google.com",
    "copilot.microsoft.com", "copilot-proxy.githubusercontent.com",
    "perplexity.ai", "poe.com", "grok.com", "x.ai",
    "character.ai", "huggingface.co", "openrouter.ai", "midjourney.com",
]

# Overseas services that mainland lists misclassify as domestic. Lark
# (international) is ICP-registered, so geosite:cn carries larksuite.com and
# mainland-aware clients sent it DIRECT, although it is served from SG/JP.
# The keyword covers larksuite.com, larksuitecdn.com, larksuiteimg.com and the
# ttdns aliases. ibyteimg.com and byteoversea.net are ByteDance's overseas-only
# CDNs (v2fly marks them @!cn) that the GFW snapshot does not carry, so without
# them the base subscription's MATCH,DIRECT sent them direct; byteoversea.com
# and ibytedtos.com are already in the snapshot. Mainland Feishu (feishu.cn,
# feishucdn.com, larkoffice.com) is deliberately left alone.
HK_RULES = [
    "DOMAIN-KEYWORD,larksuite",
    "DOMAIN-SUFFIX,ibyteimg.com",
    "DOMAIN-SUFFIX,byteoversea.net",
]


def b64(s):
    return base64.b64encode(s.encode()).decode()


def hy2_node(name, identity, obfs):
    return {'name': name, 'type': 'hysteria2', 'server': DOMAIN, 'port': 443,
            'ports': HY2_HOP_PORTS, 'password': identity['hy2_password'],
            'obfs': 'salamander', 'obfs-password': obfs,
            'sni': DOMAIN, 'skip-cert-verify': False}


def hy2_uri(name, identity, obfs=None):
    extra = f"&obfs=salamander&obfs-password={quote(obfs, safe='')}" if obfs else ''
    return f"hysteria2://{quote(identity['hy2_password'], safe='')}@{DOMAIN}:443/?sni={DOMAIN}{extra}#{name}"


def hy2_conf(name, identity, obfs=None):
    extra = f", obfs=salamander, obfs-password={obfs}" if obfs else ''
    return (f"{name} = hysteria2, {DOMAIN}, 443, password={identity['hy2_password']}, "
            f"sni={DOMAIN}, skip-cert-verify=false{extra}\n")


def yaml_document(u, r, kr_pw, rules, mode='legacy', ai=None, obfs=None):
    def reality(name, server, identity=u):
        return {'name': name, 'type': 'vless', 'server': server, 'port': 8445,
                'uuid': identity['uuid'], 'network': 'tcp', 'tls': True, 'udp': True,
                'flow': 'xtls-rprx-vision', 'servername': REALITY_SNI,
                'client-fingerprint': 'chrome',
                'reality-opts': {'public-key': r['public_key'], 'short-id': r['short_id']}}
    document = {
        'mixed-port': 7890, 'mode': 'rule', 'log-level': 'info', 'ipv6': True,
        'dns': dict(routing_policy.mihomo_dns(), **{'enhanced-mode': 'fake-ip', 'ipv6': False}),
        'proxies': [reality('HK-REALITY-V6', u['v6']), reality('HK-REALITY-V4', IP),
                    {'name': 'HK-HY2', 'type': 'hysteria2', 'server': DOMAIN, 'port': 443,
                     'password': u['hy2_password'], 'sni': DOMAIN, 'skip-cert-verify': False}]
                   + ([{'name': 'KR-AI', 'type': 'ss', 'server': IP, 'port': 8444,
                        'cipher': '2022-blake3-aes-256-gcm', 'password': kr_pw, 'udp': False}]
                      if kr_pw else []),
        'proxy-groups': [{'name': 'HK', 'type': 'fallback',
                          'url': 'https://www.gstatic.com/generate_204', 'interval': 300,
                          'proxies': ['HK-REALITY-V4', 'HK-REALITY-V6', 'HK-HY2']},
                         {'name': 'AI', 'type': 'select', 'proxies': ['KR-AI']}],
        'rules': rules,
    }

    if mode == 'v2':
        # V2 has no per-user IPv6 entries: no mainland client ever reached them (2026-09-26).
        # V2 has no SS2022 KR-AI node either: port 8444 drew replay probes and was closed (2026-09-26).
        _hk6, hk4, _hkhy = document['proxies']
        document['proxies'] = [hk4, hy2_node('HK-HY2', u, obfs),
            reality('AI-REALITY-V4', IP, ai), hy2_node('AI-HY2', ai, obfs)]
        document['proxy-groups'][0]['proxies'] = ['HK-REALITY-V4', 'HK-HY2']
        document['proxy-groups'][1]['proxies'] = ['AI-AUTO']
        document['proxy-groups'].append({
            'name': 'AI-AUTO', 'type': 'fallback',
            'proxies': ['AI-REALITY-V4', 'AI-HY2'],
            'url': 'https://www.gstatic.com/generate_204', 'interval': 60,
            'timeout': 5000, 'max-failed-times': 2, 'lazy': True})
    return document


def uri(server, nm, uuid, r, *, encode_identity=False):
    host = f"[{server}]" if ":" in server else server
    uuid = quote(uuid, safe='') if encode_identity else uuid
    return (f"vless://{uuid}@{host}:8445?encryption=none&security=reality"
            f"&sni={REALITY_SNI}&fp=chrome&pbk={r['public_key']}"
            f"&sid={r['short_id']}&type=tcp&flow=xtls-rprx-vision#{nm}")


def render(cred, cfg):
    users = credentials(cred)
    mode = subscription_mode(cred)
    identities = subscription_identities(cred)
    r = cred['reality']
    require(r['server_name'] == REALITY_SNI, 'unsupported subscription REALITY server name')
    # Only the legacy rollback format still carries the SS2022 KR-AI node on 8444.
    kr_pw = kr_password(cfg) if mode == 'legacy' else None
    obfs = hy2_obfs_password(cred) if mode == 'v2' else None
    # Load and verify once before any user is rendered or published.
    gfw = routing_policy.load_gfw_snapshot(GFW_SNAPSHOT)
    # V2 sends the server's own IP DIRECT (legacy output stays byte-identical).
    direct = [IP] if mode == 'v2' else []
    mihomo_rules = routing_policy.build_mihomo_rules(
        gfw, AI_DOMAINS, subscription_host=DOMAIN, hk_rules=HK_RULES, direct_ips=direct)
    shadowrocket_rules = '\n'.join(routing_policy.build_shadowrocket_rules(
        gfw, AI_DOMAINS, subscription_host=DOMAIN, hk_rules=HK_RULES, direct_ips=direct))
    outputs = {}
    for u in users:
        tag = u['sub_tag']
        v6 = u['v6']
        ai = identities.get(u['name'] + '-ai') if mode == 'v2' else None
        yaml = json.dumps(yaml_document(u, r, kr_pw, mihomo_rules, mode, ai, obfs), indent=2) + '\n'
        uri_list = '\n'.join([
            uri(v6, 'HK-REALITY-V6', u['uuid'], r, encode_identity=mode == 'v2'),
            uri(IP, 'HK-REALITY-V4', u['uuid'], r, encode_identity=mode == 'v2'),
            hy2_uri('HK-HY2', u),
        ] + ([f"ss://{b64('2022-blake3-aes-256-gcm:' + kr_pw)}@{IP}:8444#KR-AI"] if kr_pw else []))
        general = f"""[General]
bypass-system = true
skip-proxy = 127.0.0.1, localhost, *.local, 169.254.0.0/16, 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16
ipv6 = true
dns-server = system, 223.5.5.5, 119.29.29.29
"""
        head = f"""#!name=RuncaiHub {u['name']}
#!desc=AI via Korea; blocked sites via Hong Kong; everything else direct.

{general}
[Proxy]
"""
        # Rules only: Shadowrocket takes the nodes from the .txt subscription
        # (standard share links) and these groups pick them by name. Mainland
        # IPs go direct and everything else through HK, as on the u1 Mac.
        filters = {name: (f if isinstance(f, str) else f[mode]) for name, f in RULES_FILTERS.items()}
        rules = shadowrocket_rules.splitlines()
        require(rules[-1] == 'FINAL,DIRECT', 'unexpected Shadowrocket terminal rule')
        rules_conf = (f"""#!name=RuncaiHub {u['name']} rules
#!desc=Rules only. Nodes come from the RuncaiHub subscription; AI via Korea, mainland direct, rest via Hong Kong.

{general}
[Proxy Group]
"""
            + ''.join(f"{name} = url-test, {RULES_GROUP_OPTIONS}, policy-regex-filter={f}\n"
                      for name, f in filters.items())
            + '\n[Rule]\n' + '\n'.join(rules[:-1] + ['GEOIP,CN,DIRECT', 'FINAL,HK']) + '\n')
        def conf_reality(name, server, identity):
            return (f"{name} = vless, {server}, 8445, password={identity['uuid']}, obfs=none, "
                    f"tls=true, peer={REALITY_SNI}, public-key={r['public_key']}, "
                    f"short-id={r['short_id']}, flow=xtls-rprx-vision, udp-relay=true\n")
        reality_v6 = conf_reality('HK-REALITY-V6', v6, u)
        reality_v4 = conf_reality('HK-REALITY-V4', IP, u)
        hy2 = hy2_conf('HK-HY2', u, obfs)
        krai = (f"KR-AI = ss, {IP}, 8444, encrypt-method=2022-blake3-aes-256-gcm, "
                f"password={kr_pw}, udp-relay=false\n") if kr_pw else ''
        def tail(hk_members, ai_members='KR-AI'):
            return f"""
[Proxy Group]
HK = select, {hk_members}
AI = select, {ai_members}

[Rule]
{shadowrocket_rules}
"""
        # 常规版：HK 走 REALITY（语法未实测）
        conf = (head + reality_v6 + reality_v4 + hy2 + krai
                + tail("HK-REALITY-V4, HK-REALITY-V6, HK-HY2"))
        # 保险版：去掉 REALITY 行，HK 只走 Hysteria2（语法取自原可用配置）
        #         组的成员必须与 [Proxy] 里实际定义的节点一致，否则火箭会拒绝整个配置
        conf_safe = head + hy2 + krai + tail("HK-HY2")
        if mode == 'v2':
            ai_v4 = conf_reality('AI-REALITY-V4', IP, ai)
            ai_hy = hy2_conf('AI-HY2', ai, obfs)
            conf = (head + reality_v4 + hy2 + ai_v4 + ai_hy
                    + tail('HK-REALITY-V4, HK-HY2', 'AI-REALITY-V4, AI-HY2'))
            conf_safe = head + hy2 + ai_hy + tail('HK-HY2', 'AI-HY2')
            legacy_lines = uri_list.splitlines()
            uri_list = '\n'.join([legacy_lines[1], hy2_uri('HK-HY2', u, obfs),
                uri(IP, 'AI-REALITY-V4', ai['uuid'], r, encode_identity=True),
                hy2_uri('AI-HY2', ai, obfs)])

        for ext, body in (('yaml', yaml), ('txt', b64(uri_list)),
                          ('conf', conf), ('conf-safe', conf_safe), ('rules.conf', rules_conf)):
            outputs[f'{tag}.{ext}'] = body
    return outputs


def publish_unlocked(cred_path, config_path, directory, owner, *, expected_baseline):
    """Caller holds the credential lock; bind both inputs at entry and pre-swap.

    Like buildconfig, this is cooperative locking, not protection against
    arbitrary noncooperating writes or a cross-file transaction.
    """
    directory = Path(directory).absolute()
    regular_directory(directory)
    require(isinstance(expected_baseline, dict)
            and set(expected_baseline) == {'credentials', 'config'}, 'missing publication baseline')
    cred_bytes, cfg_bytes = Path(cred_path).read_bytes(), Path(config_path).read_bytes()
    actual = {'credentials': hashlib.sha256(cred_bytes).hexdigest(),
              'config': hashlib.sha256(cfg_bytes).hexdigest()}
    require(actual == expected_baseline, 'publication baseline changed; original retained')
    cred, cfg = json.loads(cred_bytes), json.loads(cfg_bytes)
    outputs = render(cred, cfg)
    users = {u['sub_tag']: u for u in credentials(cred)}
    require(set(outputs) == {tag + '.' + ext for tag in users for ext in EXTENSIONS},
            'incomplete subscription generation')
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
                tag, ext = name.split('.', 1)  # tags have no dot; 'rules.conf' does
                text = temp_file.read_text()
                # Preserve the original two-argument failure-injection hook.
                validate_output(ext, text)
                validate_subscription(ext, text, cred=cred, cfg=cfg, user=users[tag])
                os.replace(temp_file, dest)
        os.chmod(candidate, directory.stat().st_mode & 0o777)
        os.chown(candidate, directory.stat().st_uid, directory.stat().st_gid)
        sync_directory(candidate)
        require(baseline_hashes(cred_path, config_path) == expected_baseline,
                'publication baseline changed during validation; original retained')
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


def publish(cred_path, config_path, directory, owner, *, expected_baseline=None):
    """Public writer / CLI boundary: sole owner of the credential lock."""
    with locked(str(cred_path) + '.lock'):
        baseline = (baseline_hashes(cred_path, config_path)
                    if expected_baseline is None else expected_baseline)
        return publish_unlocked(cred_path, config_path, directory, owner,
                                expected_baseline=baseline)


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
