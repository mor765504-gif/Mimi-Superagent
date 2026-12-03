# 私有仓库整合：非 Git 资料审计与备份

核查日期：2026-11-08。全部 GitHub 操作为只读。公开仓库未读取或修改。

## 已保存的资料

九个私有源仓库的完整分页 Issue/PR 元信息、正文、会话评论和 Release 元信息已经导出。逐一读取全部 187 个 PR 的 review 列表，均为空；各仓的 inline review comment 列表也均为空。最后一页均不足所用分页上限，且会话评论数与 Issue 列表的 comments 计数相等。

| 仓库 | PR | 普通 Issue | 会话评论 | Release / 附件 | 当前 heads / tags | Wiki 功能 |
|---|---:|---:|---:|---:|---:|---|
| asli-video-pipeline-workspace | 50 | 0 | 0 | 0 / 0 | 53 / 0 | 关闭 |
| Jeon-version1 | 29 | 2 | 28 | 0 / 0 | 42 / 0 | 关闭 |
| mimi-ui-integration-lab | 37 | 0 | 0 | 0 / 0 | 35 / 0 | 已开启，内容未核验 |
| research-agent-v2 | 39 | 0 | 1 | 0 / 0 | 41 / 4 | 关闭 |
| freecast-ios | 17 | 0 | 0 | 0 / 0 | 13 / 0 | 已开启，内容未核验 |
| mimi-reports | 0 | 0 | 0 | 0 / 0 | 1 / 0 | 已开启，内容未核验 |
| school-research-materials | 0 | 0 | 0 | 0 / 0 | 1 / 0 | 已开启，内容未核验 |
| 2026-11-07-06-24-49 | 0 | 0 | 0 | 0 / 0 | 1 / 0 | 已开启，内容未核验 |
| Mimi-Superagent | 15 | 1 | 2 | 0 / 0 | 未重列 | 已开启，内容未核验 |

合计：187 个 PR、3 个普通 Issue、31 条会话评论。拟退休的八个源仓占 172 个 PR、2 个普通 Issue、29 条会话评论，以及当前 187 个 branch heads 和 4 个 tags。`Mimi-Superagent` 是保留仓库，单独计算，不能作为待删除源仓处理。

正文和评论未发现 GitHub 用户上传附件 URL。所有仓库的 Release 列表均为空，因此本次观察范围内没有 Release 附件需要另行下载。所有仓库的 Pages 与 Discussions 功能均关闭。

## PR #15 的最终补录

[PR #15](https://github.com/mor765504-gif/Mimi-Superagent/pull/15) 已在 2026-11-08T13:27:11Z 合并到 `release/mimi-rc-20261105`，merge commit 为 `1dd86db66894ecabcd518be1e5cb1aac8d9fc462`。`Mimi-Superagent/pr15-after-merge.json` 和 `issue15-after-merge.json` 保存了合并后元信息与更新后的正文；这两份补录优先于之前保存的列表快照。这里仅补录根代理的操作结果，本审计代理未执行远端写入。

## 仍需在退休前解决的缺口

- 五个拟退休源仓开启 Wiki 功能：`mimi-ui-integration-lab`、`freecast-ios`、`mimi-reports`、`school-research-materials`、`2026-11-07-06-24-49`。GitHub connector 不支持 Wiki 路径，内容是否为空仍未核验。保留仓 `Mimi-Superagent` 也开启 Wiki。
- 九仓默认分支根目录的 `.gitattributes` 均返回 404。这只能证明该位置未见该文件，不能排除嵌套目录、其他 ref 或历史版本中的 LFS pointer。需要对恢复包的全部 refs 做对象级检查。
- Deployments、仓库级 Actions artifacts 和 workflows collection 路径不在当前 connector 的支持范围；没有因此断言相关资料为空。此包不含完整 Actions 历史日志或二进制 artifacts。根代理另行处理的恢复缓存与 Git bundle 不属于此包。
- 外部主机、GitHub App、webhook、运行机凭据或部署引用未读取，不能仅因源码搬迁成功就断言旧仓没有消费者。

当前默认分支可见的 workflow：ASLI 的 `build-media-previews.yml` 可生成预览并写回自身 main；Jeon 的 `seed-check.yml` 使用 `vars.JEON_RUNNER_LABELS`；保留仓 Mimi 的 main 有 `paired-source.yml`。其他六仓默认分支 `.github/workflows` 返回 404。此观察不覆盖其他分支或仓库外运行。

## 文件与处理

每份分页 JSON 保留原始 GitHub API URL。`refs-current.tsv` 汇总八个拟退休源仓当前 heads/tags，供与旧 `refs.txt` 比对；不含 pull refs。`reviews-batch-*.json` 保存 187 次 review 查询的逐项结果。

仅移除了三个 workflow 目录元信息中临时 `download_url` 的鉴权 query 值，并保留去除说明；Issue、PR、评论正文未改。常见 GitHub token、private key、sk-key、带 token/sig 的 URL 与 basic-auth URL 模式检查未命中，该检查不等于全面秘密扫描。

本地 zip 用于由根代理保存到指定长期目标；单独生成 zip 不代表已持久保存或已完成旧仓退休。
