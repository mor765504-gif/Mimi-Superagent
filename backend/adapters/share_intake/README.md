# Share Intake (ChatGPT share link → 秘书系统)

## Platform link host

The same existing MCP/daemon now exposes `link_intake_create(text)` and selects
the existing twelve leaves: Bilibili, Douyin, YouTube, X, Reddit, Xiaohongshu,
Instagram, TikTok, WeChat, ChatGPT, Claude and Gemini. Chinese share prose and
short URLs are accepted; multiple distinct links refuse. ChatGPT retains the
Markdown/proposal/confirmation path. Other platforms acquire provider candidates
through SecureFetcher, adopt original bytes through Core, then serve signed
one-hour downloads from the existing 24-hour snapshot cache. Files are described
by their actual representation; a page HTML is never claimed as a video.

`link_host.py` is trusted single-user host assembly, not a new downloader. Only
configured fixed channel targets and public provider resolutions are accepted;
model input cannot choose owner, credentials, paths, delivery target or grant.
Current invocation authority expires at teardown. Original retention consults
the existing snapshot domain before narrow fallback; this grants no native
multimodal, private-content or paid-model authorization. No analysis/model call
is added for non-ChatGPT platforms. Unknown adoption stays for reconciliation;
known no-effect acquisitions are discarded safely at teardown.

An explicit `requested_outputs=["document"]` reuses the existing local native
document parser and exports a separately marked TXT snapshot. Original files,
parser gaps and conversion status remain separate. Unsupported requests return
finite `blockers`, `requirements` and `operations_started=[]` in the conversion
receipt, without starting any parser/provider job. This host never borrows a
school multimodal binding.

| Output/path | Present implementation and remaining blocker |
|---|---|
| `document` | Local native text/HTML/DOCX/PDF parsing; nontext and OCR gaps remain explicit. |
| Claude/Gemini conversation | Existing leaf parsers; no controlled rendered-page acquisition wired to this daemon. Initial shell HTML is not conversation success. Claude also needs verified final-page identity when DOM canonical is absent. |
| `transcript`, `ocr` | Existing native ASR/OCR code; no share-channel egress authorization, durable original registration, bound job/release lifecycle or provider/budget configuration. Not evidence of platform login or a mandatory fee. |
| `translation` | No translation deriver and no target-language input. Implemented enum does not imply a working converter. An approved model/egress policy would also be needed for a future model implementation. |
| `summary`, `evidence`, `frames` | No corresponding deriver wired to this share host. ChatGPT proposal analysis is a different existing path. |

The original request is link/share text → existing provider → corresponding
file → return to the same chat. Video, conversation and derivative targets must
be assessed separately; downloading shell HTML does not satisfy them. Publishing
the current patch does not implement the missing paths in this table.

The host requires `SHARE_INTAKE_ADOPTER_SOCKET` and `ASSISTHUB_BLOB_DIR`.
The network daemon keeps its existing `assisthub` UID and private staging/cache.
`original_adopter.py` is a separate AF_UNIX-only process using Core's UID. It
accepts only the configured worker peer UID and one read-only regular file FD,
verifies bounded bytes and digest, copies into Core's unchanged 0700 staging,
and invokes only `materials.adopt_original`. Input paths, arbitrary Core
operations, delivery targets and inline/base64 contents are refused. Core's
host socket remains 0600; the network daemon receives no host-socket or staging
permission. Unknown outcomes preserve both stages without automatic resend.
Core originals remain owner-only: export and local parsing use the worker's
exact verified staged bytes after a matching Core adoption receipt, then clean
only confirmed stages at teardown. The daemon needs no Core blob-file read grant.
The new helper unit and its narrow socket capability require deployment review;
the template masks Core database, blob paths and configuration secrets. No
existing directory ownership migration is needed. Missing configuration returns
`link_host_unconfigured` before platform calls.

