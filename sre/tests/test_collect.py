import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'state'))
import collect  # noqa: E402
import redact  # noqa: E402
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
        self.assertNotIn('obfs', hy2)

    def test_hy2_salamander_obfs_is_passed_to_client(self):
        import base64
        link = 'hysteria2://pw@h.example:443/?sni=h.example&obfs=salamander&obfs-password=OB%2FFS#HK-HY2'
        cfg, _ = nodeprobe.client_config(base64.b64encode(link.encode()).decode())
        self.assertEqual(cfg['outbounds'][0]['obfs'], {'type': 'salamander', 'password': 'OB/FS'})


class ChatMirrorTests(unittest.TestCase):
    def _home(self, tmp):
        import json, sqlite3
        home = Path(tmp)
        con = sqlite3.connect(str(home / 'state.db'))
        con.execute('create table sessions (id text, source text, started_at real, title text, model text)')
        con.execute('create table messages (id integer primary key, session_id text, role text, content text, '
                    'tool_calls text, tool_name text, timestamp real, active integer, compacted integer, display_kind text)')
        con.execute("insert into sessions values ('20260925_230953_428afc', 'feishu', 1790349000, '早安', 'deepseek')")
        calls = json.dumps([{'id': 'c1', 'type': 'function', 'function': {'name': 'calendar', 'arguments': '{"day": "today"}'}}])
        rows = [('user', '早上好', None, None, 1, 0, None),
                ('assistant', '', calls, None, 1, 0, None),
                ('tool', '今天没有安排 pw rawpassword-0123456789', None, 'calendar', 1, 0, None),
                ('assistant', '今天是空的哦', None, None, 1, 0, None),
                ('user', '旧的一句', None, None, 0, 1, None)]
        for i, (role, content, tc, tn, active, compacted, kind) in enumerate(rows):
            con.execute('insert into messages (session_id, role, content, tool_calls, tool_name, timestamp, active, compacted, display_kind) '
                        'values (?,?,?,?,?,?,?,?,?)', ('20260925_230953_428afc', role, content, tc, tn, 1790349000 + i, active, compacted, kind))
        con.commit(); con.close()
        (home / 'memories').mkdir()
        (home / 'memories' / 'USER.md').write_text('润喜欢短回复\n')
        (home / 'memories' / 'USER.md.lock').write_text('')
        (home / 'persona_state').mkdir()
        (home / 'persona_state' / 'abc.json').write_text('{"mood": "calm"}')
        return home

    def test_each_session_becomes_one_readable_file_with_tools_and_secrets_scrubbed(self):
        import tempfile
        guard = redact.SecretGuard()
        guard.add_raw('rawpassword-0123456789')
        with tempfile.TemporaryDirectory() as tmp:
            files = collect.collect_chats({'default': self._home(tmp)}, guard)
        self.assertEqual(sorted(files), ['chats/default/memories/USER.md',
                                         'chats/default/persona_state/abc.json',
                                         'chats/default/sessions/20260925_230953_428afc.md'])
        md = files['chats/default/sessions/20260925_230953_428afc.md']
        for want in ('feishu', '早安', '早上好', 'calendar', '{"day": "today"}', '今天没有安排', '今天是空的哦', '旧的一句', '已压缩'):
            self.assertIn(want, md)
        self.assertLess(md.index('早上好'), md.index('今天是空的哦'))
        self.assertNotIn('rawpassword-0123456789', md)
        self.assertEqual(files['chats/default/memories/USER.md'], '润喜欢短回复\n')

    def test_missing_or_unreadable_database_is_skipped(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(collect.collect_chats({'x': Path(tmp)}, redact.SecretGuard()), {})


if __name__ == '__main__':
    unittest.main()
