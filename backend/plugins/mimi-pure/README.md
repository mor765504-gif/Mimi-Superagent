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
- **Durable Across Restarts & Upgrades**: Pure mode and disabled recommendation flags persist across restarts, migrations, and OTA upgrades until explicitly re-enabled by the user.

## Core Settings Alternative

You do **not** need to install `mimi-pure` to disable commercial recommendations or select BYOK / self-hosted mode. Mimi core settings expose `set_commercial_recommendations(enabled=False)` directly.

## Usage

### Python Extension API

```python
from deploy.mimi_cli.official_services import OfficialServicesConfigStore
from plugins.mimi_pure.mimi_pure import MimiPurePlugin

store = OfficialServicesConfigStore("/path/to/mimi/state")
plugin = MimiPurePlugin()

# Enable Pure mode (disables commercial recommendations & cloud referral prompts)
plugin.enable(store)

# Disable/uninstall Pure mode (keeps user opt-out unless restore_recommendations=True)
plugin.uninstall(store, restore_recommendations=False)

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

Call `plugin.uninstall(store)` (or `plugin.uninstall(store, restore_recommendations=True)` if you explicitly want commercial recommendations restored) and remove the `mimi-pure` plugin directory.
