// SEAM-V17P Frozen Plugin Contracts Entrypoint (JS/ESM)
// CONTRACT_VERSION = "v17p-plugin-contract/1"

import fs from 'node:fs';
import { fileURLToPath } from 'node:url';

export * from './errors.mjs';
export * from './manifest.mjs';
export * from './lifecycle.mjs';
export * from './authority.mjs';
export * from './ipc.mjs';
export * from './events.mjs';
export * from './store_layout.mjs';

export const FIXTURES_PATH = fileURLToPath(new URL('./fixtures.json', import.meta.url));

export function loadFixtures() {
  return JSON.parse(fs.readFileSync(FIXTURES_PATH, 'utf8'));
}
