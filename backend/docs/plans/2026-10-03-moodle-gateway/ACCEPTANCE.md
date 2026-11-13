# Moodle Gateway：验收与发布边界

本文件列的是**待执行验收**，不是本次文档发布的测试结果。基线、权限和设计见 [CONTROL](CONTROL.md)、[DESIGN](DESIGN.md)、[IMPLEMENTATION](IMPLEMENTATION.md)。

## 1. Acceptance DAG

```text
A0 合同/构建与测试包
 ├─ A1 auth/凭据/权限
 ├─ A2 catalog/raw bundle
 ├─ A3 calendar/recovery
 ├─ A4 persistence/compatibility
 └─ A5 deploy-test isolation
A1+A2+A3+A4+A5 → A6 真实 Monash 只读取回
A2+A4 → A7 本地原件交付；A6+A7 → 经授权的 Lark 交付
A1+A2+A4 → A8 同条件性能对比
A6+A7+A8 → A9 部署候选评审；生产部署另需授权
```

A1至A5 可在隔离环境并行；需要相同账号或可写数据库时建立互斥/独立 schema。验收 worker 只读产品代码。FAIL 归因不是自动确认为产品缺陷。

| 节点 | 必须证明的断言 | 输入/环境与最低证据 |
|---|---|---|
| A0 | Node/Python 协议一致；测试完整打包；不存在“0 tests 成功” | RC + synthetic fixtures；命令、exit code、run/pass/fail/error/skip 明细；缺 `hash_fixture.json` 必须失败 |
| A1 | 登录页不变成空数据；只带必要应用凭据；不越账号、域或 raw operation 边界 | fake HTTP/redirect/expiry；脱敏日志；正常认证→HTTP 的 live 部分单列 |
| A2 | 分页完整；作业别名不选错；正文/所有已发现附件/rubric 完整且可定位 | 有人工预期清单的合成课程；相同 URL 换文件；受阻附件使 complete=false；未知模块有缺口 |
| A3 | JS/Python 用同一 revision；期中假/unknown 分开；#149 回拨幂等恢复 | 9/20至10/05 边界表；两来源冲突只报提案；已真正替换原件不复活；隔离 DB RED/GREEN |
| A4 | spool/receipt、job fencing、blob 和旧 ID 等价；部分失败不抹掉旧可用数据 | 临时 Core + 临时 PG；Core 停机/重放/晚到 attempt；重试不重复任务/通知；新旧独立影子输出 |
| A5 | 测试永不隐式 release；缺 host/port 先失败；归档含 gateway 和全部 fixtures | fake ssh 记录；必要时经授权临时 schema；运行前后 current、服务状态不变 |
| A6 | 本人账号实际完成 MGM3782 A2 read；未发布/无权限/外站失败准确标出 | 真实有效会话；同一课程同一时点可见页面对照；源 URL+取得时间+逐件 manifest；不向 Moodle 提交任何作业/考勤 |
| A7 | 原件不是摘要或虚构重建；下载与原始 hash 一致 | 本地导出实际解包/打开；原件与派生物分目录；过期链接/越权目的地拒绝；Lark 收件实测独立授权 |
| A8 | 无变化轮询零 Moodle page navigation；请求/RSS/耗时可比较 | 相同账号、对象数、缓存条件，至少各三次；含冷启动、无变化、单件变化和失效场景 |
| A9 | 只允许通过的 scope 进入切换；回滚不丢数据或 #149 | RC 配置、依赖、迁移与消费者清单；回滚/恢复 readback；本地操作人明确部署授权 |

## 2. 首个用户场景

输入：**“3782 A2 的全部原始要求、文件和 rubric 给我。”**

可接受的交付：正确学期/课程/作业身份，原始要求快照、实际教师文件、完整 rubric、明确关联的补充通知、来源与时间、逐项覆盖清单；原件能够下载/解包/打开，不仅是数据库里的 URL。Moodle 页面上的多个 A2 子部分不能被压成一个不明对象。

系统可以诚实交付“部分取回，某附件无权限”，但不能据此通过“完整作业包”产品 gate。没有 rubric 的已核实课程可记 explicitly_absent；没检查 rubric 不能记不存在。不能把教师原文、AI 总结和学生提交物混在一起。

额外用户场景：这门课本周更新了什么；给我某周全部讲义；某作业与老师后来的通知冲突在哪；查上周签到码；我已经签过了吗（仅门户已接入时）。最后一个缺门户时返回能力缺口，不推断完成。

## 3. 结果格式与非豁免项

回执字段与检查状态按 [AGENTS 验证规则](../../../AGENTS.md#verification-and-receipts)执行，保留 `stage, expected, actual, evidence, suspected_class, reproducibility, downstream_impact`。证据附 RC、环境和观测时间。

BLOCKED 仅表示局部调度状态。未执行检查记 NOT_RUN，证据不足记 UNVERIFIED，执行后断言不成立记 FAIL，必需检查缺失时整体验收保持未完成。fixture 缺失是 TEST_HARNESS，补齐后重跑；“与本次逻辑无关”不让必需节点自动变绿。第三方 README 的测试数、旧 PR 结果、浏览器访问成功不能替代本 RC 的实测。

## 4. 发布层次

- CODE_VERIFIED：受影响离线/集成节点通过，且必需 DB 与归档测试实际运行；纯 fake 能力明确标注。
- LIVE_READ_VERIFIED：A6 通过，只说明读取成功，不说明已切换生产。
- DELIVERY_VERIFIED：用户请求的原件包实际可取回；Lark 端成功需其独立回执/核验。
- DEPLOYED：有本次明确授权，按切换清单执行并完成健康、内容、receipt、日历和回滚 readback。

生产激活前检查：当前主机与 SSH 指纹、实际 Node/Python 版本、release 指针、容器 profile 锁及属主、spool UID/GID、DB 路由、旧服务消费者、网关私有配置；不把历史 IP、旧目录或旧镜像当当前事实。

回滚顺序：停止新调度的领取（不丢已持久化 spool）→恢复旧 transport/collector 配置→确认只有一个生产业务写入路径→验证旧 ID/任务/考勤与 #149 仍在→保留新原件和审计以便继续修复。不得靠删数据库、清空队列或重置历史回滚。

## 5. 本轮文档发布的验收范围

只核查 Markdown 引用、文件路径、基线事实、任务/接口/DAG 一致性、docs-only diff 和敏感内容。不会为纯文档自行运行产品部署或假报业务测试。工程总控的实际验收从 A0 开始另记结果。
