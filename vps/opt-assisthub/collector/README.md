# WhatsApp Web Collector

Read-only, allowlist-first collector for an existing WhatsApp account using the WhatsApp Web multi-device protocol through Baileys.

The collector is intentionally deployed stopped until the owner is available to scan the first QR code and provide exact chat IDs for `WA_ALLOWLIST_IDS`. An empty allowlist collects no message content.

This integration uses an unofficial WhatsApp Web client. Login continuity is not guaranteed, and the account may need to be linked again after upstream changes. It must not be used for sending or modifying messages.
