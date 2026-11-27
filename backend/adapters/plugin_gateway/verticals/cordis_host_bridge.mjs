#!/usr/bin/env node
// V17P-W11 Supervisor Bridge for W04 Isolated Cordis Host (`runtime/plugin-host/cordis-host/host.mjs`).
// Launches the real W04 `CordisHost` with `requireOsIsolation: true` (macOS `sandbox-exec`),
// starts its 0600 Unix domain socket server (`v17p-ipc/1`), announces readiness on stdout,
// and shuts down cleanly when stdin closes or SIGTERM/SIGINT arrives.

import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const THIS_DIR = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(THIS_DIR, '../../..');
const CORDIS_HOST_PATH = path.join(REPO_ROOT, 'runtime/plugin-host/cordis-host/host.mjs');

const { CordisHost } = await import(pathToFileURL(CORDIS_HOST_PATH).href);

function readSingleConfigLine() {
  return new Promise((resolve, reject) => {
    let buf = '';
    const onData = (chunk) => {
      buf += chunk.toString('utf8');
      const nl = buf.indexOf('\n');
      if (nl !== -1) {
        process.stdin.off('data', onData);
        process.stdin.off('end', onEnd);
        try {
          resolve(JSON.parse(buf.slice(0, nl)));
        } catch (err) {
          reject(err);
        }
      }
    };
    const onEnd = () => {
      if (buf.trim()) {
        try {
          resolve(JSON.parse(buf.trim()));
        } catch (err) {
          reject(err);
        }
      } else {
        reject(new Error('Missing JSON startup configuration on stdin'));
      }
    };
    process.stdin.on('data', onData);
    process.stdin.on('end', onEnd);
  });
}

async function main() {
  const cfg = await readSingleConfigLine();
  const host = new CordisHost({
    pluginRoots: cfg.pluginRoots ?? [],
    allowedReadPaths: cfg.allowedReadPaths ?? [],
    allowedWritePaths: cfg.allowedWritePaths ?? [],
    grants: cfg.grants ?? { subprocess: false, allowedCwds: [], network: false },
    sessionToken: cfg.sessionToken,
    requireOsIsolation: cfg.requireOsIsolation !== false,
  });

  let shuttingDown = false;
  const shutdown = async (exitCode = 0) => {
    if (shuttingDown) return;
    shuttingDown = true;
    try {
      await host.shutdown();
    } catch {
      // Best-effort cleanup
    }
    process.exit(exitCode);
  };

  process.on('SIGTERM', () => void shutdown(0));
  process.on('SIGINT', () => void shutdown(0));
  process.stdin.on('end', () => void shutdown(0));
  process.stdin.on('close', () => void shutdown(0));

  try {
    const started = await host.start();
    await host.startSocketServer(cfg.socketPath);
    process.stdout.write(
      `${JSON.stringify({
        ready: true,
        pid: started.pid,
        runtime_state: started.runtime_state,
        isolation: started.isolation,
        socket_path: cfg.socketPath,
      })}\n`,
    );
  } catch (err) {
    process.stdout.write(
      `${JSON.stringify({
        ready: false,
        error_code: err?.code ?? 'E_TRANSPORT_FAILURE',
        message: err?.message ?? String(err),
      })}\n`,
    );
    await shutdown(1);
  }
}

main().catch((err) => {
  process.stderr.write(`cordis_host_bridge fatal: ${err?.message ?? String(err)}\n`);
  process.exit(1);
});
