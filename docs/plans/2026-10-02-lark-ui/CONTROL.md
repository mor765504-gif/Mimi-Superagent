# 秘秘 Lark UI 总控入口

日期：2026-10-02  
状态：设计与施工前指导已发布，尚未施工/部署。

## 1. 权威入口

按顺序读取：

1. 根 `AGENTS.md`
2. `docs/architecture/REPOSITORY.md`
3. `docs/architecture/LEAN_CORE.md`
4. 本目录 `VISUAL_SPEC.md`
5. 本目录 `IMPLEMENTATION.md`
6. 与本轮直接相关的 `deploy/hermes/` 源码和测试

视觉与交互由 VISUAL_SPEC 决定；工程落点、测试和边界由 IMPLEMENTATION 决定。冲突时不要自己重新设计，停在最小冲突点并保留其他可施工部分。

## 2. 工作方式

本轮沿用个人项目默认纪律：

- 一个 Opus 总控兼主要施工者；
- 一个 `area/secretary` 工作区；
- 不建立 Luna 监工、评审流水线或多 agent 辩论；
- 需要时可调用小 worker 做机械只读核对，但不能形成第二个 writer；
- 一组可回退改动，一个 PR；
- 只跑受影响测试；
- 不因 UI 工程触碰 Core、模型路由、人物卡、VPN、数据库或其他 profile。

## 3. 顺序

严格按：

U0 基线/接线核对
→ U1 结果卡与公共样式
→ U2 工具进度卡
→ U3 按钮与恢复
→ U4 接线与定向回归
→ U5 测试群真机验收
→ 获得独立部署授权后才允许生产启用

U1–U4 在代码层可以连续完成。U5 必须本地实际看设备，云端不能假装完成。

## 4. 总控启动 Prompt

见下方代码块。复制给 Opus 即可。

```text
你负责 AssistHub / 秘秘 2026-10-02 Lark UI 工程总控，并亲自作为主要施工者完成本轮代码。

目标很窄：严格把已经定稿的秘秘飞书视觉/交互规范落地。不要重新设计产品，不要顺手改其他架构。

开始只读：
1. AGENTS.md
2. docs/architecture/REPOSITORY.md
3. docs/architecture/LEAN_CORE.md
4. docs/plans/2026-10-02-lark-ui/VISUAL_SPEC.md
5. docs/plans/2026-10-02-lark-ui/IMPLEMENTATION.md
6. 上述文件点名的 deploy/hermes 相关源码和测试

施工开始以最新 main 为准。设计读取基线是 371972892012bec7d1dcc0dc20faaa674bfef935；如果 main 已前进，只比较之后与本轮相关的变化，不 reset、不覆盖新工作。先确认 area/secretary 当前没有别的主要 writer，再在该板块隔离 worktree/branch 施工。

本轮你自己总控、自己实现。不要为了形式派 10–30 个 agent，不要建 Luna 监工链，不要重复方案辩论。只有纯机械、只读核对确实节省上下文时才可临时委派；共享代码始终只有你一个 writer。

严格按 IMPLEMENTATION 的 U0→U4 做代码。U5 是测试群真机验收，不得在云端伪造。

关键纪律：
- VISUAL_SPEC 是视觉权威，颜色、字号、圆角、间距、状态词、折叠、按钮和中文文案不要自行美化。
- 复用现有 Feishu adapter、native task-card、card action 和 final-send 链；不另建 webhook、消息服务、数据库或 agent runtime。
- 只改呈现层及其交互状态，不改 Core 业务语义、人物卡、模型/provider 路由、审批权限、学校边界、SRE 权限或 frugal 等其他业务。
- 结果统计由程序计算；模型不能提交任意 Card JSON、chat_id、权限或内部 action。
- 选择按钮只等价于用户发送按钮文字，不是审批，不增加任何权限。
- 一轮最多一张进度卡 + 一条结果。发送结果不确定时先对账，不能盲目再发。
- maybe/bad/todo 永远不能因为折叠被藏起来。
- 完成且有错的进度状态必须是 warning；固定回归“完成 · 4 步 · 1 步出错”。
- 默认 HERMES_FEISHU_UI_MODE=legacy；test 只能发 HERMES_FEISHU_UI_TEST_CHAT_IDS 中明确允许的独立测试群，绝不能误发工作私聊。
- 不提交任何 chat id、token、secret、session 或真实私人内容。

测试采用 TDD/定向回归。每个包先让新断言失败，再做最小实现到通过。不要机械跑全仓。patcher 必须有 --check、重复执行安全和源码漂移拒绝；只对 fixture/sandbox 测，不对生产目录测试。

U0 先核对当前 Hermes 精确版本中的：
- final send
- card action
- 普通文字入站
- turn/session/chat/user 上下文
- soft timeout/restart 文案入口
确认原生扩展点后再写 glue。官方文档或旧代码不能替代当前版本源码。

完成 U1–U4 后：
1. 运行所有本轮受影响测试并记录真实结果；
2. 检查 diff、敏感信息和与最新 main 的冲突；
3. 开一个 PR；
4. 回报：commit/PR、实际改动、实际测试、仍未真机验证的项目、legacy 回滚方式。
不要部署，不重启服务器，不发测试卡到工作私聊。

然后停止。U5 等本地测试群实际验收：电脑/手机 × 浅色/深色，逐条过 VISUAL_SPEC §7 八项。只有润确认视觉后，才记录 USER_ACCEPTED；生产启用/重启仍需单独授权。
```

## 5. 本轮文档发布状态

发布这些文件只建立 GitHub 提前量；没有执行 U0–U5，没有测试产品代码，没有部署服务器，没有真机发卡。
