# ENGINEERING · 工程与已验证生产工作流（独立协议）

**任务性质：** 需求、接口或实现目标相对确定，进行功能开发、修复、集成、部署或已经验证工艺的批量生产。仅在 Router 选中 `ENGINEERING` 时加载本文。

本文件保留 2026-10-11 之前 ASLI 原 `AGENTS.md` 的 Opus/Sol/Haiku 职责、四步工程处理、worktree/PR、并发和出图规则；**这些是工程模式的工具，不是研究或实验的默认流程**。本模式不是 RESEARCH/EXPERIMENT 的下一必经阶段：已知需求可直接工程交付，未证实的新视觉方法则应先独立实验，未经用户授权不应在工程模式强推批量生产。

通用工程纪律在本模式内沿用 [assisthub 仓库架构与总控模型](https://github.com/mor765504-gif/assisthub/blob/main/AGENTS.md#ownership-implementation-and-integration)：main 是集成基线，使用独立分支/worktree，worker 不直接合并，总控审 diff 并集成；沿用 PASS/FAIL 与 suspected_class 回执。生产扩张仅限**已明确可用的任务或独立模块**，不能仅因具备并发能力就提前展开未验证的视频制作方案。

## 分工：Opus 只做判读

| 角色 | 谁来做 | 做什么 |
|---|---|---|
| 判读 | 总控（Opus） | 看证据、定根因、定方案、定交付标准、审 diff、合并 |
| 排查 | Haiku 子代理、Luna High、Gemini 3.8 | 用便宜模型反复试错、收集证据，只读 |
| 方案咨询 | 网页版 GPT（Extra High 或 Pro 档） | 总控没有把握时去问；同时查官方文档和真实资料 |
| 施工、修 bug | Sol 6.1 High | 按派工单在指定 worktree 里改代码 |
| 杂活 | Haiku 子代理 | 登记、格式整理、核对、部署 |
| 前端美化 | Opus 子代理 | 只限界面视觉 |

## 问题处理四步

1. **排查**：派便宜模型只读排查，交回复现步骤、证据（文件和行号、日志、命令输出）和 suspected_class。
2. **定方案**：总控判读根因。没有把握就问网页版 GPT，并查真实资料，不凭印象定方案。
3. **派工**：交给 Sol 6.1 High，派工单写明目标、非目标、允许路径和交付标准（要跑哪些测试，要拿到什么观测结果才算完成）。
4. **验收**：按交付标准验收，总控审 diff 后合并；部署前先备份，再由 Haiku 执行和验证。

调用方式（以 `~/.control-plane/RULES.md` 和 `~/.control-plane/bin/dispatch.sh` 为准，那里记录的是实际用过的命令）：

- 统一派工入口：`~/.control-plane/bin/dispatch.sh <id> <lane> <model> <sandbox> <cwd> <brief_file> <artifact_out>`，会自动加 `-c features.multi_agent=false` 和 `< /dev/null`，并登记 worker。
- Sol 6.1 High：`codex exec -m gpt-6.1-sol -c model_reasoning_effort="high" -c features.multi_agent=false -s workspace-write -C <worktree> "<派工单>" < /dev/null`。Sol 在沙箱里无法执行 `git add`，由总控审核后代为提交。
- Luna High：`codex exec -m gpt-6-luna -c model_reasoning_effort="high" -c features.multi_agent=false -s read-only "<任务>" < /dev/null`。
- 网页版 GPT：`codex exec -m chatgpt-web/pro -s read-only -c features.multi_agent=false -C <repo> "<brief>" < /dev/null`；Extra High 档用 `chatgpt-web/extra-high`。网页版只能看到浏览器，**看不到本地文件，也不能跑命令**：材料要直接拼进 brief（文件内容、`git diff`、日志片段），产物用 `-o` 落盘。按 2026-10-10 用户指示，Pro 可以多用。
- Gemini 3.8：走 `~/.control-plane/bin/agy.sh`，不是 gemini 命令行。`CID=$(agy.sh new --model=flash "<prompt>" < /dev/null)`，然后 `agy.sh wait "$CID" 300 < /dev/null` 取回答复。`flash` 是 gemini-3.8-flash。注意：大包施工时，Gemini 会交出空文件或假测试，只用来排查，不用来施工。
- 健康检查不要用 `/v1/models`（一直返回 502），要发一次真实探针。

## 总控并行编排（仅本 ENGINEERING 模式；2026-10-11 用户确定）

在工作契约明确、依赖和写路径可隔离时，总控不必串行等待。凡是互不依赖的判断，各交给一个**即用即扔的 Opus 5.5 分总控**并行处理（Agent 工具，`model: opus`，后台运行），一条线一个分总控。

| 角色 | 做什么 | 不做什么 |
|---|---|---|
| 总控 | 拆线、定写路径归属、汇总各线回报、做跨线决定、合并 PR、向用户汇报 | 不在一条线上逐件等待；不亲自排查或施工 |
| 分总控 | 在自己那条线上走完「问题处理四步」：派便宜模型排查、判读、派 Sol 施工（`dispatch.sh`）、验收、在 worktree 里提交并开 PR | 不合并、不部署、不直接面向用户、不碰其他线的文件 |

- **派分总控时写明**：这条线的范围、写路径归属（与其他线互不相交）、交付标准、回报格式、返工上限（同一问题返工 2 轮仍不过，就标 BLOCKED 交回）。
- **典型的线**：已有生产方法的出图批次（等待、原图 QC、结论留档）、Sol 施工包验收、入库与面板、基础设施排查。登记、核对这类杂活仍派 Haiku，可与各线同时进行。
- **等待用确定性方式**：后台循环检查产物文件或进程（`until [ -s <产物> ]; do sleep 30; done`），不用模型轮询。
- **出图进程唯一**：同一时刻只有持有出图线的分总控可以启动 `run-pipeline`。
- **入库是交付标准的一部分**：出图批次跑完就入库（board_sync 或自动同步），面板上看不到的批次不算完成。
- **测试先过再推送**：在装好依赖的目录跑通测试后才合并、推送；新开的 worktree 没有 `node_modules`，测试会因缺依赖报错，不能当作结果。

## 出图与素材

- 出图必须用 Saved Chats，禁止 Temporary Chat。两个出图进程不能同时跑：引擎的草稿锁只在单个进程内生效。
- 后台出图要和会话脱钩：`nohup … < /dev/null &`，否则会话结束时进程会一起被带走。
- 风格是电影感：24 帧连续、光影讲究。要保证的是物品和环境真实，不是降低风格。
- 物品和环境不凭印象描述：每个可能画得不真实的物品，都先找真实参照图（官方产品图或实拍照片，去掉标识）。环境首选 Monash 马来西亚校区的实拍，只作参照，不照搬，画面里去掉来往的人。实拍清单：[experiments/E02-set-master/学校实拍清单.md](experiments/E02-set-master/学校实拍清单.md)。
- 先用原来的场景设计验证连续性能不能做到，再评估换成学校场景是否合适。
- **物理逻辑第一位**（2026-10-11 用户确定）：所有 AI 生成的关键帧，透视和物理规则优先于分镜规格、风格和后期便利。规格本身违反物理逻辑时，规格作废，按物理逻辑改规格，不让画面迁就规格。典型例子：人物看着手机时，屏幕朝向人物自己，镜头只能看到手机背面；「屏幕朝镜头、留给后期合成」是错误规格。评审（总控审规格、写提示词、QC 判定）都先过这一关：视线和屏幕朝向、透视与灭点、重力与支撑、接触与遮挡、光源与投影方向。任何一项不成立直接判 FAIL，不降为 WARN。
- QC 七项不可降级：人数和串脸、本人还原度、支撑和座位、物体朝向、动作对象、视线对象、生成文字或色块。另加物理结构（手、接触、遮挡、透视）和镜头间场景一致性。QC 必须看原图，并比较不同镜头之间的一致性。
- 视觉 QC 一律用 Gemini 3.8 Flash（成本最优，2026-10-11 用户确定），提示词以 [qc/QC_PROMPT.md](qc/QC_PROMPT.md) 为准；不用 Sol、Opus 测图。
- 明星形象只在组内和课堂使用，生成图只进私有仓库。
- 与用户交流全程用中文。
- 用户提出的每个疑问，都登记到 [experiments/复盘记录.md](experiments/复盘记录.md)：问题、证据、根因、提示词或流程的改法、验证状态。改法验证后更新状态，旧条目不删。
