"""Synthetic-only local native parsing; never starts services or uses production data."""
import argparse
import base64, copy, hashlib, json, os, subprocess, sys, tempfile, uuid
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'scripts'), str(ROOT/'tests')]
from synthetic_reality import synthetic_reality
import buildconfig, subs


def fixtures(folder):
    r=synthetic_reality('native-v2-public-test-only')
    cred={'reality':r,'transport':{'ai_outbound':'synthetic-korea'},'subscription_policy':{'ai_mode':'legacy'},'users':[]}
    for i in range(1,3):
        cred['users'].append({'name':f'dummy{i}','uuid':str(uuid.uuid5(uuid.NAMESPACE_DNS,f'test-only-hk-{i}.invalid')),'hy2_password':f'DUMMY_HK_PASSWORD_{i}','sub_tag':f'DUMMY_NATIVE_TAG_{i}','v6':f'2001:db8::{i}'})
    cert=folder/'cert.pem'; key=folder/'key.pem'
    subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-subj','/CN=example.invalid','-days','1','-keyout',str(key),'-out',str(cert)],check=True,capture_output=True,env=dict(os.environ,OPENSSL_CONF='/dev/null'))
    cfg={'log':{'level':'warn'},'inbounds':[
        {'type':'vless','tag':'reality-in','listen':'127.0.0.1','listen_port':8445,'users':[{'name':u['name'],'uuid':u['uuid'],'flow':'xtls-rprx-vision'} for u in cred['users']], 'tls':{'enabled':True,'server_name':r['server_name'],'reality':{'enabled':True,'private_key':r['private_key'],'short_id':[r['short_id']],'handshake':{'server':r['server_name'],'server_port':443}}}},
        {'type':'hysteria2','tag':'hy2-in','listen':'127.0.0.1','listen_port':443,'users':[{'name':u['name'],'password':u['hy2_password']} for u in cred['users']],'tls':{'enabled':True,'server_name':'example.invalid','certificate_path':str(cert),'key_path':str(key)}},
        {'type':'shadowsocks','tag':'kr-test-in','listen':'127.0.0.1','listen_port':8444,'network':'tcp','method':'2022-blake3-aes-256-gcm','password':base64.b64encode(hashlib.sha256(b'PUBLIC TEST ONLY TW PASSWORD').digest()).decode()}],
        'outbounds':[{'type':'direct','tag':'direct'},{'type':'http','tag':'synthetic-korea','server':'192.0.2.9','server_port':8080}],
        'route':{'rules':[{'inbound':['kr-test-in'],'action':'route','outbound':'synthetic-korea'}],'final':'direct'}}
    return cred,cfg

def checked(args,label):
    r=subprocess.run([str(x) for x in args],capture_output=True,text=True,timeout=60)
    if r.returncode:
        print(label,'FAIL'); print((r.stdout+r.stderr)[-2000:]); raise SystemExit(1)
    print(label,'PASS')

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sing-box', required=True, help='Native sing-box binary to check, never run')
    parser.add_argument('--mihomo', required=True, help='Native Mihomo binary for cold-cache -t')
    args = parser.parse_args()
    sb, mi = str(Path(args.sing_box).resolve()), str(Path(args.mihomo).resolve())
    for binary, flag in [(sb, 'version'), (mi, '-v')]:
        result = subprocess.run([binary, flag], capture_output=True, text=True, check=True, timeout=15)
        print(result.stdout.splitlines()[0])
    with tempfile.TemporaryDirectory(prefix='runcaihub-native-synthetic-') as tmp:
        folder=Path(tmp); cred,cfg=fixtures(folder)
        for mode in ['legacy','v2']:
            candidate_cred=copy.deepcopy(cred)
            if mode=='v2':
                for i,u in enumerate(candidate_cred['users'],1):
                    u['roles']={'ai':{'uuid':str(uuid.uuid5(uuid.NAMESPACE_DNS,f'test-only-ai-{i}.invalid')),'hy2_password':f'DUMMY_AI_PASSWORD_{i}'}}
                candidate_cred['subscription_policy']['ai_mode']='v2'
            updated=buildconfig.update_config(cfg,candidate_cred)
            if mode=='v2':
                for inbound in updated['inbounds'][:2]:
                    assert {u['name'] for u in inbound['users']}=={'dummy1','dummy2','dummy1-ai','dummy2-ai'}
                rules=updated['route']['rules']
                assert any(r.get('auth_user') and r.get('network')=='tcp' and r.get('outbound')=='synthetic-korea' for r in rules)
                assert sum(r.get('action')=='reject' and bool(r.get('auth_user')) for r in rules)==2
            f=folder/(mode+'.json'); f.write_text(json.dumps(updated))
            checked([sb,'check','-c',f],'sing-box '+mode)
            outputs=subs.render(candidate_cred,updated)
            for i,u in enumerate(candidate_cred['users'],1):
                body=outputs[u['sub_tag']+'.yaml']; doc=json.loads(body)
                expected={'HK-REALITY-V4','HK-REALITY-V6','HK-HY2','KR-AI'}
                if mode=='v2':
                    expected.update({'AI-REALITY-V4','AI-REALITY-V6','AI-HY2'})
                proxies={p['name']:p for p in doc['proxies']}
                assert set(proxies)==expected and len(proxies)==len(doc['proxies']),(mode,'node set')
                if mode=='v2':
                    for role in ('V4','V6'):
                        assert proxies['AI-REALITY-'+role]['uuid']==u['roles']['ai']['uuid']
                    assert proxies['AI-HY2']['password']==u['roles']['ai']['hy2_password']
                assert len(doc['rules'])==(7024 if mode=='v2' else 7023)
                assert 'DOMAIN-SUFFIX,claude.com,AI' in doc['rules']
                assert 'rule-providers' not in doc and 'proxy-providers' not in doc
                assert not any(x in body.lower() for x in ['geosite','geoip'])
                cache=folder/f'{mode}-cache-{i}'; cache.mkdir(); assert not list(cache.iterdir())
                f=folder/f'{mode}-user-{i}.yaml'; f.write_text(body)
                checked([mi,'-t','-d',cache,'-f',f],f'Mihomo {mode} synthetic user {i} cold-cache')
        print('Static native checks only; no VPS, authentication, Korea egress, iPhone or performance acceptance.')
if __name__=='__main__': main()
