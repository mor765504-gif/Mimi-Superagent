# Privacy withdrawal / 隐私撤回记录

Date / 日期：2026-11-03 (Asia/Shanghai).

Status / 状态：**PRIVATE; PUBLICATION WITHDRAWN; PRIVACY ACCEPTANCE FAILED / 已私有；公开已撤回；脱敏验收失败**。

## Confirmed action / 已确认动作

The newly created `mor765504-gif/Mimi-Superagent` repository was changed from public to private after the user identified missing redaction. Authenticated GitHub metadata returned `visibility: PRIVATE`; anonymous repository API access returned HTTP 404. All source files, branches and histories remain preserved privately. Original source repositories were not modified.

用户指出脱敏遗漏后，新建仓库 `mor765504-gif/Mimi-Superagent` 已由公开改为私有。登录态 GitHub 元数据返回 `visibility: PRIVATE`，匿名仓库 API 返回 HTTP 404。全部源码、分支和历史保留在私有仓中，原始来源仓未修改。

Changing visibility stops ordinary unauthenticated repository access. It does not recall copies already downloaded, cached or otherwise retained outside the repository. No statement is made that nobody accessed the prior public repository.

改为私有阻止常规匿名仓库访问，但不能撤回外部已经下载、缓存或留存的副本；不声称之前无人访问。

## What went wrong / 失误原因

The publication verified credential-pattern findings, source-tree identity, ancestry, builds and functional smoke behavior. Those checks did not establish that private documentation, personas, deployment records, host paths, test evidence or commit metadata were suitable for public disclosure. Treating the credential review as sufficient privacy review was incorrect.

之前验证了凭据模式命中、源码树完整性、祖先历史、构建和功能冒烟。这些检查没有证明私人文档、人物设定、部署记录、主机路径、测试证据和提交元数据适合公开；将凭据核查视为足够的脱敏核查是错误的。

The source already provides an explicit public-export boundary in `backend/deploy/org_sync/export.py` and its README: copy sanitized current source without source Git history; exclude private production snapshots and source-only privacy policy; replace private persona paths with neutral templates. The publication instead copied the private source trees byte-for-byte, including that source-only policy, and retained their complete ancestry. The existing export path was not used.

来源仓已有 `backend/deploy/org_sync/export.py` 和对应 README，明确采用脱敏后的当前源码、不复制来源 Git 历史、排除私人生产快照及仅源侧使用的隐私策略，并将私有人物配置替换为中性模板。此次发布却逐字节复制了私有源码树（包括仅源侧策略）及完整祖先历史，没有使用既有脱敏导出流程。

## Confirmed affected surfaces / 已确认遗漏面

Values are deliberately omitted from this report. Paths are examples, not an exhaustive list.

本报告不复述敏感值。以下路径是示例，不是完整清单。

| Surface / 信息面 | Example path / 示例路径 | Finding / 发现 |
|---|---|---|
| Private persona / 私人人物配置 | `backend/deploy/hermes/persona/card.json` | Known private identifiers; existing exporter replaces this file / 含已知私人标识，原导出器要求替换 |
| Deployment state / 部署状态 | `backend/docs/SERVER_STATE.md` | Existing exporter excludes this record; local user paths remain / 原导出器排除该记录，现有内容含本机用户路径 |
| Network deployment / 网络部署 | `backend/infra/docs/production-state.md` | Known private values and non-allowlisted network address / 含已知私有值和非允许清单网络地址 |
| Contact details / 联系信息 | `backend/deploy/caddy/mimi-oauth/privacy.html` | Personal email/private identifier under the existing policy / 依既有策略命中私人邮箱与标识 |
| Host/test evidence / 主机与测试证据 | `frontend/tests/features/gu_renderer/evidence/attempt4/native-snapshot.json` | Local account paths and identifiers / 含本机账号路径与标识 |
| Source-only privacy configuration / 仅源侧隐私配置 | `backend/deploy/org_sync/private-policy.json` | Exporter explicitly excludes its own directory; it was published with the source tree / 导出器明确排除自身目录，本次却将其一起公开 |
| Reachable Git history / 可达 Git 历史 | Both imported parent histories / 两边导入父历史 | File contents and author/committer metadata are reachable even after a new deletion commit / 新增删除提交不会移除仍可达的旧内容及作者元数据 |

## Bounded inventory / 有界盘点

Current tracked-tree baseline: `17e3adedd0cd10c4debd43611d1d98c1fd919069`.

Using the existing source privacy policy against tracked text yielded the following file-level matches. Categories overlap; policy literals can include project identifiers and legitimate test examples, so these are review candidates, not a count of independent confirmed leaks. This inventory is not a complete semantic privacy audit.

对当前受控文本应用来源仓既有隐私策略，得到以下文件级命中。类别有重叠，策略字面值可能包含项目标识和合法测试示例，因此这些是待核查项，不是独立已确认泄露条数；该盘点也不等于完整语义脱敏审查。

| Category / 类别 | Matched files / 命中文件数 |
|---|---:|
| Known private replacement value / 已知私有替换值 | 620 |
| Private local home path / 私有本机用户路径 | 502 |
| IPv4 outside the existing public/example allowlist / 既有公开或示例允许清单之外的 IPv4 | 32 |
| Email outside the existing public/example allowlist / 既有公开或示例允许清单之外的邮箱 | 13 |
| Backend paths excluded by the existing exporter / 既有导出器应排除的后端路径 | 662 |

The 2,112 commits reachable at this baseline also include original author/committer metadata; a coarse non-noreply/non-example email check matched 1,354 commits. This is a candidate count, not evidence that every address is private. Both file history and commit metadata need explicit review for any future public export.

该基线可达的 2,112 个提交还包含原作者/提交者元数据；粗略的非 noreply、非示例邮箱规则命中 1,354 个提交。这只是候选计数，不证明每个地址都属私有。后续公开必须同时检查文件历史及提交元数据。

## Release boundary / 后续公开边界

- Do not change this contaminated repository back to public after merely deleting current files. Existing branches, PR refs and imported ancestors would still need treatment. / 不得只删除当前文件后直接恢复公开；现有分支、PR 引用和导入祖先仍需处理。
- Keep this full-history copy private as the reconstructable source archive. Prepare any public candidate in an independent repository with no original Git parents or imported object database. / 完整历史副本留作可重建的私有源归档；公开候选应在独立仓库准备，不携带原 Git 父提交或对象库。
- Use the existing exporter as a starting point, extend review to the frontend, replace private persona/configuration with neutral templates, and examine docs, evidence, binary/media metadata, URLs, filenames and commit identity. Passing regex scans alone is insufficient. / 以既有导出器为起点，补充前端审查，将私人人物和配置替换为中性模板，并检查文档、证据、二进制/媒体元数据、URL、文件名及提交身份；仅正则扫描通过不足以验收。
- Preserve application behavior and test the exported candidate. Report intentional exclusions and substitutions. / 保持业务行为并测试实际导出候选，列明排除和替换范围。
- No replacement public candidate has been accepted or republished by this withdrawal. / 本次撤回尚未验收或重新发布替代公开候选。

The earlier build, source identity and bounded functional test results remain valid for their recorded versions. Their successful status does not certify publication privacy. Documentation corrections here do not modify product code or imply a production deployment.

此前构建、源码身份和有界功能测试结果在原版本范围内仍有效，其成功状态不证明公开隐私合格。本次文档更正不修改产品源码，不构成生产部署。
