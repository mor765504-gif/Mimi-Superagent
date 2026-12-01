// Tests run in either canonical AssistHub or the private paired product layout.
import { existsSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

export const productRoot = fileURLToPath(new URL('../../', import.meta.url));
export const backendRoot = existsSync(join(productRoot, 'backend/core/assisthub_core'))
  ? join(productRoot, 'backend')
  : productRoot;
export const pairedLayout = backendRoot !== productRoot;
export const pluginHostContracts = join(backendRoot, 'runtime/plugin-host/contracts/index.mjs');
