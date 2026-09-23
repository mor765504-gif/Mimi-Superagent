---
name: share-intake
description: "The user sent a ChatGPT share link (https://chatgpt.com/share/...): turn it into Markdown and suggest what is worth keeping, then write only what the user confirms."
version: 1.0.0
metadata:
  hermes:
    tags: [AssistHub, share, ChatGPT, intake]
---

# ChatGPT share link → 秘书系统

Use this only when the message contains a link that starts with `https://chatgpt.com/share/`
(or the older `https://chat.openai.com/share/`). Any other link, or a message that just talks
about links, is ordinary chat.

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
