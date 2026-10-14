# Multimodal ownership: mimi takeover (2026-10-15)

Status: **school multimodal permanently retired. The default (mimi) profile owns
Bailian multimodal.**

Supersedes the ownership sections of
[`secretary-school/WIRE-MULTIMODAL.md`](secretary-school/WIRE-MULTIMODAL.md); the
model allowlist, budget semantics and OCR/ASR limits recorded there still apply.

## What changed

| Layer | Before | After |
|---|---|---|
| Ingress plugin | `school_ingress` (389 lines; bound to school secrets and turn auth) | `mimi_media_ingress` (194 lines; no turn credential, no broker, no Core coupling) |
| Profile | `school` | `default` (mimi) |
| Blob / ledger root | `/var/lib/assisthub-school/multimodal-blobs` (assisthub-school 0700) | `/var/lib/assisthub-hermes/multimodal-blobs` (hermes 0700) |
| Host projection | `/etc/assisthub-providers/multimodal-host.json` | `/etc/assisthub-providers/multimodal-hermes.json` |
| Credential | `bailian.env` root:assisthub-school 0640 | unchanged file, plus ACL `u:hermes:r` |
| MCP interpreter | `/opt/assisthub-school/venv/bin/python` | `/home/hermes/.hermes/hermes-agent/venv/bin/python` |
| MCP source | school release tree | `/opt/assisthub-lean/current` (root:root 0755) |

## Why this was not a permission change

`adapters/multimodal/production.py` enforces:

```python
def private_root(root):
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError('invalid_private_root_permissions')
```

The budget ledger (`budget.json`), the material registry and the job store all live
under that same root. Its owner must equal the calling uid, so two profiles can
never share a blob root — and a second root would silently double the local
200-request / 10800-audio-second monthly cap. Ownership was therefore
**transferred, not shared**: the existing ledger (2 requests / 219 s consumed in
2026-10) moved with the directory, so no quota is bypassed.

`load_host_context()` does not compare owner/chat against the live session; only
the ingress helpers (`load_ingress_registry`, `is_ingress_outbound_active`) do, and
`mimi_media_ingress` passes the projection's own values, making those checks
self-consistent rather than cross-profile.

## Plugin contract

`deploy/hermes/plugins/mimi_media_ingress` registers three hooks:

- **`pre_gateway_dispatch`** — reads this event's `media_urls`, validates each file
  (regular file, no symlink, ≤100 MiB, ≤16 uploads), registers the bytes as a
  `MaterialRef` (`surface=mimi-lark`, `blob_ref=blob:mimi-media/<sha256>`), caches
  the record for 300 s, and clears `event.media_urls` **only when** every
  attachment registered and the host's free-only guard is usable. Otherwise the
  native vision/audio path is left untouched.
- **`pre_llm_call`** — supplies the cached `MaterialRef` list to the model.
- **`pre_tool_call`** — admits `mcp__multimodal__*` only with a bound session.

Deliberately absent: school's secret scope, `TurnSigner`, broker calls, the
learning-command path and Core coupling. The default profile is single-owner, so
the gateway's Feishu allowlist is the trust boundary.

## Net capability gain

The default profile already had hermes-native `vision` (`auxiliary.vision` →
`workbuddy-local`). What Qwen adds is three capabilities it did not have: **ASR
transcription, PDF/scanned-page OCR, and video analysis**.

## Rollback

```bash
systemctl stop hermes-gateway-7944f2ae.service
# restore config + plugin list
cp /home/hermes/.hermes/config.yaml.bak-mm-ingress-<ts> /home/hermes/.hermes/config.yaml
# move the ledger back and re-own
mv /var/lib/assisthub-hermes/multimodal-blobs /var/lib/assisthub-school/multimodal-blobs
chown -R assisthub-school:assisthub-school /var/lib/assisthub-school/multimodal-blobs
setfacl -x u:hermes /etc/assisthub-providers/bailian.env
# re-enable school multimodal in the school profile, then restart both units
systemctl start hermes-gateway-7944f2ae.service assisthub-school.service
```

Backups taken before the move: `/root/mm-takeover-<ts>/` on the host
(`etc-assisthub-providers.tgz`, `hermes-config.yaml`, `school-config.yaml`,
`school-multimodal-blobs.tgz`).
