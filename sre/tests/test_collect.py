import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'state'))
import collect  # noqa: E402
import nodeprobe  # noqa: E402


class ListeningTests(unittest.TestCase):
    def test_ephemeral_udp_is_dropped_and_pids_removed(self):
        ss = ('udp UNCONN 0 0 0.0.0.0:443 0.0.0.0:* users:(("sing-box",pid=1,fd=7))\n'
              'udp UNCONN 0 0 0.0.0.0:41409 0.0.0.0:* users:(("sing-box",pid=1,fd=9))\n'
              'tcp LISTEN 0 4096 *:8445 *:* users:(("sing-box",pid=1,fd=8))\n')
        with mock.patch.object(collect, '_ephemeral', return_value=(32768, 60999)):
            out = collect._norm_ss(ss)
        self.assertIn('0.0.0.0:443', out)
        self.assertIn('*:8445', out)
        self.assertNotIn('41409', out)
        self.assertNotIn('pid=', out)


class ProbeConfigTests(unittest.TestCase):
    def test_share_links_become_one_listener_and_route_per_node(self):
        import base64
        links = '\n'.join([
            'vless://11111111-1111-4111-8111-111111111111@1.2.3.4:8445?encryption=none&security=reality'
            '&sni=www.microsoft.com&fp=chrome&pbk=PUBKEY&sid=ab&type=tcp&flow=xtls-rprx-vision#HK-REALITY-V4',
            'hysteria2://pw%2Fx@h.example:443/?sni=h.example#HK-HY2',
            'ss://' + base64.b64encode(b'2022-blake3-aes-256-gcm:KEY').decode() + '@1.2.3.4:8444#KR-AI'])
        cfg, names = nodeprobe.client_config(base64.b64encode(links.encode()).decode())
        self.assertEqual(names, ['HK-REALITY-V4', 'HK-HY2', 'KR-AI'])
        vless, hy2, ss = cfg['outbounds'][:3]
        self.assertEqual(vless['tls']['reality'], {'enabled': True, 'public_key': 'PUBKEY', 'short_id': 'ab'})
        self.assertEqual(hy2['password'], 'pw/x')
        self.assertEqual((ss['method'], ss['password']), ('2022-blake3-aes-256-gcm', 'KEY'))
        self.assertEqual([r['outbound'] for r in cfg['route']['rules']], names)


if __name__ == '__main__':
    unittest.main()
