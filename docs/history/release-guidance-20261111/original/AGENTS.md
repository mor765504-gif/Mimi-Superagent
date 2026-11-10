# Mimi-Superagent · release repository

## Current user decision (2026-11-07)

`mor765504-gif/assisthub` is Mimi's only experiment/development source repository. This repository is the release destination, not a second feature-development home. Read [REPOSITORY-MODEL.md](REPOSITORY-MODEL.md) before changing repository structure or publication behavior. This explicit user decision supersedes older statements that treat this repository as the ongoing development authority.

New Core/Hermes/Web/Mac features, architecture experiments and development fixes belong in assisthub. Here, review version-pinned release candidates, packaging and delivered documentation. Release fixes must be traced back to the experiment source rather than independently maintained in both repositories.

Migration is not complete: PR15 and its inherited product candidate remain here at their recorded refs until safely imported. Do not delete their branches or declare them released merely because the repository model changed. PR14 governance design and PR16 reconciliation are separate document deltas.

This repository and its imported history remain private. Do not publish private history, credentials, runtime state or personal persona. Reuse the existing sanitized exporter; repository reorganization is not deployment or permission to change visibility.

## Existing component rules

本仓仍保留配套源码：`backend/` 为 AssistHub，`frontend/` 为 Mimi UI。导入来源与原始提交见 `sources.lock.json`。修改子目录前，读取并继承该目录的 `AGENTS.md` 及更深层规则；子项目原有架构、测试入口与权限边界继续有效。根目录的准备与检查工具不替代子项目验收。
