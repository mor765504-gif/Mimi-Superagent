"""Stage-two routing expectations; preserve non-routing fields from stage one.

Full historical semantic equality belonged to 9ca7191. This suite now freezes
only unaffected fields and asserts the explicitly requested offline policy.
"""
import importlib.util
import json
from pathlib import Path
import sys
from test_maintenance import OfflineCase, ROOT, dummy_cred, dummy_config, frozen_taiwan_render
from test_safety import module

sys.path.insert(0, str(ROOT / 'scripts'))

# frozen copy of scripts/subs.py at 9ca7191; a file, not a hash, so history rewrites cannot break it
BASELINE = Path(__file__).parent / 'fixtures' / 'stage_one_subs_baseline.py'


def sections(text):
    result = {}
    name = None
    for line in text.splitlines():
        if line.startswith('[') and line.endswith(']'):
            name = line[1:-1]
            result[name] = []
        elif name:
            result[name].append(line)
    return {key: '\n'.join(value).strip() for key, value in result.items()}


class PolicyTests(OfflineCase):
    def original_outputs(self):
        source = BASELINE.read_text()
        script = self.base / 'stage-one-subs.py'
        script.write_text(source)
        spec = importlib.util.spec_from_file_location('stage_one_subs', script)
        baseline = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(baseline)
        return frozen_taiwan_render(baseline.render, dummy_cred(), dummy_config())

    def test_shadowrocket_nonrouting_sections_and_uris_unchanged(self):
        old = self.original_outputs()
        new = module('subs').render(dummy_cred(), dummy_config())
        for name in new:
            if name.endswith('.rules.conf'):  # new file; see test_shadowrocket_rules
                continue
            if name.endswith('.txt'):
                self.assertEqual(new[name], old[name])
            elif name.endswith(('.conf', '.conf-safe')):
                old_parts, new_parts = sections(old[name]), sections(new[name])
                for key in ('General', 'Proxy'):
                    self.assertEqual(new_parts[key], old_parts[key], name + ':' + key)
                self.assertNotIn('DIRECT', new_parts['Proxy Group'])
                if name.endswith('.conf'):
                    self.assertIn('HK = select, HK-REALITY-V4, HK-REALITY-V6, HK-HY2', new_parts['Proxy Group'])
                else:
                    self.assertIn('HK = select, HK-HY2', new_parts['Proxy Group'])

    def test_yaml_nonrouting_fields_preserved_and_offline_dns_installed(self):
        old = self.original_outputs()
        new = module('subs').render(dummy_cred(), dummy_config())
        for name in new:
            if not name.endswith('.yaml'):
                continue
            previous, current = json.loads(old[name]), json.loads(new[name])
            for key in ('mixed-port', 'mode', 'log-level', 'ipv6', 'proxies'):
                self.assertEqual(current[key], previous[key], key)
            self.assertEqual(current['proxy-groups'][0]['proxies'],
                             ['HK-REALITY-V4', 'HK-REALITY-V6', 'HK-HY2'])
            self.assertEqual(current['proxy-groups'][0]['url'], 'https://www.gstatic.com/generate_204')
            for key in ('name', 'type', 'interval'):
                self.assertEqual(current['proxy-groups'][0][key], previous['proxy-groups'][0][key])
            self.assertEqual(current['proxy-groups'][1], previous['proxy-groups'][1])
            self.assertEqual(current['dns'], {
                'enable': True, 'enhanced-mode': 'fake-ip', 'ipv6': False,
                'nameserver': ['https://1.1.1.1/dns-query#HK', 'https://8.8.8.8/dns-query#HK'],
                'default-nameserver': ['223.5.5.5', '119.29.29.29'],
                'proxy-server-nameserver': ['223.5.5.5', '119.29.29.29'],
            })
            for unwanted in ('rule-providers', 'proxy-providers'):
                self.assertNotIn(unwanted, current)

    def test_both_clients_have_complete_local_rules_in_order(self):
        subs = module('subs')
        outputs = subs.render(dummy_cred(), dummy_config())
        for name, text in outputs.items():
            if name.endswith(('.txt', '.rules.conf')):  # rules.conf: see test_shadowrocket_rules
                continue
            rules = (json.loads(text)['rules'] if name.endswith('.yaml')
                     else sections(text)['Rule'].splitlines())
            self.assertEqual(len(rules), 7023)
            self.assertTrue(all('DIRECT,no-resolve' in rule for rule in rules[:8]))
            ai = ['DOMAIN-SUFFIX,' + domain + ',AI' for domain in subs.AI_DOMAINS]
            self.assertEqual(rules[8:32], ai)
            self.assertIn('DOMAIN-SUFFIX,claude.com,AI', rules[8:32])
            self.assertEqual(rules[32], 'DOMAIN,103-69-128-18.sslip.io,HK')
            self.assertEqual(rules[33:36], [value + ',HK' for value in subs.HK_RULES])
            self.assertEqual(rules[33], 'DOMAIN-KEYWORD,larksuite,HK')
            self.assertEqual(len(rules[36:-1]), 6986)
            self.assertEqual(rules[-1], ('MATCH' if name.endswith('.yaml') else 'FINAL') + ',DIRECT')
            self.assertTrue(all(not rule.startswith(('RULE-SET,', 'GEOIP,', 'GEOSITE,')) for rule in rules))
            from infra_validation import rule_target
            self.assertTrue(all(rule_target(rule) == 'HK' for rule in rules[33:-1]))
