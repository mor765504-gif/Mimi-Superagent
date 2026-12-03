// V17P-W04 OS-level Isolation & Environment Scrubbing (P09 Fail-Closed Mandate)
// Zero external dependencies (Node built-ins + frozen W02 contracts only).

import fs from 'node:fs';
import path from 'node:path';
import {
  PluginContractError,
  containsSecretLiteral,
  sanitizeErrorMessage,
} from '../contracts/index.mjs';

export const DEFAULT_SANDBOX_EXEC_PATH = '/usr/bin/sandbox-exec';

const SECRET_ENV_KEY_PATTERNS = [
  /^ASSISTHUB_/i,
  /^MIMI_/i,
  /^OPENAI_/i,
  /^ANTHROPIC_/i,
  /^DEEPSEEK_/i,
  /^GEMINI_/i,
  /^GOOGLE_API/i,
  /^AWS_/i,
  /^AZURE_/i,
  /^GCP_/i,
  /^GITHUB_/i,
  /^GH_/i,
  /^GITLAB_/i,
  /^NPM_/i,
  /^PYPI_/i,
  /^SSH_/i,
  /^DOCKER_/i,
  /^KUBE/i,
  /^STRIPE_/i,
  /^SLACK_/i,
  /^TELEGRAM_/i,
  /^DISCORD_/i,
  /(?:^|_)(?:SECRET|TOKEN|API_?KEY|PRIVATE_?KEY|PASSWORD|PASSWD|PWD|CREDENTIAL|CREDENTIALS|AUTH|BEARER|COOKIE|SESSION)(?:$|_)/i,
];

const SAFE_PASSTHROUGH_ENV_KEYS = new Set([
  'LANG',
  'LC_ALL',
  'LC_CTYPE',
  'TZ',
  'NO_COLOR',
  'FORCE_COLOR',
  'PYTHONIOENCODING',
  'PYTHONUTF8',
  'NODE_NO_WARNINGS',
  'TERM',
]);

export function isSensitiveEnvKey(key) {
  if (typeof key !== 'string' || !key) return true;
  return SECRET_ENV_KEY_PATTERNS.some((re) => re.test(key));
}

export function scrubEnvironment(inputEnv = {}, {
  extraAllowed = {},
  nodeBinDir = path.dirname(process.execPath),
  tmpDir = null,
} = {}) {
  const safePathParts = [];
  if (typeof nodeBinDir === 'string' && nodeBinDir.trim()) {
    safePathParts.push(nodeBinDir);
  }
  for (const sysDir of ['/usr/local/bin', '/usr/bin', '/bin']) {
    if (!safePathParts.includes(sysDir)) safePathParts.push(sysDir);
  }

  const out = {
    PATH: safePathParts.join(path.delimiter),
    LANG: 'en_US.UTF-8',
    LC_ALL: 'en_US.UTF-8',
    NO_COLOR: '1',
    FORCE_COLOR: '0',
    PYTHONIOENCODING: 'utf-8',
    PYTHONUTF8: '1',
  };

  if (typeof tmpDir === 'string' && tmpDir.trim()) {
    out.TMPDIR = tmpDir;
    out.TMP = tmpDir;
    out.TEMP = tmpDir;
  }

  const applyCandidate = (source, allowCustomKeys) => {
    if (!source || typeof source !== 'object') return;
    for (const [k, rawVal] of Object.entries(source)) {
      if (rawVal === undefined || rawVal === null) continue;
      if (isSensitiveEnvKey(k)) continue;
      if (!allowCustomKeys && !SAFE_PASSTHROUGH_ENV_KEYS.has(k)) continue;
      const strVal = String(rawVal);
      if (strVal.includes('\x00') || containsSecretLiteral(strVal)) continue;
      out[k] = strVal;
    }
  };

  applyCandidate(inputEnv, false);
  applyCandidate(extraAllowed, true);
  return out;
}

export function verifyOsIsolation({
  platform = process.platform,
  sandboxExecPath = DEFAULT_SANDBOX_EXEC_PATH,
  sandboxRunner = null,
} = {}) {
  if (typeof sandboxRunner === 'function') {
    return Object.freeze({
      mode: 'custom_runner',
      platform,
      verified: true,
    });
  }

  if (platform === 'darwin') {
    if (typeof sandboxExecPath !== 'string' || !sandboxExecPath.trim()) {
      throw new PluginContractError(
        'E_OS_ISOLATION_UNAVAILABLE',
        'macOS sandbox-exec path is missing; refusing to start untrusted Cordis worker without OS isolation',
      );
    }
    try {
      const stat = fs.statSync(sandboxExecPath);
      if (!stat.isFile()) {
        throw new Error('not a regular file');
      }
      fs.accessSync(sandboxExecPath, fs.constants.X_OK);
    } catch (err) {
      throw new PluginContractError(
        'E_OS_ISOLATION_UNAVAILABLE',
        `Required macOS sandbox-exec binary is unavailable or not executable: ${sanitizeErrorMessage(err?.message || String(err))}`,
        { details: { platform, binary: sandboxExecPath } },
      );
    }
    return Object.freeze({
      mode: 'macos_seatbelt',
      platform,
      binary: sandboxExecPath,
      verified: true,
    });
  }

  throw new PluginContractError(
    'E_OS_ISOLATION_UNAVAILABLE',
    `No verified OS isolation mechanism configured for platform ${JSON.stringify(platform)}; supply a verified sandboxRunner`,
    { details: { platform } },
  );
}

