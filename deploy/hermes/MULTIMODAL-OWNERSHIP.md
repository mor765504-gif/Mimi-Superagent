# Multimodal ownership: mimi takeover (2026-10-15)

Status: **school multimodal permanently retired. The default (mimi) profile owns
Bailian multimodal.**

Supersedes the ownership sections of
[`secretary-school/WIRE-MULTIMODAL.md`](secretary-school/WIRE-MULTIMODAL.md); the
model allowlist, budget semantics and OCR/ASR limits recorded there still apply.

> **Deployment drift — read this before following any line number below.**
> Line numbers here are the *repo* (HEAD) numbers. The tree actually serving
> requests at `/opt/assisthub-lean/current` is the Oct 4 revision `cf21dd3a6`:
> `production.py` is 407 lines there versus 1226 at HEAD. Symbol names are
> stable across the two; line numbers are not. Grep for the symbol, and confirm
> which tree you are editing before you edit it.

## What changed

| Layer | Before | After |
|---|---|---|
| Ingress plugin | `school_ingress` (389 lines; bound to school secrets and turn auth) | `mimi_media_ingress` (236 lines; no turn credential, no broker, no Core coupling) |
| Profile | `school` | `default` (mimi) |
| Blob / ledger root | `/var/lib/assisthub-school/multimodal-blobs` (assisthub-school 0700) | `/var/lib/assisthub-hermes/multimodal-blobs` (hermes 0700) |
| Host projection | `/etc/assisthub-providers/multimodal-host.json` | `/etc/assisthub-providers/multimodal-hermes.json` |
| Credential | `bailian.env` root:assisthub-school 0640 | unchanged file, plus ACL `u:hermes:r` |
| Provider dir | `/etc/assisthub-providers` — hermes traverses only | plus ACL `u:hermes:r-x`; read, not just traverse (see requirement 1) |
| Native `vision` toolset | enabled in the feishu profile | removed from `platform_toolsets.feishu` **and** listed in `agent.disabled_toolsets` (see requirement 2) |
| Visual / OCR model | `qwen3-vl-flash` | `qwen3-vl-plus` — the old id was retired upstream (see requirement 3) |
| MCP interpreter | `/opt/assisthub-school/venv/bin/python` | `/home/hermes/.hermes/hermes-agent/venv/bin/python` |
| MCP source | school release tree | `/opt/assisthub-lean/current` (root:root 0755) |

## Why this was not a permission change

`adapters/multimodal/production.py` enforces:

```python
# adapters/multimodal/production.py:87 (HEAD)
def private_root(root):
    root = Path(root)
    if not root.is_absolute() or root.resolve() != root or not root.is_dir():
        raise ValueError('invalid_private_root')
    info = root.stat()
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError('invalid_private_root_permissions')
    return root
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

## Operational requirements found the hard way (2026-10-15)

All three of the following fail *quietly* — the MCP degrades to a `gap` string
instead of raising — so the wrong first guess is easy to make. They are recorded
here rather than left to be rediscovered on the next rebuild.

### 1. `hermes` needs **read** on `/etc/assisthub-providers`, not just traverse

`bailian.env` carries `u:hermes:r--`, but the *directory* originally granted only
`u:hermes:--x`. That is enough for `stat()` and for `O_PATH|O_DIRECTORY`, and it
satisfies the ACL guard — but it is **not** enough for how the binding is
actually read:

```python
# adapters/multimodal/host.py:25 — _read_fields (called at :60 and :88)
directory = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY)
for component in path.parts[1:-1]:
    child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
```

`O_RDONLY|O_DIRECTORY` requires `r` on **every** path component, so the open
raised `PermissionError`, `host.py:load_host_context` swallowed it into
`binding=None` (`host.py:145`), and every tool answered
`bailian_host_binding_unconfigured` — a message that reads like a missing config
file, not a permission problem. Fix, leaving mask and group bits untouched:

```bash
setfacl -m u:hermes:rx /etc/assisthub-providers   # was u:hermes:--x
```

Verify with `getfacl -p /etc/assisthub-providers`: expect `user:hermes:r-x` and
`mask::r-x` unchanged.

### 2. The native `vision` toolset must be off, in two places

`vision_analyze` (toolset `vision`, `toolsets.py:85`) competes with
`mcp__multimodal__*` for the same intent and loses badly: handed a
`blob:mimi-media/...` ref it answers
`sandbox returned non-image data ... Only base64 data is allowed`, and the model
never reaches the MCP. Disabling it leaves exactly one path for an attachment
instead of two, one of which is broken.

The `vision` toolset is also the one whose env-var fallback names
`OPENROUTER_API_KEY` (`tools_config.py:383`). That entry is a *presence marker*
only — the comment directly above it records that `_toolset_has_keys("vision")`
resolves through `resolve_vision_provider_client()` and "never forc[es]
OpenRouter". So the key is not by itself the paid path this takeover avoids; the
decisive reason to disable `vision` is the capability overlap above, not the key.

Deleting `- vision` from `platform_toolsets.feishu` is **not** sufficient on its
own — the toolset is still offered to the model. Both changes are required:

```yaml
agent:
  disabled_toolsets:
  - vision
