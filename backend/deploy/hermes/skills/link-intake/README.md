# link-intake

Hermes Skill wrapper for AssistHub's existing 12-platform link intake pipeline (`adapters/link_intake/`), `adapters/share_intake/mcp_server.py` (`link_intake_create`), and `deploy/mimi_cli/mimi_link_features.py`.

## Design

- **Zero parser duplication**: Delegates all URL matching, resolution, pinned fetching, Core adoption, and derivation to existing `LinkIntakeService` / `ProviderRegistry` / `link_intake_create`.
- **12 supported platforms**: `bilibili`, `douyin`, `youtube`, `x`, `reddit`, `xiaohongshu`, `instagram`, `tiktok`, `wechat`, `chatgpt`, `claude`, `gemini`.
- **Original vs. derived separation**: Reports acquired originals separately from derived artifacts; original HTML/media acquisition never counts as transcript/OCR/translation success.
- **External-action guard**: Enforces `deploy.mimi_cli.mimi_skill_features.check_skill_external_action_guard` on any external share/publish action (`auto_send_lark`, `auto_send_private_github`, etc.).

## Usage

### Python

```python
from deploy.hermes.skills.link_intake import intake_via_mcp, intake_via_service, run_link_intake
```

### CLI

```bash
PYTHONPATH=core:. python3 -m deploy.hermes.skills.link-intake.intake --list-platforms
PYTHONPATH=core:. python3 -m deploy.hermes.skills.link-intake.intake --text "https://www.bilibili.com/video/BV1xx411c7mD" --output document
```
