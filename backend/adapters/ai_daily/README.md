# AI日报 (橘鸦AI早报 → its own Lark bot)

A separate Lark bot, 「AI日报」, next to the secretary. It has two parts:

- **Push**: `python -m adapters.ai_daily --send` reads https://daily.juya.uk/rss.xml and sends today's issue (UTC+8 date) as one card: stories about the five followed families (Grok, Claude, GPT, DeepSeek, Gemini) first, each with its linked title and the publisher's own summary; every other story in a collapsed 「其他 N 条」 panel, titles only; a link to the full issue. A story counts as followed when its title names the model or its maker, or, failing that, the first sentence of its summary does (later sentences often only compare). The families are `FOCUS` in `card.py`. Nothing is rewritten, ranked or summarised by a model.
- **Q&A**: a Hermes profile `ai-daily` on the same host, with this bot's own Lark app and one MCP server (`adapters.ai_daily.mcp_server`). It exposes `get_ai_daily(date?)` and `search_ai_daily(query)` over the last ~10 issues, each story with the publisher's summary. Persona: [deploy/hermes/ai-daily/SOUL.md](../../deploy/hermes/ai-daily/SOUL.md).

The bot is not part of Core. It reads one public URL, holds no business data and cannot reach the secretary's tools.

## Run

```bash
# preview the newest issue's card (network, no Lark, no state)
PYTHONPATH=core:. python3 -m adapters.ai_daily
PYTHONPATH=core:. python3 -m adapters.ai_daily --feed-file saved.xml

# deliver today's issue once; --test posts the newest issue now, marked 【测试】, not counted
... python3 -m adapters.ai_daily --send [--test]
```

`--send` defaults to the Lark backend and needs `ASSISTHUB_AI_DAILY_CHAT_ID`, `ASSISTHUB_AI_DAILY_STATE`, and `FEISHU_APP_ID` / `FEISHU_APP_SECRET` / `FEISHU_DOMAIN` (default `lark`) for the **AI日报 app**. Set `ASSISTHUB_AI_DAILY_BACKEND=wecom_webhook` to send to a WeCom group webhook instead; that path needs `ASSISTHUB_AI_DAILY_STATE` and `ASSISTHUB_WECOM_GROUP_WEBHOOK_URL`. `ASSISTHUB_AI_DAILY_WECOM_FORMAT` selects `markdown` (default) or `news`. The webhook URL is never printed or included in returned errors. The default invocation without `--send` remains a dry-run preview. Template: [deploy/systemd/ai-daily.env.example](../../deploy/systemd/ai-daily.env.example).

## Delivery rules

- The issue usually lands about 09:45 UTC+8. The timer ticks at :20 and :50 from 09:50 to 13:50. Each tick before the issue appears is a quiet `not_published_yet`, and after 14:00 nothing is sent.
- One delivery per local date. On Lark, a send whose outcome is unknown (network, 5xx, rate limit) is retried on the next tick with the same Lark `uuid`. For WeCom, an unknown outcome is recorded and is not resent automatically because the webhook has no idempotency key. A rejected send exits 1 and is not retried that day.
- The WeCom sender limits requests to 20 per rolling minute and splits markdown below 4096 UTF-8 bytes at paragraph/line boundaries where possible, preserving links and inline code and re-fencing split code blocks. News is sent in batches of up to eight articles; titles and descriptions are truncated within their UTF-8 byte limits.
- An unreadable feed is `feed_unavailable`, never an empty issue. An issue whose overview cannot be parsed (a changed page layout) is still sent: the card is orange and says to read the full text.
- The Lark client and state store are shared with `adapters/lark_status`. The state file holds only delivery records.

## Deployment (needs the user's Lark app and approval)

1. Lark developer console (open.larksuite.com): create a custom app 「AI日报」, enable the bot, grant `im:message` and `im:message:send_as_bot`, subscribe to message events over the long connection (websocket), and publish it. Only the user handles its App ID and Secret.
2. VPS, as `hermes`: `hermes profile create ai-daily --clone`. Then in `~/.hermes/profiles/ai-daily/`, replace the Lark values in `.env` with the new app's, merge [config.sample.yaml](../../deploy/hermes/ai-daily/config.sample.yaml), and copy the SOUL. Run `ai-daily gateway install && ai-daily gateway start`, then pair from the phone.
3. Find the private chat id with the new bot (the gateway log after the first DM, or `GET /open-apis/im/v1/chats` with the new app). Write `/etc/assisthub-core/ai-daily.env` (root:assisthub 0640).
4. Install `deploy/systemd/assisthub-ai-daily.{service,timer}`. The code runs from its own release path, `/opt/assisthub-ai-daily/releases/<commit>` with a `current` symlink, so it deploys without moving Core's release. Run `--send --test` once, check the card on the phone, then enable the timer.

Rollback: `systemctl disable --now assisthub-ai-daily.timer`; `ai-daily gateway stop` and uninstall. Neither touches Core or the secretary.
