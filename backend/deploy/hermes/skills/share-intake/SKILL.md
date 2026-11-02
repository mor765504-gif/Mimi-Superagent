---
name: share-intake
description: "The user sent a link or share text from Bilibili, Douyin, YouTube, X, Reddit, Xiaohongshu, Instagram, TikTok, WeChat, ChatGPT, Claude or Gemini: call the corresponding existing link tool and return its files. ChatGPT shares also support confirmed proposals."
version: 1.1.0
metadata:
  hermes:
    tags: [AssistHub, share, ChatGPT, intake]
---

# 分享链接 → 平台工具 → 文件

For links or share text from the twelve supported platforms, call `link_intake_create`
with the user's complete text. Chinese share prose and short links are accepted. The host
selects the existing platform provider. Do not start with generic web fetch or substitute
discussion of the topic for acquiring the requested file.

## Platform files

- Show every returned file's filename and signed download_url; links expire after one hour.
- Describe only the acquired representation: HTML is a page original, MP4 is a video,
  PNG/JPEG is an image. Never describe an HTML page as a downloaded video or transcript.
- `cards_delivered=true` proves the configured card transport returned receipts. Otherwise
  give the file links yourself; do not say the user received an attachment.
- When that receipt is true, report that the download card has been sent to this chat.
  Do not download/re-send the file or ask the user for another delivery channel.
  A text-only oEmbed or HTML file shows what this tool acquired; it does not establish
  that the source contains no images, video or other unavailable representations.
- Report a failed/partial phase and its reason accurately. An unavailable parser does not
  prove the server denied access. Login/challenge restrictions must not be bypassed.
- Original-only results do not prove transcription, translation, OCR or video analysis.
- When the user explicitly requests extracted document text, pass
  `requested_outputs: ["document"]` to the same `link_intake_create` tool. It
  reuses the existing local document parser and returns a separate derived TXT.
  Report its derive receipt and coverage gaps; never count retained originals as
  conversion success. Transcript/OCR have existing native implementations but
  lack this channel's durable jobs, current release/egress authorization and
  provider/budget binding. Translation is not implemented and has no target-
  language input. Other unsupported outputs have no share-host deriver. Report
  the returned blockers; publication alone does not implement them. Do not borrow the school binding.
  Those actions still require their existing tools' MaterialRef and authorization.
- A ChatGPT share returns the existing snapshot/analysis format described below.

## When a share link arrives

1. Call `share_intake_create` with the link. Do not open, fetch or summarise the page yourself,
   and do not ask the user what to do with it first.
2. If `status` is `failed`, send `message` as it is. Do not guess what the conversation said.
3. If `cards_delivered` is true, the download card and the suggestions card are already in the
   chat. Reply with one short line at most (e.g. "卡片在上面，点确认就好。"). Do not repeat the list.
4. If `cards_delivered` is false, write it yourself, download link first:
   `📄 已转换为 Markdown` + filename + the link + "下载链接 1 小时后失效", then the recommended
   proposals and the ones not selected, then ask 确认 / 调整 / 忽略.
5. If `analysis.status` is `failed`, the Markdown still exists: give the link and say the content
   check failed, so nothing was suggested. If it is `empty`, say nothing needed recording.

Keep `snapshot_id` and `proposal_set_hash` from the result: every later call needs both.

If the result has `hint`, end your reply with that sentence as it is (the user has a dedicated
「转链接」 window for these links). Say it once per link, never instead of handling the link.

## When the user decides

- 「确认」/「好」/「加吧」 → `share_intake_apply` with `snapshot_id` and `proposal_set_hash`, no
  `proposal_ids` (the recommended ones).
- 「只加 1 和 3」/「第二个不要」 → number N on the card is `proposal_id` `pN`; pass exactly the ones kept.
- 「忽略」/「都不要」 → `share_intake_dismiss`.
- 「调整」 with nothing else → ask which numbers to keep.

Never call `share_intake_apply` without the user's go-ahead in this conversation.

## Reporting what happened

Report only what `results` says, one line per item:
- `created` → ✓ title + what it became
- `duplicate` → ✓ title, "之前已经加入过，没有重复创建"
- `failed` → ✗ title + `detail`
If `status` is `refused`, send its `message`; nothing was written. Never say "处理好了" unless every
item has a `created` or `duplicate` result.

The conversation's full text never comes to you and must not be copied into memory.
