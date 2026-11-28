# START · VNext18 实际施工入口

状态：预置静态指引 / NOT_RUN。适用于 2026-11-28 VNext18；非历史 10-18 run。收到用户实际启动指令后按本文件行动，不再输出另一份总方案代替施工。总范围和32逻辑席位见 [MASTER_CONTROL](MASTER_CONTROL.md)，分包与接口冻结见 [WORK_PACKAGES](WORK_PACKAGES.md)，集成与恢复见 [INTEGRATION](INTEGRATION.md)，验收见 [V18_ACCEPTANCE](V18_ACCEPTANCE.md)。本文件本身不触发执行、消费或生产发布。

## 0. 取得真实工程状态

在已授权施工宿主查实际路径与运行状态，不假定聊天环境、本地目录、当前账号、模型额度、Mac 权限或远端 main 等于实际目标。读取根 AGENTS 与实际 NEXT、原 run ledger、owner/epoch、在途 claims、授权、累计预算/期限、真实容量、worktree 和未提交变更。保留现存 run、原已通过的证据和未决效果；如旧任务仍在执行，先按原控制协议对账再纳入，不重启第二账本。确认实际 source/release refs 与提交：V17R #478 e252817c 为此前固定基线；#479 245e0d57 为统一 GPT T0=C0 最新合同；#480 为当前总计划。若远端推进，读取真实最新候选并比较差异，禁止回退覆盖独有修改。检查计划分支与实际产品分支可整合范围；两份计划并入同一 integration 施工上下文，不把文档分支当已运行代码，不擅自合并 main。实际分支名/路径/当前 SHA/lease 以宿主事实为准，不在静态文件虚构。

建议只读预检（在实际授权 checkout 内；不要将输出中的私有路径/配置/凭据传给模型或 Git）：
```sh
git status --short --branch
git rev-parse HEAD
git worktree list --porcelain
git remote -v
codex --version
codex login status
limactl --version
limactl list --json
xcodebuild -version
xcodebuild -showsdks
```
仅在实际存在相应命令和适用平台执行。GitHub/CI 的账户额度状态、Apple Team/签名/App Store Connect 与目标网站授权按可用工具查询。没有环境不等于产品失败。无需为 D0 发现的每个缺口阻塞全部施工。

## 1. 启动次序：先实现主控接管，同时推进无依赖叶子

原授权施工负责人是 bootstrap 期间唯一有效 C0，不新增长期第二主控。先 W01 在已登录官方 Codex 真实宿主用批准的固定 GPT model/effort/tier 做订阅只读调用与身份/额度核验，沿原 host binding 读取实际 account/model 能力；再 W02 接上统一秘秘 T0=C0 的持久决策/命名派工/停止/结果消费能力，验证旧 owner 退出、epoch 转移和未知效果协调。完成实际 lease handover 后由同一秘秘持续掌握工程，原 bootstrap C0 不再独立规划。账号/订阅不可用保持明确 WAIT 状态，不自动切换 DS、不自动增加 API 消费。现有独立、已受权的 W 工作可继续，无需等待 GPT smoke 才做源码取证、WPE/Lima 最小构建、iOS 构建预检或视觉清点。

启动实际 D0：
1. E01–E03 和 T01–T04 先固定证据与独立断言，W01/W02 优先。
2. 在已核验容量内滚动派发无冲突的 W03/W04 取证与复现、W05/W09/W11/W14 隔离验证、W17/W18/W19/W20 现有能力核查、W21/W23/W24 独立叶子、W22 远程接入清点。具体准入见 WORK_PACKAGES；未冻结公共接口前只读/隔离 fixture/build，不提前修改共享路径。
3. T0 冻结真实 producer/consumer、公共接口、写集与测试，用原调度机制启动依赖满足的 W 席，逐项消费实际回执，不等待所有研究结束。实际主机核实根 AGENTS 指定 dispatcher（若安装于 ~/.control-plane/bin/dispatch.sh 使用其真实接口），headless codex exec、features.multi_agent=false、关闭 stdin、明确 model/effort/tier/sandbox，保留原 host adapter；不凭文档猜测 launcher 参数，不绕过既有 lease。
4. 32 是最大建议逻辑分工（1+24+3+4），非进程数或 VM 数承诺。实际可用的模型请求并发、内存、CPU、磁盘/IO、GPU、账号/网页、GUI session、CI 真机资源等决定可发数；为主控与独立 T 席保留容量。不为开满席位而拆虚假任务或增加付费。

## 2. 每席实际任务下发应包含的最小信息

使用原工程任务/attempt/claim 工具和账本，不另造可执行指令格式或第二进度数据库。每个包发送：固定源码/实际工作树；责任与非目标；允许写入的精确文件/新目录、禁止写入范围；前置合同/输入/依赖与就绪证明；可测目标与失败/负例；实际模型/effort/tier、权限、资源、原预算/截止；真实测试指令/环境和产物/回执位置；完成条件、阻塞上报与回滚。共享接口由 T0 决策或明确单 owner 先冻结，worker 发现冲突只提交变更请求，不自行扩写。新文件尚无路径由该 owner 先确定并登记，不能整目录通配无界修改。E/T 只读产品源、隔离测试工件。未启动/未获得能力的任务明确待派、WAIT_HOST/WAIT_AUTH 等实际既有状态，不制造正在施工的 UI 或假回执。

## 3. 首个真实成果与停止条件

首个目标是同一秘秘从真实入口收到一个开发目标和一个真实故障，接管原 C0、直接派工、实际收回成果并提交经过独立验收的候选 PR。接通后由秘秘继续整个 VNext18；iOS 第一版由同一工程主控跟进，未就绪功能按真实可用范围呈现。不得把返回一份计划、生成 fixture、worker exit 0、GitHub push 成功、编译成功当产品交付。遇到同因两轮失败无新证据只阻塞相应 lane；额度、资源、授权、真实站点验证或 Apple 账号缺口归对应 gate，不全局停止。用户停止/撤权、实际期限/预算到达时遵循原协议停止新 dispatch、协调原 in-flight 和 UNKNOWN，不启动新 owner 或重置预算。实际合并/发布/部署范围遵循当前已授权规则；不要把本指导当额外生产许可。
