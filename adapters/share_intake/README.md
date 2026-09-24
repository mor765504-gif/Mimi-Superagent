# Share Intake (ChatGPT share link → 秘书系统)

The user sends the secretary a `https://chatgpt.com/share/...` link. The secretary answers with a Markdown download link, then says which parts of the conversation are worth recording, and writes only what the user confirms.

```text
share link ─ allowlist + safe fetch ─ Markdown ─┬─ signed 60-min download link   (card 1)
                                                └─ DeepSeek, one call ─ proposals (card 2: 确认 / 调整 / 忽略)
                                                                              │ user confirms
                                                          existing Core commands, request_key per item
```

This is not history sync, bulk import, RAG or a knowledge graph. Only a link the user actively sends enters it.

## Pieces

| File | Role |
|---|---|
| `extractor.py` | URL policy (only `chatgpt.com` / legacy `chat.openai.com` `/share/…`), fetch, page → Markdown |
| `cache.py` | private snapshots under `SHARE_INTAKE_ROOT/snapshots/<si_…>/` (dirs 0700, files 0600), 24 h GC |
| `signer.py` | `HMAC-SHA256(secret, snapshot_id + "\n" + exp)` links, 60 min |
| `analyzer.py` | one DeepSeek JSON call over the snapshot bytes, at most one format repair; usage → Core ledger (`share_intake`) |
| `contracts.py` | proposal validation and the rules enforced in code; proposal → Core command |
| `cards.py` | the three Lark cards (download, suggestions, result) |
| `service.py` | create / apply / dismiss / gc |
| `download_server.py` | the daemon: loopback HTTP download endpoint, unix socket for Hermes, hourly GC |
| `mcp_server.py` | Hermes's MCP tools `share_intake_create`, `share_intake_apply`, `share_intake_dismiss` |

Two windows, one service: 秘秘 (channel `secretary`) and the dedicated 「转链接」 bot (channel `link`, Hermes profile `link-intake`, persona = 秘秘 `deploy/hermes/SOUL.md` + [deploy/hermes/link-intake/ROLE.md](../../deploy/hermes/link-intake/ROLE.md), installed by `deploy/hermes/link-intake/deploy.sh`). The channel is fixed per profile by `SHARE_INTAKE_CHANNEL`; the model never chooses it. A snapshot's cards and its result go back to the window the link came from. When a link reaches 秘秘 while the dedicated window exists, she handles it anyway and adds one line pointing to 「转链接」.

Hermes skills: [deploy/hermes/skills/share-intake](../../deploy/hermes/skills/share-intake/SKILL.md) and [card](../../deploy/hermes/skills/card/SKILL.md). Card button clicks reach Hermes as `/card button {value}`, and the `card` skill is what picks them up. Every card also accepts a plain reply (「确认」「只加 1 和 3」「忽略」).

## Rules that hold whatever the model says

- Nothing is written before the user confirms. A proposal never writes Core by itself.
- Tentative, hypothetical, suggested or example content is never recommended. An event without a concrete start and end is never recommended and cannot be applied. There are at most 8 proposals; the card shows 5 and counts the rest.
- The download and the analyzer use the same bytes. The snapshot stores `content_sha256`, and every read checks it.
- A confirmation must present the `proposal_set_hash` it was shown. It is refused if the set expired (24 h), was changed on disk, or names unknown or non-applicable ids.
- Each write carries `request_key = share-intake:<snapshot_id>:<proposal_id>`. A second confirmation answers `duplicate`, and nothing is created twice.
- Every line of the result comes from a Core receipt: `created`, `duplicate`, or `failed` with its reason.
- Hermes only receives metadata, the link, proposal summaries with a short evidence quote (≤ 200 characters), and receipts. The full Markdown goes nowhere else: not into Hermes memory, not into Core context.
- Only a hash of the share URL is kept beyond the snapshot. The URL itself lives only in `meta.json` for the snapshot's 24 h.

## Conversion

The page's embedded React Flight payload (or the older `__NEXT_DATA__`) is decoded and each visible user/assistant message becomes a `### User` / `### ChatGPT` section. Tables and code blocks are kept. Images and attachments are named, not downloaded. The following are never exported and cannot be switched on:
- internal reasoning (`thoughts`, `reasoning_recap`)
- tool traffic (role `tool`, `tool_response`, `execution_output`, messages addressed to a tool)
- model editable context
- system messages and hidden messages

The format knowledge follows [vl3c/ChatPeek](https://github.com/vl3c/ChatPeek) (checked at `661984c`). Its README says MIT, but the repository ships no LICENSE file or copyright line, so nothing is vendored. `extractor.py` is an independent stdlib implementation, and the test fixtures are synthetic pages built by `adapters/tests/share_intake_fixtures.py`.

## Fetch safety

- `https` only, on an allowlisted host, with a `/share/<id>` path; credentials and ports in the link are refused.
- The host must resolve only to public addresses.
- Redirects are followed by hand, at most 3, and each target is re-checked.
- Timeouts are 20 s, the page may be at most 8 MB, and there is one retry, only on 429, 5xx or network errors.

**chatgpt.com returns 403 to the VPS (Hong Kong).** Set `SHARE_INTAKE_HTTPS_PROXY` to an HTTP proxy in a supported region.

## Failure semantics

- Fetch failure: `deleted`, `private`, `rate_limited`, `network_error` or `unsupported_page`. The user is told which one and no snapshot is kept.
- Markdown ready but analysis failed: the download card still goes out, followed by a card saying no suggestions were made.
- Zero proposals is a normal result.
- GC failure degrades component `share-intake` (an infra item in the engineering view). Core's overall colour is not affected.

## Run

```bash
PYTHONPATH=core:. python3 -m adapters.share_intake convert https://chatgpt.com/share/<id>   # Markdown to stdout, nothing stored
PYTHONPATH=core:. python3 -m adapters.share_intake serve                                   # the daemon (see the systemd unit)
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. python3 -m unittest adapters.tests.test_share_intake_extractor \
  adapters.tests.test_share_intake_download adapters.tests.test_share_intake_analyzer adapters.tests.test_share_intake_apply
```

Deployment templates: `deploy/systemd/assisthub-share-intake.service`, `deploy/systemd/share-intake.env.example`, `deploy/caddy/share-intake.caddy` and `deploy/hermes/share-intake.config.sample.yaml`.
