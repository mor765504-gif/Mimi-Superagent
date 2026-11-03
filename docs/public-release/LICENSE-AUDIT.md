# 许可证、Git 历史与媒体边界审计（只读）

日期：2026-11-03。审计针对本次提供的固定当前树；没有修改产品文件、运行产品、提交或发布。为避免把私有来源重新扩散，本报告不抄录第一方源仓地址、源提交/树 ID、私人姓名或其他私有值。

## 范围与证据强度

- `remote-tree.json` 的 recursive tree 未截断，含 5,155 个 blob。文件名/模式清单可完整核对；当前树不含 mode `160000` gitlink，也未发现路径分量名为 `.git` 的受跟踪条目。这不等于已检查服务器上全部 Git 对象或历史。
- 通过 GitHub `fetch_file` 读取了 6 组 link_intake vendored NOTICE、前端/后端共 5 个 npm lock、相关 package.json、根 README、`sources.lock.json`、机场数据许可证及 3 份 native 支持代码许可证。`source/` 在审计期间分批补齐；本报告不声称已完成每个 blob 的许可证识别或二进制逐一元数据检查。
- Git 行为依据英文 git-scm.com 官方文档核对。下面的 Git 验证方案属于待导出候选上执行的门禁；不是对尚未生成的候选仓作出的通过声明。

## L1：第一方许可范围未定义

完整 tree 中 root、`backend/`、`frontend/` 的目录根均没有 LICENSE、COPYING 或 NOTICE 文件。`frontend/package.json` 声明 `private: true`，没有 `license` 字段；已读的 4 个后端 package.json 也没有第一方 `license` 字段。这里的 `private` 是包发布配置，不是软件许可条款。

根 `README.md:77` 起的许可段明确说明没有为组合仓新增统一许可证；`README.zh-CN.md:77` 同样如此。因此不能通过新增一份泛用 MIT 文本，把整个组合树及第三方内容自动标成 MIT。工程上应区分第一方许可选择、保留的第三方组件声明、需要额外确认权利的媒体；本审计不判定许可兼容性或法律结论。

## L2：必须保护的第三方声明

完整 tree 有 16 个文件名包含 LICENSE/COPYING/NOTICE。公开导出如果保留对应代码/数据，必须将相关声明和原文件版权头作为受保护内容，不参与通用姓名、邮箱、组织名、GitHub URL 或 hash 匿名替换。若整个组件被排除，应同时检查它的运行时/构建依赖后再排除对应声明，不能只留代码。

| 路径（相对仓根） | 仓内声明/事实 | 对导出的约束 |
| --- | --- | --- |
| `backend/adapters/link_intake/vendor/reddit/NOTICE.md:3`、`LICENSE` | gallery-dl Reddit slice；NOTICE 写 GPL-2.0-only，注明版本、作者、上游 pin。描述通过独立 JSON 子进程使用，并明确不对进程内组合派生作兼容性声明。 | 保留 LICENSE、版权头、来源和修改说明；不能把子进程描述当作已完成许可兼容性证明。 |
| `backend/adapters/link_intake/vendor/wechat/NOTICE.md:3`、`html2text/COPYING` | html2text；NOTICE 写 GPL-3.0，注明 release、upstream pin 与贡献者；说明 runtime modules 未改。 | 保留 COPYING、上游版权与来源；不能匿名化第三方作者。 |
| `backend/adapters/link_intake/vendor/xhs/NOTICE.md:3`、`LICENSE` | XHS-Downloader slice；NOTICE 写 GPL-3.0，列明移植文件及 import 改动。 | 原声明与修改记录保留。 |
| `backend/adapters/link_intake/vendor/x/NOTICE.md:3`、`LICENSE.md` | FxEmbed；MIT；NOTICE 描述保留的 TS、生成 ESM、generator 及 wrapper。 | 不删原 TS/构建来源后仍声称与原声明一致；保留 MIT 版权和许可文本。 |
| `backend/adapters/link_intake/vendor/douyin/NOTICE:1`、`LICENSE` | Apache-2.0；具体上游 release、commit、3 个 signing 文件及 import 修改说明。 | 保留 LICENSE/NOTICE、公开上游标识与修改说明。 |
| `backend/adapters/link_intake/vendor/bilibili_opus/NOTICE:1`、`LICENSE` | MIT；包含原 C# 文件，Python port 及变化说明。 | 保留 LICENSE、原来源说明；其源哈希属于第三方 provenance，不是第一方泄露黑名单。 |
| `backend/core/assisthub_core/travel/AIRPORT_DATA_LICENSE.txt:1` | MIT；同时列明数据提供者和 Airports 数据来源。 | 数据保留时连同此说明保留；其中公开版权邮箱不能被批量私人邮箱替换规则误删。 |
| `backend/adapters/multimodal/tests/support/native_pin/LICENSE:1` | MIT；Nous Research 版权。 | 若对应支持代码保留，则许可证保留。 |
| `backend/tests/ui26/mimi_memory/native_interface/LICENSE:1` | MIT；Nous Research 版权。 | 同上。 |
| `frontend/tests/features/routines_guard/repair3/native/LICENSE:1` | MIT；Nous Research 版权。 | 同上。 |

