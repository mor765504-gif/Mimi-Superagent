const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const context = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(__dirname, '../clients/clash-verge-ai-override.js'), 'utf8'), context);
const main = context.main;
const clone = value => JSON.parse(JSON.stringify(value));
const domains = ['claude.com', 'claude.ai', 'claudeusercontent.com', 'anthropic.com', 'openai.com', 'chatgpt.com'];
function fixture() {
  return {
    proxies: [
      {name: 'KR-SOCKS', type: 'socks5', server: 'example.invalid', port: 1080},
      {name: 'HK-TEST', type: 'socks5', server: 'example.invalid', port: 1081},
    ],
    'proxy-groups': [{name: 'HK', type: 'select', proxies: ['HK-TEST']}],
    'rule-providers': {cn_domain: {type: 'inline', behavior: 'domain', payload: ['+.example.cn']}},
    rules: [
      'DOMAIN-SUFFIX,monash.edu,HK', 'DOMAIN-SUFFIX,monash.okta.com,HK',
      'GEOSITE,cn,DIRECT', 'GEOIP,CN,DIRECT,no-resolve',
      'DOMAIN-KEYWORD,claude,HK', 'RULE-SET,cn_domain,DIRECT',
      'DOMAIN-SUFFIX,claude.com,HK', 'DOMAIN-SUFFIX,anthropic.com,HK',
      ' DOMAIN-SUFFIX, CLAUDE.COM, DIRECT ',
      'DOMAIN-SUFFIX,larksuite.com,HK', 'MATCH,HK',
    ],
    dns: {enable: true, nameserver: ['192.0.2.53']},
    tun: {enable: true},
  };
}

// Deliberately small matcher for the synthetic rules below, not a Mihomo emulator.
// The cn dataset here intentionally misclassifies claude.com to test shielding.
function firstTarget(rules, host) {
  const suffix = domain => host === domain || host.endsWith('.' + domain);
  for (const rule of rules) {
    const [kind, value, target] = rule.split(',').map(p => p.trim());
    if (kind === 'DOMAIN' && host === value) return target;
    if (kind === 'DOMAIN-SUFFIX' && suffix(value.toLowerCase())) return target;
    if (kind === 'DOMAIN-KEYWORD' && host.includes(value)) return target;
    if (kind === 'GEOSITE' && (suffix('example.cn') || suffix('claude.com'))) return target;
    if (kind === 'RULE-SET' && suffix('example.cn')) return target;
    if (kind === 'MATCH' || kind === 'FINAL') return value;
  }
  return null;
}

const input = fixture();
const before = clone(input);
assert.equal(firstTarget(before.rules, 'claude.com'), 'DIRECT', 'fixture must reproduce broad-rule shadowing');
const result = main(input);
assert.strictEqual(result, input);
for (const domain of domains) {
  for (const host of [domain, 'api.' + domain]) {
    assert.equal(firstTarget(result.rules, host), 'KR-SOCKS', 'both apex and subdomains must use the intended first match');
  }
}
for (const host of ['monash.edu', 'monash.okta.com', 'larksuite.com', 'example.cn', 'ordinary.invalid', 'evilclaude.com', 'claude.com.evil.invalid']) {
  assert.equal(firstTarget(result.rules, host), firstTarget(before.rules, host), 'unowned host routing must remain unchanged: ' + host);
}
const unrelated = rule => {
  const parts = rule.split(',').map(p => p.trim());
  return !(parts[0] === 'DOMAIN-SUFFIX' && domains.includes(parts[1].toLowerCase()));
};
assert.deepEqual(clone(result.rules.filter(unrelated)), before.rules.filter(unrelated), 'unowned rule bytes and order must be preserved');
assert.equal(result.rules.filter(r => r.startsWith('DOMAIN-SUFFIX,claude.com,')).length, 1);
for (const field of ['proxies', 'proxy-groups', 'rule-providers', 'dns', 'tun']) {
  assert.deepEqual(clone(result[field]), before[field], 'override must not rewrite ' + field);
}
const applied = clone(result);
assert.deepEqual(clone(main(result)), applied, 'reapplication must be idempotent');

// A new subscription replaces the cache and loses yesterday's injected rules.
// Reapplying the same persistent script restores them without cached mutations.
const refreshed = fixture();
refreshed.rules = refreshed.rules.filter(unrelated);
assert.equal(firstTarget(refreshed.rules, 'claude.com'), 'DIRECT');
assert.equal(firstTarget(main(refreshed).rules, 'claude.com'), 'KR-SOCKS');

// A terminal rule preceding the old specific entries must also be overridden.
const earlyFinal = fixture();
earlyFinal.rules.unshift('MATCH,HK');
assert.equal(firstTarget(main(earlyFinal).rules, 'chatgpt.com'), 'KR-SOCKS');

const invalid = [
  [c => delete c.proxies, /missingAIProxy/],
  [c => c.proxies.shift(), /missingAIProxy/],
  [c => c.proxies.push(clone(c.proxies[0])), /missingAIProxy/],
  [c => c.proxies[0].type = 'http', /missingAIProxy/],
  [c => c['proxy-groups'].push({name: 'KR-SOCKS', type: 'select', proxies: ['HK-TEST']}), /missingAIProxy/],
  [c => delete c.rules, /invalidRules/],
  [c => c.rules = 'MATCH,HK', /invalidRules/],
  [c => c.rules.push(null), /invalidRules/],
  [c => c.rules.push('  '), /invalidRules/],
];
for (const [mutate, error] of invalid) {
  const bad = fixture();
  mutate(bad);
  const unchanged = clone(bad);
  assert.throws(() => main(bad), error);
  assert.deepEqual(bad, unchanged, 'rejection must not partially modify the config');
}
assert.throws(() => main(null), /invalidConfig/);
assert.throws(() => main([]), /invalidConfig/);
console.log('PASS: first-match shielding, suffix boundaries, refresh persistence, preservation, idempotence and rejection without mutation');
