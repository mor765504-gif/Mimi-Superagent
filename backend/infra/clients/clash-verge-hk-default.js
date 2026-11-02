// Client-only override: requires existing mainland providers and DIRECT rules.
// Run after any Monash/Okta prepend overlay. No network access or DNS changes.
function main(config) {
  const groups = config && config['proxy-groups'];
  const matches = Array.isArray(groups) ? groups.filter(g => g && g.name === 'HK') : [];
  const hk = matches[0];
  if (matches.length !== 1 || !Array.isArray(hk.proxies) ||
      !hk.proxies.every(p => typeof p === 'string' && p.trim()) ||
      !hk.proxies.some(p => p.trim() !== 'DIRECT')) {
    throw new Error('missingHK: require one HK group with a non-DIRECT proxy');
  }

  const rules = config.rules;
  const providers = config['rule-providers'];
  const parts = Array.isArray(rules) && rules.every(r => typeof r === 'string')
    ? rules.map(r => r.split(',').map(p => p.trim())) : [];
  const isFinal = p => p[0] === 'MATCH' || p[0] === 'FINAL';
  const finalIndex = parts.findIndex(isFinal);
  for (const name of ['cn_domain', 'cn_ip']) {
    const provider = providers && providers[name];
    const enabled = provider && !Array.isArray(provider) &&
      ['http', 'file', 'inline'].includes(provider.type) &&
      provider.enabled !== false && provider.disabled !== true;
    const directBeforeFinal = parts.slice(0, Math.max(finalIndex, 0)).some(p =>
      p[0] === 'RULE-SET' && p[1] === name && p[2] === 'DIRECT' &&
      (p.length === 3 || (p.length === 4 && p[3] === 'no-resolve')));
    if (!enabled || !directBeforeFinal) {
      throw new Error('missingCN: require enabled cn_domain/cn_ip providers and DIRECT rules before final');
    }
  }

  // Validate everything before mutating; preserve member order and earlier rules.
  hk.proxies = hk.proxies.filter(p => p.trim() !== 'DIRECT');
  config.rules = rules.filter((_, i) => !isFinal(parts[i]));
  config.rules.push('MATCH,HK');
  return config;
}
