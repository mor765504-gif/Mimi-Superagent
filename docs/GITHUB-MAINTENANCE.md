# GitHub publication preparation (private staging)

This document is for private release preparation; do not include internal workflow links or history in the public export. Existing [publication boundaries](PUBLICATION.md) remain authoritative. The development repository and original release repository remain private. No settings, production artifacts, source pins, engineering guidance or acceptance evidence are changed by this documentation proposal.

Reference: [DSH README](https://github.com/deepseek-ai/deepseek-harness), [contribution policy](https://github.com/deepseek-ai/deepseek-harness/blob/master/CONTRIBUTING.md), [community](https://github.com/deepseek-ai/deepseek-harness/discussions), [releases](https://github.com/deepseek-ai/deepseek-harness/releases).

## Public repository setup checklist

- About: "Mimi Superagent: Your agent. Your models. Your workspace."
- Topics: ai-agents, agent-harness, mimi, mimi-plugin, mcp, genui, byok, self-hosted.
- Use the three READMEs, the existing MIT license, contribution and safety information, benchmark evidence policy and actual third-party notices. Preserve the actual public source/version boundaries.
- Prefer Discussions for initial feedback; proposed categories match DSH: Announcements, General, Ideas, Polls, Q&A, and Show Your Plugins! Post and pin community guidelines and plugin-sharing instructions. Disable Issues only if appropriate on the reviewed public repository. If Pull Requests remain visible, explain the initial external-PR policy in CONTRIBUTING.md; do not claim that tab can be hidden.
- Enable and verify private vulnerability reporting before announcing support. Do not invent an email address, Discord server, website or installation command.
- Use a GitHub release per accepted version. Initial preview releases should be marked Pre-release. Add release notes in English, 简体中文 and 繁體中文, organized by features, improvements, fixes, breaking changes and known limitations. Include real assets, platform/architecture, exact source identity and SHA-256 checksums only after acceptance. Do not publish an empty or unaccepted release as ready.
- Add the real Developer Log 001 and real product screenshots after their URLs and artifact versions are verified. Do not use placeholder screenshots, download links, version tags or metrics.
- Review sanitized export, independent history, licenses, secret scanning, artifact scope and actual README links. Verify GitHub light/dark rendering and all three language links. Do not change the existing private repository visibility.

The release manager must configure these settings in the approved public repository. This branch contains documentation only.