已确认的 vendored 声明是 GPL-2.0-only、GPL-3.0、MIT、Apache-2.0。GPL-3.0 文本自身含 AGPL 协作条款，不能凭 `GNU Affero` 搜索命中就把该组件标成 AGPL。当前已读证据未确认独立 AGPL 组件；这不是对全部依赖的 AGPL 排除证明。

## L3：依赖 lock 不能进行机械匿名化

5 份 npm lock 的包条目数依次为：`frontend/package-lock.json` 0 个第三方包；spool-node 2；attendance/moodle 20；vps collector 129；vps moodle 16。此数目为 lock 中的 package entries，不代表所有都在每个平台安装。

- `backend/vps/opt-assisthub/collector/package-lock.json:1233` 的 `node_modules/libsignal` 标注 GPL-3.0、版本 6.0.0，`resolved` 为第三方 Git SSH 来源与固定 commit，没有 npm `integrity`。这是可复现构建的上游定位，不应替换为虚构用户名、虚构 URL 或随机 hash。需保留或显式改成经过验证的公开可取依赖，并重新生成/验证 lock。
- 同一 lock 的 10 个 `@img/sharp-libvips-*` 条目标注 LGPL-3.0-or-later；4 个 sharp wasm/windows 包使用包含 LGPL-3.0-or-later 的复合许可表达式（例如 `:299`、`:567`）。平台条件不应被误读为这些许可一定可忽略。
- `fs-ext` 在 spool-node lock `:14` 和 attendance/moodle lock `:29` 缺 `license` 字段；`qrcode-terminal` 在 collector lock `:1565` 缺该字段。缺字段仅表示 lock 元数据不完整，不是无许可或可任意使用的证据。
- 其他已读 npm 条目含 MIT、BSD-2-Clause、BSD-3-Clause、ISC、0BSD、Apache-2.0。没有下载/执行这些包，也没有验证每个 tarball 的 LICENSE；不能据 lock 宣称完整 SBOM 审核通过。
- Python requirements 与 `ci-requirements.lock` 也应保留真实包名、版本、哈希、索引/上游来源；这些 manifest 并不自动携带完整许可证清单。`frontend/requirements.txt` 固定 httpx、PyYAML；share_intake requirements 固定/引用若干解析和媒体依赖。若将 `pypdf`、Pillow 等实际依赖名匿名化会破坏安装和解释许可证的能力。

建议对 protected third-party 文件建立内容校验；私有数据扫描命中其中公开版权作者/邮箱时，进行结构化豁免并留审计理由。不要对整个 vendor 目录盲目豁免秘密检测；新增凭据仍必须阻断。

## H1：第一方来源及原历史必须与发布候选隔离

`sources.lock.json:3` 的 migration 字段和 `:10` 起 backend/frontend 的 `repo/ref/tree` 记录了第一方源仓及源历史关联；根 README `:53` 起也描述导入来源与历史保留。本次公开导出不能继续用旧 provenance 校验器强制保留那些 ID；应删除/重写该第一方来源信息及调用点，生成仅描述公开候选的 manifest。私有本地审计可保留来源映射，但不能把该映射加入公开候选、CI 日志、压缩包或 public report。

安全边界是从已审阅文件内容创建全新对象库，不是从旧仓改一个 branch：

