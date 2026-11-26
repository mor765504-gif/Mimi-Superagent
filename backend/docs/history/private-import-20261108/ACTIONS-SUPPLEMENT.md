# 私有源仓非 Git 资料补录（2026-11-08）

本补录独立于已入库的原审计 ZIP。仅使用只读接口和已有本地恢复元数据，没有新建工作流、上传资料、修改源仓或删除仓库。

## Actions 工件结论

完整列出 8 个拟退休仓库的 273 次 Actions run，并逐次读取工件清单。273 次查询均成功，且每次的 `total_count` 与返回工件数量相等。当前仅有 8 个可枚举工件，每仓一个 `private-source`，全部未过期。8 个工件的 API SHA-256 摘要与字节数均与既有恢复备份清单一一一致，总计 909,520,483 字节。未发现额外独有且未保存的在存工件，新增下载量为 0。

| 仓库 | run 数 | 在存工件 | 已匹配备份 | 字节数 |
|---|---:|---:|---:|---:|
| asli-video-pipeline-workspace | 7 | 1 | 1 | 482,004,430 |
| Jeon-version1 | 254 | 1 | 1 | 344,208,556 |
| mimi-ui-integration-lab | 2 | 1 | 1 | 33,597,910 |
| research-agent-v2 | 2 | 1 | 1 | 29,491,598 |
| freecast-ios | 2 | 1 | 1 | 9,225,809 |
| mimi-reports | 2 | 1 | 1 | 10,091,754 |
| school-research-materials | 2 | 1 | 1 | 894,593 |
| 2026-11-07-06-24-49 | 2 | 1 | 1 | 5,833 |

清单只说明查询时仍可从 API 枚举的工件；不能证明历史上没有被删除或自动清理的工件。本次保留 run 元信息和工件清单，没有下载 Actions 日志。备份对应关系以 API 工件 digest、size 与既有备份清单为依据，本次未重复下载或重新散列约 909.5 MB 的源包。

## 原导出脚本保存范围

已读取 8 个源仓在导出 run 对应精确 commit 上的 `.github/workflows/private-source-export.yml`。7 份脚本共享 blob `d32c3521130f52b96e938d908302f9820f4d20f2`，日期命名仓的变体 blob 为 `3842242aad588e552fa5785d03e90a5336b23d70`。8 份都导出普通仓库 Git mirror bundle、refs、仓库元信息和 Issues、PR、评论、Releases 元信息。Wiki 只保存 `has_wiki` 开关；脚本未克隆 Wiki，也没有实测访问记录。脚本没有枚举、下载 Actions 工件或日志。日期仓脚本还明确将 `wiki` 列于 `not_in_bundle`。完整脚本及来源固定 commit 记录在 `source-export-workflows.json`。

已核对并复制恢复 `backup-manifest`、`source-cache-manifest` 和原始 receipt 作为对照证据；本次未再次解包每个大型源 ZIP。

## Wiki 与最小后续范围

以下 5 个拟退休仓库启用了 Wiki，其内容仍未核验：

- [mor765504-gif/mimi-ui-integration-lab](https://github.com/mor765504-gif/mimi-ui-integration-lab/wiki)
- [mor765504-gif/freecast-ios](https://github.com/mor765504-gif/freecast-ios/wiki)
- [mor765504-gif/mimi-reports](https://github.com/mor765504-gif/mimi-reports/wiki)
- [mor765504-gif/school-research-materials](https://github.com/mor765504-gif/school-research-materials/wiki)
- [mor765504-gif/2026-11-07-06-24-49](https://github.com/mor765504-gif/2026-11-07-06-24-49/wiki)

GitHub 官方文档说明 Wiki 是独立 Git 仓库，普通源仓的 bundle 不能据此视为包含 Wiki。`has_wiki=true` 不能区分开关已启用但从未创建页面的情况。应通过现有、合法授权的已登录访问确认页面；若已初始化，克隆对应 `.wiki.git` 并保留校验后的备份。404 或克隆失败不足以证明 Wiki 为空。

同仓短期 Actions job 使用正常自动签发的 `GITHUB_TOKEN` 和 `actions: read` 可调用官方工件枚举、下载 API。这条备份路径现在没有必要，因为本轮已有只读接口完成了所有当前工件清单且没有新增待下载内容。官方资料未明确保证 `contents: read` 的同仓 `GITHUB_TOKEN` 一定能够克隆 Wiki，因此不能声称该路径已经验证，也不能声称必须使用 PAT。未创建任何新 job 或探查凭据。

Wiki 保存情况和外部消费者、部署依赖等仍需核验；本补录不能作为删除旧仓的依据。`safe_to_delete_sources` 仍为 `false`。

## 证据文件

- `run-inventory.json`：273 次 run 的紧凑元信息和每仓总数。
- `run-page-coverage.json`：各页 run ID 与分页覆盖，Jeon 9 页共 254 条。
- `actions-artifacts-batch-1.json` 至 `actions-artifacts-batch-6.json`：273 次工件查询的完整响应和源 URL。
- `artifact-backup-matches.json`：8 个工件与已保存源包的逐项 digest、size 对照。
- `source-export-workflows.json`：8 个精确 commit 上的原始导出脚本。
- `recovery-*.json`：已有恢复包元数据的原样副本。
- `official-docs.json`：本次使用的 GitHub 官方英文文档及对应主张。

## 官方文档

- [Actions artifacts REST API](https://docs.github.com/en/rest/actions/artifacts)
- [GITHUB_TOKEN](https://docs.github.com/en/actions/concepts/security/github_token)
- [Workflow syntax and permissions](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax)
- [Backing up a repository](https://docs.github.com/en/repositories/archiving-a-github-repository/backing-up-a-repository)
- [Adding or editing Wiki pages](https://docs.github.com/en/communities/documenting-your-project-with-wikis/adding-or-editing-wiki-pages)

## 原包完整性

原包 `mimi-non-git-audit-20261108.zip` 未修改。

- 字节数：537,997
- SHA-256：`7377fd9e4777c94caaefd166938e99e7c1352eb2ef57e2b5771aa3d7ce127af5`
