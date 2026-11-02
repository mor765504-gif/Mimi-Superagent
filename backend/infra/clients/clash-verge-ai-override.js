// Subscription-scoped persistent override. Run after other rule-producing scripts.
// The operator's private setup must supply KR-SOCKS; never put credentials here.
// This is an explicit six-domain override, not a general routing-policy replacement.
function main(config) {
  const target = 'KR-SOCKS';
  const domains = [
    'claude.com', 'claude.ai', 'claudeusercontent.com',
    'anthropic.com', 'openai.com', 'chatgpt.com',
  ];
  if (!config || typeof config !== 'object' || Array.isArray(config)) {
    throw new Error('invalidConfig: require a configuration object');
  }
  const nodes = config.proxies;
  const matches = Array.isArray(nodes) ? nodes.filter(p => p && p.name === target) : [];
  const groups = config['proxy-groups'];
  if (matches.length !== 1 || matches[0].type !== 'socks5' ||
      (Array.isArray(groups) && groups.some(g => g && g.name === target))) {
    throw new Error('missingAIProxy: require one unambiguous KR-SOCKS socks5 node from private setup');
  }
  const rules = config.rules;
  if (!Array.isArray(rules) || !rules.every(r => typeof r === 'string' && r.trim())) {
    throw new Error('invalidRules: require an array of nonempty rule strings');
  }

  // Put exact domain boundaries ahead of broad GeoSite, keyword, rule-set and
  // terminal rules. Only supersede the six owned DOMAIN-SUFFIX entries; retain
  // every unrelated rule byte-for-byte and in the same relative order.
  const retained = rules.filter(rule => {
    const parts = rule.split(',').map(p => p.trim());
    return !(parts.length >= 3 && parts[0] === 'DOMAIN-SUFFIX' &&
      domains.includes(parts[1].toLowerCase()));
  });
  const next = domains.map(domain => `DOMAIN-SUFFIX,${domain},${target}`).concat(retained);
  // Validate/build first so rejected input keeps its original rules and nodes.
  config.rules = next;
  return config;
}