Acquisition has a 150-second monotonic budget (within MCP's 240-second timeout);
busy requests refuse promptly. Actual HTTP downloads are limited to one active
response through completion, keeping a bounded 100 MiB file within the existing
256 MiB service cap. Platform login/challenge restrictions remain explicit.
`cards_delivered` requires transport receipts; local/isolated delivery is not
proof of real user receipt. A deployment and authorized private-chat canary
remain separate release steps.

### Isolated Linux permission probe

Linux UID994/995 isolation passed on 2026-10-11 using the existing installed
runtime and a fresh temporary Core. This does not prove systemd confinement,
platform acceptance or user delivery. The standalone probe can be repeated after
explicit authorization:

`deploy/checks/link_intake_linux_probe.py --plan` prints the concrete scope without
creating files or processes. Optimized Python is refused before probe execution
so validation assertions cannot be skipped. After explicit approval, run the reviewed script on
Linux with existing Core/worker IDs and their shared primary group:

```bash
sudo /opt/assisthub-lean/closeout-venv/bin/python -B /path/to/reviewed-repo/deploy/checks/link_intake_linux_probe.py \
  --run --repo /path/to/reviewed-repo --core-uid 994 --worker-uid 995 --gid 984
```

Use the existing installed runtime containing `httpx`; system Python on the VPS
lacks that dependency. This reuses installed packages without adding software.
Root is needed only to chown new temporary directories and drop child UIDs/GIDs;
no account, group, ACL, service or production directory/socket is changed. The
probe uses a fresh temporary Core DB and local text fixture, checks actual Linux
peer credentials, FD rejection/adoption, Core 0600 ownership, denied worker Core
access, snapshot/download bytes and exact-stage native parsing, then removes its
temporary tree. It makes no external calls or Feishu sends. It does not test the
systemd sandbox, real platforms, the public download endpoint or user receipt.

For a new LINK12 candidate runtime, install the pinned host requirements into
its own virtual environment. A borrowed package directory used by one local
canary is not a deployment configuration:

```bash
python3.11 -m venv venv
venv/bin/python -m pip install -r adapters/share_intake/requirements.txt
# Optional host-owned media backend (also requires reviewed ffmpeg/ffprobe paths):
venv/bin/python -m pip install -r adapters/link_intake/requirements-media.txt
venv/bin/python -m pip check
```

The entry requirements include existing httpx/native document dependencies and
content lxml/Pillow dependencies at fixed versions. The existing convergence CI
installation also includes these files. `SHARE_INTAKE_MEDIA_BACKEND=ytdlp`
enables the configured backend; the default remains off. Its generated metadata
and manifest are explicitly derived downloads, separate from Core original
adoption. Selected media may be merged into a chosen format; no raw source
snapshot hash is asserted without an actual source capture. Global completeness
uses source expectations and successfully adopted validated media, including
missing music/images, backend failures and candidate limits. Local integration
does not establish production installation or real playback acceptance.

`SHARE_INTAKE_DOUYIN_BACKEND=public_guest` selects the separate reviewed native
Douyin host wrapper; it defaults off. It uses one invocation-local original
guest, transfers the actual validated page/detail wire, and only issues media
from that confirmed detail. Missing guest context or shell-only pages issue no
content success. The existing observed guest_context_missing live gate remains
blocked; local fixtures do not establish real Douyin support. No browser or guest
refresh fallback is enabled by this option.

Activating the helper is a separate persistent capability change: install the
reviewed unit and code over the current release while preserving its Moodle
overlay; verify actual numeric IDs first. The helper runs as Core UID994/GID984,
creates `/run/assisthub-original-adopter` 0750 and `adopt.sock` 0660, and accepts
only peer UID995 for bounded `materials.adopt_original`. Keep Core host socket
0600, Core staging 0700 and Core blobs owner-only; no UID/group migration or Core
restart. Configure the existing share daemon's adopter socket and its own 0700
worker staging; start helper, then restart only share/reload its MCP as needed.
Review effective systemd confinement independently. Rollback removes the added
share binding and stops/disables the helper; preserve originals/snapshots and
unknown stages for reconciliation. Real Feishu verification still needs an
explicit chat target and one-send authorization.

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

With the WeCom outbox backend, delivery methods return after durable local
enqueue, without waiting for receipts under the apply/link locks. The complete
proposal companion is queued first, and its card carries `after=<companion id>`;
the gateway enforces acknowledgement ordering and reports predecessor failures.
If the WeCom card builder rejects an oversized proposal set, a short markdown
message asks the user to reply 「确认/调整/忽略」 instead. Those replies use the same
existing Hermes confirmation/adjustment/dismissal path and saved proposal hash;
the fallback never writes Core automatically. For this backend the legacy
`cards_delivered` field means all requested notifications were locally queued,
including a text fallback, rather than remote acknowledgement or client delivery.

## Rules that hold whatever the model says

- Nothing is written before the user confirms. A proposal never writes Core by itself.
- Tentative, hypothetical, suggested or example content is never recommended. An event without a concrete start and end is never recommended and cannot be applied. There are at most 8 proposals; the card shows 5 and counts the rest.
- The download and the analyzer use the same bytes. The snapshot stores `content_sha256`, and every read checks it.
- A confirmation must present the `proposal_set_hash` it was shown. It is refused if the set expired (24 h), was changed on disk, or names unknown or non-applicable ids.
- Each write carries `request_key = share-intake:<snapshot_id>:<proposal_id>`. A second confirmation answers `duplicate`, and nothing is created twice.
- Every line of the result comes from a Core receipt: `created`, `duplicate`, or `failed` with its reason.
- Hermes only receives metadata, the link, proposal summaries with a short evidence quote (≤ 200 characters), and receipts. The full Markdown goes nowhere else: not into Hermes memory, not into Core context.
- Only a hash of the share URL is kept beyond the snapshot. The URL itself lives only in `meta.json` for the snapshot's 24 h.

## Configured canonical intake (LINK12)

With `LinkHost` configured, both ChatGPT MCP create tools use the #295
turbo-stream parser through the existing fetch/adopt path. Discovery and adoption
use the same verified HTML capture; Markdown and canonical JSON are derived from
that original. Public Gemini/Claude snapshots use the same original/derivation
boundary. Signed downloads preserve the declared Markdown/JSON content types.
Hidden/internal content is handled by the platform parser; an exposed tool record
is distinct from an internal model instruction. Full parser text stays out of MCP
phase receipts.

Completeness reports text/media/attachments separately, nullable expected/observed
counts, the source snapshot hash, final artifacts and missing reasons. Wire/cover
files alone do not prove complete content. The host budgets 32 logical content
assets, two wire evidence assets and two covers, with exact-URL deduplication or
explicit provider rendition/position hints. Overflow preserves acquired files and
names omissions. Generic signature-only media remains unknown/partial until a
real content/media validator proves the requested scope.

ChatGPT's optional analysis and one repair share a 210-second create budget;
acquisition consumes at most its existing 150-second phase allowance. Per-request
remaining time does not mutate the shared model configuration. HTTP headers/body
are bounded and socket-interrupted on deadline; OS DNS resolution is still an
explicit unclosed hard-wall limit. An analysis failure leaves downloads available.
Publication, production deployment and real Lark/device receipt are separate gates.

## Legacy standalone conversion

The page's embedded React Flight payload (or the older `__NEXT_DATA__`) is decoded and each visible user/assistant message becomes a `### User` / `### ChatGPT` section. Tables and code blocks are kept. Images and attachments are named, not downloaded. The following are never exported and cannot be switched on:
- internal reasoning (`thoughts`, `reasoning_recap`)
- tool traffic (role `tool`, `tool_response`, `execution_output`, messages addressed to a tool)
- model editable context
- system messages and hidden messages

The format knowledge follows [vl3c/ChatPeek](https://github.com/vl3c/ChatPeek) (checked at `661984c`). Its README says MIT, but the repository ships no LICENSE file or copyright line, so nothing is vendored. `extractor.py` is an independent stdlib implementation, and the test fixtures are synthetic pages built by `adapters/tests/share_intake_fixtures.py`.

## Legacy standalone fetch

- `https` only, on an allowlisted host, with a `/share/<id>` path; credentials and ports in the link are refused.
- The host must resolve only to public addresses.
- Redirects are followed by hand, at most 3, and each target is re-checked.
- Timeouts are 20 s, the page may be at most 32 MB, and there is one retry, only on 429, 5xx or network errors.

Historical VPS access observations do not prove current reachability. Canonical
intake uses `SecureFetcher` with per-hop public-address checks, numeric IP pinning
and TLS verification, and does not add a proxy fallback for access failures.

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
