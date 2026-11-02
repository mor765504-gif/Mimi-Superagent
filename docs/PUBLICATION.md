# Public source publication / 公开源码发布

Date / 日期：2026-11-03 (Asia/Shanghai)

Repository / 仓库：[mor765504-gif/Mimi-Superagent](https://github.com/mor765504-gif/Mimi-Superagent)

## Scope / 范围

The user authorized a new **public** repository containing the paired frontend and backend, with English and Chinese operations documentation. This supersedes the earlier private-repository target in the convergence candidate; it does not change the visibility or development state of the original repositories.

用户本次授权新建**公开**仓库，完整汇集配套前后端并提供中英文运维说明，取代早期收敛候选中的私有仓库目标。原仓的可见性与开发状态保持原状。

| Source / 来源 | Commit / 提交 | Tree / 源码树 | Files / 文件 | Ancestor commits including source / 含源提交的历史数 |
|---|---|---|---:|---:|
| `backend/`: `mor765504-gif/assisthub` | `90d1adc2e885c0a6f62f27a57f31347ccaca0320` | `03b613e1ce396a529597562a5a9df3b84a68175c` | 3,123 | 1,840 |
| `frontend/`: `mor765504-gif/mimi-ui-integration-lab` | `bb351475eec57a0c4b0c72c74ff41acf2cf87722` | `b7f7c80aeb2a34ba05b326610fa49882b07a4e81` | 2,009 | 268 |

Import commit / 导入提交：`83989e3798333d7afe18d7c3253abbcabbc0053e`.

The original importer came from the linked convergence candidate, recorded in `sources.lock.json`. It fetched complete history, created a two-parent commit and verified both imported subtrees against their source trees. `git fsck` and the provenance verifier check object connectivity and identity. At publication, the two product subtrees are unchanged; additions are at the repository root. The two source main refs were rechecked and matched these pins during preparation.

导入器来自收敛候选，具体版本写入 `sources.lock.json`。完整抓取历史后创建双 parent 提交，并核对两棵子树与原树一致。`git fsck` 及来源核验工具检查对象连通性和身份。本次发布不修改两边产品子树，新增内容位于根目录；准备时已复查两边 main，与固定来源一致。

Unmerged branches, PR discussion metadata and unrelated projects are not merged into this publication. Existing histories include their original authorship, commit messages and dated evidence; source publication does not turn old reports into current live validation. Hermes remains an external runtime dependency. All existing third-party notices are retained; no blanket license was introduced.

未合并分支、PR 讨论元数据和无关项目不混入本次发布。已有历史保留原作者、提交说明和带日期证据；公开不使旧报告变成本次线上实测。Hermes 仍是外部运行时依赖。第三方声明原样保留，未新增统一许可证。

## Verification / 验证

Final fixed-candidate results are recorded below after the publication candidate is committed. Product baseline remains the imported source versions above; a subsequent documentation receipt does not move that tested baseline.

最终固定候选结果在发布候选提交后记入下方；产品基线仍为上面的固定源码，后续文档回执不会改变实际测试基线。

## Publication review / 公开前核查

Gitleaks 8.30.1 scanned both reachable source histories, including first-parent diffs for merge commits (`--full-history --diff-merges=first-parent`). The merge-inclusive scan emitted 60 backend findings and 33,666 frontend findings; these were reviewed, not described as a zero-finding scan. Matches were source/content hashes, test request UUIDs/process IDs, public OAuth client IDs, synthetic test values, fixed internal identifiers, comments, timezone data, and separate private-key marker strings in a redaction policy. No production credential was identified in this review. Backend working-tree scanning also included nested archive inspection. Private scan reports and test runtime state are not published.

使用 Gitleaks 8.30.1 扫描两边可达历史，包含 merge 提交相对第一 parent 的差异（`--full-history --diff-merges=first-parent`）。含合并差异的扫描分别产生后端 60、前端 33,666 条命中，已分类核查，不将其表述为“扫描零命中”。命中包括源码/内容哈希、测试请求 UUID/进程标识、公开 OAuth client ID、合成测试值、固定内部标识、注释、时区数据，以及脱敏策略中独立的私钥头标记。此次核查未识别出生产凭据；后端工作树扫描包含嵌套归档检查。私有扫描明细与测试运行状态不发布。

This review does not establish zero-access confidentiality or exhaustive absence of sensitive information. No production database, local credential store, browser profile or external account session was read into the new repository. The scan findings did not require removing or rewriting source history.

本次核查不构成零访问保证或敏感信息绝对不存在的证明。未从生产数据库、本机密钥存储、浏览器 profile 或外部账户会话导入数据；已核查命中不要求删除或改写源码历史。

## Operational boundaries / 运维边界

- Code publication, CI, controlled fixture validation and production acceptance are separate results. / 源码发布、CI、受控 fixture 验证与生产验收分别记录。
- The root CI has bounded provenance/tool/build/HTTP checks. Original nested workflows remain unchanged and inactive as root workflows. / 根 CI 覆盖有限的来源、工具、构建和 HTTP 检查；原子目录工作流保留，不自动成为根工作流。
- No VPS deployment, service restart, credential rotation, production migration or real external send was performed. / 本次没有执行 VPS 部署、服务重启、凭据更换、生产数据迁移或真实外发。
- Full functional integration, real provider/customer behavior and public-domain hosting remain outside this publication's verified scope. Historical accepted product results remain valid at their documented scope. / 全功能联调、真实 provider/客户行为和公网域名部署未在本次发布中验证；历史产品接受结果按原记录范围继续有效。

For source rollback, use a normal PR reverting the root publication changes. Preserve the imported histories and any new runtime state; deleting a repository or rewriting shared history is not the rollback procedure. See [English operations](OPERATIONS.md) / [中文运维](OPERATIONS.zh-CN.md).

源码回滚通过正常 PR 撤销根目录发布变更，保留已导入历史与新增运行状态；不以删除仓库或重写共享历史作为回滚流程。
