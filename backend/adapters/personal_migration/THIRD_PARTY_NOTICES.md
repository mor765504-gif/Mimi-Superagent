# Third-Party Notices & License Attribution

This package (`adapters/personal_migration/`) incorporates and adapts algorithms,
schema mappings, and parser designs from the following MIT-licensed upstream projects.
All upstream copyright notices and permission notices are preserved below.

---

## 1. NousResearch / hermes-official-plugins (`agent-importers`)

- **Repository**: https://github.com/NousResearch/hermes-official-plugins/tree/main/agent-importers
- **Version**: `1.2.3`
- **Catalog Pinned Commit**: `f814c83d070944b376f44f16b20379867d64cef3d4b`
- **Inspected HEAD Commit**: `6620f7ca295d86cc622e9dc4d5817fd5a695297f`
- **Upstream Host Catalog**: `NousResearch/hermes-agent` (`68a579f098e57b22e4b7d768735af81cd8246059`, tag `canary.20261201T024413Z-v0.23.5`)
- **Adapted Files**:
  - `agent-importers/importer.py` (Claude Code, Codex CLI, Cursor read-only parsers, markdown memory extraction, frontmatter stripping, bash permission rule translation, MCP secret scrubbing)
  - `agent-importers/sync.py` (credential-excluding content digest & incremental sync manifest logic)
  - `agent-importers/openclaw.py` & `skills/openclaw-migration/scripts/openclaw_to_hermes.py` (OpenClaw `.openclaw` / `.clawdbot` / `.moltbot` workspace, `SOUL.md`, `MEMORY.md`, `USER.md`, `openclaw.json`, skills, sessions)
  - `agent-importers/grok_bot.py` (`grok-bot-export` parser, fenced JSON/smart-quote/trailing-comma repair, multi-file bot merge, secret redaction, paused routines)
- **License Compatibility**: MIT (compatible with Mimi VNext18).

```text
MIT License

Copyright (c) 2026 Nous Research

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

## 2. NousResearch / hermes-agent

- **Repository**: https://github.com/NousResearch/hermes-agent
- **Pinned Commit**: `68a579f098e57b22e4b7d768735af81cd8246059` (`canary.20261201T024413Z-v0.23.5`)
- **License Compatibility**: MIT.

```text
MIT License

Copyright (c) 2025 Nous Research

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

## 3. danny-avila / LibreChat (`api/server/utils/import`)

- **Repository**: https://github.com/danny-avila/LibreChat
- **Pinned Commit**: `b59574c6a65270b08475bd3abaa23d1dcabb312d`
- **Adapted Files**:
  - `api/server/utils/import/importers.js` (ChatGPT `mapping` tree lineage traversal, `thoughts` & `reasoning_recap` handling, `code` & `execution_output` formatting, citation linking; Claude `chat_messages` & `content` text/thinking extraction, monotonic timestamp ordering)
- **License Compatibility**: MIT (compatible with Mimi VNext18).

```text
MIT License

Copyright (c) 2026 LibreChat

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
