const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const script = path.join(__dirname, '../clients/clash-verge-hk-default.js');
assert.ok(fs.existsSync(script), 'client override must exist');
const context = vm.createContext({});
vm.runInContext(fs.readFileSync(script, 'utf8'), context);
const main = context.main;
const clone = value => JSON.parse(JSON.stringify(value));
function fixture() {
  return {
    'proxy-groups': [
      {name: 'HK', type: 'fallback', proxies: ['HK-V6', 'HK-V4', 'HK-HY2', 'DIRECT']},
      {name: 'AI', type: 'select', proxies: ['KR-AI']},
    ],
    'rule-providers': {
      cn_domain: {type: 'inline', behavior: 'domain', payload: ['+.example.cn']},
      cn_ip: {type: 'inline', behavior: 'ipcidr', payload: ['192.0.2.0/24']},
    },
    rules: [
      'DOMAIN-SUFFIX,monash.edu,HK', 'DOMAIN-SUFFIX,monash.edu.au,HK',
      'DOMAIN-SUFFIX,monash.okta.com,HK', 'DOMAIN-SUFFIX,okta.com,HK',
      'DOMAIN-SUFFIX,okta-emea.com,HK',
      'IP-CIDR,10.0.0.0/8,DIRECT,no-resolve', 'DOMAIN-SUFFIX,ai.example,AI',
      'RULE-SET,cn_domain,DIRECT', 'RULE-SET,cn_ip,DIRECT,no-resolve', 'MATCH,DIRECT',
    ],
    dns: {enable: true, nameserver: ['192.0.2.53']},
    proxies: [{name: 'HK-V6', type: 'test-fixture'}],
  };
}
for (const terminal of ['MATCH,DIRECT', 'FINAL,DIRECT']) {
  const input = fixture();
  input.rules.splice(-1, 1, terminal, 'MATCH,DIRECT');
  const expected = clone(input);
  expected.rules.splice(-2, 2, 'MATCH,HK');
  expected['proxy-groups'][0].proxies.pop();
  assert.deepEqual(clone(main(input)), expected, 'only fallback and HK DIRECT may change');
  assert.deepEqual(clone(main(input)), expected, 'override must be idempotent');
}
const invalid = [
  [c => delete c['rule-providers'], /missingCN/],
  [c => delete c['rule-providers'].cn_domain, /missingCN/],
  [c => c['rule-providers'].cn_ip = {}, /missingCN/],
  [c => c['rule-providers'].cn_domain.enabled = false, /missingCN/],
  [c => c['rule-providers'].cn_ip.disabled = true, /missingCN/],
  [c => c.rules = c.rules.filter(r => !r.startsWith('RULE-SET,cn_ip,')), /missingCN/],
  [c => c.rules[7] = 'RULE-SET,cn_domain,HK', /missingCN/],
  [c => c.rules.unshift('MATCH,DIRECT'), /missingCN/],
  [c => c.rules.pop(), /missingCN/],
  [c => c['proxy-groups'][0].proxies = ['DIRECT'], /missingHK/],
  [c => c['proxy-groups'].shift(), /missingHK/],
];
for (const [mutate, error] of invalid) {
  const input = fixture();
  mutate(input);
  const before = clone(input);
  assert.throws(() => main(input), error);
  assert.deepEqual(input, before, 'rejected input must remain untouched');
}
console.log('PASS: MATCH/FINAL, preservation, idempotence, 11 rejection cases');
