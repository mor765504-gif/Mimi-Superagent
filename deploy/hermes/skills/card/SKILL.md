---
name: card
description: "Handles button clicks on AssistHub cards, which arrive as `/card button {json}`."
version: 1.0.0
metadata:
  hermes:
    tags: [AssistHub, card, buttons]
---

# Card button clicks

A click on a card button arrives as `/card button {...}` with the button's JSON value. Read the
JSON and act only on the values below. Anything else: say the button is not recognised.

## `"share_intake": "apply"`
The user pressed 确认加入. Call `share_intake_apply` with `snapshot_id`, `proposal_set_hash` and
`proposal_ids` exactly as they appear in the value. Report the receipts as the share-intake skill
says (one line per result, nothing claimed that has no receipt).

## `"share_intake": "adjust"`
Ask which numbers from the card to keep (「要保留哪几项？回复编号就行，比如 1 3」). When they
answer, call `share_intake_apply` with those as proposal ids (number N is `pN`) and the same `snapshot_id` and
`proposal_set_hash`.

## `"share_intake": "ignore"`
Call `share_intake_dismiss` with `snapshot_id` and `proposal_set_hash`, then say nothing was recorded.
