# Public source publication / 公开源码发布

> **WITHDRAWN / 已撤回（2026-11-03）**：The source-integrity and test results below remain historical engineering results, but the publication privacy conclusion was inadequate and is withdrawn. The repository is private; the current tree and imported history have not passed privacy acceptance. 下列源码完整性和测试结果仍是历史工程事实，但公开前隐私判断不充分，现予撤回。仓库已转私有；当前文件及导入历史尚未通过脱敏验收。See / 见 [PRIVACY-WITHDRAWAL](PRIVACY-WITHDRAWAL.md)。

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

Tested candidate / 实测候选：`df47bd37a4424448aa10ad55ea98e9d4e6df5321`.

Local environment / 本地环境：macOS arm64, Python 3.13.18, SQLite 3.53.1, Node.js 26.13.0, npm 11.20.0. Commands below used `.venv/bin/python`; no production account or model provider was used.

以下命令使用 `.venv/bin/python`，未使用生产账号或模型 provider。产品基线仍为上述固定源码，后续文档回执不改变实测候选。

| Executed command / 实际命令 | Result / 结果 | Coverage / 范围 |
|---|---|---|
| `python tools/verify_sources.py --exact` | PASS | Both import/current subtrees exact, original parents and histories reachable / 双子树完全匹配，双 parent 与历史可达 |
| `git fsck --full --no-dangling` | PASS | Git object consistency / Git 对象一致性 |
| `python -m unittest discover -s tests -p 'test_*.py' -v` | 17 PASS | 8 importer + 9 root-wrapper checks / 8 项导入器及 9 项根包装工具测试 |
| `python tools/superagent.py check` | PASS | Registry build + 10 Node tests + 10 Python HTTP tests + 3 real SQLite/Core finance contract tests / registry 构建、10 项 Node、10 项 Python HTTP、3 项真实 SQLite/Core 财务跨端测试 |
| `python tools/smoke_fixture.py` | PASS | Actual launcher: 30 mounted features; homepage/health 200, anonymous preferences 401, authenticated preferences 200, invalid Host/Origin 403 / 实际启动器挂载 30 项功能；首页/健康 200，匿名偏好 401，认证偏好 200，错误 Host/Origin 403 |
| `git diff --exit-code -- backend frontend` | PASS | Tests leave product trees unchanged / 测试后产品树未变 |
| New Markdown link and whitespace checks / 新文档链接与空白检查 | PASS | Both language versions and linked local files / 双语文档及本地链接 |

The 30 mounted features are an observation of registration, not 30 completed user workflows. The 40 passing test cases and local HTTP smoke cover the listed assertions only. GitHub CI runs separately on Ubuntu, Python 3.12 and Node 24; its actual per-run status is available in [Actions](https://github.com/mor765504-gif/Mimi-Superagent/actions/workflows/paired-source.yml).

30 项挂载仅证明注册，不等于 30 条用户流程完成。40 项通过的测试及本地 HTTP 冒烟只覆盖表列断言。GitHub CI 单独使用 Ubuntu、Python 3.12 和 Node 24，实际逐次状态见 [Actions](https://github.com/mor765504-gif/Mimi-Superagent/actions/workflows/paired-source.yml)。

During preparation, three scaffold assertions failed on macOS because `/var` and `/private/var` were compared without canonicalization. Root scaffold tests now resolve the temporary root; the same correction is included in the importer template. The first new smoke run used macOS's default temporary directory, which the existing workshop fixture correctly rejected; it now explicitly uses `/tmp`. Its next run exposed an incorrect test assumption of 28 mounts, while the real server mounted 30 including server-only features; the smoke now checks the required functional mounts and reports the observed count. All final candidate commands above passed. No backend/frontend product code was changed for these harness corrections.

准备阶段有 3 项模板断言因 macOS `/var` 与 `/private/var` 未规范化比较而失败，现已在根测试及导入模板中规范化临时路径。新冒烟首次使用 macOS 默认临时目录，被既有工坊 fixture 正确拒绝，现显式使用 `/tmp`；下一次暴露测试误以为挂载数为 28，而服务器实际含仅服务端功能共 30 项，现改为检查必需功能挂载并报告实际数。上述固定候选最终命令均通过；这些测试驱动修正未修改后端/前端产品代码。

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

## macOS preparation boundary / macOS 准备边界

The local macOS build uses private, non-final source inputs. It is neither a sanitized export nor a Developer ID signed/notarized release; local ad hoc signing only verifies bundle integrity. Final packaging must use the exact reviewed paired export supplied by C0 and must pass physical installation, lifecycle, file and notification acceptance. / 本地 macOS 构建使用私有、非最终源码，不是净化导出，也不是采用 Developer ID 签名或公证的发布包；本地 ad hoc 签名仅用于校验包完整性。最终包须使用 C0 提供的准确审查导出，并完成安装、生命周期、文件和通知的物理验收。

The local release entry is `mac/release.py`: it prepares a paired-source package, records the actual source-tree and executable hashes, architecture, binary minimum macOS, kernel pin and direct requirements, and checks the assembled ad hoc signature. Python/runtime setup remains separate; a shell-only app or ZIP is not a complete installation. Final release must be rebuilt from C0's exact reviewed sanitized export and tested physically. The ad hoc signature is not Developer ID or notarization; optional Node, PDF, browser and media tools require separate checks and installation. Same-home backup/restore remains supported; cross-home/cross-user migration remains unsupported. / 本地统一入口为 `mac/release.py`：生成配套源码包，记录实际源码树和可执行文件哈希、架构、二进制最低 macOS、内核固定版本及直接依赖，并校验组装后的 ad hoc 签名。Python/运行时须另行安装；仅含外壳的应用或 ZIP 不是完整安装。最终发布须使用 C0 的准确审查脱敏导出重新构建并物理验收。ad hoc 签名不等于 Developer ID 或公证；Node、PDF、浏览器及媒体等可选工具须分别检查和安装。同目录备份恢复保留；跨目录、跨用户迁移仍不支持。

The current private arm64 preparation app is compiled with a macOS 12.0 Mach-O deployment target; only the present Mac has been tested. This does not establish older-system compatibility: the separately discovered local Node binary itself reports macOS 13.5 minimum. Tool paths and SHA-256 values are privately recorded, revalidated when starting the GUI service, and missing Node is surfaced; optional PDF/media/browser tools remain individually configurable. Final values must be remeasured on C0's exact reviewed source and intended dependencies. / 当前私有 arm64 准备应用的 Mach-O 编译目标为 macOS 12.0，仅在当前 Mac 测试，不能视为旧系统实机通过：本机发现的 Node 二进制本身最低要求为 macOS 13.5。工具路径及 SHA-256 保存在私有目录，GUI 启动服务时重新校验，并提示 Node 缺失；PDF、媒体和浏览器工具按需配置。最终值须针对 C0 的准确审查源码及目标依赖重新测量。