1. 使用新建的空目录；若目的地存在 `.git`、gitfile、嵌套仓或外链，直接失败。`git init` 在既有仓不会清掉旧对象，因此不能把重新 init 当清理。[G1]
2. 只复制 allowlist 中已审查的内容；不用 clone、mirror、`--shared`、`--reference`、worktree、hardlink/reflink 对象复制或 Git pack/objects 复用。`clone --shared`/`--reference` 会建立 alternates；`--dissociate`/repack 会复制借用对象而不是证明隐私清理。[G2]
3. 过滤继承的 `GIT_*` 环境，特别是 GIT_DIR、GIT_COMMON_DIR、GIT_WORK_TREE、GIT_INDEX_FILE、GIT_OBJECT_DIRECTORY、GIT_ALTERNATE_OBJECT_DIRECTORIES、GIT_CONFIG_* 和作者/提交者覆盖。仅回填本次操作明确允许值；用 `GIT_CONFIG_GLOBAL=/dev/null`、`GIT_CONFIG_NOSYSTEM=1`（或空独立配置）隔离全局/系统 Git 配置；不修改 HOME。[G1][G5]
4. 显式空模板 `git init --template=<empty-directory> -b main <candidate>`；对 Git 命令禁 hooks（例如 `-c core.hooksPath=/dev/null`），禁签名；禁继承 commit template、clean/smudge filter、fsmonitor 和外部属性来源。空 template 避免把本机 hooks/其他文件带入 `.git`。[G1][G5]
5. 在新仓任何 ref 更新前配置 `core.logAllRefUpdates=false`；设置明确中性的 author 与 committer 名称/邮箱、发布批次时间，使用不含来源 ID 的固定提交说明。新 root commit 没有 parent；author 和 committer 是两个需要分别核对的字段，不能只改 `user.name`。[G3][G5]
6. 公开候选审计前不设置 remote；只允许 `HEAD -> refs/heads/main` 及该一个 branch ref。这里“无 refs”准确意思是无旧/额外 refs，不是删除必需的新 main。禁止 refs/replace、notes、tags、remote-tracking refs、stash、packed 旧 refs、reflogs、FETCH_HEAD、ORIG_HEAD、shallow、info/grafts、alternates/http-alternates、commondir、modules/worktrees、promisor/LFS 旁路对象缓存。[G6]

## H2：提交身份及对象集合门禁

对最终候选使用同一隔离环境且关闭 replace 解释（例如 `GIT_NO_REPLACE_OBJECTS=1`）；检查并比较结果，不把原始私有值输出到日志：

| 检查 | 通过条件 |
| --- | --- |
| `git rev-list --all --count` | 恰好 1。另以 `git cat-file -p HEAD` 解析原始 commit；无 `parent` 行，author/committer/email/date/message 与显式批准的公开值一致。 |
| `git for-each-ref --format='%(refname)'`、`git symbolic-ref HEAD` | 只有 `refs/heads/main`；HEAD 指向它。 |
| `git remote` 与 `.git/config` 结构审查 | 发布准备阶段无 remote；无 include/includeIf、private URL、额外 object 路径、unexpected filter、hooks、fsmonitor、credential helper、partial clone 配置。 |
| `.git` 文件系统结构检查 | 是目的地内真实目录而非 symlink/gitfile；没有上节列出的旧 refs、日志、alternate、linked worktree、旧历史旁路。 |
| `git cat-file --batch-all-objects --batch-check='%(objectname) %(objecttype)'` | 实际对象库中恰好一个 commit、零 tag；获得全对象 ID 集 A。此命令包括不可达对象及 alternate stores，所以先检查 alternates 为零。[G4] |
| `git rev-list --objects --no-object-names HEAD` | 获得 HEAD 可达对象 ID 集 B；要求 A = B，防止隐藏的不可达旧 blob/commit/tree。[G7] |
| `git fsck --full --strict --no-reflogs --unreachable HEAD` | exit 0 且没有 missing/corrupt/unreachable/dangling；不可用 `--connectivity-only` 代替完整对象验证。[G8] |
| 检查 tracked tree 与工作区、所有对象文本、文件路径、配置、提交说明及导出 manifest | 不包含第一方私有源地址、旧提交 ID、个人值/密钥及未允许文件；第三方上游来源按许可证保护清单处理。 |

重要：不能要求“新仓全部对象 ID 与源仓完全无交集”。Git blob 的 ID 由类型与内容计算，未改源码/第三方 LICENSE 自然会得到相同 blob ID，未变子树也可能相同。[G9] 正确要求是全新生成对象、不借用/复制旧对象库、只有新 root commit，以及候选对象集合完全由审核后的 HEAD 可达内容组成。“无源 hashes”应指禁止第一方旧 commit/provenance 文本和旧 commit 对象，不应误删必要第三方 pin 或篡改正确的依赖哈希。

## M1：外部及内嵌媒体是独立边界

