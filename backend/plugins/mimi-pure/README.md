# Mimi Pure (`mimi-pure`)

MIT-licensed standalone open-source plugin that disables commercial recommendations, Tencent Cloud referral placements, and purchase prompts in Mimi using **only** the formal settings / extension API.

## Security & Audit Guarantees

- **Minimal Permissions**: Only `settings:commercial_recommendations:write`.
- **Zero Network Access**: `network_access: false` (never phones home or intercepts network traffic).
- **Zero Telemetry / Content / Secret Access**: `telemetry: false`, `content_access: false`, `secret_access: false`.
- **No DOM Injection or Source Patching**: Operates strictly through the formal `OfficialServicesConfigStore` / host extension API.
- **Preserves User Rights & Data**:
  - Never deletes paid balances, invoices, orders, or user profile data.
  - Existing Official T0 users retain billing/account access and never experience silent model switching or unexpected charges.
  - BYOK and self-hosted modes work with or without Mimi Pure installed.
- **Durable Across Restarts & Upgrades**: The host settings store owns the installed and enabled flags and the user's recommendation opt-out. Keep that settings directory across restarts, migrations, and OTA upgrades. A newer host distribution configuration preserves the opt-out.

## Core Settings Alternative

You do **not** need to install `mimi-pure` to disable commercial recommendations or select BYOK / self-hosted mode. Mimi core settings expose `set_commercial_recommendations(enabled=False)` directly.

## Package and install

Archive the plugin from a reviewed Git revision in the Mimi source repository. The archive contains the manifest, both entrypoints, this README, and the MIT license.

```sh
git archive --format=tar --prefix=mimi-pure/ HEAD:plugins/mimi-pure > mimi-pure.tar
```

Extract the directory alongside the host's other extensions. A Python host can put that directory on its module search path and import `mimi_pure`, or load `mimi_pure.py` directly from the manifest. An ESM host imports `index.mjs` from the extracted directory. Both entrypoints use the runtime standard library and the host's commercial settings API.

### Python Extension API

```python
from deploy.mimi_cli.official_services import OfficialServicesConfigStore
from mimi_pure import MimiPurePlugin

store = OfficialServicesConfigStore("/path/to/mimi/state")
plugin = MimiPurePlugin()

# Enable Pure mode (disables commercial recommendations & cloud referral prompts)
plugin.enable(store)

# Disable Pure mode and retain the recommendation opt-out
plugin.disable(store)

# Explicitly re-enable recommendations when requested by the user
plugin.disable(store, restore_recommendations=True)
```

### Node / ESM Host API

```js
import { createMimiPurePlugin, loadManifest } from "./index.mjs";

const manifest = loadManifest();
const plugin = createMimiPurePlugin(extensionApi);
plugin.enable();
```

## Uninstall

Call `plugin.uninstall(store)` in Python or `plugin.uninstall()` in ESM, then remove the `mimi-pure` directory. This retains the recommendation opt-out. Pass `restore_recommendations=True` in Python or `{ restoreRecommendations: true }` in ESM to restore recommendations at the user's explicit request. ESM hosts persist the uninstall through `setPureMode(false, { installed: false, ... })` and return the updated settings snapshot.