```

`agent.disabled_toolsets` is listed in `_CACHE_BUSTING_CONFIG_KEYS`
(`gateway/run.py:4407`), so editing it invalidates cached agents; a gateway
restart is needed regardless.

### 3. `qwen3-vl-flash` is retired, and `MODELS` is append-only

Bailian now answers `HTTP 404 "Model not exist"` for `qwen3-vl-flash`, so visual
and scanned-page OCR calls came back as `model_permission_denied` with
`usage_unknown`. `qwen3-vl-plus` is the account-provided replacement — the same
one `PROVIDERS_AUTH.md` already named as the fallback.

`MODELS` **cannot** simply drop the retired id. `MonthlyBudget.validate_state`
(`production.py:161` at HEAD, `:108` in the deployed tree) rejects any ledger row
whose `model_id` is absent from `MODELS`, and the existing `budget.json` still
holds `qwen3-vl-flash` rows, so removing it retroactively invalidates history
(`invalid_reservation`). **Append only:**

```python
MODELS = ('qwen3-vl-flash', 'qwen3-vl-plus', 'qwen3-asr-flash', 'qwen3-asr-flash-filetrans')
```

Three more places name a model and must agree, or the call fails with
`model_not_allowed` — the binding's `allowed_model_ids` is enforced at runtime:

| File | Field |
|---|---|
| `production.py` | `visual_model_id`, `ocr_model_id`, `provider_capabilities` |
| `pdf_ocr.py:144` | `model_id` |
| `/etc/assisthub-providers/bailian.env` | `allowed_model_ids` |

`qwen3-asr-flash` is still served and needs no change. Note that Bailian's
`/models` listing is incomplete — absence there is **not** evidence of
retirement, so probe with a real request before swapping an id.

The test fakes mirror the runtime allow-list (`tests/bailian_fakes.py`,
`tests/video_fakes.py`). If they drift from it, PDF OCR tests fail with
`model_not_allowed` — which is the check working as intended, not a flake.

## Verification (live Feishu path, 2026-10-15)

An image sent to the bot over Feishu is registered by `mimi_media_ingress`,
routed by the model to `mcp__multimodal__inspect_visual`, and read back field by
field. On a synthetic invoice the model returned all five fields and honestly
reported the `uncertain_fields` gap rather than presenting the result as
authoritative. Before the fixes above the same message produced
`bailian_host_binding_unconfigured`, then `model_permission_denied`, then a
`terminal` call against the blob ref — one failure per requirement listed here.

## Plugin contract

`deploy/hermes/plugins/mimi_media_ingress` registers three hooks:

- **`pre_gateway_dispatch`** — reads this event's `media_urls`, validates each file
  (regular file, no symlink, ≤100 MiB, ≤16 uploads), registers the bytes as a
  `MaterialRef` (`surface=mimi-lark`, `blob_ref=blob:mimi-media/<sha256>`), caches
  the record for 300 s, and clears `event.media_urls` **only when** every
  attachment registered and the host's free-only guard is usable. Otherwise it
  leaves `media_urls` alone — a fallback that is now effectively inert, since the
  native `vision` toolset is disabled (requirement 2). A registration failure
  therefore surfaces as an attachment the model cannot read, not as a native
  vision call.
- **`pre_llm_call`** — supplies the cached `MaterialRef` list to the model. The
  hint has to say more than "here is a ref": a bare JSON dump of
  `blob:mimi-media/...` reads like a file path, and the model will call
  `terminal` on it (`cat blob:...`) and never reach the MCP. The injected text
  therefore states that these are capability/v1 refs, that `terminal`/`file`
  cannot open them, and which tool each media kind maps to.
- **`pre_tool_call`** — admits `mcp__multimodal__*` only with a bound session.

MIME is derived from magic bytes (`_sniff`), not the filename suffix: Lark
downloads arrive under a generic extension, and a suffix-derived MIME disagrees
with what the MCP re-derives from the same bytes, producing
`media_type_mismatch`.

Deliberately absent: school's secret scope, `TurnSigner`, broker calls, the
learning-command path and Core coupling. The default profile is single-owner, so
the gateway's Feishu allowlist is the trust boundary.

## Net capability gain

The default profile already had hermes-native `vision` (`auxiliary.vision` →
`workbuddy-local`), but it cannot read a `blob:` ref, so it is now disabled
(requirement 2) and the MCP is the single path for every attachment. Relative to
what the profile had before, Qwen adds **ASR transcription, PDF/scanned-page OCR,
and video analysis** — and it also takes over plain image reading, which native
`vision` used to handle.

## Rollback

```bash
systemctl stop hermes-gateway-7944f2ae.service
# restore config + plugin list (this also restores native `vision`: it drops
# agent.disabled_toolsets and puts `- vision` back into platform_toolsets.feishu)
cp /home/hermes/.hermes/config.yaml.bak-mm-ingress-<ts> /home/hermes/.hermes/config.yaml
# move the ledger back and re-own
mv /var/lib/assisthub-hermes/multimodal-blobs /var/lib/assisthub-school/multimodal-blobs
chown -R assisthub-school:assisthub-school /var/lib/assisthub-school/multimodal-blobs
# drop the ACLs this takeover added
setfacl -x u:hermes /etc/assisthub-providers/bailian.env
setfacl -x u:hermes /etc/assisthub-providers
# re-enable school multimodal in the school profile, then restart both units
systemctl start hermes-gateway-7944f2ae.service assisthub-school.service
```

The `qwen3-vl-flash` → `qwen3-vl-plus` swap is **not** part of this rollback.
That id was retired upstream and is unreachable for every caller; reverting it
would only restore a broken call. The school release tree carries its own model
ids, which need the same append-only treatment when school is rebuilt.

Backups taken before the move: `/root/mm-takeover-<ts>/` on the host
(`etc-assisthub-providers.tgz`, `hermes-config.yaml`, `school-config.yaml`,
`school-multimodal-blobs.tgz`).