完整 tree 有 204 个外部媒体文件，合计 31,420,963 bytes：PNG 174、JPG 23、WebP 3、MP4 3、GIF 1。位置分布：`frontend/tests/features` 164；`backend/docs/teardowns` 20；link_intake fixtures 14；deploy/hermes icons 6。小体积测试媒体看似 synthetic 也不能仅凭文件名认定；文档截图和验证截图的像素/帧可能含身份、数据、URL、二维码、签名链接和组织名称。删除 EXIF 不会删除这些像素内容。

前端审计代理对 `frontend/web/shell/prototype.js` 的唯一实际 PNG data URL 做了本地解码/PIL 检查：base64 371,944 字符；278,957 bytes；实际 560×560 RGBA；PIL metadata keys 包含 `srgb` 和 `exif`。PNG chunks 为 IHDR、sRGB、eXIf、18 个 IDAT、IEND；EXIF 顶层为 ExifOffset，嵌套标签名为 ColorSpace、ExifImageWidth、ExifImageHeight，未发现作者/GPS/时间标签。代码显示尺寸另设为 1254×1254，供 9 个 sprite crop 使用。此项证明只排除 `.png/.jpg` 扩展名仍然会保留带 EXIF 的图片，但已识别标签不构成个人信息泄露证据。此处没有抄录 EXIF 值或原图内容；具体元数据值并未由本代理审查，标签检查也不构成版权判定。

导出时应扫描 HTML/JS/CSS/JSON 内 data URI、base64 资源、SVG `<metadata>`、内嵌字体/音视频，而不是只用文件扩展名。需要保留的媒体分别做权利来源核对、解码后元数据字段检查与像素/帧审查；无法完成确认时从候选排除或以新作、无个人数据、无元数据的中性资源替换。无必要的截图/evidence、生产部署图标及 teardowns 素材可不纳入公共发行树。若替换为新 SVG atlas，必须回归 crop/显示/交互；此替换不会代替其他第三方代码的许可证保留。

当前没有依据声称所有图片 EXIF 均安全，也没有依据声称这些媒体的再分发权已确认。没有下载/审查全部 204 个媒体的内容。公开分发可用的媒体清单应成为独立通过项。

补充前端 runtime 证据：`frontend/web/features/preferences/feature.js:28` 起在首次选择 kai 字体时注入远程字体 stylesheet。即使独立字体文件不在tree，也存在外部字体请求与权利来源边界；建议保留字体选择交互和系统fallback，去除未经确认的外链，或改为已核对许可的可分发资源。本报告不抄录原外链。

补充导出器审查：只按 LICENSE/NOTICE 等 basename保护并不足够；COPYRIGHT文件、inline copyright/SPDX头、README中的第三方来源同样需要保护。扫描应区分明确第三方attribution和第一方身份/secret，防止sanitize改写保留的第三方作者声明。review代理按原policy对非docs/engineering且未excluded的backend文本做实测，Copyright/SPDX归属行改写计数为0；因此此项是保护边界建议，不是已观察到的归属被改写事件。仍需对最终候选diff核对。

## 英文官方 Git 依据

- [G1 — git-init](https://git-scm.com/docs/git-init)：新仓与 reinitialize、GIT_DIR/GIT_OBJECT_DIRECTORY、template 优先级与复制行为。
- [G2 — git-clone](https://git-scm.com/docs/git-clone)：本地 hardlinks、`--shared`、`--reference`、`--dissociate`。
- [G3 — git-commit-tree](https://git-scm.com/docs/git-commit-tree)：root commit 无 parent，commit 存储 author/committer 与日期。
- [G4 — git-cat-file](https://git-scm.com/docs/git-cat-file)：`--batch-all-objects` 包含不可达对象和 alternate stores，不受 replace 机制替换。
- [G5 — git-config](https://git-scm.com/docs/git-config)：global/system configuration、core.hooksPath、core.logAllRefUpdates。
- [G6 — gitrepository-layout](https://git-scm.com/docs/gitrepository-layout)：gitfile、alternates、refs/replace、packed-refs、logs、shallow、commondir、modules/worktrees。
- [G7 — git-rev-list](https://git-scm.com/docs/git-rev-list)：`--objects` 与 `--no-object-names` 可达对象列表。
- [G8 — git-fsck](https://git-scm.com/docs/git-fsck)：full、strict、no-reflogs、unreachable 与 connectivity-only 的边界。
- [G9 — git-hash-object](https://git-scm.com/docs/git-hash-object)：由对象类型和内容计算 object ID，文件路径本身不影响 blob hash。