function escapeSbplString(value) {
  if (typeof value !== 'string' || !value || value.includes('\x00') || value.includes('\n') || value.includes('\r')) {
    throw new PluginContractError('E_BAD_MANIFEST', 'Invalid path for Seatbelt sandbox profile');
  }
  return value.replace(/\\/g, '\\\\').replace(/"/g, '\\"');
}

function resolvePathVariants(rawPath) {
  if (typeof rawPath !== 'string' || !rawPath.trim()) return [];
  const abs = path.resolve(rawPath);
  const variants = new Set([abs]);
  try {
    variants.add(fs.realpathSync(abs));
  } catch {
    // Path may not exist yet (e.g. UDS socket or future file); resolve parent directory
    const parent = path.dirname(abs);
    const base = path.basename(abs);
    try {
      variants.add(path.join(fs.realpathSync(parent), base));
    } catch {
      // Keep absolute form only
    }
  }
  return [...variants];
}

function collectSubpaths(paths) {
  const unique = new Set();
  for (const p of paths) {
    if (!p) continue;
    for (const v of resolvePathVariants(p)) {
      unique.add(v);
    }
  }
  return [...unique].sort();
}

export function buildMacosSeatbeltProfile({
  hostRootDir,
  vendorDir,
  contractsDir,
  pluginRoots = [],
  allowedReadPaths = [],
  allowedWritePaths = [],
  allowSubprocess = false,
  allowNetwork = false,
  socketPath = null,
  nodeExecPath = process.execPath,
} = {}) {
  const nodeVariants = resolvePathVariants(nodeExecPath);
  const nodeRoots = nodeVariants.map((p) => path.resolve(path.dirname(p), '..'));

  const readSubpaths = collectSubpaths([
    '/usr/lib',
    '/usr/share',
    '/usr/bin',
    '/bin',
    '/System/Library',
    '/Library/Apple',
    '/private/var/db',
    '/dev',
    '/opt/homebrew',
    '/usr/local',
    ...nodeRoots,
    hostRootDir,
    vendorDir,
    contractsDir,
    ...pluginRoots,
    ...allowedReadPaths,
    ...allowedWritePaths,
  ]);

  const writeSubpaths = collectSubpaths(allowedWritePaths);
  const socketLiterals = socketPath ? collectSubpaths([socketPath]) : [];

  const lines = [
    '(version 1)',
    '(deny default)',
    '(allow process-exec)',
    '(allow signal (target self))',
    '(allow sysctl-read)',
    '(allow mach-lookup)',
    '(allow ipc-posix-shm-read-data)',
    '(allow file-ioctl)',
    '(allow file-read-metadata)',
  ];

  if (allowSubprocess) {
    lines.push('(allow process-fork)');
    lines.push('(allow signal (target children))');
  }

  lines.push('(allow file-read*');
  lines.push('  (literal "/")');
  for (const dir of readSubpaths) {
    lines.push(`  (subpath "${escapeSbplString(dir)}")`);
  }
  for (const sock of socketLiterals) {
    lines.push(`  (literal "${escapeSbplString(sock)}")`);
  }
  lines.push(')');

  lines.push('(allow file-write*');
  lines.push('  (literal "/dev/null")');
  lines.push('  (literal "/dev/zero")');
  lines.push('  (literal "/dev/dtracehelper")');
  lines.push('  (literal "/dev/tty")');
  for (const dir of writeSubpaths) {
    lines.push(`  (subpath "${escapeSbplString(dir)}")`);
  }
  for (const sock of socketLiterals) {
    lines.push(`  (literal "${escapeSbplString(sock)}")`);
  }
  lines.push(')');

  if (allowNetwork) {
    lines.push('(allow network*)');
  } else if (socketLiterals.length > 0) {
    for (const sock of socketLiterals) {
      const esc = escapeSbplString(sock);
      lines.push(`(allow network-bind (local unix-socket (literal "${esc}")))`);
      lines.push(`(allow network-inbound (local unix-socket (literal "${esc}")))`);
      lines.push(`(allow network-outbound (local unix-socket (literal "${esc}")))`);
    }
  }

  return `${lines.join('\n')}\n`;
}

export function isPathWithinAllowedRoots(targetPath, allowedRoots) {
  if (typeof targetPath !== 'string' || !targetPath.trim()) return false;
  if (!Array.isArray(allowedRoots) || allowedRoots.length === 0) return false;
  let resolvedTarget;
  try {
    resolvedTarget = fs.realpathSync(path.resolve(targetPath));
  } catch {
    const abs = path.resolve(targetPath);
    try {
      resolvedTarget = path.join(fs.realpathSync(path.dirname(abs)), path.basename(abs));
    } catch {
      resolvedTarget = abs;
    }
  }

  for (const root of allowedRoots) {
    if (typeof root !== 'string' || !root.trim()) continue;
    let resolvedRoot;
    try {
      resolvedRoot = fs.realpathSync(path.resolve(root));
    } catch {
      resolvedRoot = path.resolve(root);
    }
    const rel = path.relative(resolvedRoot, resolvedTarget);
    if (rel === '' || (!rel.startsWith('..') && !path.isAbsolute(rel))) {
      return true;
    }
  }
  return false;
}
